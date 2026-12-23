---
name: "studio-qc-ops"
description: "CỔNG CHẶN ZERO-ERROR V50 SUPREME: Bộ não Đạo diễn V50 đa máy (27 engine + 18-Gate Pre-Shoot Auditor + Cổng Soi Không Gian 3D 4-Góc & Continuity + Trailer K4 0% VO/Title Card + Veramine Kinetic Action / Flow Native Audio / Lifted 35mm 0px Black-Bar & SHA256 Drive Parity, X=540, Ultra-First, 0% Veo, 100% Chị Hằng), video-qc-gate (.qc_pass.json), Zalo 3 đích, 0% tự sinh Skill & đồng bộ Drive 3 máy (00_DONG_BO_3_MAY)."
---

# Trụ Cột #4 — CỔNG CHẶN ZERO-ERROR & VẬN HÀNH V50 SUPREME (`5` mô-đun cốt lõi)

## Kỷ Luật Sắt Không Bao Giờ Lỗi (`0%` Defect Before Delivery)
1. **Bước 0 Bộ Não Đạo Diễn V50:** Mọi dự án video bắt buộc định tuyến qua `studio-master-end-to-end-autopilot/scripts/video_presentation_director_brain.py` (`27` engine gồm V50 Grandmaster 18-Gate/Bruce Block/Hitchcock/Johnstone/Eisenstein/Chion/9-Shot + V49 + V46 Execution + V45 Mastery + V44 Chiếu Rạp + V43 Tam Hợp; chặn phương án phẳng `< 80/100`, tự khóa `X=540`, `Ultra-First`, `0% Veo`, `100% Chị Hằng`) và chốt kiểm tiền kỳ 18 cổng (`director_master_breakdown_and_preshoot_auditor_v50.py`) + hậu kỳ 12 cổng (`director_and_edit_predelivery_zero_defect_auditor_v46.py`).
2. **Trạm Kiểm Duyệt Độc Lập 8 Lỗi Tử Huyệt (`video-qc-gate` + `video-qc-auditor`):**
   - Trước khi gọi `show_file_location_card` hay bàn giao bất kỳ `.mp4` Final nào:
     1) Chạy `video_qc_gate.py inspect <final.mp4>` + `forensic_qc_analyzer.py` xuất `QC_FINAL_ALL_CUTS_FULL.jpg`, `QC_FINAL_ALL_CUTS_ZOOM.jpg`, `.qc_audit.json`, kèm **Bảng Đối Chứng Toàn Bộ Phân Đoạn + Chuỗi Khung Endcard (`3–6` mốc cuối FFmpeg)** + **`QC_TRANSITION_PAIRS.jpg`** (`[Khung cuối cảnh N | Khung đầu cảnh N+1]` cho 100% ranh giới cắt để soi Eyeline & nối cảnh nhân quả).
     2) Gọi `invoke_subagent(TypeName="video-qc-auditor", ...)` soi đủ **10 hạng mục**: (a) Đối xứng `X=540` & `0%` cụt dấu VN; (b) **Hook mở đầu đầy đủ ý nghĩa (`3.5–5.5s`)**: trích từ cao trào giữa/cuối phim có thoại + phản ứng rõ, **ĐÁNH RỚT NGAY** nếu nhét cảnh tay cầm giấy câm vô nghĩa vào Hook hoặc phát lại y nguyên cảnh Hook ngay 3 giây sau; (c) `SKU_REF` sản phẩm xuyên suốt `0%` mất hộp; (d) AVPM `100% Chị Hằng` (`0%` Chị Hậu, `0%` Bling); (e) K4/Cinema áp dụng **"Phim nào ra phim đó"** (cấm rập khuôn 1 khuôn mẫu hàng loạt), đủ góc máy cảm xúc đa dạng & khóa mặt gốc `1:1` kho `CHARACTER\`; (f) Thoại người thật (`OmniVoice` / `Native Audio` Flow / `Muse` Giọng Bắc chuẩn) `0%` lặp/đứt từ + SFX tiết chế `-14/-11 LUFS`; (g) `0%` flash/dropout Endcard, `0px` viền đen (`Lifted Floor 0/0.115`), `0%` logo AI 4 góc, `0%` source lặp/hoạt hình; (h) Kiểm chứng nguồn gốc model (`0% Veo`), khớp **SHA256 Local ↔ Drive** & ký `.qc_pass.json` (`sign` + `copy-cert`); (i) **Cổng Soi Không Gian, Eyeline & Nhân Quả Nối Cảnh (`QC_TRANSITION_PAIRS.jpg`)**: ĐÁNH RỚT NGAY nếu: (1) nhân vật đối thoại nhìn ra khoảng không không rõ nhìn ai; (2) nhân vật mới nhảy vào cảnh/nền tối mà thiếu cảnh mở cửa bước vào cầm sẵn vật chứng; (3) có 2 bàn tay lơ lửng giơ giấy trên bàn trống mà không quay rõ người đặt giấy trước mặt mọi người; (4) thiếu reaction sững sờ của nhân chứng; (5) Trailer K4 còn dư Voiceover hoặc Title Card không được phép; **(j) Cổng Khóa Chỗ Ngồi Nhân Vật & Mặt Bàn Đạo Cụ Xuyên Suốt (V51):** ĐÁNH RỚT NGAY nếu nhân vật đang ngồi tại bàn ở cảnh trước bị biến mất ("lúc có lúc không") hoặc bị máy quay zoom/crop đẩy khuất khỏi biên khung ở các cảnh toàn bàn (`Overhead 75°` / `Wide Master 28mm` + chuỗi 6 khung Endcard), hoặc mặt bàn tự biến đổi (mọc khăn trải bàn/mâm đồ ăn lạ, lộ sớm vật chứng đang giấu dưới đáy đĩa).
3. **Zalo Shield Khóa Cứng 3 Đích:** Tuyệt đối chỉ tương tác/nhắn đúng 3 tên **`Document`**, **`Quản lý MS`**, **`CT Hằng`** (5 nhóm AVPM `100%` chỉ đọc).
4. **Vận Hành & Đồng Bộ 3 Máy (`0%` Git Push · `0%` Taskkill · `0%` Auto-Create Skill):**
   - Khóa cứng `codex_daily_self_evolver.py` (`0%` tự sinh skill mới).
   - Đồng bộ chuẩn 3 máy (`Máy 1 / Máy 2 / Máy 3`) qua `Z:\Drive của tôi\AI_Full_Studio\00_DONG_BO_3_MAY\sync_engine.ps1` + kho chuẩn duy nhất `01_Skills` (`4` Trụ Cột), `01_Skills_Modules` (`62` mô-đun sạch rác) và Plugin `studio-power-suite/skills/`.

## Công Cụ Chủ Lực (V36–V42)
- `studio-master-end-to-end-autopilot/scripts/video_presentation_director_brain.py` · `pre_delivery_zero_defect_checklist_runner.py` · `studio_one_command_producer.py` · `platform_delivery_validator.py`
- `video-qc-auditor/scripts/forensic_qc_analyzer.py` · `whisper_repeat_and_cutoff_detector.py` · `qc_cut_boundary_and_prop_verifier.py`
- `google-drive-two-way-sync/scripts/drive_home_updater.py`

## Toàn Bộ 5 Mô-Đun Cốt Lõi (`.agents/skills_modules/<slug>/`)
- **QC & Bảo Mật Zalo:** `video-qc-auditor`, `zalo-fb-readonly-intel`, `zalo-strict-whitelist-guard`
- **Điều Phối & Đồng Bộ Drive:** `studio-master-end-to-end-autopilot`, `google-drive-two-way-sync`

## Tra Cứu Nhanh (<0.05s)
`python -X utf8 ".agents/skills_modules/find_skill.py" "<từ khóa>" --pillar studio-qc-ops`
