# -*- coding: utf-8 -*-
"""托盘、菜单与界面装配（设计方案 7 节 / 13.3）。

线程与界面之间只走队列：Qt 控件绝不能被后台线程直接碰，
所以采集线程把提醒塞进 UiBridge，界面用 QTimer 每 400ms 取一次。
"""
from __future__ import annotations

import queue
import sys
import time

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QSystemTrayIcon

from ..capture.store import day_of
from ..log import get
from .fix import FixDialog
from .icons import app_icon
from .panel import ControlPanel
from .pet import Pet
from .settings import SettingsDialog
from .theme import APP_STYLE

log = get("tray")


class UiBridge:
    """线程 → 界面的单向队列。"""

    def __init__(self):
        self.q: queue.Queue = queue.Queue()

    def push(self, level: int, text: str) -> None:
        self.q.put((level, text))

    def drain(self):
        out = []
        while True:
            try:
                out.append(self.q.get_nowait())
            except queue.Empty:
                return out


def _icon() -> QIcon:
    """图标来自 focuspet/assets/icon.ico，文件缺失时才退回代码画的简笔脸。"""
    return app_icon()


class Tray(QSystemTrayIcon):
    def __init__(self, app, pet: Pet, bridge: UiBridge):
        super().__init__(_icon())
        self.app = app
        self.pet = pet
        self.bridge = bridge
        self.panel = None
        self.setToolTip("余光 · 用余光看着你")
        self._build_menu()
        self.activated.connect(self._on_activated)

        self._poll = QTimer(self)
        self._poll.timeout.connect(self._drain)
        self._poll.start(400)

    # ---------------------------------------------------------------- 菜单
    def _build_menu(self) -> None:
        m = QMenu()
        m.setStyleSheet(APP_STYLE)

        self.act_panel = QAction("打开控制面板", m)
        self.act_panel.triggered.connect(self.open_panel)
        self.act_focus = QAction("设定目标…", m)
        self.act_focus.triggered.connect(self._start_focus)
        self.act_rest = QAction("小休 10 分钟", m)
        self.act_rest.triggered.connect(self._toggle_rest)

        self.act_pause = QAction("暂停采集", m)
        self.act_pause.setCheckable(True)
        self.act_pause.triggered.connect(self._toggle_pause)

        self.act_report = QAction("今日日报", m)
        self.act_report.triggered.connect(self._open_report)
        self.act_weekly = QAction("本周周报", m)
        self.act_weekly.triggered.connect(lambda: self._open_period("weekly"))
        self.act_monthly = QAction("本月月报", m)
        self.act_monthly.triggered.connect(lambda: self._open_period("monthly"))

        self.act_fix = QAction("纠错与习惯…", m)
        self.act_fix.triggered.connect(self._open_fix)
        self.act_settings = QAction("偏好设置…", m)
        self.act_settings.triggered.connect(self._open_settings)
        self.act_quit = QAction("退出余光", m)
        self.act_quit.triggered.connect(self._quit)

        m.addAction(self.act_panel)
        m.addAction(self.act_focus)
        m.addAction(self.act_rest)
        m.addSeparator()
        m.addAction(self.act_report)
        m.addAction(self.act_weekly)
        m.addAction(self.act_monthly)
        m.addSeparator()
        m.addAction(self.act_pause)
        m.addAction(self.act_fix)
        m.addAction(self.act_settings)
        m.addSeparator()
        m.addAction(self.act_quit)
        self.menu = m
        self.setContextMenu(m)
        m.aboutToShow.connect(self._refresh_labels)

    def _refresh_labels(self) -> None:
        """菜单文案同步当前目标、小休与暂停状态。"""
        try:
            goal = self.app.store.active_goal()
        except Exception:
            goal = None
        self.act_focus.setText("更换目标…" if goal else "设定目标…")

        judge = getattr(self.app, "judge", None)
        rem = judge.rest_remaining() if (judge and hasattr(judge, "rest_remaining")) else 0
        if rem > 0:
            rem_min = max(1, (rem + 59) // 60)
            self.act_rest.setText(f"结束小休（剩 {rem_min} 分钟）")
        else:
            mins = int(self.app.cfg["judge"].get("rest_minutes", 10))
            self.act_rest.setText(f"小休 {mins} 分钟")

        self.act_pause.setChecked(bool(self.app.paused))
        self.act_pause.setText("继续采集" if self.app.paused else "暂停采集")

    def _on_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.open_panel()

    def open_panel(self, focus_goal: bool = False) -> None:
        if self.panel is None:
            self.panel = ControlPanel(self.app)
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()
        self.panel.refresh()
        if focus_goal:
            self.panel.focus_goal()

    def message(self, title: str, text: str) -> None:
        self.showMessage(title, text, QSystemTrayIcon.Information, 3000)

    # ---------------------------------------------------------------- 动作
    def _start_focus(self):
        goal = self.app.store.active_goal()
        title = "更换目标" if goal else "设定目标"
        text, ok = QInputDialog.getText(
            None, title, "今天要做什么？（一句话即可）",
            text=goal["text"] if goal else "",
        )
        if ok and text.strip():
            self.app.store.set_goal(text.strip())
            judge = getattr(self.app, "judge", None)
            if judge is not None and hasattr(judge, "end_rest"):
                judge.end_rest()
            if self.panel is not None:
                self.panel.refresh()
            self.message("余光", f"记下了：{text.strip()}")

    def _toggle_rest(self):
        judge = getattr(self.app, "judge", None)
        if judge is None or not hasattr(judge, "rest_remaining"):
            return
        if judge.rest_remaining() > 0:
            judge.end_rest()
            self.message("余光", "小休已结束")
        else:
            judge.start_rest()
            mins = int(self.app.cfg["judge"].get("rest_minutes", 10))
            self.message("余光", f"已开启小休 {mins} 分钟，期间不提醒")
        if self.panel is not None:
            self.panel.refresh()

    def _toggle_pause(self, checked: bool):
        self.app.paused = checked
        self.act_pause.setText("继续采集" if checked else "暂停采集")
        if self.panel is not None:
            self.panel.refresh()
        self.message("余光", "采集已暂停" if checked else "采集已恢复")

    def _open_report(self):
        from ..report.render import render_day
        try:
            path = render_day(self.app.cfg, self.app.store, day_of(time.time()),
                              ruleset=getattr(self.app, "rules", None))
            self.message("余光", f"日报已生成：{path.name}")
        except Exception as exc:
            log.warning("托盘生成日报失败：%s", exc)
            self.message("余光", f"日报生成失败：{exc}")

    def _open_period(self, kind: str):
        from ..report.summary import render_period
        what = "周报" if kind == "weekly" else "月报"
        try:
            path = render_period(self.app.cfg, self.app.store, kind)
            self.message("余光", f"{what}已生成：{path.name}")
        except Exception as exc:
            log.warning("托盘生成%s失败：%s", what, exc)
            self.message("余光", f"{what}生成失败：{exc}")

    def _dialog_parent(self):
        return self.panel if (self.panel is not None and self.panel.isVisible()) else None

    def _open_fix(self):
        dlg = FixDialog(self.app, self._dialog_parent())
        dlg.raise_()
        dlg.activateWindow()
        dlg.exec()
        if self.panel is not None:
            self.panel.refresh()

    def _open_settings(self):
        dlg = SettingsDialog(self.app.cfg, self._dialog_parent(), app=self.app)
        dlg.raise_()
        dlg.activateWindow()
        if dlg.exec():
            dlg.apply()
            if self.panel is not None:
                self.panel.refresh()
            self.message("余光", "偏好设置已保存")

    def _quit(self):
        self.app.stop()
        QApplication.quit()

    # ---------------------------------------------------------------- 队列
    def _drain(self):
        for level, text in self.bridge.drain():
            if level == -1:                 # 来自「第二次启动」的唤起请求
                log.info("收到唤起请求，打开控制面板")
                self.open_panel()
                continue
            if level == -2:                 # 系统通知：日报 / 周报 / 月报生成
                self.showMessage("余光", text, QSystemTrayIcon.Information, 6000)
                continue
            if self.pet.mode != "hidden":
                self.pet.alert(text, 5000, level)
            else:
                self.showMessage("余光", text, QSystemTrayIcon.Information, 4000)


def run_ui(app, show_panel: bool = False) -> int:
    qapp = QApplication(sys.argv)
    qapp.setQuitOnLastWindowClosed(False)
    qapp.setApplicationName("余光")
    qapp.setApplicationDisplayName("余光")
    qapp.setWindowIcon(app_icon())

    bridge = UiBridge()
    app.bridge = bridge
    pet = Pet(app.cfg, app=app)
    app.pet = pet
    tray = Tray(app, pet, bridge)
    pet.tray = tray
    tray.show()

    if pet.mode != "hidden":
        QTimer.singleShot(400, pet.ensure_on_screen)

    if show_panel:
        QTimer.singleShot(300, tray.open_panel)

    def _ask_goal_on_start():
        try:
            if app.store.active_goal():
                return
            log.info("今天还没声明目标，直接打开控制面板")
            tray.open_panel(focus_goal=True)
        except Exception:
            log.debug("启动时打开面板失败", exc_info=True)

    QTimer.singleShot(1200, _ask_goal_on_start)

    def _nudge_goal():
        try:
            if app.store.active_goal():
                return
            if tray.panel is not None and tray.panel.isVisible():
                return
            tray.message("余光", "今天还没声明目标。右键托盘 →「设定目标…」，"
                                "否则只统计时长，不判定是否跑偏。")
        except Exception:
            pass

    QTimer.singleShot(60_000, _nudge_goal)

    from .. import ipc
    ipc.serve(lambda: bridge.push(-1, ""))

    log.info("托盘状态：系统可用=%s，图标已显示=%s，支持气泡=%s",
             QSystemTrayIcon.isSystemTrayAvailable(), tray.isVisible(),
             QSystemTrayIcon.supportsMessages())

    tray.message("余光", "开始记录。点击托盘图标可打开控制面板。")
    app.start()
    try:
        return qapp.exec()
    finally:
        ipc.cleanup()
        app.stop()
