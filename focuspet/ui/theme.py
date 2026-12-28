# -*- coding: utf-8 -*-
"""桌面端统一样式表（素纸账本：冷白素纸 + 纯墨炭 + 克制藏青与琥珀）。

严格控制 4 档字号（12 / 13 / 16 / 20px），所有正文与辅助文字对比度 ≥ 4.5:1，
去掉嵌套卡片、亮色大药丸与渐变装饰。
"""
from __future__ import annotations

from pathlib import Path

_ASSETS = Path(__file__).resolve().parents[1] / "assets"
_CHECK_SVG = (_ASSETS / "check.svg").as_posix()
_CHEVRON_DOWN_SVG = (_ASSETS / "chevron-down.svg").as_posix()
_CHEVRON_UP_SVG = (_ASSETS / "chevron-up.svg").as_posix()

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
QFrame#surface QLabel {
    background: transparent;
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

/* ---------- 状态圆点 + 极简状态文字（无药丸底色） ---------- */
QFrame#statusBadge {
    background: transparent;
    border: none;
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
QPushButton:focus {
    border-color: #1B4965;
}
QPushButton:disabled {
    color: #596370;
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
QPushButton#primary:focus {
    border: 2px solid #E5A93C;
    padding: 6px 13px;
}

QPushButton#preset {
    background-color: #FFFFFF;
    color: #1B4965;
    border: 1px solid #C8D3DC;
    border-radius: 6px;
    padding: 5px 10px;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#preset:hover, QPushButton#preset:focus {
    background-color: #EDF3F7;
    border-color: #1B4965;
    color: #153B52;
}
QPushButton#preset:pressed {
    background-color: #E0EAF1;
}

QPushButton#rest {
    background-color: #FFFFFF;
    color: #9A3F08;
    border: 1px solid #D9B79A;
    border-radius: 6px;
    padding: 7px 12px;
    font-weight: 600;
}
QPushButton#rest:hover, QPushButton#rest:focus {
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
    border-color: #5C2304;
}
QPushButton#rest[active="true"]:focus {
    background-color: #7D3206;
    border: 2px solid #FDE68A;
    padding: 6px 11px;
}

QPushButton#danger {
    background-color: #FFFFFF;
    color: #991B1B;
    border: 1px solid #DFC3C3;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#danger:hover, QPushButton#danger:focus {
    background-color: #FEF2F2;
    border-color: #DC2626;
    color: #991B1B;
}
QPushButton#danger:pressed {
    background-color: #FEE2E2;
}
QPushButton#quietDanger {
    background: transparent;
    color: #6B7280;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
}
QPushButton#quietDanger:hover, QPushButton#quietDanger:focus {
    background-color: #FEF2F2;
    border-color: #E5B8B8;
    color: #991B1B;
}

/* ---------- 表单控件（统一素纸矢量箭头与齐平高度，告别原生拼接感） ---------- */
QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit, QLineEdit {
    background-color: #FFFFFF;
    color: #171B21;
    border: 1px solid #C2C9C1;
    border-radius: 6px;
    padding: 4px 9px;
    min-height: 22px;
    font-size: 13px;
}
QComboBox {
    padding-right: 26px;
}
QSpinBox, QDoubleSpinBox, QTimeEdit {
    padding: 3px 22px 3px 9px;
    min-height: 24px;
}
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QTimeEdit:disabled, QLineEdit:disabled {
    background-color: #F2F4F1;
    color: #7B8591;
    border-color: #DCE1DB;
}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QTimeEdit:hover, QLineEdit:hover {
    border-color: #8F9A93;
}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus, QLineEdit:focus {
    border-color: #1B4965;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    background: transparent;
}
QComboBox::down-arrow {
    image: url("__CHEVRON_DOWN_SVG__");
    width: 10px;
    height: 10px;
}
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #171B21;
    border: 1px solid #C2C9C1;
    selection-background-color: #EDF3F7;
    selection-color: #1B4965;
    outline: none;
    padding: 3px;
}

QSpinBox::up-button, QDoubleSpinBox::up-button, QTimeEdit::up-button {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 19px;
    min-height: 14px;
    border: none;
    border-left: 1px solid #EAEDE8;
    border-top-right-radius: 5px;
    background-color: transparent;
}
QSpinBox::down-button, QDoubleSpinBox::down-button, QTimeEdit::down-button {
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 19px;
    min-height: 14px;
    border: none;
    border-left: 1px solid #EAEDE8;
    border-bottom-right-radius: 5px;
    background-color: transparent;
}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QTimeEdit::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover, QTimeEdit::down-button:hover {
    background-color: #F1F4F2;
}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow, QTimeEdit::up-arrow {
    image: url("__CHEVRON_UP_SVG__");
    width: 8px;
    height: 8px;
}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow, QTimeEdit::down-arrow {
    image: url("__CHEVRON_DOWN_SVG__");
    width: 8px;
    height: 8px;
}

QCheckBox {
    background: transparent;
    spacing: 7px;
    color: #171B21;
    font-size: 13px;
    padding: 2px 4px;
    border-radius: 4px;
}
QCheckBox:focus {
    color: #1B4965;
    background-color: #EDF3F7;
}
QCheckBox:disabled {
    color: #7B8591;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid #737E77;
    border-radius: 3px;
    background-color: #FFFFFF;
}
QCheckBox::indicator:hover {
    border-color: #1B4965;
}
QCheckBox::indicator:disabled {
    background-color: #ECEEEB;
    border-color: #B9C1B9;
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

/* ---------- 纤细无箭头素纸滚动条 ---------- */
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px 0 2px 0;
}
QScrollBar::handle:vertical {
    background: #B5BEB6;
    border-radius: 4px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: #8C978F;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
    height: 0px;
}
QScrollBar:horizontal {
    background: transparent;
    height: 8px;
    margin: 0 2px 0 2px;
}
QScrollBar::handle:horizontal {
    background: #B5BEB6;
    border-radius: 4px;
    min-width: 28px;
}
QScrollBar::handle:horizontal:hover {
    background: #8C978F;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
    width: 0px;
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
    border-top: 2px solid #1B4965;
    padding-top: 6px;
}
QTabBar::tab:hover:!selected {
    color: #171B21;
    background-color: #E8EAE5;
}
QTabBar::tab:focus {
    border-bottom: 2px solid #9A3F08;
    color: #1B4965;
}

/* ---------- 表格与表内嵌控件留白 ---------- */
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
QWidget#cellWrap {
    background: transparent;
}
QWidget#cellWrap QComboBox {
    min-height: 20px;
    padding: 2px 22px 2px 8px;
    font-size: 12px;
}
QWidget#cellWrap QPushButton {
    padding: 3px 10px;
    font-size: 12px;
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
QHeaderView::section:first {
    border-top-left-radius: 5px;
}
QHeaderView::section:last {
    border-top-right-radius: 5px;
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
    color: #596370;
}
QMenu::separator {
    height: 1px;
    background: #DFE3DE;
    margin: 4px 8px;
}
""".replace("__CHECK_SVG__", _CHECK_SVG).replace("__CHEVRON_DOWN_SVG__", _CHEVRON_DOWN_SVG).replace("__CHEVRON_UP_SVG__", _CHEVRON_UP_SVG)
