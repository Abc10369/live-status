"""采集进程：无头浏览器 + WebSocket 帧嗅探 + 定时采样，写入 SQLite。

用法：
    python3 collector/collector.py --room 615189692839          # 真实直播间
    python3 collector/collector.py --mock --backfill 240        # 假数据，先把看板跑起来
    python3 collector/collector.py --room xxx --headful         # 有界面，调试用
"""
import argparse
import asyncio
import gzip
import math
import os
import random
import re
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import store
from collector import config
from collector.aggregator import Aggregator
from collector.page_scrape import scrape
from collector import messages
from collector.proto import ProtoError, decode_frame


# WebSocket 里拿到的最新值（在线人数以它为准，页面展示值是 "10万+" 这种封顶文案）
WS = {"online": 0, "total_users": 0, "likes": 0, "diamonds": 0, "ts": 0.0}
GIFTS = {}          # (user_id, gift_id) -> 该连击的音浪峰值，避免重复累加
STEP = {"frames": 0}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ---------------- 落库 ----------------

def commit_sample(conn, agg: Aggregator, data: dict, ts: float):
    if data.get("room_id"):
        agg.real_room_id = data["room_id"]
    if data.get("anchor_name"):
        agg.anchor_name = re.sub(r"^[\d\s,，.。·|/]+", "", data["anchor_name"]).strip() or agg.anchor_name

    # 页面上的在线人数常被显示成 "10万+"，只有 WS 里是精确值；30 秒内的 WS 值优先
    fresh = time.time() - WS["ts"] < 30
    recent = time.time() - WS["ts"] < 180
    data = {**data, "online": 0}          # 页面值一律丢弃，只认 WS
    if fresh and WS["online"]:
        data = {**data, "online": WS["online"]}
    elif not data.get("online") and recent and WS["online"]:
        # 页面只给了 “10万+” 这种封顶值，且 WS 这一轮没推：退一步用近期的精确值
        data = {**data, "online": WS["online"]}
    if not data.get("online"):
        # 页面文案里的在线人数常是 “10万+” 这类封顶值，不可信；
        # 拿不到 WS 的精确值就宁可不落这条样本，也不要污染曲线
        return None
    if fresh:
        data = {**data,
                "likes": max(data.get("likes", 0), WS["likes"]),
                "total_users": max(data.get("total_users", 0), WS["total_users"])}
    data = {**data, "diamonds": max(int(data.get("diamonds") or 0), int(WS["diamonds"] or 0))}

    agg.on_sample(
        ts,
        online=data.get("online", 0),
        likes=data.get("likes", 0),
        total_users=data.get("total_users", 0),
        followers=data.get("followers", 0),
        diamonds=data.get("diamonds", 0),
        is_live=data.get("is_live", False),
        title=data.get("title", ""),
    )
    store.insert_sample(
        conn, agg.room_id, ts,
        data.get("online", 0), data.get("likes", 0),
        data.get("total_users", 0), data.get("followers", 0),
        data.get("is_live", False),
    )
    for finalized in agg.take_finalized():
        store.upsert_session(conn, finalized)
        log(f"场次封存：{finalized['start_ts']} ~ {finalized['end_ts']}，"
            f"峰值 {finalized['peak_online']}，均值 {finalized['avg_online']}")
    if agg.session:
        store.upsert_session(conn, agg.session)
    agg.connected = True
    store.save_state(conn, agg.room_id, agg.build(ts), ts)
    return data


# ---------------- 真实直播间 ----------------

