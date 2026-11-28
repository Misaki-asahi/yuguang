# -*- coding: utf-8 -*-
import copy
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from focuspet import config
from focuspet.analyze.rules import RuleSet
from focuspet.capture.store import Store, day_of
from focuspet.judge.engine import Judge


class TestUISmoke(unittest.TestCase):
    def test_control_panel_and_fix_dialog_offscreen(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtWidgets import QApplication
            from focuspet.ui.fix import FixDialog
            from focuspet.ui.panel import ControlPanel
            from focuspet.ui.settings import SettingsDialog
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"PySide6 不可用: {exc}")

        qt_app = QApplication.instance() or QApplication([])

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rules_p = t / "rules.yaml"
            rules_p.write_text("version: 1\nrules: []\n", encoding="utf-8")
            cfg = copy.deepcopy(config.DEFAULTS)
            now = int(time.time())
            today = day_of(now)

            with (
                patch.object(config, "PENDING_JSONL", t / "pending.jsonl"),
                patch.object(config, "GOLDEN_PATH", t / "golden.json"),
                patch.object(config, "CONFIG_PATH", t / "config.yaml"),
            ):
                store = Store(t / "ui.db")
                try:
                    store.replace_blocks(today, [
                        {
                            "start_ts": now - 1200, "end_ts": now - 600,
                            "category": "deep_work", "activity": "写代码",
                            "on_task": 1, "confidence": 0.95,
                        },
                        {
                            "start_ts": now - 600, "end_ts": now - 300,
                            "category": "unknown", "activity": "未识别",
                            "on_task": None, "confidence": 0.3,
                        },
                    ])
                    fake_app = SimpleNamespace(
                        cfg=cfg,
                        store=store,
                        judge=Judge(cfg, store),
                        rules=RuleSet(rules_p),
                        paused=False,
                        pet=None,
                    )

                    panel = ControlPanel(fake_app)
                    panel._timer.stop()
                    self.assertGreaterEqual(len(panel._preset_buttons), 3)

                    # 触发第一个快捷目标预设
                    panel._preset_buttons[0].click()
                    qt_app.processEvents()
                    goal = store.active_goal()
                    self.assertIsNotNone(goal)
                    self.assertEqual(goal["text"], cfg["ui"]["goal_presets"][0]["text"])

                    # 切换小休并再次取消，验证文案完整无省略
                    panel.btn_rest.click()
                    qt_app.processEvents()
                    self.assertGreater(fake_app.judge.rest_remaining(), 0)
                    self.assertIn("小休中", panel.lbl_state.text())
                    self.assertIn("结束小休", panel.btn_rest.text())
                    panel.btn_rest.click()
                    qt_app.processEvents()
                    self.assertEqual(fake_app.judge.rest_remaining(), 0)

                    # FixDialog 切换「显示今日全部时间段」
                    dlg = FixDialog(fake_app)
                    self.assertEqual(dlg.table.rowCount(), 1)
                    dlg.chk_show_all.setChecked(True)
                    qt_app.processEvents()
                    self.assertEqual(dlg.table.rowCount(), 2)
                    dlg.close()

                    # SettingsDialog 构造与关闭
                    sdlg = SettingsDialog(cfg)
                    self.assertGreaterEqual(sdlg.privacy.count(), 3)
                    sdlg.close()
                    panel.close()
                finally:
                    store.close()


if __name__ == "__main__":
    unittest.main()
