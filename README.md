<div align="center">
  <img src="app/assets/logo.png" alt="CADFlow Logo" width="88" height="88" />
  <h1>CADFlow — Construction PDF Cleaner &amp; 1:1 CAD Exporter</h1>
  <p>
    <strong>Windows Portable Desktop App (<code>.exe</code>) for Solid Hatch Removal, 1:1 Metric AutoCAD (<code>.DXF</code>) &amp; Lossless Clean PDF Export</strong>
  </p>
  <p>
    <a href="#english">🇬🇧 English</a> &nbsp;|&nbsp;
    <a href="#tiếng-việt">🇻🇳 Tiếng Việt</a> &nbsp;|&nbsp;
    <a href="https://github.com/t2narch-hub/CADFlow/releases/download/latest/CADFlow.exe">⬇️ Download Latest Windows EXE</a>
  </p>
  <p>
    <sub>Standalone Construction CAD Tool · Zero AutoCAD Dependency · Author: <strong>Tu Thanh Nhan</strong></sub>
  </p>
</div>

---

<a id="english"></a>
## 🇬🇧 English

A standalone portable Windows desktop application (`.exe`) built for **construction, architectural, structural, and MEP engineers** — **no AutoCAD or Python installation required**. Import single or batch vector PDF drawings, strip heavy solid hatches cleanly while keeping wall/column outlines intact, calibrate exact **1:1 metric scale (`mm` / `m`)** with vector **OSNAP** & **Shift Ortho lock**, and export lossless **Clean Vector PDFs** (exact original A0/A1/A3 sheet size) and/or **1:1 AutoCAD `.DXF` (R2018)** files.

