"""Lossless PDF Solid Hatch Cleaner via pikepdf content-stream surgery.

Preserves original sheet size (/MediaBox, /CropBox, /Rotate), vector precision,
fonts, OCG layers, and multi-page structure while stripping targeted solid fills:
  - Fill-only (`f`, `F`, `f*`) -> `n` (discard fill cleanly)
  - Fill + Stroke (`B`, `B*`) -> `S` (keep outline) or `n`
  - Close + Fill + Stroke (`b`, `b*`) -> `s` (keep closed outline) or `n`
  - Shading (`sh`) -> dropped if remove_shading is enabled
  - Form XObjects (`Do`) -> recursively cleaned with proper CTM /Matrix tracking
  - Image XObjects (`Do`) -> optionally dropped if remove_raster_images is enabled
"""

from __future__ import annotations

import copy
import io
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple

import pikepdf

from app.core.progress import CancelCheck, SubProgressCallback, TaskCancelledError

from app.core.geometry_utils import (
    IDENTITY_MATRIX,
    Matrix6,
    Point2D,
    apply_matrix,
    compute_subpaths_metrics_mm,
    mat_mul,
    sample_cubic_bezier,
)
from app.models import (
    PT_TO_MM,
    HatchSettings,
    is_white_rgb,
    quantize_rgb,
    rgb_to_hex,
)


@dataclass
class _GraphicsState:
    ctm: Matrix6 = IDENTITY_MATRIX
    fill_cs: str = "/DeviceRGB"
    fill_rgb: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    fill_alpha: float = 1.0

    def clone(self) -> "_GraphicsState":
        return _GraphicsState(
            ctm=self.ctm,
            fill_cs=self.fill_cs,
            fill_rgb=self.fill_rgb,
            fill_alpha=self.fill_alpha,
        )


@dataclass
class CleanStats:
    hatches_removed: int = 0
    outlines_preserved: int = 0
    shadings_removed: int = 0
    rasters_removed: int = 0


def _to_float(val) -> float:
    return float(val)


def _cmyk_to_rgb(c: float, m: float, y: float, k: float) -> Tuple[float, float, float]:
    return (
        max(0.0, min(1.0, (1.0 - c) * (1.0 - k))),
        max(0.0, min(1.0, (1.0 - m) * (1.0 - k))),
        max(0.0, min(1.0, (1.0 - y) * (1.0 - k))),
    )


def _resolve_colorspace_family(cs_name: str, resources) -> str:
    """Resolve a PDF ColorSpace name to its base family (/DeviceRGB, /DeviceGray, /DeviceCMYK)."""
    if cs_name in ("/DeviceRGB", "/DeviceGray", "/DeviceCMYK"):
        return cs_name
    try:
        cs_dict = resources.get("/ColorSpace") if resources is not None else None
        if cs_dict is None or cs_name not in cs_dict:
            return cs_name
        cs_obj = cs_dict[cs_name]
        if isinstance(cs_obj, pikepdf.Name):
            return str(cs_obj)
        if isinstance(cs_obj, pikepdf.Array) and len(cs_obj) >= 1:
            family = str(cs_obj[0])
            if family == "/ICCBased" and len(cs_obj) >= 2:
                n = int(cs_obj[1].get("/N", 3))
                return {1: "/DeviceGray", 3: "/DeviceRGB", 4: "/DeviceCMYK"}.get(
                    n, "/DeviceRGB"
                )
            if family in ("/CalGray",):
                return "/DeviceGray"
            if family in ("/CalRGB", "/Lab"):
                return "/DeviceRGB"
            if family in ("/Separation", "/DeviceN") and len(cs_obj) >= 3:
                alt = str(cs_obj[2]) if isinstance(cs_obj[2], pikepdf.Name) else "/DeviceRGB"
                return alt
            return family
    except Exception:
        pass
    return "/DeviceRGB"


def _resolve_extgstate_alpha(gs_name: str, resources) -> Optional[float]:
    """Read `/ca` (non-stroking fill opacity) from `/ExtGState` if defined."""
    try:
        gs_dict = resources.get("/ExtGState") if resources is not None else None
        if gs_dict is not None and gs_name in gs_dict:
            gs_obj = gs_dict[gs_name]
            if "/ca" in gs_obj:
                return float(gs_obj["/ca"])
    except Exception:
        pass
    return None


