"""打开直播间，点出登录弹窗，截二维码。

用法： python3 tools/login_qr.py
输出： docs/login-qr.png（整屏）+ docs/login-qr-crop.png（二维码区域）
"""
import asyncio
import sys

sys.path.insert(0, "/home/user/Doubao/chats/38460040887203842/douyin-live-status")

from playwright.async_api import async_playwright

from collector import config

ROOT = "/home/user/Doubao/chats/38460040887203842/douyin-live-status"
PROFILE = ROOT + "/data/login-profile"


async def main():
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            PROFILE, headless=True, executable_path="/usr/local/bin/chromium",
            user_agent=config.USER_AGENT, viewport={"width": 1280, "height": 900},
            args=["--no-sandbox"],
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto("https://live.douyin.com/615189692839", wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(5000)

        clicked = ""
        # 登录入口通常是“登录”两个字，或者右下角“需先登录，才能开始聊天”
        for sel in ['p.KetGEJla', 'p:has-text("登录")', 'text=需先登录']:
            try:
                el = page.locator(sel).first
                if await el.count():
                    await el.click(timeout=2500)
                    clicked = sel
                    break
            except Exception:
                continue
        print("clicked:", clicked or "none")
        await page.wait_for_timeout(4500)

        await page.screenshot(path=ROOT + "/docs/login-qr.png")
        # 尝试定位二维码图片
        try:
            img = page.locator('img[src*="qrcode"], canvas').first
            box = await img.bounding_box()
            if box and box["width"] > 80:
                await page.screenshot(path=ROOT + "/docs/login-qr-crop.png",
                                      clip={"x": max(0, box["x"] - 20), "y": max(0, box["y"] - 20),
                                            "width": box["width"] + 40, "height": box["height"] + 40})
                print("crop ok", box)
            else:
                print("no qr box")
        except Exception as exc:
            print("crop fail", exc)

        txt = await page.evaluate("document.body ? document.body.innerText.slice(0,400) : ''")
        print("TEXT:", txt.replace("\n", " | ")[:300])
        # 把登录态留在这个 profile 里，交给采集器复用
        print("profile:", PROFILE)
        await page.wait_for_timeout(3000)
        await ctx.close()


asyncio.run(main())