def handle_frame(payload, agg: Aggregator):
    if isinstance(payload, str):
        return
    STEP["frames"] += 1
    try:
        buf = bytes(payload)
        if buf[:2] == b"\x1f\x8b":          # 少数环境整帧就是 gzip
            buf = gzip.decompress(buf)
        payload_type, msgs = decode_frame(buf)
        if not msgs:
            return
        agg.on_frame(payload_type, msgs)
        for method, body in msgs:
            handler = messages.HANDLERS.get(method)
            if not handler:
                continue
            if method == "WebcastGiftMessage" and os.getenv("DEBUG_GIFT"):
                try:
                    with open("/tmp/gift_sample.txt", "a", encoding="utf-8") as fh:
                        fh.write("=== gift\n")
                        for f, w, v in messages.iter_fields(body):
                            if w == 0:
                                fh.write(f"f{f}=varint {v}\n")
                            elif w == 2:
                                try:
                                    fh.write(f"f{f}=msg {v.decode()[:30]!r}\n")
                                except Exception:
                                    fh.write(f"f{f}=bin({len(v)}B) {v[:40].hex()}\n")
                            else:
                                fh.write(f"f{f}=w{w}\n")
                except Exception:
                    pass
            value = handler(body)
            if method == "WebcastGiftMessage":
                key = (value.get("user_id") or 0, value.get("gift_id") or 0)
                fan = int(value.get("fan_ticket") or 0)
                if fan > GIFTS.get(key, 0):
                    GIFTS[key] = fan
                WS["diamonds"] = sum(GIFTS.values())
            if value.get("online"):
                WS["online"] = value["online"]
            for key in ("total_users", "likes"):
                if value.get(key):
                    WS[key] = max(WS[key], value[key])
            WS["ts"] = time.time()
    except (ProtoError, gzip.BadGzipFile, ValueError):
        pass  # 单帧解不出来不影响整体，丢帧即可
    except Exception:
        pass


async def run_browser(args, agg: Aggregator, conn):
    from playwright.async_api import async_playwright

    url = f"https://live.douyin.com/{args.room}"
    os.makedirs(args.user_data_dir, exist_ok=True)

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            args.user_data_dir,
            headless=not args.headful,
            executable_path=args.chrome_path or None,   # 用系统自带 Chrome 时指定
            locale="zh-CN",
            viewport={"width": 1440, "height": 900},
            user_agent=config.USER_AGENT,   # 关键：默认 headless UA 收不到任何帧
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--mute-audio",
                "--disable-blink-features=AutomationControlled",
                "--autoplay-policy=no-user-gesture-required",
            ],
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        page.on("websocket", lambda ws: ws.on(
            "framereceived", lambda payload: handle_frame(payload, agg)))
        page.set_default_timeout(30000)

        log(f"打开 {url}")
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception as exc:
            log(f"首屏加载失败（不影响后续重试）：{exc}")

        deadline = time.time() + args.seconds if args.seconds else None
        last_reload = time.time()
        blank_rounds = 0

        while True:
            if deadline and time.time() > deadline:
                log("到达 --seconds 上限，退出")
                return
            try:
                text = await page.evaluate("document.body ? document.body.innerText : ''")
                html = await page.content()
                data = scrape(text, html)

                # 页面文案里不一定有在线人数（抖音常把它挪出 innerText），
                # 所以只有“判定为没在直播”才算异常；数字缺失交给 WS
                if not data["is_live"]:
                    blank_rounds += 1
                else:
                    blank_rounds = 0
                if blank_rounds >= 3 and time.time() - last_reload > 60:
                    log("连续抓空，刷新页面")
                    last_reload = time.time()
                    blank_rounds = 0
                    try:
                        await page.reload(wait_until="domcontentloaded", timeout=45000)
                    except Exception as exc:
                        log(f"刷新失败：{exc}")

                data = commit_sample(conn, agg, data, time.time())
                if not data:
                    log(f"等待 WS 数据… 已收帧 {STEP['frames']} 条，消息 {agg.messages}")
                if data:
                    log(f"在线 {data['online']:>9,} | 点赞 {data['likes']:>12,} | "
                        f"场观 {data['total_users']:>10,} | 消息 {agg.messages}")
            except Exception as exc:
                agg.connected = False
                log(f"采样异常：{exc}")

            await asyncio.sleep(args.interval)


# ---------------- 假数据 ----------------

