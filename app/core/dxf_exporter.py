"""1:1 Metric AutoCAD (.DXF R2018) exporter from construction vector PDFs.

Features:
  - True 1:1 metric scaling (mm -> $INSUNITS=4, m -> $INSUNITS=6)
  - Upright coordinate transform handling /Rotate (0/90/180/270) with bottom-left origin (0, 0)
  - Solid hatch filtering matching HatchSettings (keeps wall outlines B->S, protects dim arrowheads, skips white wipeouts)
  - Layer modes: Auto PDF OCG layers, Group by Color, or Single Layer
  - Joins consecutive connected segments into LWPOLYLINE, fits 4-Bezier circles into CIRCLE, curves into SPLINE
  - Preserves TrueColor + ACI (mapping pure black to ACI 7 for AutoCAD dark Model Space), linetypes, lineweights
  - Preserves TrueType PDF text as editable UTF-8 MTEXT (supports Vietnamese diacritics)
  - Supports both 1 DXF / page and Combined multi-page DXF side-by-side
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import ezdxf
from ezdxf import colors as dxf_colors
import pymupdf as fitz

from app.core.geometry_utils import (
    Point2D,
    compute_subpaths_metrics_mm,
    join_segments_into_polylines,
    sample_cubic_bezier,
    try_fit_circle_from_beziers,
)
from app.core.pdf_analyzer import _extract_subpaths_from_drawing, _normalize_fill_color
from app.core.progress import CancelCheck, SubProgressCallback, TaskCancelledError
from app.models import (
    PT_TO_MM,
    ExportOptions,
    HatchSettings,
    PageConfig,
    is_white_rgb,
    quantize_rgb,
    rgb_to_hex,
)

# Legal AutoCAD DXF lineweights in 1/100 mm
VALID_DXF_LINEWEIGHTS: Tuple[int, ...] = (
    0, 5, 9, 13, 15, 18, 20, 25, 30, 35, 40, 50, 53, 60, 70, 80, 90, 100, 106, 120, 140, 158, 200, 211
)

_ILLEGAL_LAYER_CHARS = re.compile(r'[<>/\\\":;?*|=`,]')
_DASH_NUM_RE = re.compile(r"[-+]?\d*\.?\d+")


def _sanitize_layer_name(name: Optional[str], fallback: str = "PDF_GEOMETRY") -> str:
    if not name or not name.strip():
        return fallback
    cleaned = _ILLEGAL_LAYER_CHARS.sub("_", name.strip())
    cleaned = cleaned.replace("\n", "_").replace("\r", "_")[:200]
    return cleaned or fallback


def _map_lineweight_pt(width_pt: Optional[float]) -> int:
    """Convert PDF stroke width in points to nearest legal DXF lineweight (1/100 mm)."""
    if width_pt is None or width_pt <= 0:
        return 13  # 0.13 mm clean CAD default
    lw_hundredths = width_pt * PT_TO_MM * 100.0
    return min(VALID_DXF_LINEWEIGHTS, key=lambda v: abs(v - lw_hundredths))


def _rgb_to_nearest_aci(r: int, g: int, b: int) -> int:
    """Find nearest standard AutoCAD Color Index (1..255) for an RGB triplet."""
    best_aci = 7
    best_dist = 1 << 30
    palette = dxf_colors.DXF_DEFAULT_COLORS
    for aci in range(1, min(256, len(palette))):
        packed = palette[aci]
        pr = (packed >> 16) & 0xFF
        pg = (packed >> 8) & 0xFF
        pb = packed & 0xFF
        d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
        if d < best_dist:
            best_dist = d
            best_aci = aci
    return best_aci


def _resolve_dxf_color(
    rgb_f: Tuple[float, float, float], black_to_aci7: bool
) -> Tuple[int, Optional[int]]:
    """Return (aci_color, true_color_int_or_None)."""
    r = max(0, min(255, int(round(rgb_f[0] * 255.0))))
    g = max(0, min(255, int(round(rgb_f[1] * 255.0))))
    b = max(0, min(255, int(round(rgb_f[2] * 255.0))))
    if black_to_aci7 and r < 15 and g < 15 and b < 15:
        return (7, None)  # ACI 7: white on dark Model Space, black when plotted
    if r > 245 and g > 245 and b > 245:
        return (7, None)
    tc = dxf_colors.rgb2int((r, g, b))
    aci = _rgb_to_nearest_aci(r, g, b)
    return (aci, tc)


def _ensure_layer(doc: ezdxf.document.Drawing, layer_name: str, aci: int = 7) -> str:
    safe = _sanitize_layer_name(layer_name)
    if safe not in doc.layers:
        doc.layers.add(safe, color=aci)
    return safe


def _parse_dash_pattern(dashes_str: Optional[str]) -> Optional[List[float]]:
    """Parse PyMuPDF dashes string like '[ 6 3 ] 0' into positive float lengths in pt."""
    if not dashes_str:
        return None
    s = dashes_str.strip()
    if not s or s.startswith("[]"):
        return None
    bracket_end = s.find("]")
    inside = s[1:bracket_end] if (s.startswith("[") and bracket_end > 0) else s
    nums = [float(x) for x in _DASH_NUM_RE.findall(inside)]
    nums = [x for x in nums if x > 1e-4]
    if not nums:
        return None
    if len(nums) == 1:
        nums = [nums[0], nums[0]]
    return nums


def _ensure_linetype(
    doc: ezdxf.document.Drawing,
    dash_pt: Optional[List[float]],
    pt_to_cad: float,
    ltype_cache: Dict[Tuple[float, ...], str],
) -> str:
    """Create or reuse a CAD linetype matching the PDF dash pattern scaled to 1:1."""
    if not dash_pt:
        return "CONTINUOUS"

    # Quantize pattern to avoid creating hundreds of near-identical linetypes
    scaled = [round(v * pt_to_cad, 2) for v in dash_pt]
    if len(scaled) % 2 == 1:
        scaled = scaled + scaled
    key = tuple(scaled)
    if key in ltype_cache:
        return ltype_cache[key]

    name = f"PDF_DASH_{len(ltype_cache) + 1}"
    # DXF pattern format: [total_len, +dash, -gap, +dash, -gap, ...]
    dxf_pattern = [sum(scaled)]
    for idx, val in enumerate(scaled):
        dxf_pattern.append(val if idx % 2 == 0 else -val)
    if name not in doc.linetypes:
        try:
            doc.linetypes.add(name, pattern=dxf_pattern, description="PDF dash pattern")
        except Exception:
            return "DASHED" if "DASHED" in doc.linetypes else "CONTINUOUS"
    ltype_cache[key] = name
    return name


def _choose_layer_name(
    raw_layer: Optional[str],
    rgb_255: Tuple[int, int, int],
    layer_mode: str,
    is_text: bool = False,
) -> str:
    if layer_mode == "single":
        return "PDF_TEXT" if is_text else "PDF_GEOMETRY"
    if layer_mode == "color":
        if rgb_255[0] < 15 and rgb_255[1] < 15 and rgb_255[2] < 15:
            return "COLOR_BLACK"
        return f"COLOR_{rgb_255[0]:02X}{rgb_255[1]:02X}{rgb_255[2]:02X}"
    # Default: "ocg" (Auto PDF OCG layers -> fallback to PDF_TEXT / PDF_GEOMETRY)
    if raw_layer and raw_layer.strip():
        return _sanitize_layer_name(raw_layer)
    return "PDF_TEXT" if is_text else "PDF_GEOMETRY"


# ---------------------------------------------------------------------------
# TrueType Font Mapping & Exact Per-Span Width Calibration (AutoCAD R2018)
# ---------------------------------------------------------------------------

_SUBSET_PREFIX_RE = re.compile(r"^[A-Z]{6}\+")

# Exact Arial Regular glyph advance widths in EM units (unitsPerEm = 2048).
# Used to calibrate MTEXT inline \W<factor>; against the PDF span's true bbox
# so text never overflows table cells or collides with adjacent spans in AutoCAD.
_ARIAL_ADV_EM: Dict[str, float] = {
    " ": 0.278, "!": 0.278, '"': 0.355, "#": 0.556, "$": 0.556, "%": 0.889,
    "&": 0.667, "'": 0.191, "(": 0.333, ")": 0.333, "*": 0.389, "+": 0.584,
    ",": 0.278, "-": 0.333, ".": 0.278, "/": 0.278,
    "0": 0.556, "1": 0.556, "2": 0.556, "3": 0.556, "4": 0.556,
    "5": 0.556, "6": 0.556, "7": 0.556, "8": 0.556, "9": 0.556,
    ":": 0.278, ";": 0.278, "<": 0.584, "=": 0.584, ">": 0.584, "?": 0.556, "@": 1.015,
    "A": 0.667, "B": 0.667, "C": 0.722, "D": 0.722, "E": 0.667, "F": 0.611,
    "G": 0.778, "H": 0.722, "I": 0.278, "J": 0.500, "K": 0.667, "L": 0.556,
    "M": 0.833, "N": 0.722, "O": 0.778, "P": 0.667, "Q": 0.778, "R": 0.722,
    "S": 0.667, "T": 0.611, "U": 0.722, "V": 0.667, "W": 0.944, "X": 0.667,
    "Y": 0.667, "Z": 0.611,
    "[": 0.278, "\\": 0.278, "]": 0.278, "^": 0.469, "_": 0.556, "`": 0.333,
    "a": 0.556, "b": 0.556, "c": 0.500, "d": 0.556, "e": 0.556, "f": 0.278,
    "g": 0.556, "h": 0.556, "i": 0.222, "j": 0.222, "k": 0.500, "l": 0.222,
    "m": 0.833, "n": 0.556, "o": 0.556, "p": 0.556, "q": 0.556, "r": 0.333,
    "s": 0.500, "t": 0.278, "u": 0.556, "v": 0.500, "w": 0.722, "x": 0.500,
    "y": 0.500, "z": 0.500,
    "{": 0.334, "|": 0.260, "}": 0.334, "~": 0.584,
    # Common CAD / Vietnamese symbols
    "Đ": 0.722, "đ": 0.556, "Ø": 0.778, "ø": 0.611, "°": 0.400, "±": 0.549,
    "²": 0.333, "³": 0.333, "×": 0.584, "÷": 0.549, "–": 0.556, "—": 1.000,
    "•": 0.350, "©": 0.737, "®": 0.737, "™": 1.000, "µ": 0.576, "Ω": 0.750,
}


@dataclass(frozen=True)
class _TtfFontSpec:
    style_name: str
    ttf_file: str
    family: str
    bold: bool
    italic: bool
    cap_ratio: float
    width_scale: float
    is_mono: bool = False
    is_condensed_hint: bool = False


_CONDENSED_KEYWORDS = (
    "narrow", "cond", "cnbt", "cn-", "-cn", "compress", "compact",
    "isocp", "isoct", "simplex", "romans", "romand", "din", "barlow",
)


def _resolve_ttf_font_spec(raw_font: Optional[str], flags: int = 0) -> _TtfFontSpec:
    """Map any PDF font name + PyMuPDF flags to a guaranteed Windows core TrueType font.

    Every returned TTF ships pre-installed on all Windows 10/11 systems and has
    complete Unicode / Vietnamese glyph coverage, preventing AutoCAD FONTALT
    fallback to blocky SHX fonts (txt.shx / simplex.shx).
    """
    cleaned = _SUBSET_PREFIX_RE.sub("", (raw_font or "").strip())
    low = cleaned.lower()

    is_bold = bool(flags & 16) or any(
        tok in low for tok in ("bold", "heavy", "black", "demi", "semibold", "-bd", "_bd", "medi")
    )
    is_italic = bool(flags & 2) or any(
        tok in low for tok in ("italic", "oblique", "slant", "-it", "_it", "boldit", "-bi")
    )
    is_condensed = any(tok in low for tok in _CONDENSED_KEYWORDS) or bool(
        re.search(r"(^|[^a-z])cn([^a-z]|$)", low)
    )

    # Monospace -> Consolas (core Windows TTF)
    if bool(flags & 8) or any(
        tok in low for tok in ("consola", "courier", "mono", "lucida console", "menlo", "inconsolata")
    ):
        if is_bold and is_italic:
            return _TtfFontSpec("CADFLOW_CONSOLAS_BI", "consolaz.ttf", "Consolas", True, True, 0.638, 0.55, is_mono=True)
        if is_bold:
            return _TtfFontSpec("CADFLOW_CONSOLAS_B", "consolab.ttf", "Consolas", True, False, 0.638, 0.55, is_mono=True)
        if is_italic:
            return _TtfFontSpec("CADFLOW_CONSOLAS_I", "consolai.ttf", "Consolas", False, True, 0.638, 0.55, is_mono=True)
        return _TtfFontSpec("CADFLOW_CONSOLAS", "consola.ttf", "Consolas", False, False, 0.638, 0.55, is_mono=True)

    # Serif -> Times New Roman (core Windows TTF)
    if (
        any(tok in low for tok in ("times", "georgia", "cambria", "garamond", "palatino", "serif"))
        and "sans" not in low
    ) or (bool(flags & 4) and not any(tok in low for tok in ("arial", "helv", "calibri", "tahoma", "verdana", "segoe", "swiss", "swis", "sans"))):
        if is_bold and is_italic:
            return _TtfFontSpec("CADFLOW_TIMES_BI", "timesbi.ttf", "Times New Roman", True, True, 0.662, 0.94)
        if is_bold:
            return _TtfFontSpec("CADFLOW_TIMES_B", "timesbd.ttf", "Times New Roman", True, False, 0.662, 0.96)
        if is_italic:
            return _TtfFontSpec("CADFLOW_TIMES_I", "timesi.ttf", "Times New Roman", False, True, 0.662, 0.90)
        return _TtfFontSpec("CADFLOW_TIMES", "times.ttf", "Times New Roman", False, False, 0.662, 0.92)

    # Named core Windows sans-serif fonts
    if "calibri" in low:
        if is_bold and is_italic:
            return _TtfFontSpec("CADFLOW_CALIBRI_BI", "calibriz.ttf", "Calibri", True, True, 0.632, 0.94, is_condensed_hint=is_condensed)
        if is_bold:
            return _TtfFontSpec("CADFLOW_CALIBRI_B", "calibrib.ttf", "Calibri", True, False, 0.632, 0.94, is_condensed_hint=is_condensed)
        if is_italic:
            return _TtfFontSpec("CADFLOW_CALIBRI_I", "calibrii.ttf", "Calibri", False, True, 0.632, 0.90, is_condensed_hint=is_condensed)
        return _TtfFontSpec("CADFLOW_CALIBRI", "calibri.ttf", "Calibri", False, False, 0.632, 0.90, is_condensed_hint=is_condensed)

    if "tahoma" in low:
        if is_bold and is_italic:
            return _TtfFontSpec("CADFLOW_TAHOMA_BI", "tahomabd.ttf", "Tahoma", True, True, 0.727, 1.06, is_condensed_hint=is_condensed)
        if is_bold:
            return _TtfFontSpec("CADFLOW_TAHOMA_B", "tahomabd.ttf", "Tahoma", True, False, 0.727, 1.06, is_condensed_hint=is_condensed)
        if is_italic:
            return _TtfFontSpec("CADFLOW_TAHOMA_I", "tahoma.ttf", "Tahoma", False, True, 0.727, 1.00, is_condensed_hint=is_condensed)
        return _TtfFontSpec("CADFLOW_TAHOMA", "tahoma.ttf", "Tahoma", False, False, 0.727, 1.00, is_condensed_hint=is_condensed)

    if "verdana" in low:
        if is_bold and is_italic:
            return _TtfFontSpec("CADFLOW_VERDANA_BI", "verdanaz.ttf", "Verdana", True, True, 0.727, 1.18, is_condensed_hint=is_condensed)
        if is_bold:
            return _TtfFontSpec("CADFLOW_VERDANA_B", "verdanab.ttf", "Verdana", True, False, 0.727, 1.18, is_condensed_hint=is_condensed)
        if is_italic:
            return _TtfFontSpec("CADFLOW_VERDANA_I", "verdanai.ttf", "Verdana", False, True, 0.727, 1.12, is_condensed_hint=is_condensed)
        return _TtfFontSpec("CADFLOW_VERDANA", "verdana.ttf", "Verdana", False, False, 0.727, 1.12, is_condensed_hint=is_condensed)

    if "segoe" in low:
        if is_bold and is_italic:
            return _TtfFontSpec("CADFLOW_SEGOEUI_BI", "segoeuiz.ttf", "Segoe UI", True, True, 0.700, 0.98, is_condensed_hint=is_condensed)
        if is_bold:
            return _TtfFontSpec("CADFLOW_SEGOEUI_B", "segoeuib.ttf", "Segoe UI", True, False, 0.700, 0.98, is_condensed_hint=is_condensed)
        if is_italic:
            return _TtfFontSpec("CADFLOW_SEGOEUI_I", "segoeuii.ttf", "Segoe UI", False, True, 0.700, 0.94, is_condensed_hint=is_condensed)
        return _TtfFontSpec("CADFLOW_SEGOEUI", "segoeui.ttf", "Segoe UI", False, False, 0.700, 0.94, is_condensed_hint=is_condensed)

    # Default / Arial / Helvetica / Condensed CAD fonts -> Arial (100% guaranteed on Windows)
    # Condensed fonts preserve their exact width via per-span \W<factor>; calibration.
    if is_bold and is_italic:
        return _TtfFontSpec("CADFLOW_ARIAL_BI", "arialbi.ttf", "Arial", True, True, 0.716, 1.045, is_condensed_hint=is_condensed)
    if is_bold:
        return _TtfFontSpec("CADFLOW_ARIAL_B", "arialbd.ttf", "Arial", True, False, 0.716, 1.045, is_condensed_hint=is_condensed)
    if is_italic:
        return _TtfFontSpec("CADFLOW_ARIAL_I", "ariali.ttf", "Arial", False, True, 0.716, 1.00, is_condensed_hint=is_condensed)
    return _TtfFontSpec("Standard", "arial.ttf", "Arial", False, False, 0.716, 1.00, is_condensed_hint=is_condensed)


def _ensure_text_style(
    doc: ezdxf.document.Drawing,
    spec: _TtfFontSpec,
    style_cache: Dict[str, str],
) -> str:
    """Create or reuse a DXF TrueType STYLE table entry with Windows extended font data."""
    name = spec.style_name
    if name in style_cache:
        return style_cache[name]
    if name in doc.styles:
        st = doc.styles.get(name)
    else:
        st = doc.styles.add(name, font=spec.ttf_file)
    st.dxf.font = spec.ttf_file
    st.dxf.width = 1.0
    st.set_extended_font_data(spec.family, italic=spec.italic, bold=spec.bold)
    style_cache[name] = name
    return name


def _escape_mtext(txt: str) -> str:
    """Escape AutoCAD MTEXT control characters so literal backslashes/braces render safely."""
    out = txt.replace("\u00a0", " ").replace("\t", "    ")
    out = out.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    out = out.replace("\r\n", "\\P").replace("\r", "\\P").replace("\n", "\\P")
    return out


def _char_adv_em(ch: str) -> float:
    """Return Arial-equivalent advance width in EM units for any Unicode character."""
    adv = _ARIAL_ADV_EM.get(ch)
    if adv is not None:
        return adv
    # Normalize accented Latin characters (e.g. Vietnamese Ắ, ệ, ư, ộ) to their base glyph
    decomp = unicodedata.normalize("NFD", ch)
    if decomp:
        base = decomp[0]
        base_adv = _ARIAL_ADV_EM.get(base)
        if base_adv is not None:
            return base_adv
    cp = ord(ch)
    if 0x3000 <= cp <= 0x9FFF or 0xAC00 <= cp <= 0xD7AF:
        return 1.000  # CJK full-width glyph
    return 0.556


def _compute_span_width_factor(
    txt: str,
    bbox: Optional[Sequence[float]],
    dir_vec: Tuple[float, float],
    size_pt: float,
    spec: _TtfFontSpec,
) -> float:
    """Compute MTEXT horizontal width factor (\\W<factor>;) matching the PDF span's bbox."""
    fallback = 0.82 if spec.is_condensed_hint else 1.0
    if not bbox or len(bbox) < 4 or size_pt <= 0.0:
        return fallback

    bw = max(float(bbox[2]) - float(bbox[0]), 0.0)
    bh = max(float(bbox[3]) - float(bbox[1]), 0.0)
    dx, dy = float(dir_vec[0]), float(dir_vec[1])
    norm = math.hypot(dx, dy) or 1.0
    ux = abs(dx) / norm
    uy = abs(dy) / norm

    if ux >= 0.96:
        actual_len_pt = bw
    elif uy >= 0.96:
        actual_len_pt = bh
    else:
        # Exact de-projection of rotated bounding box along text baseline
        actual_len_pt = max(ux * bw + uy * bh - 2.0 * ux * uy * (size_pt * 1.15), 0.0)

    if actual_len_pt <= 1e-3:
        return fallback

    if spec.is_mono:
        est_em = len(txt) * spec.width_scale
    else:
        est_em = sum(_char_adv_em(ch) for ch in txt) * spec.width_scale

    est_len_pt = est_em * size_pt
    if est_len_pt <= 1e-3:
        return fallback

    ratio = actual_len_pt / est_len_pt
    stripped_len = len(txt.strip())

    # Very short tokens (e.g. grid bubble "1", "A"): avoid noisy sidebearing stretch
    if stripped_len <= 2:
        if ratio < 0.90:
            return max(0.55, min(1.0, ratio))
        if ratio > 1.15:
            return min(1.10, ratio)
        return fallback if spec.is_condensed_hint else 1.0

    # Normal spans: preserve exact PDF width so columns/tables/adjacent spans never collide
    return max(0.50, min(1.10, ratio))


