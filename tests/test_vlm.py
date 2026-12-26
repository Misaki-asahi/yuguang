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
        self.assertIn("全本地", err or "")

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


if __name__ == "__main__":
    unittest.main()
