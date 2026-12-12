"""Web 服务（只用标准库，不装任何依赖）。

    python3 app/main.py --port 8787

路由：
    GET /                 看板页面
    GET /api/snapshot     当前快照，支持 ETag / If-None-Match
    GET /api/stream       SSE，数据变化时推一份快照
    GET /api/history      历史场次
    GET /healthz          健康检查
"""
import argparse
import hashlib
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import store
from collector import config

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}

DB_PATH = config.DB_PATH


def db():
    return store.connect(DB_PATH)


def build_snapshot(room_id=None):
    conn = db()
    try:
        payload, updated_at = store.load_state(conn, room_id)
        if payload is None:
            return None, 0.0
        sessions = store.list_sessions(conn, payload.get("key"), limit=30)
        payload["sessions"] = sessions
        payload["stale"] = (time.time() - updated_at) > config.STALE_SEC
        return payload, updated_at
    finally:
        conn.close()


class Handler(BaseHTTPRequestHandler):
    server_version = "live-status/0.1"

    def log_message(self, fmt, *args):
        pass

    # ---------- 工具 ----------

    def _send_json(self, obj, status=200, headers=None):
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command == "HEAD":
            return
        self.wfile.write(body)

    def _send_file(self, path):
        try:
            with open(path, "rb") as fh:
                body = fh.read()
        except OSError:
            self._send_json({"ok": False, "error": "not found"}, 404)
            return
        ext = os.path.splitext(path)[1].lower()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command == "HEAD":
            return
        self.wfile.write(body)

    # ---------- 路由 ----------

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/api/snapshot":
            self.handle_snapshot()
        elif path == "/api/stream":
            self.handle_stream(query)
        elif path == "/api/history":
            self.handle_history(query)
        elif path == "/healthz":
            self.handle_health()
        elif path in ("/", "/index.html"):
            self._send_file(os.path.join(WEB_DIR, "index.html"))
        else:
            target = os.path.normpath(os.path.join(WEB_DIR, path.lstrip("/")))
            if not target.startswith(WEB_DIR):
                self._send_json({"ok": False, "error": "forbidden"}, 403)
            else:
                self._send_file(target)

    def handle_snapshot(self):
        payload, updated_at = build_snapshot()
        if payload is None:
            self._send_json({"ok": False, "error": "no data yet",
                             "hint": "先启动 collector"}, 404,
                            {"Retry-After": "3"})
            return
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        etag = 'W/"%s"' % hashlib.md5(f"{updated_at:.3f}".encode() + body.encode()).hexdigest()[:16]
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "public, max-age=0, s-maxage=2")
            self.end_headers()
            return
        self._send_json(payload, 200, {
            "ETag": etag,
            "Cache-Control": "public, max-age=0, s-maxage=2, stale-while-revalidate=10",
        })

    def handle_history(self, query):
        limit = int((query.get("limit") or ["30"])[0])
        conn = db()
        try:
            sessions = store.list_sessions(conn, None, limit=min(limit, 200))
        finally:
            conn.close()
        self._send_json({"ok": True, "sessions": sessions})

    def handle_health(self):
        payload, updated_at = build_snapshot()
        age = time.time() - updated_at if updated_at else None
        ok = payload is not None and age is not None and age <= config.STALE_SEC
        self._send_json({
            "ok": ok,
            "state_age_sec": round(age, 1) if age is not None else None,
            "mode": (payload or {}).get("mode"),
            "is_live": bool((payload or {}).get("room", {}).get("is_live")),
        }, 200 if ok else 503)

    def do_HEAD(self):
        self.do_GET()

    def handle_stream(self, query):
        if self.command == "HEAD":
            self._send_json({"ok": False, "error": "SSE 不支持 HEAD"}, 405)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return

        last_key = None
        last_beat = time.time()
        interval = 2.0
        try:
            while True:
                payload, updated_at = build_snapshot((query.get("room") or [None])[0])
                if payload is not None:
                    key = round(updated_at, 3)
                    if key != last_key:
                        last_key = key
                        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                        self.wfile.write(f"event: snapshot\ndata: {body}\n\n".encode())
                        self.wfile.flush()
                        last_beat = time.time()
                if time.time() - last_beat > 15:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    last_beat = time.time()
                time.sleep(interval)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            return


def main():
    global DB_PATH
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--db", default=config.DB_PATH)
    args = ap.parse_args()
    DB_PATH = args.db
    store.connect(DB_PATH).close()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    print(f"看板已启动: http://127.0.0.1:{args.port}  (DB: {DB_PATH})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()