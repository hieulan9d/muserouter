---
name: "short-drama-cliffhanger-series-planner"
description: "Lập kế hoạch và kiểm định Phim Ngắn Dài Kỳ 3–10 tập liên hoàn chuẩn Full Studio: khóa rắc-co (continuity) đạo cụ, trang phục và ánh sáng xuyên tập, đặt điểm treo Cliffhanger 2.5s cuối…"
---

# Short Drama Cliffhanger Series Planner (Phim Ngắn Dài Kỳ 3–10 Tập Liên Hoàn)

Kỹ năng thiết kế kịch bản xương sống, rắc-co liên tập (`Cross-Episode Continuity Bible`) và kiểm định hậu kỳ tự động cho **Phim Ngắn Dài Kỳ 3–10 tập** trên TikTok, Facebook Reels, YouTube Shorts và Fanpage cho các thương hiệu **`HTPM`**, **`AVPM`** và **`K4`**.

---

## 1. Năm Trụ Cột Bắt Buộc Của Phim Ngắn Dài Kỳ Chuẩn Studio

### 1.1. Cấu Trúc Đường Dây Kịch Bản `3–10` Tập Liên Hoàn
| Giai đoạn | Phạm vi tập | Nhiệm vụ kể chuyện | Quy định sản phẩm |
| :--- | :--- | :--- | :--- |
| **Tập 1 — Mở màn & Châm ngòi** | Tập `1` | Thiết lập thế giới, mâu thuẫn lõi, gieo đạo cụ manh mối (`Chekhov's Prop`). Kết thúc bằng điểm treo **Cliffhanger `2.5s`**. | **Cấm lồng sản phẩm** — khóa mặt bàn trống `100%`. |
| **Các tập giữa — Leo thang & Đảo chiều** | Tập `2 .. N-1` | 3 giây đầu trả lời/tiếp nối trực tiếp điểm treo tập trước; giữa tập bóc tách lớp sự thật mới hoặc lật tình huống; cuối tập đặt **Cliffhanger `2.5s`** khác dạng tập liền trước. | **Cấm lồng sản phẩm** — khóa mặt bàn trống `100%`. |
| **Tập Kết — Cao trào & Tháo nút** | Tập `N` | Giải quyết dứt điểm mọi mâu thuẫn cảm xúc & trả giá trị đạo cụ xuyên tập (`Payoff`). | **CHỈ Tập Kết** mới được lồng sản phẩm **tinh tế** khi có `SKU_REF` chuẩn `SP_*_CUTOUT.png`. |

### 1.2. Khóa Rắc-Co (`Continuity Bible`) Đạo Cụ, Trang Phục & Ánh Sáng Xuyên Tập
1. **Nhân vật & Trang phục (`wardrobe_locks`)**:
   - Mọi nhân vật chính có `character_id`, khóa ngoại hình (`appearance_lock`), phụ kiện cố định (`accessories_lock`) và mã trang phục gắn theo `day_index` / phân cảnh.
   - Khi Tập `k` kết thúc bằng Cliffhanger ở một căn phòng/trang phục/thời điểm nào, **Cảnh 1 (`0.0s–3.5s`) của Tập `k+1` BẮT BUỘC nối khớp 100%** `location`, `time_of_day`, `lighting_kelvin`, `wardrobe_locks` và `active_prop_ids` từ `closing_bridge_state` của Tập `k`.
2. **Đạo cụ xuyên tập (`recurring_props`)**:
   - Mọi đạo cụ mang nghĩa kịch tính (lá thư tay, tách trà, cuốn sổ, chìa khóa, bức ảnh...) phải khóa cứng màu sắc, chất liệu, kích thước (`visual_lock`), tập xuất hiện đầu (`introduced_episode`) và tập trả kết (`payoff_episode`).
   - Không được để đạo cụ tự biến mất hoặc đổi màu giữa hai tập nối tiếp.

