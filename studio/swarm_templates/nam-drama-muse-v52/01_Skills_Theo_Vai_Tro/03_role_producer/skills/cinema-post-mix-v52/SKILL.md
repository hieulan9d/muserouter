---
name: cinema-post-mix-v52
description: >-
  Quy trình dựng phim & hòa âm điện ảnh V52 trong `output/<EP>/03_production/`: dựng linh hoạt theo 6 chế độ `hook_mode` của `episode_blueprint.json` (`0%` rập khuôn 1 mẫu), J-Cut/L-Cut, Silence Drop, màu Kodak 2383 Lifted (`0px` viền đen), mix 4 bus `-14.0 LUFS`, thẻ CTA căn giữa `X=540`, và xuất bộ ảnh kiểm định qua `video_qc_gate.py inspect`. Kích hoạt sau khi hoàn tất quay clip và `forensic_whisper.json`.
---

# Dựng Phim & Hòa Âm Điện Ảnh V52 (`cinema-post-mix-v52`)

## Nguyên Tắc Khóa Cứng

1. **`0%` Rập Khuôn 1 Mẫu Hook**: Bắt buộc đọc `hook_mode` từ `output/<EP>/01_blueprint/episode_blueprint.json` và dựng mở đầu theo đúng chiến lược đã duyệt trong **6 chế độ chuẩn**, tuyệt đối không ép mọi tập vào cùng 1 công thức cắt.
2. **An Toàn Khung Hình & Màu Phim (`0px` Viền Đen)**: Xuất chuẩn `1080×1920`, `30fps`, `SyncDelta = 0.0s`, `top_black_px = 0`, `bottom_black_px = 0`; thẻ CTA cuối phim căn giữa tuyệt đối **`X=540`** (`W <= 680px`, `Y2 <= 1542px`).
3. **Phát Hiện FFmpeg Linh Hoạt**: Tra cứu `ffmpeg` / `ffprobe` qua `FFMPEG_BIN` / `FFPROBE_BIN` hoặc `shutil.which(...)`. Ưu tiên `h264_nvenc` nếu máy có GPU NVIDIA; tự động chuyển `libx264` (`-preset medium -crf 18`) khi chạy trên máy không có NVENC.

## Quy Trình Thực Hiện

### Bước 1 — Ánh Xạ Hook Linh Hoạt Theo `hook_mode` (`episode_blueprint.json`)
Đọc `hook_mode`, `bgm_moods`, `sfx_cues`, `cta_question` và danh sách `shots` trong `episode_blueprint.json`, dựng phần mở đầu (`0..5.5s`) theo đúng 1 trong 6 chế độ sau:
1. **`IN_MEDIA_RES`**: Cắt thẳng vào nhịp xung đột đang diễn ra ở giữa/cuối truyện (có thoại + hành động rõ) -> cầu chuyển tối `#1E1D26` Lifted Bokeh (`0.60–0.70s`) -> vào `S01` (cấm phát lặp lại y nguyên cảnh Hook ngay tại `S01/S02`).
2. **`COLD_LINE_ECU`**: Mở ngay bằng cú cận đặc tả (`85mm/135mm ECU`) 1 câu thoại đinh gây chấn động kèm biểu cảm vi mô sắc nét -> cắt dứt sang `S01`.
3. **`HITCHCOCK_SECRET`**: Mở bằng cảnh lộ trước bí mật/"quả bom dưới gầm bàn" (vật chứng hoặc hành động lén lút mà nhân vật chính chưa biết) tạo căng thẳng chờ vỡ lẽ -> nối mượt vào `S01`.
4. **`CONFRONTATION_OPEN`**: Mở thẳng vào cuộc đối đầu trực diện 2 nhân vật (`OTS` / góc thấp-cao) với câu buộc tội hoặc thách thức trực tiếp, dẫn mạch liên tục hoặc chuyển nhịp sang bối cảnh dẫn truyện.
5. **`SILENT_CONTRAST`**: Mở `2.5–4.5s` bằng hành động tương phản câm có ngữ cảnh nhân vật đầy đủ + Foley hiện trường sắc nét (`0%` thoại, `0%` cảnh 2 bàn tay lơ lửng vô nghĩa) -> bật sang xung đột chính.
6. **`CLIMAX_FLASH_FORWARD`**: Nhá `2–3` nhát cắt ngắn tổng `3.5–5.5s` từ các shot có `"is_hook_source": true` ở đỉnh cao trào + phản ứng sững sờ -> cầu tối `#1E1D26` Lifted Bokeh -> quay về `S01` giải thích nguyên nhân (đảm bảo phần trích không lặp nguyên văn ở `S01/S02`).

### Bước 2 — Dựng Hình & Màu Phim Kodak 2383 Lifted (`0px` Viền Đen)
Tham khảo cấu trúc tại `../../../../02_Cong_Cu_Va_Scripts/swarm_episode_runner_template.py`:
1. **Khớp cửa sổ thoại (`calc_win`)**: Lấy `w0..we` từ `forensic_whisper.json` với `pad_pre = 0.35s`, `pad_post = 0.70–0.85s` (nới `pad_post` ở câu kết để `eof_tail >= 0.40s`).
2. **J-Cut / L-Cut**: Cắt gối tiếng trước/sau hình `0.12–0.18s` ở các cặp đối thoại `OTS` để mạch nói trôi tự nhiên, không bị khựng khung.
3. **Bộ lọc màu Kodak 2383 Lifted Floor**:
   - Đặt `eq=contrast=1.05:saturation=0.97,vignette=PI/7.0` **TRƯỚC** `curves=m='0/0.115 0.22/0.215 0.50/0.505 0.80/0.82 1/0.97':r='0/0.112 0.5/0.510 1/0.97':g='0/0.115 0.5/0.500 1/0.96':b='0/0.135 0.5/0.492 1/0.94',noise=alls=3:allf=t+u`.
   - Mọi lệnh `fade` chuyển tối bắt buộc khóa `color=#1E1D26` để không bao giờ tụt ngưỡng đen đáy.
