# Skill Tạo Video Nam Drama Muse (V51 Grandmaster Kit)

Trọn bộ **Skill Đạo Diễn + Công Cụ Chạy Muse / Hậu Kỳ FFmpeg / Kiểm Duyệt QC + Kho SFX / BGM / Font Mẫu** dùng để sản xuất phim ngắn dọc `9:16` (Drama gia đình / K4 / Hành động-Giật gân) với tiêu chuẩn **"Phim nào ra phim đó"**.

## 4 Nguyên Tắc Khóa Cứng Trong Bộ Skill V51
1. **`0%` Rập Khuôn Hàng Loạt ("Phim nào ra phim đó")**: Cấm ép nhiều tập vào 1 khuôn góc máy cố định. Mỗi tập phải thiết kế bố cục, góc máy và cách lộ vật chứng riêng; hoàn thiện và nghiệm thu chuẩn từng tập một.
2. **Climax Hook Đầy Đủ Ý Nghĩa (`3.5–5.5s`)**: Trích từ nhịp cao trào giữa/cuối phim (có người nói rõ mặt & câu thoại/phản ứng rõ nghĩa -> cầu chuyển tối `#1E1D26` Lifted Bridge -> vào `S01`), `0%` cảnh tay cầm giấy câm vô nghĩa, `0%` lặp lại y nguyên cảnh Hook ngay 3 giây sau đó.
3. **Khóa Hướng Nhìn (`Eyeline`) 2 Chiều & Nhân Quả Vật Lý (`0%` Nhảy Cóc)**: Cảnh đối đáp bắt buộc dùng `OTS` / `Two-Shot` đúng trục nhìn; nhân vật mới mang bằng chứng phải đi đủ nhịp `mở cửa bước vào cầm vật chứng` → `góc 45° tự tay đặt vật chứng xuống bàn trước mặt mọi người` → `phản ứng sững sờ của những người đang ngồi`.
4. **Kiểm Duyệt Độc Lập 2 Tầng (`video_qc_gate.py` + `video-qc-auditor`)**: Tự động soi `QC_SPEAKER_LIPSYNC_STRIP.jpg` (bắt lỗi nhép nhầm / 2 người cùng mở miệng) và `QC_TRANSITION_PAIRS.jpg` (`[Khung cuối cảnh N | Khung đầu cảnh N+1]`) trước khi ký `.qc_pass.json`.

---

## Cấu Trúc Thư Mục

- [`01_Skills_Va_Dac_Vu/`](./01_Skills_Va_Dac_Vu/)
  - `01_Tru_Cot_Chinh/`: 3 Skill trụ cột (`studio-cinema-pharma-ads`, `studio-video-motion`, `studio-qc-ops`).
  - `02_Dac_Vu_Agents/`: Đặc vụ Đạo diễn (`phim-ai-director.md`) & Giám khảo Kiểm duyệt (`video-qc-auditor.md` + `SKILL.md`).
  - `03_Kho_Mo_Dun_Lam_Phim/`: 11 Mô-đun Ngôn ngữ Điện ảnh, 3D 4 góc `BO-xA..D`, Bruce Block Arc, Blocking, Suspense & Bộ kiểm toán 20 cổng (`G01..G20`).
- [`02_Cong_Cu_Va_Scripts/`](./02_Cong_Cu_Va_Scripts/)
  - `muse_driver.py`: Cầu nối gọi `muse-image` (tạo keyframe `9:16`) và `muse-video` (quay clip `5–10s` có thoại & foley).
  - `video_qc_gate.py` & `safe_zone_9x16.py`: Trạm xuất bảng kiểm duyệt QC & vùng an toàn dọc `9:16` (`X=540`).
  - `stage1_m01_bespoke_kfs.py` & `stage2_and_3_m01_bespoke.py`: Bộ script mẫu hoàn chỉnh của tập chuẩn **M01 Bespoke** (5 luồng song song, Whisper chống lặp/hụt chữ, J/L-Cut, Silence Drop, màu Kodak 2383 Lifted Floor, mix 4 tầng `-14.0 LUFS`).
- [`03_Tai_Nguyen_Mau/`](./03_Tai_Nguyen_Mau/)
  - `sfx/`: 4 hiệu ứng âm thanh chuẩn (`Riser`, `Impact Sub Boom`, `Paper Slide`, `Clock Tick-Tock`).
  - `bgm/`: 3 nhạc nền mẫu (`dram_thrill.mp3`, `dram_quiet_tension.mp3`, `piano_warm_family.mp3`).
  - `fonts/`: Bộ chữ tiếng Việt đầy đủ dấu (`BeVietnamPro-SemiBold.ttf`, `BeVietnamPro-Bold.ttf`).
- [`requirements.txt`](./requirements.txt) & [`muse-api.example.json`](./muse-api.example.json): Danh sách thư viện Python & mẫu cấu hình Muse API.
- [`HUONG_DAN_SU_DUNG.md`](./HUONG_DAN_SU_DUNG.md): Hướng dẫn từng bước cài đặt, chuẩn bị ảnh nhân vật và chạy ra video hoàn chỉnh trên máy mới.

---

## Yêu Cầu Hệ Thống & Cài Đặt Nhanh

- **Python**: `3.10+`
- **FFmpeg + FFprobe**: Có sẵn trong `PATH` (khuyến nghị bản hỗ trợ `h264_nvenc` nếu có GPU NVIDIA; nếu không có GPU thì đổi `h264_nvenc` sang `libx264` trong script dựng).
- **Cài thư viện Python**:
  ```bash
  pip install -r requirements.txt
  ```
- **Cấu hình Muse API**: Sao chép `muse-api.example.json` thành `muse-api.json` và điền `baseUrl` + `apiKey` của bạn (hoặc đặt biến môi trường `MUSE_API_BASE` & `MUSE_API_KEY`).

Xem chi tiết quy trình 5 bước sản xuất phim từ A-Z tại [HUONG_DAN_SU_DUNG.md](./HUONG_DAN_SU_DUNG.md).
