# Hướng Dẫn Chi Tiết Làm Phim AI Chuẩn Nam Drama / K4 Bằng Muse (V51)

Tài liệu hướng dẫn từng bước mang trọn bộ skill, công cụ và tài nguyên mẫu sang máy mới để sản xuất ra phim dọc `9:16` (`1080×1920`, `-14.0 LUFS`, `0px` viền đen, `100%` khớp khẩu hình & đường dây câu chuyện).

---

## Bước 1 — Cài Đặt Môi Trường & Cấu Hình API

1. **Cài Python 3.10+** và các gói phụ thuộc:
   ```bash
   pip install -r "skill tạo video nam drama muse/requirements.txt"
   ```
2. **Cài FFmpeg & FFprobe** (thêm vào `PATH` hệ thống; kiểm tra bằng `ffmpeg -version` và `ffprobe -version`).
3. **Cấu hình Muse API**:
   - Sao chép `muse-api.example.json` thành `muse-api.json` cùng thư mục chạy (hoặc đặt biến môi trường `MUSE_API_BASE` và `MUSE_API_KEY`).
   - Tuyệt đối không đưa khóa API thật lên Git.
4. **Nạp Bộ Skill vào AI Agent (nếu dùng Antigravity / Claude / Codex)**:
   - Copy các thư mục trong `01_Skills_Va_Dac_Vu/` vào thư mục cấu hình skills/agents tương ứng của bạn (`plugins/` hoặc `.agents/skills/`).

---

## Bước 2 — Chuẩn Bị Kho Ảnh Tham Chiếu Nhân Vật (`cast_refs_hq/`)

Để AI giữ đúng mặt nhân vật xuyên suốt 100% các cảnh (`0%` biến dạng thành người lạ), mỗi nhân vật cần **3 ảnh cắt sạch nền** từ ảnh Master của bạn:
- `<MA_NV>_face.jpg`: Crop cận mặt `85mm` (từ đỉnh đầu đến cổ, khung đứng).
- `<MA_NV>_body.jpg`: Crop dáng/trang phục nhân vật.
- `<MA_NV>_2panel.jpg`: Ghép ngang `[Ảnh mặt | Ảnh dáng]` để truyền gọn khi cần nhiều nhân vật trong cùng 1 cảnh (Muse cho phép tối đa `4` ảnh ref mỗi keyframe).

> **Mẹo khóa vị trí ngồi (`SEAT_LOCK`)**: Với cảnh có 3–4 người quanh bàn, ghi rõ ai ở `front-left`, `back-left`, `right`, `standing` trong prompt mọi cảnh để các góc máy đối lập không bị đảo ghế.

---

## Bước 3 — Đạo Diễn Kịch Bản & Tạo Keyframe `9:16` (`Stage 1`)

1. Tham khảo quy trình 8 tầng · 20 cổng trong `01_Skills_Va_Dac_Vu/03_Kho_Mo_Dun_Lam_Phim/phim-ai-flow-prompt/`.
2. Tham khảo file mẫu `02_Cong_Cu_Va_Scripts/stage1_m01_bespoke_kfs.py`:
   - Thay đường dẫn import sang `from muse_driver import muse_gen_keyframe`.
   - Cập nhật `CAST_DIR`, `OUT_DIR`, mô tả không gian `ROOM_BASE` và danh sách `KFS` (`S01..S09_CTA`) theo kịch bản riêng của tập phim mới.
   - Đảm bảo đủ cầu nối nhân quả: nếu có nhân vật mới bước vào mang giấy tờ/tang vật, bắt buộc có 3 keyframe liên hoàn:
     1) Góc nhìn từ trong ra cửa kính thấy người đó **đang bước vào cầm sẵn vật chứng**;
     2) Góc 45° rộng nhìn **người đó đang đặt vật chứng xuống bàn cạnh đồ vật bối cảnh** (như chén thuốc/ly trà), **không để 2 bàn tay lơ lửng vô chủ**;
     3) Góc phản ứng đúng vị trí chỗ ngồi của người tiếp nhận.
3. Chạy `python stage1_m01_bespoke_kfs.py` -> xuất ra bảng tổng hợp `Check_M01_Bespoke_9KFs.jpg`.
4. **Bắt buộc tự soi bằng mắt từng keyframe trước khi quay video**:
   - Đúng mặt nhân vật chưa? Có bị đảo chỗ ngồi trái/phải không?
   - Chữ trên đạo cụ giấy tờ có bị AI viết sai chính tả/ký tự lạ không? Nếu lỗi, sửa prompt và xóa riêng `kf_Sxx.jpg` bị lỗi để chạy lại đúng 1 ảnh đó.

