# -*- coding: utf-8 -*-
import copy
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from focuspet import config
from focuspet.analyze import aggregate
from focuspet.analyze.scheduler import Scheduler
from focuspet.capture.store import Store


def _ts(hour: int, minute: int = 0, second: int = 0) -> int:
    return int(datetime(2026, 11, 20, hour, minute, second).timestamp())


class TestAggregate(unittest.TestCase):
    def test_same_kind_and_merge_segments(self):
        self.assertTrue(aggregate.same_kind({"category": "deep_work"}, {"category": "learning"}))
        self.assertTrue(aggregate.same_kind({"category": "learning"}, {"category": "deep_work"}))
        self.assertFalse(aggregate.same_kind({"category": "deep_work"}, {"category": "entertainment"}))

        self.assertEqual(aggregate.merge_segments([]), [])
        single = [{"start_ts": 100, "end_ts": 140, "category": "deep_work", "confidence": 0.9}]
        self.assertEqual(len(aggregate.merge_segments(single)), 1)

        # gap <= 180 合并；> 180 拆分；< 60s 短碎片被邻居吸收
        segs = [
            {"start_ts": _ts(9, 0), "end_ts": _ts(9, 10), "category": "deep_work", "activity": "写代码", "confidence": 0.95},
            {"start_ts": _ts(9, 12), "end_ts": _ts(9, 20), "category": "learning", "activity": "查文档", "confidence": 0.85},
            {"start_ts": _ts(9, 20), "end_ts": _ts(9, 20, 30), "category": "entertainment", "activity": "点开视频", "confidence": 0.8},
            {"start_ts": _ts(9, 26), "end_ts": _ts(9, 35), "category": "deep_work", "activity": "继续写代码", "confidence": 0.9},
        ]
        merged = aggregate.merge_segments(segs, gap=180, min_len=60)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["start_ts"], _ts(9, 0))
        self.assertEqual(merged[0]["end_ts"], _ts(9, 20))
        self.assertEqual(merged[1]["start_ts"], _ts(9, 20))

    def test_attach_shots_prefers_same_window_and_settled_frame(self):
        segs = [
            {"start_ts": _ts(10, 0), "end_ts": _ts(10, 10), "category": "deep_work"},
            {"start_ts": _ts(10, 12), "end_ts": _ts(10, 17), "category": "shallow_work"},
        ]
        samples = [
            {"ts": _ts(10, 0, 1), "proc": "Code.exe", "shot": "shots/early.jpg"},
            {"ts": _ts(10, 1, 0), "proc": "Weixin.exe", "shot": "shots/wx.jpg"},
            {"ts": _ts(10, 2, 0), "proc": "Code.exe", "shot": "shots/code_settled.jpg"},
            {"ts": _ts(10, 2, 5), "proc": "Code.exe", "shot": None},
            {"ts": _ts(10, 14, 0), "proc": "msedge.exe", "shot": None},
        ]
        out = aggregate.attach_shots(segs, samples)
        # 第一个块主导进程是 Code.exe，优先选同一窗口且避开前 3 秒的帧
        self.assertEqual(out[0]["shot_ref"], "shots/code_settled.jpg")
        self.assertEqual(out[0]["shot_proc"], "Code.exe")
        self.assertEqual(out[0]["shot_ts"], _ts(10, 2, 0))
        # 第二个块窗口内无图，在 ±900s 内找最近的图
        self.assertEqual(out[1]["shot_ref"], "shots/code_settled.jpg")

    def test_metrics_and_summary_line(self):
        # 未声明目标（on_task 全为 None）
        no_goal_blocks = [
            {"start_ts": _ts(9, 0), "end_ts": _ts(9, 40), "category": "deep_work", "on_task": None},
            {"start_ts": _ts(9, 40), "end_ts": _ts(10, 0), "category": "gap", "on_task": None},
        ]
        m0 = aggregate.metrics(no_goal_blocks)
        self.assertFalse(m0["goal_tracked"])
        self.assertEqual(m0["awake_minutes"], 40.0)
        self.assertEqual(m0["effective_ratio"], 1.0)
        self.assertIn("专注未统计", aggregate.summary_line(m0, last_goal="写测试"))

        # 有目标但单段 < 25 分钟
        frag_blocks = [
            {"start_ts": _ts(9, 0), "end_ts": _ts(9, 20), "category": "deep_work", "on_task": 1},
            {"start_ts": _ts(9, 25), "end_ts": _ts(9, 45), "category": "deep_work", "on_task": 1},
        ]
        m1 = aggregate.metrics(frag_blocks)
        self.assertTrue(m1["goal_tracked"])
        self.assertEqual(m1["focus_minutes"], 0.0)
        self.assertEqual(m1["deep_minutes"], 40.0)
        self.assertIn("没有一段连续 25 分钟以上", aggregate.summary_line(m1))

        # ≥25 分钟连续 on_task 的 deep_work 计入专注
        good_blocks = [
            {"start_ts": _ts(9, 0), "end_ts": _ts(9, 30), "category": "deep_work", "on_task": 1},
            {"start_ts": _ts(9, 30), "end_ts": _ts(9, 40), "category": "entertainment", "on_task": 0},
        ]
        m2 = aggregate.metrics(good_blocks)
        self.assertEqual(m2["focus_minutes"], 30.0)
        self.assertEqual(m2["consumption_minutes"], 10.0)
        self.assertEqual(m2["switches"], 1)

    def test_rescore_and_fill_holes(self):
        # _rescore：票数 > 1.25 倍才切换类别，unknown/gap 不参与投票
        blocks = [
            {"start_ts": _ts(11, 0), "end_ts": _ts(11, 10), "category": "shallow_work", "activity": "旧活动"},
            {"start_ts": _ts(11, 10), "end_ts": _ts(11, 20), "category": "deep_work", "activity": "写代码"},
        ]
        rows = [
            {"start_ts": _ts(11, 0), "end_ts": _ts(11, 3), "category": "shallow_work", "confidence": 0.8, "activity": "聊工作"},
            {"start_ts": _ts(11, 3), "end_ts": _ts(11, 8), "category": "deep_work", "confidence": 0.9, "activity": "改核心代码"},
            {"start_ts": _ts(11, 8), "end_ts": _ts(11, 10), "category": "unknown", "confidence": 0.3, "activity": "未识别"},
            {"start_ts": _ts(11, 10), "end_ts": _ts(11, 15), "category": "deep_work", "confidence": 0.9, "activity": "写代码"},
            {"start_ts": _ts(11, 15), "end_ts": _ts(11, 20), "category": "entertainment", "confidence": 0.95, "activity": "刷视频"},
        ]
        Scheduler._rescore(blocks, rows)
        # 第一块：deep_work (300*0.9=270) > shallow_work (180*0.8=144) * 1.25 (180)，应切换并同步更新置信度
        self.assertEqual(blocks[0]["category"], "deep_work")
        self.assertEqual(blocks[0]["activity"], "改核心代码")
        self.assertAlmostEqual(blocks[0]["confidence"], 0.9, places=4)
        # 第二块：entertainment (300*0.95=285) <= deep_work (300*0.9=270) * 1.25 (337.5)，保持原样
        self.assertEqual(blocks[1]["category"], "deep_work")

        # _fill_holes：仅填充 _target/unknown，且不让模型把工作降级为 life/system
        segs = [
            {"start_ts": _ts(12, 0), "end_ts": _ts(12, 5), "category": "deep_work", "activity": "规则开发", "confidence": 0.95},
            {"start_ts": _ts(12, 5), "end_ts": _ts(12, 10), "category": "unknown", "activity": "未识别", "confidence": 0.3, "_target": True},
            {"start_ts": _ts(12, 10), "end_ts": _ts(12, 15), "category": "deep_work", "activity": "IDE里干活", "confidence": 0.85, "_target": True},
        ]
        vlm_out = [
            # 试图跨窗覆盖非目标段（应被忽略）+ 填满 unknown 段
            {"start_ts": _ts(12, 2), "end_ts": _ts(12, 10), "category": "learning", "activity": "看文档", "confidence": 0.85},
            # 对 volatile 的 deep_work 段误判为 life（类别保留 deep_work，只借用描述）
            {"start_ts": _ts(12, 10), "end_ts": _ts(12, 15), "category": "life", "activity": "在编辑器写测试", "confidence": 0.75},
        ]
        filled = Scheduler._fill_holes(segs, vlm_out)
        self.assertEqual(filled[0]["category"], "deep_work")
        self.assertEqual(filled[0]["end_ts"], _ts(12, 5))
        self.assertEqual(filled[1]["category"], "learning")
        self.assertEqual(filled[1]["start_ts"], _ts(12, 5))
        self.assertEqual(filled[1]["source"], "vlm")
        self.assertEqual(filled[2]["category"], "deep_work")
        self.assertEqual(filled[2]["activity"], "在编辑器写测试")

        # trust_vlm_volatile=True 时允许模型对 _volatile 段自由改判为 life/system
        segs_vol = [
            {"start_ts": _ts(12, 10), "end_ts": _ts(12, 15), "category": "deep_work",
             "activity": "IDE里干活", "confidence": 0.85, "_target": True, "_volatile": True},
        ]
        filled_vol = Scheduler._fill_holes(segs_vol, [vlm_out[1]], trust_vlm_volatile=True)
        self.assertEqual(filled_vol[0]["category"], "life")
        self.assertEqual(filled_vol[0]["source"], "vlm")

    def test_confidence_weighted_and_no_noise_pollution(self):
        # 40 分钟 deep_work (0.95) 吞并 20 秒 unknown (0.30)，置信度保持 0.95 不被拉垮
        segs = [
            {"start_ts": _ts(9, 0), "end_ts": _ts(9, 40), "category": "deep_work", "confidence": 0.95},
            {"start_ts": _ts(9, 40), "end_ts": _ts(9, 40, 20), "category": "unknown", "confidence": 0.30},
        ]
        merged = aggregate.merge_segments(segs, gap=180, min_len=60)
        self.assertEqual(len(merged), 1)
        self.assertAlmostEqual(merged[0]["confidence"], 0.95, places=4)

        # 同类两段合并采用时长加权平均：10 分钟 0.9 + 20 分钟 0.6 -> 0.7
        same_segs = [
            {"start_ts": _ts(10, 0), "end_ts": _ts(10, 10), "category": "deep_work", "confidence": 0.9},
            {"start_ts": _ts(10, 11), "end_ts": _ts(10, 31), "category": "learning", "confidence": 0.6},
        ]
        m2 = aggregate.merge_segments(same_segs, gap=180, min_len=60)
        self.assertEqual(len(m2), 1)
        self.assertAlmostEqual(m2[0]["confidence"], 0.7, places=4)

    def test_single_sample_duration_uses_poll_sec_and_live_tail_block(self):
        from focuspet.analyze.rules import RuleSet

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rules_p = t / "rules.yaml"
            rules_p.write_text(
                """
version: 1
rules:
  - id: r_code
    when: {proc: [Code.exe]}
    then: {category: deep_work, weight: 0.95, activity: 写代码}
  - id: r_game
    when: {proc: [Game.exe]}
    then: {category: entertainment, weight: 0.9, activity: 玩游戏}
""",
                encoding="utf-8",
            )
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["mode"] = "local"
            cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            cfg["analyze"]["model"] = "qwen2-vl"
            cfg["capture"]["window_poll_sec"] = 5

            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "live.db")
                try:
                    sched = Scheduler(cfg, store, RuleSet(rules_p))
                    self.assertEqual(sched.batch_sec, 900)  # VLM 已开，慢轨为 15 分钟

                    # 单条采样按 poll_sec=5 补齐，不再强行 +60s
                    t0 = _ts(13, 0)
                    store.bulk_insert_samples([
                        (t0, "Code.exe", "main.py", None, None, 0, 0, 1),
                    ])
                    segs = sched._rules_segments(store.samples(t0, t0 + 10))
                    self.assertEqual(segs[0]["end_ts"] - segs[0]["start_ts"], 5)

                    # block 表全空时，插入 4 分钟 Game.exe 采样，快轨能实时返回消耗段与 proc
                    for s in range(0, 245, 5):
                        store.insert_sample(_ts(13, 5) + s, "Game.exe", "Playing", None, None)
                    tail = sched.live_tail_block(now=_ts(13, 9) + 5)
                    self.assertIsNotNone(tail)
                    self.assertEqual(tail["category"], "entertainment")
                    self.assertEqual(tail["proc"], "Game.exe")
                finally:
                    store.close()

    def test_store_roundtrip_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cfg = copy.deepcopy(config.DEFAULTS)
            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "test.db")
                try:
                    sched = Scheduler(cfg, store)
                    self.assertEqual(sched.batch_sec, 60)
                finally:
                    store.close()


if __name__ == "__main__":
    unittest.main()
