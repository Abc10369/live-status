#!/usr/bin/env python3
"""把项目推到 GitHub 并开启 Pages（需要一枚 classic token，勾了 repo + workflow）。

用法：
    python3 tools/deploy_github.py --token ghp_xxx --repo live-status
可选：
    --private   建成私有仓库（Actions 分钟数会不够，一般别用）
    --no-pages  只推代码，不开 Pages
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def call(method, path, token, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "live-status-deploy")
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--token", required=True)
    ap.add_argument("--repo", default="live-status")
    ap.add_argument("--private", action="store_true")
    ap.add_argument("--no-pages", action="store_true")
    args = ap.parse_args()

    code, me = call("GET", "/user", args.token)
    if code != 200:
        print("token 无效：", code, me)
        return 1
    owner = me["login"]
    print("账号：", owner)

    code, repo = call("POST", "/user/repos", args.token, {
        "name": args.repo,
        "private": args.private,
        "description": "抖音直播间实时看板（自建采集）",
        "auto_init": False,
    })
    if code == 201:
        print("仓库已创建：", repo["html_url"])
    elif code == 422:
        print("仓库已存在，直接推：", f"https://github.com/{owner}/{args.repo}")
    else:
        print("建仓库失败：", code, repo)
        return 1

    remote = f"https://{owner}:{args.token}@github.com/{owner}/{args.repo}.git"
    steps = [
        ["git", "init", "-q", "-b", "main"],
        ["git", "add", "-A"],
        ["git", "-c", "user.name=live-status", "-c", "user.email=bot@users.noreply.github.com",
         "commit", "-q", "-m", "init: douyin live status"],
        ["git", "remote", "remove", "origin"],
        ["git", "remote", "add", "origin", remote],
        ["git", "push", "-q", "-f", "origin", "main"],
    ]
    for cmd in steps:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if r.returncode != 0 and cmd[1] != "remote":
            print("失败：", " ".join(cmd[:3]), r.stderr[-500:])
            return 1
    print("代码已推送")

    if not args.no_pages:
        code, res = call("POST", f"/repos/{owner}/{args.repo}/pages", args.token,
                         {"source": {"branch": "main", "path": "/docs"}})
        if code in (201, 409):
            print("Pages 已开启（409 = 之前开过）")
        else:
            code2, res2 = call("PUT", f"/repos/{owner}/{args.repo}/pages", args.token,
                               {"source": {"branch": "main", "path": "/docs"}})
            print("Pages:", code, res, "| retry:", code2, res2)

    code, _ = call("POST", f"/repos/{owner}/{args.repo}/actions/workflows/status.yml/dispatches",
                   args.token, {"ref": "main"})
    print("已触发第一次抓取：", code)

    print(f"\n站点地址（Pages 首次构建约 1 分钟）：https://{owner}.github.io/{args.repo}/")
    print(f"仓库：https://github.com/{owner}/{args.repo}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())