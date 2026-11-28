# -*- coding: utf-8 -*-
"""纠错对话框：把今天判错的段改对，并可以顺手固化成规则。

只列今天「未识别」和低置信度（<0.6）的段——高置信度的段默认不动，
免得手滑把已经判对的东西改坏。
"""
from __future__ import annotations

import time

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout,
                               QLabel, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from ..analyze.aggregate import CATEGORIES, label
from ..capture.store import day_of
from ..judge.learn import Corrections
from .theme import APP_STYLE

COL_CATS = [c for c in CATEGORIES if c != "gap"]


class FixDialog(QDialog):
    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.setWindowTitle("余光 · 纠错与金标沉淀")
        self.setStyleSheet(APP_STYLE)
        self.resize(900, 560)
        self._blocks: list[dict] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        tip = QLabel("默认列今天的「未识别」和低置信度（<0.6）段，可勾选显示全部段。改完点保存；"
                     "勾了「加规则」会写进 config/rules.yaml，「同步写入金标集」会沉淀到 golden.json。")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        root.addWidget(tip)

        self.chk_show_all = QCheckBox("显示今日全部时间段（含高置信度）")
        self.chk_show_all.toggled.connect(self._load)
        root.addWidget(self.chk_show_all)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["时间", "进程", "窗口标题", "现在", "改成", "加规则"])
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setColumnWidth(0, 108)
        self.table.setColumnWidth(1, 150)
        self.table.setColumnWidth(2, 340)
        self.table.setColumnWidth(3, 92)
        self.table.setColumnWidth(4, 114)
        root.addWidget(self.table)

        self.lbl = QLabel("")
        self.lbl.setObjectName("hint")
        root.addWidget(self.lbl)

        row = QHBoxLayout()
        self.chk_golden = QCheckBox("同步写入金标集")
        self.chk_golden.setChecked(True)
        row.addWidget(self.chk_golden)
        row.addStretch()
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        self.btn_save = QPushButton("保存修改")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self._save)
        row.addWidget(btn_close)
        row.addWidget(self.btn_save)
        root.addLayout(row)

        self._load()

    # ---------------------------------------------------------------- 载入
    def _load(self) -> None:
        day = day_of(time.time())
        blocks = [dict(b) for b in self.app.store.blocks(day)]
        show_all = bool(getattr(self, "chk_show_all", None) and self.chk_show_all.isChecked())
        rows = [b for b in blocks
                if b["category"] != "gap"
                and (show_all or b["category"] == "unknown" or float(b["confidence"] or 0) < 0.6)]
        self._blocks = rows[:80]
        self.table.setRowCount(len(self._blocks))
        for i, b in enumerate(self._blocks):
            proc, title, _ = self.app.store.dominant_window(b["start_ts"], b["end_ts"])
            self.table.setItem(i, 0, QTableWidgetItem(
                f'{time.strftime("%H:%M", time.localtime(b["start_ts"]))}-'
                f'{time.strftime("%H:%M", time.localtime(b["end_ts"]))}'))
            self.table.setItem(i, 1, QTableWidgetItem(proc))
            self.table.setItem(i, 2, QTableWidgetItem((title or "")[:60]))
            self.table.setItem(i, 3, QTableWidgetItem(label(b["category"])))
            combo = QComboBox()
            for c in COL_CATS:
                combo.addItem(label(c), c)
            idx = combo.findData(b["category"])
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.table.setCellWidget(i, 4, combo)
            chk = QCheckBox("")
            chk.setChecked(True)
            self.table.setCellWidget(i, 5, chk)
        self.lbl.setText(f"共 {len(self._blocks)} 段；没有要改的就直接关掉。")

    # ---------------------------------------------------------------- 保存
    def _save(self) -> None:
        corr = Corrections(self.app.store)
        changed = 0
        rules = getattr(self.app, "rules", None)
        for i, b in enumerate(self._blocks):
            combo = self.table.cellWidget(i, 4)
            chk = self.table.cellWidget(i, 5)
            new_cat = combo.currentData()
            if new_cat == b["category"]:
                continue
            try:
                corr.apply(b["id"], new_cat,
                           make_rule=bool(chk and chk.isChecked()), ruleset=rules,
                           save_golden=bool(self.chk_golden.isChecked()))
                changed += 1
            except Exception as exc:
                QMessageBox.warning(self, "保存失败", str(exc))
                break
        QMessageBox.information(self, "纠错", f"已修改 {changed} 段。")
        self._load()
