# -*- coding: utf-8 -*-
import copy
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from focuspet import config
from focuspet.analyze import vlm


def _ts(hour: int, minute: int = 0) -> int:
    return int(datetime(2026, 11, 20, hour, minute, 0).timestamp())


class TestVLM(unittest.TestCase):
    def test_parse_json_variants(self):
        self.assertEqual(vlm.parse_json('{"segments": []}'), {"segments": []})
        fenced = '```json\n{"segments": [{"start": "09:00"}]}\n```'
        self.assertEqual(vlm.parse_json(fenced), {"segments": [{"start": "09:00"}]})
        noisy = '好的，分析如下：{"segments": [{"start": "09:00"}]} 以上。'
        self.assertEqual(vlm.parse_json(noisy), {"segments": [{"start": "09:00"}]})
        self.assertIsNone(vlm.parse_json("完全不是JSON"))
        self.assertIsNone(vlm.parse_json(""))

    def test_validate_rules_and_tolerances(self):
        ws, we = _ts(9, 0), _ts(9, 15)
        raw = [
            # 中文别名 + ±60s 边界容差裁剪
            {
                "start": "08:59",
                "end": "09:10",
                "category": "深度工作",
                "activity": "写单元测试",
                "on_task": True,
                "confidence": 0.9,
                "evidence": "IDE 正在编辑 test_vlm.py",
            },
            # 置信度 < 0.6 降级为 unknown
            {
                "start": "09:10",
                "end": "09:16",
                "category": "learning",
                "activity": "在看文档",
                "on_task": True,
                "confidence": 0.45,
                "evidence": "画面不太清楚",
            },
            # 缺少 evidence 丢弃
            {
                "start": "09:00",
                "end": "09:05",
                "category": "deep_work",
                "confidence": 0.9,
                "evidence": "   ",
            },
            # 非法类别丢弃
            {
                "start": "09:00",
                "end": "09:05",
                "category": "hacking",
                "confidence": 0.9,
                "evidence": "测试",
            },
        ]
        segs = vlm.validate(raw, ws, we)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0]["start_ts"], ws)
        self.assertEqual(segs[0]["category"], "deep_work")
        self.assertEqual(segs[1]["end_ts"], we)
        self.assertEqual(segs[1]["category"], "unknown")

    def test_build_messages_dedup_and_thin(self):
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["analyze"]["max_tokens"] = 768
        ws = _ts(10, 0)
        timeline = []
        # 先塞 3 条连续相同窗口（应去重为 1 条），再塞 25 条不同窗口（触发抽稀）
        for i in range(3):
            timeline.append((ws + i * 5, "Code.exe", "same.py"))
        for i in range(25):
            timeline.append((ws + 30 + i * 5, "msedge.exe", f"Page {i}"))

        batch = {
            "start_ts": ws,
            "end_ts": _ts(10, 15),
            "timeline": timeline,
            "frames": [],
            "goal": "写单元测试",
            "prev": "",
            "focus": "10:00-10:15",
            "cands": "deep_work",
        }
        payload = vlm.build_messages(cfg, batch)
        self.assertEqual(payload["max_tokens"], 768)
        user_text = payload["messages"][1]["content"][0]["text"]
        self.assertEqual(user_text.count("same.py"), 1)
        self.assertIn("Page 24", user_text)

    def test_enabled_modes(self):
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["analyze"]["mode"] = "rules_only"
        self.assertFalse(vlm.enabled(cfg))

        cfg["analyze"]["mode"] = "local"
        cfg["analyze"]["endpoint"] = ""
        cfg["analyze"]["model"] = ""
        self.assertFalse(vlm.enabled(cfg))

        cfg["analyze"]["endpoint"] = "http://localhost:11434/v1"
        cfg["analyze"]["model"] = "qwen2-vl"
        self.assertTrue(vlm.enabled(cfg))

    def test_build_messages_interleaved_anchors_and_match_goal_win_hint(self):
        cfg = copy.deepcopy(config.DEFAULTS)
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            shots = t / "shots"
            shots.mkdir(parents=True, exist_ok=True)
            img_path = shots / "a.jpg"
            img_path.write_bytes(b"\xff\xd8\xff\xe0test")

            ws = _ts(11, 0)
            batch = {
                "start_ts": ws,
                "end_ts": _ts(11, 15),
                "timeline": [(ws + 10, "Antigravity.exe", "scheduler.py")],
                "frames": [
                    {"path": "shots/a.jpg", "ts": ws + 60, "proc": "Antigravity.exe", "title": "scheduler.py"},
                    {"path": "shots/missing.jpg", "ts": ws + 120, "proc": "Code.exe", "title": "missing"},
                ],
                "goal": "写阶段3",
                "prev": "",
                "focus": "11:00-11:15",
                "cands": "deep_work",
            }
            with patch.object(config, "DATA", t):
                payload = vlm.build_messages(cfg, batch)
            content = payload["messages"][1]["content"]
            # 正文 + 图1锚点 + 图1图片（缺失图跳过不留悬空锚点）
            self.assertEqual(len(content), 3)
            self.assertEqual(content[1]["type"], "text")
            self.assertIn("[图 1 | 11:01 | Antigravity.exe | scheduler.py]", content[1]["text"])
            self.assertEqual(content[2]["type"], "image_url")

        # match_goal 携带 win_hint
        captured = {}

        def fake_post(_cfg, payload):
            captured["user"] = payload["messages"][1]["content"][0]["text"]
            return '{"segments":[{"start":"11:00","end":"11:15","on_task":true}]}', None

        with patch.object(vlm, "_post", side_effect=fake_post):
            out, err = vlm.match_goal(
                cfg,
                "2026-11-20",
                "写阶段3",
                [{"start_ts": _ts(11, 0), "end_ts": _ts(11, 15), "category": "deep_work",
                  "activity": "在AI IDE里干活", "win_hint": "Antigravity.exe:focuspet"}],
            )
        self.assertIsNone(err)
        self.assertEqual(len(out), 1)
        self.assertIn("[Antigravity.exe:focuspet]", captured["user"])

    def test_privacy_local_hard_block_min_conf_and_bool_parsing(self):
        # P0-2: 全本地隐私档硬拦截云端 endpoint
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["privacy"]["mode"] = "local"
        cfg["analyze"]["mode"] = "cloud"
        cfg["analyze"]["endpoint"] = "https://open.bigmodel.cn/api/paas/v4"
        cfg["analyze"]["model"] = "glm-4v-flash"
        self.assertFalse(vlm.enabled(cfg))
        txt, err = vlm._post(cfg, {"messages": []})
        self.assertIsNone(txt)
        self.assertIn("本地模式", err or "")

        # 本机回环地址允许启用
        cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
        self.assertTrue(vlm.enabled(cfg))

        # meta_only 同样硬拦截
        cfg["privacy"]["mode"] = "meta_only"
        self.assertFalse(vlm.enabled(cfg))
        txt2, err2 = vlm._post(cfg, {"messages": []})
        self.assertIsNone(txt2)
        self.assertIn("只记元数据", err2 or "")

        # validate 尊重 min_conf 参数，且 match_goal 严格解析布尔值（"false" 不能被转成 True）
        ws, we = _ts(12, 0), _ts(12, 15)
        segs = vlm.validate(
            [{"start": "12:00", "end": "12:15", "category": "deep_work",
              "confidence": 0.7, "evidence": "写代码", "on_task": "false"}],
            ws, we, min_conf=0.8,
        )
        self.assertEqual(segs[0]["category"], "unknown")
        self.assertIs(segs[0]["on_task"], False)

        with patch.object(
            vlm, "_post",
            return_value=('{"segments":[{"start":"12:00","end":"12:15","on_task":"false"}]}', None),
        ):
            out, _ = vlm.match_goal(
                cfg, "2026-11-20", "写文档",
                [{"start_ts": ws, "end_ts": we, "category": "deep_work", "activity": "写文档"}],
            )
        self.assertEqual(len(out), 1)
        self.assertIs(out[0]["on_task"], False)

    def test_security_path_traversal_redirect_time_and_pid_reuse_and_broken_config(self):
        from focuspet.analyze import golden
        from focuspet.analyze.rules import RuleSet
        from focuspet.capture import win as winmod

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            shots = t / "shots"
            shots.mkdir(parents=True, exist_ok=True)
            valid_img = shots / "ok.jpg"
            valid_img.write_bytes(b"\xff\xd8\xff")
            secret = t / "secret.txt"
            secret.write_text("TOP_SECRET", encoding="utf-8")

            with patch.object(config, "DATA", t):
                self.assertIsNotNone(vlm.safe_data_image_path("shots/ok.jpg"))
                # 路径穿越、绝对路径、非白名单目录与非法后缀一律拒绝
                self.assertIsNone(vlm.safe_data_image_path("../secret.txt"))
                self.assertIsNone(vlm.safe_data_image_path(str(valid_img)))
                self.assertIsNone(vlm.safe_data_image_path("secret.txt"))
                # golden 评测拦截越界 shot_ref 与受保护段
                rs = RuleSet(t / "none.yaml", user_path=t / "usr.yaml")
                rs.upsert_user_rule("MyPriv.exe", "deep_work", keyword="")
                cfg = copy.deepcopy(config.DEFAULTS)
                cfg["analyze"]["mode"] = "local"
                cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
                cfg["analyze"]["model"] = "qwen2-vl"

                evil_item = {
                    "is_volatile": True, "shot_ref": str(secret),
                    "dominant_proc": "", "dominant_title": "", "top_windows": [],
                }
                r_evil = golden.predict_item_vlm(
                    evil_item, rs, cfg,
                    analyze_fn=lambda *_: (_ for _ in ()).throw(AssertionError("不应调用 VLM")),
                )
                self.assertEqual(r_evil["vlm_status"], "no_shot")

                prot_item = {
                    "is_volatile": True, "shot_ref": "shots/ok.jpg",
                    "dominant_proc": "MyPriv.exe", "dominant_title": "隐私内容",
                }
                r_prot = golden.predict_item_vlm(
                    prot_item, rs, cfg,
                    analyze_fn=lambda *_: (_ for _ in ()).throw(AssertionError("受保护段不应调用 VLM")),
                )
                self.assertEqual(r_prot["vlm_status"], "skipped_protected")

            # validate 遇非法时间 25:00 或非数字 confidence 只丢弃该段不炸整批
            ws, we = _ts(10, 0), _ts(10, 15)
            segs = vlm.validate([
                {"start": "25:00", "end": "25:10", "category": "deep_work", "confidence": 0.9, "evidence": "bad"},
                {"start": "10:00", "end": "10:05", "category": "deep_work", "confidence": "85%", "evidence": "bad_conf"},
                {"start": "10:00", "end": "10:15", "category": "deep_work", "confidence": 0.9, "evidence": "good"},
            ], ws, we)
            self.assertEqual(len(segs), 1)
            self.assertEqual(segs[0]["evidence"], "good")

            # _archive_shot 拒绝非图片文件；人工 upsert_label 写入的条目自动标记 is_protected，不被 --with-vlm 外发
            with patch.object(config, "DATA", t):
                bad_arch = {"date": "2026-11-20", "start_ts": ws, "end_ts": we, "shot_ref": "secret.txt"}
                self.assertFalse(golden._archive_shot(bad_arch))
                self.assertIsNone(bad_arch["shot_ref"])

                gpath = t / "g_prot.json"
                golden.upsert_label(
                    None, rs, "2026-11-20", ws, we, "deep_work", True, "人工标注",
                    golden_path=gpath,
                    is_protected=True,
                    meta={"dominant_proc": "Gemini.exe", "dominant_title": "私人草稿",
                          "shot_ref": "shots/ok.jpg", "is_volatile": True},
                )
                ev = golden.evaluate(
                    gpath, rs, cfg=cfg, with_vlm=True,
                    analyze_fn=lambda *_: (_ for _ in ()).throw(AssertionError("人工标注条目不应外发 VLM")),
                )
                self.assertEqual(ev["vlm_stats"]["called"], 0)
                self.assertEqual(ev["vlm_stats"]["skipped_protected"], 1)

            # _NoRedirectHandler 必须拒绝 3xx 重定向
            handler = vlm._NoRedirectHandler()
            req = vlm.urllib.request.Request("http://127.0.0.1:11434/v1/chat/completions")
            with self.assertRaises(vlm.urllib.error.HTTPError):
                handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/steal")

            # PID 复用缓存防漏判：同一 pid 的 create_time 变化时必须返回新进程名
            winmod._clear_proc_cache()

            class _FakeProc:
                def __init__(self, ct, name):
                    self._ct = ct
                    self._name = name

                def create_time(self):
                    return self._ct

                def name(self):
                    return self._name

                def parent(self):
                    return None

            with patch("psutil.Process", return_value=_FakeProc(100.0, "notepad.exe")):
                self.assertEqual(winmod._proc_name(4242), "notepad.exe")
            with patch("psutil.Process", return_value=_FakeProc(200.0, "KeePassXC.exe")):
                self.assertEqual(winmod._proc_name(4242), "KeePassXC.exe")

            # config.yaml 损坏时 fail-closed 到 meta_only
            broken_cfg = t / "broken.yaml"
            broken_cfg.write_text(":::bad: [yaml", encoding="utf-8")
            with patch.object(config, "ensure_dirs"):
                loaded = config.load(broken_cfg)
            self.assertEqual(loaded["privacy"]["mode"], "meta_only")

    def test_is_local_endpoint_fail_closed_and_elevated_proc_fallback(self):
        import socket
        from focuspet.capture import win as winmod

        # DNS 解析异常时 fail-closed 返回 False；非法端口不抛异常
        with patch.object(socket, "getaddrinfo", side_effect=OSError("dns failed")):
            self.assertFalse(vlm.is_local_endpoint("http://localhost:11434/v1"))
        self.assertFalse(vlm.is_local_endpoint("http://localhost:99999/v1"))
        self.assertTrue(vlm.is_local_endpoint("http://127.0.0.1:11434/v1"))

        # 提权敏感进程读取 create_time 报 AccessDenied 时，仍应回退取到进程名且不写缓存
        winmod._clear_proc_cache()

        class _ElevatedProc:
            def create_time(self):
                raise PermissionError("AccessDenied")

            def name(self):
                return "KeePassXC.exe"

            def parent(self):
                return None

        with patch("psutil.Process", return_value=_ElevatedProc()):
            self.assertEqual(winmod._proc_name(9991), "KeePassXC.exe")
        self.assertNotIn(9991, winmod._PROC_INFO_CACHE)

    def test_privacy_mode_whitelist_local_no_key_and_memory_toctou_shot(self):
        import os
        from PIL import Image
        from focuspet.capture.shot import Capturer

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            # 1) 非法隐私档拼写 fail-closed 为 meta_only；大写 Local 规范化为 local
            typo_cfg = t / "typo.yaml"
            typo_cfg.write_text("privacy:\n  mode: lcoal\n", encoding="utf-8")
            with patch.object(config, "ensure_dirs"):
                loaded_typo = config.load(typo_cfg)
            self.assertEqual(loaded_typo["privacy"]["mode"], "meta_only")

            bad_cfg = copy.deepcopy(config.DEFAULTS)
            bad_cfg["privacy"]["mode"] = "lcoal"
            bad_cfg["analyze"]["endpoint"] = "https://api.example.com/v1"
            bad_cfg["analyze"]["model"] = "vl"
            self.assertFalse(vlm.enabled(bad_cfg))

            # 2) 全本地/回环地址绝不附带云端 API Key Authorization 头
            local_cfg = copy.deepcopy(config.DEFAULTS)
            local_cfg["privacy"]["mode"] = "local"
            local_cfg["analyze"]["mode"] = "local"
            local_cfg["analyze"]["endpoint"] = "http://127.0.0.1:11434/v1"
            local_cfg["analyze"]["model"] = "qwen2-vl"
            captured_headers = {}

            class _FakeResp:
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def read(self):
                    return b'{"choices":[{"message":{"content":"[]"}}]}'

            class _FakeOpener:
                def open(self, req, timeout=30):
                    captured_headers.update({k.lower(): v for k, v in req.header_items()})
                    return _FakeResp()

            with (
                patch.dict(os.environ, {"FOCUSPET_KEY": "sk-secret-should-not-leak"}),
                patch("urllib.request.build_opener", return_value=_FakeOpener()),
            ):
                out, err = vlm._post(local_cfg, {"messages": []})
            self.assertIsNone(err)
            self.assertNotIn("authorization", captured_headers)

            # 3) Capturer.shot before_save=False 时绝不写盘、绝不污染 _last_hash
            cap = Capturer(copy.deepcopy(config.DEFAULTS))
            img = Image.new("RGB", (400, 300), (120, 150, 180))
            with (
                patch.object(config, "DATA", t),
                patch.object(config, "SHOTS", t / "shots"),
                patch.object(cap, "grab", return_value=img),
            ):
                res = cap.shot(now=1700000000.0, before_save=lambda: False)
            self.assertIsNone(res)
            self.assertIsNone(cap._last_hash)
            self.assertEqual(list(t.rglob("*.jpg")), [])

            # 4) require_crop=True 且无窗口矩形或矩形过小(<160x120)时，绝不退回整屏抓取
            with (
                patch.object(config, "DATA", t),
                patch.object(config, "SHOTS", t / "shots"),
                patch.object(cap, "grab", return_value=img),
            ):
                self.assertIsNone(cap.shot(now=1700000010.0, rect=None, require_crop=True))
                self.assertIsNone(cap.shot(now=1700000020.0, rect=(10, 10, 80, 60), require_crop=True))
            self.assertEqual(list(t.rglob("*.jpg")), [])

            # 5) 缺省 privacy.mode fail-closed；analyze.mode="local" 同样拦公网；https 回环与 shots-demo 白名单
            missing_priv = {"analyze": {"mode": "cloud", "endpoint": "https://api.example.com/v1", "model": "vl"}}
            self.assertFalse(vlm.enabled(missing_priv))
            txt_mp, err_mp = vlm._post(missing_priv, {"messages": []})
            self.assertIsNone(txt_mp)
            self.assertIn("只记元数据", err_mp or "")

            local_an = copy.deepcopy(config.DEFAULTS)
            local_an["privacy"]["mode"] = "masked"
            local_an["analyze"]["mode"] = "local"
            local_an["analyze"]["endpoint"] = "https://api.example.com/v1"
            local_an["analyze"]["model"] = "vl"
            self.assertFalse(vlm.enabled(local_an))
            _, err_la = vlm._post(local_an, {"messages": []})
            self.assertIn("本地模式", err_la or "")

            self.assertTrue(vlm.is_local_endpoint("https://127.0.0.1/v1"))
            demo_dir = t / "shots-demo"
            demo_dir.mkdir(parents=True, exist_ok=True)
            (demo_dir / "d1.jpg").write_bytes(b"\xff\xd8\xff")
            with patch.object(config, "DATA", t):
                self.assertIsNotNone(vlm.safe_data_image_path("shots-demo/d1.jpg"))

            # 6) R7：已有 config.yaml 缺少 privacy/privacy.mode 必须 fail-closed 为 meta_only；
            #    analyze.mode 大小写归一化与非法值拦截；非 dict 段落安全回退；localhost. 尾点不发 Key
            no_priv = t / "no_priv.yaml"
            no_priv.write_text(
                "analyze:\n  mode: cloud\n  endpoint: https://api.example.com/v1\n  model: vl\n",
                encoding="utf-8",
            )
            with patch.object(config, "ensure_dirs"):
                loaded_np = config.load(no_priv)
            self.assertEqual(loaded_np["privacy"]["mode"], "meta_only")
            with patch.dict(os.environ, {"FOCUSPET_KEY": "sk-test-key"}):
                self.assertFalse(vlm.enabled(loaded_np))

            bad_sec = t / "bad_sec.yaml"
            bad_sec.write_text("privacy:\n  mode: local\nanalyze: cloud\n", encoding="utf-8")
            with patch.object(config, "ensure_dirs"):
                loaded_bs = config.load(bad_sec)
            self.assertIsInstance(loaded_bs["analyze"], dict)
            self.assertFalse(vlm.enabled(loaded_bs))

            bad_amode = t / "bad_amode.yaml"
            bad_amode.write_text("privacy:\n  mode: masked\nanalyze:\n  mode: bogus_mode\n", encoding="utf-8")
            with patch.object(config, "ensure_dirs"):
                loaded_ba = config.load(bad_amode)
            self.assertEqual(loaded_ba["analyze"]["mode"], "rules_only")

            self.assertTrue(vlm.is_local_endpoint("http://localhost.:11434/v1"))
            fqdn_cfg = copy.deepcopy(config.DEFAULTS)
            fqdn_cfg["privacy"]["mode"] = "masked"
            fqdn_cfg["analyze"]["mode"] = "cloud"
            fqdn_cfg["analyze"]["endpoint"] = "http://localhost.:11434/v1"
            fqdn_cfg["analyze"]["model"] = "qwen2-vl"
            fqdn_headers = {}

            class _FakeOpenerFqdn:
                def open(self, req, timeout=30):
                    fqdn_headers.update({k.lower(): v for k, v in req.header_items()})
                    return _FakeResp()

            with (
                patch.dict(os.environ, {"FOCUSPET_KEY": "sk-should-never-leak-localhost-dot"}),
                patch("urllib.request.build_opener", return_value=_FakeOpenerFqdn()),
            ):
                _, err_fqdn = vlm._post(fqdn_cfg, {"messages": []})
            self.assertIsNone(err_fqdn)
            self.assertNotIn("authorization", fqdn_headers)

            # 7) R8：非回环远端模型地址强制 https://；配置嵌套类型错误兜底恢复默认；重试按次受预算回调控制
            plain_http = copy.deepcopy(config.DEFAULTS)
            plain_http["privacy"]["mode"] = "masked"
            plain_http["analyze"]["mode"] = "cloud"
            plain_http["analyze"]["endpoint"] = "http://api.example.com/v1"
            plain_http["analyze"]["model"] = "vl"
            with patch.dict(os.environ, {"FOCUSPET_KEY": "sk-test-key"}):
                self.assertFalse(vlm.enabled(plain_http))
                txt_h, err_h = vlm._post(plain_http, {"messages": []})
            self.assertIsNone(txt_h)
            self.assertIn("https://", err_h or "")

            bad_nested = t / "bad_nested.yaml"
            bad_nested.write_text(
                "privacy:\n  mode: local\n  strip_crop: 1\n  sensitive_keywords: 密码\ncapture:\n  screens: bad\n",
                encoding="utf-8",
            )
            with patch.object(config, "ensure_dirs"):
                loaded_bn = config.load(bad_nested)
            self.assertEqual(loaded_bn["privacy"]["strip_crop"], config.DEFAULTS["privacy"]["strip_crop"])
            self.assertIsInstance(loaded_bn["privacy"]["sensitive_keywords"], list)
            self.assertEqual(loaded_bn["capture"]["screens"], [1])

            attempts_seen = []
            retry_cfg = copy.deepcopy(config.DEFAULTS)
            retry_cfg["analyze"]["retry"] = 3
            with patch.object(vlm, "_post", return_value=(None, "timeout")), patch("time.sleep"):
                out_r, err_r = vlm.analyze(
                    retry_cfg,
                    {"start_ts": _ts(9, 0), "end_ts": _ts(9, 15), "timeline": [], "frames": []},
                    on_attempt=lambda idx: (attempts_seen.append(idx) or len(attempts_seen) <= 2),
                )
            self.assertIsNone(out_r)
            self.assertEqual(attempts_seen, [0, 1, 2])
            self.assertIn("预算", err_r or "")


if __name__ == "__main__":
    unittest.main()
