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

                    # 批量导入导出文件（含勾选记住规则）
                    imp = t / "export.json"
                    usr_p = t / "user_rules.yaml"
                    rs_u = RuleSet(t / "rules.yaml", user_path=usr_p)
                    imp.write_text(json.dumps({
                        "day": day,
                        "items": [{
                            "date": day,
                            "start_ts": st,
                            "end_ts": et,
                            "expected_category": "shallow_work",
                            "expected_on_task": True,
                            "remember_rule": True,
                            "rule_exempt": True,
                            "note": "导入",
                            "meta": {"dominant_proc": "MyCustom.exe", "dominant_title": "审批单 - 工具"},
                        }],
                    }, ensure_ascii=False), encoding="utf-8")
                    res_imp = golden.import_labels(store, rs_u, imp, golden_path=gpath)
                    self.assertEqual(res_imp["imported"], 1)
                    self.assertEqual(res_imp["rules_saved"], 1)
                    self.assertEqual(res_imp["total_labeled"], 1)
                    hit_imp = rs_u.classify("MyCustom.exe", "审批单 - 新窗口")
                    self.assertEqual(hit_imp.category, "shallow_work")
                    self.assertTrue(hit_imp.exempt)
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
                    auth = {"X-FocusPet-Token": srv.token}
                    auth_json = {"Content-Type": "application/json", "X-FocusPet-Token": srv.token}

                    # GET /api/health（本机直连可用；公网 Origin 返回 403 且不含通配 CORS）
                    with urllib.request.urlopen(base + "/api/health", timeout=3) as resp:
                        h = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(h["ok"])
                        self.assertNotEqual(resp.headers.get("Access-Control-Allow-Origin"), "*")

                    # P0-1 安全校验：公网恶意 Origin、缺少 Token、非 JSON Content-Type 一律拒绝
                    with self.assertRaises(urllib.error.HTTPError) as ctx_origin:
                        urllib.request.urlopen(urllib.request.Request(
                            base + "/api/health", headers={"Origin": "https://evil.example"}
                        ), timeout=3)
                    self.assertEqual(ctx_origin.exception.code, 403)

                    with self.assertRaises(urllib.error.HTTPError) as ctx_tok:
                        urllib.request.urlopen(base + f"/api/golden?day={day}", timeout=3)
                    self.assertEqual(ctx_tok.exception.code, 401)

                    with self.assertRaises(urllib.error.HTTPError) as ctx_ct:
                        urllib.request.urlopen(urllib.request.Request(
                            base + "/api/golden", data=b"{}", method="POST",
                            headers={"Content-Type": "text/plain", **auth},
                        ), timeout=3)
                    self.assertEqual(ctx_ct.exception.code, 415)

                    # OPTIONS /api/golden 仅对 file:// (Origin: null) 回显 null
                    req_opt = urllib.request.Request(
                        base + "/api/golden", method="OPTIONS", headers={"Origin": "null"}
                    )
                    with urllib.request.urlopen(req_opt, timeout=3) as resp:
                        self.assertEqual(resp.status, 204)
                        self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "null")
                        self.assertIsNone(resp.headers.get("Access-Control-Allow-Private-Network"))

                    # POST 单条写入
                    body = json.dumps({
                        "date": day, "start_ts": st, "end_ts": et,
                        "expected_category": "entertainment", "expected_on_task": False, "note": "刷视频",
                        "meta": {"current_category": "unknown", "dominant_proc": "msedge.exe"},
                    }).encode("utf-8")
                    req_post = urllib.request.Request(
                        base + "/api/golden", data=body, method="POST", headers=auth_json,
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
                        base + "/api/golden", data=batch, method="POST", headers=auth_json,
                    )
                    with urllib.request.urlopen(req_batch, timeout=3) as resp:
                        bres = json.loads(resp.read().decode("utf-8"))
                        self.assertEqual(bres["saved"], 1)
                        self.assertEqual(bres["labeled_total"], 2)

                    with urllib.request.urlopen(
                        urllib.request.Request(base + f"/api/golden?day={day}", headers=auth), timeout=3
                    ) as resp:
                        got = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(got["ok"])
                        self.assertEqual(len(got["labels"]), 2)
                        self.assertEqual(got["labels"][f"{st}-{et}"]["expected_category"], "entertainment")

                    # apply_to_db=False 不改 block；apply_to_db=True 同步修改 block、on_task 与置信度
                    store.set_goal("写文档", ts=_ts(10, 50), kind="work")
                    store.replace_blocks(day, [{
                        "start_ts": st, "end_ts": et, "category": "unknown",
                        "activity": "未知", "on_task": None, "confidence": 0.3,
                    }])
                    body_no_db = json.dumps({
                        "date": day, "start_ts": st, "end_ts": et,
                        "expected_category": "learning", "apply_to_db": False,
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        base + "/api/golden", data=body_no_db, method="POST", headers=auth_json,
                    ), timeout=3) as resp:
                        r_no = json.loads(resp.read().decode("utf-8"))
                        self.assertFalse(r_no.get("db_updated", False))
                    self.assertEqual(store.blocks(day)[0]["category"], "unknown")

                    body_db = json.dumps({
                        "date": day, "start_ts": st, "end_ts": et,
                        "expected_category": "deep_work", "apply_to_db": True,
                        "remember_rule": True, "rule_exempt": True,
                        "rule_keyword": "系统课程",
                        "meta": {"dominant_proc": "LearnBrowser.exe", "dominant_title": "系统课程 - 第1课"},
                    }).encode("utf-8")
                    srv_rs = RuleSet(t / "rules.yaml", user_path=t / "srv_user_rules.yaml")
                    srv.stop()
                    srv = LabelServer(store, srv_rs, port=0, golden_path=gpath)
                    self.assertTrue(srv.start())
                    base = f"http://127.0.0.1:{srv.port}"
                    auth_json = {"Content-Type": "application/json", "X-FocusPet-Token": srv.token}
                    with urllib.request.urlopen(urllib.request.Request(
                        base + "/api/golden", data=body_db, method="POST", headers=auth_json,
                    ), timeout=3) as resp:
                        r_yes = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(r_yes.get("db_updated"))
                        self.assertTrue(r_yes.get("rule_saved"))
                    blk_after = store.blocks(day)[0]
                    self.assertEqual(blk_after["category"], "deep_work")
                    self.assertEqual(blk_after["on_task"], 1)
                    self.assertEqual(blk_after["confidence"], 1.0)
                    self.assertEqual(srv_rs.classify("LearnBrowser.exe", "系统课程 - 第2课").category, "deep_work")
                    self.assertTrue(srv_rs.classify("LearnBrowser.exe", "系统课程 - 第2课").exempt)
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
                    p_day = render.render_day(cfg, store, day, open_browser=False, ruleset=rs)
                    html_day = p_day.read_text(encoding="utf-8")
                    self.assertIn('<div class="lbl-box">', html_day)
                    self.assertIn("lblFixDb", html_day)
                    self.assertIn("已校准·深度工作", html_day)
                    self.assertIn("记住规则", html_day)
                    self.assertIn("免提醒", html_day)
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
                    p_mis = render.render_day(cfg, store, day, open_browser=False, ruleset=rs)
                    self.assertIn("非本窗口截图，校准请以左侧文字为准", p_mis.read_text(encoding="utf-8"))
                finally:
                    store.close()

    def test_corrections_apply_syncs_golden(self):
        import time
        from focuspet.capture.store import day_of
        from focuspet.judge.learn import Corrections

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            def_p = t / "rules.yaml"
            usr_p = t / "user_rules.yaml"
            rs = self._make_rules(def_p)
            rs_user = RuleSet(def_p, user_path=usr_p)
            before_default = def_p.read_text(encoding="utf-8")
            gpath = t / "golden.json"
            now = int(time.time())
            today = day_of(now)
            st, et = now - 600, now - 300
            st_other, et_other = now - 1200, now - 900

            with patch.object(config, "PENDING_JSONL", t / "pending.jsonl"):
                store = Store(t / "corr.db")
                try:
                    store.bulk_insert_samples([
                        (st + 10, "Unknown.exe", "MyDoc - App", None, None, 0, 0, 1),
                    ])
                    store.replace_blocks(today, [
                        {
                            "start_ts": st_other, "end_ts": et_other, "category": "unknown",
                            "activity": "未识别", "on_task": None, "confidence": 0.3,
                        },
                        {
                            "start_ts": st, "end_ts": et, "category": "unknown",
                            "activity": "未识别", "on_task": None, "confidence": 0.3,
                        },
                    ])
                    blocks_now = store.blocks(today)
                    bid_other = int(blocks_now[0]["id"])
                    bid = int(blocks_now[1]["id"])
                    res = Corrections(store).apply(
                        bid, "learning", make_rule=True, exempt=True, keyword="MyDoc",
                        ruleset=rs_user, save_golden=True, golden_path=gpath,
                    )
                    self.assertEqual(res["new"], "learning")
                    self.assertIsNotNone(res["rule"])
                    self.assertTrue(res["golden_id"].startswith("G"))
                    # 只改目标段，不回溯改写当天其他段，也不碰默认 rules.yaml
                    after_blocks = {int(b["id"]): b["category"] for b in store.blocks(today)}
                    self.assertEqual(after_blocks[bid], "learning")
                    self.assertEqual(after_blocks[bid_other], "unknown")
                    self.assertEqual(def_p.read_text(encoding="utf-8"), before_default)
                    self.assertTrue(usr_p.exists())
                    self.assertEqual(rs_user.classify("Unknown.exe", "MyDoc 第2节").category, "learning")
                    self.assertTrue(rs_user.classify("Unknown.exe", "MyDoc 第2节").exempt)
                    dl = golden.day_labels(today, golden_path=gpath)
                    self.assertEqual(dl[f"{st}-{et}"]["expected_category"], "learning")

                    # 历史日期纠错也应直接支持
                    yday = "2026-11-18"
                    yst, yet = _ts(9, 0) - 86400, _ts(9, 30) - 86400
                    store.replace_blocks(yday, [{
                        "start_ts": yst, "end_ts": yet, "category": "unknown",
                        "activity": "未识别", "on_task": None, "confidence": 0.3,
                    }])
                    ybid = int(store.blocks(yday)[0]["id"])
                    yres = Corrections(store).apply(
                        ybid, "shallow_work", make_rule=False, save_golden=False, day=yday
                    )
                    self.assertEqual(yres["new"], "shallow_work")
                    self.assertEqual(store.blocks(yday)[0]["category"], "shallow_work")
                finally:
                    store.close()

    def test_rerender_endpoint_nav_filter_and_shot_detach(self):
        from focuspet import maintenance

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rs = self._make_rules(t / "rules.yaml")
            reports_dir = t / "reports"
            data_dir = t / "data"
            reports_dir.mkdir(parents=True, exist_ok=True)
            data_dir.mkdir(parents=True, exist_ok=True)
            cfg = copy.deepcopy(config.DEFAULTS)
            day = "2026-11-20"
            prev_day = "2026-11-19"
            st, et = _ts(10, 0), _ts(10, 40)

            with (
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "REPORTS", reports_dir),
                patch.object(config, "DATA", data_dir),
                patch.object(config, "GOLDEN_PATH", t / "golden.json"),
            ):
                (reports_dir / f"{prev_day}.html").write_text("prev", encoding="utf-8")
                (reports_dir / "weekly-2026-W47.html").write_text("wk", encoding="utf-8")
                shot_file = data_dir / "shots" / day / "s1.jpg"
                shot_file.parent.mkdir(parents=True, exist_ok=True)
                shot_file.write_bytes(b"jpg")

                store = Store(t / "rr.db")
                srv = LabelServer(store, rs, port=0, golden_path=t / "golden.json", cfg=cfg)
                self.assertTrue(srv.start())
                try:
                    store.set_goal("写文档", ts=_ts(9, 50), kind="work")
                    store.replace_blocks(day, [{
                        "start_ts": st, "end_ts": et, "category": "entertainment",
                        "activity": "看视频", "on_task": 0, "confidence": 0.9,
                        "shot_ref": f"shots/{day}/s1.jpg", "shot_ts": st + 60, "shot_proc": "msedge.exe",
                    }])
                    p0 = render.render_day(cfg, store, day, open_browser=False, ruleset=rs)
                    h0 = p0.read_text(encoding="utf-8")
                    self.assertIn("filterBar", h0)
                    self.assertIn('id="lblFixDb" checked', h0)
                    self.assertIn("lblRerenderBtn", h0)
                    self.assertIn("lbl-kw", h0)
                    self.assertIn("最长专注", h0)
                    self.assertNotIn("恢复力", h0)
                    self.assertIn(f'href="{prev_day}.html"', h0)
                    self.assertIn('href="weekly-2026-W47.html"', h0)

                    # 清理截图引用时同步清掉紧跟的 shot-cap 图注
                    self.assertEqual(maintenance.detach_shot_refs(day), 1)
                    h_det = p0.read_text(encoding="utf-8")
                    self.assertNotIn("<img src=", h_det)
                    self.assertNotIn('class="shot-cap"', h_det)

                    # 改完分类后调用 POST /api/rerender 重渲染汇总（须带 Token，并拒绝非法日期 2026-99-99）
                    store.set_block_category(int(store.blocks(day)[0]["id"]), "deep_work")
                    with self.assertRaises(urllib.error.HTTPError) as ctx_bad_day:
                        urllib.request.urlopen(urllib.request.Request(
                            f"http://127.0.0.1:{srv.port}/api/rerender",
                            data=json.dumps({"day": "2026-99-99"}).encode("utf-8"),
                            method="POST",
                            headers={"Content-Type": "application/json", "X-FocusPet-Token": srv.token},
                        ), timeout=3)
                    self.assertEqual(ctx_bad_day.exception.code, 400)

                    req = urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/rerender",
                        data=json.dumps({"day": day}).encode("utf-8"),
                        method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": srv.token},
                    )
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        res = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(res["ok"])
                    rerendered = p0.read_text(encoding="utf-8")
                    self.assertIn("深度工作", rerendered)
                    self.assertIn("40 分钟", rerendered)

                    # 周/月报支持 as_of 与未声明目标口径（不把未统计当 0 分钟）
                    from datetime import date as _date
                    from focuspet.report import summary
                    store.replace_blocks("2026-10-15", [{
                        "start_ts": int(datetime(2026, 10, 15, 9, 0).timestamp()),
                        "end_ts": int(datetime(2026, 10, 15, 10, 0).timestamp()),
                        "category": "deep_work", "activity": "写代码", "on_task": None, "confidence": 0.9,
                    }])
                    mp = summary.render_period(cfg, store, "monthly", today=_date(2026, 10, 20), open_browser=False)
                    mh = mp.read_text(encoding="utf-8")
                    self.assertIn("未统计", mh)
                    self.assertIn("10-15", mh)
                finally:
                    srv.stop()
                    store.close()


if __name__ == "__main__":
    unittest.main()
