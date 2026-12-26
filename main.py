"""CADFlow desktop application entry point."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow
from app.ui.theme import asset_path


def _set_windows_app_id() -> None:
    """Assign an explicit Windows AppUserModelID so Taskbar always shows CADFlow's own icon."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("t2narch.CADFlow.App")
    except Exception:
        pass


def _load_app_icon() -> QIcon:
    """Build a crisp multi-resolution QIcon from logo.png (PNG is built into QtGui, avoiding qico.dll misses)."""
    png_file = asset_path("logo.png")
    if Path(png_file).is_file():
        base = QPixmap(png_file)
        if not base.isNull():
            icon = QIcon()
            for sz in (16, 24, 32, 48, 64, 128, 256):
                icon.addPixmap(
                    base.scaled(
                        sz,
                        sz,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
            return icon
    ico_file = asset_path("logo.ico")
    if Path(ico_file).is_file():
        return QIcon(ico_file)
    return QIcon()


def main() -> int:
    _set_windows_app_id()
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    # Use Fusion style so Light/Dark Grey palettes and QSS render consistently on Windows 10/11
    app.setStyle("Fusion")
    app.setApplicationName("CADFlow")
    app.setOrganizationName("CADFlowAEC")

    icon = _load_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    initial_pdfs = [
        arg for arg in sys.argv[1:] if Path(arg).is_file() and arg.lower().endswith(".pdf")
    ]
    window = MainWindow(initial_pdfs=initial_pdfs)
    if not icon.isNull():
        window.setWindowIcon(icon)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