def _resolve_true_font_size_pt(
    span: dict, dir_vec: Tuple[float, float]
) -> float:
    """Recover true vertical EM font size (in PDF pt) for a text span.

    PyMuPDF computes ``span['size']`` as ``sqrt(|det(Tm)|) * font_size``, which
    underestimates height for horizontally condensed CAD text (e.g. AutoCAD
    Width Factor 0.75 -> ``sqrt(0.75) = 0.866``). For orthogonal text, dividing
    the perpendicular bbox dimension by ``ascender - descender`` recovers the
    exact vertical EM height.
    """
    raw_size = max(float(span.get("size", 8.0)), 1.0)
    bbox = span.get("bbox")
    if not bbox or len(bbox) < 4:
        return raw_size
    asc = span.get("ascender")
    desc = span.get("descender")
    if asc is None or desc is None:
        return raw_size
    em_span = float(asc) - float(desc)
    if not (0.5 <= em_span <= 2.0):
        return raw_size

    dx, dy = float(dir_vec[0]), float(dir_vec[1])
    norm = math.hypot(dx, dy) or 1.0
    ux = abs(dx) / norm
    uy = abs(dy) / norm

    if ux >= 0.96:
        perp_pt = max(float(bbox[3]) - float(bbox[1]), 0.0)
    elif uy >= 0.96:
        perp_pt = max(float(bbox[2]) - float(bbox[0]), 0.0)
    else:
        return raw_size

    if perp_pt <= 0.0:
        return raw_size
    derived = perp_pt / em_span
    if 0.5 * raw_size <= derived <= 1.8 * raw_size:
        return max(derived, 1.0)
    return raw_size