4. **Thẻ CTA Căn Giữa `X=540`**:
   - Vẽ PNG RGBA bằng font `BeVietnamPro-Bold.ttf` / `BeVietnamPro-SemiBold.ttf` từ `../../../../03_Tai_Nguyen_Mau/fonts/`.
   - Đặt hộp trong vùng an toàn nửa dưới (`x0=210..870`, `W=660 <= 680`, `y0=1332..1508 <= 1542`, tâm `X=540`).
   - BẮT BUỘC kiểm chứng tệp PNG qua `../../../../02_Cong_Cu_Va_Scripts/safe_zone_9x16.py <cta_overlay.png>` đạt `"ok": true` trước khi ghép lên cảnh cuối.

### Bước 3 — Hòa Âm 4 Bus, Silence Drop & Chuẩn Hóa `-14.0 LUFS`
1. **4 Bus Độc Lập (`48kHz stereo`)**:
   - **Bus 1 (`Dialogue`)**: Thoại Native Audio đã chuẩn hóa RMS, high-pass `80Hz`, EQ rõ lời (`190Hz +1.2dB`, `3.2kHz +1.5dB`), nén nhẹ `acompressor` (`-19dB / 2.3:1`).
   - **Bus 2 (`Room Tone`)**: Nền phòng ấm sạch, liên tục qua các vết cắt tránh tụt chân không âm thanh.
   - **Bus 3 (`SFX / Foley`)**: Dùng đúng hiệu ứng tiết chế từ `../../../../03_Tai_Nguyen_Mau/sfx/` (`riser_cinematic`, `sub_impact_cinema`, `paper_slide`, `clock_tick_tock`), lọc chói `6.5kHz -3.2dB`.
   - **Bus 4 (`BGM` + Auto-Ducking)**: Nhạc nền từ `../../../../03_Tai_Nguyen_Mau/bgm/` tự động nén giảm âm lượng khi có thoại (`dlg_env > 0.015`).
2. **Randy Thom Silence Drop**: Ngắt sạch nhạc nền (`0.55–0.85s`) ngay trước cú lật kèo/tiết lộ vật chứng chính để cú thoại và Foley rơi xuống tạo điểm nhấn tối đa.
3. **Two-Pass Loudnorm `-14.0 LUFS`**: Chạy đo `loudnorm=I=-14.0:TP=-1.0:LRA=7:print_format=json` ở Pass 1 và áp dụng `linear=true` ở Pass 2; cắt/đệm đúng `total_samples` theo thời lượng video để giữ `av_sync_delta = 0.0s`.

### Bước 4 — Chạy `video_qc_gate.py inspect` & Xuất Đủ 5 Bảng Ảnh QC
1. Xuất tệp master tại `output/<EP>/03_production/finals/<EP>_final.mp4` và danh sách cắt `output/<EP>/03_production/cuts.json`.
2. Chạy trạm kiểm tra máy:
   ```powershell
   python -X utf8 "../../../../02_Cong_Cu_Va_Scripts/video_qc_gate.py" inspect "output/<EP>/03_production/finals/<EP>_final.mp4" --cuts-json "output/<EP>/03_production/cuts.json" --hook-end-sec <hook_end_sec> --out-dir "output/<EP>/03_production/qc_inspect"
   ```
3. Đảm bảo trong `output/<EP>/03_production/qc_inspect/` có đủ **5 bảng ảnh**:
   - `QC_FINAL_ALL_CUTS_FULL.jpg`
   - `QC_FINAL_ALL_CUTS_ZOOM.jpg`
   - `QC_SPEAKER_LIPSYNC_STRIP.jpg`
   - `QC_TRANSITION_PAIRS.jpg`
   - `QC_ENDCARD_6FRAMES_STRIP.jpg` (6 khung cuối: `total_dur - [7.8, 6.2, 4.1, 2.3, 1.0, 0.12]s`).
4. Nếu `video_qc_gate.py inspect` trả mã thoát `2` (`MACHINE_FAIL`), tự sửa ngay lỗi kỹ thuật (lặp từ, đứt đuôi, viền đen, lệch sync) trước khi bàn giao cho `@qc-auditor`.

## Checklist Bắt Buộc Trước Khi Bàn Giao `@qc-auditor`
- [ ] `hook_mode` được dựng đúng theo `episode_blueprint.json` (không lặp cảnh ở `S01/S02`).
- [ ] `safe_zone_9x16.py` xác nhận `cta_x540.png` đạt `ok: true` (`cx = 540`).
- [ ] `video_qc_gate.py inspect` trả `machine_status == "READY_FOR_VISUAL_SIGN_OFF"` (`-14.0 ± 0.5 LUFS`, `0px` viền đen, `SyncDelta <= 0.12s`, `0` lặp từ, `0` đứt chữ).
- [ ] Đủ 5 bảng ảnh QC trong `output/<EP>/03_production/qc_inspect/`.
