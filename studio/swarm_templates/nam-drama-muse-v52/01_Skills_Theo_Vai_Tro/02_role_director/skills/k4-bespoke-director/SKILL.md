---
name: k4-bespoke-director
description: Đạo diễn Keyframe 9:16 độc bản ("Phim nào ra phim đó") cho tập phim K4/Drama trên Muse: chuẩn bị 3 ảnh ref/nhân vật (face/body/2panel), bắn kf_Sxx.jpg qua muse_gen_keyframe, dựng Check_KFs.jpg và vượt Gate 1 (>=95/100); kích hoạt khi @director nhận episode_blueprint.json.
---

# K4 Bespoke Director — Đạo Diễn Keyframe Độc Bản (`02_keyframes/`)

## Nguyên Tắc Khóa Cứng
1. **Phim Nào Ra Phim Đó (`0%` Rập Khuôn)**: Đọc thẳng `hook_mode`, `setting`, `reveal_prop`, `seat_lock` từ `output/<EP>/01_blueprint/episode_blueprint.json`. Cấm tái sử dụng máy móc bảng shot của tập trước; mọi cú máy phải phục vụ đúng tâm lý và cách lộ vật chứng của tập hiện tại.
2. **Khóa Mặt Gốc `1:1` Bằng 3 Ảnh Ref/Nhân Vật**: Với mỗi mã trong `cast_ids` (`G01..G06`), chuẩn bị đủ 3 ảnh cắt chuẩn độ phân giải cao trong `output/<EP>/02_keyframes/cast_refs/`:
   - `<CODE>_face.jpg` (cận mặt `85mm` rõ mắt, tóc, khuyên tai/cổ áo).
   - `<CODE>_body.jpg` (toàn thân giữ đúng trang phục & tỷ lệ).
   - `<CODE>_2panel.jpg` (bảng 2 khung mặt + dáng để ghép đa nhân vật).
3. **Khóa Trục `180°`, Eyeline 2 Chiều & Chỗ Ngồi Cố Định (`seat_lock`)**:
   - Cảnh đối chất dùng `Low-Angle OTS` / `High-Angle Reverse OTS` có vai tiền cảnh mờ làm neo, hướng nhìn 2 chiều khớp 100% (cấm nhìn vào khoảng không).
   - Mọi cảnh toàn bàn (`Overhead 75°`, `Wide Master 28mm`) phải giữ đủ 100% nhân vật đang ngồi đúng vị trí `seat_lock` (`back_left`, `front_left`, `right`, `standing`).
4. **Nhân Quả Vật Lý & Đạo Cụ Sạch (`0%` Gibberish / Bàn Tay Lơ Lửng)**:
   - Nhân vật mới mang vật chứng phải đủ 3 keyframe liên hoàn: mở cửa bước vào cầm vật chứng → góc `45°` tự tay đặt lên bàn → reaction sững sờ.
   - Giấy tờ/hồ sơ chỉ dùng giấy trắng sạch tối đa `1` con dấu tròn đỏ + nét in xám mờ (`ZERO legible tiny text, ZERO gibberish paragraphs, ZERO Chinese characters`).
   - Người không nói trong shot phải mô tả rõ `mouth completely closed`.

## Quy Trình Thực Hiện
1. **Bước 1 — Đọc Blueprint & Chạy 20 Cổng Tiền Kỳ**:
   - Nạp `output/<EP>/01_blueprint/episode_blueprint.json`.
   - Hoàn tất audit `G01..G20` theo [phim-ai-20-gates](../phim-ai-20-gates/SKILL.md).
2. **Bước 2 — Chuẩn Bị `cast_refs/` (`face` / `body` / `2panel`)**:
   - Kiểm tra đủ 3 tệp ảnh `.jpg` cho từng nhân vật trong `cast_ids` từ kho `CHARACTER\` gốc.
3. **Bước 3 — Bắn Keyframe `kf_Sxx.jpg` qua `muse_gen_keyframe`**:
   - Dùng `muse_gen_keyframe(sid, prompt, ref_paths, out_jpg)` từ `../../../../02_Cong_Cu_Va_Scripts/muse_driver.py` (khung dọc `9:16` `1080×1920`, tông phim nhựa `Kodak Vision3 500T 2383`, sàn tối nâng `#16151C`, `0px` viền đen, `0%` chữ/watermark).
   - Khóa `ROOM_BASE` đồng nhất (màu tường, cửa sổ/hướng nắng Kelvin, mặt bàn, chén/đạo cụ).
   - Với shot `Sxx_CTA` (hoặc Part 1 cliffhanger cuối): chỉ đúng 1 nhân vật nhìn thẳng ống kính (`50mm f/1.8`), căn giữa tạo vùng an toàn `X=540`.
4. **Bước 4 — Dựng Bảng Đối Chứng `Check_KFs.jpg`**:
   - Ghép toàn bộ `kf_Sxx.jpg` theo thứ tự `S01..Sxx` thành 1 ảnh lưới rõ nhãn shot tại `output/<EP>/02_keyframes/Check_KFs.jpg`.
5. **Bước 5 — Nộp `@qc-auditor` Chấm Gate 1 & Xử Lý Retry (Tối Đa 2 Vòng)**:
   - Báo `@qc-auditor` kiểm tra `Check_KFs.jpg` + từng `kf_Sxx.jpg` + `episode_blueprint.json`.
   - Nếu `gate1_score.json` trả `FAIL`:
     - `Retry 1`: Chỉ tạo lại đúng `kf_Sxx.jpg` được chỉ định lỗi, giữ nguyên các shot đã đạt, xuất lại `Check_KFs.jpg`.
     - `Retry 2`: Đổi chiến thuật góc máy (ví dụ đổi góc `45°`, tách solo thay vì nhét 4 người, hạ/nâng cỡ cảnh) cho shot lỗi, xuất lại `Check_KFs.jpg`.
     - Quá 2 lần vẫn `FAIL` → dừng lại, báo `@coordinator` xin quyết định người dùng.

## Checklist Bắt Buộc Trước Khi Gửi Gate 1
- [ ] Đủ 3 tệp `face` / `body` / `2panel` cho 100% nhân vật trong `cast_ids`.
- [ ] Đủ 100% tệp `kf_<shot_id>.jpg` (`>45 KB`, `9:16`) khớp đúng số shot trong `episode_blueprint.json`.
- [ ] Đã kiểm tra `Check_KFs.jpg`: đúng mặt 1:1, đúng `seat_lock`, đúng `eyeline` 2 chiều, giấy tờ sạch không chữ rác, `0px` viền đen.
