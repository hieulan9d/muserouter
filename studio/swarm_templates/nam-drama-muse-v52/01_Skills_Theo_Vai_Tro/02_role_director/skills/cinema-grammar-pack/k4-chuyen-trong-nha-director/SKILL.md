---
name: k4-chuyen-trong-nha-director
description: "Đạo diễn phim ngắn gia đình K4 Chuyện Trong Nhà (Mẹ Chồng Nàng Dâu) theo quy trình 5 bước triệu view: Video Mẫu (+ Shazam/Demucs lưu nhạc nền gốc) → Kịch bản tuyến tính đủ cảnh giao & thời lượng → AssetBoard khóa cứng 29 nhân vật G01..G06 (0% trùng mã) → Flow Omni 1.1→1.2 tag cứng mã → 70–80% CU/ECU + phối nhạc Shazam video mẫu kết hợp kho nhạc kịch tính."
---

# Đạo Diễn Phim Ngắn Gia Đình K4 — Chuyện Trong Nhà (Chuẩn Triệu View)

Quy chuẩn sản xuất trọn gói cho kênh **Chuyện Trong Nhà (K4 — Mẹ Chồng Nàng Dâu / Hằng Thu Pharma)**. Phối hợp trực tiếp với:
- [`phim-ai-flow-prompt`](../phim-ai-flow-prompt/SKILL.md): cấu trúc prompt Flow chi tiết (`IMAGE XUẤT HIỆN`, `CHỐT KHÔNG GIAN`, `THOẠI`, `0%` chữ/logo).
- `video-qc-auditor`: kiểm duyệt độc lập `100%` cú cắt trước khi bàn giao.

> [!CAUTION]
> **KHÓA CỨNG TÀI KHOẢN & MODEL (`Ultra-First` · `0% Veo`):**
> - Mọi tác vụ Gemini / Google Flow ưu tiên **tài khoản Google AI ULTRA trước** đến khi hết hạn mức mới chuyển sang tài khoản khác (`Pro` / phụ).
> - Trên Google Flow **bắt buộc dùng `Omni 1.1 Flash` trước → chỉ chuyển sang `Omni 1.2 Flash` khi `1.1` dừng**. **TUYỆT ĐỐI CẤM `Veo`** (`Veo 2`, `Veo 3`, `Veo 3.1 - Fast/Quality/Lite`).

---

## Quy Trình 5 Bước Bắt Buộc (0% Bỏ Bước · 0% Làm Phim "Bình Bình")

