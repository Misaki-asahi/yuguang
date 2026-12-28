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
                patch.object(config, "USER_RULES_PATH", t / "user_rules.yaml"),
            ):
                store = Store(t / "ui.db")
                widgets = []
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
                        rules=RuleSet(rules_p, user_path=t / "user_rules.yaml"),
                        paused=False,
                        pet=None,
                    )

                    panel = ControlPanel(fake_app)
                    widgets.append(panel)
                    panel._timer.stop()
                    self.assertGreaterEqual(len(panel._preset_buttons), 3)
                    self.assertNotIn("金标", panel.lbl_stats.text())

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

                    # FixDialog 双页签切换、保存个人规则并在「我的习惯规则」页签管理
                    dlg = FixDialog(fake_app)
                    widgets.append(dlg)
                    self.assertEqual(dlg.tabs.count(), 2)
                    self.assertEqual(dlg.table.rowCount(), 1)
                    dlg.chk_show_all.setChecked(True)
                    qt_app.processEvents()
                    self.assertEqual(dlg.table.rowCount(), 2)

                    # 给第 1 行（now-1200..now-600）补一条采样，勾选记住规则与免提醒，触发保存并验证我的习惯规则列表
                    store.bulk_insert_samples([
                        (now - 1100, "CustomTool.exe", "本地关键词测试", None, None, 0, 0, 1),
                    ])
                    dlg._load_blocks()
                    dlg.table.cellWidget(0, 4).setCurrentIndex(2)
                    dlg.table.item(0, 5).setText("本地关键词")
                    dlg.table.cellWidget(0, 6)._chk.setChecked(True)
                    dlg.table.cellWidget(0, 7)._chk.setChecked(True)
                    with patch("PySide6.QtWidgets.QMessageBox.information"):
                        dlg._save_blocks()
                    self.assertEqual(dlg.rules_table.rowCount(), 1)
                    self.assertEqual(dlg.rules_table.item(0, 1).text(), "CustomTool.exe")

                    # 修改关键词并保存，随后删除
                    dlg.rules_table.item(0, 2).setText("新关键词")
                    with patch("PySide6.QtWidgets.QMessageBox.information"):
                        dlg._save_user_rules()
                    self.assertEqual(fake_app.rules.list_user_rules()[0]["keyword"], "新关键词")
                    rid = fake_app.rules.list_user_rules()[0]["id"]
                    dlg._delete_user_rule(rid)
                    self.assertEqual(dlg.rules_table.rowCount(), 0)
                    dlg.close()

                    # SettingsDialog：立即清理不提前污染内存 cfg，关闭弹窗后改走托盘通知；支持轮换旧日报令牌
                    reloaded = []
                    notified = []
                    rotated = []
                    fake_app.apply_runtime_settings = lambda: reloaded.append(True)
                    fake_app.notify = lambda title, text: notified.append((title, text))
                    fake_app.rotate_label_token = lambda: rotated.append(True)
                    sdlg = SettingsDialog(cfg, app=fake_app)
                    widgets.append(sdlg)
                    sdlg.show()
                    qt_app.processEvents()
                    self.assertGreaterEqual(sdlg.privacy.count(), 3)
                    sdlg.shot_days.setValue(3)
                    with (
                        patch("PySide6.QtWidgets.QMessageBox.question", return_value=0x00004000),  # QMessageBox.Yes
                        patch("PySide6.QtWidgets.QMessageBox.information") as m_clean_info,
                        patch("focuspet.maintenance.clean_all", return_value={
                            "shot_days_removed": 0, "log_files_removed": 0,
                            "samples_removed": 0, "freed_bytes": 0, "kept_days": 3,
                        }),
                    ):
                        sdlg._cleanup_now()
                        deadline = time.time() + 3.0
                        while sdlg._clean_busy and time.time() < deadline:
                            qt_app.processEvents()
                            time.sleep(0.02)
                        qt_app.processEvents()
                        self.assertTrue(m_clean_info.called)
                    self.assertEqual(cfg["retention"]["shots_days"], 7)  # 尚未点保存，内存 cfg 保持原值

                    # 弹窗隐藏状态下清理完成应转走托盘通知，且轮换令牌按钮可正常调用
                    sdlg.hide()
                    sdlg._on_clean_done(
                        {"shot_days_removed": 1, "log_files_removed": 0, "samples_removed": 5, "freed_bytes": 2048, "kept_days": 7},
                        "",
                    )
                    self.assertEqual(len(notified), 1)
                    self.assertIn("数据清理完成", notified[0][0])
                    with (
                        patch("PySide6.QtWidgets.QMessageBox.question", return_value=0x00004000),
                        patch("PySide6.QtWidgets.QMessageBox.information"),
                    ):
                        sdlg._rotate_token()
                    self.assertEqual(rotated, [True])
                    sdlg.show()

                    sdlg.shot_fullscreen.setChecked(True)
                    sdlg.rest_minutes.setValue(15)
                    sdlg.pet_wander.setChecked(True)
                    # 切换至 meta_only 时联动禁用截图与预算控件，切回后恢复
                    idx_meta = sdlg.privacy.findData("meta_only")
                    sdlg.privacy.setCurrentIndex(idx_meta)
                    qt_app.processEvents()
                    self.assertFalse(sdlg.interval.isEnabled())
                    self.assertFalse(sdlg.budget.isEnabled())
                    idx_masked = sdlg.privacy.findData("masked")
                    sdlg.privacy.setCurrentIndex(idx_masked)
                    qt_app.processEvents()
                    self.assertTrue(sdlg.interval.isEnabled())
                    self.assertTrue(sdlg.budget.isEnabled())

                    # Pet 隐藏模式必须停止 _tick 与 _walk 定时器，且隐藏态开自由踱步绝不启动 _walk
                    from focuspet.ui.pet import Pet
                    pet_cfg = copy.deepcopy(cfg)
                    pet_cfg["ui"]["pet_mode"] = "top"
                    pet_cfg["ui"]["pet_wander"] = True
                    pet = Pet(pet_cfg, app=fake_app)
                    widgets.append(pet)
                    pet.set_mode("hidden")
                    self.assertFalse(pet._tick.isActive())
                    self.assertFalse(pet._walk.isActive())
                    pet.set_wander(True)
                    self.assertFalse(pet._walk.isActive())
                    pet.close()

                    self.assertTrue(sdlg._has_unsaved_edits())
                    from PySide6.QtWidgets import QMessageBox
                    with patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.No) as m_sd_no:
                        sdlg.reject()
                        self.assertTrue(m_sd_no.called)
                    sdlg.apply()
                    self.assertFalse(sdlg._has_unsaved_edits())
                    self.assertTrue(cfg["capture"]["shot_fullscreen"])
                    self.assertEqual(cfg["judge"]["rest_minutes"], 15)
                    self.assertTrue(cfg["ui"]["pet_wander"])
                    self.assertEqual(reloaded, [True])
                    sdlg.close()

                    # FixDialog 单独勾选「免提醒」会自动联动勾选「记住规则」，且有未保存改动时关闭弹窗会拦截确认
                    # 第 2 行无进程采样时，记住规则与免提醒复选框应禁用，且关键词列显示行内提示
                    dlg_ex = FixDialog(fake_app)
                    widgets.append(dlg_ex)
                    dlg_ex.chk_show_all.setChecked(True)
                    qt_app.processEvents()
                    self.assertFalse(dlg_ex.table.cellWidget(1, 6)._chk.isEnabled())
                    self.assertFalse(dlg_ex.table.cellWidget(1, 7)._chk.isEnabled())
                    self.assertIn("无进程记录", dlg_ex.table.item(1, 5).text())
                    dlg_ex.table.cellWidget(0, 7)._chk.setChecked(True)
                    qt_app.processEvents()
                    self.assertTrue(dlg_ex.table.cellWidget(0, 6)._chk.isChecked())
                    self.assertTrue(dlg_ex._has_unsaved_block_edits())
                    with patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.No) as m_no:
                        dlg_ex.reject()
                        self.assertTrue(m_no.called)
                    with patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.Yes):
                        dlg_ex.close()

                    # FixDialog 后台重建改变 block id 后，仍能通过稳定范围准确保存
                    dlg_rb = FixDialog(fake_app)
                    widgets.append(dlg_rb)
                    dlg_rb.chk_show_all.setChecked(True)
                    qt_app.processEvents()
                    # 模拟后台 rebuild 导致自增 id 漂移（先在表尾插一条再删掉当天旧块重插）
                    old_blks = [dict(b) for b in store.blocks(today)]
                    store.replace_blocks("2026-11-01", [{
                        "start_ts": now - 900000, "end_ts": now - 899000,
                        "category": "deep_work", "activity": "占位", "on_task": 1, "confidence": 0.9,
                    }])
                    store._exec("DELETE FROM block WHERE date=?", (today,))
                    store.replace_blocks(today, old_blks)
                    self.assertNotEqual(int(store.blocks(today)[0]["id"]), int(dlg_rb._blocks[0]["id"]))
                    dlg_rb.table.cellWidget(0, 4).setCurrentIndex(1)  # shallow_work
                    with patch("PySide6.QtWidgets.QMessageBox.information"):
                        dlg_rb._save_blocks()
                    self.assertEqual(store.blocks(today)[0]["category"], "shallow_work")
                    dlg_rb.close()

                    # ControlPanel 目标标签使用纯文本格式（防富文本解析）+ 直接改目标类型即时落库
                    from PySide6.QtCore import Qt
                    self.assertEqual(panel.lbl_goal.textFormat(), Qt.PlainText)
                    idx_study = panel.goal_kind.findData("study")
                    panel.goal_kind.setCurrentIndex(idx_study)
                    qt_app.processEvents()
                    self.assertEqual(store.active_goal()["kind"], "study")

                    # FixDialog 切换历史日期与清除今日临时豁免
                    fake_app.judge.add_today_exempt("msedge.exe", keyword="测试")
                    store.replace_blocks("2026-11-18", [{
                        "start_ts": now - 90000, "end_ts": now - 89400,
                        "category": "unknown", "activity": "昨天未识别",
                        "on_task": None, "confidence": 0.3,
                    }])
                    dlg2 = FixDialog(fake_app)
                    widgets.append(dlg2)
                    self.assertGreaterEqual(dlg2.day_combo.count(), 2)
                    # 有未保存改动时切日期/切显示全部应弹确认框，选 No 还原状态不丢编辑
                    dlg2.table.cellWidget(0, 4).setCurrentIndex(1)
                    qt_app.processEvents()
                    self.assertTrue(dlg2._has_unsaved_block_edits())
                    with patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.No) as m_sw:
                        dlg2.day_combo.setCurrentIndex(1)
                        qt_app.processEvents()
                        self.assertTrue(m_sw.called)
                        self.assertEqual(dlg2.day_combo.currentIndex(), 0)
                        dlg2.chk_show_all.setChecked(True)
                        qt_app.processEvents()
                        self.assertFalse(dlg2.chk_show_all.isChecked())
                    self.assertTrue(dlg2.btn_clear_exempt.isEnabled())
                    dlg2.btn_clear_exempt.click()
                    qt_app.processEvents()
                    self.assertEqual(len(fake_app.judge.exempt_today_entries()), 0)
                    with patch("PySide6.QtWidgets.QMessageBox.question", return_value=QMessageBox.Yes):
                        dlg2.close()
                    panel.close()
                finally:
                    for w in widgets:
                        try:
                            if hasattr(w, "_force_closing"):
                                w._force_closing = True
                            w.close()
                            w.deleteLater()
                        except Exception:
                            pass
                    qt_app.processEvents()
                    store.close()


if __name__ == "__main__":
    unittest.main()
