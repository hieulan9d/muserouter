---
name: phim-ai-20-gates
description: Kiểm toán tiền kỳ 20 cổng (G01..G20) trước khi chụp keyframe để chặn cảnh phẳng, nhảy trục 180 độ, sai eyeline, lặp góc Eye-Level, rơi nhân vật khỏi ghế và lỗi thương hiệu/BGM; kích hoạt trong Bước 1 của @director trước khi gọi muse_gen_keyframe.
---

# Kiểm Toán Tiền Kỳ 20 Cổng (`G01..G20`) Trước Khi Chụp Keyframe

## Nguyên Tắc Khóa Cứng
1. **Không Vượt 20 Cổng = Cấm Chụp Keyframe**: `@director` bắt buộc rà đủ `G01..G20` trên `output/<EP>/01_blueprint/episode_blueprint.json` trước khi gọi `muse_gen_keyframe`.
2. **Dùng Công Cụ Trong `cinema-grammar-pack/`**: Kết hợp `director_master_breakdown_and_preshoot_auditor_v50.py` trong `../cinema-grammar-pack/phim-ai-flow-prompt/scripts/` cùng bộ ngữ pháp điện ảnh `cinema-shot-sizes`, `cinema-camera-angles`, `cinema-advanced-visual-staging`, `cinema-suspense-subtext-audiovision`.

## Bảng 20 Cổng Kiểm Toán Tiền Kỳ (`G01..G20`)
- **12 Cổng Nền (`G01..G12`)**:
  - `G01` **McKee Scene Turn**: Mỗi cảnh phải có dịch chuyển cực cảm xúc (`Charge In → Charge Out`), cấm cảnh phẳng.
  - `G02` **Chống Result Direction**: Không dùng tính từ rỗng (*buồn, tức, khóc to*); phải đổi thành hành vi vật lý + nhịp cơ mặt + hơi thở (Judith Weston).
  - `G03` **Nhịp Lip-Sync `<= 2.75 từ/s`**: Đếm từ thoại trên `dur` từng shot; vượt ngưỡng phải tách shot hoặc báo `@showrunner` rút gọn trước khi quay.
  - `G04` **Mandatory Reaction Shot**: Mọi biến cố/tiết lộ vật chứng đều có shot phản ứng cận mặt (`0.8–1.5s` lúc dựng) của nhân chứng.
  - `G05` **Chống Teleport Nhân Quả**: Nhân vật mới/vật chứng mới đủ chuỗi `mở cửa bước vào cầm sẵn` → `đặt lên bàn 45°` → `phản ứng`.
  - `G06` **Không Gian 3D 4 Góc (`BO-xA..D`)**: Cấm dùng lại 1 nền chụp chính diện cho góc quay ngược chiều `180°`.
  - `G07` **Khóa Trục `180°` & Eyeline 2 Chiều**: Cảnh đối đáp OTS nhìn đúng vai đối diện (`left <-> right`), tuyệt đối không nhìn ra khoảng không.
  - `G08` **Chiều Sâu Trục Z 3 Lớp (`9:16`)**: Tiền cảnh mờ (vai/cửa/đạo cụ `20–30%`) + Trung cảnh mắt vùng `Y=28%–44%` + Hậu cảnh có chiều sâu.
  - `G09` **Sạch Prompt Video AI (`0%` BGM)**: Tuyệt đối không đưa từ khóa nhạc nền/BGM vào prompt sinh ảnh/video (chỉ cài foley hiện trường).
  - `G10` **Giới Hạn Cụm/Shot & Neo Đuôi**: Shot `dur` thuộc `5..10s`, có trạng thái kết rõ ràng (tail anchor) tránh AI bịa động tác thừa.
  - `G11` **Khóa Thương Hiệu & Gia Phả (`0%` Veo · K4 `G01..G06` · Chống Hộp Giả)**: Đúng vai gia phả (`Bà Hạnh G01_03` vai mẹ chồng cay nghiệt), không có `SKU_REF` thì khóa bàn trống sạch.
  - `G12` **Đồng Nhất Kelvin & Đạo Cụ Liên Cảnh**: Không nhảy nhiệt độ màu (`4800K` ấm xuyên suốt trừ khi có động cơ bật/tắt đèn), giữ nguyên bát/giấy/dấu qua từng shot.
- **8 Cổng Nâng Cao (`G13..G20`)**:
  - `G13` **Bruce Block Visual Arc**: Đường cong `Affinity (2–4)` ↔ `Contrast (8–10)` tăng tiến rõ, không phẳng đều.
  - `G14` **Mackendrick Exposition as Ammunition**: Không nhồi thoại kể lể giải thích quá khứ; lời thoại là đòn tấn công/tự vệ.
  - `G15` **Michel Chion Audio-Vision Tiền Kỳ**: Định vị sẵn `sfx_cues` (*Synchresis*, *Acousmêtre*, tiếng đồng hồ/giấy/va chạm), `0%` BGM trong prompt tạo hình.
  - `G16` **Match-Cut & 9-Shot Bridge**: Khi đổi bối cảnh hoặc nhảy thời gian phải chỉ định cầu nối thị giác/hành động (`action_match`, `eye_trace_lock`, `sonic_match`).
  - `G17` **Moment Before & Status Seesaw**: Nhân vật vào khung đang làm dở hành động (không đứng đơ chờ nói), đảo cán cân quyền lực tại cao trào.
  - `G18` **Sơ Đồ Ánh Sáng DP**: Khóa tỷ lệ Key:Fill (`2:1`–`4:1` ấm đời thường ↔ `6:1`–`8:1` cao trào), giữ mắt có catchlight.
  - `G19` **Đối Chiếu Variety & Hook Mode**: Khớp đúng 1 trong 6 `hook_mode` trong `episode_blueprint.json` và không lặp khuôn tập trước.
  - `G20` **Đa Dạng Góc Cảm Xúc & Khóa Chỗ Ngồi (`seat_lock`)**: Cấm lặp `> 2` cảnh `Eye-Level` liên tiếp; mọi cảnh toàn bàn (`Overhead` / `Wide Master`) phải đủ 100% nhân vật ngồi đúng ghế trong `seat_lock` và khóa tĩnh chân máy (`STATIC LOCKED-OFF TRIPOD`).

## Quy Trình Thực Hiện
1. Chạy kiểm toán tự động (khi dùng JSON tương thích V50):
   ```powershell
   python -X utf8 "../cinema-grammar-pack/phim-ai-flow-prompt/scripts/director_master_breakdown_and_preshoot_auditor_v50.py" --self-test
   ```
2. Đối chiếu `output/<EP>/01_blueprint/episode_blueprint.json` qua đủ 20 cổng `G01..G20` (tính sẵn tỷ lệ `70–80% CU/ECU` + `20–30% WS/MLS`).
3. Chỉ khi đủ 20/20 cổng đạt chuẩn mới chuyển sang bước chụp `kf_Sxx.jpg` trong [k4-bespoke-director](../k4-bespoke-director/SKILL.md).

## Checklist Trước Khi Bắn Keyframe
- [ ] `0` lỗi lặp `>2` góc `Eye-Level` liên tiếp (`G20`).
- [ ] `100%` cảnh đối thoại khóa trục `180°` + eyeline 2 chiều (`G07`).
- [ ] Đủ chuỗi nhân quả vật chứng (`Walk-In` → `45° Placement` → `Reaction`) (`G05`).
- [ ] Đủ `seat_lock` trong mọi cảnh toàn bàn và sạch từ khóa BGM (`G09`, `G20`).
