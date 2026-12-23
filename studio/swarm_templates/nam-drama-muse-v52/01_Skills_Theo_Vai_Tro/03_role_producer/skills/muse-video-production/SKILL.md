---
name: muse-video-production
description: >-
  Quy trình quay clip thoại AI bằng Full Muse (`muse_driver.py`, tối đa 5 luồng cho 1 tập duy nhất sau khi đạt Gate 1 PASS), khóa miệng chống lip-bleed (`STRICT SILENCE LOCK ON ALL NON-SPEAKERS`), và hậu kiểm tự động bằng `faster-whisper` (chống lặp từ + giữ đuôi thoại `EOF >= 0.40s`). Kích hoạt khi `@producer` bắt đầu Giai đoạn 2 của một tập phim.
---

# Sản Xuất Clip AI Bằng Full Muse & Kiểm Định Whisper (`muse-video-production`)

## Nguyên Tắc Khóa Cứng

1. **Cổng Đầu Vào Bắt Buộc**: Chỉ chạy khi `output/<EP>/04_qc_reports/gate1_score.json` có `"verdict": "PASS"` (`score >= 95`, `hard_fails == []`).
2. **Đơn Tập — Tối Đa 5 Luồng (`Full Muse Single-Slot`)**: Chạy `ThreadPoolExecutor(max_workers=5)` gọi `muse_gen_video` cho **duy nhất 1 tập `<EP>`** tại một thời điểm; tuyệt đối không bắn song song nhiều tập gây nghẽn quota/HTTP 429.
3. **Bảo Mật `0%` Secret**: Đọc cấu hình API từ biến môi trường (`MUSE_API_BASE`, `MUSE_API_KEY`) hoặc tệp `muse-api.json` cục bộ (tạo từ `../../../../muse-api.example.json`); không ghi cứng key vào script hay prompt.
4. **Cách Ly Đầu Ra**: Mọi clip thô và nhật ký Whisper chỉ ghi vào `output/<EP>/03_production/clips_raw/` và `output/<EP>/03_production/forensic_whisper.json`.

## Quy Trình Thực Hiện

### Bước 1 — Kiểm Tra Gate 1 & Nạp Đầu Vào Chỉ Đọc
1. Đọc `output/<EP>/04_qc_reports/gate1_score.json` xác nhận `verdict == "PASS"`.
2. Đọc `output/<EP>/01_blueprint/episode_blueprint.json` để lấy `cast_ids`, `seat_lock`, `sfx_cues` và danh sách shot `S01..Sxx` (`dur`, `speaker` [mã `G0x_yy` hoặc `"SILENT"`], `dialogue`, `shot_size`, `camera_angle`, `eyeline`, `action`, `is_hook_source`), đối chiếu keyframe tương ứng tại `output/<EP>/02_keyframes/kf_<SID>.jpg`.

### Bước 2 — Áp Đặt Prompt Khóa Khẩu Hình (`STRICT SILENCE LOCK`)
Với **mọi shot có thoại (`speaker != "SILENT"`) hoặc có >= 2 nhân vật trong khung hình**, prompt gửi `muse-video` BẮT BUỘC tuân thủ 3 quy tắc:
1. Chỉ định duy nhất người nói mở miệng:
   - `"ONLY <Ten_Nguoi_Noi> (<vi_tri_trong_seat_lock>) opens mouth clearly and speaks in Northern/Southern Vietnamese with crisp visible lip-sync: \"<dialogue>\""`
2. Khóa câm tuyệt đối tất cả nhân vật còn lại (dựa theo `cast_ids` & `seat_lock`):
   - `"STRICT SILENCE LOCK ON ALL NON-SPEAKERS: <Danh_sach_nguoi_khong_noi> MUST keep their lips COMPLETELY CLOSED and STILL throughout the entire clip (0% mouth opening, 0% talking, 0% nodding-while-mouthing)."`
3. Khóa sạch âm thanh & hình ảnh nền:
   - `"NO camera cut, clean diegetic voice and natural room foley only, NO background music, NO text, NO watermark."`

### Bước 3 — Quay Song Song 5 Luồng Bằng `muse_driver.py`
1. Gọi `muse_gen_video(sid, vprompt, kf_jpg, duration_s, out_mp4)` từ `../../../../02_Cong_Cu_Va_Scripts/muse_driver.py` trong `ThreadPoolExecutor(max_workers=5)` (thời lượng hợp lệ `5..10` giây, khung `9:16`).
2. Các clip đã tồn tại và đạt `probe_clip(out_mp4)["duration"] >= 3.0` được tự động tái sử dụng để tiết kiệm quota; chỉ xóa riêng `clips_raw/<SID>_muse_raw.mp4` khi cần retake shot lỗi.

### Bước 4 — Quét `faster-whisper` Chống Lặp Từ & Đứt Đuôi Thoại (`EOF >= 0.40s`)
Ngay sau khi có clip thô, chạy `WhisperModel("small", device="cpu", compute_type="int8")` với `language="vi"`, `word_timestamps=True`, `vad_filter=True`, `condition_on_previous_text=False`:
1. **Kiểm tra lặp từ (`has_internal_repeat`)**: Quét `4-gram -> 1-gram` liền kề trong khoảng hở `<= 1.55s` (loại trừ từ láy tiếng Việt hợp lệ).
2. **Kiểm tra đuôi thoại cuối clip (`EOF speech-tail`)**: Tính `eof_tail = raw_dur - words[-1]["e"]`. Bắt buộc **`eof_tail >= 0.40s`** để tránh cắt cụt âm tiết cuối khi dựng J/L-Cut.
3. **Retake có chọn lọc**: Nếu `len(words) < 4` (với shot có thoại dài), hoặc `eof_tail < 0.40s`, hoặc lặp từ xảy ra sớm (`cut_pt < 2.2s`), xóa riêng `clips_raw/<SID>_muse_raw.mp4` và gọi `muse_gen_video` quay lại tối đa 2 lần. Nếu lặp từ nằm ở cuối clip sau khi câu đã trọn nghĩa (`cut_pt >= 2.2s`), cắt chốt `raw_dur = cut_pt` và kiểm tra lại `eof_tail`.
4. Lưu toàn bộ timestamp từng từ vào `output/<EP>/03_production/forensic_whisper.json`.

## Checklist Bắt Buộc Trước Khi Chuyển Sang Dựng Phim
- [ ] `gate1_score.json` đã xác nhận `PASS` trước khi quay.
- [ ] Tất cả shot `S01..Sxx` đều có tệp MP4 hợp lệ trong `output/<EP>/03_production/clips_raw/` (tối đa 5 luồng/tập).
- [ ] Mọi shot >= 2 người đều kèm `STRICT SILENCE LOCK ON ALL NON-SPEAKERS` trong prompt.
- [ ] `forensic_whisper.json` ghi nhận `0` lặp từ không xử lý được và mọi clip thoại đều có `raw_dur - we >= 0.40s`.
