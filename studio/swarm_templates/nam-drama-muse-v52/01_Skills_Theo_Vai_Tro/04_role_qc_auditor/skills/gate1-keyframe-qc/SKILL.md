---
name: gate1-keyframe-qc
description: >-
  Quy trình chấm điểm Gate 1 (Keyframe + Tuân thủ Đa dạng Series, 100 điểm, PASS >= 95 & 0 hard fail) do `@qc-auditor` thực hiện trên `01_blueprint/`, `02_keyframes/` và `SERIES_VARIETY_LEDGER.json`. Xuất duy nhất `output/<EP>/04_qc_reports/gate1_score.json` trước khi mở khóa `@producer`.
---

# Cổng Kiểm Duyệt 1: Keyframe & Đa Dạng Series (`gate1-keyframe-qc`)

## Nguyên Tắc Khóa Cứng

1. **`100% READ-ONLY`**: Chỉ đọc `episode_blueprint.json`, ảnh `02_keyframes/kf_*.jpg` / `Check_*_KFs.jpg`, ảnh cast ref gốc và `SERIES_VARIETY_LEDGER.json`; chỉ ghi `output/<EP>/04_qc_reports/gate1_score.json`.
2. **Ngưỡng Đạt**: **`score >= 95`** VÀ **`0` hard fail**. Nếu không đạt, khóa chặt không cho `@producer` chạy `muse-video`.

## Bước 1 — Đọc Đủ Đầu Vào Tiền Kỳ
1. Đọc `output/<EP>/01_blueprint/episode_blueprint.json` (kiểm tra `hook_mode`, `setting`, `reveal_prop`, `target_duration_sec`, `part_info`, `cast_ids`, `seat_lock`, danh sách `shots`).
2. Chạy kiểm tra tuân thủ đa dạng bằng CLI:
   ```powershell
   python -X utf8 "../../../../02_Cong_Cu_Va_Scripts/variety_ledger_tool.py" check --ledger "SERIES_VARIETY_LEDGER.json" --blueprint "output/<EP>/01_blueprint/episode_blueprint.json"
   ```
3. Mở xem bằng mắt (`read_file`) toàn bộ ảnh keyframe `output/<EP>/02_keyframes/kf_S*.jpg` và bảng tổng hợp `Check_*_KFs.jpg` cùng ảnh tham chiếu nhân vật gốc.

## Bước 2 — Bảng Điểm 100 Điểm Gate 1 (`4 × 25 điểm`)

| Hạng mục | Điểm tối đa | Tiêu chí chấm chi tiết | Điều kiện **HARD FAIL** |
| :--- | :---: | :--- | :--- |
| **1. G01 Cast 1:1 Lock** | **25** | Mọi keyframe khớp `1:1` gương mặt, kiểu tóc, trang phục theo cast ref gốc; không biến dạng người lạ, không logo/ngôi sao AI 4 góc. | Sai mặt/sai trang phục nhân vật chính hoặc xuất hiện người lạ không có trong cast ở bất kỳ `Sxx` nào. |
| **2. Seat Lock & 2-Way OTS Eyeline** | **25** | Khóa cứng sơ đồ chỗ ngồi (`front-left`, `back-left`, `right`, `standing`) xuyên suốt mọi góc máy (`Establishing`, `OTS`, `Overhead 75°`, `Wide Master`). Đối thoại có hướng nhìn `Eyeline` khớp 2 chiều; nhân vật mới đủ chuỗi `mở cửa cầm vật chứng -> góc 45° đặt xuống bàn -> phản ứng`. | Đảo vị trí ngồi giữa 2 cảnh liên tiếp; nhân vật đang ngồi biến mất ("lúc có lúc không"); đối thoại nhìn ra khoảng không vô định; 2 bàn tay lơ lửng giơ giấy không có người đặt. |
| **3. Props / Clean Paper / No Gibberish** | **25** | Đạo cụ & mặt bàn đồng nhất (`100%` sạch hộp sản phẩm thừa ở cảnh không liên quan); giấy tờ/vật chứng sạch sẽ, con dấu rõ, **không chữ AI loằng ngoằng biến dạng (`gibberish`)**. | Chữ gibberish/sai nét thô bạo trên giấy chứng cứ trọng tâm; mặt bàn tự mọc khăn/đĩa lạ; lộ sớm vật chứng hoặc lòi hộp giả. |
| **4. 60/120 Variety Compliance** | **25** | `variety_ledger_tool.py check` đạt `PASS`: `hook_mode`, `setting`, `reveal_prop` không trùng với **2 tập gần nhất**; `target_duration_sec` trong `35..120s` (hoặc chia phần rõ trong `part_info`); góc máy cảm xúc đa dạng (`<= 2` cảnh `Eye-Level` liên tiếp). | `variety_ledger_tool.py check` trả lỗi trùng lặp `2` tập gần nhất hoặc vượt `120s` không tách phần theo luật `60/120`. |

## Bước 3 — Xuất `output/<EP>/04_qc_reports/gate1_score.json` & Điều Hướng

Ghi kết quả theo cấu trúc JSON chuẩn:
```json
{
  "episode_id": "<EP>",
  "gate": 1,
  "score": 97,
  "max_score": 100,
  "verdict": "PASS",
  "retry_count": 0,
  "hard_fails": [],
  "breakdown": {
    "g01_cast_lock": {"score": 25, "max": 25, "notes": "..."},
    "seat_lock_and_eyeline": {"score": 24, "max": 25, "notes": "..."},
    "props_clean_paper_no_gibberish": {"score": 24, "max": 25, "notes": "..."},
    "variety_60_120_compliance": {"score": 24, "max": 25, "notes": "..."}
  },
  "failed_shots": [],
  "audited_at": "2026-12-11T12:00:00"
}
```
- **Nếu `PASS` (`score >= 95` và `hard_fails == []`)**: Báo `@producer` bắt đầu Giai đoạn 2 (`muse-video-production` + `cinema-post-mix-v52`).
- **Nếu `FAIL`**:
  - Kiểm tra `retry_count` (mới nhất). Nếu `retry_count < 2`: điền rõ `failed_shots` (`shot_id`, `issue`, `fix_type`: `"surgical"` ở Retry 1 hoặc `"tactical"` ở Retry 2, `route_to`: `"@director"`), tăng `retry_count` cho vòng kế và nhắn **`@director`** sửa đúng các `Sxx` bị lỗi.
  - Nếu `retry_count >= 2` vẫn `FAIL`: đặt `"verdict": "ESCALATED_TO_COORDINATOR"` và báo **`@coordinator`** xin quyết định của người dùng.