### 1. Quick Start (Portable Windows EXE)
- Download the latest **`CADFlow.exe`** directly from [**Releases (latest)**](https://github.com/t2narch-hub/CADFlow/releases/tag/latest) (or [**Direct EXE Download**](https://github.com/t2narch-hub/CADFlow/releases/download/latest/CADFlow.exe)) and double-click to run.
- Zero external dependencies — runs standalone on Windows 10/11 64-bit without AutoCAD, ODA, or Python.
- *First-run Windows SmartScreen note:* Click **More info → Run anyway** on unsigned portable builds.

### 2. Key Features

1. **Smart Solid Hatch Removal (Lossless PDF Content-Stream Surgery)**:
   - Strips solid fills (`f` / `F` / `f*` → `n`) while preserving structural wall & column outlines (`B` / `B*` → `S`, `b` / `b*` → `s`), shading/gradient fills (`sh`), recursive Form XObjects, semi-transparent room zones, and optional embedded raster images.
   - **Small Detail Guard** (configurable area threshold, default `2.5 mm²`): automatically protects dimension arrowheads, ticks, elevation markers, and small symbols.
   - **White Wipeout (`#FFFFFF`) Protection**: kept intact in Clean PDF so text background masks remain readable, and automatically skipped when exporting to DXF.
   - Interactive **Detected Solid Fill Colors** checklist with 3 live preview modes: **Original**, **Highlight Removed**, and **Cleaned**.

2. **True 1:1 Metric Scaling (`mm` / `m`) & Pick 2 Points Calibration**:
   - Standard construction scale presets (`1:10` – `1:1000`), custom `1:N` ratio stepper (`−` / `+`), and one-click **Apply All**.
   - **Pick 2 Points Calibration** for *Fit-to-Page* or non-standard PDFs:
     - `O(1)` spatial vector **OSNAP** (endpoints + orthogonal gridline intersections).
     - 60fps vector-crisp **Magnifier Loupe** (instant crop while moving + crisp vector clip on pause).
     - **Hold `Shift` for Ortho H/V Lock**: snaps Point 2 cleanly along exact horizontal or vertical axes from Point 1 (combining with OSNAP on the free axis) with live emerald guide line & `ORTHO · H / V` badge.
     - One-click **Use Nearest Standard Scale** button alongside exact calibrated ratio.

3. **Dual Lossless Output — Clean Vector PDF & 1:1 AutoCAD (`.DXF` R2018)**:
   - **Clean Vector PDF**: preserves **100% exact original sheet size** (`/MediaBox`, `/CropBox`, `/Rotate` — A0/A1/A2/A3/A4), lossless vector sharpness, fonts, PDF OCG layers, and multi-page structure.
   - **1:1 AutoCAD (`.DXF` R2018)**: opens natively in AutoCAD / BricsCAD / ZWCAD with `$INSUNITS` (`4 = mm`, `6 = m`), `$MEASUREMENT = 1`, `$DIMLFAC = 1.0`, and `$DIMSTYLE = "Standard"`.
   - Configurable **DXF Layers** (*Auto PDF OCG* / *Group by Color* / *Single Layer*), pure black mapped to **ACI 7** for dark Model Space, connected segment joining into `LWPOLYLINE`, 4-Bézier `CIRCLE` recognition, `SPLINE` curves, and editable UTF-8 `MTEXT` (full Vietnamese diacritics support).
   - Supports **1 DXF / page** or **Combined 1 DXF** (side-by-side), automatic **Scanned/Raster PDF detection**, and persistent export folder selection.

4. **Thin Lines Preview (`Ctrl+5`), Multi-Tab Studio & Real-Time ETA Progress**:
   - **Thin Lines (Preview only · `Ctrl+5`)**: displays all vector strokes as 1px hairlines (`0 w`) across Original / Highlight / Cleaned, high-zoom tiles, and Magnifier Loupe for effortless snapping — without altering exported PDF/DXF lineweights.
   - **Multi-Tab Project Workspace**: open multiple drawing pages simultaneously with independent Zoom/Pan/View Mode per tab, **3-tier RAM preview cache** (instant tab switching with zero recalculation), resizable left **Files & Pages** sidebar with **Select All / Unselect All** buttons, **Light (default)** & **Soft Dark Grey** themes, and **EN / VI** language toggle.
   - **Floating Emerald Progress Pill + Synced Status Bar ETA**: vector-weighted real-time progress `%`, stage detail, smoothed ETA, elapsed time, and `Cancel` for Batch Export, heavy PDF loading, and Preview switching.
   - **In-App Online Auto-Updater**: checks GitHub Releases (`version.json`), verifies **SHA-256** checksums, and downloads/applies new `CADFlow.exe` releases directly inside the app.

---

<a id="tiếng-việt"></a>
## 🇻🇳 Tiếng Việt

Ứng dụng Windows Desktop độc lập dạng portable (`.exe`) dành cho **kỹ sư xây dựng (Kiến trúc, Kết cấu, MEP)** — **không cần cài AutoCAD hay Python**. Nhập bản vẽ PDF vector đơn lẻ hoặc hàng loạt (Batch), xóa thông minh mảng tô đặc (**Solid Hatch**) mà vẫn giữ nguyên viền tường/cột, căn tỉ lệ chuẩn **1:1 hệ Mét (`mm` / `m`)** bằng bắt điểm vector (**OSNAP**) + giữ **`Shift` khóa thẳng hàng ngang/dọc**, rồi xuất ra **Clean Vector PDF** đúng 100% khổ giấy gốc và/hoặc **AutoCAD 1:1 (`.DXF` R2018)**.

### 1. Chạy nhanh (Windows Portable EXE)
- Tải trực tiếp file **`CADFlow.exe`** mới nhất tại [**Releases (latest)**](https://github.com/t2narch-hub/CADFlow/releases/tag/latest) (hoặc [**Tải thẳng CADFlow.exe**](https://github.com/t2narch-hub/CADFlow/releases/download/latest/CADFlow.exe)) và nháy đúp để chạy ngay.
- Không cần cài Python, AutoCAD hay thư viện bổ sung trên Windows 10/11 64-bit.
- *Lưu ý lần đầu chạy:* Nếu Windows SmartScreen hiện cảnh báo, bấm **More info → Run anyway**.

### 2. Tính năng chính

1. **Xóa thông minh Solid Hatch (Không làm giảm chất lượng nét vector)**:
   - Xóa mảng tô đặc (`f` / `F` / `f*` → `n`) nhưng **giữ nguyên nét viền tường/cột** (`B` / `B*` → `S`, `b` / `b*` → `s`), hỗ trợ xóa shading/gradient, đệ quy Form XObject, vùng tô bán trong suốt (nền phòng) và tùy chọn xóa ảnh nhúng (raster/bóng đổ).
   - **Bảo vệ chi tiết nhỏ (Small Detail Guard, mặc định `2.5 mm²`)**: tự động giữ lại mũi tên dim, dấu gạch kích thước, ký hiệu cao độ và chữ viết.
   - **Giữ nền trắng che chữ (White Wipeout `#FFFFFF`)** trong file Clean PDF và tự bỏ qua khi xuất DXF.
   - Bảng danh sách màu mảng tô phát hiện được kèm 3 chế độ xem trực tiếp: **Bản gốc (Original)**, **Vùng sẽ xóa (Highlight Removed)**, và **Sau khi xóa (Cleaned)**.

2. **Scale chuẩn 1:1 (Hệ Mét `mm` / `m`) & Chấm 2 điểm (Pick 2 Points)**:
   - Chọn nhanh tỉ lệ chuẩn (`1:10` – `1:1000`), nút tăng giảm hệ số `1:N` (`−` / `+`) và **Áp tất cả**.
   - **Pick 2 Points** căn tỉ lệ chuẩn cho cả file PDF bị in *Fit to Page*:
     - Bắt điểm vector **OSNAP** siêu nhanh (đầu mút nét + giao điểm trục lưới vuông góc).
     - **Kính lúp Magnifier Loupe 60fps** phóng đại sắc nét theo thời gian thực.
     - **Giữ phím `Shift` khóa Ortho ngang/dọc (`H` / `V`)**: giữ thẳng hàng tuyệt đối từ Điểm 1 sang Điểm 2 kèm đường gióng xanh lá và nhãn `ORTHO · H / V`.
     - Nút 1-click chọn nhanh **tỉ lệ chuẩn gần nhất** (`Use 1:N`) bên cạnh tỉ lệ tính chính xác.

3. **Xuất song song Clean Vector PDF & AutoCAD 1:1 (`.DXF` R2018)**:
   - **Clean Vector PDF**: giữ nguyên **100% khổ giấy gốc** (A0/A1/A2/A3/A4), độ sắc nét vector, font chữ, Layer PDF (OCG) và cấu trúc nhiều trang.
   - **1:1 AutoCAD (`.DXF` R2018)**: mở trực tiếp trên AutoCAD / BricsCAD / ZWCAD với `$INSUNITS` (`mm` / `m`), `$DIMLFAC = 1.0`, giữ Layer PDF OCG / gom theo màu / 1 layer chung, tự đổi nét đen sang **ACI 7**, nối đoạn thành `LWPOLYLINE`, nhận diện `CIRCLE`/`SPLINE`, giữ chữ `MTEXT` UTF-8 tiếng Việt.
   - Tùy chọn **1 DXF / trang** hoặc **Gộp 1 file DXF**, tự phát hiện trang bản **Scan/ảnh** để bỏ qua an toàn khi xuất DXF, và chọn sẵn/hỏi thư mục lưu file xuất.

4. **Chế độ Thin Lines (`Ctrl+5`), Đa Tab & Thanh Progress Xanh lá kèm ETA**:
   - **Thin Lines — Nét mảnh (`Ctrl+5`, chỉ xem)**: tắt toàn bộ độ dày nét hiển thị về nét mảnh 1px (`0 w`) giúp bắt điểm giao trục cực chuẩn mà **không ảnh hưởng độ dày nét khi xuất PDF/DXF**.
   - **Không gian làm việc đa Tab**: mỗi Tab lưu riêng vị trí Zoom/Pan/Chế độ xem, **RAM cache 3 tầng** chuyển qua lại giữa nhiều bản vẽ A0/A1 tức thì không tính lại, cột trái kéo dãn được kèm nút **Chọn tất cả / Bỏ chọn tất cả**, giao diện **Light (mặc định)** & **Dark Grey**, song ngữ **EN / VI**.
   - **Thanh Progress xanh lá (Floating Pill + Status Bar)** hiển thị `%`, bước chi tiết, ước tính thời gian còn lại (**ETA**) theo trọng số nét vector và nút **Cancel**.
   - **Tự động cập nhật trực tuyến trong app (Auto-Updater)**: kiểm tra phiên bản mới từ GitHub Releases (`version.json`), xác thực mã băm **SHA-256** và cập nhật `CADFlow.exe` ngay trong phần mềm.

---

### Keyboard & Mouse Shortcuts / Phím tắt & Thao tác chuột

| Shortcut / Action | Description (EN) | Chức năng (VI) |
|---|---|---|
| `Middle-Drag` | Pan drawing (works even while picking 2 points) | Giữ chuột giữa để Pan (kể cả khi đang chấm 2 điểm) |
| `Middle Double-Click` | Fit sheet to viewport | Nháy đúp chuột giữa để phóng vừa khung |
| `Scroll Wheel` | Smooth zoom at cursor | Cuộn chuột để Zoom tại vị trí trỏ |
| `Hold Shift` *(Pick Pt 2)* | Ortho H/V alignment lock | Giữ `Shift` để khóa thẳng hàng ngang/dọc (Ortho) |
| `Esc` | Cancel Pick 2 Points | Hủy chế độ chấm 2 điểm |
| `Ctrl+5` | Toggle **Thin Lines** (1px preview) | Bật/tắt chế độ nét mảnh **Thin Lines** (chỉ xem) |

---

### Run & Build from Source / Chạy & Đóng gói từ mã nguồn

```bash
# Install dependencies (Python 3.10+)
pip install -r requirements.txt

# Run the desktop app (or pass PDF files via CLI)
python main.py
python main.py path/to/A-101_FloorPlan.pdf

# Run automated test suite
pytest -v

# Build standalone single-file CADFlow.exe in project root (Windows)
build_exe.bat
```

*(On Windows, you can also double-click **`run_app.bat`** to auto-create `.venv`, install dependencies, and launch CADFlow from source.)*

---

### Repository Structure / Cấu trúc mã nguồn

```text
CADFlow/
├── main.py                               # Application entry point
├── requirements.txt                      # Dependencies (PySide6, PyMuPDF, pikepdf, ezdxf)
├── build_exe.bat                         # Local Windows single-file PyInstaller build script
├── run_app.bat                           # Quick Windows launcher from source (.venv)
├── .github/workflows/
│   └── build-windows-exe.yml             # Automated Windows pytest, CADFlow.exe & version.json CI
├── app/
│   ├── __init__.py                       # Version & author metadata
│   ├── _build_info.py                    # Embedded CI build metadata for Auto-Updater
│   ├── models.py                         # PageConfig, HatchSettings, ScaleSettings, ExportOptions
│   ├── i18n.py                           # Bilingual EN / VI localization table
│   ├── assets/                           # App logo (.png/.ico) & crisp SVG UI icons
│   ├── core/
│   │   ├── progress.py                   # Real-time smoothed ETA estimator & TaskCancelledError
│   │   ├── geometry_utils.py             # CTM transforms, polyline joiner, circle fitter, SpatialSnapIndex
│   │   ├── pdf_analyzer.py               # ISO sheet detection, scan detection, fills & Osnap extraction
│   │   ├── hatch_cleaner.py              # Lossless pikepdf stream surgery & Thin Lines (0 w) preview
│   │   ├── dxf_exporter.py               # 1:1 metric R2018 DXF exporter (OCG, LWPOLYLINE, CIRCLE, MTEXT)
│   │   ├── batch_runner.py               # Vector-weighted multi-file batch export orchestrator
│   │   └── updater.py                    # Online GitHub Release Auto-Updater with SHA-256 verification
│   └── ui/
│       ├── theme.py                      # Light & Soft Dark Grey QSS + Fusion QPalette
│       ├── progress_widgets.py           # Floating emerald Progress Pill + Status Bar Progress
│       ├── pdf_canvas.py                 # 60fps canvas, 3-tier cache, OSNAP, Shift Ortho, Magnifier Loupe
│       ├── panels.py                     # Resizable Files & Pages sidebar, Inspector & PickScaleDialog
│       ├── update_dialog.py              # In-app Auto-Updater dialog & download progress UI
│       └── main_window.py                # Multi-tab studio window, async workers & shortcuts
└── tests/
    ├── generate_sample_pdfs.py           # Synthetic construction drawing PDF generator
    ├── test_hatch_cleaner.py             # Solid hatch, outline preservation & raster stripping tests
    ├── test_dxf_exporter.py              # 1:1 metric scaling, $DIMLFAC=1.0 & OCG layer tests
    ├── test_progress.py                  # ETA estimator, Thin Lines & cancellation tests
    ├── test_updater.py                   # Auto-Updater manifest & SHA-256 verification tests
    └── test_ui_smoke.py                  # Headless PySide6 UI, multi-tab, Ortho & cache tests
```

---

## License

This project is licensed under the [MIT License](LICENSE).
