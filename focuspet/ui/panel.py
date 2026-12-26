# -*- coding: utf-8 -*-
"""控制面板：余光的日常主控台（素纸账本风格）。

无嵌套卡片：目标声明、单层今日账目带、实时识别状态、报表与偏好一屏直达。
关闭窗口只是隐藏，后台继续记录。
"""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt, QTimer, QTime, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout,
                               QInputDialog, QLabel, QMessageBox, QPushButton,
                               QTimeEdit, QVBoxLayout, QWidget)

from .. import autostart, config, goalkind
from ..analyze.aggregate import fmt_duration, metrics
from ..capture.store import day_of
from ..log import get
from .theme import APP_STYLE

log = get("panel")


def _repolish(widget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class ControlPanel(QWidget):
    _report_done = Signal(str, object, bool, str)
    _autostart_done = Signal(bool, str)

    def __init__(self, app):
        super().__init__()
        self.app = app
        self._report_busy = False
        self._autostart_busy = False
        self._pending_report_time: str | None = None
        self.setWindowTitle("余光 · 控制面板")
        self.setStyleSheet(APP_STYLE)
        self.setMinimumWidth(468)
        self._build()
        self._report_done.connect(self._on_report_done, Qt.QueuedConnection)
        self._autostart_done.connect(self._on_autostart_done, Qt.QueuedConnection)
        self._rt_timer = QTimer(self)
        self._rt_timer.setSingleShot(True)
        self._rt_timer.setInterval(350)
        self._rt_timer.timeout.connect(self._flush_report_time)
        self.refresh()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(5000)

    # ---------------------------------------------------------------- 布局
    def _surface(self, name: str = "surface") -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName(name)
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(16, 13, 16, 13)
        lay.setSpacing(10)
        return frame, lay

    def _kpi_col(self, title: str, accent: str = "") -> tuple[QWidget, QLabel]:
        col = QWidget()
        col.setStyleSheet("background:transparent;")
        lay = QVBoxLayout(col)
        lay.setContentsMargins(12, 11, 12, 11)
        lay.setSpacing(3)
        val = QLabel("—")
        val.setObjectName("kpiVal")
        if accent:
            val.setProperty("accent", accent)
        val.setAlignment(Qt.AlignCenter)
        lbl = QLabel(title)
        lbl.setObjectName("kpiName")
        lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(val)
        lay.addWidget(lbl)
        return col, val

    def _vdiv(self) -> QFrame:
        d = QFrame()
        d.setObjectName("vdiv")
        return d

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # ---- 顶栏：品牌名 + 运行状态签
        head = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("余光")
        title.setObjectName("title")
        sub = QLabel("本地记录，不上传")
        sub.setObjectName("subtitle")
        title_col.addWidget(title)
        title_col.addWidget(sub)

        self._badge = QFrame()
        self._badge.setObjectName("statusBadge")
        self._badge.setProperty("status", "running")
        b_lay = QHBoxLayout(self._badge)
        b_lay.setContentsMargins(10, 4, 11, 4)
        b_lay.setSpacing(6)
        self._state_dot = QFrame()
        self._state_dot.setObjectName("statusDot")
        self._state_dot.setProperty("status", "running")
        self.lbl_state = QLabel("正在记录")
        self.lbl_state.setObjectName("statusText")
        self.lbl_state.setProperty("status", "running")
        b_lay.addWidget(self._state_dot, 0, Qt.AlignVCenter)
        b_lay.addWidget(self.lbl_state, 0, Qt.AlignVCenter)

        head.addLayout(title_col)
        head.addStretch()
        head.addWidget(self._badge, 0, Qt.AlignVCenter)
        root.addLayout(head)

        # ---- 区域 1：今日目标与小休
        goal_box, goal_lay = self._surface()
        goal_top = QHBoxLayout()
        goal_top.setSpacing(8)
        self.lbl_goal = QLabel("")
        self.lbl_goal.setObjectName("goal")
        self.lbl_goal.setTextFormat(Qt.PlainText)
        self.lbl_goal.setWordWrap(True)
        goal_top.addWidget(self.lbl_goal, 1)

        kind_lbl = QLabel("类型")
        kind_lbl.setObjectName("hint")
        self.goal_kind = QComboBox()
        for key, name in goalkind.KINDS.items():
            self.goal_kind.addItem(name, key)
        self.goal_kind.setToolTip("选「学习」时，看课程视频不算跑偏；修改立即生效")
        self.goal_kind.currentIndexChanged.connect(self._change_goal_kind)
        goal_top.addWidget(kind_lbl)
        goal_top.addWidget(self.goal_kind)
        goal_lay.addLayout(goal_top)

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
        self.btn_rest.setMinimumWidth(138)
        self.btn_rest.clicked.connect(self._toggle_rest)
        act_row.addWidget(self.btn_carry, 1)
        act_row.addWidget(self.btn_goal, 1)
        act_row.addWidget(self.btn_rest, 0)
        goal_lay.addLayout(act_row)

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
        root.addWidget(goal_box)

        # ---- 区域 2：今日速览（单层三列账目带，无子卡片嵌套）
        strip = QFrame()
        strip.setObjectName("ledgerStrip")
        strip_lay = QHBoxLayout(strip)
        strip_lay.setContentsMargins(0, 0, 0, 0)
        strip_lay.setSpacing(0)
        c_total, self._kpi_total = self._kpi_col("在电脑前")
        c_focus, self._kpi_focus = self._kpi_col("深度专注", accent="focus")
        c_ratio, self._kpi_ratio = self._kpi_col("有效比")
        strip_lay.addWidget(c_total, 1)
        strip_lay.addWidget(self._vdiv())
        strip_lay.addWidget(c_focus, 1)
        strip_lay.addWidget(self._vdiv())
        strip_lay.addWidget(c_ratio, 1)
        root.addWidget(strip)

        meta_col = QVBoxLayout()
        meta_col.setContentsMargins(2, 0, 2, 0)
        meta_col.setSpacing(3)
        self.lbl_stats = QLabel("")
        self.lbl_stats.setObjectName("stats")
        self.lbl_stats.setWordWrap(True)
        self.lbl_live = QLabel("")
        self.lbl_live.setObjectName("liveStatus")
        self.lbl_live.setTextFormat(Qt.PlainText)
        self.lbl_live.setWordWrap(True)
        meta_col.addWidget(self.lbl_stats)
        meta_col.addWidget(self.lbl_live)
        root.addLayout(meta_col)

        # ---- 区域 3：账单与工具
        tool_box, tool_lay = self._surface()
        tool_title = QLabel("账单与工具")
        tool_title.setObjectName("sectionTitle")
        tool_lay.addWidget(tool_title)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        self._report_buttons: list[QPushButton] = []
        for text, slot in (("今日日报", self._open_daily),
                           ("本周周报", self._open_weekly),
                           ("本月月报", self._open_monthly)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row1.addWidget(b, 1)
            self._report_buttons.append(b)
        tool_lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.btn_pause = QPushButton("暂停采集")
        self.btn_pause.clicked.connect(self._toggle_pause)
        b_settings = QPushButton("偏好设置…")
        b_settings.clicked.connect(self._open_settings)
        b_fix = QPushButton("纠错与习惯…")
        b_fix.clicked.connect(self._open_fix)
        row2.addWidget(self.btn_pause, 1)
        row2.addWidget(b_settings, 1)
        row2.addWidget(b_fix, 1)
        tool_lay.addLayout(row2)
        root.addWidget(tool_box)

        # ---- 区域 4：桌面行为与常规设置
        pref_box, pref_lay = self._surface()
        row_pet = QHBoxLayout()
        row_pet.setSpacing(10)
        lbl_pet = QLabel("桌宠显示")
        lbl_pet.setStyleSheet("background:transparent;")
        row_pet.addWidget(lbl_pet)
        self.pet_mode = QComboBox()
        self.pet_mode.setMaximumWidth(180)
        self.pet_mode.addItem("始终置顶", "top")
        self.pet_mode.addItem("只在桌面显示", "desktop")
        self.pet_mode.addItem("不显示", "hidden")
        self.pet_mode.setCurrentIndex(max(0, self.pet_mode.findData(
            str(self.app.cfg["ui"].get("pet_mode", "top")))))
        self.pet_mode.currentIndexChanged.connect(self._change_pet_mode)
        row_pet.addWidget(self.pet_mode)
        row_pet.addStretch()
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
        self.time_edit.setFixedWidth(84)
        hh, mm = self._report_hm()
        self.time_edit.blockSignals(True)
        self.time_edit.setTime(QTime(hh, mm))
        self.time_edit.blockSignals(False)
        self.time_edit.timeChanged.connect(self._save_report_time)
        row3.addWidget(self.time_edit)
        pref_lay.addLayout(row3)
        root.addWidget(pref_box)

        quit_btn = QPushButton("退出余光")
        quit_btn.setObjectName("danger")
        quit_btn.clicked.connect(self._quit)
        root.addWidget(quit_btn)

    # ---------------------------------------------------------------- 数据
    def refresh(self) -> None:
        try:
            day = day_of(time.time())
            blocks = [dict(b) for b in self.app.store.blocks(day)]
            goal = self.app.store.active_goal()
            day_goal = self.app.store.goal_of_day(day) if hasattr(self.app.store, "goal_of_day") else goal
            m = metrics(blocks, has_goal=(day_goal is not None))

            rem = 0
            judge = getattr(self.app, "judge", None)
            if judge is not None and hasattr(judge, "rest_remaining"):
                rem = judge.rest_remaining()
            if self.app.paused:
                self.lbl_state.setText("已暂停")
                status_key = "paused"
            elif rem > 0:
                rem_min = max(1, (rem + 59) // 60)
                self.lbl_state.setText(f"小休中（剩 {rem_min} 分钟）")
                status_key = "resting"
            else:
                self.lbl_state.setText("正在记录")
                status_key = "running"
            if self.lbl_state.property("status") != status_key:
                self.lbl_state.setProperty("status", status_key)
                _repolish(self.lbl_state)
            if self._state_dot.property("status") != status_key:
                self._state_dot.setProperty("status", status_key)
                _repolish(self._state_dot)
            if self._badge.property("status") != status_key:
                self._badge.setProperty("status", status_key)
                _repolish(self._badge)

            rest_mins = int(self.app.cfg["judge"].get("rest_minutes", 10))
            if hasattr(self, "btn_rest"):
                if rem > 0:
                    rem_min = max(1, (rem + 59) // 60)
                    self.btn_rest.setText(f"结束小休（{rem_min} 分）")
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
                self.lbl_goal.setText(f"今日目标：{goal['text']}")
                new_empty = "false"
                idx = self.goal_kind.findData(gk)
                if idx >= 0 and self.goal_kind.currentIndex() != idx:
                    self.goal_kind.blockSignals(True)
                    self.goal_kind.setCurrentIndex(idx)
                    self.goal_kind.blockSignals(False)
            else:
                self.lbl_goal.setText("尚未声明今日目标，当前只统计时长")
                new_empty = "true"
            if self.lbl_goal.property("empty") != new_empty:
                self.lbl_goal.setProperty("empty", new_empty)
                _repolish(self.lbl_goal)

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
            self.lbl_stats.setText(
                f"{focus_note}消耗 {fmt_duration(m['consumption_minutes'])} · "
                f"切换 {m['switches']} 次"
            )

            live_fn = getattr(self.app, "current_activity_summary", None)
            if callable(live_fn):
                self.lbl_live.setText(live_fn())
                self.lbl_live.show()
            else:
                self.lbl_live.hide()

            self.btn_pause.setText("继续采集" if self.app.paused else "暂停采集")
            if not self._autostart_busy:
                self.chk_autostart.blockSignals(True)
                self.chk_autostart.setChecked(autostart.is_installed())
                self.chk_autostart.blockSignals(False)
        except Exception:
            log.debug("刷新面板失败", exc_info=True)

    def _set_primary(self, btn, on: bool) -> None:
        name = "primary" if on else ""
        if btn.objectName() == name:
            return
        btn.setObjectName(name)
        _repolish(btn)

    def focus_goal(self) -> None:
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
    def _change_goal_kind(self, _index: int) -> None:
        """已有目标时，直接切换类型下拉框立即落库生效。"""
        kind = str(self.goal_kind.currentData() or "auto")
        upd = getattr(self.app.store, "update_active_goal_kind", None)
        if callable(upd) and upd(kind):
            self.refresh()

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
        mode = str(self.pet_mode.currentData() or "top")
        self.app.cfg["ui"]["pet_mode"] = mode
        config.save(self.app.cfg)
        pet = getattr(self.app, "pet", None)
        if pet is not None:
            pet.set_mode(mode)
        log.info("桌宠显示层级改为 %s", mode)

    def _carry_goal(self) -> None:
        day = day_of(time.time())
        detail_fn = getattr(self.app.store, "last_goal_detail_before", None)
        if callable(detail_fn):
            text, kind = detail_fn(day)
        else:
            text, kind = self.app.store.last_goal_before(day), "auto"
        if text:
            self.app.store.set_goal(text, kind=kind)
            judge = getattr(self.app, "judge", None)
            if judge is not None and hasattr(judge, "end_rest"):
                judge.end_rest()
            self.refresh()

    def _toggle_pause(self) -> None:
        self.app.paused = not self.app.paused
        self.refresh()

    def _open_daily(self) -> None:
        self._run_report_async("日报", "daily")

    def _open_weekly(self) -> None:
        self._run_report_async("周报", "weekly")

    def _open_monthly(self) -> None:
        self._run_report_async("月报", "monthly")

    def _run_report_async(self, what: str, kind: str) -> None:
        """在后台线程生成报表并拉起浏览器，避免 SQLite 汇总与浏览器等待卡顿主界面。"""
        if self._report_busy:
            return
        self._report_busy = True
        for b in self._report_buttons:
            b.setEnabled(False)
        self.lbl_live.setText(f"正在生成{what}…")
        self.lbl_live.show()

        def worker() -> None:
            try:
                from ..report.render import open_in_browser, render_day
                from ..report.summary import render_period
                if kind == "daily":
                    path = render_day(
                        self.app.cfg, self.app.store, day_of(time.time()),
                        open_browser=False, ruleset=getattr(self.app, "rules", None),
                    )
                else:
                    path = render_period(self.app.cfg, self.app.store, kind, open_browser=False)
                opened = bool(open_in_browser(path, self.app.cfg))
                self._report_done.emit(what, path, opened, "")
            except Exception as exc:
                self._report_done.emit(what, None, False, str(exc))

        threading.Thread(target=worker, daemon=True, name=f"report-{kind}").start()

    def _on_report_done(self, what: str, path, opened: bool, err: str) -> None:
        self._report_busy = False
        for b in self._report_buttons:
            b.setEnabled(True)
        if err:
            QMessageBox.warning(self, "生成失败", err)
            self.refresh()
            return
        if opened and path is not None:
            notify_fn = getattr(self.app, "notify", None)
            if callable(notify_fn):
                notify_fn(what, f"已生成并打开 {path.name}")
            self.lbl_live.setText(f"已生成并打开{what}：{path.name}")
            self.lbl_live.show()
            return
        QMessageBox.warning(
            self, what,
            f"已生成，但浏览器没能自动打开。\n\n文件位置：\n{path}\n\n"
            "可以直接到上面这个路径双击打开；也可以在设置里指定 report.browser。")

    def _open_settings(self) -> None:
        from .settings import SettingsDialog
        dlg = SettingsDialog(self.app.cfg, self, app=self.app)
        if dlg.exec():
            dlg.apply()
            self.refresh()

    def _open_fix(self) -> None:
        from .fix import FixDialog
        dlg = FixDialog(self.app, self)
        dlg.exec()
        self.refresh()

    def _toggle_autostart(self) -> None:
        if self._autostart_busy:
            return
        want = self.chk_autostart.isChecked()
        self._autostart_busy = True
        self.chk_autostart.setEnabled(False)

        def worker() -> None:
            try:
                if want:
                    autostart.install()
                else:
                    autostart.uninstall()
                self._autostart_done.emit(autostart.is_installed(), "")
            except Exception as exc:
                self._autostart_done.emit(autostart.is_installed(), str(exc)[:400])

        threading.Thread(target=worker, daemon=True, name="panel-autostart").start()

    def _on_autostart_done(self, installed: bool, err: str) -> None:
        self._autostart_busy = False
        self.chk_autostart.setEnabled(True)
        self.chk_autostart.blockSignals(True)
        self.chk_autostart.setChecked(installed)
        self.chk_autostart.blockSignals(False)
        if err:
            QMessageBox.warning(self, "开机自启设置失败", err)

    def _save_report_time(self, t: QTime) -> None:
        self._pending_report_time = t.toString("HH:mm")
        self._rt_timer.start()

    def _flush_report_time(self) -> None:
        if not self._pending_report_time:
            return
        val = self._pending_report_time
        self._pending_report_time = None
        self.app.cfg["report"]["time"] = val
        config.save(self.app.cfg)
        log.info("日报时间改为 %s", val)

    def _quit(self) -> None:
        if QMessageBox.question(
            self, "退出余光", "退出后不再记录，确定吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        self._flush_report_time()
        self.app.stop()
        from PySide6.QtWidgets import QApplication
        QApplication.quit()

    def closeEvent(self, event) -> None:
        event.ignore()
        self.hide()
