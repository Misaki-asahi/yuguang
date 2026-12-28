# -*- coding: utf-8 -*-
"""偏好设置面板（配置项严控在 20 项内，保存后热更新运行态组件）。"""
from __future__ import annotations

import copy
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog,
                               QDoubleSpinBox, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .. import config, maintenance
from ..analyze import vlm
from .theme import APP_STYLE

PRIVACY = [("masked", "脱敏上云（裁掉任务栏后发给已配置的 HTTPS 模型）"),
           ("local", "全本地（仅连本机回环接口，如本机 Ollama）"),
           ("meta_only", "只记元数据（绝不截图、不调外部模型）")]


def _network_state(cfg: dict, mode: str) -> str:
    """把「到底联不联网」按真实代码逻辑说清楚。"""
    if mode == "meta_only":
        return "当前：绝不截图、不调用外部模型，完全不联网"
    endpoint = str(cfg["analyze"].get("endpoint") or "").strip()
    model = str(cfg["analyze"].get("model") or "").strip()
    if mode == "local":
        if endpoint and vlm.is_local_endpoint(endpoint) and model:
            return f"当前：全本地模式，仅连接本机回环 {endpoint}（{model}），绝不出本机"
        if endpoint and not vlm.is_local_endpoint(endpoint):
            return f"当前：全本地模式已拦断非本机地址（{endpoint}），现在完全不出本机"
        return "当前：全本地模式，未配置本机回环模型地址，完全不联网"
    test_cfg = copy.deepcopy(cfg)
    test_cfg["privacy"]["mode"] = mode
    if endpoint and not vlm.is_local_endpoint(endpoint) and not endpoint.lower().startswith("https://"):
        return f"当前不联网：远端模型地址必须使用 https://（已拦截 {endpoint}）"
    if not vlm.enabled(test_cfg):
        return "当前不联网：未配置视觉模型或未设置 Key，截图与标题只留本机"
    return f"当前：发送至 {endpoint}（{model}），含裁掉任务栏的截图与窗口标题"


