#!/usr/bin/env python3
"""无服务器模式：跑一次采集，把结果写进 docs/data/*.json，交给 GitHub Pages 静态托管。

用法：
    python3 tools/snapshot.py --room 615189692839 --seconds 45
    python3 tools/snapshot.py --room 615189692839 --out docs/data --keep 288

GitHub Actions 每 10 分钟调一次，页面就每 10 分钟更新一格。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import store  # noqa: E402


def run_collector(room, seconds, interval, chrome_path, headful):
    db = os.path.join(tempfile.mkdtemp(prefix="snap-"), "snap.db")
    cmd = [sys.executable, os.path.join(ROOT, "collector", "collector.py"),
           "--room", room, "--seconds", str(seconds), "--interval", str(interval),
           "--db", db]
    if chrome_path:
        cmd += ["--chrome-path", chrome_path]
    if headful:
        cmd += ["--headful"]
    print("$", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=False)
    return db


def build_payload(db, room):
    conn = store.connect(db)
    try:
        payload, updated_at = store.load_state(conn, None)
        if payload is None:
            return None, 0.0
        payload["sessions"] = store.list_sessions(conn, payload.get("key"), limit=10)
        payload["stale"] = False
        return payload, updated_at
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--room", default="615189692839")
    ap.add_argument("--seconds", type=int, default=45, help="单次采集时长")
    ap.add_argument("--interval", type=int, default=5)
    ap.add_argument("--chrome-path", default="")
    ap.add_argument("--headful", action="store_true")
    ap.add_argument("--out", default="docs/data")
    ap.add_argument("--keep", type=int, default=288, help="保留多少个历史点（288 ≈ 24 小时/5 分钟）")
    args = ap.parse_args()

    out_dir = os.path.join(ROOT, args.out)
    os.makedirs(out_dir, exist_ok=True)

    db = run_collector(args.room, args.seconds, args.interval, args.chrome_path, args.headful)
    payload, updated_at = build_payload(db, args.room)
    if payload is None:
        print("没拿到数据，本次不写文件（保留上一次的结果）", file=sys.stderr)
        return 1

    payload["viewer_series"] = payload.get("viewer_series", [])[-120:]
    payload["generated_at"] = int(time.time())
    payload["mode"] = "snapshot"

    latest_path = os.path.join(out_dir, "latest.json")
    with open(latest_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))

    hist_path = os.path.join(out_dir, "history.json")
    hist = []
    if os.path.exists(hist_path):
        try:
            with open(hist_path, encoding="utf-8") as f:
                hist = json.load(f)
        except Exception:
            hist = []

    m = payload.get("metrics", {})
    r = payload.get("room", {})
    hist.append({
        "t": payload["generated_at"],
        "online": int(r.get("online_count") or 0),
        "likes": int(r.get("like_count") or 0),
        "peak": int(m.get("peak_online") or 0),
        "is_live": bool(r.get("is_live")),
    })
    hist = hist[-args.keep:]
    with open(hist_path, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, separators=(",", ":"))

    print(f"写入 {latest_path} / {hist_path}，在线 {r.get('online_count')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())