"""Synthetic construction PDF generator for automated verification."""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf as fitz
from PIL import Image

MM_TO_PT = 72.0 / 25.4


def _make_png_bytes(w: int, h: int, color=(80, 120, 200)) -> bytes:
    img = Image.new("RGB", (w, h), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def generate_construction_sample_pdf(output_path: str) -> str:
    """Generate a realistic 3-page construction PDF covering hard AEC edge cases.

    Page 1: A1 landscape (841x594 mm), 1:100 nominal:
      - OCG layer 'A-WALL' wall rectangle: 60.0mm x 3.0mm with gray fill + black stroke (B)
      - RC column rectangle: 5.0mm x 5.0mm with dark gray fill + black stroke (B)
      - Semi-transparent cyan room fill (ca=0.25, fill-only f): 60.0mm x 40.0mm
      - Small filled dimension arrowhead triangle (~1.1 mm² — protected by small detail guard!)
      - White wipeout rect (#ffffff, 10mm x 4mm = 40 mm²) behind dim text '6000'
      - Dashed structural gridline + circle grid bubble
      - Vietnamese UTF-8 text: 'MAT BANG TANG 1' / 'MẶT BẰNG TẦNG 1'
      - Small embedded raster logo image in title block

    Page 2: A3 (420x297 mm) rotated 90 degrees, simulated Fit-to-Page (58.0mm wall = 6000mm real)
    Page 3: A3 Scanned / Raster-only page (full-page image, 0 vector lines)
    """
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    doc = fitz.open()
    ocg_wall = doc.add_ocg("A-WALL", on=True)
    ocg_grid = doc.add_ocg("S-GRID", on=True)

    # ---------------- PAGE 1: A1 Landscape ----------------
    w_a1 = 841.0 * MM_TO_PT
    h_a1 = 594.0 * MM_TO_PT
    p1 = doc.new_page(width=w_a1, height=h_a1)

    # 1) Semi-transparent cyan room fill (fill-only)
    sh_room = p1.new_shape()
    sh_room.draw_rect(
        fitz.Rect(100 * MM_TO_PT, 100 * MM_TO_PT, 160 * MM_TO_PT, 140 * MM_TO_PT)
    )
    sh_room.finish(fill=(0.22, 0.74, 0.97), color=None, fill_opacity=0.25)
    sh_room.commit()

    # 2) Structural wall (exactly 60.0mm x 3.0mm) with gray solid fill + black stroke on A-WALL
    sh_wall = p1.new_shape()
    sh_wall.draw_rect(
        fitz.Rect(100 * MM_TO_PT, 100 * MM_TO_PT, 160 * MM_TO_PT, 103 * MM_TO_PT)
    )
    sh_wall.finish(fill=(0.58, 0.64, 0.72), color=(0.0, 0.0, 0.0), width=1.0, oc=ocg_wall)
    sh_wall.commit()

    # 3) RC Column (5.0mm x 5.0mm) charcoal fill + black stroke on A-WALL
    sh_col = p1.new_shape()
    sh_col.draw_rect(
        fitz.Rect(98 * MM_TO_PT, 99 * MM_TO_PT, 103 * MM_TO_PT, 104 * MM_TO_PT)
    )
    sh_col.finish(fill=(0.28, 0.33, 0.41), color=(0.0, 0.0, 0.0), width=1.0, oc=ocg_wall)
    sh_col.commit()

    # 4) Connected 3-segment L-chain on S-GRID to verify LWPOLYLINE joining
    sh_chain = p1.new_shape()
    sh_chain.draw_line(
        fitz.Point(200 * MM_TO_PT, 100 * MM_TO_PT),
        fitz.Point(240 * MM_TO_PT, 100 * MM_TO_PT),
    )
    sh_chain.draw_line(
        fitz.Point(240 * MM_TO_PT, 100 * MM_TO_PT),
        fitz.Point(240 * MM_TO_PT, 130 * MM_TO_PT),
    )
    sh_chain.draw_line(
        fitz.Point(240 * MM_TO_PT, 130 * MM_TO_PT),
        fitz.Point(270 * MM_TO_PT, 130 * MM_TO_PT),
    )
    sh_chain.finish(color=(0.15, 0.39, 0.92), width=0.8, oc=ocg_grid)
    sh_chain.commit()

    # 5) Dashed gridline + circular grid bubble
    sh_grid = p1.new_shape()
    sh_grid.draw_line(
        fitz.Point(100 * MM_TO_PT, 70 * MM_TO_PT),
        fitz.Point(100 * MM_TO_PT, 160 * MM_TO_PT),
    )
    sh_grid.finish(color=(0.4, 0.45, 0.52), width=0.6, dashes="[ 6 3 ] 0", oc=ocg_grid)
    sh_grid.draw_circle(fitz.Point(100 * MM_TO_PT, 60 * MM_TO_PT), 5.0 * MM_TO_PT)
    sh_grid.finish(color=(0.0, 0.0, 0.0), width=0.8, oc=ocg_grid)
    sh_grid.commit()

    # 6) Small filled dimension arrowhead (base 1.2mm, length 1.8mm -> area = 1.08 mm² < 2.5 mm²)
    sh_arr = p1.new_shape()
    sh_arr.draw_polyline(
        [
            fitz.Point(100 * MM_TO_PT, 85 * MM_TO_PT),
            fitz.Point(101.8 * MM_TO_PT, 84.4 * MM_TO_PT),
            fitz.Point(101.8 * MM_TO_PT, 85.6 * MM_TO_PT),
        ]
    )
    sh_arr.finish(fill=(0.15, 0.39, 0.92), color=None, closePath=True)
    sh_arr.commit()

    # 7) White Wipeout box behind dimension text '6000' (12mm x 4mm = 48 mm²)
    sh_wipe = p1.new_shape()
    sh_wipe.draw_rect(
        fitz.Rect(124 * MM_TO_PT, 83 * MM_TO_PT, 136 * MM_TO_PT, 87 * MM_TO_PT)
    )
    sh_wipe.finish(fill=(1.0, 1.0, 1.0), color=None)
    sh_wipe.commit()

    # 8) Text labels (including Vietnamese UTF-8 text via built-in DejaVu/Helvetica fallback)
    p1.insert_text(
        fitz.Point(126 * MM_TO_PT, 86 * MM_TO_PT),
        "6000",
        fontsize=10,
        color=(0.15, 0.39, 0.92),
    )
    p1.insert_text(
        fitz.Point(105 * MM_TO_PT, 122 * MM_TO_PT),
        "MẶT BẰNG TẦNG 1",
        fontsize=12,
        fontname="helv",
        color=(0.0, 0.0, 0.0),
    )

    # 9) Small embedded raster logo in title block
    logo_bytes = _make_png_bytes(40, 40, (79, 70, 229))
    p1.insert_image(
        fitz.Rect(780 * MM_TO_PT, 540 * MM_TO_PT, 800 * MM_TO_PT, 560 * MM_TO_PT),
        stream=logo_bytes,
    )

    # ---------------- PAGE 2: A3 Rotated 90° + Fit-to-Page (58mm wall) ----------------
    w_a3 = 420.0 * MM_TO_PT
    h_a3 = 297.0 * MM_TO_PT
    p2 = doc.new_page(width=w_a3, height=h_a3)
    sh_p2 = p2.new_shape()
    sh_p2.draw_rect(
        fitz.Rect(50 * MM_TO_PT, 50 * MM_TO_PT, 108 * MM_TO_PT, 53 * MM_TO_PT)
    )  # 58.0 mm long
    sh_p2.finish(fill=(0.6, 0.6, 0.6), color=(0.0, 0.0, 0.0), width=1.0)
    sh_p2.commit()
    p2.set_rotation(90)

    # ---------------- PAGE 3: A3 Scanned / Raster-only Page ----------------
    p3 = doc.new_page(width=w_a3, height=h_a3)
    scan_bytes = _make_png_bytes(400, 280, (240, 244, 248))
    p3.insert_image(fitz.Rect(0, 0, w_a3, h_a3), stream=scan_bytes)

    doc.save(str(out))
    doc.close()
    return str(out)
