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

        # gap <= 180 合并；> 180 拆分；< 60s 短碎片仅被紧邻（<= gap）邻居吸收，绝不跨空白
        segs = [
            {"start_ts": _ts(9, 0), "end_ts": _ts(9, 10), "category": "deep_work", "activity": "写代码", "confidence": 0.95},
            {"start_ts": _ts(9, 12), "end_ts": _ts(9, 20), "category": "learning", "activity": "查文档", "confidence": 0.85},
            {"start_ts": _ts(9, 20), "end_ts": _ts(9, 20, 30), "category": "entertainment", "activity": "点开视频", "confidence": 0.8},
            {"start_ts": _ts(9, 26), "end_ts": _ts(9, 35), "category": "deep_work", "activity": "继续写代码", "confidence": 0.9},
        ]
        merged = aggregate.merge_segments(segs, gap=180, min_len=60)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["start_ts"], _ts(9, 0))
        self.assertEqual(merged[0]["end_ts"], _ts(9, 20, 30))
        self.assertEqual(merged[1]["start_ts"], _ts(9, 26))

    def test_p0_no_blank_swallow_and_manual_boundary_preserved(self):
        # P0-1 回归：3 小时 40 分无人空白 + 20 秒短碎片，绝不把空白吞进深度工作
        segs = [
            {"start_ts": _ts(9, 0), "end_ts": _ts(9, 20), "category": "deep_work", "confidence": 0.95},
            {"start_ts": _ts(13, 0), "end_ts": _ts(13, 0, 20), "category": "shallow_work", "confidence": 0.8},
            {"start_ts": _ts(13, 5), "end_ts": _ts(13, 30), "category": "deep_work", "confidence": 0.95},
        ]
        merged = aggregate.merge_segments(segs, gap=180, min_len=60)
        self.assertEqual(len(merged), 3)
        self.assertEqual(merged[0]["end_ts"], _ts(9, 20))
        self.assertEqual(merged[1]["start_ts"], _ts(13, 0))
        self.assertEqual(merged[2]["start_ts"], _ts(13, 5))

        # 人工改成 learning（source=manual）紧邻普通 deep_work，不得被 same_kind 吞回 deep_work
        locked_segs = [
            {"start_ts": _ts(10, 0), "end_ts": _ts(10, 20), "category": "deep_work", "confidence": 0.95, "source": "rules"},
            {"start_ts": _ts(10, 20), "end_ts": _ts(10, 30), "category": "learning", "confidence": 1.0, "source": "manual"},
        ]
        m_locked = aggregate.merge_segments(locked_segs, gap=180, min_len=60)
        self.assertEqual(len(m_locked), 2)
        self.assertEqual(m_locked[0]["category"], "deep_work")
        self.assertEqual(m_locked[1]["category"], "learning")

    def test_fill_holes_protects_sensitive_and_clips_overlap(self):
        # 敏感段夹在两个 _target unknown 之间，模型返回整窗连续段：敏感段严禁被覆盖
        segs = [
            {"start_ts": _ts(10, 0), "end_ts": _ts(10, 5), "category": "unknown", "source": "rules", "_target": True},
            {"start_ts": _ts(10, 5), "end_ts": _ts(10, 6), "category": "unknown", "source": "sensitive", "sensitive": True, "activity": "敏感窗口（不记录细节）"},
            {"start_ts": _ts(10, 6), "end_ts": _ts(10, 15), "category": "unknown", "source": "rules", "_target": True},
        ]
        vlm_out = [
            {"start_ts": _ts(10, 0), "end_ts": _ts(10, 15), "category": "deep_work", "activity": "写代码", "confidence": 0.9},
        ]
        filled = Scheduler._fill_holes(segs, vlm_out)
        sens = [x for x in filled if x.get("source") == "sensitive"]
        self.assertEqual(len(sens), 1)
        self.assertEqual((sens[0]["start_ts"], sens[0]["end_ts"]), (_ts(10, 5), _ts(10, 6)))

        # 模型返回互相重叠的两段时，按 cursor 严格裁剪不产生重叠区间
        segs2 = [{"start_ts": _ts(11, 0), "end_ts": _ts(11, 15), "category": "unknown", "_target": True}]
        vlm_ov = [
            {"start_ts": _ts(11, 0), "end_ts": _ts(11, 10), "category": "deep_work", "activity": "A", "confidence": 0.9},
            {"start_ts": _ts(11, 5), "end_ts": _ts(11, 15), "category": "learning", "activity": "B", "confidence": 0.9},
        ]
        f2 = Scheduler._fill_holes(segs2, vlm_ov)
        self.assertEqual([(x["start_ts"], x["end_ts"]) for x in f2],
                         [(_ts(11, 0), _ts(11, 10)), (_ts(11, 10), _ts(11, 15))])

    def test_match_goal_respects_active_goal_time_and_protected_blocks(self):
        from focuspet.analyze import vlm

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["mode"] = "local"
            cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            cfg["analyze"]["model"] = "qwen2-vl"
            day = "2026-11-20"
            with (
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "USER_RULES_PATH", t / "user_rules.yaml"),
            ):
                store = Store(t / "mg.db")
                try:
                    # 14:00 才设定目标；上午 09:00-10:00 无目标，14:10-14:30 普通段，14:30-14:45 人工受保护段，14:45-15:00 普通段
                    store.set_goal("写论文", ts=_ts(14, 0), kind="work")
                    store.insert_analysis("b1", [
                        {"start_ts": _ts(9, 0), "end_ts": _ts(10, 0), "category": "deep_work",
                         "activity": "上午写代码", "on_task": None, "confidence": 0.9, "source": "rules"},
                        {"start_ts": _ts(14, 10), "end_ts": _ts(14, 30), "category": "deep_work",
                         "activity": "查论文", "on_task": 1, "confidence": 0.9, "source": "rules"},
                        {"start_ts": _ts(14, 30), "end_ts": _ts(14, 45), "category": "deep_work",
                         "activity": "人工修正：深度工作", "on_task": 1, "confidence": 1.0, "source": "manual"},
                        {"start_ts": _ts(14, 45), "end_ts": _ts(15, 0), "category": "entertainment",
                         "activity": "刷视频", "on_task": 0, "confidence": 0.9, "source": "rules"},
                    ])
                    store.replace_blocks(day, [
                        {"start_ts": _ts(9, 0), "end_ts": _ts(10, 0), "category": "deep_work", "activity": "上午写代码", "on_task": None, "confidence": 0.9},
                        {"start_ts": _ts(14, 10), "end_ts": _ts(14, 30), "category": "deep_work", "activity": "查论文", "on_task": 1, "confidence": 0.9},
                        {"start_ts": _ts(14, 30), "end_ts": _ts(14, 45), "category": "deep_work", "activity": "人工修正：深度工作", "on_task": 1, "confidence": 1.0},
                        {"start_ts": _ts(14, 45), "end_ts": _ts(15, 0), "category": "entertainment", "activity": "刷视频", "on_task": 0, "confidence": 0.9},
                    ])

                    sent_blocks = []

                    def fake_mg(_cfg, _day, _goal, part):
                        sent_blocks.extend(part)
                        # 故意返回覆盖全天 00:00-23:59 的恶意大区间 on_task=False
                        return [{"start_ts": _ts(0, 0), "end_ts": _ts(23, 59), "on_task": False}], None

                    sched = Scheduler(cfg, store)
                    with patch.object(vlm, "match_goal", side_effect=fake_mg):
                        sched.match_goal(day)

                    # 上午无目标块与 14:30 人工块绝不发送
                    sent_starts = [b["start_ts"] for b in sent_blocks]
                    self.assertNotIn(_ts(9, 0), sent_starts)
                    self.assertNotIn(_ts(14, 30), sent_starts)

                    by_st = {int(b["start_ts"]): b for b in store.blocks(day)}
                    # 上午块仍为 None，14:30 人工块仍为 1（不被大区间穿透改写）
                    self.assertIsNone(by_st[_ts(9, 0)]["on_task"])
                    self.assertEqual(by_st[_ts(14, 30)]["on_task"], 1)
                    # 14:10 已发送普通块被更新为 0
                    self.assertEqual(by_st[_ts(14, 10)]["on_task"], 0)
                finally:
                    store.close()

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

            with (
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "USER_RULES_PATH", t / "user_rules.yaml"),
            ):
                store = Store(t / "live.db")
                try:
                    sched = Scheduler(cfg, store, RuleSet(rules_p, user_path=t / "user_rules.yaml"))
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
            with (
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "USER_RULES_PATH", t / "user_rules.yaml"),
            ):
                store = Store(t / "test.db")
                try:
                    sched = Scheduler(cfg, store)
                    self.assertEqual(sched.batch_sec, 60)
                finally:
                    store.close()

    def test_p0_sensitive_rule_vlm_block_sleep_break_and_reclassify_protection(self):
        from focuspet.analyze import vlm
        from focuspet.analyze.rules import RuleSet
        from focuspet.main import _cmd_reclassify

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["mode"] = "local"
            cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            cfg["analyze"]["model"] = "qwen2-vl"
            day = "2026-11-20"
            shots_dir = t / "shots" / day
            shots_dir.mkdir(parents=True, exist_ok=True)
            (shots_dir / "s1.jpg").write_bytes(b"\xff\xd8\xff")
            (shots_dir / "s2.jpg").write_bytes(b"\xff\xd8\xff")

            with (
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "USER_RULES_PATH", t / "user_rules.yaml"),
                patch.object(config, "DATA", t),
            ):
                store = Store(t / "p0_sec.db")
                try:
                    rs = RuleSet(user_path=t / "user_rules.yaml")
                    sched = Scheduler(cfg, store, rs)

                    # 1) P0-2：标题命中 rules.yaml 敏感规则（微信支付）即使 sample.sensitive=0，
                    #    也必须脱敏标记为 sensitive，绝不把标题和截图送进 VLM
                    t0 = _ts(10, 0)
                    store.bulk_insert_samples([
                        (t0 + 10, "msedge.exe", "微信支付账单 - Microsoft Edge", f"shots/{day}/s1.jpg", None, 0, 0, 1),
                        (t0 + 20, "msedge.exe", "微信支付账单 - Microsoft Edge", None, None, 0, 0, 1),
                    ])
                    with patch.object(vlm, "analyze", side_effect=AssertionError("敏感规则命中绝不能调用 VLM")):
                        self.assertTrue(sched.process_window(t0, t0 + 900))
                    an = store.analysis_window(t0, t0 + 900)
                    self.assertEqual(len(an), 1)
                    self.assertEqual(an[0]["source"], "sensitive")
                    self.assertNotIn("微信支付", an[0]["evidence"])

                    # 2) P1-5：20 分钟休眠/采集中断后前后同类别，必须切段绝不吞并空白
                    t_slp = _ts(11, 0)
                    store.bulk_insert_samples([
                        (t_slp, "Steam.exe", "Steam", None, None, 0, 0, 1),
                        (t_slp + 10, "Steam.exe", "Steam", None, None, 0, 0, 1),
                        (t_slp + 1200, "Steam.exe", "Steam", None, None, 0, 0, 1),
                        (t_slp + 1210, "Steam.exe", "Steam", None, None, 0, 0, 1),
                    ])
                    segs_slp = sched._rules_segments(store.samples(t_slp, t_slp + 1300))
                    self.assertEqual(len(segs_slp), 2)
                    self.assertLess(segs_slp[0]["end_ts"], t_slp + 100)

                    # 3) P0-3 & P1-4：同窗口混合人工纠错段与未知段，process_window/reclassify 不把人工段送 VLM，
                    #    且无目标时 VLM 返回 on_task=True 必须强制清空为 None
                    t_mix = _ts(12, 0)
                    store.bulk_insert_samples([
                        (t_mix + 10, "Unknown1.exe", "人工纠错内容", f"shots/{day}/s1.jpg", None, 0, 0, 1),
                        (t_mix + 60, "Unknown1.exe", "人工纠错内容", None, None, 0, 0, 1),
                        (t_mix + 300, "Unknown2.exe", "真正未知段", f"shots/{day}/s2.jpg", None, 0, 0, 1),
                        (t_mix + 360, "Unknown2.exe", "真正未知段", None, None, 0, 0, 1),
                    ])
                    store.insert_analysis("m1", [{
                        "start_ts": t_mix + 10, "end_ts": t_mix + 65, "category": "deep_work",
                        "activity": "人工修正：深度工作", "on_task": None, "confidence": 1.0,
                        "evidence": "人工", "source": "manual",
                    }])
                    seen_titles = []

                    def fake_analyze(_cfg, batch):
                        seen_titles.extend(x[2] for x in batch["timeline"])
                        return [{
                            "start_ts": t_mix + 300, "end_ts": t_mix + 365,
                            "category": "learning", "activity": "看资料",
                            "on_task": True, "confidence": 0.9, "evidence": "画面有文档",
                        }], None

                    with patch.object(vlm, "analyze", side_effect=fake_analyze):
                        sched.process_window(t_mix, t_mix + 900)
                    self.assertNotIn("人工纠错内容", seen_titles)
                    self.assertIn("真正未知段", seen_titles)
                    # 无目标时强制 on_task=None
                    vlm_rows = [r for r in store.analysis_window(t_mix, t_mix + 900) if r["source"] == "vlm"]
                    self.assertEqual(len(vlm_rows), 1)
                    self.assertIsNone(vlm_rows[0]["on_task"])

                    # --reclassify 中途抛异常时，人工纠错、个人规则、敏感段及后半天普通分析行均完整保留
                    store.insert_analysis("u1", [{
                        "start_ts": t0 + 1800, "end_ts": t0 + 2100, "category": "learning",
                        "activity": "（个人习惯）", "on_task": None, "confidence": 1.0,
                        "evidence": "个人规则", "source": "user_rules",
                    }])
                    store.insert_analysis("r_tail", [{
                        "start_ts": t0 + 3600, "end_ts": t0 + 4200, "category": "deep_work",
                        "activity": "后半天写代码", "on_task": None, "confidence": 0.9,
                        "evidence": "规则", "source": "rules",
                    }])
                    before_count = len(store.analyses(day))
                    with patch.object(Scheduler, "process_window", side_effect=RuntimeError("模拟中断")):
                        with self.assertRaises(RuntimeError):
                            _cmd_reclassify(cfg, store, day)
                    rows_after = store.analyses(day)
                    self.assertEqual(len(rows_after), before_count)
                    srcs_after = {r["source"] for r in rows_after}
                    self.assertIn("manual", srcs_after)
                    self.assertIn("sensitive", srcs_after)
                    self.assertIn("user_rules", srcs_after)
                    self.assertIn("rules", srcs_after)
                finally:
                    store.close()

    def test_goal_mid_split_prot_trim_sensitive_attach_and_non_dominant_privacy(self):
        import copy
        from focuspet import config
        from focuspet.analyze import vlm
        from focuspet.analyze.rules import RuleSet
        from focuspet.analyze.scheduler import Scheduler
        from focuspet.capture.store import Store, day_of

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rules_p = t / "rules.yaml"
            usr_p = t / "user_rules.yaml"
            rules_p.write_text(
                """
version: 1
volatile: []
rules:
  - id: r_code
    when: {proc: [Code.exe]}
    then: {category: deep_work, weight: 0.95, activity: 写代码}
  - id: r_pay
    when: {title_contains: [支付]}
    then: {category: unknown, weight: 0.70, sensitive: true, activity: 敏感窗口}
  - id: r_edge
    when: {proc: [msedge.exe]}
    then: {category: shallow_work, weight: 0.45, activity: 浏览网页}
""",
                encoding="utf-8",
            )
            rs = RuleSet(rules_p, user_path=usr_p)
            # 1) 任意命中敏感规则优先于更高权重非敏感规则
            self.assertTrue(rs.classify("Code.exe", "支付宝收银台").sensitive)
            self.assertTrue(rs.classify_default_only("Code.exe", "支付宝收银台").sensitive)

            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["mode"] = "local"
            cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            cfg["analyze"]["model"] = "qwen2-vl"
            with (
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "DATA", t),
                patch.object(config, "USER_RULES_PATH", usr_p),
            ):
                store = Store(t / "r5.db")
                try:
                    t0 = int(datetime(2026, 11, 20, 14, 0).timestamp())
                    day = day_of(t0)

                    # 2) 中途声明目标：前半段 on_task=None，后半段 on_task=True，不合并吞掉
                    store.set_goal("写论文", ts=t0 + 300, kind="work")
                    for s in range(0, 600, 15):
                        store.insert_sample(t0 + s, "Code.exe", "thesis.md", None, None)
                    sched = Scheduler(cfg, store, rs)
                    sched.process_window(t0, t0 + 600)
                    blks = sched.rebuild(day)
                    work_blks = [b for b in blks if b["category"] == "deep_work"]
                    self.assertEqual(len(work_blks), 2)
                    self.assertIsNone(work_blks[0]["on_task"])
                    self.assertEqual(work_blks[1]["on_task"], 1)

                    # 3) process_window 直接调用时扣除库中已有 manual 区间，不写入重叠双行
                    t1 = t0 + 1800
                    for s in range(0, 300, 15):
                        store.insert_sample(t1 + s, "Code.exe", "app.py", None, None)
                    store.insert_analysis("m1", [{
                        "start_ts": t1 + 60, "end_ts": t1 + 180, "category": "learning",
                        "activity": "人工修正：学习", "on_task": 1, "confidence": 1.0,
                        "evidence": "人工", "source": "manual",
                    }])
                    sched.process_window(t1, t1 + 300)
                    win_rows = store.analysis_window(t1, t1 + 300)
                    for i_a in range(len(win_rows)):
                        for i_b in range(i_a + 1, len(win_rows)):
                            self.assertFalse(
                                int(win_rows[i_a]["start_ts"]) < int(win_rows[i_b]["end_ts"])
                                and int(win_rows[i_b]["start_ts"]) < int(win_rows[i_a]["end_ts"])
                            )

                    # 4) 事后复核/目标匹配：非主导采样命中新增个人规则或敏感词时，整块绝不发给 VLM
                    t2 = t0 + 3600
                    shot_p = t / "shots" / "s1.jpg"
                    shot_p.parent.mkdir(parents=True, exist_ok=True)
                    shot_p.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 32)
                    for s in range(0, 180, 15):
                        store.insert_sample(t2 + s, "msedge.exe", "普通页面", "shots/s1.jpg" if s == 15 else None, None)
                    for s in range(180, 240, 15):
                        store.insert_sample(t2 + s, "msedge.exe", "私人笔记页面", "shots/s1.jpg", None)
                    store.replace_blocks(day, [{
                        "start_ts": t2, "end_ts": t2 + 240, "category": "shallow_work",
                        "activity": "浏览网页", "on_task": 1, "confidence": 0.45,
                    }])
                    rs.upsert_user_rule("msedge.exe", "deep_work", keyword="私人笔记")
                    with (
                        patch.object(vlm, "analyze", side_effect=AssertionError("含个人规则非主导样本绝不应调 VLM")),
                        patch.object(vlm, "match_goal", side_effect=AssertionError("含个人规则非主导样本绝不应调 match_goal")),
                    ):
                        self.assertEqual(sched.review_low_confidence(day), 0)
                        self.assertEqual(sched.match_goal(day), 0)

                    # 5) attach_shots 绝不给敏感段挂相邻截图
                    sens_segs = [{"start_ts": t2, "end_ts": t2 + 120, "category": "unknown",
                                  "activity": "敏感窗口（不记录细节）", "source": "sensitive", "shot_ref": None}]
                    aggregate.attach_shots(sens_segs, store.samples(t2, t2 + 240))
                    self.assertIsNone(sens_segs[0]["shot_ref"])
                finally:
                    store.close()

    def test_concurrent_manual_protection_cross_window_goal_tracked_and_golden_cleanup(self):
        import copy
        import os
        import time
        from focuspet import config, goalkind, maintenance
        from focuspet.analyze import golden, vlm
        from focuspet.analyze.rules import RuleSet
        from focuspet.analyze.scheduler import Scheduler
        from focuspet.capture.store import Store, day_of
        from focuspet.report import render

        # 1) goalkind 优先学习词（避免「学习游戏开发」被误判休闲）
        self.assertEqual(goalkind.guess("学习游戏开发"), "study")
        self.assertEqual(goalkind.guess("晚上放松玩游戏"), "leisure")

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rules_p = t / "rules.yaml"
            usr_p = t / "user_rules.yaml"
            rules_p.write_text(
                """
version: 1
volatile: []
rules:
  - id: r_edge
    when: {proc: [msedge.exe]}
    then: {category: shallow_work, weight: 0.45, activity: 浏览网页}
""",
                encoding="utf-8",
            )
            rs = RuleSet(rules_p, user_path=usr_p)
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["mode"] = "local"
            cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            cfg["analyze"]["model"] = "qwen2-vl"
            with (
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "DATA", t),
                patch.object(config, "SHOTS", t / "shots"),
                patch.object(config, "USER_RULES_PATH", usr_p),
            ):
                store = Store(t / "r6.db")
                try:
                    t0 = int(datetime(2026, 11, 20, 10, 0).timestamp())
                    day = day_of(t0)
                    sched = Scheduler(cfg, store, rs)

                    # 2) 跨窗口保护段（10:02-10:14）在批次变更为 5 分钟后仍被 10:10-10:15 窗口识别保护
                    store.insert_analysis("old15", [{
                        "start_ts": t0 + 120, "end_ts": t0 + 840, "category": "deep_work",
                        "activity": "人工修正：深度工作", "on_task": 1, "confidence": 1.0,
                        "evidence": "人工", "source": "manual",
                    }])
                    shot_p = t / "shots" / "u1.jpg"
                    shot_p.parent.mkdir(parents=True, exist_ok=True)
                    shot_p.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 32)
                    for s in range(600, 900, 15):
                        store.insert_sample(t0 + s, "WeirdApp.exe", "未知窗口", "shots/u1.jpg" if s == 630 else None, None)

                    sent_ts = []

                    def fake_analyze(_cfg, batch):
                        sent_ts.extend(ts for ts, _, _ in batch["timeline"])
                        return ([{
                            "start_ts": t0 + 840, "end_ts": t0 + 900, "category": "learning",
                            "confidence": 0.9, "activity": "学习", "evidence": "ok",
                        }], None)

                    with patch.object(vlm, "analyze", side_effect=fake_analyze):
                        sched.process_window(t0 + 600, t0 + 900)
                    # [10:10, 10:14) 落在跨窗口人工段内，绝不能出现在 VLM timeline 中
                    self.assertTrue(all(ts >= t0 + 840 for ts in sent_ts))

                    # 3) review_low_confidence 耗时期间并发写入人工纠错，模型返回绝不可覆盖 manual
                    t_rev = t0 + 3600
                    store.insert_analysis("low1", [{
                        "start_ts": t_rev, "end_ts": t_rev + 300, "category": "shallow_work",
                        "activity": "浏览网页", "on_task": 1, "confidence": 0.45,
                        "evidence": "规则", "source": "rules",
                    }])
                    store.replace_blocks(day, [{
                        "start_ts": t_rev, "end_ts": t_rev + 300, "category": "shallow_work",
                        "activity": "浏览网页", "on_task": 1, "confidence": 0.45,
                    }])
                    store.insert_sample(t_rev + 30, "msedge.exe", "普通页面", "shots/u1.jpg", None)

                    def slow_vlm_with_concurrent_manual(_cfg, batch):
                        # 模拟 VLM 请求在途期间用户在界面手动改成了 deep_work
                        store.set_block_category_by_range(day, t_rev, t_rev + 300, "deep_work", source="manual")
                        return ([{
                            "start_ts": t_rev, "end_ts": t_rev + 300, "category": "entertainment",
                            "confidence": 0.95, "activity": "模型改娱乐", "evidence": "vlm",
                        }], None)

                    with patch.object(vlm, "analyze", side_effect=slow_vlm_with_concurrent_manual):
                        changed = sched.review_low_confidence(day)
                    self.assertEqual(changed, 0)
                    self.assertEqual(store.block_by_range(day, t_rev, t_rev + 300)["category"], "deep_work")

                    # 4) 声明目标但全天只有 life/system/unknown 块时，goal_tracked 仍为 True；
                    #    且前一天无目标时 prev_focus=None（绝不错误对比为「多 4 小时」）
                    day_g = "2026-11-22"
                    prev_g = "2026-11-21"
                    tg0 = int(datetime(2026, 11, 22, 9, 0).timestamp())
                    tp0 = int(datetime(2026, 11, 21, 9, 0).timestamp())
                    store.replace_blocks(prev_g, [{
                        "start_ts": tp0, "end_ts": tp0 + 7200, "category": "deep_work",
                        "activity": "写代码", "on_task": None, "confidence": 0.9,
                    }])
                    store.set_goal("写论文", ts=tg0, kind="work")
                    store.replace_blocks(day_g, [{
                        "start_ts": tg0, "end_ts": tg0 + 1800, "category": "life",
                        "activity": "聊天", "on_task": None, "confidence": 0.8,
                    }])
                    d_col = render.collect(store, day_g)
                    self.assertTrue(d_col["metrics"]["goal_tracked"])
                    self.assertIsNone(d_col["prev_focus"])

                    # 5) 校准归档图纳入 clean_golden_shots 保留期清理，清除校准时自动删无引用归档图
                    gpath = t / "golden.json"
                    res_g = golden.upsert_label(
                        store, rs, day, t_rev, t_rev + 300, "deep_work", True, "归档测试",
                        golden_path=gpath, meta={"shot_ref": "shots/u1.jpg"}, is_protected=True,
                    )
                    self.assertTrue(res_g["shot_archived"])
                    arch_files = list((t / "golden_shots").glob("*"))
                    self.assertEqual(len(arch_files), 1)
                    # 清空校准后自动删除无引用归档图
                    golden.upsert_label(
                        store, rs, day, t_rev, t_rev + 300, "", None, "",
                        golden_path=gpath, is_protected=False,
                    )
                    self.assertEqual(list((t / "golden_shots").glob("*")), [])
                    # 超过保留天数的归档图被 clean_golden_shots 清理
                    old_arch = t / "golden_shots" / "2026-01-01_1_2.jpg"
                    old_arch.write_bytes(b"old")
                    old_ts = time.time() - 10 * 86400
                    os.utime(old_arch, (old_ts, old_ts))
                    removed_n, _ = maintenance.clean_golden_shots(7)
                    self.assertEqual(removed_n, 1)
                    self.assertFalse(old_arch.exists())
                finally:
                    store.close()

    def test_r6_on_task_boundary_null_sql_reclassify_and_goalkind_work(self):
        from focuspet import goalkind
        from focuspet.analyze import vlm
        from focuspet.analyze.rules import RuleSet
        from focuspet.main import _cmd_reclassify

        # 1) goalkind 工作词优先于休闲词（避免「游戏开发」误判为休闲）
        self.assertEqual(goalkind.guess("游戏开发"), "work")
        self.assertEqual(goalkind.guess("游戏引擎重构"), "work")

        # 2) <60s 短段不得跨 on_task=None 与 on_task=1 的目标边界被吸收
        segs = [
            {"start_ts": _ts(10, 0), "end_ts": _ts(10, 15), "category": "deep_work",
             "on_task": None, "confidence": 0.9},
            {"start_ts": _ts(10, 15), "end_ts": _ts(10, 15, 30), "category": "shallow_work",
             "on_task": 1, "confidence": 0.8},
            {"start_ts": _ts(10, 15, 30), "end_ts": _ts(10, 30), "category": "deep_work",
             "on_task": 1, "confidence": 0.9},
        ]
        merged = aggregate.merge_segments(segs, gap=180, min_len=60)
        self.assertEqual(len(merged), 2)
        self.assertIsNone(merged[0]["on_task"])
        self.assertEqual(merged[0]["end_ts"], _ts(10, 15))
        self.assertEqual(merged[1]["on_task"], 1)
        self.assertEqual(merged[1]["start_ts"], _ts(10, 15))

        # 3) SQL NULL source/activity 行不被受保护 DELETE 漏删；_cmd_reclassify 不调 VLM 且保留新生成 user_rules/sensitive
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            day = "2026-11-20"
            usr_p = t / "user_rules.yaml"
            rules_p = t / "rules.yaml"
            rules_p.write_text(
                """
version: 1
rules:
  - id: r_pay
    when: {title_contains: [支付]}
    then: {category: unknown, weight: 0.7, sensitive: true, activity: 敏感窗口}
""",
                encoding="utf-8",
            )
            rs = RuleSet(rules_p, user_path=usr_p)
            rs.upsert_user_rule("MyHabit.exe", "deep_work", keyword="")
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["mode"] = "local"
            cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            cfg["analyze"]["model"] = "qwen2-vl"
            with (
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "RULES_PATH", rules_p),
                patch.object(config, "USER_RULES_PATH", usr_p),
            ):
                store = Store(t / "null_recl.db")
                try:
                    t0 = _ts(9, 0)
                    # 手动插入 source=NULL, activity=NULL 的旧分析行
                    store._exec(
                        "INSERT INTO analysis(date, batch_id, start_ts, end_ts, category, activity, on_task, confidence, evidence, source, created_ts) "
                        "VALUES(?, 'legacy', ?, ?, 'shallow_work', NULL, NULL, 0.5, '', NULL, ?)",
                        (day, t0, t0 + 300, t0),
                    )
                    store.restore_analysis_preserving_locked(t0, t0 + 300, [])
                    self.assertEqual(store.analysis_window(t0, t0 + 300), [])

                    # 采样包含个人规则段、敏感段、未知段，以及旧的 manual 段
                    store.bulk_insert_samples([
                        (t0 + 10, "MyHabit.exe", "专注中", None, None, 0, 0, 1),
                        (t0 + 120, "MyHabit.exe", "专注中", None, None, 0, 0, 1),
                        (t0 + 300, "msedge.exe", "微信支付页面", None, None, 0, 0, 1),
                        (t0 + 360, "msedge.exe", "微信支付页面", None, None, 0, 0, 1),
                        (t0 + 600, "Mystery.exe", "未知应用", None, None, 0, 0, 1),
                        (t0 + 660, "Mystery.exe", "未知应用", None, None, 0, 0, 1),
                    ])
                    store.insert_analysis("man", [{
                        "start_ts": t0 + 1200, "end_ts": t0 + 1500, "category": "learning",
                        "activity": "人工修正：学习", "on_task": None, "confidence": 1.0,
                        "evidence": "人工", "source": "manual",
                    }])
                    with patch.object(vlm, "analyze", side_effect=AssertionError("--reclassify 绝不能调用 VLM")):
                        _cmd_reclassify(cfg, store, day)
                    srcs = {r["source"] for r in store.analyses(day)}
                    self.assertIn("manual", srcs)
                    self.assertIn("user_rules", srcs)
                    self.assertIn("sensitive", srcs)
                finally:
                    store.close()

    def test_r7_fill_unknowns_batch_shrink_rebuild_lock_and_consuming_boundary(self):
        import time as _time
        from focuspet.analyze import vlm
        from focuspet.analyze.rules import RuleSet
        from focuspet.capture.store import day_bounds, day_of

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            usr_p = t / "user_rules.yaml"
            rules_p = t / "rules.yaml"
            rules_p.write_text(
                """
version: 1
rules:
  - id: r_game
    when: {proc: [Game.exe]}
    then: {category: entertainment, weight: 0.9, activity: 玩游戏}
""",
                encoding="utf-8",
            )
            rs = RuleSet(rules_p, user_path=usr_p)
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["mode"] = "local"
            cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            cfg["analyze"]["model"] = "qwen2-vl"
            cfg["analyze"]["batch_minutes"] = 5

            with (
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "DATA", t),
                patch.object(config, "USER_RULES_PATH", usr_p),
            ):
                store = Store(t / "r7.db")
                try:
                    now = int(_time.time())
                    day = day_of(now)
                    d_start, _ = day_bounds(day)
                    # 1) 15 分钟旧 unknown 行（840 秒）在批次切为 5 分钟后执行 fill_unknowns，尾部采样绝不截断丢失
                    ws = max(d_start, now - 3600)
                    ws = d_start + ((ws - d_start) // 900) * 900
                    shot_p = t / "shots" / "f1.jpg"
                    shot_p.parent.mkdir(parents=True, exist_ok=True)
                    shot_p.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 32)
                    store.bulk_insert_samples([
                        (ws + s, "WeirdApp.exe", "未知任务", "shots/f1.jpg" if s % 300 == 15 else None, None, 0, 0, 1)
                        for s in range(0, 840, 15)
                    ])
                    store.insert_analysis("old15", [{
                        "start_ts": ws, "end_ts": ws + 840, "category": "unknown",
                        "activity": "未识别", "on_task": None, "confidence": 0.3,
                        "evidence": "规则", "source": "rules",
                    }])
                    store.replace_blocks(day, [{
                        "start_ts": ws, "end_ts": ws + 840, "category": "unknown",
                        "activity": "未识别", "on_task": None, "confidence": 0.3,
                    }])
                    sched = Scheduler(cfg, store, rs)

                    def fake_vlm(_cfg, batch):
                        return ([{
                            "start_ts": batch["start_ts"], "end_ts": batch["end_ts"],
                            "category": "deep_work", "activity": "识别完成",
                            "confidence": 0.9, "evidence": "ok",
                        }], None)

                    with patch.object(vlm, "analyze", side_effect=fake_vlm):
                        done = sched.fill_unknowns(hours=3, force=True)
                    self.assertGreaterEqual(done, 1)
                    after_rows = store.analysis_window(ws, ws + 840)
                    covered = sum(int(r["end_ts"]) - int(r["start_ts"]) for r in after_rows)
                    self.assertGreaterEqual(covered, 780)
                    self.assertGreaterEqual(max(int(r["end_ts"]) for r in after_rows), ws + 825)

                    # 2) rebuild 连续遭遇乐观锁版本号冲突时，放弃覆盖绝不冲掉最新人工块
                    store.replace_blocks(day, [{
                        "start_ts": ws, "end_ts": ws + 300, "category": "learning",
                        "activity": "人工修正：学习", "on_task": 1, "confidence": 1.0,
                    }])
                    with patch.object(store, "replace_blocks", return_value=False) as m_rep:
                        out_blks = sched.rebuild(day)
                    # 必须全部带 expected_version 调用，不再有无版本兜底写回
                    self.assertTrue(all(call.kwargs.get("expected_version") is not None for call in m_rep.call_args_list))
                    self.assertEqual(out_blks[0]["category"], "learning")

                    # 3) 快轨 _consuming_episode 不跨 on_task 边界合并（leisure->work 切换不继承旧 start_ts）
                    t_sw = _ts(16, 0)
                    store.set_goal("放松", ts=t_sw - 60, kind="leisure")
                    store.set_goal("写报告", ts=t_sw + 300, kind="work")
                    store.bulk_insert_samples([
                        (t_sw + s, "Game.exe", "Game", None, None, 0, 0, 1)
                        for s in range(0, 485, 5)
                    ])
                    tail = sched.live_tail_block(now=t_sw + 485)
                    self.assertIsNotNone(tail)
                    self.assertGreaterEqual(int(tail["start_ts"]), t_sw + 300)
                finally:
                    store.close()

    def test_r8_fill_unknowns_cross_start_overlap_pending_isolation_prune_and_ipc_auth(self):
        import os
        import socket
        import time as _time
        from focuspet import ipc, maintenance
        from focuspet.analyze import vlm
        from focuspet.analyze.rules import RuleSet
        from focuspet.analyze.scheduler import Scheduler
        from focuspet.capture.store import Store, day_bounds, day_of

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            usr_p = t / "user_rules.yaml"
            rules_p = t / "rules.yaml"
            rules_p.write_text("version: 1\nrules: []\n", encoding="utf-8")
            rs = RuleSet(rules_p, user_path=usr_p)
            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["mode"] = "local"
            cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            cfg["analyze"]["model"] = "qwen2-vl"
            cfg["analyze"]["batch_minutes"] = 5

            real_pending = t / "pending.jsonl"
            real_pending.write_text(
                '{"kind":"sample","ts":1700000000,"proc":"Real.exe","title":"Real"}\n',
                encoding="utf-8",
            )
            with (
                patch.object(config, "DATA", t),
                patch.object(config, "DB_PATH", t / "real.db"),
                patch.object(config, "PENDING_JSONL", real_pending),
                patch.object(config, "USER_RULES_PATH", usr_p),
            ):
                # 1) 非主库（如 demo.db）绝不消费真实 pending.jsonl
                demo_store = Store(t / "demo.db")
                try:
                    self.assertTrue(real_pending.exists())
                    self.assertEqual(demo_store.samples(1699999000, 1700001000), [])
                finally:
                    demo_store.close()

                # 2) fill_unknowns 双向扩展覆盖跨窗口起点的未锁定行，绝不残留重叠双行
                store = Store(t / "r8.db")
                try:
                    now = int(_time.time())
                    day = day_of(now)
                    d_start, _ = day_bounds(day)
                    ws_base = max(d_start, now - 3600)
                    ws_base = d_start + ((ws_base - d_start) // 900) * 900
                    shot_p = t / "shots" / "r8.jpg"
                    shot_p.parent.mkdir(parents=True, exist_ok=True)
                    shot_p.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 32)
                    # 旧 15 分钟分析行从 ws_base 到 ws_base+600（跨过 ws_base+300 边界），block unknown 从 ws_base+300 起
                    store.bulk_insert_samples([
                        (ws_base + s, "WeirdApp.exe", "未知任务", "shots/r8.jpg" if s % 300 == 15 else None, None, 0, 0, 1)
                        for s in range(0, 600, 15)
                    ])
                    store.insert_analysis("old_cross", [{
                        "start_ts": ws_base, "end_ts": ws_base + 540, "category": "unknown",
                        "activity": "未识别", "on_task": None, "confidence": 0.3,
                        "evidence": "规则", "source": "rules",
                    }])
                    store.replace_blocks(day, [{
                        "start_ts": ws_base + 300, "end_ts": ws_base + 600, "category": "unknown",
                        "activity": "未识别", "on_task": None, "confidence": 0.3,
                    }])
                    sched = Scheduler(cfg, store, rs)

                    def fake_vlm(_cfg, batch):
                        return ([{
                            "start_ts": batch["start_ts"], "end_ts": batch["end_ts"],
                            "category": "deep_work", "activity": "识别完成",
                            "confidence": 0.9, "evidence": "ok",
                        }], None)

                    with patch.object(vlm, "analyze", side_effect=fake_vlm):
                        done = sched.fill_unknowns(hours=3, force=True)
                    self.assertGreaterEqual(done, 1)
                    rows_after = sorted(
                        store.analysis_overlapping(ws_base, ws_base + 600),
                        key=lambda r: (int(r["start_ts"]), int(r["end_ts"])),
                    )
                    # 验证不存在重叠双行
                    for a, b in zip(rows_after, rows_after[1:]):
                        self.assertLessEqual(int(a["end_ts"]), int(b["start_ts"]))

                    # 3) Store.prune 同步清理过期 vlm_unknown 与 rule_conflict；clean_demo_shots 清理过期演示图目录
                    old_ts = int(_time.time()) - 40 * 86400
                    store.record_vlm_unknown([{
                        "ts": old_ts, "proc": "Old.exe", "title": "旧标题",
                        "category": "learning", "confidence": 0.8, "activity": "学习",
                    }])
                    store._exec(
                        "INSERT INTO rule_conflict(day, block_id, rule_cat, model_cat, proc, title, confidence, ts)"
                        " VALUES(?,?,?,?,?,?,?,?)",
                        ("2026-01-01", 1, "deep_work", "life", "Old.exe", "旧冲突", 0.8, old_ts),
                    )
                    store.prune(30)
                    self.assertNotIn("Old.exe", [r["proc"] for r in store.vlm_unknowns(days=3650)])
                    with store._lock:
                        cnt_rc = store.conn.execute("SELECT COUNT(*) c FROM rule_conflict").fetchone()["c"]
                    self.assertEqual(cnt_rc, 0)

                    demo_old = t / "shots-demo" / "2026-01-01"
                    demo_old.mkdir(parents=True, exist_ok=True)
                    (demo_old / "a.jpg").write_bytes(b"jpg")
                    os.utime(demo_old, (old_ts, old_ts))
                    d_rem, b_rem = maintenance.clean_demo_shots(7, base=t / "shots-demo")
                    self.assertEqual(d_rem, 1)
                    self.assertGreater(b_rem, 0)
                    self.assertFalse(demo_old.exists())
                finally:
                    store.close()

            # 4) IPC 唤醒口令认证：错误口令不触发回调，正确口令触发回调
            hits = []
            port_file = t / "ipc.port"
            with patch.object(ipc, "PORT_FILE", port_file):
                ipc.serve(lambda: hits.append(True))
                deadline = _time.time() + 2.0
                while not port_file.exists() and _time.time() < deadline:
                    _time.sleep(0.02)
                ep = ipc._read_endpoint()
                self.assertIsNotNone(ep)
                port, _nonce = ep
                with socket.create_connection(("127.0.0.1", port), timeout=1.0) as s:
                    s.sendall(b"show wrong_nonce\n")
                _time.sleep(0.15)
                self.assertEqual(hits, [])
                self.assertTrue(ipc.request_show(timeout=1.0))
                deadline2 = _time.time() + 2.0
                while not hits and _time.time() < deadline2:
                    _time.sleep(0.02)
                self.assertEqual(hits, [True])
                ipc.cleanup()
                self.assertFalse(port_file.exists())


if __name__ == "__main__":
    unittest.main()
