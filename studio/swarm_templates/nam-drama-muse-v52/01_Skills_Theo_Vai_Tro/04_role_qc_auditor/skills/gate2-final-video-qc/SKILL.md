---
name: gate2-final-video-qc
description: >-
  Quy trình chấm điểm Gate 2 (Kiểm Duyệt Video Final 100 điểm, PASS >= 95 & 0 hard fail) do `@qc-auditor` thực hiện trên `.qc_audit.json` và 5 bảng ảnh QC trong `03_production/qc_inspect/`. Xuất duy nhất `output/<EP>/04_qc_reports/gate2_score.json`; đạt PASS mới mở khóa `@ops`.
---

# Cổng Kiểm Duyệt 2: Nghiệm Thu Video Final (`gate2-final-video-qc`)

## Nguyên Tắc Khóa Cứng

1. **`100% READ-ONLY` Trên Toàn Bộ Video & Ảnh QC**: Chỉ đọc `01_blueprint/episode_blueprint.json`, `03_production/finals/<EP>_final.mp4` (metadata), `.qc_audit.json` và **đầy đủ 5 bảng ảnh QC**; chỉ ghi duy nhất `output/<EP>/04_qc_reports/gate2_score.json`.
2. **Ngưỡng Đạt**: **`score >= 95`** VÀ **`0` hard fail**. Tuyệt đối không nương tay trước lỗi *lip-bleed* hay gãy *eyeline*.

## Bước 1 — Đọc Đủ Báo Cáo Máy & 5 Bảng Ảnh QC
1. Đọc tệp `<EP>_final.mp4.qc_audit.json` do `video_qc_gate.py inspect` sinh ra.
2. Mở xem bằng mắt (`read_file`) toàn bộ **5 bảng ảnh** tại `output/<EP>/03_production/qc_inspect/`:
   - `QC_FINAL_ALL_CUTS_FULL.jpg`
   - `QC_FINAL_ALL_CUTS_ZOOM.jpg`
   - **`QC_SPEAKER_LIPSYNC_STRIP.jpg`** (4 khung liên tiếp ngay lúc phát tiếng thoại của từng cú cắt)
   - **`QC_TRANSITION_PAIRS.jpg`** (`[Khung cuối cảnh N | Khung đầu cảnh N+1]` cho 100% ranh giới cắt)
   - `QC_ENDCARD_6FRAMES_STRIP.jpg` (6 mốc giây cuối để kiểm tra Endcard & CTA `X=540`)
3. Đối chiếu với `output/<EP>/01_blueprint/episode_blueprint.json` (đặc biệt là `hook_mode`, `cast_ids`, `seat_lock`, `cta_question`).

## Bước 2 — Bảng Điểm 100 Điểm Gate 2 (`6` Hạng Mục)

