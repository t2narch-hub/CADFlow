"""Domain models and configuration dataclasses for CADFlow."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

PT_TO_MM: float = 25.4 / 72.0

STANDARD_SCALES: List[float] = [
    1.0, 10.0, 20.0, 25.0, 50.0, 75.0, 100.0, 150.0, 200.0, 250.0, 500.0, 1000.0
]

# Standard ISO A-series paper sizes in mm (landscape width x height)
ISO_PAPER_SIZES: List[Tuple[str, float, float]] = [
    ("A0", 1189.0, 841.0),
    ("A1", 841.0, 594.0),
    ("A2", 594.0, 420.0),
    ("A3", 420.0, 297.0),
    ("A4", 297.0, 210.0),
]


def detect_paper_size_name(width_mm: float, height_mm: float, tol_mm: float = 8.0) -> str:
    """Return ISO A-series name (e.g. 'A1', 'A3') or 'Custom'."""
    long_side = max(width_mm, height_mm)
    short_side = min(width_mm, height_mm)
    for name, ref_long, ref_short in ISO_PAPER_SIZES:
        if abs(long_side - ref_long) <= tol_mm and abs(short_side - ref_short) <= tol_mm:
            return name
    return "Custom"


def quantize_rgb(rgb: Tuple[float, float, float], step: int = 8) -> Tuple[int, int, int]:
    """Quantize normalized (0..1) RGB floats into stable 0..255 buckets for color grouping."""
    out = []
    for ch in rgb:
        v = max(0, min(255, int(round(ch * 255.0))))
        if v >= 250:
            q = 255
        elif v <= 5:
            q = 0
        else:
            q = max(0, min(255, int(round(v / step) * step)))
        out.append(q)
    return (out[0], out[1], out[2])


def rgb_to_hex(rgb_255: Tuple[int, int, int]) -> str:
    return f"#{rgb_255[0]:02x}{rgb_255[1]:02x}{rgb_255[2]:02x}"


def is_white_rgb(rgb_255: Tuple[int, int, int], threshold: int = 248) -> bool:
    return rgb_255[0] >= threshold and rgb_255[1] >= threshold and rgb_255[2] >= threshold


@dataclass
class SolidFillItem:
    """Represents one detected solid-fill vector drawing on a PDF page."""

    rect_pt: Tuple[float, float, float, float]  # (x0, y0, x1, y1) in upright display pt
    area_mm2: float
    min_dim_mm: float
    rgb_255: Tuple[int, int, int]
    color_hex: str
    opacity: float = 1.0
    has_stroke: bool = False
    is_white: bool = False
    is_semi_transparent: bool = False
    layer_name: Optional[str] = None
    points_pt: List[Tuple[float, float]] = field(default_factory=list)


@dataclass
class SolidColorGroup:
    """Aggregated solid-fill color bucket shown in the UI color checklist."""

    color_hex: str
    rgb_255: Tuple[int, int, int]
    count: int = 0
    total_area_mm2: float = 0.0
    area_pct: float = 0.0
    is_white: bool = False
    has_semi_transparent: bool = False
    remove_enabled: bool = True  # False by default for white wipeout


@dataclass
class HatchSettings:
    """User-configurable rules for smart solid hatch removal."""

    enabled: bool = True
    min_area_mm2: float = 2.5
    min_dimension_mm: float = 0.75
    keep_outlines: bool = True
    remove_shading: bool = True
    remove_semi_transparent: bool = True
    remove_raster_images: bool = False
    skip_white_in_dxf: bool = True
    # Color hexes that are UNCHECKED by the user (kept intact in Clean PDF & DXF)
    kept_color_hexes: Set[str] = field(default_factory=lambda: {"#ffffff"})

    def clone(self) -> "HatchSettings":
        return HatchSettings(
            enabled=self.enabled,
            min_area_mm2=self.min_area_mm2,
            min_dimension_mm=self.min_dimension_mm,
            keep_outlines=self.keep_outlines,
            remove_shading=self.remove_shading,
            remove_semi_transparent=self.remove_semi_transparent,
            remove_raster_images=self.remove_raster_images,
            skip_white_in_dxf=self.skip_white_in_dxf,
            kept_color_hexes=set(self.kept_color_hexes),
        )

    def should_remove_fill(
        self,
        area_mm2: float,
        min_dim_mm: float,
        color_hex: str,
        is_white: bool,
        is_semi_transparent: bool,
        for_dxf: bool = False,
    ) -> bool:
        """Decide whether a filled path should be stripped as solid hatch."""
        if not self.enabled:
            return False
        if for_dxf and is_white and self.skip_white_in_dxf:
            return True
        if color_hex in self.kept_color_hexes:
            return False
        if is_semi_transparent and not self.remove_semi_transparent:
            return False
        # Small-detail guard: protects dimension arrowheads, dots, elevation ticks, outlined glyphs
        if self.min_area_mm2 > 0.0:
            if area_mm2 < self.min_area_mm2:
                return False
            # Also guard extremely thin filled glyph stems / hairline arrows unless large area
            if min_dim_mm < self.min_dimension_mm and area_mm2 < (self.min_area_mm2 * 2.5):
                return False
        return True


@dataclass
class ScaleSettings:
    """1:1 Metric scaling configuration for a PDF page."""

    scale_denominator: float = 100.0  # e.g., 100.0 means 1:100
    unit: str = "mm"  # "mm" or "m"
    calibrated_by_2pt: bool = False
    # Direct exact float64 multiplier (real_mm / dist_pt) set by Pick 2 Points / Grid Exact
    # to eliminate 4-decimal rounding & PT_TO_MM roundtrip drift (e.g. 8999.999 -> exact 9000.000).
    exact_pt_to_mm: Optional[float] = None

    def pdf_pt_to_cad_units(self) -> float:
        """Return multiplier converting 1 PDF point -> 1:1 CAD drawing units."""
        mm_factor = (
            self.exact_pt_to_mm
            if self.exact_pt_to_mm is not None and self.exact_pt_to_mm > 0.0
            else PT_TO_MM * self.scale_denominator
        )
        return mm_factor / 1000.0 if self.unit == "m" else mm_factor

    def paper_mm_to_cad_units(self, paper_mm: float) -> float:
        if self.exact_pt_to_mm is not None and self.exact_pt_to_mm > 0.0:
            real_mm = (paper_mm / PT_TO_MM) * self.exact_pt_to_mm
        else:
            real_mm = paper_mm * self.scale_denominator
        return real_mm / 1000.0 if self.unit == "m" else real_mm

    def clone(self) -> "ScaleSettings":
        return ScaleSettings(
            scale_denominator=self.scale_denominator,
            unit=self.unit,
            calibrated_by_2pt=self.calibrated_by_2pt,
            exact_pt_to_mm=self.exact_pt_to_mm,
        )


@dataclass
class ExportOptions:
    """Output format, layer mapping, and destination settings."""

    export_clean_pdf: bool = True
    export_dxf: bool = True
    dxf_layer_mode: str = "ocg"  # "ocg" | "color" | "single"
    dxf_multi_page_mode: str = "split"  # "split" | "combined"
    dxf_black_to_aci7: bool = True
    dxf_combined_gap_ratio: float = 0.12
    output_dir: Optional[str] = None  # None = same folder as source PDF


@dataclass
class PageConfig:
    """Per-page metadata, analysis stats, and independent hatch/scale settings."""

    pdf_path: str
    page_index: int  # 0-based
    width_pt: float
    height_pt: float
    rotation: int = 0
    sheet_name: str = "Custom"
    selected: bool = True
    is_scan: bool = False
    vector_count: int = 0
    image_count: int = 0
    text_count: int = 0
    solid_fills: List[SolidFillItem] = field(default_factory=list)
    color_groups: List[SolidColorGroup] = field(default_factory=list)
    scale: ScaleSettings = field(default_factory=ScaleSettings)
    hatch: HatchSettings = field(default_factory=HatchSettings)

    @property
    def page_id(self) -> str:
        return f"{Path(self.pdf_path).resolve()}::p{self.page_index}"

    @property
    def width_mm(self) -> float:
        return self.width_pt * PT_TO_MM

    @property
    def height_mm(self) -> float:
        return self.height_pt * PT_TO_MM

    @property
    def short_tab_title(self) -> str:
        stem = Path(self.pdf_path).stem
        if len(stem) > 16:
            stem = stem[:14] + "…"
        return f"{stem} · P{self.page_index + 1}"


@dataclass
class ExportPageReport:
    """Result summary for one processed page or document."""

    source_pdf: str
    clean_pdf_path: Optional[str] = None
    dxf_paths: List[str] = field(default_factory=list)
    hatches_removed: int = 0
    raster_images_removed: int = 0
    scan_pages_skipped: List[int] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    error: Optional[str] = None
