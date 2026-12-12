#!/usr/bin/env python3
"""把本机看板的最新快照发布到 GitHub Pages 仓库。

为什么不在 GitHub Actions 里采集：Actions 的机器在海外机房，抖音不给它推 WebSocket 帧
（实测 45 秒 0 帧）。所以采集留在能访问抖音的机器上，只把结果推到 Pages。

用法：
    GH_TOKEN=ghp_xxx python3 tools/publish.py
"""
import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API_GH = "https://api.github.com"


def gh(method, path, token, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API_GH + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "live-status-publisher")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read().decode()
            return r.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as exc:
        body = exc.read().decode()
        try:
            return exc.code, json.loads(body)
        except Exception:
            return exc.code, {"raw": body}


def get_raw(token, repo, path):
    req = urllib.request.Request(f"{API_GH}/repos/{repo}/contents/{path}", method="GET")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github.raw")
    req.add_header("User-Agent", "live-status-publisher")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()
    except Exception:
        return None


def put_file(token, repo, path, content: bytes, message, only_if_changed=False):
    code, cur = gh("GET", f"/repos/{repo}/contents/{path}", token)
    sha = cur.get("sha") if code == 200 else None
    if only_if_changed:
        old = get_raw(token, repo, path)      # 内容没变就别提交，免得仓库被塞满
        if old == content:
            return 204, {}
    payload = {"message": message, "content": base64.b64encode(content).decode(), "branch": "main"}
    if sha:
        payload["sha"] = sha
    return gh("PUT", f"/repos/{repo}/contents/{path}", token, payload)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="Abc10369/live-status")
    ap.add_argument("--api", default="http://127.0.0.1:8787")
    ap.add_argument("--keep", type=int, default=288)
    args = ap.parse_args()

    token = os.getenv("GH_TOKEN") or ""
    if not token:
        print("缺少 GH_TOKEN", file=sys.stderr)
        return 2

    with urllib.request.urlopen(args.api + "/api/snapshot", timeout=20) as r:
        payload = json.loads(r.read().decode())

    if not payload.get("room", {}).get("online_count"):
        print("快照没有在线人数，跳过本次发布")
        return 0

    payload["viewer_series"] = payload.get("viewer_series", [])[-120:]
    # 采集机没在跑（或抖音停止推帧）时不要让页面一直挂着"直播中"
    sampled = int((payload.get("upstream") or {}).get("updated_at") or 0)
    if sampled and time.time() - sampled > 600:
        payload["room"]["is_live"] = False
        payload["stale"] = True

    payload["generated_at"] = int(time.time())
    payload["mode"] = "snapshot"

    hist_path = os.path.join(ROOT, "docs", "data", "history.json")
    hist = []
    if os.path.exists(hist_path):
        try:
            hist = json.load(open(hist_path, encoding="utf-8"))
        except Exception:
            hist = []

    r0 = payload["room"]
    cur_session = int(r0.get("live_since_ts") or 0)
    if hist and int(hist[-1].get("s") or 0) != cur_session:
        hist = []          # 开播了，上一场的点已经归档到 sessions.json
    if hist and payload["generated_at"] - hist[-1].get("t", 0) < 120:
        hist.pop()      # 手动补推会撞点，去掉上一条再写，避免重复采样
    hist.append({
        "t": payload["generated_at"],
        "online": int(r0.get("online_count") or 0),
        "likes": int(r0.get("like_count") or 0),
        "peak": int(payload.get("metrics", {}).get("peak_online") or 0),
        "is_live": bool(r0.get("is_live")),
        "s": cur_session,
    })
    hist = hist[-args.keep:]

    latest_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    hist_bytes = json.dumps(hist, ensure_ascii=False, separators=(",", ":")).encode()
    stamp = time.strftime("%Y-%m-%d %H:%M")

    c1, _ = put_file(token, args.repo, "docs/data/latest.json", latest_bytes, f"snapshot {stamp}")
    c2, _ = put_file(token, args.repo, "docs/data/history.json", hist_bytes, f"history {stamp}")
    # 场次档案：每场一条，含走势，手机上可随时回看
    try:
        with urllib.request.urlopen(args.api + "/api/sessions?limit=30", timeout=30) as r:
            sess = json.loads(r.read().decode())
        sess["generated_at"] = int(time.time())
        sess_bytes = json.dumps(sess, ensure_ascii=False, separators=(",", ":")).encode()
        c3, _ = put_file(token, args.repo, "docs/data/sessions.json", sess_bytes,
                         "sessions", only_if_changed=True)
    except Exception as exc:
        c3 = f"skip({exc.__class__.__name__})"

    print(f"latest={c1} history={c2} sessions={c3} online={r0.get('online_count')} points={len(hist)}")
    return 0 if c1 in (200, 201) else 1


if __name__ == "__main__":
    raise SystemExit(main())