### 1.3. Điểm Treo `Cliffhanger 2.5s` Cuối Mỗi Tập (`1 .. N-1`)
- Mọi tập từ `1` đến `N-1` **bắt buộc kết thúc bằng đúng 1 shot cuối dài `2.5s`** (`60 frames @ 24fps` hoặc `75 frames @ 30fps`) kéo khán giả bấm sang tập kế tiếp.
- **Xoay vòng 5 mẫu Cliffhanger — không lặp 2 tập liền kề**:
  1. `DOORWAY_REVEAL` — Cánh cửa hé mở / tiếng gõ cửa lộ bóng người bất ngờ.
  2. `MESSAGE_OR_DOCUMENT_SHOCK` — Tin nhắn / tờ giấy / phong bì khiến nhân vật khựng tay.
  3. `EAVESDROP_REVERSAL` — Vô tình nghe lén một câu nói đảo ngược hoàn toàn góc nhìn.
  4. `FREEZE_ACTION_CONFRONTATION` — Đối diện trực diện, câu thoại cắt lửng ngay trước lời thú nhận.
  5. `PROP_DISCOVERY` — Phát hiện đạo cụ bí mật giấu trong ngăn kéo / túi áo.
- Âm thanh Cliffhanger: ưu tiên **Tactile Micro-SFX** (`-9` đến `-14 dB` dưới Voice) như tiếng chốt cửa, tiếng sột soạt giấy, nhịp tim trầm nhẹ; **tránh tiếng nổ `Boom` rền to rẻ tiền** làm vỡ cảm xúc gia đình/đời thực.

### 1.4. Khóa Tỷ Lệ Cỡ Cảnh `25%–35%` Cảnh Toàn `WS/MLS` (`T`) & Wave Pacing
- Cả **toàn bộ series** lẫn **từng tập riêng lẻ** bắt buộc đạt tỷ lệ cảnh Toàn **`WS/MLS` (`T`) từ `25%` đến `35%`** (tối ưu chuẩn `30%`, ví dụ `3/10` shot hoặc `2/7`–`2/8` shot).
- Không xếp 2 shot cùng cỡ cảnh (`T/T`, `Tr/Tr`, `C/C`) liên tiếp gây jump-cut thô; không để 4 shot liên tiếp trùng thời lượng (`Wave Pacing`).

### 1.5. Luật Mặt Bàn Trống Khi Thiếu `SKU_REF` & Lồng Sản Phẩm Tinh Tế Ở Tập Kết
- **Tập `1 .. N-1`**: Luôn ép `empty_tabletop_lock = True` và chèn khóa phủ định prompt AI (`no unbranded bottle, no medicine box, no random packaging, clean empty tabletop`).
- **Tập Kết (`N`)**:
  - **Khi có `SKU_REF` hợp lệ** (tên tệp bắt buộc khớp `SP_<MÃ>_CUTOUT.png`): chỉ lồng sản phẩm **ở cảnh hậu giải quyết (Coda)** cuối Tập Kết một cách tự nhiên, không ngắt cao trào cảm xúc, khóa cứng dùng ảnh tách nền `SP_*_CUTOUT.png`.
  - **Khi THIẾU hoặc sai định dạng `SKU_REF`**: **KHÓA MẶT BÀN TRỐNG `100%` NGAY CẢ Ở TẬP KẾT** (`empty_tabletop_lock = True`, `product_integration.allowed = False`), tuyệt đối không để AI tự bịa chai lọ/hộp thuốc trống nhãn trên bàn!

### 1.6. Quy Chuẩn Riêng Theo Thương Hiệu (`HTPM` / `AVPM` / `K4`)
| Thương hiệu | Chính sách Bling / Lấp lánh | Kiểm duyệt ngôn từ & Pháp lý | Chuẩn đầu ra tên tệp |
| :--- | :--- | :--- | :--- |
| **`HTPM`** | Tắt trong Tập `1..N-1`; Tập Kết chỉ cho phép ánh ấm nhẹ (không che mặt) khi có `SKU_REF`. | Cấm cam kết chữa khỏi `100%`, cấm từ "thần dược / trị dứt điểm". | `<YYMMDD> HTPM Tập <NN> <tên tiếng Việt> final.mp4` |
| **`AVPM`** | **KHÓA CỨNG `0% Bling`** ở **MỌI TẬP** (cả Tập Kết, chữ và hiệu ứng). | Kiểm duyệt nghiêm ngặt TPBS/y tế VN: 0% hù dọa, 0% cam kết khỏi bệnh. | `<YYMMDD> AVPM Tập <NN> <tên tiếng Việt> final.mp4` |
| **`K4`** | **KHÓA `0% Bling`** phong cách phim ngắn chân thực điện ảnh. | Không hứa hẹn y khoa quá mức, giữ thoại tự nhiên đời sống. | `<YYMMDD> K4 Tập <NN> <tên tiếng Việt> final.mp4` |

