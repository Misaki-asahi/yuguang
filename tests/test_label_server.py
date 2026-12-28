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

                    # 批量导入导出文件（含勾选记住规则；连库模式下以本机 DB 真实进程为准）
                    st_imp, et_imp = _ts(11, 0), _ts(11, 15)
                    store.bulk_insert_samples([
                        (_ts(11, 1), "MyCustom.exe", "审批单 - 工具", None, None, 0, 0, 1),
                    ])
                    imp = t / "export.json"
                    usr_p = t / "user_rules.yaml"
                    rs_u = RuleSet(t / "rules.yaml", user_path=usr_p)
                    imp.write_text(json.dumps({
                        "day": day,
                        "items": [{
                            "date": day,
                            "start_ts": st_imp,
                            "end_ts": et_imp,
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
                patch.object(config, "USER_RULES_PATH", t / "user_rules.yaml"),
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

                    # 改完分类后同步更新活动文案（不再出现「深度工作 · 看视频」矛盾）
                    store.set_block_category(int(store.blocks(day)[0]["id"]), "deep_work")
                    self.assertNotEqual(store.blocks(day)[0]["activity"], "看视频")
                    self.assertIn("深度工作", store.blocks(day)[0]["activity"])

                    # 按天派生 HMAC 作用域令牌校验：2026-11-20 令牌可访问当天，跨日访问 2026-11-21 返回 403
                    from focuspet.label_server import get_day_token
                    day_tok = get_day_token(store, day)
                    self.assertIn(day_tok, h0)
                    self.assertNotIn(srv.token, h0)  # 主密钥绝不直接暴露进日报 HTML

                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden?day={day}",
                        headers={"X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_ok:
                        self.assertEqual(resp_ok.status, 200)

                    with self.assertRaises(urllib.error.HTTPError) as ctx_scope:
                        urllib.request.urlopen(urllib.request.Request(
                            f"http://127.0.0.1:{srv.port}/api/golden?day=2026-11-21",
                            headers={"X-FocusPet-Token": day_tok},
                        ), timeout=3)
                    self.assertEqual(ctx_scope.exception.code, 403)

                    # 真撤销（revert_to_orig=True）：还原 DB 分类和活动，且清空 golden 校准不虚增计数
                    rev_body = json.dumps({
                        "date": day, "start_ts": st, "end_ts": et,
                        "expected_category": "",
                        "revert_to_orig": True,
                        "orig_category": "entertainment",
                        "orig_activity": "看视频",
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=rev_body, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_rev:
                        r_rev = json.loads(resp_rev.read().decode("utf-8"))
                        self.assertTrue(r_rev.get("reverted"))
                        self.assertTrue(r_rev.get("db_updated"))
                    self.assertEqual(store.blocks(day)[0]["category"], "entertainment")
                    self.assertEqual(store.blocks(day)[0]["activity"], "看视频")

                    # P1-7：撤销原判为 unknown 的块也能真实还原 DB；且只校准符合当时目标（on_task）也能同步落库
                    st_u, et_u = _ts(11, 0), _ts(11, 20)
                    store.replace_blocks(day, [
                        {"start_ts": st, "end_ts": et, "category": "entertainment",
                         "activity": "看视频", "on_task": 0, "confidence": 0.9},
                        {"start_ts": st_u, "end_ts": et_u, "category": "unknown",
                         "activity": "未识别", "on_task": None, "confidence": 0.3},
                    ])
                    # 先改为 learning（记住原分类 unknown），重渲染后页面仍记住 data-orig-cat="unknown"
                    cal_u = json.dumps({
                        "date": day, "start_ts": st_u, "end_ts": et_u,
                        "expected_category": "learning", "apply_to_db": True,
                        "meta": {"orig_category": "unknown", "orig_activity": "未识别"},
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=cal_u, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_cu:
                        self.assertTrue(json.loads(resp_cu.read().decode("utf-8")).get("db_updated"))
                    p_mid = render.render_day(cfg, store, day, open_browser=False, ruleset=rs)
                    self.assertIn('data-orig-cat="unknown"', p_mid.read_text(encoding="utf-8"))

                    # 再撤销回 unknown
                    rev_u = json.dumps({
                        "date": day, "start_ts": st_u, "end_ts": et_u,
                        "expected_category": "", "revert_to_orig": True,
                        "orig_category": "unknown", "orig_activity": "未识别",
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=rev_u, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_ru:
                        self.assertTrue(json.loads(resp_ru.read().decode("utf-8")).get("db_updated"))
                    self.assertEqual(store.block_by_range(day, st_u, et_u)["category"], "unknown")

                    # P1-8：只改「符合当时目标」不改分类也能同步更新 DB on_task
                    ot_only = json.dumps({
                        "date": day, "start_ts": st, "end_ts": et,
                        "expected_category": "", "expected_on_task": True, "apply_to_db": True,
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=ot_only, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_ot:
                        self.assertTrue(json.loads(resp_ot.read().decode("utf-8")).get("db_updated"))
                    self.assertEqual(store.block_by_range(day, st, et)["on_task"], 1)

                    # P1-6：日级令牌禁止跨日时间戳（返回 400）及用伪造 meta.dominant_proc 写全局规则
                    bad_ts = json.dumps({
                        "date": day, "start_ts": st + 86400, "end_ts": et + 86400,
                        "expected_category": "deep_work",
                    }).encode("utf-8")
                    with self.assertRaises(urllib.error.HTTPError) as ctx_ts:
                        urllib.request.urlopen(urllib.request.Request(
                            f"http://127.0.0.1:{srv.port}/api/golden",
                            data=bad_ts, method="POST",
                            headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                        ), timeout=3)
                    self.assertEqual(ctx_ts.exception.code, 400)

                    fake_rule = json.dumps({
                        "date": day, "start_ts": st_u, "end_ts": et_u,
                        "expected_category": "deep_work", "remember_rule": True,
                        "meta": {"dominant_proc": "FakeEvil.exe", "dominant_title": "伪造进程"},
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=fake_rule, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_fr:
                        self.assertFalse(json.loads(resp_fr.read().decode("utf-8")).get("rule_saved"))

                    # 敏感段拒绝校准（返回 400），且日报不渲染敏感段校准区
                    st_s, et_s = _ts(12, 0), _ts(12, 10)
                    store.insert_analysis("sens", [{
                        "start_ts": st_s, "end_ts": et_s, "category": "unknown",
                        "activity": "敏感窗口（不记录细节）", "on_task": None, "confidence": 1.0,
                        "evidence": "敏感", "source": "sensitive",
                    }])
                    sens_body = json.dumps({
                        "date": day, "start_ts": st_s, "end_ts": et_s,
                        "expected_category": "deep_work",
                    }).encode("utf-8")
                    with self.assertRaises(urllib.error.HTTPError) as ctx_sens:
                        urllib.request.urlopen(urllib.request.Request(
                            f"http://127.0.0.1:{srv.port}/api/golden",
                            data=sens_body, method="POST",
                            headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                        ), timeout=3)
                    self.assertEqual(ctx_sens.exception.code, 400)

                    # 再次改回 deep_work 并调用 POST /api/rerender 重渲染汇总（拒绝非法日期 2026-99-99）
                    store.set_block_category(int(store.blocks(day)[0]["id"]), "deep_work")
                    with self.assertRaises(urllib.error.HTTPError) as ctx_bad_day:
                        urllib.request.urlopen(urllib.request.Request(
                            f"http://127.0.0.1:{srv.port}/api/rerender",
                            data=json.dumps({"day": "2026-99-99"}).encode("utf-8"),
                            method="POST",
                            headers={"Content-Type": "application/json", "X-FocusPet-Token": srv.token},
                        ), timeout=3)
                    self.assertEqual(ctx_bad_day.exception.code, 400)

                    # render_day 入口拒绝路径穿越参数
                    with self.assertRaises(ValueError):
                        render.render_day(cfg, store, day, open_browser=False, out_name="../evil.html")

                    req = urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/rerender",
                        data=json.dumps({"day": day}).encode("utf-8"),
                        method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    )
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        res = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(res["ok"])
                    rerendered = p0.read_text(encoding="utf-8")
                    self.assertIn("深度工作", rerendered)
                    self.assertIn("40 分钟", rerendered)

                    # 周/月报支持 as_of、未声明目标口径与 31 天月报刻度不碰撞（30 号隐藏、31 号显示）
                    from datetime import date as _date
                    from focuspet.report import summary
                    store.replace_blocks("2026-10-15", [{
                        "start_ts": int(datetime(2026, 10, 15, 9, 0).timestamp()),
                        "end_ts": int(datetime(2026, 10, 15, 10, 0).timestamp()),
                        "category": "deep_work", "activity": "写代码", "on_task": None, "confidence": 0.9,
                    }])
                    mp = summary.render_period(cfg, store, "monthly", today=_date(2026, 10, 31), open_browser=False)
                    mh = mp.read_text(encoding="utf-8")
                    self.assertIn("未统计", mh)
                    self.assertIn("10-15", mh)
                    # 10 月有 31 天：第 30 天不应打 data-show-lbl="1"，第 31 天应显示
                    self.assertNotIn('data-show-lbl="1" role="img" title="10-30', mh)
                    self.assertIn('data-show-lbl="1" role="img" title="10-31', mh)

                    # 严格当日边界：次日 +10s（原 ±60s 容差内）必须返回 400
                    from focuspet.capture.store import day_bounds
                    _, d_end = day_bounds(day)
                    cross_sec = json.dumps({
                        "date": day, "start_ts": d_end - 20, "end_ts": d_end + 10,
                        "expected_category": "deep_work",
                    }).encode("utf-8")
                    with self.assertRaises(urllib.error.HTTPError) as ctx_xday:
                        urllib.request.urlopen(urllib.request.Request(
                            f"http://127.0.0.1:{srv.port}/api/golden",
                            data=cross_sec, method="POST",
                            headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                        ), timeout=3)
                    self.assertEqual(ctx_xday.exception.code, 400)

                    # POST /api/rerender 跨日令牌必须返回 403
                    with self.assertRaises(urllib.error.HTTPError) as ctx_rr_xday:
                        urllib.request.urlopen(urllib.request.Request(
                            f"http://127.0.0.1:{srv.port}/api/rerender",
                            data=json.dumps({"day": "2026-11-21"}).encode("utf-8"),
                            method="POST",
                            headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                        ), timeout=3)
                    self.assertEqual(ctx_rr_xday.exception.code, 403)

                    # 仅保存偏好（apply_to_db=False, remember_rule=False）也必须打 is_protected=True
                    st_p, et_p = _ts(13, 0), _ts(13, 20)
                    pref_only = json.dumps({
                        "date": day, "start_ts": st_p, "end_ts": et_p,
                        "expected_category": "learning", "apply_to_db": False, "remember_rule": False,
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=pref_only, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_po:
                        self.assertTrue(json.loads(resp_po.read().decode("utf-8"))["ok"])
                    g_saved = json.loads((t / "golden.json").read_text(encoding="utf-8"))
                    po_item = next(x for x in g_saved["items"] if x["start_ts"] == st_p)
                    self.assertTrue(po_item["is_protected"])

                    # revert_to_orig 过滤恶意 orig_activity="敏感窗口：伪造"，且权威原值来自 golden.json
                    bad_rev = json.dumps({
                        "date": day, "start_ts": st, "end_ts": et,
                        "expected_category": "", "revert_to_orig": True,
                        "orig_category": "entertainment", "orig_activity": "敏感窗口：伪造",
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=bad_rev, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_br:
                        self.assertTrue(json.loads(resp_br.read().decode("utf-8"))["ok"])
                    self.assertNotIn("敏感窗口", store.block_by_range(day, st, et)["activity"])

                    # R6：权威原值校验——先校准 unknown->learning 后，伪造 orig_category="deep_work" 撤销，
                    # 仍必须还原为 golden.json 记录的真实 orig_category="unknown" 且解除 is_protected
                    cal_auth = json.dumps({
                        "date": day, "start_ts": st_u, "end_ts": et_u,
                        "expected_category": "learning", "apply_to_db": True,
                        "meta": {"orig_category": "unknown", "orig_activity": "未识别"},
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=cal_auth, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_ca:
                        self.assertTrue(json.loads(resp_ca.read().decode("utf-8"))["ok"])
                    forged_rev = json.dumps({
                        "date": day, "start_ts": st_u, "end_ts": et_u,
                        "expected_category": "", "revert_to_orig": True,
                        "orig_category": "deep_work", "orig_activity": "伪造工作",
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=forged_rev, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_frv:
                        self.assertTrue(json.loads(resp_frv.read().decode("utf-8")).get("db_updated"))
                    self.assertEqual(store.block_by_range(day, st_u, et_u)["category"], "unknown")
                    raw_after = golden.get_raw_item(day, st_u, et_u, golden_path=t / "golden.json")
                    self.assertFalse(raw_after.get("is_protected"))

                    # R6：日级令牌对多用途浏览器（msedge.exe）传空 rule_keyword 未显式确认时拒绝写入全局规则
                    store.bulk_insert_samples([
                        (st_u + 10, "msedge.exe", "视频页面 - Bilibili", None, None, 0, 0, 1),
                    ])
                    empty_kw_browser = json.dumps({
                        "date": day, "start_ts": st_u, "end_ts": et_u,
                        "expected_category": "entertainment", "remember_rule": True,
                        "rule_keyword": "", "rule_exempt": True,
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=empty_kw_browser, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_ek:
                        self.assertFalse(json.loads(resp_ek.read().decode("utf-8")).get("rule_saved"))

                    # 桌面端首次 Corrections.apply 写入 golden.json 时保留原分类 orig_category（非改后分类）
                    st_c, et_c = _ts(15, 0), _ts(15, 25)
                    store.replace_blocks(day, [
                        dict(b) for b in store.blocks(day)
                    ] + [{
                        "start_ts": st_c, "end_ts": et_c, "category": "unknown",
                        "activity": "未识别", "on_task": None, "confidence": 0.3,
                    }])
                    bid_c = int(store.block_by_range(day, st_c, et_c)["id"])
                    from focuspet.judge.learn import Corrections
                    Corrections(store).apply(
                        bid_c, "learning", make_rule=False, save_golden=True,
                        ruleset=rs, golden_path=t / "golden.json", day=day, block_range=(st_c, et_c),
                    )
                    dl_c = golden.day_labels(day, golden_path=t / "golden.json")[f"{st_c}-{et_c}"]
                    self.assertEqual(dl_c["orig_category"], "unknown")
                    self.assertEqual(dl_c["expected_category"], "learning")

                    # import_labels 跳过敏感段/跨日项，标记 is_protected=True，且不盲信伪造 meta.dominant_proc
                    imp_file = t / "imp.json"
                    imp_file.write_text(json.dumps({"items": [
                        {"date": day, "start_ts": st_s, "end_ts": et_s, "expected_category": "deep_work"},
                        {"date": day, "start_ts": d_end - 10, "end_ts": d_end + 30, "expected_category": "deep_work"},
                        {"date": day, "start_ts": st_c, "end_ts": et_c, "expected_category": "deep_work",
                         "remember_rule": True, "meta": {"dominant_proc": "ForgedEvil.exe", "dominant_title": "bad"}},
                    ]}), encoding="utf-8")
                    imp_res = golden.import_labels(store, rs, imp_file, golden_path=t / "golden_imp.json")
                    self.assertEqual(imp_res["imported"], 1)
                    self.assertEqual(imp_res["rules_saved"], 0)
                    imp_saved = json.loads((t / "golden_imp.json").read_text(encoding="utf-8"))["items"][0]
                    self.assertTrue(imp_saved["is_protected"])

                    # R6 收口回归 1：未认证或伪造 Token 的 POST 在解析正文/检查 Content-Type 前直接返 401
                    with self.assertRaises(urllib.error.HTTPError) as ctx_unauth:
                        urllib.request.urlopen(urllib.request.Request(
                            f"http://127.0.0.1:{srv.port}/api/golden",
                            data=b"not-json-body", method="POST",
                            headers={"Content-Type": "text/plain", "X-FocusPet-Token": "d1_2026-11-20_forged"},
                        ), timeout=3)
                    self.assertEqual(ctx_unauth.exception.code, 401)

                    # R6 收口回归 2：首次 HTTP 校准伪造 meta.orig_category 不得污染权威原值（以 DB 真值为准）
                    st_f, et_f = _ts(16, 0), _ts(16, 20)
                    store.replace_blocks(day, [
                        dict(b) for b in store.blocks(day)
                    ] + [{
                        "start_ts": st_f, "end_ts": et_f, "category": "entertainment",
                        "activity": "刷短视频", "on_task": 0, "confidence": 0.9,
                    }])
                    forged_meta_cal = json.dumps({
                        "date": day, "start_ts": st_f, "end_ts": et_f,
                        "expected_category": "learning", "apply_to_db": True,
                        "meta": {"orig_category": "deep_work", "orig_activity": "伪造深度工作"},
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=forged_meta_cal, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_fm:
                        self.assertTrue(json.loads(resp_fm.read().decode("utf-8"))["ok"])
                    raw_fm = golden.get_raw_item(day, st_f, et_f, golden_path=t / "golden.json")
                    self.assertEqual(raw_fm["orig_category"], "entertainment")
                    self.assertEqual(raw_fm["orig_activity"], "刷短视频")

                    # R6 收口回归 3：日级令牌即便携带 confirm_whole_app=True 也严禁写多用途浏览器空关键词规则
                    confirm_bypass = json.dumps({
                        "date": day, "start_ts": st_u, "end_ts": et_u,
                        "expected_category": "entertainment", "remember_rule": True,
                        "rule_keyword": "", "confirm_whole_app": True,
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=confirm_bypass, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_cb:
                        self.assertFalse(json.loads(resp_cb.read().decode("utf-8")).get("rule_saved"))

                    # R6 收口回归 4：批量 POST 返回 item_db_updated 逐项布尔列表
                    batch_body = json.dumps({"items": [
                        {"date": day, "start_ts": st_f, "end_ts": et_f,
                         "expected_category": "deep_work", "apply_to_db": True},
                        {"date": day, "start_ts": _ts(16, 30), "end_ts": _ts(16, 40),
                         "expected_category": "learning", "apply_to_db": True},
                    ]}).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=batch_body, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as resp_b:
                        rb = json.loads(resp_b.read().decode("utf-8"))
                        self.assertEqual(rb.get("item_db_updated"), [True, False])

                    # R6 收口回归 5：_archive_shot 刷新归档图 mtime（老图归档不立删）+ detach_golden_shot_ref 清理日报引用
                    import os
                    import time as _time
                    old_shot = data_dir / "shots" / day / "old_src.jpg"
                    old_shot.parent.mkdir(parents=True, exist_ok=True)
                    old_shot.write_bytes(b"\xff\xd8\xff\xe0" + b"1" * 16)
                    old_t = _time.time() - 30 * 86400
                    os.utime(old_shot, (old_t, old_t))
                    arch_item = {"date": day, "start_ts": st_f, "end_ts": et_f, "shot_ref": f"shots/{day}/old_src.jpg"}
                    self.assertTrue(golden._archive_shot(arch_item))
                    arch_rel = arch_item["shot_ref"]
                    arch_abs = data_dir / arch_rel
                    self.assertTrue(arch_abs.exists())
                    self.assertGreater(_time.time() - arch_abs.stat().st_mtime, -5)
                    self.assertLess(_time.time() - arch_abs.stat().st_mtime, 60)

                    rep_html = reports_dir / f"{day}.html"
                    rep_html.write_text(
                        f'<div><img src="../{arch_rel}" alt="x"><p class="shot-cap">图注</p></div>',
                        encoding="utf-8",
                    )
                    self.assertEqual(maintenance.detach_golden_shot_ref(arch_abs.name), 1)
                    rep_after = rep_html.read_text(encoding="utf-8")
                    self.assertNotIn(arch_abs.name, rep_after)
                    self.assertNotIn("shot-cap", rep_after)
                    self.assertIn("截图已按保留策略清理", rep_after)

                    # R7 收口回归：清空校准删归档图时自动断开旧日报引用 + 批量矛盾撤销仍解除 is_protected
                    st_r7, et_r7 = _ts(17, 0), _ts(17, 20)
                    store.replace_blocks(day, [
                        dict(b) for b in store.blocks(day)
                    ] + [{
                        "start_ts": st_r7, "end_ts": et_r7, "category": "unknown",
                        "activity": "未识别", "on_task": None, "confidence": 0.3,
                    }])
                    g_r7 = t / "golden_r7.json"
                    res_r7 = golden.upsert_label(
                        store, rs, day, st_r7, et_r7, "learning", True, "带图备注",
                        golden_path=g_r7, meta={"shot_ref": f"shots/{day}/old_src.jpg"}, is_protected=True,
                    )
                    self.assertTrue(res_r7["shot_archived"])
                    raw_r7 = golden.get_raw_item(day, st_r7, et_r7, golden_path=g_r7)
                    arch_name_r7 = Path(raw_r7["shot_ref"]).name
                    rep_html.write_text(
                        f'<div><img src="../golden_shots/{arch_name_r7}" alt="x"><p class="shot-cap">旧归档图</p></div>',
                        encoding="utf-8",
                    )
                    # 批量撤销即便混带 apply_to_db=True 和非空 note，仍须彻底清除并断开旧日报引用
                    golden.upsert_labels_batch(
                        store, rs, [{
                            "date": day, "start_ts": st_r7, "end_ts": et_r7,
                            "expected_category": "deep_work", "note": "残留备注",
                            "apply_to_db": True, "remember_rule": True, "revert_to_orig": True,
                        }],
                        golden_path=g_r7,
                    )
                    self.assertFalse((data_dir / "golden_shots" / arch_name_r7).exists())
                    self.assertNotIn(arch_name_r7, rep_html.read_text(encoding="utf-8"))
                    raw_r7_after = golden.get_raw_item(day, st_r7, et_r7, golden_path=g_r7)
                    self.assertFalse(raw_r7_after.get("is_protected"))
                    self.assertEqual(raw_r7_after.get("expected_category"), "")
                    # 日报前端校准脚本含 fetchApi 状态码保留与 400 降级分支（告别 fetchJson 抛错死代码）
                    self.assertIn("function fetchApi(", h0)
                    self.assertIn("resp.status !== 400", h0)
                    self.assertIn("markShotBroken", h0)

                    # R8 回归 1：仅有采样、尚无 block 时调用 render_day 不再因缺少 vlm 导入抛 NameError
                    empty_day = "2026-11-22"
                    est_s = int(datetime(2026, 11, 22, 9, 0).timestamp())
                    store.bulk_insert_samples([(est_s, "Code.exe", "init.py", None, None, 0, 0, 1)])
                    p_init = render.render_day(cfg, store, empty_day, open_browser=False, ruleset=rs)
                    self.assertIn("刚开始记录", p_init.read_text(encoding="utf-8"))

                    # R8 回归 2：日级令牌对多用途浏览器提交 1 字符或与真实标题无关关键词必须拒绝写规则
                    bad_kw_1 = json.dumps({
                        "date": day, "start_ts": st_u, "end_ts": et_u,
                        "expected_category": "entertainment", "remember_rule": True,
                        "rule_keyword": "e", "rule_exempt": True,
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=bad_kw_1, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as r_bk1:
                        self.assertFalse(json.loads(r_bk1.read().decode("utf-8")).get("rule_saved"))

                    bad_kw_unmatched = json.dumps({
                        "date": day, "start_ts": st_u, "end_ts": et_u,
                        "expected_category": "entertainment", "remember_rule": True,
                        "rule_keyword": "完全不在标题里",
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=bad_kw_unmatched, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as r_bk2:
                        self.assertFalse(json.loads(r_bk2.read().decode("utf-8")).get("rule_saved"))

                    # R8 回归 3：无变更点击不误把规则块锁成 manual；撤销原 user_rules 块保留 user_rules 来源；
                    #           点回「不标」（revert_on_task=True）真还原 DB on_task 与来源
                    st_ur, et_ur = _ts(18, 0), _ts(18, 20)
                    store.insert_analysis("ur1", [{
                        "start_ts": st_ur, "end_ts": et_ur, "category": "learning",
                        "activity": "（个人习惯）", "on_task": 1, "confidence": 1.0,
                        "evidence": "个人规则", "source": "user_rules",
                    }])
                    store.replace_blocks(day, [
                        dict(b) for b in store.blocks(day)
                    ] + [{
                        "start_ts": st_ur, "end_ts": et_ur, "category": "learning",
                        "activity": "（个人习惯）", "on_task": 1, "confidence": 1.0,
                    }])
                    noop_body = json.dumps({
                        "date": day, "start_ts": st_ur, "end_ts": et_ur,
                        "expected_category": "learning", "apply_to_db": True,
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=noop_body, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as r_np:
                        self.assertFalse(json.loads(r_np.read().decode("utf-8")).get("db_updated"))
                    self.assertEqual(store.analysis_overlapping(st_ur, et_ur)[0]["source"], "user_rules")

                    # 显式改分类后撤销，原 user_rules 来源必须完整保留而非退成 rules
                    chg_ur = json.dumps({
                        "date": day, "start_ts": st_ur, "end_ts": et_ur,
                        "expected_category": "deep_work", "apply_to_db": True,
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=chg_ur, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as r_cu:
                        self.assertTrue(json.loads(r_cu.read().decode("utf-8")).get("db_updated"))
                    self.assertEqual(store.analysis_overlapping(st_ur, et_ur)[0]["source"], "manual")

                    rev_ur = json.dumps({
                        "date": day, "start_ts": st_ur, "end_ts": et_ur,
                        "expected_category": "", "revert_to_orig": True,
                    }).encode("utf-8")
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=rev_ur, method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as r_ru:
                        self.assertTrue(json.loads(r_ru.read().decode("utf-8")).get("db_updated"))
                    self.assertEqual(store.analysis_overlapping(st_ur, et_ur)[0]["source"], "user_rules")

                    # 只改 on_task -> 再点回「不标」(revert_on_task=True) 必须还原 DB on_task 与非 manual 来源
                    st_ot, et_ot = _ts(19, 0), _ts(19, 20)
                    store.insert_analysis("ot1", [{
                        "start_ts": st_ot, "end_ts": et_ot, "category": "deep_work",
                        "activity": "写代码", "on_task": 1, "confidence": 0.9,
                        "evidence": "Code.exe", "source": "rules",
                    }])
                    store.replace_blocks(day, [
                        dict(b) for b in store.blocks(day)
                    ] + [{
                        "start_ts": st_ot, "end_ts": et_ot, "category": "deep_work",
                        "activity": "写代码", "on_task": 1, "confidence": 0.9,
                    }])
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=json.dumps({
                            "date": day, "start_ts": st_ot, "end_ts": et_ot,
                            "expected_category": "", "expected_on_task": False, "apply_to_db": True,
                        }).encode("utf-8"),
                        method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as r_ot1:
                        self.assertTrue(json.loads(r_ot1.read().decode("utf-8")).get("db_updated"))
                    self.assertEqual(store.block_by_range(day, st_ot, et_ot)["on_task"], 0)
                    self.assertEqual(store.analysis_overlapping(st_ot, et_ot)[0]["source"], "manual")

                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden",
                        data=json.dumps({
                            "date": day, "start_ts": st_ot, "end_ts": et_ot,
                            "expected_category": "", "expected_on_task": None, "revert_on_task": True,
                        }).encode("utf-8"),
                        method="POST",
                        headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                    ), timeout=3) as r_ot2:
                        self.assertTrue(json.loads(r_ot2.read().decode("utf-8")).get("db_updated"))
                    self.assertEqual(store.block_by_range(day, st_ot, et_ot)["on_task"], 1)
                    self.assertEqual(store.analysis_overlapping(st_ot, et_ot)[0]["source"], "rules")

                    # R8 回归 4：超 1MB POST 请求体优雅返回 400（不发生连接重置），且热轮换令牌立即作废旧令牌
                    oversize = b"{" + b" " * (1024 * 1024 + 128) + b"}"
                    with self.assertRaises(urllib.error.HTTPError) as ctx_big:
                        urllib.request.urlopen(urllib.request.Request(
                            f"http://127.0.0.1:{srv.port}/api/golden",
                            data=oversize, method="POST",
                            headers={"Content-Type": "application/json", "X-FocusPet-Token": day_tok},
                        ), timeout=5)
                    self.assertEqual(ctx_big.exception.code, 400)

                    srv.rotate_token()
                    with self.assertRaises(urllib.error.HTTPError) as ctx_old_tok:
                        urllib.request.urlopen(urllib.request.Request(
                            f"http://127.0.0.1:{srv.port}/api/golden?day={day}",
                            headers={"X-FocusPet-Token": day_tok},
                        ), timeout=3)
                    self.assertEqual(ctx_old_tok.exception.code, 401)
                    new_day_tok = get_day_token(store, day)
                    with urllib.request.urlopen(urllib.request.Request(
                        f"http://127.0.0.1:{srv.port}/api/golden?day={day}",
                        headers={"X-FocusPet-Token": new_day_tok},
                    ), timeout=3) as r_new_tok:
                        self.assertEqual(r_new_tok.status, 200)

                    # R8 回归 5：import_labels 遇非法非数字 start_ts 跳过不炸整批；纯学习日渲染 other-stub
                    bad_imp = t / "imp_bad_ts.json"
                    bad_imp.write_text(json.dumps({"items": [
                        {"date": day, "start_ts": "not-an-int", "end_ts": "bad", "expected_category": "learning"},
                    ]}), encoding="utf-8")
                    res_bi = golden.import_labels(store, rs, bad_imp, golden_path=t / "g_bi.json")
                    self.assertEqual(res_bi["imported"], 0)

                    store.replace_blocks("2026-10-16", [{
                        "start_ts": int(datetime(2026, 10, 16, 9, 0).timestamp()),
                        "end_ts": int(datetime(2026, 10, 16, 11, 0).timestamp()),
                        "category": "learning", "activity": "看课程", "on_task": 1, "confidence": 0.9,
                    }])
                    mp2 = summary.render_period(cfg, store, "monthly", today=_date(2026, 10, 31), open_browser=False)
                    self.assertIn("other-stub", mp2.read_text(encoding="utf-8"))
                finally:
                    srv.stop()
                    store.close()


if __name__ == "__main__":
    unittest.main()
