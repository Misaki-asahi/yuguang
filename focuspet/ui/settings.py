# -*- coding: utf-8 -*-
"""偏好设置面板（配置项严控在 20 项内，保存后热更新运行态组件）。"""
from __future__ import annotations

import copy
import os
import time
from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .. import config, maintenance
from ..analyze import vlm
from .theme import APP_STYLE

PRIVACY = [("masked", "脱敏上云（裁掉任务栏后发给「你配置的」模型）"),
           ("local", "全本地（仅允许本机 Ollama，硬拦截任何外部地址）"),
           ("meta_only", "只记元数据（绝不截图、不调外部模型）")]


def _network_state(cfg: dict, mode: str) -> str:
    """把「到底联不联网」按真实代码逻辑说清楚。"""
    if mode == "meta_only":
        return "当前：绝不截图、不调用外部模型，完全不联网"
    endpoint = str(cfg["analyze"].get("endpoint") or "").strip()
    model = str(cfg["analyze"].get("model") or "").strip()
    if mode == "local":
        if endpoint and vlm.is_local_endpoint(endpoint) and model:
            return f"当前：全本地模式 —— 仅连接本机 {endpoint}（{model}），绝不出本机"
        if endpoint and not vlm.is_local_endpoint(endpoint):
            return f"当前：全本地模式已拦断云端地址（{endpoint}），现在完全不出本机"
        return "当前：全本地模式 —— 未配置本机模型地址，完全不联网"
    test_cfg = copy.deepcopy(cfg)
    test_cfg["privacy"]["mode"] = mode
    if not vlm.enabled(test_cfg):
        return "当前：不联网 —— 未配置视觉模型或未设置 Key，截图和标题只留在本机"
    return f"当前：会发送到 {endpoint}（{model}）—— 裁掉任务栏后的截图 + 窗口标题"