| Hạng mục | Điểm | Tiêu chí chấm chi tiết | Điều kiện **HARD FAIL** |
| :--- | :---: | :--- | :--- |
| **1. Tech & Audio** | **15** | `1080×1920`, `30fps`, `SyncDelta = 0.0s` (`<= 0.12s`), độ lớn `-14.0 LUFS` (`±0.5`), `0px` viền đen (`top_black_px=0, bottom_black_px=0`), `0` lặp từ Whisper, `0` đứt chữ cuối file (`eof_cutoff=false`, đuôi thoại clip `>= 0.40s`). | `machine_status != READY_FOR_VISUAL_SIGN_OFF`, có lặp từ (`repetitions != []`), đứt chữ (`eof_cutoff == true`), lệch sync `> 0.12s`, hoặc có viền đen `> 0px`. |
| **2. Meaningful Non-Repetitive Hook** | **15** | Hook (`0..5.5s`) thể hiện đúng `hook_mode` trong `episode_blueprint.json`, nội dung kịch tính tròn nghĩa; **không lặp lại y nguyên cảnh Hook ngay ở `S01/S02`**; không nhét cảnh tay cầm giấy câm vô nghĩa. | Hook vô nghĩa (tay lơ lửng) hoặc phát lại y nguyên cảnh Hook ngay ở đầu truyện (`S01/S02`). |
| **3. `QC_SPEAKER_LIPSYNC_STRIP`** | **25** | Soi 100% hàng `CUT #xx`: **`100%` đúng người nói mở miệng**, mọi nhân vật còn lại ngậm kín môi (`0%` *multi-speaker lip-bleed*). | **HARD FAIL NGAY**: BẤT KỲ cú cắt nào có >= 2 người mở miệng cùng lúc hoặc nhép sai nhân vật. |
| **4. `QC_TRANSITION_PAIRS` Causal Bridges & Eyeline** | **20** | Soi 100% cặp chuyển cảnh: hướng nhìn `Eyeline` 2 chiều khớp trục `180°`; cầu nối nhân quả vật lý đầy đủ (`mở cửa cầm vật chứng -> đặt 45° -> phản ứng`); chuyển màu/độ sáng mượt không giật. | **HARD FAIL NGAY**: Gãy hướng nhìn `Eyeline` (nhìn khoảng không vô định), thiếu bước đặt vật chứng trên bàn, hoặc nhảy cóc vô lý. |
| **5. Seat / Prop Consistency** | **15** | Khóa vị trí ngồi từ đầu tới tận cảnh `Wide Master` & `Endcard` (không ai "lúc có lúc không" hay bị zoom trôi mất khỏi khung); mặt bàn, đạo cụ, bao bì sản phẩm nhất quán `100%`. | Nhân vật đang ngồi tự biến mất hoặc bị zoom crop khuất mép khung; xuất hiện hộp/đạo cụ giả hoặc sai trạng thái vật chứng. |
| **6. Centered `X=540` CTA & Emotional Pacing** | **10** | Thẻ CTA trên `QC_ENDCARD_6FRAMES_STRIP.jpg` căn giữa tuyệt đối **`X=540`** (`W <= 680px`, `Y2 <= 1542px`), tiếng Việt đủ dấu không cụt, không chớp đen dropout; nhịp cắt, J/L-Cut & Silence Drop đạt cảm xúc điện ảnh. | Thẻ CTA lệch tâm (`cx != 540`) hoặc đè vào 5 vùng đen TikTok/Reels; chữ cụt dấu/dropout Endcard. |

## Bước 3 — Xuất `output/<EP>/04_qc_reports/gate2_score.json` & Điều Hướng

Ghi kết quả theo cấu trúc JSON chuẩn:
```json
{
  "episode_id": "<EP>",
  "gate": 2,
  "score": 96,
  "max_score": 100,
  "verdict": "PASS",
  "retry_count": 0,
  "hard_fails": [],
  "breakdown": {
    "tech_and_audio": {"score": 15, "max": 15, "notes": "..."},
    "meaningful_hook_matching_mode": {"score": 15, "max": 15, "notes": "..."},
    "speaker_lipsync_strip": {"score": 25, "max": 25, "notes": "..."},
    "transition_pairs_eyeline_causal": {"score": 19, "max": 20, "notes": "..."},
    "seat_prop_consistency": {"score": 13, "max": 15, "notes": "..."},
    "centered_x540_cta_and_pacing": {"score": 9, "max": 10, "notes": "..."}
  },
  "failed_shots": [],
  "summary_notes_for_sign": "PASS Gate 2 (96/100): ...",
  "audited_at": "2026-12-11T12:30:00"
}
```
- **Nếu `PASS` (`score >= 95` và `hard_fails == []`)**: Báo **`@ops`** thực hiện ký `.qc_pass.json`, đồng bộ 4 đích và ghi nhận vào `SERIES_VARIETY_LEDGER.json`.
- **Nếu `FAIL`**:
  - Nếu `retry_count < 2`: chỉ rõ từng `shot_id` (`Sxx`), `cut_index` (`#xx`), timestamp và phân loại sửa (`"surgical"` ở Retry 1 -> sửa đúng clip lỗi; `"tactical"` ở Retry 2 -> đổi framing/solo shot/rút thoại). Điều hướng lỗi dựng/clip về **`@producer`** (chỉ điều hướng về `@director` nếu lỗi gốc nằm ở keyframe `02_keyframes/`).
  - Nếu `retry_count >= 2` vẫn `FAIL`: đặt `"verdict": "ESCALATED_TO_COORDINATOR"`, DỪNG và báo **`@coordinator`** xin chỉ thị từ người dùng.
