# Skill Swarm Làm Phim Nam Drama Muse (V52 Role-Isolated Swarm Kit)

Bộ **Kỹ Năng Swarm Đa Tác Tử Cách Ly Vai Trò (V52)** dùng để sản xuất chuỗi phim ngắn dọc `9:16` (`1080×1920`, `30fps`, `-14.0 LUFS`, `0px` viền đen, `100%` khớp khẩu hình) trên **Full Muse (`muse-image` + `muse-video`)** với chất lượng điện ảnh ổn định và **`0%` rập khuôn giữa các tập**.

---

## 1. Kiến Trúc Swarm V52 — 6 Vai Trò Cách Ly Tuyệt Đối

Mỗi đặc vụ chỉ nạp đúng bộ skill trong thư mục vai trò của mình tại [`01_Skills_Theo_Vai_Tro/`](./01_Skills_Theo_Vai_Tro/) và **chỉ được ghi đúng phân khu đầu ra được cấp phép**:

| Vai trò | Thư mục Skill | Quyền ghi duy nhất | Nhiệm vụ cốt lõi |
| :--- | :--- | :--- | :--- |
| **`@coordinator`** | [`00_coordinator/`](./01_Skills_Theo_Vai_Tro/00_coordinator/AGENT.md) | Hàng đợi & điều phối `SERIES_VARIETY_LEDGER.json` | Giữ **Single-Slot FIFO Queue** (`1` tập/lượt), không tự viết code hay render |
| **`@showrunner`** | [`01_role_showrunner/`](./01_Skills_Theo_Vai_Tro/01_role_showrunner/AGENT.md) | `output/<EP>/01_blueprint/` | Viết kịch bản, chia **60/120**, xoay **6 Hook**, kiểm tra `variety_ledger_tool.py check` |
| **`@director`** | [`02_role_director/`](./01_Skills_Theo_Vai_Tro/02_role_director/AGENT.md) | `output/<EP>/02_keyframes/` | Chạy 20 cổng Pre-Shoot, chuẩn bị ref, xuất `kf_Sxx.jpg` & `Check_KFs.jpg` |
| **`@producer`** | [`03_role_producer/`](./01_Skills_Theo_Vai_Tro/03_role_producer/AGENT.md) | `output/<EP>/03_production/` | Quay `muse-video` (tối đa 5 luồng), lọc `faster-whisper`, dựng hậu kỳ & chạy `inspect` |
| **`@qc-auditor`** | [`04_role_qc_auditor/`](./01_Skills_Theo_Vai_Tro/04_role_qc_auditor/AGENT.md) | `output/<EP>/04_qc_reports/` *(100% Read-Only với tài nguyên phim)* | Chấm độc lập **Gate 1 & Gate 2** trên thang `100` điểm (`>= 95` mới PASS) |
| **`@ops`** | [`05_role_ops_delivery/`](./01_Skills_Theo_Vai_Tro/05_role_ops_delivery/AGENT.md) | `output/<EP>/05_delivery/` + `record` sổ cái | Ký `.qc_pass.json`, đồng bộ 4 đích `SHA256`, ghi ledger, tạo preview & mở khóa tập kế |

---

## 2. 5 Trụ Cột Vận Hành Cốt Lõi (V52)

1. **Hàng Đợi Đơn Luồng Tuần Tự (`Sequential Single-Slot Muse Queue`)**:
   - Khi nhận yêu cầu nhiều tập (ví dụ `M01..M04`), `@coordinator` xếp hàng đợi FIFO chặt chẽ.
   - **Chỉ ĐÚNG 1 tập chạy tại một thời điểm** để tránh nghẽn `Muse API 429/502` và tránh chồng chéo nhân vật/file. Tập `N+1` chỉ mở khóa sau khi `@ops` xác nhận tập `N` đã `PASS` + đồng bộ `SHA256` + cập nhật sổ cái.
2. **Luật Thời Lượng Linh Hoạt `60/120` & Tự Tách Phần (`Part 1 / Part 2`)**:
   - Tập đơn linh hoạt **`35–60s`** (gọn `6–8` cảnh) hoặc **`60–120s`** (đầy đủ `8–15` cảnh), khóa trần **`120s`**.
   - Nếu lời thoại (~`3.5` từ tiếng Việt/giây + nhịp thở/foley) vượt `120s` hoặc có 2 nhịp cao trào rõ rệt -> tự tách **Phần 1** (`~60s`, cắt cliffhanger + *"Bấm theo dõi xem tiếp Phần 2"*) và **Phần 2** (`~60s`, giải quyết + CTA).
3. **6 Chế Độ Hook Luân Phiên & Sổ Cái Chống Lặp (`SERIES_VARIETY_LEDGER.json`)**:
   - Hỗ trợ đầy đủ 6 kiểu mở đầu: `IN_MEDIA_RES`, `COLD_LINE_ECU`, `HITCHCOCK_SECRET`, `CONFRONTATION_OPEN`, `SILENT_CONTRAST`, `CLIMAX_FLASH_FORWARD`.
   - Công cụ [`variety_ledger_tool.py`](./02_Cong_Cu_Va_Scripts/variety_ledger_tool.py) chặn cứng việc lặp lại `hook_mode`, `setting` (bối cảnh), hoặc `reveal_prop` (vật chứng) trong **2 tập gần nhất**.
