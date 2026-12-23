---
name: showrunner-blueprint-60-120
description: Thiết kế episode_blueprint.json chuẩn hóa với luật thời lượng 60/120 giây, tự động tách Part 1/Part 2, xoay vòng 6 Hook Modes chống lặp qua variety_ledger_tool.py; kích hoạt khi @showrunner nhận nhiệm vụ lập blueprint cho tập phim.
---

# Showrunner Blueprint 60/120 & Anti-Repetition Engine

## Nguyên Tắc Khóa Cứng
1. **Ước Lượng Thời Lượng Thực Tế (`~3.5 từ/giây`)**:
   - Tổng thời lượng tập = `Tổng số từ thoại / 3.5` + `Tổng khoảng thở giữa các lượt nói (0.35–0.6s/lượt)` + `Thời lượng các nhịp câm / foley / reaction (0.8–1.5s/nhịp)`.
   - Mục tiêu chuẩn:
     - **Tập gọn sắc (`Tight`)**: **`35–60s`** (`6–8` shots).
     - **Tập đầy đặn (`Full`)**: **`60–120s`** (`8–15` shots).
     - **Trần cứng (`Hard Cap`)**: **`<= 120s`** cho 1 tập/phần xuất bản.
2. **Luật Tự Động Tách Phần (`Auto-Split Rule`)**:
   - Kích hoạt tách khi: `(a) thời lượng ước tính > 120s` HOẶC `(b) kịch bản có 2 đỉnh cao trào riêng biệt`.
   - **`Part 1` (`~60s`)**: Dựng lên cao trào 1 và cắt gắt ngay tại **điểm treo hồi hộp (Cliffhanger)** với câu kết *"Bấm theo dõi xem tiếp Phần 2"* (`part_info: {"part": 1, "total_parts": 2, "is_split": true}`).
   - **`Part 2` (`~60s`)**: Nối ngay điểm mở nút, bùng nổ cao trào 2, hóa giải và kết bằng câu hỏi `cta_question` (`part_info: {"part": 2, "total_parts": 2, "is_split": true}`).
   - Nếu tách phần, báo `@coordinator` xếp nối tiếp `<EP>_P1` và `<EP>_P2` vào hàng đợi FIFO.
3. **Chống Lặp 2 Tập Liên Tiếp (`SERIES_VARIETY_LEDGER.json`)**:
   - Không được lặp lại **`hook_mode`**, **`setting`** (phòng/không gian chính), hoặc **`reveal_prop`** (tang vật/đạo cụ mở nút) của **2 tập liền kề gần nhất**.
