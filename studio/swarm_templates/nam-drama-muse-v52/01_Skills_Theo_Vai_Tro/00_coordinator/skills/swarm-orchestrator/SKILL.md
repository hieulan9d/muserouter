---
name: swarm-orchestrator
description: Điều phối hàng đợi FIFO đơn luồng (Single-Slot Muse Lock) cho chuỗi nhiều tập phim K4/Drama từ khâu blueprint, keyframe, Gate 1, production, Gate 2 đến ops delivery; kích hoạt khi @coordinator tiếp nhận lô sản xuất 1 hoặc nhiều tập phim.
---

# Swarm Orchestrator — Điều Phối Chuỗi Tập Phim Đơn Luồng A–Z

## Nguyên Tắc Khóa Cứng
1. **Single-Slot Muse Lock (`1` tập / lượt)**: Tuyệt đối không chạy song song 2 tập phim để bảo vệ hạn mức & ổn định API Muse (`429/502`), giữ sạch sổ cái chống lặp `SERIES_VARIETY_LEDGER.json`.
2. **Không Tự Làm Thay Role Khác (`0%` Code/Render)**: `@coordinator` chỉ đọc trạng thái, giữ hàng đợi FIFO, kiểm tra điều kiện chuyển giai đoạn và xử lý leo thang khi vượt `2` lần sửa.
3. **Bắt Buộc Qua Đủ 2 Cổng QC Độc Lập**: Không cho phép `@producer` chạy khi chưa có `gate1_score.json` (`PASS >= 95`); không cho phép `@ops` bàn giao khi chưa có `gate2_score.json` (`PASS >= 95`).

## Quy Trình Thực Hiện
1. **Bước 1 — Khởi tạo Hàng Đợi FIFO & Sổ Cái Series**:
   - Nhận danh sách tập từ người dùng (ví dụ `M01, M02, M03, M04`), đưa vào hàng đợi FIFO.
   - Đảm bảo `SERIES_VARIETY_LEDGER.json` đã được khởi tạo qua `../../../../02_Cong_Cu_Va_Scripts/variety_ledger_tool.py init <SERIES_VARIETY_LEDGER.json>` (nếu là series mới).
   - Nếu `@showrunner` tách tập dài (`> 120s` hoặc `2` cao trào) thành `Part 1` & `Part 2`, chèn tuần tự `<EP>_P1` rồi ngay sau đó là `<EP>_P2` vào đầu hàng đợi FIFO.
2. **Bước 2 — Cấp Khóa Single-Slot & Khởi Động Tập `N`**:
   - Giao `@showrunner` kèm `episode_id`, ý tưởng gốc, đường dẫn `SERIES_VARIETY_LEDGER.json`, và chỉ dẫn xuất `output/<EP>/01_blueprint/episode_blueprint.json`.
   - Theo dõi chuỗi bàn giao đúng thứ tự:
     - `@showrunner` (`01_blueprint/` + `variety_ledger_tool.py check` PASS) → `@director` (`02_keyframes/`)
     - `@director` (`kf_Sxx.jpg` + `Check_KFs.jpg`) → `@qc-auditor` (**Gate 1**)
     - `@qc-auditor` (Gate 1 `PASS >= 95`) → `@producer` (`03_production/`)
     - `@producer` (`video_qc_gate.py inspect` + `QC_TRANSITION_PAIRS.jpg`) → `@qc-auditor` (**Gate 2**)
     - `@qc-auditor` (Gate 2 `PASS >= 95`) → `@ops` (`05_delivery/` + `SHA256` + `variety_ledger_tool.py record`)
3. **Bước 3 — Xử Lý Lỗi & Leo Thang (`Max 2 Retries`)**:
   - Khi Gate 1 hoặc Gate 2 trả `FAIL` với `retry_count <= 2`: giám sát đúng luồng quay vòng (`Gate 1 FAIL` → `@director`; `Gate 2 FAIL` do keyframe/mặt/bối cảnh → `@director` hoặc do dựng/thoại/SFX → `@producer`).
   - Khi `@qc-auditor` báo đã quá **2 lần sửa** (`retry_count >= 2` vẫn `FAIL`): khóa hàng đợi, tổng hợp rõ nguyên nhân từ `04_qc_reports/`, hỏi ý kiến người dùng trước khi quyết định tiếp tục hay bỏ qua tập lỗi.
4. **Bước 4 — Mở Khóa & Chuyển Tập `N+1`**:
   - Chỉ sau khi `@ops` gửi xác nhận `[done]` kèm: (a) chứng nhận `.qc_pass.json`, (b) đối chiếu `SHA256` đủ 4 đích đồng bộ, và (c) cập nhật `SERIES_VARIETY_LEDGER.json` thành công -> mới đánh dấu tập `N` hoàn tất và rút tập `N+1` khỏi hàng đợi FIFO.

## Bảng Chuyển Trạng Thái Mỗi Tập
| Giai đoạn | Agent chủ quản | Thư mục được phép ghi | Điều kiện mở khóa bước tiếp theo |
| :--- | :--- | :--- | :--- |
| `1. Blueprint` | `@showrunner` | `output/<EP>/01_blueprint/` | `episode_blueprint.json` hợp lệ + `variety_ledger_tool.py check` PASS |
| `2. Keyframes` | `@director` | `output/<EP>/02_keyframes/` | Đủ `kf_Sxx.jpg` + `Check_KFs.jpg` gửi `@qc-auditor` |
| `3. Gate 1 QC` | `@qc-auditor` | `output/<EP>/04_qc_reports/gate1_score.json` | `verdict == "PASS"` và `score >= 95` (0 hard fail) |
| `4. Production` | `@producer` | `output/<EP>/03_production/` | Đủ clip Muse + `final.mp4` + `video_qc_gate.py inspect` + `QC_TRANSITION_PAIRS.jpg` |
| `5. Gate 2 QC` | `@qc-auditor` | `output/<EP>/04_qc_reports/gate2_score.json` | `verdict == "PASS"` và `score >= 95` (0 hard fail) |
| `6. Delivery` | `@ops` | `output/<EP>/05_delivery/` + Ledger | `.qc_pass.json` + 4 đích `SHA256` + `variety_ledger_tool.py record` |

## Checklist Trước Khi Mở Tập Kế Tiếp
- [ ] Tập hiện tại đã có `gate2_score.json` đạt `PASS >= 95`.
- [ ] `@ops` đã xác nhận 4-way `SHA256` sync và cập nhật `SERIES_VARIETY_LEDGER.json`.
- [ ] Không còn tiến trình Muse hoặc job render nào của tập cũ đang chạy.