class SettingsDialog(QDialog):
    def __init__(self, cfg: dict, parent=None, app=None):
        super().__init__(parent)
        self.cfg = cfg
        self.app = app
        self.setWindowTitle("余光 · 偏好设置")
        self.setStyleSheet(APP_STYLE)
        self.setMinimumWidth(540)

        privacy_box = QGroupBox("隐私与分析")
        form = QFormLayout(privacy_box)
        form.setSpacing(10)

        self.privacy = QComboBox()
        for key, text in PRIVACY:
            self.privacy.addItem(text, key)
        idx = max(0, self.privacy.findData(cfg["privacy"].get("mode", "masked")))
        self.privacy.setCurrentIndex(idx)
        form.addRow("隐私档", self.privacy)

        self.lbl_net = QLabel(_network_state(cfg, self.privacy.currentData()))
        self.lbl_net.setWordWrap(True)
        self.lbl_net.setObjectName("hint")
        self.privacy.currentIndexChanged.connect(self._refresh_net_hint)
        form.addRow("", self.lbl_net)

        self.interval = QSpinBox()
        self.interval.setRange(15, 3600)
        self.interval.setSingleStep(30)
        self.interval.setSuffix(" 秒")
        self.interval.setValue(int(cfg["capture"].get("shot_interval_sec", 600)))
        form.addRow("截图间隔", self.interval)

        self.on_change = QCheckBox("切换窗口时补拍一张（会突破上面的间隔）")
        self.on_change.setChecked(bool(cfg["capture"].get("shot_on_window_change", False)))
        form.addRow("", self.on_change)

        self.shot_fullscreen = QCheckBox("全屏窗口也截图（游戏或全屏视频，黑屏自动跳过）")
        self.shot_fullscreen.setChecked(bool(cfg["capture"].get("shot_fullscreen", False)))
        form.addRow("", self.shot_fullscreen)

        self.batch = QComboBox()
        for m in (5, 10, 15, 30):
            self.batch.addItem(f"{m} 分钟", m)
        self.batch.setCurrentIndex(max(0, self.batch.findData(
            int(cfg["analyze"].get("batch_minutes", 15)))))
        form.addRow("分析批次", self.batch)

        self.budget = QDoubleSpinBox()
        self.budget.setRange(0.0, 50.0)
        self.budget.setSingleStep(0.5)
        self.budget.setPrefix("¥ ")
        self.budget.setValue(float(cfg["analyze"].get("daily_budget_cny", 2.0)))
        form.addRow("每日预算", self.budget)

        # ---------------------------------------------------------- 提醒与桌宠
        judge_box = QGroupBox("提醒与桌宠")
        jform = QFormLayout(judge_box)
        jform.setSpacing(10)

        self.off_task = QSpinBox()
        self.off_task.setRange(1, 30)
        self.off_task.setSuffix(" 分钟")
        self.off_task.setValue(int(cfg["judge"].get("off_task_minutes", 3)))
        jform.addRow("离题判定阈值", self.off_task)

        self.cooldown = QSpinBox()
        self.cooldown.setRange(5, 120)
        self.cooldown.setSuffix(" 分钟")
        self.cooldown.setValue(int(cfg["judge"].get("cooldown_minutes", 10)))
        jform.addRow("提醒冷却", self.cooldown)

        self.rest_minutes = QSpinBox()
        self.rest_minutes.setRange(5, 60)
        self.rest_minutes.setSingleStep(5)
        self.rest_minutes.setSuffix(" 分钟")
        self.rest_minutes.setValue(int(cfg["judge"].get("rest_minutes", 10)))
        jform.addRow("默认小休时长", self.rest_minutes)

        self.pet_wander = QCheckBox("允许桌宠在屏幕上自由踱步")
        self.pet_wander.setChecked(bool(cfg["ui"].get("pet_wander", False)))
        jform.addRow("", self.pet_wander)

        # ---------------------------------------------------------- 数据与缓存
        data_box = QGroupBox("数据与缓存")
        dform = QFormLayout(data_box)
        dform.setSpacing(10)

        self.shot_days = QSpinBox()
        self.shot_days.setRange(1, 365)
        self.shot_days.setSuffix(" 天")
        self.shot_days.setValue(int(cfg["retention"].get("shots_days", 7)))
        dform.addRow("截图保留", self.shot_days)

        self.sample_days = QSpinBox()
        self.sample_days.setRange(1, 3650)
        self.sample_days.setSuffix(" 天")
        self.sample_days.setValue(int(cfg["retention"].get("samples_days", 30)))
        dform.addRow("明细保留", self.sample_days)

        self.auto_clean = QCheckBox("启动时和每天出日报后自动清理")
        self.auto_clean.setChecked(bool(cfg["retention"].get("auto_clean", True)))
        dform.addRow("", self.auto_clean)

        row = QHBoxLayout()
        btn_shots = QPushButton("查看截图")
        btn_shots.clicked.connect(self._open_shots)
        btn_data = QPushButton("打开工作区目录")
        btn_data.clicked.connect(self._open_workspace)
        btn_clean = QPushButton("立即清理")
        btn_clean.clicked.connect(self._cleanup_now)
        for b in (btn_shots, btn_data, btn_clean):
            row.addWidget(b)
        dform.addRow(row)

        hint = QLabel("点击「保存」后立即生效；配置文件位于 focuspet/config.yaml。")
        hint.setObjectName("hint")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        ok_btn = buttons.button(QDialogButtonBox.Ok)
        ok_btn.setText("保存")
        ok_btn.setObjectName("primary")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        content = QWidget()
        content.setStyleSheet("background:transparent;")
        c_lay = QVBoxLayout(content)
        c_lay.setContentsMargins(0, 0, 4, 0)
        c_lay.setSpacing(12)
        c_lay.addWidget(privacy_box)
        c_lay.addWidget(judge_box)
        c_lay.addWidget(data_box)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)

        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(12)
        box.addWidget(scroll, 1)
        box.addWidget(hint)
        box.addWidget(buttons)
        self.resize(560, 740)

    def _refresh_net_hint(self) -> None:
        self.lbl_net.setText(_network_state(self.cfg, self.privacy.currentData()))

    # ------------------------------------------------------------ 数据按钮
    def _open_shots(self) -> None:
        day = time.strftime("%Y-%m-%d")
        today = Path(config.SHOTS) / day
        target = today if today.exists() else Path(config.SHOTS)
        if not target.exists():
            QMessageBox.information(self, "还没有截图",
                                    "这个时间点还没有截图，先让余光跑一会儿。")
            return
        try:
            os.startfile(str(target))
        except Exception as exc:
            QMessageBox.warning(self, "打不开", f"{target}\n{exc}")

    def _open_workspace(self) -> None:
        root = Path(config.ROOT).parent
        try:
            os.startfile(str(root))
        except Exception as exc:
            QMessageBox.warning(self, "打不开", f"{root}\n{exc}")

    def _cleanup_now(self) -> None:
        shots_d = self.shot_days.value()
        samples_d = self.sample_days.value()
        if QMessageBox.question(
            self,
            "确认立即清理",
            f"将按当前输入值永久清理超过 {shots_d} 天的截图与超过 {samples_d} 天的明细"
            "（不会影响历史时间块与汇总报表）。确定吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        # 使用临时副本清理，不提前污染内存中的 self.cfg（点取消时保持原配置）
        tmp_cfg = copy.deepcopy(self.cfg)
        tmp_cfg["retention"]["shots_days"] = shots_d
        tmp_cfg["retention"]["samples_days"] = samples_d
        tmp_cfg["retention"]["auto_clean"] = self.auto_clean.isChecked()
        store = getattr(self.app, "store", None) if self.app is not None else None
        try:
            res = maintenance.clean_all(tmp_cfg, store=store)
        except Exception as exc:
            QMessageBox.warning(self, "清理失败", str(exc))
            return
        QMessageBox.information(
            self, "清理完成",
            f"删除截图目录 {res['shot_days_removed']} 个、"
            f"日志 {res['log_files_removed']} 个、明细 {res['samples_removed']} 条\n"
            f"释放 {maintenance.human_size(res['freed_bytes'])}，"
            f"保留最近 {res['kept_days']} 天。")

    # ------------------------------------------------------------ 保存
    def _sync_retention(self) -> None:
        self.cfg["retention"]["shots_days"] = self.shot_days.value()
        self.cfg["retention"]["samples_days"] = self.sample_days.value()
        self.cfg["retention"]["auto_clean"] = self.auto_clean.isChecked()

    def apply(self) -> None:
        self.cfg["privacy"]["mode"] = self.privacy.currentData()
        self.cfg["capture"]["shot_interval_sec"] = self.interval.value()
        self.cfg["capture"]["shot_on_window_change"] = self.on_change.isChecked()
        self.cfg["capture"]["shot_fullscreen"] = self.shot_fullscreen.isChecked()
        self.cfg["analyze"]["batch_minutes"] = self.batch.currentData()
        self.cfg["judge"]["off_task_minutes"] = self.off_task.value()
        self.cfg["judge"]["cooldown_minutes"] = self.cooldown.value()
        self.cfg["judge"]["rest_minutes"] = self.rest_minutes.value()
        self.cfg["ui"]["pet_wander"] = self.pet_wander.isChecked()
        self.cfg["analyze"]["daily_budget_cny"] = self.budget.value()
        self._sync_retention()
        config.save(self.cfg)
        apply_fn = getattr(self.app, "apply_runtime_settings", None) if self.app is not None else None
        if callable(apply_fn):
            apply_fn()
