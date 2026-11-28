# -*- coding: utf-8 -*-
import copy
import json
import tempfile
import unittest
import urllib.request
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from focuspet import config
from focuspet.analyze import golden
from focuspet.analyze.rules import RuleSet
from focuspet.capture.store import Store
from focuspet.label_server import LabelServer
from focuspet.report import render


def _ts(hour: int, minute: int = 0) -> int:
    return int(datetime(2026, 11, 20, hour, minute, 0).timestamp())


class TestLabelServerAndReport(unittest.TestCase):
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
""",
            encoding="utf-8",
        )
        return RuleSet(path)

    def test_upsert_day_labels_and_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rs = self._make_rules(t / "rules.yaml")
            gpath = t / "golden.json"
            day = "2026-11-20"
            st, et = _ts(10, 0), _ts(10, 15)

            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "t.db")
                try:
                    store.set_goal("写本地标注", ts=_ts(9, 50), kind="work")
                    store.bulk_insert_samples([
                        (_ts(10, 1), "Code.exe", "render.py", None, None, 0, 0, 1),
                        (_ts(10, 2), "Code.exe", "render.py", None, None, 0, 0, 1),
                    ])
                    store.replace_blocks(day, [{
                        "start_ts": st, "end_ts": et, "category": "deep_work",
                        "activity": "写代码", "on_task": 1, "confidence": 0.95,
                    }])

                    # 新增条目：从 store 补齐 proc/title/goal
                    r1 = golden.upsert_label(
                        store, rs, day, st, et, "deep_work", True, "测试备注", golden_path=gpath
                    )
                    self.assertTrue(r1["ok"])
                    self.assertEqual(r1["id"], "G001")
                    self.assertEqual(r1["labeled_total"], 1)

                    dl = golden.day_labels(day, golden_path=gpath)
                    self.assertIn(f"{st}-{et}", dl)
                    self.assertEqual(dl[f"{st}-{et}"]["expected_category"], "deep_work")
                    self.assertTrue(dl[f"{st}-{et}"]["expected_on_task"])

                    # 更新已有条目与清除
                    r2 = golden.upsert_label(
                        store, rs, day, st, et, "learning", False, "改判学习", golden_path=gpath
                    )
                    self.assertEqual(r2["id"], "G001")
                    self.assertEqual(golden.day_labels(day, golden_path=gpath)[f"{st}-{et}"]["expected_category"], "learning")

                    r3 = golden.upsert_label(store, rs, day, st, et, "", None, "", golden_path=gpath)
                    self.assertEqual(r3["labeled_total"], 0)
                    self.assertEqual(golden.day_labels(day, golden_path=gpath), {})

                    # 非法类别抛错
                    with self.assertRaises(ValueError):
                        golden.upsert_label(store, rs, day, st, et, "bad_cat", None, "", golden_path=gpath)

                    # 批量导入导出文件
                    imp = t / "export.json"
                    imp.write_text(json.dumps({
                        "day": day,
                        "items": [{
                            "date": day,
                            "start_ts": st,
                            "end_ts": et,
                            "expected_category": "shallow_work",
                            "expected_on_task": True,
                            "note": "导入",
                        }],
                    }, ensure_ascii=False), encoding="utf-8")
                    res_imp = golden.import_labels(store, rs, imp, golden_path=gpath)
                    self.assertEqual(res_imp["imported"], 1)
                    self.assertEqual(res_imp["total_labeled"], 1)
                finally:
                    store.close()

    def test_label_server_http_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rs = self._make_rules(t / "rules.yaml")
            gpath = t / "golden.json"
            day = "2026-11-20"
            st, et = _ts(11, 0), _ts(11, 20)

            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "srv.db")
                srv = LabelServer(store, rs, port=0, golden_path=gpath)
                self.assertTrue(srv.start())
                try:
                    base = f"http://127.0.0.1:{srv.port}"

                    # GET /api/health
                    with urllib.request.urlopen(base + "/api/health", timeout=3) as resp:
                        h = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(h["ok"])
                        self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "*")

                    # OPTIONS /api/golden
                    req_opt = urllib.request.Request(base + "/api/golden", method="OPTIONS")
                    with urllib.request.urlopen(req_opt, timeout=3) as resp:
                        self.assertEqual(resp.status, 204)
                        self.assertEqual(resp.headers.get("Access-Control-Allow-Private-Network"), "true")

                    # POST 单条写入
                    body = json.dumps({
                        "date": day, "start_ts": st, "end_ts": et,
                        "expected_category": "entertainment", "expected_on_task": False, "note": "刷视频",
                        "meta": {"current_category": "unknown", "dominant_proc": "msedge.exe"},
                    }).encode("utf-8")
                    req_post = urllib.request.Request(
                        base + "/api/golden", data=body, method="POST",
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req_post, timeout=3) as resp:
                        res = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(res["ok"])
                        self.assertEqual(res["labeled_total"], 1)

                    # POST 批量写入 + GET 读回
                    st2, et2 = _ts(11, 20), _ts(11, 40)
                    batch = json.dumps({"items": [{
                        "date": day, "start_ts": st2, "end_ts": et2,
                        "expected_category": "deep_work", "expected_on_task": True, "note": "写测试",
                    }]}).encode("utf-8")
                    req_batch = urllib.request.Request(
                        base + "/api/golden", data=batch, method="POST",
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req_batch, timeout=3) as resp:
                        bres = json.loads(resp.read().decode("utf-8"))
                        self.assertEqual(bres["saved"], 1)
                        self.assertEqual(bres["labeled_total"], 2)

                    with urllib.request.urlopen(base + f"/api/golden?day={day}", timeout=3) as resp:
                        got = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(got["ok"])
                        self.assertEqual(len(got["labels"]), 2)
                        self.assertEqual(got["labels"][f"{st}-{et}"]["expected_category"], "entertainment")

                    # apply_to_db=False 不改 block；apply_to_db=True 同步修改 block 与 analysis
                    store.replace_blocks(day, [{
                        "start_ts": st, "end_ts": et, "category": "unknown",
                        "activity": "未知", "on_task": None, "confidence": 0.3,
                    }])
                    body_no_db = json.dumps({
                        "date": day, "start_ts": st, "end_ts": et,
                        "expected_category": "learning", "apply_to_db": False,
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        base + "/api/golden", data=body_no_db, method="POST",
                        headers={"Content-Type": "application/json"},
                    ), timeout=3) as resp:
                        r_no = json.loads(resp.read().decode("utf-8"))
                        self.assertFalse(r_no.get("db_updated", False))
                    self.assertEqual(store.blocks(day)[0]["category"], "unknown")

                    body_db = json.dumps({
                        "date": day, "start_ts": st, "end_ts": et,
                        "expected_category": "learning", "apply_to_db": True,
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        base + "/api/golden", data=body_db, method="POST",
                        headers={"Content-Type": "application/json"},
                    ), timeout=3) as resp:
                        r_yes = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(r_yes.get("db_updated"))
                    self.assertEqual(store.blocks(day)[0]["category"], "learning")
                finally:
                    srv.stop()
                    store.close()

    def test_render_day_labeling_and_demo_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rs = self._make_rules(t / "rules.yaml")
            gpath = t / "golden.json"
            reports_dir = t / "reports"
            data_dir = t / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            cfg = copy.deepcopy(config.DEFAULTS)
            day = "2026-11-20"
            st, et = _ts(14, 0), _ts(14, 30)

            with (
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "REPORTS", reports_dir),
                patch.object(config, "DATA", data_dir),
                patch.object(config, "GOLDEN_PATH", gpath),
            ):
                store = Store(t / "rep.db")
                try:
                    store.replace_blocks(day, [{
                        "start_ts": st, "end_ts": et, "category": "deep_work",
                        "activity": "写代码", "on_task": 1, "confidence": 0.95,
                        "shot_ref": "shots/2026-11-20/missing.jpg",
                    }])
                    golden.upsert_label(store, rs, day, st, et, "deep_work", True, "", golden_path=gpath)

                    # 正常日报：含标注面板、已标徽章、同时修正开关，且缺失截图不产生裂图
                    p_day = render.render_day(cfg, store, day, open_browser=False)
                    html_day = p_day.read_text(encoding="utf-8")
                    self.assertIn('<div class="lbl-box">', html_day)
                    self.assertIn("lblFixDb", html_day)
                    self.assertIn("已标·深度工作", html_day)
                    self.assertIn("截图已按保留策略清理", html_day)
                    self.assertNotIn("<img src=", html_day)
                    self.assertIn("127.0.0.1:18923/api/golden", html_day)

                    # demo.html：关闭标注控件与脚本
                    p_demo = render.render_day(cfg, store, day, open_browser=False, out_name="demo.html")
                    html_demo = p_demo.read_text(encoding="utf-8")
                    self.assertNotIn('<div class="lbl-box">', html_demo)
                    self.assertNotIn("127.0.0.1:18923", html_demo)

                    # 错位截图提示：主进程是 Code.exe，但挂了 Weixin.exe 的截图
                    shot_file = data_dir / "shots" / "2026-11-20" / "wx.jpg"
                    shot_file.parent.mkdir(parents=True, exist_ok=True)
                    shot_file.write_bytes(b"jpg")
                    store.bulk_insert_samples([
                        (st + 10, "Code.exe", "render.py", None, None, 0, 0, 1),
                    ])
                    store.replace_blocks(day, [{
                        "start_ts": st, "end_ts": et, "category": "deep_work",
                        "activity": "写代码", "on_task": 1, "confidence": 0.95,
                        "shot_ref": "shots/2026-11-20/wx.jpg",
                        "shot_ts": st + 30, "shot_proc": "Weixin.exe",
                    }])
                    p_mis = render.render_day(cfg, store, day, open_browser=False)
                    self.assertIn("非本窗口截图，标注请以左侧文字为准", p_mis.read_text(encoding="utf-8"))
                finally:
                    store.close()

    def test_corrections_apply_syncs_golden(self):
        import time
        from focuspet.capture.store import day_of
        from focuspet.judge.learn import Corrections

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rs = self._make_rules(t / "rules.yaml")
            gpath = t / "golden.json"
            now = int(time.time())
            today = day_of(now)
            st, et = now - 600, now - 300

            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "corr.db")
                try:
                    store.bulk_insert_samples([
                        (st + 10, "Unknown.exe", "MyDoc", None, None, 0, 0, 1),
                    ])
                    store.replace_blocks(today, [{
                        "start_ts": st, "end_ts": et, "category": "unknown",
                        "activity": "未识别", "on_task": None, "confidence": 0.3,
                    }])
                    bid = int(store.blocks(today)[0]["id"])
                    res = Corrections(store).apply(
                        bid, "learning", make_rule=False, ruleset=rs,
                        save_golden=True, golden_path=gpath,
                    )
                    self.assertEqual(res["new"], "learning")
                    self.assertTrue(res["golden_id"].startswith("G"))
                    self.assertEqual(store.blocks(today)[0]["category"], "learning")
                    dl = golden.day_labels(today, golden_path=gpath)
                    self.assertEqual(dl[f"{st}-{et}"]["expected_category"], "learning")
                finally:
                    store.close()


if __name__ == "__main__":
    unittest.main()
