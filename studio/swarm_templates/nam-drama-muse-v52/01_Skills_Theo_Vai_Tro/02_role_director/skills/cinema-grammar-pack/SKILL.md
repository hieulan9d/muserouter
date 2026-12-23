---
name: cinema-grammar-pack
description: Bộ 11 mô-đun ngôn ngữ điện ảnh, bố cục 3D 4 góc, góc máy cảm xúc, độ sâu trường ảnh, blocking Spielberg/Kurosawa, suspense Hitchcock/Chion, quy chuẩn prompt Flow và kiểm toán tiền kỳ 20 cổng dành riêng cho @director.
---

# Cinema Grammar Pack — Thư Viện Đạo Diễn Điện Ảnh (`11` Mô-Đun)

Thư viện tham chiếu độc quyền trong thư mục `02_role_director/skills/cinema-grammar-pack/`, được nạp theo nhu cầu (**Progressive Disclosure**) khi `@director` thiết kế góc quay, blocking, ánh sáng và kiểm toán 20 cổng.

## Danh Mục 11 Mô-Đun Thành Phần
1. [`cinema-shot-sizes`](./cinema-shot-sizes/SKILL.md): 9 cỡ cảnh (`EWS` → `ECU`) và tỷ lệ vàng `70–80% CU/ECU` + `20–30% WS/MLS`.
2. [`cinema-shot-framing-composition`](./cinema-shot-framing-composition/SKILL.md): 7 bố cục (`Clean/Dirty Single`, `Two-Shot`, `OTS`, `POV`, `Insert`) & chiều sâu trục Z `9:16`.
3. [`cinema-camera-angles`](./cinema-camera-angles/SKILL.md): 9 góc máy tâm lý (`Low`, `High`, `Dutch`, `Overhead 75°`, `Hip`, `Eye-Level`).
4. [`cinema-depth-of-field-focus`](./cinema-depth-of-field-focus/SKILL.md): 6 hệ DOF (`Shallow f/1.4–2.0`, `Deep Focus`, `Rack Focus`, `Split Diopter`).
5. [`cinema-9-shot-storytelling`](./cinema-9-shot-storytelling/SKILL.md): Công thức `9 Shot — 1 Câu Chuyện` (`2 EST + 2 WS + 2 MS + 2 CU + 1 Unique`).
6. [`cinema-advanced-visual-staging`](./cinema-advanced-visual-staging/SKILL.md): Bruce Block 7 trục, Blocking không cắt Spielberg/Kurosawa & 8 hệ Match-Cut.
7. [`cinema-suspense-subtext-audiovision`](./cinema-suspense-subtext-audiovision/SKILL.md): Hitchcock, Mackendrick Ammunition, Mamet×Kuleshov & Michel Chion Audio-Vision.
8. [`k4-chuyen-trong-nha-director`](./k4-chuyen-trong-nha-director/SKILL.md): Khóa gia phả `CHARACTER\` (`G01..G06`), quy chuẩn K4 & kiểm định continuity.
9. [`phim-ai-flow-prompt`](./phim-ai-flow-prompt/SKILL.md): Khóa `6` lớp continuity, kiểm tra trục `180°` / OTS Eyeline & auditor V50 (`G01..G20`).
10. [`blender-3d-ai-cinema`](./blender-3d-ai-cinema/SKILL.md): Dựng mặt bằng 3D 4 góc `BO-xA..D` chống teleport.
11. [`short-drama-cliffhanger-series-planner`](./short-drama-cliffhanger-series-planner/SKILL.md): Nhịp cao trào & điểm treo cliffhanger cho tập tách phần `60/120`.

## Quy Tắc Sử Dụng
- Chỉ đọc đúng mô-đun cần cho cảnh đang đạo diễn; ưu tiên `cinema_grammar_planner.py` và `director_master_breakdown_and_preshoot_auditor_v50.py` khi kiểm tra định lượng.
- Tuyệt đối không tạo/lưu `__pycache__/` hoặc `*.pyc` trong thư mục này trước khi commit Git.
