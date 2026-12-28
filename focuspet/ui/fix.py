# -*- coding: utf-8 -*-
"""纠错与习惯规则窗口：支持最近 7 天时间段纠错、本机私有规则管理及今日临时豁免清理。"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemDelegate, QCheckBox, QComboBox, QDialog,
                               QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton,
                               QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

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


def _center_check(checked: bool = False, acc_name: str = "") -> tuple[QWidget, QCheckBox]:
    wrap = QWidget()
    wrap.setObjectName("cellWrap")
    lay = QHBoxLayout(wrap)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setAlignment(Qt.AlignCenter)
    chk = QCheckBox()
    chk.setChecked(checked)
    if acc_name:
        chk.setAccessibleName(acc_name)
    lay.addWidget(chk)
    return wrap, chk


class _ComboCell(QWidget):
    """表格单元格内带呼吸留白的下拉框容器，同时透传 QComboBox 常用方法以兼容调用方。"""

    def __init__(self, combo: QComboBox):
        super().__init__()
        self.setObjectName("cellWrap")
        self._combo = combo
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 5, 4, 5)
        lay.addWidget(combo)

    def currentData(self, *args, **kwargs):
        return self._combo.currentData(*args, **kwargs)

    def currentIndex(self) -> int:
        return self._combo.currentIndex()

    def setCurrentIndex(self, index: int) -> None:
        self._combo.setCurrentIndex(index)

    def findData(self, *args, **kwargs) -> int:
        return self._combo.findData(*args, **kwargs)


def _wrap_button(btn: QPushButton) -> QWidget:
    wrap = QWidget()
    wrap.setObjectName("cellWrap")
    lay = QHBoxLayout(wrap)
    lay.setContentsMargins(4, 5, 4, 5)
    lay.addWidget(btn)
    return wrap


class FixDialog(QDialog):
    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self.setWindowTitle("余光 · 纠错与习惯规则")
        self.setStyleSheet(APP_STYLE)
        self.resize(1000, 620)
        self._blocks: list[dict] = []
        self._block_defaults: list[str] = []
        self._rules_rows: list[dict] = []
        self._force_closing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs)

        # ---- 页签 1：时间段纠错（支持最近 7 天）
        tab_fix = QWidget()
        tab_fix.setObjectName("tabPage")
        fix_lay = QVBoxLayout(tab_fix)
        fix_lay.setContentsMargins(14, 14, 14, 14)
        fix_lay.setSpacing(10)

        tip = QLabel("默认列出「未识别」与低置信度时段，双击「关键词」可改；记住的规则只存本机。")
        tip.setObjectName("hint")
        tip.setWordWrap(True)
        fix_lay.addWidget(tip)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(12)
        day_lbl = QLabel("日期")
        day_lbl.setObjectName("hint")
        self.day_combo = QComboBox()
        self._populate_days()
        self._last_day_idx = self.day_combo.currentIndex()
        self.day_combo.currentIndexChanged.connect(self._on_day_changed)
        ctrl_row.addWidget(day_lbl)
        ctrl_row.addWidget(self.day_combo)

        self.chk_show_all = QCheckBox("显示该日全部时间段（含高置信度）")
        self._last_show_all = False
        self.chk_show_all.toggled.connect(self._on_show_all_toggled)
        ctrl_row.addWidget(self.chk_show_all)
        ctrl_row.addStretch()
        fix_lay.addLayout(ctrl_row)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels([
            "时间", "进程", "窗口标题", "现在", "改成", "关键词（留空=整款）", "记住规则", "免提醒"
        ])
        for col_idx in range(6):
            it = self.table.horizontalHeaderItem(col_idx)
            if it is not None:
                it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for col_idx in (6, 7):
            it = self.table.horizontalHeaderItem(col_idx)
            if it is not None:
                it.setTextAlignment(Qt.AlignCenter)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(44)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.Interactive)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 96)
        self.table.setColumnWidth(1, 130)
        self.table.setColumnWidth(3, 84)
        self.table.setColumnWidth(4, 118)
        self.table.setColumnWidth(5, 176)
        self.table.setColumnWidth(6, 72)
        self.table.setColumnWidth(7, 62)
        fix_lay.addWidget(self.table)

        self.lbl = QLabel("")
        self.lbl.setObjectName("hint")
        self.lbl.setWordWrap(True)
        fix_lay.addWidget(self.lbl)

        row_btn = QHBoxLayout()
        row_btn.setSpacing(8)
        row_btn.addStretch()
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.reject)
        self.btn_save = QPushButton("保存修改")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self._save_blocks)
        row_btn.addWidget(btn_close)
        row_btn.addWidget(self.btn_save)
        fix_lay.addLayout(row_btn)

        # ---- 页签 2：我的习惯规则 + 今日临时豁免
        tab_rules = QWidget()
        tab_rules.setObjectName("tabPage")
        rules_lay = QVBoxLayout(tab_rules)
        rules_lay.setContentsMargins(14, 14, 14, 14)
        rules_lay.setSpacing(10)

        rtip = QLabel("本机个人规则不会上传云端，也不会被软件更新覆盖；双击「匹配关键词」可改，留空匹配整款软件。")
        rtip.setObjectName("hint")
        rtip.setWordWrap(True)
        rules_lay.addWidget(rtip)

        self.rules_table = QTableWidget(0, 7)
        self.rules_table.setHorizontalHeaderLabels([
            "启用", "软件进程", "匹配关键词（留空=整款）", "归类", "免提醒", "更新时间", "操作"
        ])
        for col_idx in (1, 2, 3, 5):
            it = self.rules_table.horizontalHeaderItem(col_idx)
            if it is not None:
                it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for col_idx in (0, 4, 6):
            it = self.rules_table.horizontalHeaderItem(col_idx)
            if it is not None:
                it.setTextAlignment(Qt.AlignCenter)
        self.rules_table.setAlternatingRowColors(True)
        self.rules_table.setShowGrid(False)
        self.rules_table.verticalHeader().setVisible(False)
        self.rules_table.verticalHeader().setDefaultSectionSize(44)
        rhdr = self.rules_table.horizontalHeader()
        rhdr.setSectionResizeMode(QHeaderView.Interactive)
        rhdr.setSectionResizeMode(2, QHeaderView.Stretch)
        self.rules_table.setColumnWidth(0, 56)
        self.rules_table.setColumnWidth(1, 165)
        self.rules_table.setColumnWidth(3, 128)
        self.rules_table.setColumnWidth(4, 68)
        self.rules_table.setColumnWidth(5, 122)
        self.rules_table.setColumnWidth(6, 84)
        rules_lay.addWidget(self.rules_table)

        self.lbl_rules = QLabel("")
        self.lbl_rules.setObjectName("hint")
        self.lbl_rules.setWordWrap(True)
        rules_lay.addWidget(self.lbl_rules)

        exempt_row = QHBoxLayout()
        exempt_row.setSpacing(10)
        self.lbl_exempt_today = QLabel("")
        self.lbl_exempt_today.setObjectName("hint")
        self.lbl_exempt_today.setTextFormat(Qt.PlainText)
        self.lbl_exempt_today.setWordWrap(True)
        self.btn_clear_exempt = QPushButton("清除今日临时豁免")
        self.btn_clear_exempt.clicked.connect(self._clear_today_exempt)
        exempt_row.addWidget(self.lbl_exempt_today, 1)
        exempt_row.addWidget(self.btn_clear_exempt, 0)
        rules_lay.addLayout(exempt_row)

        rrow = QHBoxLayout()
        rrow.setSpacing(8)
        rrow.addStretch()
        btn_rclose = QPushButton("关闭")
        btn_rclose.clicked.connect(self.reject)
        self.btn_save_rules = QPushButton("保存规则改动")
        self.btn_save_rules.setObjectName("primary")
        self.btn_save_rules.clicked.connect(self._save_user_rules)
        rrow.addWidget(btn_rclose)
        rrow.addWidget(self.btn_save_rules)
        rules_lay.addLayout(rrow)

        self.tabs.addTab(tab_fix, "时间段纠错")
        self.tabs.addTab(tab_rules, "我的习惯规则")

        self._load_blocks()
        self._load_user_rules()

    def _populate_days(self) -> None:
        today = day_of(time.time())
        recent_fn = getattr(self.app.store, "recent_days", None)
        days = list(recent_fn(7)) if callable(recent_fn) else []
        ordered = [today] + [d for d in days if d != today]
        ordered = ordered[:7]
        self.day_combo.blockSignals(True)
        self.day_combo.clear()
        for d in ordered:
            lbl = f"{d}（今天）" if d == today else d
            self.day_combo.addItem(lbl, d)
        self.day_combo.setCurrentIndex(0)
        self.day_combo.blockSignals(False)

    def _selected_day(self) -> str:
        val = self.day_combo.currentData() if hasattr(self, "day_combo") else None
        return str(val or day_of(time.time()))

    def _ruleset(self) -> RuleSet:
        rules = getattr(self.app, "rules", None)
        return rules if rules is not None else RuleSet()

    def _on_day_changed(self, idx: int) -> None:
        if self._has_unsaved_block_edits():
            ans = QMessageBox.question(
                self, "放弃未保存修改",
                "当前日期还有未保存的纠错改动，切换日期会放弃这些改动，确定继续吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                self.day_combo.blockSignals(True)
                self.day_combo.setCurrentIndex(self._last_day_idx)
                self.day_combo.blockSignals(False)
                return
        self._last_day_idx = idx
        self._load_blocks()

    def _on_show_all_toggled(self, checked: bool) -> None:
        if self._has_unsaved_block_edits():
            ans = QMessageBox.question(
                self, "放弃未保存修改",
                "当前表格还有未保存的纠错改动，切换筛选会放弃这些改动，确定继续吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                self.chk_show_all.blockSignals(True)
                self.chk_show_all.setChecked(self._last_show_all)
                self.chk_show_all.blockSignals(False)
                return
        self._last_show_all = checked
        self._load_blocks()

    # ---------------------------------------------------------------- 时段纠错
    def _load_blocks(self) -> None:
        day = self._selected_day()
        blocks = [dict(b) for b in self.app.store.blocks(day)]
        show_all = bool(getattr(self, "chk_show_all", None) and self.chk_show_all.isChecked())
        rows = [
            b for b in blocks
            if b["category"] != "gap"
            and (show_all or b["category"] == "unknown" or float(b["confidence"] or 0) < 0.6)
        ]
        self._blocks = rows[:80]
        self._block_defaults = []
        # 刷新前必须先清空旧行与旧 cellWidget，避免 Qt 复用行时旧下拉框/复选框残留悬浮在左上角遮挡第 0 行
        self.table.clearContents()
        self.table.setRowCount(0)
        self.table.setRowCount(len(self._blocks))
        rs = self._ruleset()
        for i, b in enumerate(self._blocks):
            proc, title, _ = self.app.store.dominant_window(b["start_ts"], b["end_ts"])
            is_sens = (
                "敏感窗口" in str(b.get("activity") or "")
                or (hasattr(self.app.store, "is_sensitive_range")
                    and self.app.store.is_sensitive_range(day, int(b["start_ts"]), int(b["end_ts"])))
            )
            t_lbl = (
                f'{time.strftime("%H:%M", time.localtime(b["start_ts"]))}-'
                f'{time.strftime("%H:%M", time.localtime(b["end_ts"]))}'
            )
            self.table.setItem(i, 0, _readonly_item(t_lbl))
            proc_item = _readonly_item("敏感窗口" if is_sens else (proc or "—"))
            if proc and not is_sens:
                proc_item.setToolTip(proc)
            self.table.setItem(i, 1, proc_item)
            shown_title = "（不记录细节）" if is_sens else ((title or "")[:60] if title else "—")
            title_item = _readonly_item(shown_title)
            if title and not is_sens:
                title_item.setToolTip(title)
            self.table.setItem(i, 2, title_item)
            self.table.setItem(i, 3, _readonly_item(label(b["category"])))

            combo = QComboBox()
            combo.setAccessibleName(f"{t_lbl} 改为分类")
            for c in COL_CATS:
                combo.addItem(label(c), c)
            idx = combo.findData(b["category"])
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            if is_sens:
                combo.setEnabled(False)
                combo.setToolTip("敏感窗口仅记录时间，不允许修改分类")
            self.table.setCellWidget(i, 4, _ComboCell(combo))

            # 仅浏览器或 volatile 多用途软件预填标题关键词；独立软件默认留空匹配整款软件
            default_kw = _rule_keyword(title) if (proc and not is_sens and rs.is_multi_purpose(proc)) else ""
            self._block_defaults.append(default_kw)
            if is_sens or not proc:
                kw_item = _readonly_item("敏感窗口，不可设规则" if is_sens else "无进程记录，不可设规则")
                kw_item.setForeground(QBrush(QColor("#8C96A0")))
            else:
                kw_item = QTableWidgetItem(default_kw)
            kw_item.setToolTip(
                "敏感窗口不可设置规则" if is_sens else (
                    "该时段无进程记录，无法保存规则" if not proc else "双击可编辑；留空表示匹配整款软件"
                )
            )
            self.table.setItem(i, 5, kw_item)

            wrap_rule, chk_rule = _center_check(False, f"{t_lbl} 记住规则")
            wrap_rule._chk = chk_rule  # type: ignore[attr-defined]
            wrap_ex, chk_ex = _center_check(False, f"{t_lbl} 免提醒")
            wrap_ex._chk = chk_ex  # type: ignore[attr-defined]
            if is_sens or not proc:
                chk_rule.setEnabled(False)
                chk_ex.setEnabled(False)
                tip_dis = "敏感窗口不可设置规则" if is_sens else "该时段无进程记录，无法保存规则"
                chk_rule.setToolTip(tip_dis)
                chk_ex.setToolTip(tip_dis)
            else:
                # 勾选「免提醒」时自动联动勾选「记住规则」，避免静默空操作
                chk_ex.toggled.connect(lambda checked, rchk=chk_rule: rchk.setChecked(True) if checked else None)
            self.table.setCellWidget(i, 6, wrap_rule)
            self.table.setCellWidget(i, 7, wrap_ex)

        trunc_note = f"（全天共 {len(rows)} 段，当前显示前 80 段）" if len(rows) > 80 else ""
        self.lbl.setText(
            f"{day} 共 {len(self._blocks)} 段{trunc_note}；仅改动了「改成」或勾选了「记住规则/免提醒」的段会被保存。"
        )

    def _commit_active_editors(self) -> None:
        """保存或检测未保存改动前显式提交并关闭当前正在编辑的表格单元格，杜绝读到旧文本。"""
        for tbl in (getattr(self, "table", None), getattr(self, "rules_table", None)):
            if tbl is not None and tbl.state() == QTableWidget.EditingState:
                ed = tbl.focusWidget()
                if ed is not None:
                    try:
                        tbl.commitData(ed)
                        tbl.closeEditor(ed, QAbstractItemDelegate.SubmitModelCache)
                    except Exception:
                        pass
                    ed.clearFocus()

    def _save_blocks(self) -> None:
        self._commit_active_editors()
        corr = Corrections(self.app.store)
        rs = self._ruleset()
        day = self._selected_day()
        changed = 0
        rules_added = 0
        rules_blocked = 0
        skipped = 0
        failed_err = ""

        for i, b in enumerate(self._blocks):
            combo = self.table.cellWidget(i, 4)
            kw_item = self.table.item(i, 5)
            w_rule = self.table.cellWidget(i, 6)
            w_ex = self.table.cellWidget(i, 7)

            new_cat = combo.currentData()
            kw = (kw_item.text() if kw_item else "").strip()
            make_rule = bool(w_rule and getattr(w_rule, "_chk", None) and w_rule._chk.isEnabled() and w_rule._chk.isChecked())
            exempt = bool(w_ex and getattr(w_ex, "_chk", None) and w_ex._chk.isEnabled() and w_ex._chk.isChecked())

            if new_cat == b["category"] and not make_rule and not exempt:
                continue
            if exempt and not make_rule:
                make_rule = True
            if make_rule and new_cat == "unknown":
                QMessageBox.warning(
                    self,
                    "请先选择具体分类",
                    "「未识别」时段不能直接保存为个人习惯规则，请先在「改成」列选择具体分类。",
                )
                skipped += 1
                continue

            if make_rule and not kw:
                proc_item = self.table.item(i, 1)
                proc_name = proc_item.text().strip() if proc_item else ""
                if proc_name in ("—", "敏感窗口"):
                    proc_name = ""
                if proc_name and rs.is_multi_purpose(proc_name):
                    ans = QMessageBox.question(
                        self,
                        "确认整款软件规则",
                        f"「{proc_name}」在不同场景下用途不同，当前匹配关键词为空，"
                        f"记住后会把整款软件一律归为「{label(new_cat)}」。\n\n确认按整款软件记住吗？",
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )
                    if ans != QMessageBox.Yes:
                        skipped += 1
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
                    day=day,
                    block_range=(int(b["start_ts"]), int(b["end_ts"])),
                )
                if not res.get("changed") and not res.get("rule"):
                    skipped += 1
                    continue
                changed += 1
                if res.get("rule"):
                    rules_added += 1
                elif make_rule:
                    rules_blocked += 1
                # 同步刷新已保存行的内存快照与控件态，避免部分跳过时误判仍未保存
                b["category"] = new_cat
                if i < len(self._block_defaults):
                    self._block_defaults[i] = kw
                cur_item = self.table.item(i, 3)
                if cur_item is not None:
                    cur_item.setText(label(new_cat))
                if w_rule and getattr(w_rule, "_chk", None):
                    w_rule._chk.blockSignals(True)
                    w_rule._chk.setChecked(False)
                    w_rule._chk.blockSignals(False)
                if w_ex and getattr(w_ex, "_chk", None):
                    w_ex._chk.blockSignals(True)
                    w_ex._chk.setChecked(False)
                    w_ex._chk.blockSignals(False)
            except Exception as exc:
                failed_err = str(exc)
                QMessageBox.warning(self, "保存失败", failed_err)
                break

        if changed == 0:
            if not failed_err and skipped == 0:
                QMessageBox.information(self, "纠错与习惯", "没有检测到需要保存的改动。")
            elif skipped > 0 and not failed_err:
                QMessageBox.information(self, "纠错与习惯", f"已跳过 {skipped} 段未确认的整款规则，当前编辑保留在表格中。")
            return
        msg = f"已保存 {changed} 段改动"
        if rules_added:
            msg += f"（其中记住 {rules_added} 条个人规则，后续即刻生效）"
        if rules_blocked:
            msg += f"；{rules_blocked} 条规则因命中敏感词或无有效进程未保存"
        if skipped:
            msg += f"；另跳过 {skipped} 段未确认条目"
        if not failed_err:
            QMessageBox.information(self, "纠错与习惯", msg + "。")
        if skipped == 0 and not failed_err:
            self._load_blocks()
        if not self._has_unsaved_rule_edits():
            self._load_user_rules()

    # ---------------------------------------------------------------- 我的习惯规则管理
    def _refresh_today_exempt(self) -> None:
        judge = getattr(self.app, "judge", None)
        entries = judge.exempt_today_entries() if (judge and hasattr(judge, "exempt_today_entries")) else []
        if not entries:
            self.lbl_exempt_today.setText("今日临时免打扰：无")
            self.btn_clear_exempt.setEnabled(False)
            return
        names = [
            str(e.get("label") or e.get("proc") or "") if isinstance(e, dict) else str(e)
            for e in entries
        ]
        names = [x for x in names if x]
        suffix = " 等" if len(names) > 4 else ""
        self.lbl_exempt_today.setText(f"今日临时免打扰（{len(names)} 条）：" + "、".join(names[:4]) + suffix)
        self.btn_clear_exempt.setEnabled(True)

    def _clear_today_exempt(self) -> None:
        judge = getattr(self.app, "judge", None)
        if judge is not None and hasattr(judge, "clear_today_exempt"):
            judge.clear_today_exempt()
        self._refresh_today_exempt()

    def _load_user_rules(self) -> None:
        rs = self._ruleset()
        self._rules_rows = rs.list_user_rules()
        self.rules_table.clearContents()
        self.rules_table.setRowCount(0)
        self.rules_table.setRowCount(len(self._rules_rows))
        for i, r in enumerate(self._rules_rows):
            proc_name = r.get("proc") or ""
            wrap_en, chk_en = _center_check(bool(r.get("enabled", True)), f"{proc_name} 启用")
            wrap_en._chk = chk_en  # type: ignore[attr-defined]
            self.rules_table.setCellWidget(i, 0, wrap_en)

            self.rules_table.setItem(i, 1, _readonly_item(proc_name))
            kw_item = QTableWidgetItem(r.get("keyword") or "")
            kw_item.setToolTip("双击可编辑；留空表示匹配整款软件")
            self.rules_table.setItem(i, 2, kw_item)

            combo = QComboBox()
            combo.setAccessibleName(f"{proc_name} 归类")
            for c in COL_CATS:
                combo.addItem(label(c), c)
            idx = combo.findData(r.get("category"))
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            self.rules_table.setCellWidget(i, 3, _ComboCell(combo))

            wrap_ex, chk_ex = _center_check(bool(r.get("exempt", False)), f"{proc_name} 免提醒")
            wrap_ex._chk = chk_ex  # type: ignore[attr-defined]
            self.rules_table.setCellWidget(i, 4, wrap_ex)

            ts = int(r.get("updated_ts") or 0)
            ts_str = time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "—"
            self.rules_table.setItem(i, 5, _readonly_item(ts_str))

            btn_del = QPushButton("删除")
            btn_del.setObjectName("danger")
            btn_del.setAccessibleName(f"删除 {proc_name} 规则")
            rid = r.get("id") or ""
            btn_del.clicked.connect(
                lambda _checked=False, rule_id=rid: self._delete_user_rule(rule_id, confirm=True)
            )
            self.rules_table.setCellWidget(i, 6, _wrap_button(btn_del))

        self.lbl_rules.setText(
            f"当前共有 {len(self._rules_rows)} 条个人习惯规则；精确带关键词的规则优先于整款软件规则。"
        )
        self._refresh_today_exempt()

    def _save_user_rules(self) -> None:
        self._commit_active_editors()
        rs = self._ruleset()
        updated = 0
        skipped = 0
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

            proc_name = str(r.get("proc") or "").strip()
            if en and not kw and proc_name and rs.is_multi_purpose(proc_name):
                ans = QMessageBox.question(
                    self,
                    "确认整款软件规则",
                    f"「{proc_name}」在不同场景下用途不同，当前匹配关键词为空，"
                    f"保存后会把整款软件一律归为「{label(cat)}」。\n\n确认按整款软件生效吗？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if ans != QMessageBox.Yes:
                    skipped += 1
                    continue

            if rs.update_user_rule(rid, category=cat, keyword=kw, exempt=ex, enabled=en):
                updated += 1
                r["enabled"] = en
                r["keyword"] = kw
                r["category"] = cat
                r["exempt"] = ex

        if updated == 0 and skipped == 0:
            QMessageBox.information(self, "我的习惯规则", "没有检测到需要保存的改动。")
            return
        if updated == 0 and skipped > 0:
            QMessageBox.information(self, "我的习惯规则", f"已跳过 {skipped} 条未确认的整款规则，编辑保留在表格中。")
            return
        msg = f"已更新 {updated} 条个人规则并立即生效"
        if skipped:
            msg += f"；另跳过 {skipped} 条未确认规则"
        QMessageBox.information(self, "我的习惯规则", msg + "。")
        if skipped == 0:
            self._load_user_rules()

    def _has_unsaved_block_edits(self) -> bool:
        self._commit_active_editors()
        for i, b in enumerate(self._blocks):
            combo = self.table.cellWidget(i, 4)
            kw_item = self.table.item(i, 5)
            w_rule = self.table.cellWidget(i, 6)
            w_ex = self.table.cellWidget(i, 7)
            new_cat = combo.currentData() if combo else b["category"]
            kw = (kw_item.text() if kw_item else "").strip()
            def_kw = self._block_defaults[i] if i < len(self._block_defaults) else ""
            make_rule = bool(w_rule and getattr(w_rule, "_chk", None) and w_rule._chk.isChecked())
            exempt = bool(w_ex and getattr(w_ex, "_chk", None) and w_ex._chk.isChecked())
            # 关键词仅在勾选记住规则时生效，与 _save_blocks 保存口径保持严格一致
            if new_cat != b["category"] or make_rule or exempt or (make_rule and kw != def_kw):
                return True
        return False

    def _confirm_discard_if_dirty(self) -> bool:
        if self._force_closing:
            return True
        if not (self._has_unsaved_block_edits() or self._has_unsaved_rule_edits()):
            return True
        ans = QMessageBox.question(
            self,
            "放弃未保存改动？",
            "当前还有尚未保存的纠错或规则改动，确定不保存直接关闭吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return ans == QMessageBox.Yes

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

    def _has_unsaved_rule_edits(self) -> bool:
        self._commit_active_editors()
        for i, r in enumerate(self._rules_rows):
            w_en = self.rules_table.cellWidget(i, 0)
            kw_item = self.rules_table.item(i, 2)
            combo = self.rules_table.cellWidget(i, 3)
            w_ex = self.rules_table.cellWidget(i, 4)
            en = bool(w_en and getattr(w_en, "_chk", None) and w_en._chk.isChecked())
            kw = (kw_item.text() if kw_item else "").strip()
            cat = combo.currentData() if combo else r.get("category")
            ex = bool(w_ex and getattr(w_ex, "_chk", None) and w_ex._chk.isChecked())
            if (
                en != bool(r.get("enabled", True))
                or kw != (r.get("keyword") or "")
                or cat != r.get("category")
                or ex != bool(r.get("exempt", False))
            ):
                return True
        return False

    def _delete_user_rule(self, rule_id: str, confirm: bool = False) -> None:
        rs = self._ruleset()
        if confirm:
            tip = "确定删除这条个人习惯规则吗？"
            if self._has_unsaved_rule_edits():
                tip += "\n\n注意：当前列表还有未保存的其他行改动，继续删除会丢弃未保存编辑。"
            if QMessageBox.question(
                self, "删除个人规则", tip,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
        if rs.delete_user_rule(rule_id):
            self._load_user_rules()
