"""Option 2 Emerald-Green Progress UI: Floating Canvas Progress Pill + Synced Status Bar Progress."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class FloatingProgressPill(QFrame):
    """Floating bottom-center emerald progress card overlaid on the PDF canvas."""

    cancel_requested = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("floatingProgressPill")
        self.setFixedWidth(440)
        self.setVisible(False)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 58))
        self.setGraphicsEffect(shadow)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(6)

        # Row 1: pulsing green dot + title + % badge + Cancel button
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        self.lbl_dot = QLabel("●")
        self.lbl_dot.setStyleSheet("color: #22c55e; font-size: 12px; font-weight: 700;")
        self.lbl_title = QLabel("Processing…")
        self.lbl_title.setStyleSheet("font-size: 12px; font-weight: 700;")

        self.lbl_pct = QLabel("0%")
        self.lbl_pct.setObjectName("emeraldPctLabel")
        self.lbl_pct.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("pillCancelBtn")
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.cancel_requested.emit)

        row1.addWidget(self.lbl_dot)
        row1.addWidget(self.lbl_title, 1)
        row1.addWidget(self.lbl_pct)
        row1.addWidget(self.btn_cancel)
        lay.addLayout(row1)

        # Row 2: sleek 8px emerald progress bar (0..1000 for smooth fill)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("emeraldProgressBar")
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        lay.addWidget(self.progress_bar)

        # Row 3: stage detail + live ETA / elapsed
        row3 = QHBoxLayout()
        row3.setSpacing(8)
        self.lbl_detail = QLabel("")
        self.lbl_detail.setObjectName("mutedLabel")
        self.lbl_eta = QLabel("")
        self.lbl_eta.setObjectName("emeraldEtaLabel")
        self.lbl_eta.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row3.addWidget(self.lbl_detail, 1)
        row3.addWidget(self.lbl_eta)
        lay.addLayout(row3)

        self._pulse_phase = False
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(450)
        self._pulse_timer.timeout.connect(self._tick_pulse)

    def _tick_pulse(self) -> None:
        self._pulse_phase = not self._pulse_phase
        color = "#4ade80" if self._pulse_phase else "#16a34a"
        self.lbl_dot.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 700;")

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        max_w = max(260, parent.width() - 32)
        target_w = min(440, max_w)
        if self.width() != target_w:
            self.setFixedWidth(target_w)
        self.adjustSize()
        x = max(12, (parent.width() - self.width()) // 2)
        y = max(12, parent.height() - self.height() - 16)
        self.move(x, y)

    def set_running(
        self,
        title: str,
        fraction: float,
        detail: str,
        eta_text: str,
        cancellable: bool,
        cancel_label: str,
    ) -> None:
        frac = max(0.0, min(1.0, fraction))
        self.lbl_dot.setText("●")
        self.lbl_title.setText(title)
        self.lbl_pct.setText(f"{int(round(frac * 100))}%")
        self.progress_bar.setValue(int(round(frac * 1000)))
        self.lbl_detail.setText(detail)
        self.lbl_eta.setText(eta_text)
        self.btn_cancel.setText(cancel_label)
        self.btn_cancel.setVisible(cancellable)
        if not self._pulse_timer.isActive():
            self._pulse_timer.start()
        if not self.isVisible():
            self.show()
            self.raise_()
        self.reposition()

    def set_finished(
        self, title: str, detail: str, right_text: str, is_cancelled: bool = False
    ) -> None:
        self._pulse_timer.stop()
        if is_cancelled:
            self.lbl_dot.setText("✕")
            self.lbl_dot.setStyleSheet("color: #f59e0b; font-size: 12px; font-weight: 700;")
        else:
            self.lbl_dot.setText("✓")
            self.lbl_dot.setStyleSheet("color: #22c55e; font-size: 13px; font-weight: 700;")
            self.lbl_pct.setText("100%")
            self.progress_bar.setValue(1000)
        self.lbl_title.setText(title)
        self.lbl_detail.setText(detail)
        self.lbl_eta.setText(right_text)
        self.btn_cancel.setVisible(False)
        if not self.isVisible():
            self.show()
            self.raise_()
        self.reposition()

    def hide_pill(self) -> None:
        self._pulse_timer.stop()
        self.setVisible(False)


class StatusBarProgressWidget(QFrame):
    """Synced emerald-green compact progress bar embedded in the bottom status bar."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("statusProgressBox")
        self.setFixedHeight(22)
        self.setVisible(False)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 1, 8, 1)
        lay.setSpacing(8)

        self.lbl_dot = QLabel("●")
        self.lbl_dot.setStyleSheet("color: #22c55e; font-size: 9px; font-weight: 700;")

        self.lbl_task = QLabel("")
        self.lbl_task.setObjectName("statusProgressText")

        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("emeraldProgressBarSmall")
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedWidth(136)
        self.progress_bar.setTextVisible(False)

        self.lbl_eta = QLabel("")
        self.lbl_eta.setObjectName("statusProgressEta")

        lay.addWidget(self.lbl_dot)
        lay.addWidget(self.lbl_task)
        lay.addWidget(self.progress_bar)
        lay.addWidget(self.lbl_eta)

    def set_running(self, short_title: str, fraction: float, eta_text: str) -> None:
        frac = max(0.0, min(1.0, fraction))
        pct = int(round(frac * 100))
        self.lbl_dot.setText("●")
        self.lbl_dot.setStyleSheet("color: #22c55e; font-size: 9px; font-weight: 700;")
        self.lbl_task.setText(f"{short_title} {pct}%")
        self.progress_bar.setValue(int(round(frac * 1000)))
        self.lbl_eta.setText(eta_text)
        self.setVisible(True)

    def set_finished(self, summary: str, is_cancelled: bool = False) -> None:
        if is_cancelled:
            self.lbl_dot.setText("✕")
            self.lbl_dot.setStyleSheet("color: #f59e0b; font-size: 10px; font-weight: 700;")
        else:
            self.lbl_dot.setText("✓")
            self.lbl_dot.setStyleSheet("color: #22c55e; font-size: 10px; font-weight: 700;")
            self.progress_bar.setValue(1000)
        self.lbl_task.setText(summary)
        self.lbl_eta.setText("100%" if not is_cancelled else "")
        self.setVisible(True)

    def hide_bar(self) -> None:
        self.setVisible(False)
