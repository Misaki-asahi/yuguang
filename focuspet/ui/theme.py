# -*- coding: utf-8 -*-
"""桌面端统一样式表（温润纸感 + 藏青墨色 + 琥珀余光）。"""
from __future__ import annotations

APP_STYLE = """
QWidget {
    background-color: #F4F7FA;
    color: #1B2432;
    font-family: "Microsoft YaHei", "PingFang SC", "Segoe UI", sans-serif;
    font-size: 13px;
}

QFrame#card, QFrame#goalCard {
    background-color: #FFFFFF;
    border: 1px solid #E3EAF2;
    border-radius: 10px;
}
QFrame#goalCard {
    border: 1px solid #ECD8C1;
}

QFrame#kpi {
    background-color: #F7FAFD;
    border: 1px solid #E8EEF5;
    border-radius: 8px;
}
QLabel#kpiVal {
    background: transparent;
    color: #1D4B75;
    font-size: 16px;
    font-weight: 700;
}
QLabel#kpiName {
    background: transparent;
    color: #8391A5;
    font-size: 11px;
}

QLabel#title {
    background: transparent;
    font-size: 20px;
    font-weight: 700;
    color: #1D4B75;
}
QLabel#subtitle {
    background: transparent;
    font-size: 11.5px;
    color: #8391A5;
}
QLabel#sectionTitle {
    background: transparent;
    font-size: 11.5px;
    font-weight: 700;
    color: #7A8799;
}
QLabel#goal {
    background: transparent;
    color: #A84A08;
    font-size: 14px;
    font-weight: 600;
}
QLabel#stats {
    background: transparent;
    color: #5B6778;
    font-size: 11.5px;
}
QLabel#hint {
    background: transparent;
    color: #8391A5;
    font-size: 11.5px;
}

QLabel#pill {
    border-radius: 11px;
    padding: 4px 11px;
    font-size: 11.5px;
    font-weight: 600;
}
QLabel#pill[status="running"] {
    background-color: #ECFDF3;
    color: #15803D;
    border: 1px solid #BBF7D0;
}
QLabel#pill[status="resting"] {
    background-color: #FFF7ED;
    color: #B45309;
    border: 1px solid #FCD9B6;
}
QLabel#pill[status="paused"] {
    background-color: #F1F5F9;
    color: #64748B;
    border: 1px solid #CBD5E1;
}

QPushButton {
    background-color: #FFFFFF;
    color: #273244;
    border: 1px solid #D9E2EC;
    border-radius: 7px;
    padding: 7px 12px;
    font-size: 12.5px;
}
QPushButton:hover {
    background-color: #F7FAFD;
    border-color: #1D4B75;
    color: #1D4B75;
}
QPushButton:pressed {
    background-color: #EDF3F9;
}

QPushButton#primary {
    background-color: #1D4B75;
    color: #FFFFFF;
    border: 1px solid #1D4B75;
    font-weight: 600;
    padding: 8px 14px;
}
QPushButton#primary:hover {
    background-color: #255C8E;
    border-color: #255C8E;
    color: #FFFFFF;
}
QPushButton#primary:pressed {
    background-color: #163B5D;
}

QPushButton#preset {
    background-color: #F4F7FB;
    color: #3B495E;
    border: 1px solid #E2E9F1;
    border-radius: 14px;
    padding: 5px 10px;
    font-size: 12px;
}
QPushButton#preset:hover {
    background-color: #EAF2FA;
    border-color: #1D4B75;
    color: #1D4B75;
}

QPushButton#rest {
    background-color: #FFFBF5;
    color: #9A4D09;
    border: 1px solid #E8C094;
    border-radius: 7px;
    padding: 8px 12px;
    font-weight: 600;
}
QPushButton#rest:hover {
    background-color: #FFF3E2;
    border-color: #C97622;
}
QPushButton#rest[active="true"] {
    background-color: #B45309;
    color: #FFFFFF;
    border-color: #B45309;
}
QPushButton#rest[active="true"]:hover {
    background-color: #9A4607;
}

QPushButton#danger {
    background-color: transparent;
    color: #7A8799;
    border: 1px solid #E2E8F0;
}
QPushButton#danger:hover {
    background-color: #FEF2F2;
    border-color: #E5A4A4;
    color: #B91C1C;
}

QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {
    background-color: #FFFFFF;
    border: 1px solid #D5DFE9;
    border-radius: 6px;
    padding: 4px 9px;
    min-height: 22px;
}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QTimeEdit:hover {
    border-color: #9BB2C9;
}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus {
    border-color: #1D4B75;
}

QCheckBox {
    background: transparent;
    spacing: 7px;
    color: #2D394A;
}

QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #E3EAF2;
    border-radius: 10px;
    margin-top: 10px;
    padding: 14px 12px 10px 12px;
    font-weight: 600;
    color: #1D4B75;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    background-color: #F4F7FA;
    border-radius: 4px;
}

QTableWidget {
    background-color: #FFFFFF;
    alternate-background-color: #F8FAFC;
    border: 1px solid #E3EAF2;
    border-radius: 8px;
    gridline-color: #EEF2F7;
    selection-background-color: #E8F1FA;
    selection-color: #1B2432;
}
QHeaderView::section {
    background-color: #F2F6FA;
    color: #4B5B70;
    font-weight: 600;
    font-size: 12px;
    border: none;
    border-bottom: 1px solid #DDE6F0;
    padding: 7px 8px;
}
"""
