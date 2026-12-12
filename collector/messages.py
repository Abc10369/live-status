"""业务消息字段抽取。

字段号是 2026-12-12 在线上真实帧里测出来的，客户端升级后可能变；
变了就用 collector/field_probe.py 重新打印一遍再改这里。

WebcastRoomStatsMessage（每秒推一次，最可靠的在线人数来源）
    f5 / f9  varint  在线人数（两个字段值相同）
    f2 / f3  string  展示值，如 "10万+"
    f4       string  "10万+在线观众"

WebcastRoomUserSeqMessage（观众榜/场观，推送频率不规律，可能带旧值）
    f3  varint  累计场观
    f7  varint  累计点赞
    f10 / f11 string 展示值
"""
from collector.proto import ProtoError, iter_fields


def _varints(buf: bytes, wanted) -> dict:
    out = {}
    try:
        for field, wire, value in iter_fields(buf):
            if wire == 0 and field in wanted and field not in out:
                out[field] = value
    except ProtoError:
        pass
    return out


def parse_room_stats(payload: bytes) -> dict:
    v = _varints(payload, {5, 9})
    return {"online": int(v.get(5) or v.get(9) or 0)}


def parse_room_user_seq(payload: bytes) -> dict:
    v = _varints(payload, {3, 7})
    return {"total_users": int(v.get(3, 0)), "likes": int(v.get(7, 0))}


def parse_gift(payload: bytes) -> dict:
    """礼物消息。

    WebcastGiftMessage 里：
        f2  gift_id
        f3  fan_ticket_count —— 这个礼物的音浪值（连击时是本次累计值，取最大即可）
        f5  repeat_count / f6 combo_count —— 连击数
        f7  送礼用户（子消息里的 f1 是 user_id）
    音浪换算：10 音浪 = 1 元（税前口径）。
    """
    v = _varints(payload, {2, 3, 5, 6})
    user_id = 0
    try:
        for field, wire, value in iter_fields(payload):
            if field == 7 and wire == 2:
                uv = _varints(value, {1})
                user_id = int(uv.get(1) or 0)
                break
    except ProtoError:
        pass
    return {
        "gift_id": int(v.get(2) or 0),
        "fan_ticket": int(v.get(3) or 0),
        "repeat": int(v.get(5) or 0),
        "combo": int(v.get(6) or 0),
        "user_id": user_id,
    }


HANDLERS = {
    "WebcastGiftMessage": parse_gift,
    "WebcastRoomStatsMessage": parse_room_stats,
    "WebcastRoomUserSeqMessage": parse_room_user_seq,
}