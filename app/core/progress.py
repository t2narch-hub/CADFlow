"""Lightweight progress callback types, cancellation exception, and real-time ETA estimator."""

from __future__ import annotations

import time
from typing import Callable, Optional

SubProgressCallback = Callable[[float, str], None]
CancelCheck = Callable[[], bool]


class TaskCancelledError(Exception):
    """Raised when a user cancels an in-flight background task."""


def format_duration(seconds: float) -> str:
    """Format duration in seconds into concise human-readable text (e.g. '4s', '1m 18s')."""
    if seconds < 0.8:
        return "<1s"
    total = int(round(seconds))
    if total < 60:
        return f"{total}s"
    mins, secs = divmod(total, 60)
    if mins < 60:
        return f"{mins}m {secs:02d}s"
    hrs, mins = divmod(mins, 60)
    return f"{hrs}h {mins:02d}m"


class EtaEstimator:
    """Smoothed real-time ETA estimator based on monotonic wall-clock progress rate."""

    def __init__(self) -> None:
        self._start_t: float = time.monotonic()
        self._last_t: float = self._start_t
        self._last_frac: float = 0.0
        self._ema_rate: Optional[float] = None  # fraction per second

    def reset(self) -> None:
        self._start_t = time.monotonic()
        self._last_t = self._start_t
        self._last_frac = 0.0
        self._ema_rate = None

    @property
    def elapsed_sec(self) -> float:
        return max(0.0, time.monotonic() - self._start_t)

    def update(self, fraction: float) -> Optional[float]:
        """Update with current progress in [0.0, 1.0] and return estimated remaining seconds."""
        frac = max(0.0, min(1.0, float(fraction)))
        now = time.monotonic()
        elapsed = max(now - self._start_t, 1e-4)

        if frac >= 0.999:
            self._last_frac = 1.0
            self._last_t = now
            return 0.0

        dt = now - self._last_t
        df = frac - self._last_frac
        if df > 0.002 and dt > 0.02:
            inst_rate = df / dt
            avg_rate = frac / elapsed
            blended = 0.45 * inst_rate + 0.55 * avg_rate
            if self._ema_rate is None:
                self._ema_rate = blended
            else:
                self._ema_rate = 0.35 * blended + 0.65 * self._ema_rate
            self._last_frac = frac
            self._last_t = now
        elif frac >= 0.02 and self._ema_rate is None:
            self._ema_rate = frac / elapsed
            self._last_frac = frac
            self._last_t = now

        return self.estimate_remaining(frac)

    def estimate_remaining(self, fraction: Optional[float] = None) -> Optional[float]:
        """Estimate remaining seconds without forcing a rate sample (safe for timer ticks)."""
        frac = self._last_frac if fraction is None else max(0.0, min(1.0, float(fraction)))
        if frac >= 0.999:
            return 0.0
        elapsed = self.elapsed_sec
        if frac < 0.025 or elapsed < 0.12:
            return None
        rate = self._ema_rate if (self._ema_rate and self._ema_rate > 1e-6) else (frac / elapsed)
        if rate <= 1e-6:
            return None
        remaining = (1.0 - frac) / rate
        return max(0.0, min(remaining, 36000.0))