---

## 2. Quy Chuẩn Kỹ Thuật Sản Xuất & Phân Phối Full Studio

1. **Google Flow Chế Độ Thành Phần (`videoMode: "reference"`) & Tách 2 Khung Hình**:
   - Mọi shot AI Video bắt buộc chạy ở chế độ **Thành phần (`reference`)** đính kèm ảnh tham chiếu nhân vật/bối cảnh (`@[node:ref_id]`), không dùng chế độ 2 khung đầu/cuối làm biến dạng đạo cụ.
   - Tạo riêng **2 lượt độc lập**: `9:16` (`1080×1920`, lưu tại thư mục gốc) và `16:9` (`1920×1080`, lưu tại thư mục con `Ngang\`).
2. **Khóa 5 Vùng Đen Cấm `9:16` (`1080×1920`)**:
   - Mọi tiêu đề tập, thẻ số tập (`TẬP 01/05`), phụ đề thoại và lớp phủ đều phải nằm gọn trong vùng trắng an toàn **`X = 54..884px, Y = 250..1545px`** (nửa trên `Y < 860px` cho phép rộng tối đa đến `X <= 1024px`).
   - Tránh tuyệt đối: Đỉnh `0..248px`, Đáy `1548..1920px`, Lề trái `0..52px`, Lề phải trên `1026..1080px`, Cột nút tương tác phải-dưới `X = 886..1080px, Y = 860..1548px`.
3. **Chuẩn Âm Thanh `-14.0 LUFS`**:
   - Thoại chính `-14.0 LUFS`; `Micro-SFX` ở mức `-9` đến `-14 dB` dưới Voice (`-10.5 dB` mặc định).
   - Trước khi chèn nhạc nền mới, kiểm tra `non-speech RMS` của clip gốc: nếu `> -38.0 dBFS` thì **không chèn chồng thêm BGM**.

---

## 3. Hướng Dẫn Sử Dụng Công Cụ `scripts/miniseries_arc_and_payoff_planner.py`

Script Python 3.11 thuần thư viện chuẩn hỗ trợ lập kế hoạch tự động, khóa continuity, phân bổ `25%–35% WS/MLS`, kiểm định `Safe Zone 9:16` và xuất hồ sơ JSON/Markdown:

```powershell
# 1. Tạo kế hoạch 5 tập cho HTPM từ brief JSON (hoặc mặc định)
C:\Users\001\AppData\Local\Programs\Python\Python311\python.exe -X utf8 `
  "C:\AI\full studio\.agents\skills_modules\short-drama-cliffhanger-series-planner\scripts\miniseries_arc_and_payoff_planner.py" `
  --series-brief-json ".\series_brief.json" `
  --episodes 5 `
  --brand HTPM `
  --out-series-json ".\out_series_plan.json" `
  --out-markdown ".\SERIES_BIBLE.md"

# 2. Chạy với AVPM (tự khóa 0% Bling) và thiếu SKU_REF (tự khóa mặt bàn trống cả Tập Kết)
C:\Users\001\AppData\Local\Programs\Python\Python311\python.exe -X utf8 `
  "C:\AI\full studio\.agents\skills_modules\short-drama-cliffhanger-series-planner\scripts\miniseries_arc_and_payoff_planner.py" `
  --episodes 4 `
  --brand AVPM `
  --out-series-json ".\avpm_empty_table_plan.json"

# 3. Chạy bộ kiểm thử tự động (18 ca kiểm thử thực tế)
C:\Users\001\AppData\Local\Programs\Python\Python311\python.exe -X utf8 `
  "C:\AI\full studio\.agents\skills_modules\short-drama-cliffhanger-series-planner\scripts\miniseries_arc_and_payoff_planner.py" `
  --self-test
```

### Cấu Trúc `series_brief.json` Đầu Vào Tham Khảo
```json
{
  "series_title": "Bữa Cơm Sau Giờ Tăng Ca",
  "premise": "Hai vợ chồng hiểu lầm nhau vì áp lực công việc cho đến khi phát hiện cuốn sổ ghi chú cũ.",
  "sku_ref": "SP_HTPM_DIEU_KINH_CUTOUT.png",
  "date_yymmdd": "261129",
  "shots_per_episode": 10,
  "characters": [
    {
      "id": "char_lan",
      "name": "Lan",
      "role": "Vợ / Nhân viên văn phòng",
      "appearance_lock": "Nữ 31 tuổi, tóc buộc thấp, gương mặt Á Đông thanh tú",
      "wardrobe_lock": "Áo sơ mi lụa màu kem nhạt, đồng hồ dây da nâu",
      "accessories_lock": "Nhẫn cưới vàng mảnh tay trái"
    },
    {
      "id": "char_minh",
      "name": "Minh",
      "role": "Chồng / Kỹ sư công trình",
      "appearance_lock": "Nam 33 tuổi, tóc ngắn gọn, ánh mắt trầm",
      "wardrobe_lock": "Áo polo xanh than đậm",
      "accessories_lock": "Balo vải xám đặt cạnh cửa"
    }
  ],
  "recurring_props": [
    {
      "prop_id": "prop_notebook",
      "name": "Cuốn sổ tay bìa vải xám",
      "visual_lock": "Sổ A5 bìa vải xám nhạt, kẹp bút kim loại bạc ở mép trên",
      "introduced_episode": 1,
      "payoff_episode": 5
    }
  ],
  "episode_beats": [
    {"title": "Cơm nguội lúc mười giờ", "core_conflict": "Lan đợi cơm nhưng Minh về trễ với túi hồ sơ ướt mưa"},
    {"title": "Cuốn sổ trong ngăn kéo", "core_conflict": "Lan vô tình thấy cuốn sổ xám lạ khi thu dọn bàn làm việc"},
    {"title": "Cuộc gọi lúc nửa đêm", "core_conflict": "Số máy lạ gọi đến khiến nghi ngờ lên đỉnh điểm"},
    {"title": "Sự thật sau trang giấy", "core_conflict": "Lan mở đến trang cuối cuốn sổ và nhận ra lịch khám bệnh của Minh"},
    {"title": "Hơi ấm căn bếp nhỏ", "core_conflict": "Hai vợ chồng hóa giải hiểu lầm, chăm sóc sức khỏe bền vững"}
  ]
}
```

---

## Công Cụ V24 — Dựng Đoạn Mở Đầu "Tóm Tắt Tập Trước" `4.5s` (`scripts/previously_on_recap_5s_opener_builder.py`)

Dùng cho **Tập `2 .. N`** của series phim ngắn liên hoàn (cấm dùng cho Tập `1`): tự động dựng và kiểm định đoạn mở đầu **`"Tóm Tắt Tập Trước"` dài chính xác `4.50s`** (`108 frames @ 24fps` hoặc `135 frames @ 30fps`) gồm **6 nhịp cắt gấp** kéo khán giả mới vào thẳng cao trào mà vẫn nối rắc-co `100%` sang Cảnh 1 của tập hiện tại.

### 1. Cấu Trúc 6 Nhịp Cắt Gấp `4.50s` Chuẩn V24
| Beat | Timecode | Thời lượng | Cỡ cảnh | Nhiệm vụ kể chuyện & Rắc-co | Tactile Micro-SFX |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `#1` | `0.00s–0.75s` | `0.75s` | `WS/MLS` (`T`) | Nhá không gian gốc + đóng tem `"TÓM TẮT TẬP TRƯỚC"` bằng `Bidirectional Blur-Focus` (`0.26s`). | `sfx_whoosh_airy_soft.mp3` (`-110ms`, `0st`) |
| `#2` | `0.75s–1.35s` | `0.60s` | `MS` (`Tr`) | Cắt gấp phản ứng mâu thuẫn leo thang từ tập trước, khóa nguyên `wardrobe_map`. | `sfx_card_riffle_light.mp3` (`0ms`, `+1st`) |
| `#3` | `1.35s–2.05s` | `0.70s` | `CU` (`C`) | Cận đặc tả đạo cụ khóa continuity (`recurring_props.visual_lock`), khóa bàn trống `100%`. | `sfx_paper_rustle_sharp.mp3` (`0ms`, `+2st`) |
| `#4` | `2.05s–2.65s` | `0.60s` | `WS/MLS` (`T`) | Cảnh Toàn khóa trục `180°` và nhiệt độ màu `lighting_kelvin` ngay trước điểm treo. | `sfx_clock_tick_soft.mp3` (`0ms`, `+3st`) |
| `#5` | `2.65s–3.45s` | `0.80s` | `CU` (`C`) | Nhá lại đỉnh điểm **Cliffhanger `2.5s`** cuối Tập `k-1` đúng câu thoại cắt lửng. | Kế thừa `micro_sfx` Cliffhanger Tập `k-1` |
| `#6` | `3.45s–4.50s` | `1.05s` | `MS` (`Tr`) | Khung nối rắc-co `100%` từ `closing_bridge_state` Tập `k-1` sang Cảnh 1 Tập `k` (`J-cut 150ms`). | `sfx_ping_glass_soft.mp3` (`0ms`) |

### 2. Ràng Buộc Kiểm Định Cứng Của V24
- **Tỷ lệ cỡ cảnh & Wave Pacing**: `2/6` nhịp là `WS/MLS` (`33.3%`, chuẩn `25%–35%`), `0` jump-cut trùng cỡ cảnh liền kề, `0` tiết tấu đều đơn điệu.
- **Khóa đạo cụ, nhân vật & cầu nối rắc-co**: Mọi beat giữ nguyên `appearance_lock`, `wardrobe_map`, `accessories_lock` và `prop_visual_locks`; tự động phát hiện spoiler nếu lẫn nguồn từ `current_ep` trở đi hoặc lệch `location` / `lighting_kelvin`.
- **Khóa mặt bàn trống khi thiếu `SKU_REF`**: Toàn bộ `6/6` nhịp Tóm Tắt luôn khóa `EMPTY_TABLETOP_LOCKED` (`sku_cutout_ref = null` kèm `prompt_negative_lock`). Khi thiếu hoặc sai định dạng `SP_*_CUTOUT.png`, công cụ ép `current_episode_empty_tabletop_lock = True` cho cả tập hiện tại (kể cả Tập Kết).
- **Khóa thương hiệu, Safe Zone & Xuất bản**: Khóa cứng `0% Bling` cho **`AVPM`**, chặn từ cấm quảng cáo TPBS/y tế VN, toàn bộ nhãn chữ/thanh tiến độ/phụ đề nằm gọn trong **`X = 54..884px, Y = 250..1545px`** (`9:16`), giữ Google Flow chế độ **`reference`** tách riêng `9:16` và `Ngang\` `16:9`, chuẩn tên `<YYMMDD> <Thương hiệu> Tập <NN> Tóm tắt tập trước final.mp4` và Voice `-14.0 LUFS` / Micro-SFX `-9..-14 dB` (`0%` tiếng nổ Boom rẻ tiền).

### 3. Lệnh Chạy `scripts/previously_on_recap_5s_opener_builder.py`
```powershell
# 1. Dựng đoạn "Tóm Tắt Tập Trước" 4.5s cho Tập 2 từ tệp JSON kế hoạch series
C:\Users\001\AppData\Local\Programs\Python\Python311\python.exe -X utf8 `
  "C:\AI\full studio\.agents\skills_modules\short-drama-cliffhanger-series-planner\scripts\previously_on_recap_5s_opener_builder.py" `
  --prev-episodes-json ".\out_series_plan.json" `
  --current-ep 2 `
  --brand HTPM `
  --out-opener-json ".\ep02_recap_opener.json" `
  --out-markdown ".\EP02_RECAP_OPENER.md"

# 2. Dựng cho Tập 3 thương hiệu AVPM (khóa 0% Bling + khóa mặt bàn trống khi thiếu SKU_REF)
C:\Users\001\AppData\Local\Programs\Python\Python311\python.exe -X utf8 `
  "C:\AI\full studio\.agents\skills_modules\short-drama-cliffhanger-series-planner\scripts\previously_on_recap_5s_opener_builder.py" `
  --prev-episodes-json ".\avpm_empty_table_plan.json" `
  --current-ep 3 `
  --brand AVPM `
  --out-opener-json ".\avpm_ep03_recap_opener.json"

# 3. Chạy bộ kiểm thử tự động V24 (18 ca thực tế -> SELF_TEST_OK)
C:\Users\001\AppData\Local\Programs\Python\Python311\python.exe -X utf8 `
  "C:\AI\full studio\.agents\skills_modules\short-drama-cliffhanger-series-planner\scripts\previously_on_recap_5s_opener_builder.py" `
  --self-test
```

---

## Công Cụ V32 — Thiết Kế Đường Cong Căng Thẳng 5 Tập & Chấm Điểm Câu Bỏ Lửng Cuối Tập (`scripts/five_episode_arc_and_ep_end_open_loop_scorer.py`)

Công cụ chuẩn **V32 Omega Sovereign** chuyên thiết kế **Đường Cong Căng Thẳng Xuyên Suốt Chuỗi 5 Tập Phim Ngắn** (`Ep 01 → Ep 05`) và **Chấm Điểm Câu Bỏ Lửng Cuối Tập (`Cliffhanger Open Loop`, thang `0–100`)** nhằm tối đa hóa tỷ lệ khán giả bấm xem ngay Tập tiếp theo (`Binge Retention Index`), đồng thời kiểm định độc lập toàn bộ luật cứng Studio (`25%–35%` cảnh Toàn `WS/MLS`, `0%` hộp giả, khóa `SP_*_CUTOUT.png`, `0% Bling` cho `AVPM`, 5 Vùng Đen Cấm `9:16` `căn tâm đối xứng X=540 (nửa trên X=110..970, nửa dưới X=200..880, Y=254..1542)`, chuẩn tên `<YYMMDD> <Thương hiệu> Tập <NN> <tên tiếng Việt> final.mp4` & `Ngang\`).

### 1. Ma Trận Đường Cong Căng Thẳng 5 Tập Chuẩn V32 (Thang `0–100`)
| Tập | Giai đoạn kể chuyện | Mở tập | Giữa tập | Đỉnh / Kết tập | Luật biên độ & Sản phẩm |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Tập 01** | Mở màn & Vết nứt khởi phát | `32` (`20–48`) | `52` | `72` (`62–80`) | Tăng tối thiểu `+20` điểm; khóa bàn trống `100%` (`0%` hộp giả). |
| **Tập 02** | Leo thang & Manh mối tầng hai | `68` (`56–82`) | `60` *(nhịp thở)* | `80` (`72–88`) | Nối quán tính `<= 12` điểm từ Tập 01; kết tập `> Tập 01`; `0%` hộp giả. |
| **Tập 03** | Đảo chiều giữa mạch (`Reversal`) | `76` (`66–88`) | `69` *(nhịp thở)* | `88` (`80–94`) | Nối quán tính `<= 12` điểm từ Tập 02; kết tập `> Tập 02`; `0%` hộp giả. |
| **Tập 04** | Khủng hoảng đỉnh điểm tiền Tập Kết | `84` (`74–94`) | `86` | `96` (`90–100`) | **Điểm treo cao nhất toàn chuỗi (`>= 90`)** kéo bấm ngay sang Tập 05; `0%` hộp giả. |
| **Tập 05** | Cao trào tháo nút & Hậu kết ấm áp | `92` (`82–98`) | `98` *(đỉnh)* | `26` (`14–42`) | Giải tỏa `>= 50` điểm (`Catharsis`); chỉ lồng `SP_*_CUTOUT.png` tinh tế ở Coda nếu hợp lệ, thiếu `SKU_REF` khóa bàn trống `100%`. |

### 2. Thang Chấm Điểm Câu Bỏ Lửng Cuối Tập (`Cliffhanger Open Loop`, `100` Điểm — Tập `01..04`)
1. **Lực hụt hẫng ngôn từ & Khoảng trống tò mò (`25` điểm)**: Cắt lửng bằng `...` hoặc câu hỏi gắt, độ dài tối ưu `5–16` từ khớp nhịp `2.5s`, chứa từ khóa mở vòng lặp (`Khoan đã`, `Hóa ra`, `Tại sao`, `Sự thật`...); phạt nặng nếu lỡ đóng vòng lặp/chào tạm biệt (`cuối cùng đã hiểu`, `mọi chuyện ổn rồi`, `hẹn gặp lại...`).
2. **Độ chính xác nhịp `2.50s`, cỡ cảnh khựng & `Tactile Micro-SFX` (`20` điểm)**: Khóa đúng `2.50s` (`60f @ 24fps` / `75f @ 30fps`), khung hình Cận `CU` hoặc Trung `MS`, dùng Micro-SFX xúc giác (`-9` đến `-14 dB` dưới Voice `-14.0 LUFS`, cấm `Boom` rẻ tiền).
3. **Mỏ neo rắc-co & Đạo cụ xuyên tập (`20` điểm)**: Khớp `100%` `location`, `time_of_day`, `lighting_kelvin`, `wardrobe_map`, `active_prop_ids` từ `closing_bridge_state` Tập `k` sang `opening_bridge_state` Tập `k+1`.
4. **Đa dạng mẫu treo (`15` điểm)**: Xoay vòng trong 5 mẫu chuẩn Studio (`DOORWAY_REVEAL`, `MESSAGE_OR_DOCUMENT_SHOCK`, `EAVESDROP_REVERSAL`, `FREEZE_ACTION_CONFRONTATION`, `PROP_DISCOVERY`), cấm lặp 2 tập liền kề.
5. **Khớp tầng căng thẳng & Thẻ dẫn bấm Tập kế tiếp (`10` điểm)**: Điểm treo rơi đúng dải căng thẳng từng tập kèm thẻ `CLIFFHANGER_NEXT_EP_PULL_BANNER` (`"Bấm xem tiếp Tập 0X →"`) khóa cứng trong vùng trắng an toàn `9:16` **`X = 54..884px, Y = 250..1545px`** bằng vật lý `Bidirectional Blur-Focus`.
6. **Độ sạch thương hiệu & `0%` Hộp Giả (`10` điểm)**: Cấm tuyệt đối chèn sản phẩm sớm ở Tập `01–04`, quét chặn cụm từ hộp/chai không nhãn khẳng định (`hộp giả`, `hộp trắng trơn`, `unbranded bottle`, `generic box`...), khóa cứng `0% Bling` cho **`AVPM`** và quét sạch từ cấm y tế/TPBS Việt Nam.

- **Xếp hạng tự động**: `>= 90` (`S_TIER_INSTANT_BINGE`), `80–89` (`A_TIER_STRONG_PULL`), `65–79` (`B_TIER_NEEDS_SHARPENING`), `< 65` (`C_TIER_WEAK_OR_CLOSED_LOOP`, tự động sinh gợi ý viết lại câu bỏ lửng tiếng Việt).

### 3. Lệnh Chạy `scripts/five_episode_arc_and_ep_end_open_loop_scorer.py`
```powershell
# 1. Thiết kế Đường Cong 5 Tập & chấm điểm Cliffhanger Open Loop từ tệp series JSON (tương thích đầu ra V17)
C:\Users\001\AppData\Local\Programs\Python\Python311\python.exe -X utf8 `
  "C:\AI\full studio\.agents\skills_modules\short-drama-cliffhanger-series-planner\scripts\five_episode_arc_and_ep_end_open_loop_scorer.py" `
  --series-json ".\out_series_plan.json" `
  --brand HTPM `
  --out-arc-json ".\out_5ep_arc_scorecard.json" `
  --out-markdown ".\OUT_5EP_ARC_SCORECARD.md"

# 2. Chạy nhanh cho AVPM (khóa cứng 0% Bling + 0% hộp giả khi thiếu SKU_REF)
C:\Users\001\AppData\Local\Programs\Python\Python311\python.exe -X utf8 `
  "C:\AI\full studio\.agents\skills_modules\short-drama-cliffhanger-series-planner\scripts\five_episode_arc_and_ep_end_open_loop_scorer.py" `
  --brand AVPM `
  --sku-ref "" `
  --out-arc-json ".\avpm_5ep_arc_empty_table.json"

# 3. Chạy bộ kiểm thử tự động V32 (20 ca thực tế -> SELF_TEST_OK)
C:\Users\001\AppData\Local\Programs\Python\Python311\python.exe -X utf8 `
  "C:\AI\full studio\.agents\skills_modules\short-drama-cliffhanger-series-planner\scripts\five_episode_arc_and_ep_end_open_loop_scorer.py" `
  --self-test
```