4. **Kiểm Duyệt Độc Lập 2 Cổng Thang 100 Điểm (`PASS >= 95` & `0` Hard Fail)**:
   - **Gate 1 (Keyframe + Đa dạng)**: G01 Cast 1:1 Lock (`25`) + Seat Lock & OTS Eyeline (`25`) + Đạo cụ/giấy sạch không chữ rác (`25`) + Chuẩn 60/120 & Variety Ledger (`25`).
   - **Gate 2 (Video Thành Phẩm)**: Kỹ thuật & Audio `-14.0 LUFS` (`15`) + Hook đúng `hook_mode` không lặp (`15`) + `QC_SPEAKER_LIPSYNC_STRIP` (`25`, `0%` lip-bleed) + `QC_TRANSITION_PAIRS` (`20`, mạch nhân quả & eyeline) + Nhất quán ghế/đạo cụ (`15`) + CTA căn giữa `X=540` & nhịp cảm xúc (`10`).
5. **Giao Thức Sửa Lỗi Tối Đa 2 Vòng (`Max 2 Retries Escalation`)**:
   - Lần 1 (`Surgical Fix`): sửa phẫu thuật đúng shot lỗi.
   - Lần 2 (`Tactical Change`): đổi góc máy / tách thoại / đổi framing.
   - Quá 2 vòng vẫn `FAIL` -> **DỪNG NGAY** (`ESCALATED_TO_COORDINATOR`) để trình người dùng quyết định.

---

## 3. Cấu Trúc Thư Mục Trọn Gói

- [`01_Skills_Theo_Vai_Tro/`](./01_Skills_Theo_Vai_Tro/): 6 gói vai trò tách biệt (`00_coordinator` .. `05_role_ops_delivery`) kèm `cinema-grammar-pack/`.
- [`02_Cong_Cu_Va_Scripts/`](./02_Cong_Cu_Va_Scripts/):
  - `muse_driver.py`: Driver chuẩn gọi `muse-image` (`9:16`) & `muse-video` (`5–10s`), đọc key từ `MUSE_API_BASE` / `MUSE_API_KEY` hoặc `muse-api.json`.
  - `variety_ledger_tool.py`: Quản lý `SERIES_VARIETY_LEDGER.json` (`init`, `check`, `record`, `--self-test`).
  - `swarm_episode_runner_template.py`: Script chạy mẫu theo từng stage (`--stage 1` / `2` / `3` / `23`), hỗ trợ đủ 6 `hook_mode`, `Kodak 2383 Lifted`, mix 4-bus `-14.0 LUFS`, fallback `h264_nvenc` -> `libx264`.
  - `video_qc_gate.py` & `safe_zone_9x16.py`: Trạm xuất bảng soi QC và kiểm tra vùng an toàn `X=540`.
- [`03_Tai_Nguyen_Mau/`](./03_Tai_Nguyen_Mau/): Kho `sfx/` (4 file), `bgm/` (3 file), `fonts/` (`BeVietnamPro-SemiBold.ttf`, `BeVietnamPro-Bold.ttf`).
- [`04_Swarm_Office_3D_UI/`](./04_Swarm_Office_3D_UI/): Giao diện **Văn Phòng Phim Trường 3D Three.js** (`swarm_office_server.py`, `index.html`, `start_3d_office.bat`) theo dõi trực tiếp hoạt động Swarm (`members.json`, `board.jsonl`) và mô phỏng luồng tập phim V52.
- [`requirements.txt`](./requirements.txt) & [`muse-api.example.json`](./muse-api.example.json): Thư viện Python & mẫu cấu hình API (`0%` key thật).

---

## 4. Cài Đặt Nhanh Trên Máy Mới & Bật Văn Phòng 3D

```powershell
# 1. Yêu cầu Python 3.10+ và FFmpeg + FFprobe trong PATH (hoặc đặt FFMPEG_BIN / FFPROBE_BIN)
pip install -r requirements.txt

# 2. Tạo file cấu hình Muse API từ mẫu (KHÔNG commit muse-api.json lên Git)
copy muse-api.example.json muse-api.json
# Điền baseUrl và apiKey của bạn vào muse-api.json (hoặc đặt biến môi trường MUSE_API_BASE, MUSE_API_KEY)

# 3. Tự kiểm tra bộ công cụ
python 02_Cong_Cu_Va_Scripts/variety_ledger_tool.py --self-test
python 02_Cong_Cu_Va_Scripts/safe_zone_9x16.py --self-test
```

### Bật Giao Diện Văn Phòng Phim Trường 3D (`04_Swarm_Office_3D_UI/`)
- **Cách 1 (1-Click trên Windows)**: Nhấp đúp [`04_Swarm_Office_3D_UI/start_3d_office.bat`](./04_Swarm_Office_3D_UI/start_3d_office.bat) -> tự mở cổng `8787` và trình duyệt tại `http://127.0.0.1:8787`.
- **Cách 2 (Dòng lệnh, chỉ định thư mục swarm tùy chọn)**:
  ```powershell
  python 04_Swarm_Office_3D_UI/swarm_office_server.py --port 8787 --swarm-dir "<duong_dan_.system_generated/swarm>"
  ```
  *(Hỗ trợ xoay 3D OrbitControls, nhấn vào từng trạm/avatar để soi vai trò & tin nhắn mới nhất, và bật chế độ **Mô phỏng V52** xem luồng dữ liệu chạy giữa 6 vai trò).*

Xem quy trình vận hành chi tiết từng bước từ A–Z tại [HUONG_DAN_SU_DUNG.md](./HUONG_DAN_SU_DUNG.md).
