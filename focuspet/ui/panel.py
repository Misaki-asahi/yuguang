# -*- coding: utf-8 -*-
"""控制面板：托盘图标找不到时的主入口。

一张窗口装下今日数字、目标声明、快捷预设、小休开关、日报/周报/月报、
暂停、开机自启、日报时间、退出。关闭窗口只是隐藏，程序继续在后台记录。
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, QTime
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout,
                               QInputDialog, QLabel, QMessageBox, QPushButton,
                               QTimeEdit, QVBoxLayout, QWidget)

from .. import autostart, config, goalkind
from ..analyze import golden
from ..analyze.aggregate import fmt_duration, metrics
from ..capture.store import day_of
from ..log import get
from .theme import APP_STYLE

log = get("panel")


def _repolish(widget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class ControlPanel(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setWindowTitle("余光 · 控制面板")
        self.setStyleSheet(APP_STYLE)
        self.setMinimumWidth(480)
        self._build()
        self.refresh()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(5000)

    # ---------------------------------------------------------------- 布局
    def _card(self, name: str = "card") -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName(name)
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(16, 13, 16, 13)
        lay.setSpacing(10)
        return frame, lay

    def _kpi_box(self, title: str) -> tuple[QFrame, QLabel]:
        box = QFrame()
        box.setObjectName("kpi")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 9, 10, 9)
        lay.setSpacing(2)
        val = QLabel("—")
        val.setObjectName("kpiVal")
        val.setAlignment(Qt.AlignCenter)
        lbl = QLabel(title)
        lbl.setObjectName("kpiName")
        lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(val)
        lay.addWidget(lbl)
        return box, val

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # ---- 顶栏 Header
        head = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        title = QLabel("余光")
        title.setObjectName("title")
        sub = QLabel("用余光看着你 · 本地记录不上传")
        sub.setObjectName("subtitle")
        title_col.addWidget(title)
        title_col.addWidget(sub)

        self.lbl_state = QLabel("● 正在记录")
        self.lbl_state.setObjectName("pill")
        self.lbl_state.setProperty("status", "running")
        head.addLayout(title_col)
        head.addStretch()
        head.addWidget(self.lbl_state, 0, Qt.AlignVCenter)
        root.addLayout(head)

        # ---- 卡片 1：目标与状态切换
        goal_card, goal_lay = self._card("goalCard")
        goal_top = QHBoxLayout()
        goal_top.setSpacing(8)
        self.lbl_goal = QLabel("")
        self.lbl_goal.setObjectName("goal")
        self.lbl_goal.setWordWrap(True)
        goal_top.addWidget(self.lbl_goal, 1)

        kind_lbl = QLabel("类型")
        kind_lbl.setObjectName("hint")
        self.goal_kind = QComboBox()
        for key, name in goalkind.KINDS.items():
            self.goal_kind.addItem(name, key)
        self.goal_kind.setToolTip("选「学习」时，看课程视频不算跑偏；不选则按目标文字猜")
        goal_top.addWidget(kind_lbl)
        goal_top.addWidget(self.goal_kind)
        goal_lay.addLayout(goal_top)

        # 主目标操作按钮 + 独立的「小休」按钮（留足宽度，绝不截断）
        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_carry = QPushButton("")
        self.btn_carry.clicked.connect(self._carry_goal)
        self.btn_carry.hide()
        self.btn_goal = QPushButton("设定目标")
        self.btn_goal.setObjectName("primary")
        self.btn_goal.clicked.connect(self._set_goal)
        rest_mins = int(self.app.cfg["judge"].get("rest_minutes", 10))
        self.btn_rest = QPushButton(f"小休 {rest_mins} 分")
        self.btn_rest.setObjectName("rest")
        self.btn_rest.setMinimumWidth(124)
        self.btn_rest.clicked.connect(self._toggle_rest)
        act_row.addWidget(self.btn_carry, 2)
        act_row.addWidget(self.btn_goal, 2)
        act_row.addWidget(self.btn_rest, 0)
        goal_lay.addLayout(act_row)

        # 快捷目标预设药丸行（单独一行，3 等分，宽敞美观）
        row_quick = QHBoxLayout()
        row_quick.setSpacing(8)
        presets = list(self.app.cfg["ui"].get("goal_presets") or [])[:3]
        self._preset_buttons = []
        for p in presets:
            lbl = str(p.get("label") or p.get("text") or "").strip()
            txt = str(p.get("text") or lbl).strip()
            knd = str(p.get("kind") or "auto").strip()
            if not lbl:
                continue
            b = QPushButton(lbl)
            b.setObjectName("preset")
            b.clicked.connect(lambda _=False, t=txt, k=knd: self._apply_preset(t, k))
            row_quick.addWidget(b, 1)
            self._preset_buttons.append(b)
        if self._preset_buttons:
            goal_lay.addLayout(row_quick)
        root.addWidget(goal_card)

        # ---- 卡片 2：今日速览 KPI
        stat_card, stat_lay = self._card()
        stat_title = QLabel("今日速览")
        stat_title.setObjectName("sectionTitle")
        stat_lay.addWidget(stat_title)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(8)
        b_total, self._kpi_total = self._kpi_box("在电脑前")
        b_focus, self._kpi_focus = self._kpi_box("深度专注")
        b_ratio, self._kpi_ratio = self._kpi_box("有效比")
        for box in (b_total, b_focus, b_ratio):
            kpi_row.addWidget(box, 1)
        stat_lay.addLayout(kpi_row)

        self.lbl_stats = QLabel("")
        self.lbl_stats.setObjectName("stats")
        self.lbl_stats.setWordWrap(True)
        stat_lay.addWidget(self.lbl_stats)
        root.addWidget(stat_card)

        # ---- 卡片 3：账单与校准工具
        tool_card, tool_lay = self._card()
        tool_title = QLabel("账单与工具")
        tool_title.setObjectName("sectionTitle")
        tool_lay.addWidget(tool_title)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        for text, slot in (("今日日报", self._open_daily),
                           ("本周周报", self._open_weekly),
                           ("本月月报", self._open_monthly)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row1.addWidget(b, 1)
        tool_lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.btn_pause = QPushButton("暂停采集")
        self.btn_pause.clicked.connect(self._toggle_pause)
        b_settings = QPushButton("偏好设置…")
        b_settings.clicked.connect(self._open_settings)
        b_fix = QPushButton("纠错与金标…")
        b_fix.clicked.connect(self._open_fix)
        row2.addWidget(self.btn_pause, 1)
        row2.addWidget(b_settings, 1)
        row2.addWidget(b_fix, 1)
        tool_lay.addLayout(row2)
        root.addWidget(tool_card)

        # ---- 卡片 4：桌面行为与常规设置
        pref_card, pref_lay = self._card()
        row_pet = QHBoxLayout()
        row_pet.setSpacing(10)
        lbl_pet = QLabel("桌宠显示")
        lbl_pet.setStyleSheet("background:transparent;")
        row_pet.addWidget(lbl_pet)
        self.pet_mode = QComboBox()
        self.pet_mode.addItem("始终置顶", "top")
        self.pet_mode.addItem("只在桌面显示", "desktop")
        self.pet_mode.addItem("不显示", "hidden")
        self.pet_mode.setCurrentIndex(max(0, self.pet_mode.findData(
            str(self.app.cfg["ui"].get("pet_mode", "top")))))
        self.pet_mode.currentIndexChanged.connect(self._change_pet_mode)
        row_pet.addWidget(self.pet_mode, 1)
        pref_lay.addLayout(row_pet)

        row3 = QHBoxLayout()
        row3.setSpacing(10)
        self.chk_autostart = QCheckBox("开机自启")
        self.chk_autostart.setChecked(autostart.is_installed())
        self.chk_autostart.clicked.connect(self._toggle_autostart)
        row3.addWidget(self.chk_autostart)
        row3.addStretch()
        lbl_rt = QLabel("日报时间")
        lbl_rt.setStyleSheet("background:transparent;")
        row3.addWidget(lbl_rt)
        self.time_edit = QTimeEdit()
        self.time_edit.setDisplayFormat("HH:mm")
        hh, mm = self._report_hm()
        self.time_edit.blockSignals(True)          # 初始化不要触发保存
        self.time_edit.setTime(QTime(hh, mm))
        self.time_edit.blockSignals(False)
        self.time_edit.timeChanged.connect(self._save_report_time)
        row3.addWidget(self.time_edit)
        pref_lay.addLayout(row3)
        root.addWidget(pref_card)

        quit_btn = QPushButton("退出余光")
        quit_btn.setObjectName("danger")
        quit_btn.clicked.connect(self._quit)
        root.addWidget(quit_btn)

    # ---------------------------------------------------------------- 数据
    def refresh(self) -> None:
        try:
            day = day_of(time.time())
            blocks = [dict(b) for b in self.app.store.blocks(day)]
            m = metrics(blocks)
            goal = self.app.store.active_goal()

            rem = 0
            judge = getattr(self.app, "judge", None)
            if judge is not None and hasattr(judge, "rest_remaining"):
                rem = judge.rest_remaining()
            if self.app.paused:
                self.lbl_state.setText("● 已暂停")
                status_key = "paused"
            elif rem > 0:
                rem_min = max(1, (rem + 59) // 60)
                self.lbl_state.setText(f"● 小休中（剩 {rem_min} 分钟）")
                status_key = "resting"
            else:
                self.lbl_state.setText("● 正在记录")
                status_key = "running"
            if self.lbl_state.property("status") != status_key:
                self.lbl_state.setProperty("status", status_key)
                _repolish(self.lbl_state)

            rest_mins = int(self.app.cfg["judge"].get("rest_minutes", 10))
            if hasattr(self, "btn_rest"):
                if rem > 0:
                    rem_min = max(1, (rem + 59) // 60)
                    self.btn_rest.setText(f"结束小休 ({rem_min}m)")
                    if self.btn_rest.property("active") != "true":
                        self.btn_rest.setProperty("active", "true")
                        _repolish(self.btn_rest)
                else:
                    self.btn_rest.setText(f"小休 {rest_mins} 分")
                    if self.btn_rest.property("active") != "false":
                        self.btn_rest.setProperty("active", "false")
                        _repolish(self.btn_rest)

            if goal:
                gk = goal["kind"] if "kind" in goal.keys() else "auto"
                suffix = "" if gk == "auto" else f"（{goalkind.label(gk)}）"
                self.lbl_goal.setText(f"今日目标：{goal['text']}{suffix}")
                idx = self.goal_kind.findData(gk)
                if idx >= 0:
                    self.goal_kind.setCurrentIndex(idx)
            else:
                self.lbl_goal.setText("尚未声明今日目标 —— 当前只统计时长")

            if goal:
                self.btn_carry.hide()
                self._set_primary(self.btn_goal, True)
            else:
                last = self.app.store.last_goal_before(day)
                if last:
                    short = last if len(last) <= 14 else last[:14] + "…"
                    self.btn_carry.setText(f"沿用：{short}")
                    self.btn_carry.show()
                    self._set_primary(self.btn_carry, True)
                    self._set_primary(self.btn_goal, False)
                else:
                    self.btn_carry.hide()
                    self._set_primary(self.btn_goal, True)

            self.btn_goal.setText("更换目标…" if goal else "设定目标…")

            self._kpi_total.setText(fmt_duration(m["total_minutes"]))
            if m.get("goal_tracked"):
                self._kpi_focus.setText(fmt_duration(m["focus_minutes"]))
            else:
                self._kpi_focus.setText("未统计")
            self._kpi_ratio.setText(f"{m['effective_ratio'] * 100:.0f}%")

            focus_note = (
                "" if m.get("goal_tracked")
                else f"深度工作 {fmt_duration(m['deep_minutes'])} · "
            )
            labeled_cnt, total_cnt = golden.stats_summary()
            golden_txt = f" · 金标 {labeled_cnt}/{total_cnt}" if total_cnt else ""
            self.lbl_stats.setText(
                f"{focus_note}消耗 {fmt_duration(m['consumption_minutes'])} · "
                f"切换 {m['switches']} 次{golden_txt}"
            )
            self.btn_pause.setText("继续采集" if self.app.paused else "暂停采集")
            if not self.app.paused:
                self.chk_autostart.setChecked(autostart.is_installed())
        except Exception:
            log.debug("刷新面板失败", exc_info=True)

    def _set_primary(self, btn, on: bool) -> None:
        """切换按钮的主/次样式（QSS 按 objectName 命中，改完必须重新 polish）。"""
        name = "primary" if on else ""
        if btn.objectName() == name:
            return
        btn.setObjectName(name)
        _repolish(btn)

    def focus_goal(self) -> None:
        """把光标放到目标声明上：有「沿用上次」就落它，否则落「设定目标」。"""
        target = self.btn_carry if self.btn_carry.isVisible() else self.btn_goal
        target.setFocus(Qt.OtherFocusReason)
        self.raise_()
        self.activateWindow()

    def _report_hm(self) -> tuple[int, int]:
        try:
            hh, mm = (int(x) for x in str(self.app.cfg["report"].get("time", "22:00")).split(":")[:2])
            return hh, mm
        except Exception:
            return 22, 0

    # ---------------------------------------------------------------- 动作
    def _set_goal(self) -> None:
        goal = self.app.store.active_goal()
        title = "更换目标" if goal else "设定目标"
        text, ok = QInputDialog.getText(self, title, "今天要做什么？（一句话即可）",
                                        text=goal["text"] if goal else "")
        if ok and text.strip():
            self.app.store.set_goal(text.strip(),
                                    kind=str(self.goal_kind.currentData() or "auto"))
            judge = getattr(self.app, "judge", None)
            if judge is not None and hasattr(judge, "end_rest"):
                judge.end_rest()
            self.refresh()

    def _apply_preset(self, text: str, kind: str) -> None:
        """点击快捷目标预设：直接切换目标与类型，并结束小休。"""
        self.app.store.set_goal(text, kind=kind)
        judge = getattr(self.app, "judge", None)
        if judge is not None and hasattr(judge, "end_rest"):
            judge.end_rest()
        self.refresh()

    def _toggle_rest(self) -> None:
        judge = getattr(self.app, "judge", None)
        if judge is None or not hasattr(judge, "rest_remaining"):
            return
        if judge.rest_remaining() > 0:
            judge.end_rest()
        else:
            judge.start_rest()
        self.refresh()

    def _change_pet_mode(self, _index: int) -> None:
        """桌宠显示层级：立即生效并写回 config.yaml。"""
        mode = str(self.pet_mode.currentData() or "top")
        self.app.cfg["ui"]["pet_mode"] = mode
        config.save(self.app.cfg)
        pet = getattr(self.app, "pet", None)
        if pet is not None:
            pet.set_mode(mode)
        log.info("桌宠显示层级改为 %s", mode)

    def _carry_goal(self) -> None:
        text = self.app.store.last_goal_before(day_of(time.time()))
        if text:
            self.app.store.set_goal(text)
            self.refresh()

    def _toggle_pause(self) -> None:
        self.app.paused = not self.app.paused
        self.refresh()

    def _open_daily(self) -> None:
        from ..report.render import render_day
        try:
            path = render_day(self.app.cfg, self.app.store, day_of(time.time()),
                              open_browser=False)
            self._after_render(path, "日报")
        except Exception as exc:
            QMessageBox.warning(self, "生成失败", str(exc))

    def _after_render(self, path, what: str) -> None:
        """先报告「生成了」，再说清楚浏览器到底开没开——别骗人。"""
        from ..report.render import open_in_browser
        if open_in_browser(path, self.app.cfg):
            QMessageBox.information(self, what, f"已生成并打开：\n{path.name}")
            return
        QMessageBox.warning(
            self, what,
            f"已生成，但浏览器没能自动打开。\n\n文件位置：\n{path}\n\n"
            "可以直接到上面这个路径双击打开；也可以在设置里指定 report.browser。")

    def _open_weekly(self) -> None:
        self._open_period("weekly")

    def _open_monthly(self) -> None:
        self._open_period("monthly")

    def _open_period(self, kind: str) -> None:
        from ..report.summary import render_period
        try:
            path = render_period(self.app.cfg, self.app.store, kind, open_browser=False)
            self._after_render(path, "汇总")
        except Exception as exc:
            QMessageBox.warning(self, "生成失败", str(exc))

    def _open_settings(self) -> None:
        from .settings import SettingsDialog
        dlg = SettingsDialog(self.app.cfg, self)
        if dlg.exec():
            dlg.apply()

    def _open_fix(self) -> None:
        from .fix import FixDialog
        dlg = FixDialog(self.app, self)
        dlg.exec()
        self.refresh()

    def _toggle_autostart(self) -> None:
        try:
            if self.chk_autostart.isChecked():
                autostart.install()
            else:
                autostart.uninstall()
            self.chk_autostart.setChecked(autostart.is_installed())
        except Exception as exc:
            self.chk_autostart.setChecked(autostart.is_installed())
            QMessageBox.warning(self, "开机自启设置失败", str(exc)[:400])

    def _save_report_time(self, t: QTime) -> None:
        self.app.cfg["report"]["time"] = t.toString("HH:mm")
        config.save(self.app.cfg)
        log.info("日报时间改为 %s", self.app.cfg["report"]["time"])

    def _quit(self) -> None:
        if QMessageBox.question(self, "退出余光", "退出后不再记录，确定吗？") != QMessageBox.Yes:
            return
        self.app.stop()
        from PySide6.QtWidgets import QApplication
        QApplication.quit()

    # 关窗口只是藏起来，后台继续记录
    def closeEvent(self, event) -> None:
        event.ignore()
        self.hide()
