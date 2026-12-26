# -*- coding: utf-8 -*-
"""纠错与习惯规则窗口：修正今日时间段分类，并管理本地私有规则（data/user_rules.yaml）。"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout,
                               QLabel, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ..analyze.aggregate import CATEGORIES, label
from ..analyze.rules import RuleSet
from ..capture.store import day_of
from ..judge.learn import Corrections, _rule_keyword
from .theme import APP_STYLE

COL_CATS = [c for c in CATEGORIES if c != "gap"]


def _readonly_item(text: str) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    return item


def _center_check(checked: bool = False) -> tuple[QWidget, QCheckBox]:
    wrap = QWidget()
    lay = QHBoxLayout(wrap)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setAlignment(Qt.AlignCenter)
    chk = QCheckBox()
    chk.setChecked(checked)
    lay.addWidget(chk)
    return wrap, chk


class FixDialog(QDialog):
    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.setWindowTitle("余光 · 纠错与习惯规则")
        self.setStyleSheet(APP_STYLE)
        self.resize(980, 600)
        self._blocks: list[dict] = []
        self._rules_rows: list[dict] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs)

        # ---- 页签 1：今日时间段纠错
        tab_fix = QWidget()
        fix_lay = QVBoxLayout(tab_fix)
        fix_lay.setContentsMargins(12, 12, 12, 12)
        fix_lay.setSpacing(10)

        tip = QLabel(
            "默认只列今天「未识别」与拿不准的时间段；勾「显示今日全部时间段」可查看全天。"
            "仅勾选「记住规则」的条目会写入本机个人规则（不修改仓库文件、绝不上云端）。"
        )
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        fix_lay.addWidget(tip)

        self.chk_show_all = QCheckBox("显示今日全部时间段（含高置信度）")
        self.chk_show_all.toggled.connect(self._load_blocks)
        fix_lay.addWidget(self.chk_show_all)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels([
            "时间", "进程", "窗口标题", "现在", "改成", "匹配关键词（留空=整款软件）", "记住规则", "免提醒"
        ])
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setColumnWidth(0, 96)
        self.table.setColumnWidth(1, 130)
        self.table.setColumnWidth(2, 230)
        self.table.setColumnWidth(3, 84)
        self.table.setColumnWidth(4, 106)
        self.table.setColumnWidth(5, 170)
        self.table.setColumnWidth(6, 72)
        self.table.setColumnWidth(7, 62)
        fix_lay.addWidget(self.table)

        self.lbl = QLabel("")
        self.lbl.setObjectName("hint")
        fix_lay.addWidget(self.lbl)

        row_btn = QHBoxLayout()
        row_btn.addStretch()
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        self.btn_save = QPushButton("保存修改")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self._save_blocks)
        row_btn.addWidget(btn_close)
        row_btn.addWidget(self.btn_save)
        fix_lay.addLayout(row_btn)

        # ---- 页签 2：我的习惯规则
        tab_rules = QWidget()
        rules_lay = QVBoxLayout(tab_rules)
        rules_lay.setContentsMargins(12, 12, 12, 12)
        rules_lay.setSpacing(10)

        rtip = QLabel(
            "这里管理你本机私有规则（focuspet/data/user_rules.yaml）：仅影响本机判断，"
            "拉取新版代码不会被覆盖，也绝不上传云端。双击「匹配关键词」可直接修改，留空代表匹配整款软件。"
        )
        rtip.setObjectName("hint")
        rtip.setWordWrap(True)
        rules_lay.addWidget(rtip)

        self.rules_table = QTableWidget(0, 7)
        self.rules_table.setHorizontalHeaderLabels([
            "启用", "软件进程", "匹配关键词（留空=整款）", "归类", "免提醒", "更新时间", "操作"
        ])
        self.rules_table.setAlternatingRowColors(True)
        self.rules_table.setShowGrid(False)
        self.rules_table.verticalHeader().setVisible(False)
        self.rules_table.verticalHeader().setDefaultSectionSize(36)
        self.rules_table.setColumnWidth(0, 56)
        self.rules_table.setColumnWidth(1, 165)
        self.rules_table.setColumnWidth(2, 230)
        self.rules_table.setColumnWidth(3, 120)
        self.rules_table.setColumnWidth(4, 68)
        self.rules_table.setColumnWidth(5, 130)
        self.rules_table.setColumnWidth(6, 76)
        rules_lay.addWidget(self.rules_table)

        self.lbl_rules = QLabel("")
        self.lbl_rules.setObjectName("hint")
        rules_lay.addWidget(self.lbl_rules)

        rrow = QHBoxLayout()
        rrow.addStretch()
        btn_rclose = QPushButton("关闭")
        btn_rclose.clicked.connect(self.accept)
        self.btn_save_rules = QPushButton("保存规则改动")
        self.btn_save_rules.setObjectName("primary")
        self.btn_save_rules.clicked.connect(self._save_user_rules)
        rrow.addWidget(btn_rclose)
        rrow.addWidget(self.btn_save_rules)
        rules_lay.addLayout(rrow)

        self.tabs.addTab(tab_fix, "今日时间段纠错")
        self.tabs.addTab(tab_rules, "我的习惯规则")

        self._load_blocks()
        self._load_user_rules()

    def _ruleset(self) -> RuleSet:
        rules = getattr(self.app, "rules", None)
        return rules if rules is not None else RuleSet()

    # ---------------------------------------------------------------- 今日时段纠错
    def _load_blocks(self) -> None:
        day = day_of(time.time())
        blocks = [dict(b) for b in self.app.store.blocks(day)]
        show_all = bool(getattr(self, "chk_show_all", None) and self.chk_show_all.isChecked())
        rows = [
            b for b in blocks
            if b["category"] != "gap"
            and (show_all or b["category"] == "unknown" or float(b["confidence"] or 0) < 0.6)
        ]
        self._blocks = rows[:80]
        self.table.setRowCount(len(self._blocks))
        for i, b in enumerate(self._blocks):
            proc, title, _ = self.app.store.dominant_window(b["start_ts"], b["end_ts"])
            self.table.setItem(i, 0, _readonly_item(
                f'{time.strftime("%H:%M", time.localtime(b["start_ts"]))}-'
                f'{time.strftime("%H:%M", time.localtime(b["end_ts"]))}'
            ))
            self.table.setItem(i, 1, _readonly_item(proc))
            self.table.setItem(i, 2, _readonly_item((title or "")[:60]))
            self.table.setItem(i, 3, _readonly_item(label(b["category"])))

            combo = QComboBox()
            for c in COL_CATS:
                combo.addItem(label(c), c)
            idx = combo.findData(b["category"])
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.table.setCellWidget(i, 4, combo)

            kw_item = QTableWidgetItem(_rule_keyword(title))
            self.table.setItem(i, 5, kw_item)

            wrap_rule, chk_rule = _center_check(False)
            wrap_rule._chk = chk_rule  # type: ignore[attr-defined]
            self.table.setCellWidget(i, 6, wrap_rule)

            wrap_ex, chk_ex = _center_check(False)
            wrap_ex._chk = chk_ex  # type: ignore[attr-defined]
            self.table.setCellWidget(i, 7, wrap_ex)

        self.lbl.setText(f"共 {len(self._blocks)} 段；仅改动了「改成」或勾选了「记住规则/免提醒」的段会被保存。")

    def _save_blocks(self) -> None:
        corr = Corrections(self.app.store)
        rs = self._ruleset()
        changed = 0
        rules_added = 0

        for i, b in enumerate(self._blocks):
            combo = self.table.cellWidget(i, 4)
            kw_item = self.table.item(i, 5)
            w_rule = self.table.cellWidget(i, 6)
            w_ex = self.table.cellWidget(i, 7)

            new_cat = combo.currentData()
            kw = (kw_item.text() if kw_item else "").strip()
            make_rule = bool(w_rule and getattr(w_rule, "_chk", None) and w_rule._chk.isChecked())
            exempt = bool(w_ex and getattr(w_ex, "_chk", None) and w_ex._chk.isChecked())

            if new_cat == b["category"] and not make_rule and not exempt:
                continue

            if make_rule and not kw:
                proc_item = self.table.item(i, 1)
                proc_name = proc_item.text().strip() if proc_item else ""
                if proc_name and rs.is_volatile(proc_name):
                    ans = QMessageBox.question(
                        self,
                        "确认整款软件规则",
                        f"「{proc_name}」在不同场景下用途不同，当前匹配关键词为空，"
                        f"记住后会把整款软件一律归为「{label(new_cat)}」。\n\n确认按整款软件记住吗？",
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )
                    if ans != QMessageBox.Yes:
                        continue

            try:
                res = corr.apply(
                    b["id"],
                    new_cat,
                    make_rule=make_rule,
                    exempt=exempt,
                    keyword=kw,
                    ruleset=rs,
                    save_golden=True,
                )
                changed += 1
                if res.get("rule"):
                    rules_added += 1
            except Exception as exc:
                QMessageBox.warning(self, "保存失败", str(exc))
                break

        msg = f"已保存 {changed} 段改动"
        if rules_added:
            msg += f"（其中记住 {rules_added} 条个人规则，后续即刻生效）"
        QMessageBox.information(self, "纠错与习惯", msg + "。")
        self._load_blocks()
        self._load_user_rules()

    # ---------------------------------------------------------------- 我的习惯规则管理
    def _load_user_rules(self) -> None:
        rs = self._ruleset()
        self._rules_rows = rs.list_user_rules()
        self.rules_table.setRowCount(len(self._rules_rows))
        for i, r in enumerate(self._rules_rows):
            wrap_en, chk_en = _center_check(bool(r.get("enabled", True)))
            wrap_en._chk = chk_en  # type: ignore[attr-defined]
            self.rules_table.setCellWidget(i, 0, wrap_en)

            self.rules_table.setItem(i, 1, _readonly_item(r.get("proc") or ""))
            self.rules_table.setItem(i, 2, QTableWidgetItem(r.get("keyword") or ""))

            combo = QComboBox()
            for c in COL_CATS:
                combo.addItem(label(c), c)
            idx = combo.findData(r.get("category"))
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.rules_table.setCellWidget(i, 3, combo)

            wrap_ex, chk_ex = _center_check(bool(r.get("exempt", False)))
            wrap_ex._chk = chk_ex  # type: ignore[attr-defined]
            self.rules_table.setCellWidget(i, 4, wrap_ex)

            ts = int(r.get("updated_ts") or 0)
            ts_str = time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "—"
            self.rules_table.setItem(i, 5, _readonly_item(ts_str))

            btn_del = QPushButton("删除")
            rid = r.get("id") or ""
            btn_del.clicked.connect(lambda _checked=False, rule_id=rid: self._delete_user_rule(rule_id))
            self.rules_table.setCellWidget(i, 6, btn_del)

        self.lbl_rules.setText(
            f"当前共有 {len(self._rules_rows)} 条个人习惯规则；精确带关键词的规则优先于整款软件规则。"
        )

    def _save_user_rules(self) -> None:
        rs = self._ruleset()
        updated = 0
        for i, r in enumerate(self._rules_rows):
            rid = r.get("id") or ""
            if not rid:
                continue
            w_en = self.rules_table.cellWidget(i, 0)
            kw_item = self.rules_table.item(i, 2)
            combo = self.rules_table.cellWidget(i, 3)
            w_ex = self.rules_table.cellWidget(i, 4)

            en = bool(w_en and getattr(w_en, "_chk", None) and w_en._chk.isChecked())
            kw = (kw_item.text() if kw_item else "").strip()
            cat = combo.currentData()
            ex = bool(w_ex and getattr(w_ex, "_chk", None) and w_ex._chk.isChecked())

            if (
                en == bool(r.get("enabled", True))
                and kw == (r.get("keyword") or "")
                and cat == r.get("category")
                and ex == bool(r.get("exempt", False))
            ):
                continue

            if rs.update_user_rule(rid, category=cat, keyword=kw, exempt=ex, enabled=en):
                updated += 1

        QMessageBox.information(self, "我的习惯规则", f"已更新 {updated} 条个人规则并立即生效。")
        self._load_user_rules()

    def _delete_user_rule(self, rule_id: str) -> None:
        rs = self._ruleset()
        if rs.delete_user_rule(rule_id):
            self._load_user_rules()
