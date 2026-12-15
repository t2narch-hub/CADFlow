"""Antigravity Studio modern Dark & Light QSS stylesheets + Fusion QPalette for PySide6."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette

DARK_PALETTE = {
    "bg": "#0d1017",
    "sidebar": "#111622",
    "content": "#0a0d14",
    "card": "#161c2a",
    "secondary": "#1e2638",
    "border": "#2a354d",
    "fg": "#eef2ff",
    "muted": "#8b98b8",
    "primary": "#6366f1",
    "primary_hover": "#7578f8",
    "primary_fg": "#ffffff",
    "success": "#22c55e",
    "warning": "#f59e0b",
    "error": "#f43f5e",
}

LIGHT_PALETTE = {
    "bg": "#f5f7fb",
    "sidebar": "#ffffff",
    "content": "#edf1f7",
    "card": "#ffffff",
    "secondary": "#edf2f9",
    "border": "#d8e0ee",
    "fg": "#0f172a",
    "muted": "#64748b",
    "primary": "#4f46e5",
    "primary_hover": "#4338ca",
    "primary_fg": "#ffffff",
    "success": "#16a34a",
    "warning": "#d97706",
    "error": "#e11d48",
}


def build_palette(dark: bool = True) -> QPalette:
    """Build explicit Qt Fusion QPalette so native Windows 11 white never leaks into Dark Mode."""
    p = DARK_PALETTE if dark else LIGHT_PALETTE
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(p["bg"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(p["fg"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(p["card"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(p["secondary"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(p["card"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(p["fg"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(p["fg"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(p["card"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(p["fg"]))
    pal.setColor(QPalette.ColorRole.BrightText, QColor(p["primary_fg"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(p["primary"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(p["primary_fg"]))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(p["muted"]))
    pal.setColor(QPalette.ColorRole.Mid, QColor(p["border"]))
    return pal


def build_stylesheet(dark: bool = True) -> str:
    p = DARK_PALETTE if dark else LIGHT_PALETTE
    return f"""
    QMainWindow, QDialog, QMessageBox {{
        background-color: {p['bg']};
        color: {p['fg']};
        font-family: "Segoe UI", "Inter", -apple-system, sans-serif;
        font-size: 12px;
    }}
    QWidget {{
        color: {p['fg']};
        font-size: 12px;
    }}
    QFrame#topHeader {{
        background-color: {p['sidebar']};
        border-bottom: 1px solid {p['border']};
    }}
    QFrame#leftSidebar {{
        background-color: {p['sidebar']};
        border-right: 1px solid {p['border']};
    }}
    QFrame#rightInspector {{
        background-color: {p['sidebar']};
        border-left: 1px solid {p['border']};
    }}
    QFrame#tabStripBar {{
        background-color: {p['sidebar']};
        border-bottom: 1px solid {p['border']};
    }}
    QFrame#statusBarFrame {{
        background-color: {p['sidebar']};
        border-top: 1px solid {p['border']};
    }}
    QFrame#inspectorCard {{
        background-color: {p['card']};
        border: 1px solid {p['border']};
        border-radius: 10px;
    }}
    QFrame#segmentedContainer {{
        background-color: {p['bg']};
        border: 1px solid {p['border']};
        border-radius: 8px;
    }}
    QFrame#hudPill {{
        background-color: {p['card']};
        border: 1px solid {p['border']};
        border-radius: 16px;
    }}
    /* Critical fix for Windows 11 white QScrollArea viewport in Dark Mode */
    QScrollArea, QScrollArea > QWidget > QWidget, QWidget#scrollBody, QFrame#inspectorFooter {{
        background-color: {p['sidebar']};
        border: none;
    }}
    QWidget#colorRowWidget {{
        background-color: transparent;
    }}
    QLabel {{
        background-color: transparent;
    }}
    QLabel#sectionTitle {{
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 0.6px;
        color: {p['muted']};
    }}
    QLabel#mutedLabel {{
        color: {p['muted']};
        font-size: 11px;
    }}
    QLabel#stepBadge {{
        background-color: {p['secondary']};
        color: {p['primary']};
        border-radius: 5px;
        font-weight: 700;
        font-size: 11px;
        min-width: 20px;
        max-width: 20px;
        min-height: 20px;
        max-height: 20px;
    }}
    QPushButton {{
        background-color: {p['card']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        border-radius: 7px;
        padding: 5px 10px;
        font-weight: 500;
    }}
    QPushButton:hover {{
        background-color: {p['secondary']};
        border-color: {p['primary']};
    }}
    QPushButton:disabled {{
        color: {p['muted']};
        background-color: {p['bg']};
        border-color: {p['border']};
    }}
    QPushButton#primaryBtn {{
        background-color: {p['primary']};
        color: {p['primary_fg']};
        border: none;
        border-radius: 9px;
        padding: 9px 14px;
        font-weight: 600;
        font-size: 13px;
    }}
    QPushButton#primaryBtn:hover {{
        background-color: {p['primary_hover']};
    }}
    QPushButton#primaryBtn:disabled {{
        background-color: {p['secondary']};
        color: {p['muted']};
    }}
    QPushButton#segBtn {{
        background-color: transparent;
        color: {p['muted']};
        border: none;
        border-radius: 6px;
        padding: 4px 11px;
        font-weight: 500;
    }}
    QPushButton#segBtn:hover {{
        color: {p['fg']};
    }}
    QPushButton#segBtn[active="true"] {{
        background-color: {p['primary']};
        color: {p['primary_fg']};
        font-weight: 600;
    }}
    QPushButton#pickBtn[active="true"] {{
        background-color: {p['primary']};
        color: {p['primary_fg']};
        border-color: {p['primary']};
        font-weight: 600;
    }}
    QPushButton#ghostBtn {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {p['muted']};
        padding: 4px 8px;
    }}
    QPushButton#ghostBtn:hover {{
        background-color: {p['secondary']};
        color: {p['fg']};
    }}
    QPushButton#addTabBtn {{
        background-color: {p['card']};
        border: 1px solid {p['border']};
        border-radius: 6px;
        color: {p['fg']};
        font-size: 14px;
        font-weight: 700;
        padding: 0px;
    }}
    QPushButton#addTabBtn:hover {{
        background-color: {p['secondary']};
        border-color: {p['primary']};
    }}
    QTabBar {{
        background-color: {p['sidebar']};
    }}
    QTabBar::tab {{
        background-color: {p['sidebar']};
        color: {p['muted']};
        border-right: 1px solid {p['border']};
        border-top: 2px solid transparent;
        padding: 7px 12px;
        min-width: 110px;
        max-width: 230px;
    }}
    QTabBar::tab:hover {{
        background-color: {p['card']};
        color: {p['fg']};
    }}
    QTabBar::tab:selected {{
        background-color: {p['content']};
        color: {p['fg']};
        font-weight: 600;
        border-top: 2px solid {p['primary']};
    }}
    QComboBox, QDoubleSpinBox, QLineEdit {{
        background-color: {p['bg']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        border-radius: 7px;
        padding: 4px 8px;
        min-height: 24px;
    }}
    QComboBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {{
        border-color: {p['primary']};
    }}
    QComboBox::drop-down {{
        border: none;
        width: 20px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {p['card']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        selection-background-color: {p['primary']};
        selection-color: {p['primary_fg']};
    }}
    QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
        background-color: {p['secondary']};
        border-left: 1px solid {p['border']};
        width: 16px;
    }}
    QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{
        background-color: {p['primary']};
    }}
    QCheckBox {{
        spacing: 8px;
        color: {p['fg']};
        background-color: transparent;
    }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border-radius: 4px;
        border: 1.5px solid {p['muted']};
        background-color: {p['bg']};
    }}
    QCheckBox::indicator:hover {{
        border-color: {p['primary']};
    }}
    QCheckBox::indicator:checked {{
        background-color: {p['primary']};
        border-color: {p['primary']};
    }}
    QMenu {{
        background-color: {p['card']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 4px;
    }}
    QMenu::item {{
        padding: 6px 14px;
        border-radius: 5px;
    }}
    QMenu::item:selected {{
        background-color: {p['primary']};
        color: {p['primary_fg']};
    }}
    QSlider::groove:horizontal {{
        height: 4px;
        background: {p['border']};
        border-radius: 2px;
    }}
    QSlider::sub-page:horizontal {{
        background: {p['primary']};
        border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        background: {p['primary']};
        border: 2px solid {p['card']};
        width: 14px;
        height: 14px;
        margin: -6px 0;
        border-radius: 8px;
    }}
    QProgressBar {{
        background-color: {p['bg']};
        border: 1px solid {p['border']};
        border-radius: 5px;
        height: 8px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        background-color: {p['primary']};
        border-radius: 4px;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 7px;
        margin: 0px;
    }}
    QScrollBar::handle:vertical {{
        background: {p['border']};
        border-radius: 3px;
        min-height: 24px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 7px;
    }}
    QScrollBar::handle:horizontal {{
        background: {p['border']};
        border-radius: 3px;
    }}
    QTreeWidget {{
        background-color: {p['sidebar']};
        color: {p['fg']};
        border: none;
        outline: none;
    }}
    QTreeWidget::item {{
        padding: 4px 6px;
        border-radius: 6px;
    }}
    QTreeWidget::item:hover {{
        background-color: {p['secondary']};
    }}
    QTreeWidget::item:selected {{
        background-color: {p['card']};
        border: 1px solid {p['primary']};
        color: {p['fg']};
    }}
    QToolTip {{
        background-color: {p['card']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        padding: 4px 8px;
        border-radius: 6px;
    }}
    """
