"""CADFlow desktop application entry point."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow
from app.ui.theme import asset_path


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    # Use Fusion style so Light/Dark Grey palettes and QSS render consistently on Windows 10/11
    app.setStyle("Fusion")
    app.setApplicationName("CADFlow")
    app.setOrganizationName("CADFlowAEC")

    logo_file = asset_path("logo.png")
    if Path(logo_file).is_file():
        app.setWindowIcon(QIcon(logo_file))

    initial_pdfs = [
        arg for arg in sys.argv[1:] if Path(arg).is_file() and arg.lower().endswith(".pdf")
    ]
    window = MainWindow(initial_pdfs=initial_pdfs)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
