---
name: qc-sign-and-4way-sync
description: >-
  Quy trình hậu kiểm bàn giao của `@ops` sau khi Gate 2 đạt PASS >= 95: ký `.qc_pass.json` (`video_qc_gate.py sign`), đồng bộ 4 đích xác thực `SHA256` (`copy-cert`), cập nhật `SERIES_VARIETY_LEDGER.json` (`variety_ledger_tool.py record`), tạo bản preview `540x960` + HTML player trong `output/<EP>/05_delivery/`, và báo `@coordinator [done]` mở khóa tập tiếp theo.
---

# Ký Chứng Nhận QC, Đồng Bộ 4 Đích & Cập Nhật Sổ Series (`qc-sign-and-4way-sync`)

## Nguyên Tắc Khóa Cứng

1. **Chỉ Chạy Sau Gate 2 `PASS >= 95`**: Xác minh `output/<EP>/04_qc_reports/gate2_score.json` có `"verdict": "PASS"`, `"score" >= 95`, và `"hard_fails": []`.
2. **Toàn Vẹn Byte `100%` (`SHA256` Parity)**: Mọi bản sao tại 4 đích đều phải vượt qua `video_qc_gate.py copy-cert` (so khớp cả `file_size` lẫn `sha256_head_tail` với tệp gốc đã kiểm duyệt).
3. **`0%` Git Push Tự Động & `0%` Rác**: Không đưa tệp tạm dựng vào `05_delivery/`; không tự ý `git push`.

## Quy Trình Thực Hiện 5 Bước

### Bước 1 — Xác Minh Gate 2 & Ký Chứng Nhận `.qc_pass.json`
1. Đọc `output/<EP>/04_qc_reports/gate2_score.json` xác nhận `PASS >= 95` và `0` hard fail; lấy chuỗi `summary_notes_for_sign` (`>= 30` ký tự).
2. Chạy lệnh ký chứng nhận trên tệp gốc `output/<EP>/03_production/finals/<EP>_final.mp4`:
   ```powershell
   python -X utf8 "../../../../02_Cong_Cu_Va_Scripts/video_qc_gate.py" sign "output/<EP>/03_production/finals/<EP>_final.mp4" --verdict PASS --auditor "qc-auditor" --notes "<summary_notes_for_sign_tu_gate2_score>"
   ```

### Bước 2 — Đồng Bộ 4 Đích & Khớp Chứng Nhận `copy-cert`
Sao chép nguyên vẹn tệp `<EP>_final.mp4` sang đủ **4 đích bàn giao chuẩn** và chạy `copy-cert` cho từng đích để kiểm chứng `SHA256` + cấp chứng nhận đồng bộ:
1. **Đích 1 (Gói Giao Hàng Tập)**: `output/<EP>/05_delivery/<EP>_final.mp4`
2. **Đích 2 (Kho Thành Phẩm Cục Bộ)**: `<STUDIO_ROOT>/04_Videos_Final/<EP>_final.mp4`
3. **Đích 3 (Thư Mục Xuất Dựng)**: `<STUDIO_ROOT>/XUẤT CAPCUT/<EP>_final.mp4`
4. **Đích 4 (Thư Mục Kênh Google Drive)**: `<DRIVE_CHANNEL_DIR>/<EP>_final.mp4` *(nếu máy đang kết nối Drive; nếu chạy offline thì ghi nhận rõ trạng thái chờ đồng bộ cho Đích 4)*

Với mỗi đích `<dst_mp4>`, chạy:
```powershell
python -X utf8 "../../../../02_Cong_Cu_Va_Scripts/video_qc_gate.py" copy-cert "output/<EP>/03_production/finals/<EP>_final.mp4" "<dst_mp4>"
```
*(Nếu `copy-cert` báo `Byte tệp đích không khớp`, sao chép lại tệp và kiểm tra ổ đĩa ngay lập tức).*

### Bước 3 — Cập Nhật `SERIES_VARIETY_LEDGER.json`
Ghi nhận tập đã hoàn thành vào sổ đa dạng để khóa chống lặp `hook_mode`, `setting`, `reveal_prop` cho 2 tập tiếp theo:
```powershell
python -X utf8 "../../../../02_Cong_Cu_Va_Scripts/variety_ledger_tool.py" record --ledger "SERIES_VARIETY_LEDGER.json" --blueprint "output/<EP>/01_blueprint/episode_blueprint.json" --score <gate2_score> --final-mp4 "output/<EP>/05_delivery/<EP>_final.mp4"
```

### Bước 4 — Tạo Preview `540×960` & Trình Phát `player.html`
1. Render bản xem nhanh nhẹ (`< 10 MB`, `540×960`, `h264`, `aac 128k`, `-movflags +faststart`) tại `output/<EP>/05_delivery/<EP>_preview_540x960.mp4`:
   ```powershell
   ffmpeg -y -v error -i "output/<EP>/05_delivery/<EP>_final.mp4" -vf "scale=540:960:flags=lanczos" -c:v libx264 -preset fast -crf 23 -c:a aac -b:a 128k -movflags +faststart "output/<EP>/05_delivery/<EP>_preview_540x960.mp4"
   ```
2. Tạo tệp `output/<EP>/05_delivery/player.html` nhúng `<video controls playsinline src="<EP>_preview_540x960.mp4">` kèm thông tin tóm tắt tập phim (`EP`, điểm Gate 1/Gate 2, `hook_mode`, `SHA256`).
3. Lưu tệp biên bản `output/<EP>/05_delivery/delivery_manifest.json` ghi rõ `sha256_head_tail`, `file_size`, trạng thái 4 đích, đường dẫn preview và `ledger_updated: true`.

### Bước 5 — Gửi Tín Hiệu Mở Khóa Hàng Đợi Cho `@coordinator`
- Đăng thông báo kết thúc tập lên bảng swarm:
  `@coordinator [done] <EP> DELIVERED — Gate 2 PASS <score>/100 | SHA256=<sha12> | 4-way sync OK | Ledger updated | Preview 540x960 & player.html ready. Sẵn sàng mở khóa tập tiếp theo.`

## Checklist Bắt Buộc Trước Khi Báo `@coordinator [done]`
- [ ] `gate2_score.json` xác nhận `PASS` (`score >= 95`, `0` hard fail).
- [ ] Đã chạy `video_qc_gate.py sign` và `copy-cert` xác minh `SHA256` cho các đích đồng bộ.
- [ ] `variety_ledger_tool.py record` đã cập nhật `SERIES_VARIETY_LEDGER.json`.
- [ ] Đã tạo `540x960` preview MP4, `player.html`, và `delivery_manifest.json` trong `output/<EP>/05_delivery/`.