---

## Bước 4 — Quay Clip Song Song 5 Luồng, Kiểm Whisper & Dựng Master (`Stage 2 & 3`)

Tham khảo file mẫu `02_Cong_Cu_Va_Scripts/stage2_and_3_m01_bespoke.py`:
1. Chỉnh import sang `from muse_driver import muse_gen_video, probe_clip` và trỏ `BGM_DIR`, `SFX_DIR`, `QC_GATE`, font `BeVietnamPro` tới `03_Tai_Nguyen_Mau/` (lưu ý nếu máy không có GPU NVIDIA hãy đổi `h264_nvenc` sang `libx264`).
2. **Quy tắc khóa khẩu hình chống Lip-Bleed**:
   - Trong mỗi clip thoại có từ 2 người trở lên, bắt buộc ghi rõ: **`ONLY <Tên người nói> opens mouth and speaks... STRICT SILENCE LOCK: all other people MUST keep their lips COMPLETELY CLOSED`**.
3. **Chốt chặn tự động bằng `faster-whisper`**:
   - Script tự động kiểm tra từng clip sau khi Muse tải xong: nếu phát hiện lặp từ (`has_internal_repeat`) hoặc cắt cụt cuối câu (`raw_dur - words[-1]["e"] < 0.40s`), hệ thống tự xóa và quay lại riêng cảnh đó.
4. **Cấu trúc dựng Master chuẩn V51**:
   - **Climax Hook (`0–5.5s`)**: Chọn đoạn cao trào có người nói rõ + biểu cảm sốc (tuyệt đối không dùng cảnh tay cầm giấy câm, không lặp lại ngay ở `S01/S02`) -> qua cầu chuyển tối `#1E1D26` Lifted Bokeh `0.65s` -> mới vào `S01`.
   - **Nhịp dựng & Âm thanh**: J-Cut / L-Cut (`0.12–0.18s`), ngắt sạch nhạc nền ở `Silence Drop` (`~0.8s`) ngay trước cú lật kèo `S06`, màu phim `Kodak 2383 Lifted` (`0px` viền đen), mix 4 bus (Thoại + Room Tone + SFX + BGM tự ducking) chuẩn hóa 2-pass `-14.0 LUFS`.
   - **Thẻ CTA cuối phim**: Đặt đúng tâm ngang `X=540`, chiều rộng hộp `<=680px`, mép dưới `<=1542px` để né toàn bộ giao diện TikTok/Reels.

---

## Bước 5 — Kiểm Duyệt Độc Lập Bằng `video_qc_gate.py` & Nghiệm Thu Cuối

1. Chạy lệnh kiểm tra máy:
   ```bash
   python 02_Cong_Cu_Va_Scripts/video_qc_gate.py inspect "<duong_dan_final.mp4>" --cuts-json "<cuts.json>" --hook-end-sec 6.27 --out-dir "./qc_inspect"
   ```
2. Mở và soi trực tiếp **cả 4 bảng ảnh** được xuất ra trong `qc_inspect/`:
   - `QC_FINAL_ALL_CUTS_FULL.jpg` & `QC_FINAL_ALL_CUTS_ZOOM.jpg`: soi tạo hình nhân vật, chữ CTA, đạo cụ.
   - `QC_SPEAKER_LIPSYNC_STRIP.jpg`: soi dải 4 khung hình tại mỗi câu thoại — **người nói phải mở miệng đúng câu, những người còn lại ngậm kín môi (`0%` lip-bleed)**.
   - `QC_TRANSITION_PAIRS.jpg`: soi từng cặp `[Khung cuối cảnh N | Khung đầu cảnh N+1]` — kiểm tra hướng nhìn (`Eyeline`) và mạch nhân quả vật lý.
   - `QC_ENDCARD_6FRAMES_STRIP.jpg`: kiểm tra độ rõ & vùng an toàn của thẻ CTA ở 6 giây cuối.
3. Nếu phát hiện lỗi ở 1 cảnh nào, **chỉ xóa đúng clip/keyframe của cảnh đó** và quay lại rồi ráp tiếp; không chấp nhận lỗi rập khuôn.
4. Khi mọi kiểm tra đạt `100%`, ký chứng nhận `PASS`:
   ```bash
   python 02_Cong_Cu_Va_Scripts/video_qc_gate.py sign "<duong_dan_final.mp4>" --verdict PASS --auditor "video-qc-auditor" --notes "<Mo ta chi tiet ket qua soi tung bang anh va am thanh (>=30 ky tu)>"
   ```