def _add_page_to_dxf(
    doc: ezdxf.document.Drawing,
    pdf_page: fitz.Page,
    page_cfg: PageConfig,
    options: ExportOptions,
    offset_x: float,
    ltype_cache: Dict[Tuple[float, ...], str],
    progress_cb: Optional[SubProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
) -> Tuple[int, int]:
    """Export one upright PDF page into `doc.modelspace()` at 1:1 scale.

    Returns (entities_added, hatches_skipped).
    """
    if cancel_check and cancel_check():
        raise TaskCancelledError()
    if progress_cb:
        progress_cb(0.02, "Reading PDF vector geometry")

    msp = doc.modelspace()
    pt_to_cad = page_cfg.scale.pdf_pt_to_cad_units()
    page_h_pt = float(pdf_page.rect.height)
    page_w_pt = float(pdf_page.rect.width)
    page_area_mm2 = max((page_w_pt * PT_TO_MM) * (page_h_pt * PT_TO_MM), 1.0)
    hatch_cfg: HatchSettings = page_cfg.hatch

    def to_cad(x_pt: float, y_pt: float) -> Point2D:
        return (offset_x + x_pt * pt_to_cad, (page_h_pt - y_pt) * pt_to_cad)

    entities_added = 0
    hatches_skipped = 0

    # Group straight line segments by style for LWPOLYLINE joining
    StyleKey = Tuple[str, int, Optional[int], str, int]
    seg_buckets: Dict[StyleKey, List[Tuple[Point2D, Point2D]]] = defaultdict(list)

    drawings = pdf_page.get_drawings()
    total_drawings = len(drawings)
    step_every = max(250, total_drawings // 24) if total_drawings > 0 else 250
    if progress_cb:
        progress_cb(0.08, f"Converting vectors (0/{total_drawings:,})")

    for idx_d, d in enumerate(drawings):
        if idx_d % step_every == 0:
            if cancel_check and cancel_check():
                raise TaskCancelledError()
            if progress_cb and total_drawings > 0:
                frac = 0.08 + 0.64 * (idx_d / float(total_drawings))
                progress_cb(frac, f"Converting vectors ({idx_d:,}/{total_drawings:,})")
        fill_raw = d.get("fill")
        stroke_raw = d.get("color")
        raw_layer = d.get("layer")

        # 1. Handle Solid Fill portion (if present)
        if fill_raw is not None:
            fill_rgb_f = _normalize_fill_color(fill_raw)
            fill_rgb_255 = quantize_rgb(fill_rgb_f)
            fill_hex = rgb_to_hex(fill_rgb_255)
            white_flag = is_white_rgb(fill_rgb_255)
            opacity = d.get("fill_opacity")
            opacity_f = 1.0 if opacity is None else float(opacity)
            semi_flag = opacity_f < 0.98

            subpaths_pt = _extract_subpaths_from_drawing(d)
            area_mm2, min_dim_mm, _ = compute_subpaths_metrics_mm(subpaths_pt, PT_TO_MM)
            is_page_bg = white_flag and area_mm2 >= page_area_mm2 * 0.92

            should_strip = is_page_bg or hatch_cfg.should_remove_fill(
                area_mm2=area_mm2,
                min_dim_mm=min_dim_mm,
                color_hex=fill_hex,
                is_white=white_flag,
                is_semi_transparent=semi_flag,
                for_dxf=True,
            )

            if should_strip:
                if not is_page_bg:
                    hatches_skipped += 1
                # If stroke also exists and keep_outlines=False, skip stroke too
                if stroke_raw is not None and not hatch_cfg.keep_outlines:
                    continue
            else:
                # Keep this fill (e.g., protected small dim arrowhead or unchecked color)
                if subpaths_pt:
                    aci, tc = _resolve_dxf_color(fill_rgb_f, options.dxf_black_to_aci7)
                    layer = _ensure_layer(
                        doc,
                        _choose_layer_name(raw_layer, fill_rgb_255, options.dxf_layer_mode),
                        aci=aci,
                    )
                    dxf_attribs = {"layer": layer, "color": aci}
                    if tc is not None:
                        dxf_attribs["true_color"] = tc
                    try:
                        hatch = msp.add_hatch(dxfattribs=dxf_attribs)
                        hatch.set_solid_fill(color=aci)
                        if tc is not None:
                            hatch.rgb = (
                                int(round(fill_rgb_f[0] * 255)),
                                int(round(fill_rgb_f[1] * 255)),
                                int(round(fill_rgb_f[2] * 255)),
                            )
                        added_path = False
                        for sp in subpaths_pt:
                            if len(sp) >= 3:
                                cad_pts = [to_cad(x, y) for x, y in sp]
                                hatch.paths.add_polyline_path(cad_pts, is_closed=True)
                                added_path = True
                        if added_path:
                            entities_added += 1
                        else:
                            msp.delete_entity(hatch)
                    except Exception:
                        pass

        # 2. Handle Stroke geometry (lines, rects, quads, cubic Beziers)
        if stroke_raw is None:
            continue

        stroke_rgb_f = _normalize_fill_color(stroke_raw)
        stroke_rgb_255 = quantize_rgb(stroke_rgb_f)
        aci, tc = _resolve_dxf_color(stroke_rgb_f, options.dxf_black_to_aci7)
        layer = _ensure_layer(
            doc,
            _choose_layer_name(raw_layer, stroke_rgb_255, options.dxf_layer_mode),
            aci=aci,
        )
        lw = _map_lineweight_pt(d.get("width"))
        dash_pt = _parse_dash_pattern(d.get("dashes"))
        ltype = _ensure_linetype(doc, dash_pt, pt_to_cad, ltype_cache)

        base_attribs = {
            "layer": layer,
            "color": aci,
            "linetype": ltype,
            "lineweight": lw,
        }
        if tc is not None:
            base_attribs["true_color"] = tc

        style_key: StyleKey = (layer, aci, tc, ltype, lw)

        items = d.get("items", [])
        # Collect consecutive cubic Beziers to detect true circles (4 connected curves)
        bezier_run: List[Tuple[Point2D, Point2D, Point2D, Point2D]] = []

        def flush_beziers() -> None:
            nonlocal entities_added
            if not bezier_run:
                return
            circle = try_fit_circle_from_beziers(bezier_run)
            if circle is not None:
                cx, cy, r = circle
                msp.add_circle((cx, cy), radius=r, dxfattribs=dict(base_attribs))
                entities_added += 1
            else:
                for p0, p1, p2, p3 in bezier_run:
                    try:
                        msp.add_open_spline(
                            control_points=[p0, p1, p2, p3],
                            degree=3,
                            dxfattribs=dict(base_attribs),
                        )
                        entities_added += 1
                    except Exception:
                        sampled = [p0] + sample_cubic_bezier(p0, p1, p2, p3, steps=8)
                        msp.add_lwpolyline(sampled, dxfattribs=dict(base_attribs))
                        entities_added += 1
            bezier_run.clear()

        for item in items:
            op = item[0]
            if op == "c":
                p0 = to_cad(item[1].x, item[1].y)
                p1 = to_cad(item[2].x, item[2].y)
                p2 = to_cad(item[3].x, item[3].y)
                p3 = to_cad(item[4].x, item[4].y)
                bezier_run.append((p0, p1, p2, p3))
                continue

            flush_beziers()

            if op == "l":
                a = to_cad(item[1].x, item[1].y)
                b = to_cad(item[2].x, item[2].y)
                seg_buckets[style_key].append((a, b))
            elif op == "re":
                r = item[1]
                pts = [
                    to_cad(r.x0, r.y0),
                    to_cad(r.x1, r.y0),
                    to_cad(r.x1, r.y1),
                    to_cad(r.x0, r.y1),
                ]
                msp.add_lwpolyline(pts, close=True, dxfattribs=dict(base_attribs))
                entities_added += 1
            elif op == "qu":
                q = item[1]
                pts = [
                    to_cad(q.ul.x, q.ul.y),
                    to_cad(q.ur.x, q.ur.y),
                    to_cad(q.lr.x, q.lr.y),
                    to_cad(q.ll.x, q.ll.y),
                ]
                msp.add_lwpolyline(pts, close=True, dxfattribs=dict(base_attribs))
                entities_added += 1

        flush_beziers()

    # Join connected segments per style bucket into clean LWPOLYLINE / LINE entities
    if cancel_check and cancel_check():
        raise TaskCancelledError()
    join_tol = max(0.05 * pt_to_cad, 1e-4)
    n_buckets = max(len(seg_buckets), 1)
    if progress_cb:
        progress_cb(0.74, "Joining LWPOLYLINE segments")
    for b_idx, ((layer, aci, tc, ltype, lw), segs) in enumerate(seg_buckets.items()):
        if cancel_check and cancel_check():
            raise TaskCancelledError()
        attribs = {
            "layer": layer,
            "color": aci,
            "linetype": ltype,
            "lineweight": lw,
        }
        if tc is not None:
            attribs["true_color"] = tc

        chains = join_segments_into_polylines(segs, tol=join_tol)
        for pts, is_closed in chains:
            if len(pts) == 2 and not is_closed:
                msp.add_line(pts[0], pts[1], dxfattribs=dict(attribs))
            else:
                msp.add_lwpolyline(pts, close=is_closed, dxfattribs=dict(attribs))
            entities_added += 1
        if progress_cb and (b_idx % max(1, n_buckets // 6) == 0):
            progress_cb(0.74 + 0.14 * ((b_idx + 1) / float(n_buckets)), "Joining LWPOLYLINE segments")

    # 3. Export editable TrueType PDF text as UTF-8 MTEXT
    if cancel_check and cancel_check():
        raise TaskCancelledError()
    if progress_cb:
        progress_cb(0.90, "Exporting UTF-8 MTEXT")
    text_style_cache: Dict[str, str] = {}
    text_dict = pdf_page.get_text("dict")
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            dx, dy = line.get("dir", (1.0, 0.0))
            # PDF y-axis is downward; CAD y-axis is upward -> negate dy
            angle_deg = math.degrees(math.atan2(-dy, dx))
            for span in line.get("spans", []):
                txt = span.get("text", "")
                if not txt or not txt.strip():
                    continue
                bbox = span.get("bbox")
                origin = span.get("origin")
                if not origin:
                    b = bbox or (0, 0, 0, 0)
                    origin = (b[0], b[3])
                ox, oy = to_cad(float(origin[0]), float(origin[1]))
                size_pt = _resolve_true_font_size_pt(span, (dx, dy))

                font_spec = _resolve_ttf_font_spec(
                    span.get("font"), int(span.get("flags", 0))
                )
                style_name = _ensure_text_style(doc, font_spec, text_style_cache)
                char_height = size_pt * pt_to_cad * font_spec.cap_ratio
                width_factor = _compute_span_width_factor(
                    txt, bbox, (dx, dy), size_pt, font_spec
                )

                escaped_txt = _escape_mtext(txt)
                if abs(width_factor - 1.0) >= 0.025:
                    mtext_payload = f"{{\\W{width_factor:.2f};{escaped_txt}}}"
                else:
                    mtext_payload = escaped_txt

                color_int = int(span.get("color", 0))
                tr_r = ((color_int >> 16) & 0xFF) / 255.0
                tr_g = ((color_int >> 8) & 0xFF) / 255.0
                tr_b = (color_int & 0xFF) / 255.0
                t_rgb_255 = quantize_rgb((tr_r, tr_g, tr_b))
                t_aci, t_tc = _resolve_dxf_color(
                    (tr_r, tr_g, tr_b), options.dxf_black_to_aci7
                )
                t_layer = _ensure_layer(
                    doc,
                    _choose_layer_name(None, t_rgb_255, options.dxf_layer_mode, is_text=True),
                    aci=t_aci,
                )
                t_attribs = {
                    "layer": t_layer,
                    "color": t_aci,
                    "style": style_name,
                    "char_height": char_height,
                    "rotation": angle_deg,
                    "attachment_point": 7,  # Bottom-Left matches PDF text baseline origin
                }
                if t_tc is not None:
                    t_attribs["true_color"] = t_tc
                try:
                    mtext = msp.add_mtext(mtext_payload, dxfattribs=t_attribs)
                    mtext.set_location((ox, oy), rotation=angle_deg, attachment_point=7)
                    entities_added += 1
                except Exception:
                    pass

    if progress_cb:
        progress_cb(1.0, f"Converted {entities_added:,} CAD entities")
    return entities_added, hatches_skipped


def _create_metric_dxf_doc(unit: str) -> ezdxf.document.Drawing:
    doc = ezdxf.new("R2018", setup=True)
    # 4 = Millimeters, 6 = Meters
    doc.header["$INSUNITS"] = 6 if unit == "m" else 4
    doc.header["$MEASUREMENT"] = 1  # Metric
    # ezdxf setup=True defaults $DIMLFAC to 100.0 (cm/m); reset to 1.0 so AutoCAD measures exact 1:1!
    doc.header["$DIMLFAC"] = 1.0
    doc.header["$DIMSCALE"] = 1.0
    doc.header["$DIMSTYLE"] = "Standard"
    # Replace ezdxf's default blocky txt.shx style with crisp Windows TrueType Arial
    # (proportional spacing + full UTF-8 / Vietnamese glyph support).
    if "Standard" in doc.styles:
        std_style = doc.styles.get("Standard")
        std_style.dxf.font = "arial.ttf"
        std_style.dxf.width = 1.0
        std_style.set_extended_font_data("Arial", italic=False, bold=False)
    for ds_name in ("Standard", "EZDXF"):
        if ds_name in doc.dimstyles:
            ds = doc.dimstyles.get(ds_name)
            ds.dxf.dimlfac = 1.0
            ds.dxf.dimscale = 1.0
            ds.dxf.dimdec = 2 if unit == "m" else 1
            ds.dxf.dimtxt = 0.25 if unit == "m" else 200.0
            ds.dxf.dimasz = 0.15 if unit == "m" else 150.0
    return doc


def export_pages_to_dxf(
    source_pdf: str,
    page_configs: Sequence[PageConfig],
    options: ExportOptions,
    output_dir: str,
    progress_cb: Optional[SubProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
) -> Tuple[List[str], int, List[int]]:
    """Export selected non-scan pages of `source_pdf` to 1:1 DXF file(s).

    Returns (created_dxf_paths, total_hatches_skipped, scan_pages_skipped_1based).
    """
    if cancel_check and cancel_check():
        raise TaskCancelledError()

    src_path = Path(source_pdf)
    out_dir_path = Path(output_dir)
    out_dir_path.mkdir(parents=True, exist_ok=True)

    vector_pages: List[PageConfig] = []
    scan_skipped: List[int] = []
    for pc in page_configs:
        if pc.is_scan:
            scan_skipped.append(pc.page_index + 1)
        else:
            vector_pages.append(pc)

    if not vector_pages:
        if progress_cb:
            progress_cb(1.0, "No vector pages for DXF")
        return [], 0, scan_skipped

    weights = [float(max(pc.vector_count, 200)) for pc in vector_pages]
    total_w = sum(weights) or 1.0

    created_paths: List[str] = []
    total_hatches_skipped = 0

    pdf_doc = fitz.open(source_pdf)
    try:
        if options.dxf_multi_page_mode == "combined" and len(vector_pages) > 1:
            primary_unit = vector_pages[0].scale.unit
            dxf_doc = _create_metric_dxf_doc(primary_unit)
            ltype_cache: Dict[Tuple[float, ...], str] = {}
            offset_x = 0.0
            done_w = 0.0

            for pc, w in zip(vector_pages, weights):
                if cancel_check and cancel_check():
                    raise TaskCancelledError()
                p_base = 0.90 * (done_w / total_w)
                p_span = 0.90 * (w / total_w)

                def _sub_cb(f: float, detail: str, b: float = p_base, s: float = p_span, pnum: int = pc.page_index + 1) -> None:
                    if progress_cb:
                        progress_cb(b + s * f, f"P{pnum}: {detail}")

                pdf_page = pdf_doc[pc.page_index]
                _, skipped = _add_page_to_dxf(
                    dxf_doc,
                    pdf_page,
                    pc,
                    options,
                    offset_x,
                    ltype_cache,
                    progress_cb=_sub_cb if progress_cb else None,
                    cancel_check=cancel_check,
                )
                total_hatches_skipped += skipped
                sheet_w_cad = float(pdf_page.rect.width) * pc.scale.pdf_pt_to_cad_units()
                gap = max(sheet_w_cad * options.dxf_combined_gap_ratio, 100.0)
                offset_x += sheet_w_cad + gap
                done_w += w

            if cancel_check and cancel_check():
                raise TaskCancelledError()
            if progress_cb:
                progress_cb(0.92, "Saving combined 1:1 DXF")
            out_file = out_dir_path / f"{src_path.stem}_combined_1to1.dxf"
            dxf_doc.saveas(str(out_file))
            created_paths.append(str(out_file))
            if progress_cb:
                progress_cb(1.0, f"Saved {out_file.name}")
        else:
            single_page_doc = len(pdf_doc) == 1
            done_w = 0.0
            for pc, w in zip(vector_pages, weights):
                if cancel_check and cancel_check():
                    raise TaskCancelledError()
                p_base = done_w / total_w
                p_span = w / total_w
                conv_span = p_span * 0.90

                def _sub_cb(f: float, detail: str, b: float = p_base, s: float = conv_span, pnum: int = pc.page_index + 1) -> None:
                    if progress_cb:
                        progress_cb(b + s * f, f"P{pnum}: {detail}")

                dxf_doc = _create_metric_dxf_doc(pc.scale.unit)
                ltype_cache = {}
                pdf_page = pdf_doc[pc.page_index]
                _, skipped = _add_page_to_dxf(
                    dxf_doc,
                    pdf_page,
                    pc,
                    options,
                    0.0,
                    ltype_cache,
                    progress_cb=_sub_cb if progress_cb else None,
                    cancel_check=cancel_check,
                )
                total_hatches_skipped += skipped

                if cancel_check and cancel_check():
                    raise TaskCancelledError()
                suffix = "" if single_page_doc else f"_p{pc.page_index + 1:02d}"
                out_file = out_dir_path / f"{src_path.stem}{suffix}_1to1.dxf"
                if progress_cb:
                    progress_cb(p_base + conv_span, f"Saving {out_file.name}")
                dxf_doc.saveas(str(out_file))
                created_paths.append(str(out_file))
                done_w += w
                if progress_cb:
                    progress_cb(done_w / total_w, f"Saved {out_file.name}")
    finally:
        pdf_doc.close()

    return created_paths, total_hatches_skipped, scan_skipped
