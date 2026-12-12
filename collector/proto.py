"""抖音直播 WebSocket 的 protobuf 协议解析（零依赖手写实现）。

只解析三层封装，不依赖 protoc：
    PushFrame { payloadType=7, payload=8 }
        └─ Response { messagesList=1(repeated Message) }
               └─ Message { method=1, payload=2 }

业务消息体（礼物 / 点赞 / PK ...）保留原始字节，默认只做 method 计数，
需要精确字段时用 field_probe.py 打印字段号，再按需扩展。
"""
import gzip


class ProtoError(ValueError):
    pass


def read_varint(buf: bytes, i: int):
    result = 0
    shift = 0
    while True:
        if i >= len(buf):
            raise ProtoError("varint truncated")
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7
        if shift > 70:
            raise ProtoError("varint too long")


def iter_fields(buf: bytes, start: int = 0, end: int = None):
    """迭代 (field_number, wire_type, value)。

    wire_type 0 -> int, 1 -> 8 bytes, 2 -> bytes, 5 -> 4 bytes
    """
    end = len(buf) if end is None else end
    i = start
    while i < end:
        key, i = read_varint(buf, i)
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, i = read_varint(buf, i)
        elif wire == 1:
            value = buf[i:i + 8]
            i += 8
        elif wire == 2:
            length, i = read_varint(buf, i)
            value = buf[i:i + length]
            i += length
        elif wire == 5:
            value = buf[i:i + 4]
            i += 4
        else:
            raise ProtoError(f"unsupported wire type {wire}")
        yield field, wire, value


def parse_push_frame(buf: bytes):
    """返回 (payload_type, payload_bytes)。payload_type 常见值：pb / hb。"""
    payload_type = ""
    payload = b""
    for field, wire, value in iter_fields(buf):
        if wire != 2:
            continue
        if field == 7:
            payload_type = value.decode("utf-8", "ignore")
        elif field == 8:
            payload = value
    return payload_type, payload


def iter_response_messages(buf: bytes):
    """遍历 Response.messagesList，产出原始 Message 字节。"""
    for field, wire, value in iter_fields(buf):
        if field == 1 and wire == 2:
            yield value


def parse_message(buf: bytes):
    """返回 (method, payload_bytes)。"""
    method = ""
    payload = b""
    for field, wire, value in iter_fields(buf):
        if wire != 2:
            continue
        if field == 1:
            method = value.decode("utf-8", "ignore")
        elif field == 2:
            payload = value
    return method, payload


def decode_frame(buf: bytes):
    """解码一帧，返回 (payload_type, [(method, payload), ...])。

    实测要点（2026-12 线上）：
    - payloadType 不一定是 "pb"，常见 "msg"，所以不能用它当过滤器；
    - PushFrame.payload 里是 gzip 压缩的 Response，要先解压。
    """
    payload_type, payload = parse_push_frame(buf)
    if not payload:
        return payload_type, []
    if payload[:2] == b"\x1f\x8b":
        try:
            payload = gzip.decompress(payload)
        except OSError:
            return payload_type, []
    out = []
    for raw in iter_response_messages(payload):
        method, body = parse_message(raw)
        if method:
            out.append((method, body))
    return payload_type, out


# ---- 编码工具，仅用于本地造测试帧 ----

def enc_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def enc_field_bytes(field: int, value: bytes) -> bytes:
    return enc_varint(field << 3 | 2) + enc_varint(len(value)) + value


def build_frame(messages) -> bytes:
    """messages: [(method, payload_bytes)] -> 完整 PushFrame 字节，用于测试。"""
    response = b"".join(
        enc_field_bytes(1, enc_field_bytes(1, m.encode()) + enc_field_bytes(2, p))
        for m, p in messages
    )
    return enc_field_bytes(7, b"pb") + enc_field_bytes(8, response)