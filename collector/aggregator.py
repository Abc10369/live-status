"""把采样点和消息计数聚合成一份前端可直接渲染的快照。"""
import time
from collections import Counter, deque

from collector.numbers import human


def _percentile(values, pct):
    if not values:
        return 0
    data = sorted(values)
    k = max(0, min(len(data) - 1, int(round((pct / 100) * (len(data) - 1)))))
    return data[k]


class Aggregator:
    def __init__(self, room_id: str, web_rid: str, anchor_name: str = "",
                 interval: float = 5, max_series: int = 1500, mode: str = "playwright"):
        self.room_id = room_id
        self.real_room_id = ""       # 页面上抠到的真实 room_id（可选）
        self.web_rid = web_rid
        self.anchor_name = anchor_name
        self.interval = interval
        self.max_series = max_series
        self.mode = mode

        self.samples = deque(maxlen=max_series)   # (ts, online, likes, total_users, followers)
        self.methods = Counter()
        self.frames = 0
        self.messages = 0
        self.gift_packets = 0
        self.last_frame_ts = 0.0
        self.connected = False

        self.title = ""
        self.is_live = False
        self.live_since_ts = 0
        self.session = None          # 当前场次（未封存）
        self.pending = []            # 待写库的已封存场次
        self.last_sample_ts = 0.0
        self.diamonds = 0            # 本场累计音浪（来自礼物消息）

    # ---------- 消息流 ----------

    def on_frame(self, payload_type: str, msgs, ts: float = None):
        ts = time.time() if ts is None else ts
        self.frames += 1
        self.last_frame_ts = ts
        for method, _payload in msgs:
            self.methods[method] += 1
            self.messages += 1
            if method == "WebcastGiftMessage":   # 只认真实送礼，GiftSort 只是榜单排序
                self.gift_packets += 1

    # ---------- 采样 ----------

    def _start_session(self, ts, followers):
        self.session = {
            "room_id": self.room_id,
            "start_ts": int(ts),
            "end_ts": None,
            "web_rid": self.web_rid,
            "anchor_name": self.anchor_name,
            "title": self.title,
            "peak_online": 0,
            "avg_online": 0,
            "max_likes": 0,
            "max_total_users": 0,
            "diamonds": 0,
            "follower_start": int(followers or 0),
            "follower_end": int(followers or 0),
            "sample_count": 0,
            "live_sec": 0,
            "online_area": 0,
            "is_final": 0,
        }

    def on_sample(self, ts, online, likes, total_users, followers, is_live, title="", diamonds=0):
        if title:
            self.title = title
        self.is_live = bool(is_live)

        if is_live and self.session is None:
            self._start_session(ts, followers)
            self.live_since_ts = ts
        if not is_live and self.session is not None:
            self._finalize(ts)
        if self.session is None:
            # 未开播也记录采样点，曲线和“未开播”状态都对得上
            self.samples.append((int(ts), 0, int(likes or 0), int(total_users or 0), int(followers or 0)))
            self.last_sample_ts = ts
            return

        s = self.session
        if s["sample_count"] == 0:
            dt = 0                      # 场次从这一刻开始算，之前的间隔不归它
        else:
            dt = max(0, ts - self.last_sample_ts)
            dt = min(dt, max(self.interval * 6, 30))   # 卡顿/刷新不该把在线面积吹大
        s["peak_online"] = max(s["peak_online"], int(online or 0))
        s["online_area"] = int(s["online_area"] + float(online or 0) * dt)
        s["live_sec"] = int(ts - s["start_ts"])
        s["avg_online"] = int(s["online_area"] / s["live_sec"]) if s["live_sec"] > 0 else int(online or 0)
        s["avg_online"] = min(s["avg_online"], s["peak_online"])
        s["max_likes"] = max(s["max_likes"], int(likes or 0))
        s["max_total_users"] = max(s["max_total_users"], int(total_users or 0))
        s["diamonds"] = max(s.get("diamonds", 0), int(diamonds or 0))
        s["follower_end"] = int(followers or 0)
        s["sample_count"] += 1
        s["title"] = self.title or s["title"]

        self.samples.append((int(ts), int(online or 0), int(likes or 0), int(total_users or 0), int(followers or 0)))
        self.diamonds = max(self.diamonds, int(diamonds or 0))
        self.last_sample_ts = ts

    def _finalize(self, ts):
        if not self.session:
            return
        s = self.session
        s["end_ts"] = int(ts)
        s["live_sec"] = max(0, int(ts - s["start_ts"]))
        if s["live_sec"] > 0:
            s["avg_online"] = int(s["online_area"] / s["live_sec"])
        s["is_final"] = 1
        self.pending.append(s)
        self.session = None

    def take_finalized(self):
        """取出已封存场次（由采集端写库）。"""
        out, self.pending = self.pending, []
        return out

    # ---------- 生成快照 ----------

    def _series(self):
        return [[p[0], p[1], p[2]] for p in self.samples]

    def _last_value(self, index, seconds_ago):
        """取 seconds_ago 秒之前最近的样本值。"""
        if not self.samples:
            return None
        target = self.samples[-1][0] - seconds_ago
        for p in reversed(self.samples):
            if p[0] <= target:
                return p[index]
        return self.samples[0][index]

    def build(self, now: float = None):
        now = time.time() if now is None else now
        onlines = [p[1] for p in self.samples if p[1] > 0]
        likes_now = self.samples[-1][2] if self.samples else 0
        followers_now = self.samples[-1][4] if self.samples else 0
        online_now = self.samples[-1][1] if self.samples else 0
        s = self.session or {}

        duration = int(now - s["start_ts"]) if s else 0
        peak = int(s.get("peak_online") or max(onlines or [0]))
        avg = int(s.get("avg_online") or (sum(onlines) / len(onlines) if onlines else 0))

        likes_before = self._last_value(2, 60)
        net_before = self._last_value(1, 60)
        like_rate = int(max(0, likes_now - likes_before) / 1) if likes_before is not None else 0
        flow_net = int(online_now - net_before) if net_before is not None else 0

        entries = int(s.get("max_total_users") or 0)
        # 只有“场内人数”明显大于在线人数时，才把它当成累计进场人次来估停留
        cumulative = entries > max(online_now, avg) * 1.2
        avg_stay = int(s.get("online_area", 0) / entries) if cumulative and entries > 0 else 0

        payload = {
            "ok": True,
            "server_ts": int(now),
            "mode": self.mode,
            "key": self.room_id,
            "upstream": {
                "connected": self.connected,
                "updated_at": round(self.last_sample_ts or now, 3),
                "frames": self.frames,
                "messages": self.messages,
                "gift_packets": self.gift_packets,
                "last_frame_ts": round(self.last_frame_ts, 3),
            },
            "room": {
                "web_rid": self.web_rid,
                "room_id": self.real_room_id or self.room_id,
                "anchor_name": self.anchor_name,
                "title": self.title,
                "is_live": self.is_live,
                "online_count": int(online_now),
                "online_text": human(online_now),
                "online_peak": peak,
                "total_users": int(s.get("max_total_users") or 0),
                "total_users_text": human(s.get("max_total_users") or 0),
                "like_count": int(likes_now),
                "like_text": human(likes_now),
                "diamonds": int(max(self.diamonds, int(s.get("diamonds") or 0))),
                "diamonds_text": human(max(self.diamonds, int(s.get("diamonds") or 0))),
                "diamonds_cny": round(max(self.diamonds, int(s.get("diamonds") or 0)) / 10.0, 1),
                "follower_count": int(followers_now),
                "live_since_ts": int(s.get("start_ts") or 0),
            },
            "metrics": {
                "avg_online": avg,
                "peak_online": peak,
                "peak_avg_pct": round(peak / avg * 100, 1) if avg else 0,
                "p50_online": _percentile(onlines, 50),
                "p90_online": _percentile(onlines, 90),
                "min_online": min(onlines) if onlines else 0,
                "sample_count": len(self.samples),
                "duration_sec": duration,
                "like_rate_1m": like_rate,
                "flow_net_1m": flow_net,
                "fans_gain": int(s.get("follower_end", 0) - s.get("follower_start", 0)) if s else 0,
                "follower_start": int(s.get("follower_start") or 0),
                "avg_stay_sec": avg_stay,
                "est_entries": entries,
                "diamonds_per_min": int(
                    (max(self.diamonds, int(s.get("diamonds") or 0)) / max(duration, 1)) * 60
                ),
            },
            "throughput": {
                "top_methods": self.methods.most_common(12),
                "distinct_methods": len(self.methods),
            },
            "viewer_series": self._series(),
            "session": s or None,
        }
        return payload