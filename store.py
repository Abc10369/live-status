"""SQLite 存取层：采集端写入、Web 端读取，两边共用。

开 WAL 之后，一个进程写、多个进程读互不阻塞。
"""
import json
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
  ts          INTEGER NOT NULL,
  room_id     TEXT    NOT NULL,
  online      INTEGER NOT NULL DEFAULT 0,
  likes       INTEGER NOT NULL DEFAULT 0,
  total_users INTEGER NOT NULL DEFAULT 0,
  followers   INTEGER NOT NULL DEFAULT 0,
  is_live     INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (ts, room_id)
);
CREATE TABLE IF NOT EXISTS sessions (
  room_id        TEXT    NOT NULL,
  start_ts       INTEGER NOT NULL,
  end_ts         INTEGER,
  web_rid        TEXT,
  anchor_name    TEXT,
  title          TEXT,
  peak_online    INTEGER DEFAULT 0,
  avg_online     INTEGER DEFAULT 0,
  max_likes      INTEGER DEFAULT 0,
  max_total_users INTEGER DEFAULT 0,
  follower_start INTEGER DEFAULT 0,
  follower_end   INTEGER DEFAULT 0,
  sample_count   INTEGER DEFAULT 0,
  live_sec       INTEGER DEFAULT 0,
  online_area    INTEGER DEFAULT 0,
  is_final       INTEGER DEFAULT 0,
  PRIMARY KEY (room_id, start_ts)
);
CREATE TABLE IF NOT EXISTS state (
  room_id    TEXT PRIMARY KEY,
  updated_at REAL,
  payload    TEXT
);
CREATE INDEX IF NOT EXISTS idx_samples_room_ts ON samples(room_id, ts);
"""


def connect(path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=15000")
    conn.executescript(SCHEMA)
    return conn


def insert_sample(conn, room_id, ts, online, likes, total_users, followers, is_live):
    conn.execute(
        "INSERT OR REPLACE INTO samples(ts, room_id, online, likes, total_users, followers, is_live)"
        " VALUES(?,?,?,?,?,?,?)",
        (int(ts), room_id, int(online), int(likes), int(total_users), int(followers), 1 if is_live else 0),
    )


def upsert_session(conn, s: dict):
    conn.execute(
        """INSERT INTO sessions(room_id, start_ts, end_ts, web_rid, anchor_name, title,
                peak_online, avg_online, max_likes, max_total_users, follower_start,
                follower_end, sample_count, live_sec, online_area, is_final)
           VALUES(:room_id, :start_ts, :end_ts, :web_rid, :anchor_name, :title,
                :peak_online, :avg_online, :max_likes, :max_total_users, :follower_start,
                :follower_end, :sample_count, :live_sec, :online_area, :is_final)
           ON CONFLICT(room_id, start_ts) DO UPDATE SET
                end_ts=excluded.end_ts, title=excluded.title,
                peak_online=excluded.peak_online, avg_online=excluded.avg_online,
                max_likes=excluded.max_likes, max_total_users=excluded.max_total_users,
                follower_end=excluded.follower_end, sample_count=excluded.sample_count,
                live_sec=excluded.live_sec, online_area=excluded.online_area,
                is_final=excluded.is_final""",
        s,
    )


def save_state(conn, room_id, payload: dict, updated_at: float = None):
    updated_at = time.time() if updated_at is None else updated_at
    conn.execute(
        "INSERT INTO state(room_id, updated_at, payload) VALUES(?,?,?)"
        " ON CONFLICT(room_id) DO UPDATE SET updated_at=excluded.updated_at, payload=excluded.payload",
        (room_id, updated_at, json.dumps(payload, ensure_ascii=False, separators=(",", ":"))),
    )
    return updated_at


def load_state(conn, room_id=None):
    if room_id:
        row = conn.execute("SELECT * FROM state WHERE room_id=?", (room_id,)).fetchone()
    else:
        row = conn.execute("SELECT * FROM state ORDER BY updated_at DESC LIMIT 1").fetchone()
    if not row:
        return None, 0.0
    return json.loads(row["payload"]), row["updated_at"]


def last_session(conn, room_id):
    """取这个房间最近一场，用来判断重启后能否接着上一场继续记。"""
    row = conn.execute(
        "SELECT * FROM sessions WHERE room_id=? ORDER BY start_ts DESC LIMIT 1",
        (room_id,),
    ).fetchone()
    return dict(row) if row else None


def close_dangling_sessions(conn, room_id, ts):
    """采集进程启动时，把上一次意外中断留下的“进行中”场次收尾。"""
    conn.execute(
        "UPDATE sessions SET end_ts=COALESCE(?, end_ts), is_final=1"
        " WHERE room_id=? AND is_final=0",
        (int(ts), room_id),
    )


def list_sessions(conn, room_id=None, limit: int = 30):
    sql = "SELECT * FROM sessions"
    args = []
    if room_id:
        sql += " WHERE room_id=?"
        args.append(room_id)
    sql += " ORDER BY start_ts DESC LIMIT ?"
    args.append(limit)
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def load_samples(conn, room_id, start_ts=0, limit=5000):
    rows = conn.execute(
        "SELECT ts, online, likes, total_users, followers, is_live FROM samples"
        " WHERE room_id=? AND ts>=? ORDER BY ts DESC LIMIT ?",
        (room_id, start_ts, limit),
    ).fetchall()
    return [dict(r) for r in reversed(rows)]

def load_range(conn, room_id, start_ts, end_ts=None):
    """取某场次区间内的采样点（升序），用于回看某一场的走势。"""
    sql = ("SELECT ts, online, likes FROM samples"
           " WHERE room_id=? AND ts>=?")
    args = [room_id, int(start_ts)]
    if end_ts:
        sql += " AND ts<=?"
        args.append(int(end_ts))
    sql += " ORDER BY ts ASC"
    return [tuple(r) for r in conn.execute(sql, args).fetchall()]