class SettingsDialog(QDialog):
    _clean_done = Signal(object, str)

    @staticmethod
    def _add_form_row(form: QFormLayout, label_text: str, widget_or_layout) -> None:
        """统一三组表单左列标签宽度，保证全窗输入框左边缘严丝合缝在同一垂线（兼容高 DPI 缩放）。"""
        lbl = QLabel(label_text)
        lbl.setMinimumWidth(96)
        form.addRow(lbl, widget_or_layout)

    @staticmethod
    def _make_section_card(title: str) -> tuple[QFrame, QFormLayout]:
        """构建与控制面板一致的素纸分组卡片与内部标题。"""
        card = QFrame()
        card.setObjectName("surface")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 9, 14, 9)
        lay.setSpacing(5)
        hdr = QLabel(title)
        hdr.setObjectName("sectionTitle")
        lay.addWidget(hdr)
        form = QFormLayout()
        form.setContentsMargins(0, 1, 0, 0)
        form.setSpacing(5)
        lay.addLayout(form)
        return card, form

    def __init__(self, cfg: dict, parent=None, app=None):
        super().__init__(parent)
        self.cfg = cfg
        self.app = app
        self._clean_busy = False
        self.setWindowTitle("余光 · 偏好设置")
        self.setStyleSheet(APP_STYLE)
        self.setMinimumWidth(540)
        self._clean_done.connect(self._on_clean_done, Qt.QueuedConnection)

        privacy_box, form = self._make_section_card("隐私与分析")

        self.privacy = QComboBox()
        for key, text in PRIVACY:
            self.privacy.addItem(text, key)
        idx = max(0, self.privacy.findData(cfg["privacy"].get("mode", "masked")))
        self.privacy.setCurrentIndex(idx)
        self._add_form_row(form, "隐私档", self.privacy)

        self.lbl_net = QLabel(_network_state(cfg, self.privacy.currentData()))
        self.lbl_net.setWordWrap(True)
        self.lbl_net.setObjectName("hint")
        self.privacy.currentIndexChanged.connect(self._refresh_net_hint)
        self._add_form_row(form, "", self.lbl_net)

        self.interval = QSpinBox()
        self.interval.setRange(15, 3600)
        self.interval.setSingleStep(30)
        self.interval.setSuffix(" 秒")
        self.interval.setFixedWidth(108)
        self.interval.setValue(int(cfg["capture"].get("shot_interval_sec", 600)))
        self._add_form_row(form, "截图间隔", self.interval)

        self.on_change = QCheckBox("切换窗口时补拍一张（会突破上面的间隔）")
        self.on_change.setChecked(bool(cfg["capture"].get("shot_on_window_change", False)))
        self._add_form_row(form, "", self.on_change)

        self.shot_fullscreen = QCheckBox("全屏窗口也截图（游戏或全屏视频，黑屏自动跳过）")
        self.shot_fullscreen.setChecked(bool(cfg["capture"].get("shot_fullscreen", False)))
        self._add_form_row(form, "", self.shot_fullscreen)

        batch_budget = QHBoxLayout()
        batch_budget.setSpacing(10)
        self.batch = QComboBox()
        self.batch.setFixedWidth(108)
        for m in (5, 10, 15, 30):
            self.batch.addItem(f"{m} 分钟", m)
        self.batch.setCurrentIndex(max(0, self.batch.findData(
            int(cfg["analyze"].get("batch_minutes", 15)))))
        batch_budget.addWidget(self.batch)
        batch_budget.addSpacing(14)
        lbl_budget = QLabel("每日预算")
        batch_budget.addWidget(lbl_budget)
        self.budget = QDoubleSpinBox()
        self.budget.setRange(0.0, 50.0)
        self.budget.setSingleStep(0.5)
        self.budget.setPrefix("¥ ")
        self.budget.setFixedWidth(108)
        self.budget.setValue(float(cfg["analyze"].get("daily_budget_cny", 2.0)))
        batch_budget.addWidget(self.budget)
        batch_budget.addStretch()
        self._add_form_row(form, "分析批次", batch_budget)

        # ---------------------------------------------------------- 提醒与桌宠
        judge_box, jform = self._make_section_card("提醒与桌宠")

        self.off_task = QSpinBox()
        self.off_task.setRange(1, 30)
        self.off_task.setSuffix(" 分钟")
        self.off_task.setFixedWidth(108)
        self.off_task.setValue(int(cfg["judge"].get("off_task_minutes", 3)))
        self._add_form_row(jform, "离题判定阈值", self.off_task)

        self.cooldown = QSpinBox()
        self.cooldown.setRange(5, 120)
        self.cooldown.setSuffix(" 分钟")
        self.cooldown.setFixedWidth(108)
        self.cooldown.setValue(int(cfg["judge"].get("cooldown_minutes", 10)))
        self._add_form_row(jform, "提醒冷却", self.cooldown)

        self.rest_minutes = QSpinBox()
        self.rest_minutes.setRange(5, 60)
        self.rest_minutes.setSingleStep(5)
        self.rest_minutes.setSuffix(" 分钟")
        self.rest_minutes.setFixedWidth(108)
        self.rest_minutes.setValue(int(cfg["judge"].get("rest_minutes", 10)))
        self._add_form_row(jform, "默认小休时长", self.rest_minutes)

        self.pet_wander = QCheckBox("允许桌宠在屏幕上自由踱步")
        self.pet_wander.setChecked(bool(cfg["ui"].get("pet_wander", False)))
        self._add_form_row(jform, "", self.pet_wander)

        # ---------------------------------------------------------- 数据与缓存
        data_box, dform = self._make_section_card("数据与缓存")

        ret_row = QHBoxLayout()
        ret_row.setSpacing(10)
        self.shot_days = QSpinBox()
        self.shot_days.setRange(1, 365)
        self.shot_days.setSuffix(" 天")
        self.shot_days.setFixedWidth(108)
        self.shot_days.setValue(int(cfg["retention"].get("shots_days", 7)))
        ret_row.addWidget(self.shot_days)
        ret_row.addSpacing(14)
        lbl_sd = QLabel("明细保留")
        ret_row.addWidget(lbl_sd)
        self.sample_days = QSpinBox()
        self.sample_days.setRange(1, 3650)
        self.sample_days.setSuffix(" 天")
        self.sample_days.setFixedWidth(108)
        self.sample_days.setValue(int(cfg["retention"].get("samples_days", 30)))
        ret_row.addWidget(self.sample_days)
        ret_row.addStretch()
        self._add_form_row(dform, "截图保留", ret_row)

        self.auto_clean = QCheckBox("启动时和每天出日报后自动清理")
        self.auto_clean.setChecked(bool(cfg["retention"].get("auto_clean", True)))
        self._add_form_row(dform, "", self.auto_clean)

        row = QHBoxLayout()
        row.setSpacing(8)
        btn_shots = QPushButton("查看截图")
        btn_shots.clicked.connect(self._open_shots)
        btn_data = QPushButton("打开目录")
        btn_data.clicked.connect(self._open_workspace)
        self.btn_clean = QPushButton("立即清理")
        self.btn_clean.clicked.connect(self._cleanup_now)
        self.btn_rotate_token = QPushButton("作废旧日报令牌")
        self.btn_rotate_token.setToolTip("立即轮换本机回写令牌，使所有已生成或误分享的旧日报 HTML 无法再修改本机数据")
        self.btn_rotate_token.clicked.connect(self._rotate_token)
        for b in (btn_shots, btn_data, self.btn_clean, self.btn_rotate_token):
            row.addWidget(b)
        dform.addRow(row)

        # 统一全应用弹窗按钮顺序：次操作「取消」在左，主操作「保存」在右
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        hint = QLabel("保存后立即生效")
        hint.setObjectName("hint")
        hint.setToolTip(f"配置文件路径：{config.CONFIG_PATH}")
        btn_row.addWidget(hint)
        btn_row.addStretch()
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save = QPushButton("保存")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_save)

        content = QWidget()
        content.setStyleSheet("background:transparent;")
        c_lay = QVBoxLayout(content)
        c_lay.setContentsMargins(0, 2, 0, 4)
        c_lay.setSpacing(8)
        c_lay.addWidget(privacy_box)
        c_lay.addWidget(judge_box)
        c_lay.addWidget(data_box)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)

        sep = QFrame()
        sep.setObjectName("hdiv")

        box = QVBoxLayout(self)
        box.setContentsMargins(18, 14, 18, 14)
        box.setSpacing(8)
        box.addWidget(scroll, 1)
        box.addWidget(sep)
        box.addLayout(btn_row)

        screen = QGuiApplication.primaryScreen()
        max_h = (screen.availableGeometry().height() - 48) if screen is not None else 920
        ideal_h = min(920, content.sizeHint().height() + 120)
        self.resize(560, min(ideal_h, max(620, max_h)))
        self._force_closing = False
        self._refresh_net_hint()
        self._init_snapshot = self._current_snapshot()

    def _current_snapshot(self) -> tuple:
        return (
            self.privacy.currentData(),
            self.interval.value(),
            self.on_change.isChecked(),
            self.shot_fullscreen.isChecked(),
            self.batch.currentData(),
            round(self.budget.value(), 2),
            self.off_task.value(),
            self.cooldown.value(),
            self.rest_minutes.value(),
            self.pet_wander.isChecked(),
            self.shot_days.value(),
            self.sample_days.value(),
            self.auto_clean.isChecked(),
        )

    def _has_unsaved_edits(self) -> bool:
        return self._current_snapshot() != self._init_snapshot

    def _confirm_discard_if_dirty(self) -> bool:
        if self._force_closing or not self._has_unsaved_edits():
            return True
        ans = QMessageBox.question(
            self,
            "放弃未保存设置？",
            "当前有尚未保存的偏好设置改动，确定放弃并关闭吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return ans == QMessageBox.Yes

    def accept(self) -> None:
        self._force_closing = True
        super().accept()

    def reject(self) -> None:
        if not self._confirm_discard_if_dirty():
            return
        self._force_closing = True
        super().reject()

    def closeEvent(self, event) -> None:
        if not self._confirm_discard_if_dirty():
            event.ignore()
            return
        self._force_closing = True
        super().closeEvent(event)

    def _refresh_net_hint(self) -> None:
        mode = str(self.privacy.currentData() or "masked")
        self.lbl_net.setText(_network_state(self.cfg, mode))
        # meta_only 绝不截图/不调模型，local 不消耗云端预算：联动置灰无关控件避免误导
        allow_shots = (mode != "meta_only")
        for w in (self.interval, self.on_change, self.shot_fullscreen):
            w.setEnabled(allow_shots)
        self.budget.setEnabled(mode == "masked")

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
        if self._clean_busy:
            return
        shots_d = self.shot_days.value()
        samples_d = self.sample_days.value()
        if QMessageBox.question(
            self,
            "确认立即清理",
            f"将按当前输入值永久清理超过 {shots_d} 天的截图（含归档图）与超过 {samples_d} 天的明细"
            "（不会影响历史时间块与汇总报表）。确定吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        # 使用临时副本并在后台线程清理，绝不提前污染 self.cfg 也不冻结 GUI 主线程
        tmp_cfg = copy.deepcopy(self.cfg)
        tmp_cfg["retention"]["shots_days"] = shots_d
        tmp_cfg["retention"]["samples_days"] = samples_d
        tmp_cfg["retention"]["auto_clean"] = self.auto_clean.isChecked()
        store = getattr(self.app, "store", None) if self.app is not None else None
        self._clean_busy = True
        self.btn_clean.setEnabled(False)
        self.btn_clean.setText("正在清理…")

        def worker() -> None:
            try:
                res = maintenance.clean_all(tmp_cfg, store=store)
                try:
                    self._clean_done.emit(res, "")
                except RuntimeError:
                    pass
            except Exception as exc:
                try:
                    self._clean_done.emit(None, str(exc))
                except RuntimeError:
                    pass

        threading.Thread(target=worker, daemon=True, name="settings-clean").start()

    def _rotate_token(self) -> None:
        if QMessageBox.question(
            self,
            "作废旧日报令牌",
            "轮换后，此前已生成的所有日报 HTML 将无法再通过页面修改本机记录（重新打开日报即可恢复）。确定立即作废旧令牌吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        try:
            rot_fn = getattr(self.app, "rotate_label_token", None) if self.app is not None else None
            if callable(rot_fn):
                rot_fn()
            else:
                from ..label_server import rotate_label_token
                store = getattr(self.app, "store", None) if self.app is not None else None
                if store is None:
                    raise RuntimeError("当前未连接到本地数据库")
                rotate_label_token(store)
            QMessageBox.information(
                self, "已轮换令牌",
                "旧日报回写令牌已立即作废。需要继续校准时，从托盘或控制面板重新打开今日日报即可。"
            )
        except Exception as exc:
            QMessageBox.warning(self, "轮换失败", str(exc))

    def _on_clean_done(self, res, err: str) -> None:
        self._clean_busy = False
        self.btn_clean.setEnabled(True)
        self.btn_clean.setText("立即清理")
        notify_fn = getattr(self.app, "notify", None) if self.app is not None else None
        if err:
            if self.isVisible():
                QMessageBox.warning(self, "清理失败", err)
            elif callable(notify_fn):
                notify_fn("数据清理失败", err)
            return
        if not isinstance(res, dict):
            return
        g_cnt = int(res.get("golden_shots_removed") or 0)
        dm_cnt = int(res.get("demo_shots_removed") or 0)
        extra = ""
        if g_cnt:
            extra += f"、归档图 {g_cnt} 张"
        if dm_cnt:
            extra += f"、演示图目录 {dm_cnt} 个"
        summary = (
            f"删除截图目录 {res['shot_days_removed']} 个{extra}、"
            f"日志 {res['log_files_removed']} 个、明细 {res['samples_removed']} 条，"
            f"释放 {maintenance.human_size(res['freed_bytes'])}"
        )
        if self.isVisible():
            QMessageBox.information(
                self, "清理完成",
                f"{summary}，保留最近 {res['kept_days']} 天。"
            )
        elif callable(notify_fn):
            notify_fn("数据清理完成", summary)

    # ------------------------------------------------------------ 保存
    def apply(self) -> None:
        # 先在副本上构造并成功落盘，再提交到内存 self.cfg，避免写盘失败留下脏内存态
        staged = copy.deepcopy(self.cfg)
        staged["privacy"]["mode"] = self.privacy.currentData()
        staged["capture"]["shot_interval_sec"] = self.interval.value()
        staged["capture"]["shot_on_window_change"] = self.on_change.isChecked()
        staged["capture"]["shot_fullscreen"] = self.shot_fullscreen.isChecked()
        staged["analyze"]["batch_minutes"] = self.batch.currentData()
        staged["judge"]["off_task_minutes"] = self.off_task.value()
        staged["judge"]["cooldown_minutes"] = self.cooldown.value()
        staged["judge"]["rest_minutes"] = self.rest_minutes.value()
        staged["ui"]["pet_wander"] = self.pet_wander.isChecked()
        staged["analyze"]["daily_budget_cny"] = self.budget.value()
        staged["retention"]["shots_days"] = self.shot_days.value()
        staged["retention"]["samples_days"] = self.sample_days.value()
        staged["retention"]["auto_clean"] = self.auto_clean.isChecked()
        config.save(staged)
        for sec in ("privacy", "capture", "analyze", "judge", "ui", "retention"):
            self.cfg[sec].update(staged[sec])
        self._init_snapshot = self._current_snapshot()
        apply_fn = getattr(self.app, "apply_runtime_settings", None) if self.app is not None else None
        if callable(apply_fn):
            apply_fn()
