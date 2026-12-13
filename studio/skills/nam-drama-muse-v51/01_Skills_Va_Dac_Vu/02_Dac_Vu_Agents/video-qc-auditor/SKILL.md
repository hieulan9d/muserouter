---
name: video-qc-auditor
description: Quy trình chuẩn chạy Trạm Kiểm Duyệt Video Độc Lập (video_qc_gate.py + subagent video-qc-auditor) cho mọi dự án video trước khi bàn giao. Kích hoạt bắt buộc ở bước nghiệm thu cuối của mọi dự án Phim AI, TVC, Talking-Head, CapCut, HyperFrames và Remotion.
---

# Quy Trình Kiểm Duyệt Thành Phẩm Video Toàn Hệ Thống (`video-qc-auditor`)

Mọi tệp video `.mp4` xuất Final đều bị khóa cứng bởi Lifecycle Hook `PreToolUse` (`video-qc-gate`) cho đến khi vượt qua đầy đủ 3 bước nghiệm thu độc lập dưới đây:

## Bước 1: Chạy Máy Quét Kỹ Thuật & Tách 100% Cú Cắt (`video_qc_gate.py inspect`)
Chạy công cụ trung tâm trên chính tệp `.mp4` vừa render xong:
```powershell
& "D:\AI\full studio\voice-studio\.venv\Scripts\python.exe" -X utf8 "D:\AI\full studio\edit\canvas-tools\video_qc_gate.py" inspect "<duong_dan_final.mp4>" --hook-end-sec <giay_ket_thuc_hook_neu_co> --out-dir "<thu_muc_qc>"
```
- Nếu lệnh trả mã lỗi `exit 2` (`MACHINE_FAIL` do lặp từ Whisper, đứt chữ cuối file, lệch Audio/Video hoặc viền đen thừa): **bắt buộc sửa/cắt/quay lại và render lại ngay**, không được chuyển sang Bước 2.

## Bước 2: Gọi Subagent Độc Lập `video-qc-auditor` Soi 100% Ô Hình & Logic
Gọi `invoke_subagent` với `TypeName: "video-qc-auditor"`, truyền rõ:
1. Đường dẫn tệp `<final.mp4>` và `<final.mp4>.qc_audit.json`.
2. Đường dẫn 3 bảng ảnh `QC_FINAL_ALL_CUTS_FULL.jpg`, `QC_FINAL_ALL_CUTS_ZOOM.jpg` và **`QC_TRANSITION_PAIRS.jpg`** (`[Khung cuối cảnh N | Khung đầu cảnh N+1]` cho 100% ranh giới cắt, không được dùng bảng rút gọn!).
3. Đường dẫn ảnh sản phẩm thật (`SKU_REF`, nếu video có sản phẩm) và tóm tắt đường dây kịch bản để kiểm tra:
   - `0%` hộp trắng giả / hộp sai màu / nắp nhựa sai thiết kế;
   - `0%` hộp sản phẩm lòi ra ở cảnh không cần sản phẩm;
   - **Hook mở đầu đầy đủ ý nghĩa (`3.5–5.5s`)**: trích từ cao trào kịch tính có thoại + phản ứng rõ (`0%` cảnh tay cầm giấy câm vô nghĩa trong Hook, `0%` phát lại y nguyên cảnh Hook ngay 3s sau đó);
   - **Khóa Eyeline & Chuỗi Nhân Quả Vật Lý (`QC_TRANSITION_PAIRS.jpg`)**: cảnh đối thoại có hướng nhìn/OTS khớp 2 chiều (`0%` nhìn khoảng không vô định), nhân vật mới phải mở cửa bước vào cầm sẵn vật chứng -> góc `45°` tự tay đặt/mở vật chứng trên bàn trước mặt mọi người -> cảnh phản ứng sững sờ (`0%` 2 bàn tay lơ lửng giơ giấy trên bàn trống);
   - **Đủ góc máy cảm xúc điện ảnh ("Phim nào ra phim đó", `0%` rập khuôn 1 công thức)**, khớp `1:1` mặt gốc `CHARACTER\`, và **khóa cố định chỗ ngồi nhân vật xuyên suốt (`0%` nhân vật đang ngồi ở bàn tự biến mất hoặc bị zoom khuất khỏi biên khung ở cảnh `Overhead` / `Wide Master` / 6 khung Endcard)**;
   - `0%` lặp từ, `0%` đứt chữ.

## Bước 3: Ký Chứng Nhận `.qc_pass.json` & Đồng Bộ Sang Drive/Local
- Khi `video-qc-auditor` xác nhận `PASS` và ký `<local_final.mp4>.qc_pass.json`, dùng `copy-cert` hoặc `final_delivery.py` để đồng bộ `.qc_pass.json` đi kèm tệp `.mp4` sang thư mục Kênh trên Google Drive, `04_Videos_Final` và `XUẤT CAPCUT`, sau đó mới gọi `show_file_location_card`.

