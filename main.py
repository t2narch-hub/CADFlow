"""CADFlow desktop application entry point."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.ui.main_window import MainWindow


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    # Use Fusion style so Dark/Light palettes and QSS render consistently on Windows 10/11
    app.setStyle("Fusion")
    app.setApplicationName("CADFlow")
    app.setOrganizationName("CADFlowAEC")

    initial_pdfs = [
        arg for arg in sys.argv[1:] if Path(arg).is_file() and arg.lower().endswith(".pdf")
    ]
    window = MainWindow(initial_pdfs=initial_pdfs)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
