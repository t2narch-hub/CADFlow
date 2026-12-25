"""CADFlow Studio Light (default) & Soft Dark Grey QSS + Fusion QPalette + PyInstaller-safe asset resolver."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QColor, QPalette

# Approved palette: Engineering Blue (#2f75c3 / #3b84d4) + Light default & Soft Architectural Dark Grey
LIGHT_PALETTE = {
    "gutter": "#dde3ec",
    "bg": "#f3f4f6",
    "sidebar": "#ffffff",
    "content": "#e8ecf1",
    "card": "#ffffff",
    "input": "#f7f8fa",
    "secondary": "#eceff4",
    "border": "#d8dee8",
    "fg": "#181c24",
    "muted": "#647082",
    "primary": "#2f75c3",
    "primary_hover": "#2562a8",
    "primary_fg": "#ffffff",
    "success": "#16a34a",
    "warning": "#d97706",
    "error": "#e11d48",
}

DARK_PALETTE = {
    "gutter": "#22252a",
    "bg": "#2c2f34",
    "sidebar": "#33373d",
    "content": "#26292e",
    "card": "#3b4048",
    "input": "#2f3339",
    "secondary": "#454b54",
    "border": "#525964",
    "fg": "#f3f5f8",
    "muted": "#b8c0cc",
    "primary": "#3b84d4",
    "primary_hover": "#4c92df",
    "primary_fg": "#ffffff",
    "success": "#34d399",
    "warning": "#fbbf24",
    "error": "#fb7185",
}


def asset_path(filename: str) -> str:
    """Resolve path inside app/assets for both source runs and PyInstaller --onefile bundles."""
    if hasattr(sys, "_MEIPASS"):
        base = Path(getattr(sys, "_MEIPASS")) / "app" / "assets"
    else:
        base = Path(__file__).resolve().parent.parent / "assets"
    return str(base / filename)


def _qss_url(filename: str) -> str:
    """Return forward-slash path safe for Qt QSS url(...)."""
    return Path(asset_path(filename)).as_posix()


def build_palette(dark: bool = False) -> QPalette:
    """Build explicit Qt Fusion QPalette for consistent rendering on Windows 10/11."""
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


def build_stylesheet(dark: bool = False) -> str:
    """Build unified-radius QSS (12px floating panels/cards, 8px controls/tabs, 6px badges/checks)."""
    p = DARK_PALETTE if dark else LIGHT_PALETTE
    check_svg = _qss_url("check_white.svg")
    chevron_svg = _qss_url("chevron_down_dark.svg" if dark else "chevron_down_light.svg")
    close_svg = _qss_url("close_dark.svg" if dark else "close_light.svg")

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
    QWidget#studioRoot {{
        background-color: {p['gutter']};
    }}
    /* Unified 12px Floating Studio Panels */
    QFrame#topHeader {{
        background-color: {p['sidebar']};
        border: 1px solid {p['border']};
        border-radius: 12px;
    }}
    QFrame#leftSidebar {{
        background-color: {p['sidebar']};
        border: 1px solid {p['border']};
        border-radius: 12px;
    }}
    QFrame#centerWorkspace {{
        background-color: {p['content']};
        border: 1px solid {p['border']};
        border-radius: 12px;
    }}
    QFrame#rightInspector {{
        background-color: {p['sidebar']};
        border: 1px solid {p['border']};
        border-radius: 12px;
    }}
    QFrame#tabStripBar {{
        background-color: {p['sidebar']};
        border: none;
        border-bottom: 1px solid {p['border']};
        border-top-left-radius: 11px;
        border-top-right-radius: 11px;
    }}
    QFrame#canvasBanner {{
        background-color: {p['sidebar']};
        border: none;
        border-bottom: 1px solid {p['border']};
    }}
    QFrame#hudBar {{
        background-color: {p['sidebar']};
        border: none;
        border-top: 1px solid {p['border']};
        border-bottom-left-radius: 11px;
        border-bottom-right-radius: 11px;
    }}
    QFrame#statusBarFrame {{
        background-color: {p['sidebar']};
        border: 1px solid {p['border']};
        border-radius: 10px;
    }}
    /* Unified 12px Card Radius */
    QFrame#inspectorCard {{
        background-color: {p['card']};
        border: 1px solid {p['border']};
        border-radius: 12px;
    }}
    /* Unified 8px Segmented / Stepper Containers */
    QFrame#segmentedContainer {{
        background-color: {p['input']};
        border: 1px solid {p['border']};
        border-radius: 8px;
    }}
    QFrame#stepperBox {{
        background-color: {p['input']};
        border: 1px solid {p['border']};
        border-radius: 8px;
    }}
    QScrollArea, QScrollArea > QWidget > QWidget, QWidget#scrollBody {{
        background-color: transparent;
        border: none;
    }}
    QFrame#inspectorFooter {{
        background-color: {p['sidebar']};
        border: none;
        border-top: 1px solid {p['border']};
        border-bottom-left-radius: 11px;
        border-bottom-right-radius: 11px;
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
        border-radius: 6px;
        font-weight: 700;
        font-size: 11px;
        min-width: 20px;
        max-width: 20px;
        min-height: 20px;
        max-height: 20px;
    }}
    QLabel#dropZoneLabel {{
        color: {p['muted']};
        font-size: 11px;
        background-color: {p['input']};
        border: 1.5px dashed {p['border']};
        border-radius: 10px;
        padding: 10px;
    }}
    /* Unified 8px Buttons */
    QPushButton {{
        background-color: {p['input']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 5px 10px;
        font-weight: 500;
    }}
    QPushButton:hover {{
        background-color: {p['secondary']};
        border-color: {p['primary']};
    }}
    QPushButton:disabled {{
        color: {p['muted']};
        background-color: {p['input']};
        border-color: {p['border']};
    }}
    QPushButton#brandBtn {{
        background-color: transparent;
        border: none;
        border-radius: 8px;
        padding: 2px 6px;
    }}
    QPushButton#brandBtn:hover {{
        background-color: {p['secondary']};
    }}
    QPushButton#primaryBtn {{
        background-color: {p['primary']};
        color: {p['primary_fg']};
        border: none;
        border-radius: 8px;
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
        padding: 4px 10px;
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
        border-radius: 8px;
        color: {p['muted']};
        padding: 4px 8px;
    }}
    QPushButton#ghostBtn:hover {{
        background-color: {p['secondary']};
        color: {p['fg']};
    }}
    QPushButton#addTabBtn {{
        background-color: {p['input']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        color: {p['fg']};
        font-size: 15px;
        font-weight: 700;
        padding: 0px;
    }}
    QPushButton#addTabBtn:hover {{
        background-color: {p['primary']};
        color: {p['primary_fg']};
        border-color: {p['primary']};
    }}
    /* Crisp, bold +/- stepper buttons for Ratio and Zoom */
    QPushButton#stepLeftBtn {{
        background-color: {p['secondary']};
        color: {p['fg']};
        border: none;
        border-right: 1px solid {p['border']};
        border-top-left-radius: 7px;
        border-bottom-left-radius: 7px;
        border-top-right-radius: 0px;
        border-bottom-right-radius: 0px;
        font-size: 15px;
        font-weight: 700;
        padding: 0px;
    }}
    QPushButton#stepRightBtn {{
        background-color: {p['secondary']};
        color: {p['fg']};
        border: none;
        border-left: 1px solid {p['border']};
        border-top-right-radius: 7px;
        border-bottom-right-radius: 7px;
        border-top-left-radius: 0px;
        border-bottom-left-radius: 0px;
        font-size: 15px;
        font-weight: 700;
        padding: 0px;
    }}
    QPushButton#stepLeftBtn:hover, QPushButton#stepRightBtn:hover {{
        background-color: {p['primary']};
        color: {p['primary_fg']};
    }}
    /* Modern Rounded Tabs with Spacious, Interactive Close Button */
    QTabBar {{
        background-color: {p['sidebar']};
        qproperty-drawBase: 0;
        border: none;
    }}
    QTabBar::tab {{
        background-color: transparent;
        color: {p['muted']};
        border: 1px solid transparent;
        border-radius: 8px;
        margin: 4px 2px 4px 4px;
        padding: 5px 8px 5px 12px;
        min-width: 132px;
        max-width: 265px;
    }}
    QTabBar::tab:hover {{
        background-color: {p['secondary']};
        color: {p['fg']};
    }}
    QTabBar::tab:selected {{
        background-color: {p['content']};
        color: {p['fg']};
        font-weight: 600;
        border: 1px solid {p['border']};
        border-top: 2px solid {p['primary']};
    }}
    QPushButton#tabCloseBtn {{
        background-color: transparent;
        color: {p['muted']};
        border: 1px solid transparent;
        border-radius: 6px;
        padding: 0px;
    }}
    QPushButton#tabCloseBtn:hover {{
        background-color: {'rgba(239, 68, 68, 0.22)' if dark else '#fee2e2'};
        color: {'#f87171' if dark else '#dc2626'};
        border: 1px solid {'rgba(248, 113, 113, 0.55)' if dark else '#fca5a5'};
    }}
    QPushButton#tabCloseBtn:pressed {{
        background-color: #dc2626;
        color: #ffffff;
        border: 1px solid #dc2626;
    }}
    QPushButton#dangerGhostBtn {{
        background-color: transparent;
        color: {p['muted']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 5px 10px;
        font-weight: 500;
    }}
    QPushButton#dangerGhostBtn:hover {{
        background-color: {'rgba(239, 68, 68, 0.16)' if dark else '#fef2f2'};
        color: {'#f87171' if dark else '#dc2626'};
        border-color: {'rgba(248, 113, 113, 0.50)' if dark else '#fca5a5'};
    }}
    QPushButton#dangerGhostBtn:disabled {{
        background-color: transparent;
        color: {p['muted']};
        border-color: {p['border']};
    }}
    QSplitter::handle {{
        background-color: transparent;
    }}
    QSplitter::handle:hover {{
        background-color: {p['primary']};
        border-radius: 3px;
        margin: 28px 2px;
    }}
    /* Unified 8px Inputs & Dropdowns with Crisp SVG Chevron (Zero Double-Margin Clipping) */
    QComboBox {{
        background-color: {p['input']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 0px 4px 0px 10px;
        min-height: 28px;
    }}
    QComboBox:hover {{
        background-color: {p['secondary']};
        border-color: {p['primary']};
    }}
    QComboBox#hudCombo {{
        font-family: Consolas, monospace;
        font-weight: 600;
        padding: 0px 4px 0px 10px;
        min-height: 28px;
        max-height: 28px;
    }}
    QPushButton#hudBtn {{
        background-color: {p['input']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 0px 12px;
        font-weight: 500;
    }}
    QPushButton#hudBtn:hover {{
        background-color: {p['secondary']};
        border-color: {p['primary']};
    }}
    QLineEdit {{
        background-color: {p['input']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 4px 8px;
        min-height: 24px;
    }}
    QComboBox:focus, QLineEdit:focus {{
        border-color: {p['primary']};
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: center right;
        width: 20px;
        border: none;
        background: transparent;
    }}
    QComboBox::down-arrow {{
        image: url("{chevron_svg}");
        width: 12px;
        height: 12px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {p['card']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        selection-background-color: {p['primary']};
        selection-color: {p['primary_fg']};
    }}
    /* Borderless inner spinbox inside stepperBox */
    QDoubleSpinBox#stepperSpin {{
        background-color: transparent;
        color: {p['fg']};
        border: none;
        padding: 2px 4px;
        font-family: Consolas, monospace;
        font-weight: 600;
    }}
    QDoubleSpinBox {{
        background-color: {p['input']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 4px 8px;
        min-height: 24px;
    }}
    /* Crisp Checkboxes with White SVG Tick */
    QCheckBox {{
        spacing: 8px;
        color: {p['fg']};
        background-color: transparent;
    }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border-radius: 5px;
        border: 1.5px solid {p['muted']};
        background-color: {p['input']};
    }}
    QCheckBox::indicator:hover {{
        border-color: {p['primary']};
    }}
    QCheckBox::indicator:checked {{
        background-color: {p['primary']};
        border-color: {p['primary']};
        image: url("{check_svg}");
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
        border-radius: 6px;
    }}
    QMenu::item:selected {{
        background-color: {p['primary']};
        color: {p['primary_fg']};
    }}
    QSlider::groove:horizontal {{
        height: 5px;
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
        margin: -5px 0;
        border-radius: 8px;
    }}
    QProgressBar {{
        background-color: {p['input']};
        border: 1px solid {p['border']};
        border-radius: 6px;
        height: 8px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        background-color: {p['primary']};
        border-radius: 5px;
    }}
    /* Option 2: Emerald-Green Floating Progress Pill + Synced Status Bar Progress */
    QFrame#floatingProgressPill {{
        background-color: {p['card']};
        border: 1.5px solid {'#22c55e' if dark else '#16a34a'};
        border-radius: 14px;
    }}
    QFrame#statusProgressBox {{
        background-color: {'#2f3c36' if dark else '#ecfdf5'};
        border: 1px solid {'#2d6a4f' if dark else '#86efac'};
        border-radius: 7px;
    }}
    QProgressBar#emeraldProgressBar {{
        background-color: {'#262b30' if dark else '#e2e8f0'};
        border: none;
        border-radius: 4px;
        min-height: 8px;
        max-height: 8px;
    }}
    QProgressBar#emeraldProgressBar::chunk {{
        background: qlineargradient(
            x1:0, y1:0, x2:1, y2:0,
            stop:0 #16a34a,
            stop:0.55 #22c55e,
            stop:1 #4ade80
        );
        border-radius: 4px;
    }}
    QProgressBar#emeraldProgressBarSmall {{
        background-color: {'#262b30' if dark else '#d1fae5'};
        border: none;
        border-radius: 4px;
        min-height: 7px;
        max-height: 7px;
    }}
    QProgressBar#emeraldProgressBarSmall::chunk {{
        background: qlineargradient(
            x1:0, y1:0, x2:1, y2:0,
            stop:0 #16a34a,
            stop:1 #22c55e
        );
        border-radius: 4px;
    }}
    QLabel#emeraldPctLabel {{
        color: {'#4ade80' if dark else '#15803d'};
        font-family: Consolas, monospace;
        font-weight: 700;
        font-size: 12px;
    }}
    QLabel#emeraldEtaLabel {{
        color: {'#86efac' if dark else '#15803d'};
        font-family: Consolas, monospace;
        font-weight: 600;
        font-size: 11px;
    }}
    QLabel#statusProgressText {{
        color: {'#dcfce7' if dark else '#166534'};
        font-weight: 600;
        font-size: 11px;
    }}
    QLabel#statusProgressEta {{
        color: {'#4ade80' if dark else '#15803d'};
        font-family: Consolas, monospace;
        font-weight: 700;
        font-size: 11px;
    }}
    QPushButton#pillCancelBtn {{
        background-color: transparent;
        color: {p['muted']};
        border: 1px solid {p['border']};
        border-radius: 6px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: 600;
    }}
    QPushButton#pillCancelBtn:hover {{
        background-color: {'#4c262d' if dark else '#ffe4e6'};
        color: {'#fb7185' if dark else '#be123c'};
        border-color: {'#fb7185' if dark else '#fda4af'};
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
        margin: 0px;
    }}
    QScrollBar::handle:horizontal {{
        background: {p['border']};
        border-radius: 3px;
        min-width: 24px;
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0px;
    }}
    /* Clean Single-Pill Sidebar Tree (eliminates blue branch gutter artifact!) */
    QTreeWidget {{
        background-color: {p['sidebar']};
        color: {p['fg']};
        border: none;
        outline: none;
        show-decoration-selected: 0;
    }}
    QTreeWidget::branch {{
        background-color: {p['sidebar']};
        border: none;
    }}
    QTreeWidget::branch:selected, QTreeWidget::branch:hover, QTreeWidget::branch:active {{
        background-color: {p['sidebar']};
        border: none;
    }}
    QTreeWidget::item {{
        padding: 5px 8px;
        margin: 2px 2px;
        border-radius: 8px;
        border: 1px solid transparent;
    }}
    QTreeWidget::item:hover {{
        background-color: {p['secondary']};
    }}
    QTreeWidget::item:selected {{
        background-color: {p['card']};
        border: 1.5px solid {p['primary']};
        color: {p['fg']};
    }}
    QTreeWidget::indicator {{
        width: 15px;
        height: 15px;
        border-radius: 4px;
        border: 1.5px solid {p['muted']};
        background-color: {p['input']};
    }}
    QTreeWidget::indicator:checked {{
        background-color: {p['primary']};
        border-color: {p['primary']};
        image: url("{check_svg}");
    }}
    QToolTip {{
        background-color: {p['card']};
        color: {p['fg']};
        border: 1px solid {p['border']};
        padding: 4px 8px;
        border-radius: 6px;
    }}
    """