def simulate(i: int, total: int):
    progress = i / max(total - 1, 1)
    base = 38000 + 96000 * math.sin(progress * math.pi * 0.92)
    online = int(base * (1 + random.uniform(-0.03, 0.03)))
    # 点赞和场观是累计值，必须单调递增，不能加随机抖动
    likes = int(120_000 + i * 2600)
    total_users = int(60_000 + i * 640)
    return {
        "online": max(online, 0),
        "likes": likes,
        "total_users": total_users,
        "followers": 42_960_000 + i * 42,
        "title": "【MOCK】假数据演示场",
        "room_id": "mock_room",
        "is_live": True,
        "online_raw": str(online),
    }


METHODS = ["WebcastGiftMessage", "WebcastLikeMessage", "WebcastMemberMessage",
           "WebcastChatMessage", "WebcastRoomUserSeqMessage", "WebcastSocialMessage",
           "WebcastFansclubMessage", "WebcastLinkMicBattleMessage"]


def run_mock(args, agg: Aggregator, conn):
    total_backfill = max(0, args.backfill)
    now = time.time()
    start = now - total_backfill * args.interval

    for i in range(total_backfill + 1):
        ts = start + i * args.interval
        if args.frames:
            agg.on_frame("pb", [(random.choice(METHODS), b"") for _ in range(random.randint(60, 220))])
        commit_sample(conn, agg, simulate(i, total_backfill + 1), ts)

    log(f"假数据回填 {total_backfill + 1} 个采样点，开始实时模拟")
    deadline = time.time() + args.seconds if args.seconds else None
    i = total_backfill + 1
    while True:
        if deadline and time.time() > deadline:
            log("到达 --seconds 上限，退出")
            return
        time.sleep(args.interval)
        if args.frames:
            agg.on_frame("pb", [(random.choice(METHODS), b"") for _ in range(random.randint(60, 220))])
        commit_sample(conn, agg, simulate(i, i + 40), time.time())
        i += 1
        log(f"在线 {agg.build()['room']['online_count']:>9,} | 消息 {agg.messages}")


# ---------------- 入口 ----------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--room", default=config.ROOM)
    ap.add_argument("--db", default=config.DB_PATH)
    ap.add_argument("--interval", type=float, default=config.INTERVAL)
    ap.add_argument("--seconds", type=float, default=0, help="跑多久后退出，0 表示一直跑")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--backfill", type=int, default=0, help="mock 模式回填多少个点")
    ap.add_argument("--frames", action="store_true", help="mock 模式是否伪造消息计数")
    ap.add_argument("--headful", action="store_true")
    ap.add_argument("--user-data-dir", default=config.USER_DATA_DIR)
    ap.add_argument("--chrome-path", default=os.getenv("CHROME_PATH", ""),
                    help="已有 Chrome/Chromium 时直接指定路径，免去 playwright install")
    args = ap.parse_args()

    conn = store.connect(args.db)
    agg = Aggregator(
        room_id=args.room,
        web_rid=args.room,
        interval=args.interval,
        max_series=config.MAX_SERIES,
        mode="mock" if args.mock else "playwright",
    )

    # 采集进程会定期重启（每 15 分钟一轮），上一场如果刚结束就当同一场继续，
    # 否则每次重启都会切出一个几十秒的假场次。
    last = store.last_session(conn, args.room)
    resumed = False
    if last and (time.time() - (last.get("end_ts") or last.get("start_ts") or 0)) <= config.RESUME_SEC:
        agg.session = {k: last.get(k) for k in (
            "room_id", "start_ts", "end_ts", "web_rid", "anchor_name", "title",
            "peak_online", "avg_online", "max_likes", "max_total_users",
            "follower_start", "follower_end", "sample_count", "live_sec", "online_area")}
        agg.session["is_final"] = 0
        agg.session["end_ts"] = None
        agg.live_since_ts = last.get("start_ts")
        agg.anchor_name = last.get("anchor_name") or agg.anchor_name
        resumed = True
        log(f"接续上一场（{last.get('start_ts')} 开始，已记 {last.get('sample_count')} 个点）")
    else:
        store.close_dangling_sessions(conn, args.room, time.time())

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        if args.mock:
            run_mock(args, agg, conn)
        else:
            asyncio.run(run_browser(args, agg, conn))
    except KeyboardInterrupt:
        log("收到中断，退出")


if __name__ == "__main__":
    main()