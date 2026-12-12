"""原始消息探测：把某一类业务消息的字段号打出来，方便扩展精确字段。

用法：
    python3 collector/field_probe.py --room 615189692839 --method WebcastRoomUserSeqMessage --seconds 60

输出示例：
    WebcastRoomUserSeqMessage  payload=312B
      field 2  varint  542859
      field 3  bytes   11B
      field 4  varint  508669
把看到的字段号写进你的解码函数即可（不同客户端版本可能变，所以要现测现用）。
"""
import argparse
import asyncio
import gzip
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collector.proto import iter_fields, parse_message, parse_push_frame, ProtoError


def describe(buf: bytes, depth: int = 0, max_depth: int = 2):
    try:
        for field, wire, value in iter_fields(buf):
            if wire == 0:
                print("  " * depth + f"field {field:<3} varint  {value}")
            elif wire == 2:
                printable = value[:60].decode("utf-8", "ignore")
                looks_text = printable.isprintable() and len(printable) > 3 and len(value) < 200
                if depth < max_depth and not looks_text and value:
                    print("  " * depth + f"field {field:<3} bytes   {len(value)}B")
                    describe(value, depth + 1, max_depth)
                else:
                    shown = repr(printable) if looks_text else f"{len(value)}B"
                    print("  " * depth + f"field {field:<3} bytes   {shown}")
            else:
                print("  " * depth + f"field {field:<3} fixed   {len(value)}B")
    except ProtoError as exc:
        print("  " * depth + f"<解析中断: {exc}>")


async def main_async(args):
    from playwright.async_api import async_playwright

    seen = {}
    deadline = time.time() + args.seconds

    def on_frame(payload):
        if isinstance(payload, str):
            return
        try:
            buf = bytes(payload)
            if buf[:2] == b"\x1f\x8b":
                buf = gzip.decompress(buf)
            payload_type, inner = parse_push_frame(buf)
            if payload_type != "pb" or not inner:
                return
            for raw in iter_fields(inner):
                if raw[0] != 1 or raw[1] != 2:
                    continue
                method, body = parse_message(raw[2])
                if method != args.method or method in seen:
                    continue
                seen[method] = body
                print(f"\n=== {method}  payload={len(body)}B")
                describe(body)
                if len(seen) >= args.max_frames:
                    raise SystemExit(0)
        except SystemExit:
            raise
        except Exception:
            pass

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=not args.headful, args=["--no-sandbox", "--mute-audio"])
        page = await browser.new_page(locale="zh-CN")
        page.on("websocket", lambda ws: ws.on("framereceived", on_frame))
        await page.goto(f"https://live.douyin.com/{args.room}", wait_until="domcontentloaded", timeout=60000)
        while time.time() < deadline and len(seen) < args.max_frames:
            await asyncio.sleep(1)
        await browser.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--room", required=True)
    ap.add_argument("--method", default="WebcastRoomUserSeqMessage")
    ap.add_argument("--seconds", type=float, default=90)
    ap.add_argument("--max-frames", type=int, default=1)
    ap.add_argument("--headful", action="store_true")
    asyncio.run(main_async(ap.parse_args()))