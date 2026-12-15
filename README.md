# CADFlow — Construction PDF Cleaner & 1:1 CAD Exporter

Ứng dụng Windows Desktop độc lập (**không cần cài AutoCAD**) dành cho kỹ sư xây dựng (Kiến trúc, Kết cấu, MEP):

- **Xóa thông minh Solid Hatch** trên bản vẽ PDF vector mà vẫn giữ nguyên đường viền tường/cột (`B`/`B*` → `S`), tự động bảo vệ chi tiết nhỏ (mũi tên dim, ký hiệu cao độ, chữ viết) và giữ nền trắng che chữ (White Wipeout) trong PDF sạch.
- **Scale chuẩn 1:1 (Hệ Mét: `mm` / `m`)**: Hỗ trợ cả chọn nhanh tỉ lệ chuẩn (`1:20`, `1:50`, `1:100`, `1:200`, `1:500`...) lẫn **Pick 2 Points** có bắt điểm vector (**Osnap + kính lúp**) cho các file PDF bị in *Fit to Page*.
- **Xuất song song 1 hoặc cả 2 định dạng**:
  - **Clean Vector PDF**: Giữ đúng **100% khổ giấy gốc** (A0/A1/A2/A3/A4), nguyên độ sắc nét vector, font chữ và cấu trúc nhiều trang.
  - **1:1 AutoCAD (`.DXF` R2018)**: Mở trực tiếp trong mọi phiên bản AutoCAD/BricsCAD/ZWCAD, giữ Layer PDF (OCG) / gom màu / 1 layer, nối `LWPOLYLINE`, nhận diện `CIRCLE`/`SPLINE`, giữ chữ `MTEXT` UTF-8 tiếng Việt.
- **Giao diện Antigravity Studio**: Đa Tab dự án (mỗi Tab nhớ vị trí Zoom/Pan/Chế độ xem riêng), xem trước trực tiếp **Original / Highlight Removed / Cleaned**, chuyển đổi giao diện **Dark / Light** và ngôn ngữ **EN / VI**, xử lý hàng loạt **Batch**.

---

## Chạy nhanh trên Windows (Khuyên dùng khi đồng bộ qua Google Drive)

Nháy đúp file **`run_app.bat`** — lần đầu tự tạo môi trường ảo `.venv` và cài thư viện, các lần sau mở thẳng cửa sổ app ngay lập tức (khi mã nguồn trên Google Drive được cập nhật, mở lại là có ngay bản mới không cần build lại `.exe`).

Hoặc chạy trực tiếp từ terminal (Python 3.10+):

```bash
pip install -r requirements.txt
python main.py
```

Có thể mở nhanh file PDF qua dòng lệnh hoặc kéo thả trực tiếp file/thư mục PDF vào cửa sổ phần mềm:

```bash
python main.py path/to/A-101_FloorPlan.pdf
```

---

## Đóng gói thành file `.exe` độc lập trên Windows

Chỉ cần chạy file `build_exe.bat` (nháy đúp hoặc chạy trong Command Prompt):

```bat
build_exe.bat
```

File chạy độc lập sẽ được xuất tại `dist\CADFlow\CADFlow.exe` (có thể nén toàn bộ thư mục `dist\CADFlow\` mang sang máy Windows khác chạy ngay không cần cài Python hay AutoCAD).

---

## Chạy bộ kiểm thử tự động (Automated Tests)

```bash
pytest -v
```