4. **Hợp Đồng Nhân Vật & Chỗ Ngồi Cố Định (`cast_ids` + `seat_lock`)**:
   - Khóa đúng mã gia phả `CHARACTER\` (`G01..G06`, ví dụ `G01_03a` Bà Hạnh, `G01_05a` Thảo, `G01_08` Linh, `G01_04b` Tuấn).
   - Khai báo cứng `seat_lock` ngay từ đầu (`front_left`, `back_left`, `right`, `standing`, ...) để `@director`, `@producer`, và `@qc-auditor` đối chiếu 1:1.

## 6 Hook Modes Xoay Vòng Bắt Buộc
Chỉ được chọn **1 trong 6 chế độ** sau cho `hook_mode`:
1. **`IN_MEDIA_RES`**: Mở thẳng vào giữa hành động xung đột hoặc va chạm vật lý đang diễn ra ở giây `0–4s` (ví dụ: đặt mạnh vật chứng, sập cửa, giằng co có thoại), rồi mới lùi/dẫn vào đầu câu chuyện.
2. **`COLD_LINE_ECU`**: Khung cực cận (`ECU 85–135mm`) vào ánh mắt hoặc bờ môi đang kìm nén, thả đúng 1 câu thoại ngắn lạnh gáy/châm ngòi (không BGM) để kéo khán giả ở lại xem lý do.
3. **`HITCHCOCK_SECRET`**: Cho khán giả nhìn thấy trước vật chứng/mối nguy (`reveal_prop`) ngay ở mở đầu mà các nhân vật trong phòng chưa phát hiện ("quả bom dưới bàn"), tạo căng thẳng chờ khoảnh khắc vỡ lở.
4. **`CONFRONTATION_OPEN`**: Mở trực diện bằng cú đối chất 2 chiều qua góc máy `OTS` tương phản cao/thấp (`Low-Angle OTS` ↔ `High-Angle Reverse OTS`), đánh thẳng vào mâu thuẫn cốt lõi.
5. **`SILENT_CONTRAST`**: Mở `2–4s` im lặng lạnh hoặc nhịp sinh hoạt điềm tĩnh có foley đời thực sắc nét (đồng hồ tích tắc, rót trà, lật giấy), tương phản gắt với cú giáng cảm xúc ngay sau đó.
6. **`CLIMAX_FLASH_FORWARD`**: Trích `3.5–5.5s` từ cú lật kèo cao trào giữa/cuối phim (bắt buộc là shot có `is_hook_source: true`, đủ mặt người nói + câu xung đột tròn nghĩa + cú sững sờ có hành động rõ), qua cầu chuyển tối `#1E1D26` rồi vào `S01`. **Cấm** đưa bàn tay cầm giấy câm vô nghĩa vào Hook và **cấm** phát lại y nguyên cảnh Hook ngay ở `S01/S02`.

## Hợp Đồng Schema `episode_blueprint.json` (Bắt Buộc Khớp 100%)
Mọi role (`@director`, `@producer`, `@qc-auditor`) và công cụ (`variety_ledger_tool.py`, `swarm_episode_runner_template.py`) dùng chung đúng bộ khóa sau:
```json
{
  "episode_id": "M01",
  "title": "Tên tập phim tiếng Việt rõ nghĩa",
  "part_info": {
    "part": 1,
    "total_parts": 1,
    "is_split": false
  },
  "target_duration_sec": 58,
  "hook_mode": "CONFRONTATION_OPEN",
  "setting": "phong_an_nha_pho_sang_am",
  "reveal_prop": "giay_xet_nghiem_di_ung",
  "cast_ids": ["G01_03a", "G01_05a", "G01_08", "G01_04b"],
  "seat_lock": {
    "back_left": "G01_03a",
    "front_left": "G01_08",
    "right": "G01_05a",
    "standing": "G01_04b"
  },
  "bgm_moods": [
    {"act": "open", "track": "dram_quiet_tension"},
    {"act": "climax", "track": "dram_thrill"},
    {"act": "resolve", "track": "piano_warm_family"}
  ],
  "sfx_cues": [
    {"shot_id": "S02", "cue": "foley_palm_slam_table", "at_sec": 1.2},
    {"shot_id": "S06", "cue": "paper_slide", "at_sec": 1.8}
  ],
  "cta_question": "Nếu là bạn trong tình huống này, bạn có giữ im lặng không?",
  "shots": [
    {
      "id": "S01",
      "dur": 6,
      "speaker": "G01_05a",
      "dialogue": "Mẹ ơi, bát thuốc này con uống vào là mẩn đỏ hết người.",
      "shot_size": "WS",
      "camera_angle": "Eye-Level 28mm Establishing",
      "eyeline": "G01_05a looks left toward G01_03a",
      "action": "Khẽ đẩy chén thuốc sang bên, cau mày nén khó chịu; G01_03a và G01_08 giữ miệng khép chặt quan sát.",
      "is_hook_source": false
    }
  ]
}
```
- **Quy tắc các trường trong `shots[]`**:
  - `id`: `"S01"`, `"S02"`, ..., `"Sxx_CTA"`.
  - `dur`: số nguyên/thực trong khoảng **`5..10`** (phù hợp tạo clip `muse-video`).
  - `speaker`: mã `G0x_yy` của đúng 1 người nói, hoặc `"SILENT"` khi cảnh câm.
  - `dialogue`: lời thoại tiếng Việt khẩu ngữ tự nhiên (`<= 2.75 từ/giây`), để `""` nếu `speaker == "SILENT"`.
  - `shot_size`: thuộc bộ chuẩn (`EWS`, `WS`, `MLS`, `MS`, `MCU`, `CU`, `ECU`, `Overhead`, `Wide Master`), ưu tiên `70–80% CU/ECU` + `20–30% WS/MLS`.
  - `camera_angle`: đa dạng góc cảm xúc (`Low-Angle -22deg OTS`, `High-Angle +28deg Reverse OTS`, `75deg Bird's-Eye Overhead`, `45deg Tabletop`, `Through-Glass Walk-In`, `Direct-to-Lens 50mm`...), **cấm lặp `>2` cảnh `Eye-Level` liên tiếp**.
  - `eyeline`: chỉ rõ hướng nhìn 2 chiều (khớp `seat_lock`, hoặc `"direct-to-lens"` cho CTA).
  - `action`: hành vi vật lý cụ thể + nhân quả (nếu mang vật chứng mới phải đủ 3 nhịp: bước vào cầm vật chứng → góc `45°` tự tay đặt xuống bàn → reaction sững sờ), khóa rõ **người không nói giữ miệng khép kín**.
  - `is_hook_source`: `true` nếu shot này là nguồn trích cho `CLIMAX_FLASH_FORWARD` (khi dùng `hook_mode` đó).

