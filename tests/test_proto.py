"""不依赖浏览器的自测：造一帧假 PushFrame，验证解封装链路。

    python3 -m unittest tests.test_proto -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collector.aggregator import Aggregator
from collector.numbers import parse_number
from collector.page_scrape import scrape
from collector.proto import build_frame, decode_frame


class TestProto(unittest.TestCase):
    def test_decode_frame(self):
        frame = build_frame([
            ("WebcastGiftMessage", b"\x08\x01"),
            ("WebcastRoomUserSeqMessage", b"\x10\x02"),
        ])
        payload_type, msgs = decode_frame(frame)
        self.assertEqual(payload_type, "pb")
        self.assertEqual([m for m, _ in msgs],
                         ["WebcastGiftMessage", "WebcastRoomUserSeqMessage"])
        self.assertEqual(msgs[0][1], b"\x08\x01")

    def test_heartbeat_ignored(self):
        # payloadType 不是 pb 时不应产出业务消息
        frame = build_frame([])
        payload_type, msgs = decode_frame(frame)
        self.assertEqual(payload_type, "pb")
        self.assertEqual(msgs, [])


class TestNumbers(unittest.TestCase):
    def test_units(self):
        self.assertEqual(parse_number("54.2万"), 542000)
        self.assertEqual(parse_number("1,234"), 1234)
        self.assertEqual(parse_number("1.2亿"), 120000000)
        self.assertEqual(parse_number(""), 0)


class TestScrape(unittest.TestCase):
    def test_basic(self):
        text = "陈泽来也\n在线观众\n54.2万\n本场点赞 1.2亿\n累计观看 300万"
        html = '<title>陈泽来也 - 抖音直播</title>"roomId":"7718401489526967050"'
        d = scrape(text, html)
        self.assertTrue(d["is_live"])
        self.assertEqual(d["online"], 542000)
        self.assertEqual(d["likes"], 120000000)
        self.assertEqual(d["total_users"], 3000000)
        self.assertEqual(d["room_id"], "7718401489526967050")
        self.assertEqual(d["title"], "陈泽来也")

    def test_ended(self):
        d = scrape("直播已结束", "<title>x</title>")
        self.assertFalse(d["is_live"])


class TestAggregator(unittest.TestCase):
    def test_metrics(self):
        agg = Aggregator("r1", "r1", anchor_name="测试", interval=5)
        t = 1_790_000_000
        for i in range(13):
            agg.on_sample(t + i * 5, online=1000 + i * 100, likes=10_000 + i * 500,
                          total_users=2000 + i * 100, followers=50_000 + i * 7,
                          is_live=True, title="测试场")
        snap = agg.build(t + 60)
        self.assertEqual(snap["room"]["online_count"], 2200)
        self.assertEqual(snap["metrics"]["peak_online"], 2200)
        self.assertGreater(snap["metrics"]["avg_online"], 1000)
        self.assertEqual(snap["metrics"]["fans_gain"], 84)
        self.assertGreater(snap["metrics"]["like_rate_1m"], 0)
        self.assertEqual(snap["session"]["is_final"], 0)

    def test_session_finalize(self):
        agg = Aggregator("r1", "r1", interval=5)
        agg.on_sample(1000, 100, 10, 100, 50, True)
        agg.on_sample(1010, 200, 20, 200, 60, True)
        agg.on_sample(1020, 0, 30, 200, 70, False)
        done = agg.take_finalized()
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0]["is_final"], 1)
        self.assertEqual(done[0]["end_ts"], 1020)


if __name__ == "__main__":
    unittest.main()