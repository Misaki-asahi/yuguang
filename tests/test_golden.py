# -*- coding: utf-8 -*-
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from focuspet import config
from focuspet.analyze import golden
from focuspet.analyze.rules import RuleSet
from focuspet.capture.store import Store, day_of


class TestGolden(unittest.TestCase):
    def _make_rules(self, path: Path) -> RuleSet:
        path.write_text(
            """
version: 1
volatile:
  - Gemini.exe
rules:
  - id: r_code
    when: {proc: [Code.exe]}
    then: {category: deep_work, weight: 0.95, activity: 写代码}
  - id: r_gemini
    when: {proc: [Gemini.exe]}
    then: {category: learning, weight: 0.8, activity: 问AI}
  - id: r_game
    when: {proc: [Game.exe]}
    then: {category: entertainment, weight: 0.9, activity: 玩游戏}
  - id: r_mail
    when: {proc: [Outlook.exe]}
    then: {category: shallow_work, weight: 0.8, activity: 回邮件}
  - id: r_wx
    when: {proc: [Weixin.exe]}
    then: {category: life, weight: 0.7, activity: 微信聊天}
""",
            encoding="utf-8",
        )
        return RuleSet(path)

    def test_export_draft_and_overwrite_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rs = self._make_rules(t / "rules.yaml")
            now = int(time.time())
            base = now - 7200
            day = day_of(base)

            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "golden.db")
                try:
                    store.set_goal("开发测试模块", ts=base - 60, kind="work")
                    samples = [
                        (base + 10, "Code.exe", "main.py", None, None, 0, 0, 1),
                        (base + 20, "Code.exe", "main.py", None, None, 0, 0, 1),
                        (base + 610, "Gemini.exe", "Gemini", None, None, 0, 0, 1),
                        (base + 1210, "Game.exe", "Game", None, None, 0, 0, 1),
                        (base + 1810, "Unknown.exe", "Mystery", None, None, 0, 0, 1),
                        (base + 2410, "Outlook.exe", "Inbox", None, None, 0, 0, 1),
                        (base + 3010, "Weixin.exe", "Chat", None, None, 0, 0, 1),
                    ]
                    store.bulk_insert_samples(samples)
                    blocks = [
                        {"start_ts": base, "end_ts": base + 600, "category": "deep_work", "activity": "写代码", "on_task": 1, "confidence": 0.95, "shot_ref": "shots/a.jpg"},
                        {"start_ts": base + 600, "end_ts": base + 1200, "category": "learning", "activity": "问AI", "on_task": 1, "confidence": 0.8},
                        {"start_ts": base + 1200, "end_ts": base + 1800, "category": "entertainment", "activity": "玩游戏", "on_task": 0, "confidence": 0.9},
                        {"start_ts": base + 1800, "end_ts": base + 2400, "category": "unknown", "activity": "未识别", "on_task": None, "confidence": 0.3},
                        {"start_ts": base + 2400, "end_ts": base + 3000, "category": "shallow_work", "activity": "回邮件", "on_task": 1, "confidence": 0.8},
                        {"start_ts": base + 3000, "end_ts": base + 3600, "category": "life", "activity": "聊天", "on_task": None, "confidence": 0.7},
                        {"start_ts": base + 3600, "end_ts": base + 4200, "category": "gap", "activity": "未采集", "on_task": None, "confidence": 0.0},
                    ]
                    store.replace_blocks(day, blocks)

                    out_path = t / "golden.json"
                    info = golden.export_draft(store, rs, out_path=out_path, count=10, days=7)
                    self.assertEqual(info["count"], 6)  # gap 块应被排除
                    data = json.loads(out_path.read_text(encoding="utf-8"))
                    self.assertEqual(len(data["items"]), 6)
                    self.assertEqual(data["items"][0]["goal_text"], "开发测试模块")
                    self.assertTrue(any(x["is_volatile"] for x in data["items"]))

                    with self.assertRaises(FileExistsError):
                        golden.export_draft(store, rs, out_path=out_path, count=10, days=7, overwrite=False)
                finally:
                    store.close()

    def test_evaluate_metrics_and_baseline_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rs = self._make_rules(t / "rules.yaml")
            gpath = t / "golden.json"
            bpath = t / "baseline.json"

            items = [
                {
                    "id": "G001",
                    "dominant_proc": "Code.exe",
                    "dominant_title": "main.py",
                    "top_windows": [{"proc": "Code.exe", "title": "main.py", "count": 10}],
                    "goal_text": "开发",
                    "goal_kind": "work",
                    "is_volatile": False,
                    "expected_category": "deep_work",
                    "expected_on_task": True,
                },
                {
                    "id": "G002",
                    "dominant_proc": "Gemini.exe",
                    "dominant_title": "聊天",
                    "top_windows": [{"proc": "Gemini.exe", "title": "聊天", "count": 10}],
                    "goal_text": "开发",
                    "goal_kind": "work",
                    "is_volatile": True,
                    "expected_category": "entertainment",  # 规则判 learning -> 严重反向误判
                    "expected_on_task": False,
                },
                {
                    "id": "G003",
                    "dominant_proc": "Unknown.exe",
                    "dominant_title": "Doc",
                    "top_windows": [{"proc": "Unknown.exe", "title": "Doc", "count": 10}],
                    "goal_text": "",
                    "is_volatile": False,
                    "expected_category": "learning",  # 规则判 unknown
                    "expected_on_task": None,
                },
                {
                    "id": "G004",
                    "dominant_proc": "Game.exe",
                    "dominant_title": "Game",
                    "top_windows": [{"proc": "Game.exe", "title": "Game", "count": 10}],
                    "goal_text": "开发",
                    "goal_kind": "work",
                    "is_volatile": False,
                    "expected_category": "entertainment",
                    "expected_on_task": False,
                },
                {
                    "id": "G005",
                    "dominant_proc": "Code.exe",
                    "dominant_title": "unlabeled",
                    "top_windows": [],
                    "expected_category": "",
                },
            ]
            gpath.write_text(json.dumps({"items": items}, ensure_ascii=False), encoding="utf-8")

            res1 = golden.evaluate(golden_path=gpath, ruleset=rs, baseline_path=bpath, save_baseline=True)
            self.assertEqual(res1["labeled"], 4)
            self.assertEqual(res1["unlabeled"], 1)
            self.assertEqual(res1["correct"], 2)
            self.assertEqual(res1["accuracy"], 0.5)
            self.assertEqual(res1["unknown_rate"], 0.25)
            self.assertEqual(res1["severe_error_rate"], 0.25)
            self.assertEqual(res1["volatile_accuracy"], 0.0)
            self.assertTrue(res1["baseline_saved"])

            # 补一条规则修复 G003，再跑一次验证 diff
            rules_v2_path = t / "rules_v2.yaml"
            rules_v2_path.write_text(
                (t / "rules.yaml").read_text(encoding="utf-8")
                + "\n  - id: r_unknown_doc\n    when: {proc: [Unknown.exe]}\n    then: {category: learning, weight: 0.85, activity: 读文档}\n",
                encoding="utf-8",
            )
            rs2 = RuleSet(rules_v2_path)
            res2 = golden.evaluate(golden_path=gpath, ruleset=rs2, baseline_path=bpath)
            self.assertEqual(res2["accuracy"], 0.75)
            self.assertIsNotNone(res2["diff"])
            self.assertEqual(res2["diff"]["fixed_ids"], ["G003"])
            self.assertEqual(res2["diff"]["regressed_ids"], [])
            self.assertIn("精确准确率：75.0%", golden.format_report(res2))

    def test_evaluate_with_vlm_hybrid_mode(self):
        import copy
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rs = self._make_rules(t / "rules.yaml")
            gpath = t / "golden.json"
            shots_dir = t / "shots"
            shots_dir.mkdir(parents=True, exist_ok=True)
            (shots_dir / "gem.jpg").write_bytes(b"fake")

            items = [
                {
                    "id": "G001",
                    "dominant_proc": "Code.exe",
                    "dominant_title": "main.py",
                    "top_windows": [{"proc": "Code.exe", "title": "main.py", "count": 10}],
                    "shot_ref": "shots/gem.jpg",
                    "is_volatile": False,
                    "expected_category": "deep_work",
                },
                {
                    "id": "G002",
                    "dominant_proc": "Gemini.exe",
                    "dominant_title": "闲聊",
                    "top_windows": [{"proc": "Gemini.exe", "title": "闲聊", "count": 10}],
                    "shot_ref": "shots/gem.jpg",
                    "is_volatile": True,
                    "expected_category": "entertainment",
                },
                {
                    "id": "G003",
                    "dominant_proc": "Unknown.exe",
                    "dominant_title": "无图",
                    "top_windows": [{"proc": "Unknown.exe", "title": "无图", "count": 10}],
                    "shot_ref": "",
                    "is_volatile": False,
                    "expected_category": "learning",
                },
                {
                    "id": "G004",
                    "start_ts": 1764300000,
                    "end_ts": 1764300600,
                    "dominant_proc": "Gemini.exe",
                    "dominant_title": "错位图",
                    "top_windows": [{"proc": "Gemini.exe", "title": "错位图", "count": 10}],
                    "shot_ref": "shots/gem.jpg",
                    "shot_proc": "Weixin.exe",
                    "shot_ts": 1764300100,
                    "is_volatile": True,
                    "expected_category": "learning",
                },
            ]
            gpath.write_text(json.dumps({"items": items}, ensure_ascii=False), encoding="utf-8")

            calls = []

            def fake_analyze(_cfg, batch):
                calls.append(batch)
                return ([{
                    "start_ts": batch["start_ts"],
                    "end_ts": batch["end_ts"],
                    "category": "entertainment",
                    "confidence": 0.88,
                    "activity": "跟AI闲聊",
                    "evidence": "图1里在闲聊",
                }], None)

            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["model"] = "fake-vl"
            with patch.object(config, "DATA", t):
                res = golden.evaluate(
                    golden_path=gpath,
                    ruleset=rs,
                    baseline_path=t / "no_base.json",
                    cfg=cfg,
                    with_vlm=True,
                    analyze_fn=fake_analyze,
                    delay_sec=0.0,
                )
            self.assertEqual(res["mode"], "rules+vlm")
            # 只有 G002 (volatile 且有匹配截图) 触发 fake_analyze；G001 走规则，G003 无图，G004 错位图跳过
            self.assertEqual(len(calls), 1)
            self.assertEqual(res["vlm_stats"]["called"], 1)
            self.assertEqual(res["vlm_stats"]["ok"], 1)
            self.assertEqual(res["vlm_stats"]["no_shot"], 1)
            self.assertEqual(res["vlm_stats"]["shot_mismatch"], 1)
            self.assertEqual(res["correct"], 3)  # G001 + G002 + G004(退回规则 learning)

    def test_upsert_label_archives_shot_and_survives_cleanup(self):
        import copy
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rs = self._make_rules(t / "rules.yaml")
            gpath = t / "golden.json"
            orig_dir = t / "shots" / "2026-12-08"
            orig_dir.mkdir(parents=True, exist_ok=True)
            orig_file = orig_dir / "100000.jpg"
            orig_file.write_bytes(b"fake-jpeg-bytes")

            meta = {
                "dominant_proc": "Gemini.exe",
                "dominant_title": "闲聊",
                "top_windows": [{"proc": "Gemini.exe", "title": "闲聊", "count": 8}],
                "shot_ref": "shots/2026-12-08/100000.jpg",
                "shot_ts": 1765160100,
                "shot_proc": "Gemini.exe",
            }
            with patch.object(config, "DATA", t):
                res = golden.upsert_label(
                    store=None,
                    ruleset=rs,
                    date="2026-12-08",
                    start_ts=1765160000,
                    end_ts=1765160300,
                    expected_category="entertainment",
                    expected_on_task=False,
                    note="测试归档",
                    golden_path=gpath,
                    meta=meta,
                )
            self.assertTrue(res["shot_archived"])

            saved_data = json.loads(gpath.read_text(encoding="utf-8"))
            item = saved_data["items"][0]
            self.assertTrue(item["shot_ref"].startswith("golden_shots/"))
            self.assertEqual(item["orig_shot_ref"], "shots/2026-12-08/100000.jpg")
            archived_file = t / item["shot_ref"]
            self.assertTrue(archived_file.exists())

            # 模拟 7 天保留策略删除原截图
            orig_file.unlink()
            self.assertFalse(orig_file.exists())

            calls = []

            def fake_analyze(_cfg, batch):
                calls.append(batch)
                return ([{
                    "start_ts": batch["start_ts"],
                    "end_ts": batch["end_ts"],
                    "category": "entertainment",
                    "confidence": 0.9,
                    "activity": "闲聊",
                    "evidence": "归档截图可用",
                }], None)

            cfg = copy.deepcopy(config.DEFAULTS)
            cfg["analyze"]["model"] = "fake-vl"
            with patch.object(config, "DATA", t):
                self.assertEqual(golden._shot_matches_item(item), (True, ""))
                ev = golden.evaluate(
                    golden_path=gpath,
                    ruleset=rs,
                    baseline_path=t / "no_base.json",
                    cfg=cfg,
                    with_vlm=True,
                    analyze_fn=fake_analyze,
                    delay_sec=0.0,
                )
            self.assertEqual(len(calls), 1)
            self.assertEqual(ev["correct"], 1)

            # 补归档测试：手工已有未归档截图的标注条目
            orig_file.write_bytes(b"second-jpeg")
            manual_item = {
                "id": "G002",
                "date": "2026-12-08",
                "start_ts": 1765160400,
                "end_ts": 1765160700,
                "dominant_proc": "Gemini.exe",
                "shot_ref": "shots/2026-12-08/100000.jpg",
                "expected_category": "learning",
            }
            gpath.write_text(json.dumps({"items": [item, manual_item]}, ensure_ascii=False), encoding="utf-8")
            with patch.object(config, "DATA", t):
                arch = golden.archive_existing_shots(gpath)
            self.assertEqual(arch["checked"], 2)
            self.assertEqual(arch["archived"], 2)
            updated = json.loads(gpath.read_text(encoding="utf-8"))
            self.assertTrue(updated["items"][1]["shot_ref"].startswith("golden_shots/"))


if __name__ == "__main__":
    unittest.main()
