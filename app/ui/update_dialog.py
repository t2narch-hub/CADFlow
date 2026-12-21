"""CADFlow Studio Light / Dark Grey UpdateDialog & circular update icon."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.core.updater import (
    AppUpdateController,
    ReleaseInfo,
    current_version_label,
    is_frozen_exe,
)
from app.i18n import tr
from app.ui.theme import DARK_PALETTE, LIGHT_PALETTE


def make_update_icon(color_hex: str, size: int = 16) -> QIcon:
    """Render a crisp HiDPI circular download/update vector icon."""
    scale = 2
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(scale)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = size / 24.0
    p.scale(s, s)
    pen = QPen(
        QColor(color_hex),
        2.0,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(12.0, 12.0), 8.6, 8.6)
    p.drawLine(QPointF(12.0, 7.2), QPointF(12.0, 15.8))
    p.drawPolyline(
        QPolygonF([QPointF(8.6, 12.6), QPointF(12.0, 16.0), QPointF(15.4, 12.6)])
    )
    p.end()
    return QIcon(pm)


def _format_bytes(size: int) -> str:
    if size <= 0:
        return "—"
    mb = size / (1024.0 * 1024.0)
    if mb >= 1.0:
        return f"{mb:.1f} MB"
    kb = size / 1024.0
    return f"{kb:.0f} KB"


class UpdateDialog(QDialog):
    """Studio-themed update dialog with release notes, SHA-256 verified download, and restart."""

    def __init__(
        self,
        release: ReleaseInfo,
        updater: AppUpdateController,
        lang: str = "en",
        dark_mode: bool = False,
        on_apply_callback: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.release = release
        self.updater = updater
        self._lang = lang
        self._dark = dark_mode
        self._on_apply_callback = on_apply_callback
        self._downloading = False
        self._signals_connected = False

        self.setWindowTitle(tr(lang, "update_title"))
        self.setModal(True)
        self.setFixedWidth(510)

        pal = DARK_PALETTE if dark_mode else LIGHT_PALETTE
        bg = pal["bg"]
        card_bg = pal["card"]
        border = pal["border"]
        fg = pal["fg"]
        muted = pal["muted"]
        accent = pal["primary"]
        badge_bg = "#263c57" if dark_mode else "#dbeafe"
        safe_bg = "#1e3a2f" if dark_mode else "#ecfdf5"
        safe_bd = "#2e5c47" if dark_mode else "#a7f3d0"
        safe_fg = "#6ee7b7" if dark_mode else "#047857"
        err_bg = "#472229" if dark_mode else "#ffe4e6"
        err_fg = "#fda4af" if dark_mode else "#be123c"
        track_bg = pal["secondary"]

        self.setStyleSheet(f"""
            QDialog {{
                background-color: {bg};
                color: {fg};
            }}
            QLabel#UpdateTitle {{
                color: {fg};
                font-size: 16px;
                font-weight: 700;
                background: transparent;
            }}
            QLabel#UpdateSubtitle {{
                color: {muted};
                font-size: 12px;
                background: transparent;
            }}
            QFrame#UpdateInfoCard {{
                background-color: {card_bg};
                border: 1px solid {border};
                border-radius: 12px;
            }}
            QLabel#MetaKey {{
                color: {muted};
                font-size: 12px;
                font-weight: 500;
                background: transparent;
            }}
            QLabel#MetaVal {{
                color: {fg};
                font-size: 13px;
                font-weight: 600;
                background: transparent;
            }}
            QLabel#MetaNewVal {{
                color: {accent};
                font-size: 13px;
                font-weight: 700;
                background: transparent;
            }}
            QTextEdit#ReleaseNotes {{
                background-color: {card_bg};
                color: {fg};
                border: 1px solid {border};
                border-radius: 10px;
                padding: 8px 10px;
                font-size: 12.5px;
            }}
            QFrame#SafeStrip {{
                background-color: {safe_bg};
                border: 1px solid {safe_bd};
                border-radius: 10px;
            }}
            QLabel#SafeLabel {{
                color: {safe_fg};
                font-size: 12px;
                font-weight: 500;
                background: transparent;
            }}
            QLabel#ProgressLabel {{
                color: {fg};
                font-size: 12px;
                font-weight: 600;
                background: transparent;
            }}
            QLabel#ErrorBanner {{
                background-color: {err_bg};
                color: {err_fg};
                border-radius: 8px;
                padding: 8px 12px;
                font-size: 12px;
                font-weight: 500;
            }}
            QProgressBar#UpdateProgress {{
                background-color: {track_bg};
                border: none;
                border-radius: 5px;
                min-height: 10px;
                max-height: 10px;
            }}
            QProgressBar#UpdateProgress::chunk {{
                background-color: {accent};
                border-radius: 5px;
            }}
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # Header
        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(12)
        badge = QLabel()
        badge.setFixedSize(42, 42)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(f"background-color: {badge_bg}; border-radius: 21px;")
        badge.setPixmap(make_update_icon(accent, size=22).pixmap(22, 22))
        hdr_row.addWidget(badge)

        hdr_txt = QVBoxLayout()
        hdr_txt.setContentsMargins(0, 0, 0, 0)
        hdr_txt.setSpacing(2)
        lbl_title = QLabel(tr(lang, "update_title"))
        lbl_title.setObjectName("UpdateTitle")
        lbl_sub = QLabel(tr(lang, "update_subtitle"))
        lbl_sub.setObjectName("UpdateSubtitle")
        hdr_txt.addWidget(lbl_title)
        hdr_txt.addWidget(lbl_sub)
        hdr_row.addLayout(hdr_txt, 1)
        root.addLayout(hdr_row)

        # Version & Size card
        info_card = QFrame()
        info_card.setObjectName("UpdateInfoCard")
        grid = QFormLayout(info_card)
        grid.setContentsMargins(14, 10, 14, 10)
        grid.setVerticalSpacing(6)
        grid.setHorizontalSpacing(14)

        k_cur = QLabel(tr(lang, "update_current"))
        k_cur.setObjectName("MetaKey")
        v_cur = QLabel(current_version_label())
        v_cur.setObjectName("MetaVal")
        grid.addRow(k_cur, v_cur)

        k_new = QLabel(tr(lang, "update_latest"))
        k_new.setObjectName("MetaKey")
        v_new = QLabel(release.display_label)
        v_new.setObjectName("MetaNewVal")
        grid.addRow(k_new, v_new)

        if release.size_bytes > 0:
            k_sz = QLabel(tr(lang, "update_size"))
            k_sz.setObjectName("MetaKey")
            v_sz = QLabel(_format_bytes(release.size_bytes))
            v_sz.setObjectName("MetaVal")
            grid.addRow(k_sz, v_sz)
        root.addWidget(info_card)

        # Release notes
        notes_hdr = QLabel(tr(lang, "update_notes"))
        notes_hdr.setObjectName("MetaKey")
        root.addWidget(notes_hdr)

        self.notes_box = QTextEdit()
        self.notes_box.setObjectName("ReleaseNotes")
        self.notes_box.setReadOnly(True)
        self.notes_box.setFixedHeight(88)
        self.notes_box.setPlainText(
            release.notes
            or f"CADFlow {release.display_label} — stability and CAD export improvements."
        )
        root.addWidget(self.notes_box)

        # Data safety strip
        safe_strip = QFrame()
        safe_strip.setObjectName("SafeStrip")
        s_lay = QHBoxLayout(safe_strip)
        s_lay.setContentsMargins(12, 8, 12, 8)
        s_lbl = QLabel(f"✓  {tr(lang, 'update_data_safe')}")
        s_lbl.setObjectName("SafeLabel")
        s_lbl.setWordWrap(True)
        s_lay.addWidget(s_lbl)
        root.addWidget(safe_strip)

        if not is_frozen_exe():
            dev_lbl = QLabel(tr(lang, "update_dev_note"))
            dev_lbl.setObjectName("UpdateSubtitle")
            dev_lbl.setWordWrap(True)
            root.addWidget(dev_lbl)

        # Download progress section
        self.progress_wrap = QWidget()
        p_lay = QVBoxLayout(self.progress_wrap)
        p_lay.setContentsMargins(0, 2, 0, 2)
        p_lay.setSpacing(6)
        self.progress_lbl = QLabel("")
        self.progress_lbl.setObjectName("ProgressLabel")
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("UpdateProgress")
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        p_lay.addWidget(self.progress_lbl)
        p_lay.addWidget(self.progress_bar)
        self.progress_wrap.setVisible(False)
        root.addWidget(self.progress_wrap)

        # Error banner
        self.error_lbl = QLabel("")
        self.error_lbl.setObjectName("ErrorBanner")
        self.error_lbl.setWordWrap(True)
        self.error_lbl.setVisible(False)
        root.addWidget(self.error_lbl)

        # Footer buttons
        footer = QHBoxLayout()
        footer.setSpacing(8)

        self.btn_github = QPushButton(tr(lang, "update_open_github"))
        self.btn_github.setFixedHeight(34)
        self.btn_github.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_github.clicked.connect(self._open_release_page)
        footer.addWidget(self.btn_github)

        footer.addStretch()

        self.btn_later = QPushButton(tr(lang, "update_later"))
        self.btn_later.setFixedHeight(34)
        self.btn_later.setMinimumWidth(82)
        self.btn_later.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_later.clicked.connect(self._on_later_or_cancel)
        footer.addWidget(self.btn_later)

        self.btn_install = QPushButton(tr(lang, "update_install").replace("&", "&&"))
        self.btn_install.setObjectName("primaryBtn")
        self.btn_install.setFixedHeight(34)
        self.btn_install.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_install.clicked.connect(self._on_install_clicked)
        footer.addWidget(self.btn_install)
        root.addLayout(footer)

        self._connect_updater_signals()

    def _connect_updater_signals(self) -> None:
        if self._signals_connected:
            return
        self.updater.download_progress.connect(self._on_download_progress)
        self.updater.download_ready.connect(self._on_download_ready)
        self.updater.download_failed.connect(self._on_download_failed)
        self._signals_connected = True

    def _disconnect_updater_signals(self) -> None:
        if not self._signals_connected:
            return
        for sig, slot in (
            (self.updater.download_progress, self._on_download_progress),
            (self.updater.download_ready, self._on_download_ready),
            (self.updater.download_failed, self._on_download_failed),
        ):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._signals_connected = False

    def _open_release_page(self) -> None:
        QDesktopServices.openUrl(QUrl(self.release.release_page_url))

    def _on_install_clicked(self) -> None:
        if not is_frozen_exe():
            self._open_release_page()
            return
        self.start_download()

    def start_download(self, dest_dir: Optional[Path] = None) -> None:
        self._downloading = True
        self.error_lbl.setVisible(False)
        self.progress_wrap.setVisible(True)
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_lbl.setText(
            tr(
                self._lang,
                "update_downloading",
                pct=0,
                rec="0 KB",
                tot=_format_bytes(self.release.size_bytes),
            )
        )
        self.btn_install.setEnabled(False)
        self.btn_later.setText(tr(self._lang, "update_cancel"))
        self.adjustSize()
        self.updater.download_update_async(self.release, dest_dir=dest_dir)

    def _on_later_or_cancel(self) -> None:
        if self._downloading:
            self.updater.cancel_download()
            self._downloading = False
            self.btn_install.setEnabled(True)
            self.btn_later.setText(tr(self._lang, "update_later"))
            self.progress_wrap.setVisible(False)
            self.adjustSize()
            return
        self.reject()

    def _on_download_progress(self, received: int, total: int) -> None:
        if not self._downloading:
            return
        if total > 0:
            ratio = min(1.0, max(0.0, received / float(total)))
            pct = int(round(ratio * 100))
            self.progress_bar.setValue(int(round(ratio * 1000)))
            if received >= total:
                self.progress_lbl.setText(tr(self._lang, "update_verifying"))
            else:
                self.progress_lbl.setText(
                    tr(
                        self._lang,
                        "update_downloading",
                        pct=pct,
                        rec=_format_bytes(received),
                        tot=_format_bytes(total),
                    )
                )
        else:
            self.progress_bar.setRange(0, 0)
            self.progress_lbl.setText(
                tr(
                    self._lang,
                    "update_downloading",
                    pct=0,
                    rec=_format_bytes(received),
                    tot="...",
                )
            )

    def _on_download_ready(self, staged_path: str, _info: object) -> None:
        self._downloading = False
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(1000)
        self.progress_lbl.setText(tr(self._lang, "update_restarting"))
        self.btn_later.setEnabled(False)
        if self._on_apply_callback is not None:
            self._on_apply_callback(staged_path)
        self.accept()

    def _on_download_failed(self, error_msg: str) -> None:
        self._downloading = False
        self.btn_install.setEnabled(True)
        self.btn_later.setText(tr(self._lang, "update_later"))
        self.progress_wrap.setVisible(False)
        if "cancelled" not in error_msg.lower():
            self.error_lbl.setText(error_msg)
            self.error_lbl.setVisible(True)
        self.adjustSize()

    def done(self, result: int) -> None:
        if self._downloading:
            self.updater.cancel_download()
            self._downloading = False
        self._disconnect_updater_signals()
        super().done(result)