def _clean_content_stream_instructions(
    pdf: pikepdf.Pdf,
    stream_owner,
    resources,
    settings: HatchSettings,
    page_area_mm2: float,
    initial_ctm: Matrix6,
    stats: CleanStats,
    cleaned_xobjects: Dict[int, pikepdf.Object],
    progress_cb: Optional[SubProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
    thin_lines: bool = False,
) -> None:
    """Parse and rewrite PDF drawing operators on a page or Form XObject stream."""
    if cancel_check and cancel_check():
        raise TaskCancelledError()
    instructions = pikepdf.parse_content_stream(stream_owner)
    new_instructions: List[Tuple[list, pikepdf.Operator]] = []
    if thin_lines:
        # PDF ISO 32000 §8.4.3.2: 0 w forces 1-device-pixel hairline stroke at any zoom
        new_instructions.append(([0], pikepdf.Operator("w")))

    gs = _GraphicsState(ctm=initial_ctm)
    gs_stack: List[_GraphicsState] = []

    # Current path tracking (in user space before CTM)
    subpaths: List[List[Point2D]] = []
    current_subpath: List[Point2D] = []
    cur_pt: Optional[Point2D] = None

    def reset_path() -> None:
        nonlocal subpaths, current_subpath, cur_pt
        subpaths = []
        current_subpath = []
        cur_pt = None

    def finalize_subpaths_transformed() -> List[List[Point2D]]:
        all_sp = list(subpaths)
        if current_subpath:
            all_sp.append(current_subpath)
        transformed: List[List[Point2D]] = []
        for sp in all_sp:
            transformed.append([apply_matrix(gs.ctm, x, y) for x, y in sp])
        return transformed

    total_ops = len(instructions)
    step_every = max(1500, total_ops // 24) if total_ops > 0 else 1500

    for idx_op, (operands, operator) in enumerate(instructions):
        if idx_op % step_every == 0:
            if cancel_check and cancel_check():
                raise TaskCancelledError()
            if progress_cb is not None and total_ops > 0:
                frac = min(0.92, idx_op / float(total_ops))
                progress_cb(frac, f"Cleaning stream ({stats.hatches_removed} hatches)")
        op = str(operator)

        if thin_lines and op == "w":
            new_instructions.append(([0], pikepdf.Operator("w")))
            continue

        # ---- Graphics state operators ----
        if op == "q":
            gs_stack.append(gs.clone())
            new_instructions.append((operands, operator))
            continue
        if op == "Q":
            if gs_stack:
                gs = gs_stack.pop()
            new_instructions.append((operands, operator))
            continue
        if op == "cm" and len(operands) == 6:
            m = tuple(_to_float(v) for v in operands)
            gs.ctm = mat_mul(m, gs.ctm)  # type: ignore[arg-type]
            new_instructions.append((operands, operator))
            continue
        if op == "gs" and len(operands) == 1:
            alpha = _resolve_extgstate_alpha(str(operands[0]), resources)
            if alpha is not None:
                gs.fill_alpha = alpha
            new_instructions.append((operands, operator))
            if thin_lines:
                new_instructions.append(([0], pikepdf.Operator("w")))
            continue

        # ---- Fill color operators ----
        if op == "g" and len(operands) == 1:
            v = _to_float(operands[0])
            gs.fill_cs = "/DeviceGray"
            gs.fill_rgb = (v, v, v)
            new_instructions.append((operands, operator))
            continue
        if op == "rg" and len(operands) == 3:
            gs.fill_cs = "/DeviceRGB"
            gs.fill_rgb = (
                _to_float(operands[0]),
                _to_float(operands[1]),
                _to_float(operands[2]),
            )
            new_instructions.append((operands, operator))
            continue
        if op == "k" and len(operands) == 4:
            gs.fill_cs = "/DeviceCMYK"
            gs.fill_rgb = _cmyk_to_rgb(
                _to_float(operands[0]),
                _to_float(operands[1]),
                _to_float(operands[2]),
                _to_float(operands[3]),
            )
            new_instructions.append((operands, operator))
            continue
        if op == "cs" and len(operands) == 1:
            gs.fill_cs = _resolve_colorspace_family(str(operands[0]), resources)
            new_instructions.append((operands, operator))
            continue
        if op in ("sc", "scn") and len(operands) >= 1:
            num_ops = []
            for o in operands:
                try:
                    num_ops.append(float(o))
                except Exception:
                    pass
            if len(num_ops) == 1:
                v = num_ops[0]
                if gs.fill_cs == "/DeviceGray":
                    gs.fill_rgb = (v, v, v)
                else:
                    # Separation tint: 1.0 = full ink, 0.0 = white
                    inv = max(0.0, min(1.0, 1.0 - v))
                    gs.fill_rgb = (inv, inv, inv)
            elif len(num_ops) == 3:
                gs.fill_rgb = (num_ops[0], num_ops[1], num_ops[2])
            elif len(num_ops) == 4:
                gs.fill_rgb = _cmyk_to_rgb(*num_ops)
            new_instructions.append((operands, operator))
            continue

        # ---- Path construction operators ----
        if op == "m" and len(operands) == 2:
            if current_subpath:
                subpaths.append(current_subpath)
            pt = (_to_float(operands[0]), _to_float(operands[1]))
            current_subpath = [pt]
            cur_pt = pt
            new_instructions.append((operands, operator))
            continue
        if op == "l" and len(operands) == 2:
            pt = (_to_float(operands[0]), _to_float(operands[1]))
            current_subpath.append(pt)
            cur_pt = pt
            new_instructions.append((operands, operator))
            continue
        if op == "c" and len(operands) == 6:
            p0 = cur_pt or (0.0, 0.0)
            p1 = (_to_float(operands[0]), _to_float(operands[1]))
            p2 = (_to_float(operands[2]), _to_float(operands[3]))
            p3 = (_to_float(operands[4]), _to_float(operands[5]))
            current_subpath.extend(sample_cubic_bezier(p0, p1, p2, p3, steps=6))
            cur_pt = p3
            new_instructions.append((operands, operator))
            continue
        if op == "v" and len(operands) == 4:
            p0 = cur_pt or (0.0, 0.0)
            p2 = (_to_float(operands[0]), _to_float(operands[1]))
            p3 = (_to_float(operands[2]), _to_float(operands[3]))
            current_subpath.extend(sample_cubic_bezier(p0, p0, p2, p3, steps=6))
            cur_pt = p3
            new_instructions.append((operands, operator))
            continue
        if op == "y" and len(operands) == 4:
            p0 = cur_pt or (0.0, 0.0)
            p1 = (_to_float(operands[0]), _to_float(operands[1]))
            p3 = (_to_float(operands[2]), _to_float(operands[3]))
            current_subpath.extend(sample_cubic_bezier(p0, p1, p3, p3, steps=6))
            cur_pt = p3
            new_instructions.append((operands, operator))
            continue
        if op == "h":
            if current_subpath:
                subpaths.append(current_subpath)
                cur_pt = current_subpath[0]
                current_subpath = []
            new_instructions.append((operands, operator))
            continue
        if op == "re" and len(operands) == 4:
            if current_subpath:
                subpaths.append(current_subpath)
                current_subpath = []
            x = _to_float(operands[0])
            y = _to_float(operands[1])
            w = _to_float(operands[2])
            h = _to_float(operands[3])
            subpaths.append([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])
            cur_pt = (x, y)
            new_instructions.append((operands, operator))
            continue

        # ---- Path painting operators (where solid hatch surgery happens!) ----
        if op in ("f", "F", "f*", "B", "B*", "b", "b*"):
            transformed_sp = finalize_subpaths_transformed()
            area_mm2, min_dim_mm, _ = compute_subpaths_metrics_mm(
                transformed_sp, PT_TO_MM
            )
            rgb_255 = quantize_rgb(gs.fill_rgb)
            color_hex = rgb_to_hex(rgb_255)
            white_flag = is_white_rgb(rgb_255)
            semi_flag = gs.fill_alpha < 0.98

            # Never accidentally strip full-page white background rectangle
            is_page_bg = white_flag and area_mm2 >= page_area_mm2 * 0.92

            should_strip = (not is_page_bg) and settings.should_remove_fill(
                area_mm2=area_mm2,
                min_dim_mm=min_dim_mm,
                color_hex=color_hex,
                is_white=white_flag,
                is_semi_transparent=semi_flag,
                for_dxf=False,
            )

            if should_strip:
                stats.hatches_removed += 1
                if op in ("f", "F", "f*"):
                    new_instructions.append(([], pikepdf.Operator("n")))
                elif op in ("B", "B*"):
                    if settings.keep_outlines:
                        stats.outlines_preserved += 1
                        new_instructions.append(([], pikepdf.Operator("S")))
                    else:
                        new_instructions.append(([], pikepdf.Operator("n")))
                elif op in ("b", "b*"):
                    if settings.keep_outlines:
                        stats.outlines_preserved += 1
                        new_instructions.append(([], pikepdf.Operator("s")))
                    else:
                        new_instructions.append(([], pikepdf.Operator("n")))
            else:
                new_instructions.append((operands, operator))

            reset_path()
            continue

        if op in ("S", "s", "n"):
            new_instructions.append((operands, operator))
            reset_path()
            continue

        # ---- Shading operator ----
        if op == "sh":
            if settings.enabled and settings.remove_shading:
                stats.shadings_removed += 1
                continue
            new_instructions.append((operands, operator))
            continue

        # ---- XObject invocation (Form recursion & Image stripping) ----
        if op == "Do" and len(operands) == 1:
            xname = str(operands[0])
            xobj_dict = resources.get("/XObject") if resources is not None else None
            if xobj_dict is not None and xname in xobj_dict:
                xobj = xobj_dict[xname]
                subtype = str(xobj.get("/Subtype", ""))
                if subtype == "/Image":
                    if settings.remove_raster_images:
                        stats.rasters_removed += 1
                        continue
                elif subtype == "/Form":
                    objgen = xobj.objgen
                    if objgen not in cleaned_xobjects:
                        # Mark visited before recursing to guard against cyclic refs
                        cleaned_xobjects[objgen] = xobj
                        form_mat = IDENTITY_MATRIX
                        if "/Matrix" in xobj:
                            raw_m = xobj["/Matrix"]
                            if len(raw_m) == 6:
                                form_mat = tuple(float(v) for v in raw_m)  # type: ignore[assignment]
                        sub_ctm = mat_mul(form_mat, gs.ctm)
                        sub_res = xobj.get("/Resources") or resources
                        _clean_content_stream_instructions(
                            pdf=pdf,
                            stream_owner=xobj,
                            resources=sub_res,
                            settings=settings,
                            page_area_mm2=page_area_mm2,
                            initial_ctm=sub_ctm,
                            stats=stats,
                            cleaned_xobjects=cleaned_xobjects,
                            progress_cb=None,
                            cancel_check=cancel_check,
                            thin_lines=thin_lines,
                        )
            new_instructions.append((operands, operator))
            continue

        new_instructions.append((operands, operator))

    if cancel_check and cancel_check():
        raise TaskCancelledError()

    # Prune stripped Image XObjects from /Resources so PDF file size shrinks cleanly
    if settings.remove_raster_images and resources is not None and "/XObject" in resources:
        xobj_dict = resources["/XObject"]
        for xk in list(xobj_dict.keys()):
            try:
                if str(xobj_dict[xk].get("/Subtype", "")) == "/Image":
                    del xobj_dict[xk]
            except Exception:
                pass

    # Write modified content stream back cleanly
    if progress_cb is not None:
        progress_cb(0.95, f"Writing stream ({stats.hatches_removed} hatches)")
    rewritten_bytes = pikepdf.unparse_content_stream(new_instructions)
    if isinstance(stream_owner, pikepdf.Page):
        stream_owner.Contents = pdf.make_stream(rewritten_bytes)
    else:
        # Form XObject stream
        stream_owner.write(rewritten_bytes)


def _apply_thin_lines_only_stream(
    pdf: pikepdf.Pdf,
    stream_owner,
    resources,
    visited_xobjects: Set[Tuple[int, int]],
    progress_cb: Optional[SubProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
) -> None:
    """Fast view-only stream rewrite forcing all stroke widths to 0 w (hairline) without touching fills."""
    if cancel_check and cancel_check():
        raise TaskCancelledError()
    instructions = pikepdf.parse_content_stream(stream_owner)
    new_instructions: List[Tuple[list, pikepdf.Operator]] = [([0], pikepdf.Operator("w"))]

    total_ops = len(instructions)
    step_every = max(2500, total_ops // 20) if total_ops > 0 else 2500

    for idx_op, (operands, operator) in enumerate(instructions):
        if idx_op % step_every == 0:
            if cancel_check and cancel_check():
                raise TaskCancelledError()
            if progress_cb is not None and total_ops > 0:
                progress_cb(min(0.90, idx_op / float(total_ops)), "Applying Thin Lines (0 w)")
        op = str(operator)
        if op == "w":
            new_instructions.append(([0], pikepdf.Operator("w")))
            continue
        if op == "gs":
            new_instructions.append((operands, operator))
            new_instructions.append(([0], pikepdf.Operator("w")))
            continue
        if op == "Do" and len(operands) == 1:
            xname = str(operands[0])
            xobj_dict = resources.get("/XObject") if resources is not None else None
            if xobj_dict is not None and xname in xobj_dict:
                xobj = xobj_dict[xname]
                if str(xobj.get("/Subtype", "")) == "/Form":
                    objgen = xobj.objgen
                    if objgen not in visited_xobjects:
                        visited_xobjects.add(objgen)
                        sub_res = xobj.get("/Resources") or resources
                        _apply_thin_lines_only_stream(
                            pdf=pdf,
                            stream_owner=xobj,
                            resources=sub_res,
                            visited_xobjects=visited_xobjects,
                            progress_cb=None,
                            cancel_check=cancel_check,
                        )
            new_instructions.append((operands, operator))
            continue
        new_instructions.append((operands, operator))

    if cancel_check and cancel_check():
        raise TaskCancelledError()
    if progress_cb is not None:
        progress_cb(0.95, "Writing Thin Lines stream")
    rewritten_bytes = pikepdf.unparse_content_stream(new_instructions)
    if isinstance(stream_owner, pikepdf.Page):
        stream_owner.Contents = pdf.make_stream(rewritten_bytes)
    else:
        stream_owner.write(rewritten_bytes)


def make_single_page_thin_lines_bytes(
    source_pdf: str,
    page_index: int,
    progress_cb: Optional[SubProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
) -> bytes:
    """Create an in-memory single-page PDF with all strokes forced to 1px hairline (view-only)."""
    if cancel_check and cancel_check():
        raise TaskCancelledError()
    if progress_cb:
        progress_cb(0.05, "Opening page for Thin Lines")

    buf = io.BytesIO()
    with pikepdf.open(source_pdf) as pdf:
        out_pdf = pikepdf.Pdf.new()
        try:
            out_pdf.pages.append(pdf.pages[page_index])
            page = out_pdf.pages[0]
            resources = page.get("/Resources")

            def _sub_cb(f: float, detail: str) -> None:
                if progress_cb:
                    progress_cb(0.08 + 0.80 * f, detail)

            _apply_thin_lines_only_stream(
                pdf=out_pdf,
                stream_owner=page,
                resources=resources,
                visited_xobjects=set(),
                progress_cb=_sub_cb if progress_cb else None,
                cancel_check=cancel_check,
            )
            if cancel_check and cancel_check():
                raise TaskCancelledError()
            if progress_cb:
                progress_cb(0.92, "Building Thin Lines buffer")
            out_pdf.save(buf)
        finally:
            out_pdf.close()
    if progress_cb:
        progress_cb(1.0, "Thin Lines stream ready")
    return buf.getvalue()


def clean_pdf_pages(
    source_pdf: str,
    output_pdf: str,
    page_settings_map: Dict[int, HatchSettings],
    selected_page_indices: Optional[Sequence[int]] = None,
    progress_cb: Optional[SubProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
) -> CleanStats:
    """Create a lossless cleaned PDF keeping exact original sheet sizes & layers.

    Args:
        source_pdf: Input PDF path.
        output_pdf: Output clean PDF path.
        page_settings_map: Mapping from 0-based page_index -> HatchSettings.
        selected_page_indices: Optional subset of 0-based page indices to include.
        progress_cb: Optional callback receiving (fraction 0..1, detail_text).
        cancel_check: Optional callable returning True when cancellation is requested.
    """
    total_stats = CleanStats()
    if cancel_check and cancel_check():
        raise TaskCancelledError()
    if progress_cb:
        progress_cb(0.02, "Opening PDF stream")

    with pikepdf.open(source_pdf) as pdf:
        if selected_page_indices is not None:
            keep_indices = sorted(set(i for i in selected_page_indices if 0 <= i < len(pdf.pages)))
        else:
            keep_indices = list(range(len(pdf.pages)))

        # Create output PDF copying only selected pages so /MediaBox, /CropBox, /Rotate stay exact
        out_pdf = pikepdf.Pdf.new()
        try:
            for src_idx in keep_indices:
                out_pdf.pages.append(pdf.pages[src_idx])

            # Copy OCG /OCProperties if present so PDF layers remain intact
            if "/OCProperties" in pdf.Root:
                try:
                    out_pdf.Root["/OCProperties"] = out_pdf.copy_foreign(pdf.Root["/OCProperties"])
                except Exception:
                    pass

            n_pages = max(len(keep_indices), 1)
            for out_idx, src_idx in enumerate(keep_indices):
                if cancel_check and cancel_check():
                    raise TaskCancelledError()

                p_base = 0.05 + 0.85 * (out_idx / float(n_pages))
                p_span = 0.85 / float(n_pages)

                settings = page_settings_map.get(src_idx, HatchSettings())
                if not settings.enabled and not settings.remove_raster_images:
                    if progress_cb:
                        progress_cb(p_base + p_span, f"Page {src_idx + 1} (unchanged)")
                    continue

                page = out_pdf.pages[out_idx]
                mbox = page.MediaBox
                w_pt = abs(float(mbox[2]) - float(mbox[0]))
                h_pt = abs(float(mbox[3]) - float(mbox[1]))
                page_area_mm2 = max((w_pt * PT_TO_MM) * (h_pt * PT_TO_MM), 1.0)
                resources = page.get("/Resources")

                def _page_cb(f: float, detail: str, b: float = p_base, s: float = p_span, pnum: int = src_idx + 1) -> None:
                    if progress_cb:
                        progress_cb(b + s * f, f"P{pnum}: {detail}")

                _clean_content_stream_instructions(
                    pdf=out_pdf,
                    stream_owner=page,
                    resources=resources,
                    settings=settings,
                    page_area_mm2=page_area_mm2,
                    initial_ctm=IDENTITY_MATRIX,
                    stats=total_stats,
                    cleaned_xobjects={},
                    progress_cb=_page_cb if progress_cb else None,
                    cancel_check=cancel_check,
                )

            if cancel_check and cancel_check():
                raise TaskCancelledError()
            if progress_cb:
                progress_cb(0.92, "Saving Clean PDF")
            out_pdf.save(output_pdf)
            if progress_cb:
                progress_cb(1.0, "Clean PDF saved")
        finally:
            out_pdf.close()

    return total_stats


def clean_single_page_to_bytes(
    source_pdf: str,
    page_index: int,
    settings: HatchSettings,
    progress_cb: Optional[SubProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
    thin_lines: bool = False,
) -> bytes:
    """Clean one page in memory and return PDF bytes (used by live 'Cleaned' preview mode)."""
    if cancel_check and cancel_check():
        raise TaskCancelledError()
    if progress_cb:
        progress_cb(0.05, "Opening page stream")

    buf = io.BytesIO()
    with pikepdf.open(source_pdf) as pdf:
        out_pdf = pikepdf.Pdf.new()
        try:
            out_pdf.pages.append(pdf.pages[page_index])
            if settings.enabled or settings.remove_raster_images or thin_lines:
                page = out_pdf.pages[0]
                mbox = page.MediaBox
                w_pt = abs(float(mbox[2]) - float(mbox[0]))
                h_pt = abs(float(mbox[3]) - float(mbox[1]))
                page_area_mm2 = max((w_pt * PT_TO_MM) * (h_pt * PT_TO_MM), 1.0)
                resources = page.get("/Resources")

                def _sub_cb(f: float, detail: str) -> None:
                    if progress_cb:
                        progress_cb(0.08 + 0.80 * f, detail)

                _clean_content_stream_instructions(
                    pdf=out_pdf,
                    stream_owner=page,
                    resources=resources,
                    settings=settings,
                    page_area_mm2=page_area_mm2,
                    initial_ctm=IDENTITY_MATRIX,
                    stats=CleanStats(),
                    cleaned_xobjects={},
                    progress_cb=_sub_cb if progress_cb else None,
                    cancel_check=cancel_check,
                    thin_lines=thin_lines,
                )
            if cancel_check and cancel_check():
                raise TaskCancelledError()
            if progress_cb:
                progress_cb(0.92, "Building cleaned PDF buffer")
            out_pdf.save(buf)
        finally:
            out_pdf.close()
    if progress_cb:
        progress_cb(1.0, "Cleaned stream ready")
    return buf.getvalue()