## Quy Trình Thực Hiện
1. **Bước 1 — Soi Sổ Cái Chống Lặp**: Đọc `SERIES_VARIETY_LEDGER.json` (2 mục cuối) để loại bỏ các `hook_mode`, `setting`, `reveal_prop` bị cấm lặp.
2. **Bước 2 — Chốt Độ Dài 60/120 & Tách Phần (Nếu Cần)**: Đếm từ thoại + khoảng nghỉ/reaction; nếu `> 120s` hoặc có 2 cao trào -> tách ngay `Part 1` (`~60s` cliffhanger) và `Part 2` (`~60s` kết thúc).
3. **Bước 3 — Biên Soạn `episode_blueprint.json`**: Dựng đủ chuỗi nhân quả vật lý, khóa `cast_ids` & `seat_lock`, phân bố góc máy đa dạng và kiểm tốc độ thoại `<= 2.75 từ/s`. Ghi ra `output/<EP>/01_blueprint/episode_blueprint.json`.
4. **Bước 4 — Kiểm Định Tự Động Trước Bàn Giao**:
   Chạy lệnh kiểm tra sổ cái trước khi báo `@director`:
   ```powershell
   python -X utf8 "../../../../02_Cong_Cu_Va_Scripts/variety_ledger_tool.py" check `
     --ledger "<duong_dan>/SERIES_VARIETY_LEDGER.json" `
     --blueprint "output/<EP>/01_blueprint/episode_blueprint.json"
   ```
5. **Bước 5 — Bàn Giao**: Chỉ khi lệnh `check` trả về hợp lệ (exit code `0`), nhắn `@director` nhận `output/<EP>/01_blueprint/episode_blueprint.json`.

## Checklist Bắt Buộc Trước Khi Bàn Giao
- [ ] `target_duration_sec` nằm trong `35..120` (hoặc đã tách sạch `Part 1` / `Part 2` theo luật `60/120`).
- [ ] `hook_mode`, `setting`, `reveal_prop` không trùng với 2 tập gần nhất trong `SERIES_VARIETY_LEDGER.json`.
- [ ] `episode_blueprint.json` có đủ 13 trường top-level và mỗi shot đủ 9 trường (`dur` trong `5..10`).
- [ ] Đã chạy `variety_ledger_tool.py check` đạt `PASS` (`0` lỗi).
