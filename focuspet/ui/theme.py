# -*- coding: utf-8 -*-
"""桌面端统一样式表（素纸账本：冷白素纸 + 纯墨炭 + 克制藏青与琥珀）。

严格控制 4 档字号（12 / 13 / 16 / 20px），所有正文与辅助文字对比度 ≥ 4.5:1，
去掉嵌套卡片、亮色大药丸与渐变装饰。
"""
from __future__ import annotations

from pathlib import Path

_CHECK_SVG = (Path(__file__).resolve().parents[1] / "assets" / "check.svg").as_posix()

APP_STYLE = """
QWidget {
    background-color: #F6F7F5;
    color: #171B21;
    font-family: "Microsoft YaHei", "PingFang SC", "Segoe UI", sans-serif;
    font-size: 13px;
}

/* ---------- 单层平面容器（严禁卡片套卡片） ---------- */
QFrame#surface, QFrame#ledgerStrip {
    background-color: #FFFFFF;
    border: 1px solid #DFE3DE;
    border-radius: 8px;
}
QFrame#vdiv {
    background-color: #DFE3DE;
    min-width: 1px;
    max-width: 1px;
}
QFrame#hdiv {
    background-color: #DFE3DE;
    min-height: 1px;
    max-height: 1px;
}

/* ---------- 状态圆点 + 克制状态签 ---------- */
QFrame#statusBadge {
    background-color: #FFFFFF;
    border: 1px solid #DFE3DE;
    border-radius: 6px;
}
QFrame#statusDot {
    min-width: 8px;
    max-width: 8px;
    min-height: 8px;
    max-height: 8px;
    border-radius: 4px;
    background-color: #166534;
}
QFrame#statusDot[status="running"] {
    background-color: #166534;
}
QFrame#statusDot[status="resting"] {
    background-color: #9A3F08;
}
QFrame#statusDot[status="paused"] {
    background-color: #596370;
}

QLabel#statusText {
    background: transparent;
    font-size: 12px;
    font-weight: 600;
    color: #171B21;
}
QLabel#statusText[status="running"] {
    color: #166534;
}
QLabel#statusText[status="resting"] {
    color: #9A3F08;
}
QLabel#statusText[status="paused"] {
    color: #596370;
}

/* ---------- 4 档字号层级（20 / 16 / 13 / 12） ---------- */
QLabel#title {
    background: transparent;
    font-size: 20px;
    font-weight: 700;
    color: #171B21;
}
QLabel#subtitle {
    background: transparent;
    font-size: 12px;
    color: #596370;
}
QLabel#sectionTitle {
    background: transparent;
    font-size: 12px;
    font-weight: 600;
    color: #596370;
}
QLabel#goal {
    background: transparent;
    color: #171B21;
    font-size: 13px;
    font-weight: 600;
}
QLabel#goal[empty="true"] {
    color: #596370;
    font-weight: 400;
}
QLabel#kpiVal {
    background: transparent;
    color: #171B21;
    font-size: 16px;
    font-weight: 700;
}
QLabel#kpiVal[accent="focus"] {
    color: #1B4965;
}
QLabel#kpiName {
    background: transparent;
    color: #596370;
    font-size: 12px;
}
QLabel#stats {
    background: transparent;
    color: #434C59;
    font-size: 12px;
}
QLabel#liveStatus {
    background: transparent;
    color: #596370;
    font-size: 12px;
}
QLabel#hint {
    background: transparent;
    color: #596370;
    font-size: 12px;
}

/* ---------- 按钮 ---------- */
QPushButton {
    background-color: #FFFFFF;
    color: #171B21;
    border: 1px solid #C2C9C1;
    border-radius: 6px;
    padding: 6px 12px;
    font-size: 13px;
}
QPushButton:hover {
    background-color: #F6F7F5;
    border-color: #1B4965;
    color: #1B4965;
}
QPushButton:pressed {
    background-color: #EAECE8;
}
QPushButton:disabled {
    color: #8C95A1;
    border-color: #DFE3DE;
    background-color: #F1F2EE;
}

QPushButton#primary {
    background-color: #1B4965;
    color: #FFFFFF;
    border: 1px solid #1B4965;
    font-weight: 600;
    padding: 7px 14px;
}
QPushButton#primary:hover {
    background-color: #153B52;
    border-color: #153B52;
    color: #FFFFFF;
}
QPushButton#primary:pressed {
    background-color: #102D3F;
}

QPushButton#preset {
    background-color: #F1F2EE;
    color: #434C59;
    border: 1px solid #DFE3DE;
    border-radius: 6px;
    padding: 5px 10px;
    font-size: 12px;
}
QPushButton#preset:hover {
    background-color: #FFFFFF;
    border-color: #1B4965;
    color: #1B4965;
}

QPushButton#rest {
    background-color: #FFFFFF;
    color: #9A3F08;
    border: 1px solid #D9B79A;
    border-radius: 6px;
    padding: 7px 12px;
    font-weight: 600;
}
QPushButton#rest:hover {
    background-color: #FDF4EC;
    border-color: #9A3F08;
}
QPushButton#rest[active="true"] {
    background-color: #9A3F08;
    color: #FFFFFF;
    border-color: #9A3F08;
}
QPushButton#rest[active="true"]:hover {
    background-color: #7D3206;
}

QPushButton#danger {
    background-color: transparent;
    color: #596370;
    border: 1px solid #DFE3DE;
    font-size: 12px;
}
QPushButton#danger:hover {
    background-color: #FEF2F2;
    border-color: #DC2626;
    color: #B91C1C;
}

/* ---------- 表单控件 ---------- */
QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit, QLineEdit {
    background-color: #FFFFFF;
    color: #171B21;
    border: 1px solid #C2C9C1;
    border-radius: 6px;
    padding: 4px 9px;
    min-height: 22px;
    font-size: 13px;
}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QTimeEdit:hover, QLineEdit:hover {
    border-color: #8F9A93;
}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus, QLineEdit:focus {
    border-color: #1B4965;
}

QCheckBox {
    background: transparent;
    spacing: 7px;
    color: #171B21;
    font-size: 13px;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid #9AA39C;
    border-radius: 3px;
    background-color: #FFFFFF;
}
QCheckBox::indicator:hover {
    border-color: #1B4965;
}
QCheckBox::indicator:checked {
    background-color: #1B4965;
    border-color: #1B4965;
    image: url("__CHECK_SVG__");
}
QScrollArea {
    border: none;
    background: transparent;
}

QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #DFE3DE;
    border-radius: 8px;
    margin-top: 10px;
    padding: 16px 14px 12px 14px;
    font-size: 12px;
    font-weight: 600;
    color: #434C59;
}
QGroupBox QLabel {
    background: transparent;
    color: #171B21;
}
QGroupBox QLabel#hint {
    color: #596370;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    background-color: #F6F7F5;
}

/* ---------- 页签（FixDialog 双页签统一素纸风格） ---------- */
QWidget#tabPage {
    background-color: #FFFFFF;
}
QTabWidget::pane {
    background-color: #FFFFFF;
    border: 1px solid #DFE3DE;
    border-radius: 8px;
    top: -1px;
}
QTabBar::tab {
    background-color: #F1F2EE;
    color: #596370;
    border: 1px solid #DFE3DE;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 7px 16px;
    margin-right: 4px;
    font-size: 13px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #1B4965;
    border-bottom: 2px solid #1B4965;
}
QTabBar::tab:hover:!selected {
    color: #171B21;
    background-color: #E8EAE5;
}

/* ---------- 表格 ---------- */
QTableWidget {
    background-color: #FFFFFF;
    alternate-background-color: #FAFBF9;
    border: 1px solid #DFE3DE;
    border-radius: 6px;
    gridline-color: #EAEDE8;
    selection-background-color: #EDF3F7;
    selection-color: #171B21;
    font-size: 13px;
}
QHeaderView::section {
    background-color: #F1F2EE;
    color: #434C59;
    font-weight: 600;
    font-size: 12px;
    border: none;
    border-bottom: 1px solid #DFE3DE;
    padding: 7px 8px;
}

/* ---------- 菜单（桌宠右键与托盘菜单） ---------- */
QMenu {
    background-color: #FFFFFF;
    color: #171B21;
    border: 1px solid #C2C9C1;
    border-radius: 6px;
    padding: 4px;
    font-size: 13px;
}
QMenu::item {
    padding: 6px 18px 6px 12px;
    border-radius: 4px;
}
QMenu::item:selected {
    background-color: #EDF3F7;
    color: #1B4965;
}
QMenu::item:disabled {
    color: #8C95A1;
}
QMenu::separator {
    height: 1px;
    background: #DFE3DE;
    margin: 4px 8px;
}
""".replace("__CHECK_SVG__", _CHECK_SVG)