### Bước 1 — Đọc & Phân Tích Video Mẫu Trực Tiếp (Bắt buộc xem hình + nghe tiếng)
Trước khi viết bất kỳ dòng kịch bản nào, **bắt buộc dùng Gemini (hoặc công cụ đọc video+audio) xem trực tiếp video mẫu** (tuyệt đối không đoán mò qua tiêu đề hay tóm tắt chữ) để trích xuất đủ 4 yếu tố:
1. **Cốt truyện lõi & nút thắt cảm xúc**: khoảnh khắc nào khiến người xem nhói lòng / tức giận / vỡ òa ở lại tới cuối.
2. **Nhịp cắt thật của kênh triệu view**: trung bình **`1.5s–2.2s/cắt`** (~`26–58` cú cắt/video), đan xen nhiều cú **reaction cận mặt ngắn (`0.8s–1.5s`)** của người nghe/người chứng kiến xen giữa lời thoại.
3. **Chi tiết đời thường đắt giá**: những hình ảnh có sức nặng cảm xúc thật (lồng gà quê, giỏ rau, xấp tiền, mâm cơm, đôi tay run, giọt nước mắt, ánh mắt né tránh...) — đây là thứ giúp phim có hồn thay vì đứng nói chuyện đều đều.
4. **Lớp âm thanh sống & BẮT BUỘC Shazam lưu nhạc nền gốc của Video Mẫu**:
   - Ghi nhận danh sách **SFX hiện trường** (bước chân, đặt chén bát, mở cửa, thở dài, tiếng nấc) và **điểm thả nhạc nền**.
   - **Với mọi video phim được làm lại (remake / lấy cảm hứng từ video mẫu)**, bắt buộc chạy ngay công cụ `k4_shazam_source_bgm_archiver.py --source "<video_mẫu_hoặc_url>" --slug "<mã_tập>"` để **tách sạch nhạc nền không lời (`Demucs htdemucs 48kHz`) + nhận diện `Shazam`** lưu vĩnh viễn vào kho nhạc `bgm_k4_chuyen_trong_nha_shazam\` (đồng bộ `STUDIO_CHUAN\01_PHIM\00_Nhac_Nen_K4_Shazam\`), đồng thời xuất kịch bản phối nhạc 5 hồi kết hợp với kho nhạc có sẵn của Studio.

---

### Bước 2 — Viết Lại Kịch Bản Tuyến Tính Giàu Cảm Xúc & Rõ Logic (`0%` Nhảy Cóc)
Chuyển hóa tinh thần video mẫu thành câu chuyện mới, hỗ trợ linh hoạt **2 dòng kịch bản chính** của kênh:
- **Dòng 1 — Cảm xúc / Hiếu đạo / Đời thường** *(như: Mang gà quê và rau sạch, Cưới con dâu về là người giúp việc, 500 triệu, Ơn sinh thành lớn hơn biển cả)*: dẫn dắt bằng tình huống đời thực, đối lập thái độ và cú chạm cảm xúc ở nửa sau.
- **Dòng 2 — Xung đột / Gài bẫy / Lật kèo / Hóa giải (5 Hồi)**: Hook 3s → Gài bẫy/Tạo biến cố → Leo thang oan ức & Phát hiện/Chỉ điểm → Bắt quả tang tại trận & Thu hồi tang vật → Hóa giải tình thân.

**3 Luật Cứng Khi Viết & Chia Cảnh:**
1. **Luật Cầu Nối Cảnh Giao (`0%` nhảy cóc cảnh)**: Mọi chuyển đổi từ nhân vật này sang nhân vật khác hoặc từ bối cảnh này sang bối cảnh khác **bắt buộc có cảnh chuyển giao vật lý / nguyên nhân–kết quả** (ví dụ: đang 2 chị em nói chuyện → có lý do & hành động đứng dậy/bước ra cửa/quay sang nhìn → mới chuyển sang nhân vật kế tiếp). Người xem nhìn vào là hiểu ngay mạch truyện; **thà video dài hơn một chút để đủ mạch logic còn hơn cắt cụt gây khó hiểu**.
2. **Chia cảnh kèm thời lượng cụ thể từng cảnh quay**: mỗi cảnh ghi rõ thời lượng cần thiết (`3s`, `6s`, `10s`, `15s`...). Khi sang Bước 4 tạo video **bắt buộc tạo đủ thời lượng cảnh quay đó**, không tự ý cắt bớt làm cụt cảm xúc hay thiếu diễn biến.
3. **Hội thoại khẩu ngữ Việt tự nhiên**: đúng vai vế gia đình (Mẹ chồng – Con dâu – Em chồng – Chồng – Cháu nhỏ), nhất quán đại từ xưng hô xuyên suốt, câu gọn vừa nhịp Lip-Sync AI (`~155 âm tiết/phút`), tuyệt đối không dùng văn dịch máy hay thuyết giảng sáo rỗng.

---

### Bước 3 — Lập AssetBoard Đầy Đủ, Khóa Gia Phả `CHARACTER` Gốc & Chuẩn Tạo Nhân Vật Đẹp Tươi Sáng
**Tuyệt đối không nhảy vào tạo video khi chưa dựng xong trọn bộ AssetBoard** (chốt mã cố định suốt tập):

1. **Ưu tiên 100% lấy từ Kho `CHARACTER` Gốc K4 & Khóa Cứng Gia Phả (`0%` bốc nhầm vai)**:
   - Kho ảnh gốc: `Z:\.shortcut-targets-by-id\1qjnlz_54ZT5OlI9dKMelZ5PJauD4etj-\hằng thu pharma\05. Video Hoàn Thiện\K4 - Mẹ Chồng Nàng Dâu\đã đăng\CHARACTER\`
   - **Bắt buộc tra cứu trước khi chọn vai**: đọc `00_GIA_PHA_NHAN_VAT_K4.md` & `character_registry.json` (có bản gương tại `D:\AI\full studio\STUDIO_CHUAN\01_PHIM\01_K4_Chuyen_Trong_Nha\03_AssetBoard_CH_BO_PR\`, khóa chuẩn **đúng `29` nhân vật / `75` file thuộc 6 nhánh `G01..G06`**; toàn bộ nhân vật ngoại lai/trùng mã đã bị xóa sạch) và kiểm tra bằng `k4_character_registry_enforcer.py --audit`.
   - **Bộ nhân vật trụ cột G01**: **`Tuấn (G01_04a/b/c)`** ↔ **`Thảo (G01_05a/b/c — Vợ Tuấn)`** ↔ **`Bà Hạnh (G01_03a/b/c — Mẹ chồng Thảo)`** (và các tuyến gia đình đúng tên file `G01..G06`: `Bé Bơ G01_06`, `Bé Di G01_07`, `Linh G01_08`, `Thành G01_09`, `Bà Hiền G02_01`, `Ngân G02_02`, `Mai G02_03`, `Tiến G06_02` ↔ `Khánh Ly G06_03`...).
   - **Cấm tuyệt đối bốc chéo cặp vợ chồng khác tuyến** (ví dụ: cấm lấy `Khánh Ly G06_03` đóng vợ `Tuấn G01_04`). Nếu 1 nhân vật có 2 tạo hình trong cùng tập (vd trước/sau lột xác) phải tách rõ mã **`CH-2A`** và **`CH-2B`**, cấm đổi tạo hình khi chưa có cảnh thay đồ chuyển tiếp.
   - **ĐƯỢC PHÉP đẻ thêm nhân vật mới — nhưng BẮT BUỘC PHẢI THẬT ĐẸP & ĐÚNG QUY TẮC MÃ (`0%` trùng mã · `0%` mặt xấu)**:
     1. **Được phép tạo nhân vật mới / nhánh gia đình mới (`G07`, `G08`... hoặc thành viên mới)** khi muốn mở rộng tuyến vai, miễn **nhan sắc phải thật đẹp, sáng sang, thần thái cuốn hút** (ngang hoặc vượt `Thảo G01_05a`, `Tuấn G01_04b`, `Trang G05_03b`; tham khảo trai xinh gái đẹp Pinterest; ảnh nào chưa đẹp/bị tối xám → xóa tạo lại ngay trước khi nhập kho).
     2. **Xin mã tuần tự không trùng** qua `k4_character_registry_enforcer.py --next-code G0x` (mỗi mã `G0x_yy` thuộc **duy nhất 1 nhân vật**, đổi trang phục gắn `a/b/c`).
     3. **Đặt tên & nhập kho chuẩn 1 lệnh**: `G0x_yy[a-z]? - <Tên> (<Quan hệ gia phả / Vai trò>) [<Trang phục> - Studio Master].png` (sheet 2 khung `1:1` sáng trong `mean_luma >= 118`), chạy `k4_character_registry_enforcer.py --register "<file.png>" --personality "<tính cách>"` để tự động kiểm định & đồng bộ ngay vào `CHARACTER\`, `character_registry.json`, `00_GIA_PHA_NHAN_VAT_K4.md` và `STUDIO_CHUAN`.

2. **Chuẩn Tạo Nhân Vật Mới MẶC ĐỊNH ĐẸP – TƯƠI SÁNG – HÚT MẮT (trên ChatGPT Plus)**:
   - **Mốc nhan sắc tối thiểu bắt buộc**: Mọi nhân vật trẻ/chính/phụ tạo mới **ít nhất phải đẹp ngang hoặc đẹp hơn** dàn cast chuẩn của kênh: **`Vợ chồng nhà Bé Bơ`, `Thảo (G01_05a)`, `Tuấn (G01_04b)`, `Linh (G01_08)`, `Thành (G01_09)`, `Ngân (G02_02)`, `Tú (G03_02)`, `Lam (G03_03)`, `Hà (G03_04)`**.
   - **Tham khảo mẫu trai xinh gái đẹp Pinterest**: Được phép và khuyến khích lấy nguồn tham khảo nhan sắc/thần thái **trai xinh gái đẹp Á Đông (Việt/Hàn/Trung) trên Pinterest** (có sẵn kho cục bộ `D:\AI\full studio\output\Pinterest_200_Nu_Xinh\` hoặc tìm thêm mẫu nam/nữ đẹp trên Pinterest) để đảm bảo gương mặt có gu, thanh tú, sắc nét, thần thái cuốn hút thay vì mặt AI thô đại trà. **Ảnh nào tạo ra chưa đủ đẹp/sáng → loại & tạo lại ngay trước khi chốt AssetBoard.**
   - **Làn da, tóc & ánh sáng**: Da tươi sáng, mịn trong tự nhiên, có ánh sáng trong mắt (`clear eye catchlights`), tóc bồng bềnh óng mượt, trang điểm trong trẻo nhẹ nhàng, trang phục sáng sang phẳng phiu; ánh sáng ban ngày tự nhiên **tươi sáng, trong trẻo (`bright airy high-key natural daylight, clean flattering light`)**, nền nhà sáng ấm có bokeh mềm mượt (`85mm f/1.8` cận mặt + `50mm f/2.0` toàn thân). **CẤM** tạo nhân vật mặt tối sạm, xám xịt, ám vàng đục, contrast gắt hoặc già/sần xấu.

3. **Chuẩn Tạo Bối Cảnh (`BO-*`) ĐẸP – TƯƠI SÁNG – CHÂN THỰC (tham khảo Pinterest Kiến trúc / Nội thất)**:
   - Áp đúng chuẩn thẩm mỹ cao như nhân vật: **bối cảnh nào tạo ra tối om, màu đục xám, bố cục thô hoặc méo kiến trúc AI → loại và tạo lại ngay trước khi chốt AssetBoard**.
   - **Không gian hiện đại (nhà phố, biệt thự, chung cư, phòng khách, bếp, nhà hàng, văn phòng)**: tham khảo kiến trúc & nội thất đẹp trên **Pinterest**, ánh nắng cửa sổ tự nhiên tươi sáng trong trẻo (`bright airy natural daylight`), sạch sẽ gọn gàng, sang ấm có chiều sâu (đúng gu nền nhà trong ảnh gốc `G01_05a Thảo` & `G01_04b Tuấn`).
   - **Không gian nhà quê / ngoài sân / chợ / đường phố** (khi kịch bản yêu cầu): vẫn giữ ánh sáng tự nhiên trong trẻo, ấm áp, có chiều sâu điện ảnh, màu sắc tươi thật — **CẤM** bối cảnh tối sầm, bẩn đục hay giả nhựa AI.
   - **Bố cục chuẩn 2 khung (`2-Panel Character Sheet 1:1`)**: Trái = cận mặt từ ngực trở lên; Phải = toàn thân từ đầu tới chân tỷ lệ cân đối; ngăn cách bằng **1 đường kẻ trắng mảnh ở giữa**, `0%` chữ/watermark.
   - **Mẫu Prompt Chuẩn ChatGPT Plus (khi tạo nhân vật mới hoặc đổi trang phục từ ảnh gốc)**:
     ```text
     Photorealistic live-action 2-panel character reference sheet (1:1 square) split cleanly by a thin vertical white line in the center:
     - Left panel: chest-up close-up portrait (85mm f/1.8), soft natural expression looking slightly toward camera.
     - Right panel: full-body head-to-toe standing shot (50mm f/2.0) in a bright, clean, modern Vietnamese home interior with soft creamy bokeh.
     Subject: [Mô tả nhân vật — attractive modern Vietnamese TV drama lead, refined harmonious facial features, bright fair luminous natural skin with healthy glow, clear bright eyes with catchlights, neat glossy hair, fresh light natural makeup, well-fitted clean elegant outfit: ...].
     Lighting & Color: bright, airy, clean high-key natural daylight, flattering soft skin tones, true-to-life fresh vibrant colors, cinematic TV drama quality. No harsh shadows, no dull/muddy/yellowish skin, no dark moody tint, no text, no watermark.
     ```

| Nhóm | Quy ước mã | Yêu cầu bắt buộc | Ví dụ |
| :--- | :---: | :--- | :--- |
| **Nhân vật** | `CH-1`, `CH-2`, `CH-3`... | Ưu tiên từ kho `CHARACTER` gốc (đúng gia phả); tạo mới phải đạt chuẩn **Đẹp & Tươi Sáng** ở trên | `CH-1` = Tuấn (`G01_04b`), `CH-2` = Thảo (`G01_05a`), `CH-3` = Bà Hạnh (`G01_03a`) |
| **Bối cảnh** | `BO-1`, `BO-2`, `BO-3`... | Đủ các không gian thật trong kịch bản (phòng khách, bếp, sân nhà, phòng ngủ, nhà hàng...), sáng đẹp, khóa hướng ánh sáng | `BO-1` = Phòng khách nhà phố sáng ấm, `BO-2` = Gian bếp gia đình |
| **Đạo cụ** | `PR-1`, `PR-2`... | Mọi đạo cụ cốt truyện & tang vật (hoặc `SP_*_CUTOUT.png` nếu tập có lồng sản phẩm) | `PR-1` = Lồng gà quê & giỏ rau, `PR-2` = Phong bì tiền, `PR-3` = Hộp `SP_..._CUTOUT.png` |

---

### Bước 4 — Tạo Video Trên Google Flow (Gom Cụm `8s–15s` + Nạp Đủ Refs + Tag Cứng Mã + Nối Frame Cuối)
1. **Model & Tài khoản**: Ưu tiên **Google AI ULTRA** trước; trên Flow chạy **`Omni 1.1 Flash` trước → chỉ chuyển sang `Omni 1.2 Flash` khi `1.1` dừng** (`0% Veo`).
2. **Gom theo CỤM HÀNH ĐỘNG linh động (`8s–15s`/clip), KHÔNG băm vụn 15–22 clip 2–3s rời nhau**:
   - Tập `50–65s` chia gọn thành **`5–7` cụm diễn biến liền mạch** (chọn linh động `8s / 10s / 12s / 15s` theo số chữ thoại ~`2.3–2.7 chữ/giây`; cuối cụm luôn **neo đuôi bằng 1 biểu cảm giữ chậm** để không bị Flow tự bịa cảnh thừa).
   - Bên trong mỗi cụm `8s–15s` cho phép chuyển `2–4` góc máy nối tiếp (`70%–80%` cận cảnh `CU/ECU`) trong cùng 1 bối cảnh để ánh sáng, mặt và giọng khớp 100%; vào hậu kỳ cắt sạch đoạn thừa đầu/đuôi về nhịp `1.5s–2.2s/cắt`.
   - Chỉ tách clip ngắn `4s–6s` khi đổi sang bối cảnh mới hoàn toàn hoặc đặc tả đạo cụ/sản phẩm `SKU_REF`.
   - Với 2 cụm liên tiếp cùng bối cảnh: **trích frame cuối rõ nhất của cụm trước** làm ảnh neo đầu vào cho cụm sau (kèm ảnh gốc `CH-*` để giữ nét mặt).
3. **Nạp đầy đủ ảnh tham chiếu (`refs`)** từ AssetBoard cho từng cảnh quay (`CH-*`, `BO-*`, `PR-*` xuất hiện trong cảnh đó) và **tag cứng mã trực tiếp trong prompt**:
   ```text
   IMAGE XUẤT HIỆN:
   - image 1: CH-1 (Tuấn)
   - image 2: CH-2 (Thảo)
   - image 3: BO-1 (Phòng khách)
   - image 4: PR-1 (Phong bì tiền)

   DIỄN BIẾN:
   Trong BO-1, CH-1 bước tới ôm chặt CH-2, tay CH-2 run run giữ PR-1 áp vào ngực...
   ```
4. **Xuất tỷ lệ**: `9:16` (`1080×1920`) lưu thư mục gốc hoàn thiện; nếu dự án yêu cầu bản ngang `16:9` (`1920×1080`) thì tạo lượt độc lập trên Flow và lưu tách vào thư mục con `Ngang\` (không crop chéo). Không chữ/phụ đề/logo trong prompt.

---

### Bước 5 — Ngôn Ngữ Máy Quay Chủ Đạo (`70%–80% CU/ECU`) + Nhịp Dựng Sống + QC Đầu Ra
1. **Cận cảnh / Cực cận (`CU`/`ECU` — `70%–80%`) làm chủ đạo**:
   - Tập trung đặc tả ánh mắt, hàng mi rưng rưng, giọt nước mắt, khóe môi mím chặt, đôi bàn tay run/ôm/đẩy và đặc tả đạo cụ (`PR-*`). Đây là linh hồn giúp phim chạm cảm xúc mạnh.
2. **Toàn cảnh / Trung cảnh (`WS`/`MLS` — `20%–30%`) đi đúng theo kịch bản**:
   - Dùng để mở bối cảnh mới (`BO-*`), xác lập vị trí đứng/ngồi của các nhân vật và quay rõ các động tác chuyển giao/bước đi/va chạm giữa các cảnh (không nhảy cóc không gian).
3. **Nhịp dựng, Phối Nhạc Shazam Video Mẫu × Kho Nhạc Kịch Tính & Âm Thanh Điện Ảnh**:
   - Cắt dựng gọn sắc (`1.5s–2.2s/cắt`), đan xen reaction cận mặt ngắn (`0.8s–1.5s`) của người đối diện.
   - **Phối nhạc đa hồi bắt buộc (`hybrid_bgm_plan_<slug>.json`)**: kết hợp **nhạc nền Shazam/Demucs tách trực tiếp từ video mẫu** (giữ đúng màu cảm xúc viral ở Hook & đỉnh cao trào Hồi 4) với **kho nhạc gay cấn/cảm động & bridging stingers có sẵn** (`bgm_k4_chuyen_trong_nha_shazam\` & `STUDIO_CHUAN\01_PHIM\00_Nhac_Nen_K4_Shazam\`), áp dụng **Silence-Drop `0.6s–1.2s`** ngay trước câu lật kèo, giữ trọn **SFX hiện trường** (bước chân, chén bát, đóng mở cửa, hơi thở, tiếng nấc) và chuẩn hóa **`-14.0 LUFS`** (`0%` lặp/đứt từ).
4. **Sản phẩm thật (`SKU_REF`) & Mặt bàn sạch**:
   - Chỉ lồng ghép sản phẩm khi kịch bản yêu cầu (thường ở hồi kết `>= 70%` thời lượng), bắt buộc nạp đúng ảnh thật `SP_*_CUTOUT.png`, không đọc công dụng như quảng cáo cứng (tuân thủ `pharmaceutical-ad-compliance-vn`).
   - Ở các cảnh thoại nhiều người không có `SKU_REF` và không có đạo cụ bàn ăn, giữ mặt bàn trống gọn gàng (`0%` hộp trắng giả).
5. **Kiểm duyệt bắt buộc trước bàn giao (`video-qc-gate` + `video-qc-auditor`)**:
   - Chạy `video_qc_gate.py inspect <final.mp4>` và gọi subagent `video-qc-auditor` soi đủ 100% cú cắt, logic cảnh chuyển giao, thoại sạch `0%` lặp/đứt từ, `0%` logo AI, đúng quy chuẩn đặt tên và vùng an toàn `9:16` (căn giữa `X=540`).

---

## Bảng Tra Nhanh 8 Công Cụ Kiểm Định Tự Động (`scripts/`)

Môi trường Python chuẩn:
```powershell
$py = "D:\AI\full studio\voice-studio\.venv\Scripts\python.exe"
$k4 = "D:\AI\full studio\.agents\skills_modules\k4-chuyen-trong-nha-director\scripts"
```

| Script | Công dụng chính | Lệnh tự kiểm định |
| :--- | :--- | :--- |
| [`k4_character_registry_enforcer.py`](scripts/k4_character_registry_enforcer.py) | Kiểm toán 1:1 kho `CHARACTER` 29 nhân vật `G01..G06` (`0%` file rác/trùng mã), cấp mã `--next-code` & kiểm định `--validate-new` cho nhân vật tạo mới | `& $py -X utf8 "$k4\k4_character_registry_enforcer.py" --self-test` |
| [`k4_shazam_source_bgm_archiver.py`](scripts/k4_shazam_source_bgm_archiver.py) | Tách nhạc nền sạch lời (`Demucs 48kHz`) + nhận diện `Shazam` từ video mẫu/URL lưu vào kho chuẩn & xuất bảng phối 5 hồi kết hợp kho nhạc có sẵn | `& $py -X utf8 "$k4\k4_shazam_source_bgm_archiver.py" --self-test` |
| [`vietnamese_family_dialogue_naturalizer.py`](scripts/vietnamese_family_dialogue_naturalizer.py) | Chuẩn hóa khẩu ngữ Việt Bắc/Nam, kiểm nhất quán xưng hô 2 chiều, đếm âm tiết khớp giây Lip-Sync AI | `& $py -X utf8 "$k4\vietnamese_family_dialogue_naturalizer.py" --self-test` |
| [`k4_plot_twist_and_blocking_engine.py`](scripts/k4_plot_twist_and_blocking_engine.py) | Kiểm logic nhân quả vật lý (`0%` nhảy cóc), trục `180°`, tỷ lệ cỡ cảnh (`20%–35% WS/MLS`, `65%–80% CU/ECU/MS`), xuất storyboard Flow | `& $py -X utf8 "$k4\k4_plot_twist_and_blocking_engine.py" --self-test` |
| [`k4_prop_and_evidence_tracking_ledger.py`](scripts/k4_prop_and_evidence_tracking_ledger.py) | Lập sổ cái đạo cụ/tang vật `PR-*` qua từng cảnh, chặn biến mất/dịch chuyển tức thời & hộp trắng giả | `& $py -X utf8 "$k4\k4_prop_and_evidence_tracking_ledger.py" --self-test` |
| [`k4_climax_reversal_beat_timer.py`](scripts/k4_climax_reversal_beat_timer.py) | Căn nhịp khung hình `24fps` cho cao trào Hồi 4 & hóa giải Hồi 5, gắn mốc SFX | `& $py -X utf8 "$k4\k4_climax_reversal_beat_timer.py" --self-test` |
| [`k4_family_moral_resolution_and_cta_weaver.py`](scripts/k4_family_moral_resolution_and_cta_weaver.py) | Biên kịch Hồi 5 hóa giải tình thân & lồng quà sức khỏe tinh tế sau mốc `>= 70%` thời lượng (`SP_*_CUTOUT.png`) | `& $py -X utf8 "$k4\k4_family_moral_resolution_and_cta_weaver.py" --self-test` |
| [`k4_family_conflict_escalation_and_prop_continuity_auditor.py`](scripts/k4_family_conflict_escalation_and_prop_continuity_auditor.py) | Trạm kiểm định tổng lực 7 cổng (leo thang xung đột, nhân quả, đạo cụ, trục `180°`, chống hộp giả, chuẩn bàn giao) | `& $py -X utf8 "$k4\k4_family_conflict_escalation_and_prop_continuity_auditor.py" --self-test` |

---

## Checklist Nhanh Trước Khi Render & Bàn Giao
- [ ] Đã xem trực tiếp **Video Mẫu (hình + tiếng)** và chạy **`k4_shazam_source_bgm_archiver.py`** để Shazam & lưu nhạc nền gốc vào kho.
- [ ] Kịch bản tuyến tính rõ logic, **đủ cảnh chuyển giao giữa các nhân vật/bối cảnh (`0%` nhảy cóc)**, ghi rõ thời lượng từng cảnh quay.
- [ ] Đã kiểm khóa `CHARACTER` (`k4_character_registry_enforcer.py --audit`, đúng 29 nhân vật `G01..G06`, `0%` nhân vật rác/trùng mã) và hoàn thiện **AssetBoard (`CH-*`, `BO-*`, `PR-*`)** trước khi tạo video.
- [ ] Prompt Flow nạp đủ ảnh tham chiếu, **tag cứng mã `CH-1`, `BO-1`, `PR-1`**, chạy **Ultra-First + `Omni 1.1 Flash` → `1.2 Flash` (`0% Veo`)**, tạo đủ thời lượng từng cảnh.
- [ ] **`70%–80%` Cận/Cực cận (`CU`/`ECU`)** biểu cảm chủ đạo + **`20%–30%` Toàn/Trung (`WS`/`MLS`)** theo kịch bản & chuyển giao.
- [ ] Đủ **SFX hiện trường**, **phối nhạc nền Shazam của video mẫu kết hợp kho nhạc kịch tính/cảm động có sẵn** (có Silence-Drop trước câu chốt, `-14.0 LUFS`), thoại sạch `0%` lặp/đứt từ, đã ký `PASS` qua `video-qc-gate` + `video-qc-auditor`.
