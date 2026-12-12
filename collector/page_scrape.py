"""从直播间页面上抠数字。

为什么不用 CSS 选择器：抖音前端类名是混淆过的，改版就失效；
页面可见文本（在线观众 / 本场点赞 / 累计观看）反而稳定得多。
选择器兜底放在最后，正则改这里就行。
"""
import re

from collector.numbers import parse_number

_NUM = r"([0-9][0-9,\.]*\s*[万wW亿kK]?)"

_ONLINE = [
    _NUM + r"[+＋]?[ \t]*在线观众",   # 实际文案：“10万+在线观众”
    r"在线观众[^0-9]{0,8}" + _NUM,
    r"在线人数[^0-9]{0,8}" + _NUM,
    _NUM + r"\s*人在线",
]
_LIKES = [
    _NUM + r"[ \t]*本场点赞",          # 抖音实际文案：“4298.8万本场点赞”
    r"本场点赞[^0-9]{0,8}" + _NUM,
    r"点赞[^0-9]{0,8}" + _NUM,
]
_TOTAL = [
    r"累计观看[^0-9]{0,8}" + _NUM,
    r"场观[^0-9]{0,8}" + _NUM,
    r"看过[^0-9]{0,8}" + _NUM,
]
_FOLLOWERS = [
    r"粉丝[^0-9]{0,6}" + _NUM,
]

_ROOM_ID = [r'"roomId"\s*:\s*"?(\d{8,})"?', r'"room_id"\s*:\s*"?(\d{8,})"?']
_NICK = [r'"nickname"\s*:\s*"([^"]{1,40})"', r'"nickName"\s*:\s*"([^"]{1,40})"']
_TITLE = [r"<title>([^<]{1,80})</title>"]


def _first(patterns, text):
    for pattern in patterns:
        m = re.search(pattern, text)
        if m:
            return m.group(1).strip()
    return None


def _first_match(patterns, text):
    for pattern in patterns:
        m = re.search(pattern, text)
        if m:
            return m
    return None


def scrape(text: str, html: str = "") -> dict:
    """text 建议传 document.body.innerText，html 传 document.documentElement.outerHTML。"""
    text = text or ""
    html = html or ""
    m_online = _first_match(_ONLINE, text)
    online_raw = m_online.group(1).strip() if m_online else None
    # “10万+” 这种封顶值不可用：加号可能落在捕获组外面，所以按整段匹配判断
    online_capped = bool(m_online and ("+" in m_online.group(0) or "＋" in m_online.group(0)))
    likes_raw = _first(_LIKES, text)
    total_raw = _first(_TOTAL, text)
    follower_raw = _first(_FOLLOWERS, text)

    page_title = _first(_TITLE, html) or ""
    page_title = re.sub(r"\s*[-–—]\s*抖音直播.*$", "", page_title).strip()
    # “陈泽的抖音直播间” -> “陈泽”
    anchor_guess = re.sub(r"的?抖音直播间$", "", page_title).strip()

    ended = ("直播已结束" in text) or ("暂未开播" in text) or ("还未开播" in text)
    is_live = bool(online_raw) and not ended

    return {
        # 封顶值交给 WS 的精确值；置 0 表示“未知”，避免污染曲线
        "online": 0 if online_capped else parse_number(online_raw),
        "likes": parse_number(likes_raw),
        "total_users": parse_number(total_raw),
        "followers": parse_number(follower_raw),
        # 页面标题如果是 “XX的抖音直播间”，那只是自动标题，不算房间标题
        "title": "" if re.search(r"抖音直播间$", page_title) else page_title,
        "room_id": _first(_ROOM_ID, html) or "",
        "anchor_name": _first(_NICK, html) or anchor_guess,
        "is_live": is_live,
        "online_raw": online_raw or "",
    }