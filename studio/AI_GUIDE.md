# Muse Studio — AI Agent Playbook (`AI_GUIDE.md`)

Tài liệu hướng dẫn chi tiết cho **AI Agent** (Antigravity, Claude Desktop, Cursor, hoặc agent tự động qua MCP) cách vận hành **Muse Studio (Infinite Canvas Edition)** chạy trên cổng **`18620`** và kết nối tới **MuseRouter Gateway** (`muserouter`, cổng **`18610`**).

> Xem bản tóm tắt nhanh (cheat-sheet) tại [`SKILL.md`](SKILL.md) và hướng dẫn cài đặt tại [`README.md`](README.md).

---

## 1. Kiến trúc & Cách lưu trữ Dữ liệu

Muse Studio chạy bản **Infinite Canvas** (`d:\muserouter\studio\infinite_canvas\apps\cli\dist\index.js`) đã tùy biến khóa chặt cho **Muse AI**:

- **UI & Server**: `http://127.0.0.1:18620` (health check: `GET /health` → `200 {"ok":true,...}`)
- **Thư mục dự án cục bộ (`--data-dir`)**: mặc định `d:\muserouter\studio\projects` (lưu toàn bộ workspace, ảnh, video, tài sản canvas trực tiếp trên ổ cứng PC)
- **Built-in MCP**:
  - **Stdio**: `node d:\muserouter\studio\infinite_canvas\apps\cli\dist\index.js mcp`
  - **Streamable HTTP**: `http://127.0.0.1:18620/mcp`
- **Upstream Gateway**: `http://127.0.0.1:18610/v1` (API key mặc định: `sk-muse2api-local-secret`)

### Quy tắc bất biến (Strict Muse-Only)
1. **Models**: chỉ dùng `muse-image`, `muse-video`, `muse-chat`. Mọi model khác bị chặn ở cả UI (`normalizeChannelModels`) lẫn runtime (`executeModel`).
2. **Độ phân giải Ảnh (`muse-image`)**: chỉ 3 lựa chọn:
   - `9:16` ↔ `1152x2016`
   - `16:9` ↔ `1536x864`
   - `1:1` ↔ `1024x1024`
3. **Video (`muse-video`)**: thời lượng strictly `1..10` giây (tối đa **10s**, mặc định `5s`), tỷ lệ `16:9` | `9:16` | `1:1`.

---

## 2. Các Kịch bản Mẫu End-to-End (Recipes)

### Recipe 1: Tạo nhân vật nhất quán & chuỗi ảnh (Character Consistency)
1. Kiểm tra `GET http://127.0.0.1:18620/health` và đảm bảo `muserouter` đang lắng nghe ở cổng `18610`.
2. Tạo hoặc mở workspace trong Infinite Canvas.
3. Tạo ảnh nhân vật gốc bằng `muse-image` với kích thước `9:16` (`1152x2016`) hoặc import ảnh tham chiếu từ máy.
4. Gắn ảnh nhân vật vừa tạo làm ảnh tham chiếu (reference image) cho các cảnh tiếp theo (`16:9` → `1536x864`). Khi có 1+ ảnh tham chiếu, `muse-image` tự gọi `POST /v1/images/edits` (multipart `image[]`) qua `muserouter` để giữ nhất quán nhân vật/trang phục.

### Recipe 2: Tạo Video Image-to-Video (≤10s) từ ảnh trên Canvas
1. Chọn ảnh gốc (từ ảnh tham chiếu hoặc ảnh vừa tạo bằng `muse-image`).
2. Gọi tạo video với `model: "muse-video"`, `duration` trong khoảng `1..10` (khuyên dùng `5`, `8` hoặc `10`), `size` là `16:9` / `9:16` / `1:1`.
3. Runtime `muse-video` tự mã hóa ảnh đầu tiên sang `data:image/...;base64,...`, gửi vào trường `image` của `POST /v1/videos` trên `muserouter`, rồi tự động poll `GET /v1/videos/{id}` đến khi hoàn tất và hiển thị video trực tiếp lên Canvas.

### Recipe 3: Dàn trang Storyboard & Nối Node trên Infinite Canvas
1. Đặt các thẻ ghi chú kịch bản (Note/Text) bên trái cho từng cảnh (Cảnh 1, Cảnh 2, Cảnh 3...).
2. Sắp xếp các node ảnh (`16:9 1536x864` hoặc `9:16 1152x2016`) và node video (`≤10s`) thành hàng ngang/cột rõ ràng, cách nhau đủ khoảng trống để không chồng chéo.
3. Nối dây (edges) từ ảnh tham chiếu → ảnh cảnh → video cảnh để người dùng quan sát toàn bộ mạch sản xuất trực quan trên bảng vẽ.

### Recipe 4: Dùng Trợ lý Chat (`muse-chat`) để viết Prompt điện ảnh
1. Mở Canvas AI Assistant / phiên chat với `muse-chat` (có thể đính kèm ảnh tham chiếu).
2. Nhờ `muse-chat` phân tích ánh sáng, bố cục, phong cách và viết prompt tiếng Anh chi tiết cho từng cảnh.
3. Chuyển thẳng prompt đó vào `muse-image` / `muse-video` để sinh tài sản lên bảng vẽ.

### Recipe 5: Xuất Video (`.mp4`) & Ảnh ra thư mục bất kỳ trên PC (`export_media`)
Mục tiêu: Xuất thẳng file video `.mp4` hoặc ảnh `.png`/`.jpg`/`.webp` vừa tạo trên Canvas ra một đường dẫn sạch trên ổ cứng PC (hoạt động trên cả HTTP `/mcp` và stdio MCP, **không cần mở tab trình duyệt**).

1. **Xuất theo `nodeId` trên Canvas** (cách gọn nhất sau khi tạo ảnh/video):
   ```json
   {
     "nodeId": "video-node-123",
     "outputPath": "D:\\exports\\scene_01.mp4",
     "projectId": "optional-project-id",
     "overwrite": true
   }
   ```
   *(Nếu bỏ trống `projectId`, server tự quét toàn bộ dự án đã lưu trong `FsStorage` để tìm `nodeId`.)*
2. **Xuất trực tiếp theo `key` (`storageKey`) vào một thư mục**:
   ```json
   {
     "key": "media_abc123",
     "collection": "auto",
     "outputPath": "D:\\exports\\"
   }
   ```
   - Thư mục cha chưa có sẽ được tự động tạo (`mkdir -p`).
   - Nếu `outputPath` là thư mục (kết thúc bằng `\` hoặc `/`), tên file tự đặt thành `<nodeId || key>.<ext>`.
   - Nếu `outputPath` không có đuôi mở rộng, hệ thống tự nối `.<ext>` theo `mimeType` (vd `.mp4`, `.png`).
3. **Kết quả trả về**:
   ```json
   {
     "ok": true,
     "outputPath": "D:\\exports\\scene_01.mp4",
     "bytes": 4829104,
     "mimeType": "video/mp4",
     "collection": "media",
     "key": "media_abc123",
     "nodeId": "video-node-123"
   }
   ```
   *(Cũng có thể gọi trực tiếp qua HTTP API: `POST http://127.0.0.1:18620/api/export-media` với cùng JSON body.)*

### Recipe 6: Làm Phim Hoàn Chỉnh 5 Chặng với Skills, SFX/BGM & `movie_render`
Mục tiêu: Tự động hóa trọn gói từ kịch bản → nhân vật nhất quán → keyframe → video từng cảnh → hậu kỳ ghép thành **Video Bộ Phim Hoàn Chỉnh (`.mp4`)** bằng FFmpeg (`d:\muserouter\bin\ffmpeg.exe`).

1. **Chọn kỹ năng đạo diễn (`skills_list` + `skill_read`)**:
   - Gọi `skills_list()` để xem danh sách kỹ năng trong `d:\muserouter\studio\skills\` (`phim-dien-anh`, `phim-hoat-hinh`, `tvc-san-pham`, `phim-ngan-tiktok`, và các skill do người dùng tự thêm).
   - Gọi `skill_read({ id: "phim-dien-anh" })` để đọc quy trình đạo diễn 5 chặng chi tiết.
2. **Tạo nhân vật gốc → Keyframe từng cảnh (có `referenceNodeIds`) → Video từng cảnh (`muse-video`, 5..10s)** và chờ hoàn tất qua `generation_get_status`.
3. **Xem kho SFX & BGM (`sfx_list`)**:
   - Gọi `sfx_list()` để lấy danh sách âm thanh từ `d:\muserouter\studio\assets\sfx\` và `bgm\` (kèm mô tả & gợi ý sử dụng tiếng Việt từ `audio_manifest.json`).
4. **Dựng phim hoàn chỉnh (`movie_render`)**:
   ```json
   {
     "title": "Đêm Mưa Sài Gòn 2099",
     "aspectRatio": "16:9",
     "clips": [
       { "nodeId": "video-node-1", "transition": "fadeblack", "transitionDuration": 0.6, "caption": "Thành phố không bao giờ ngủ dưới cơn mưa neon..." },
       { "nodeId": "video-node-2", "transition": "dissolve", "transitionDuration": 0.5, "caption": "Và cuộc hẹn định mệnh bắt đầu lúc nửa đêm." }
     ],
     "texts": [
       { "text": "ĐÊM MƯA SÀI GÒN 2099", "start": 0.4, "end": 3.2, "position": "center", "style": "gold" }
     ],
     "bgm": { "file": "cinematic_epic.mp3", "volume": 0.25, "fadeOut": 1.8 },
     "sfx": [
       { "file": "rain_ambient.mp3", "at": 0.0, "volume": 0.45 },
       { "file": "whoosh_cinematic.mp3", "at": 4.6, "volume": 0.85 },
       { "file": "boom_impact.mp3", "at": 0.5, "volume": 0.8 }
     ],
     "outputPath": "D:\\exports\\dem_mua_2099.mp4"
   }
   ```
   - Trả về `{ ok: true, storageKey, url, durationSec, width, height, bytes, title, outputPath }`.
   - Khi khách muốn đổi nhạc nền, sửa phụ đề hay đổi chuyển cảnh, chỉ cần gọi lại `movie_render` với các clip sẵn có!

### Recipe 7: Dựng & Edit Phim Chính Xác Từng Khung Hình bằng HyperFrames (`hf_*`)
Mục tiêu: Sử dụng `hyperframes@0.10.29` cục bộ (`d:\muserouter\studio\hyperframes_runtime\`) để dựng phim HTML/GSAP với chữ động chuyên nghiệp, xem live preview và chỉnh sửa chính xác từng khung hình.

1. **Dựng dự án ban đầu (`hf_compose`)**:
   ```json
   {
     "title": "Đêm Mưa Sài Gòn 2099",
     "aspectRatio": "16:9",
     "clips": [
       { "nodeId": "video-node-1", "transition": "fade", "caption": "Thành phố không bao giờ ngủ..." },
       { "nodeId": "video-node-2", "transition": "zoom", "caption": "Cuộc hẹn định mệnh lúc nửa đêm." }
     ],
     "texts": [
       { "text": "ĐÊM MƯA SÀI GÒN 2099", "start": 0.4, "duration": 2.8, "position": "center", "animation": "blur-in" }
     ],
     "bgm": { "file": "cinematic_epic.mp3", "volume": 0.25, "fadeIn": 0.5, "fadeOut": 1.8 },
     "sfx": [{ "file": "whoosh_cinematic.mp3", "at": 4.7, "volume": 0.85 }],
     "autoRender": true,
     "quality": "looks"
   }
   ```
2. **Chỉnh sửa chi tiết từng khung hình**:
   - Đọc mã nguồn: `hf_read_file({ hfProjectId, path: "index.html" })`
   - Sửa HTML/CSS/GSAP: `hf_write_file({ hfProjectId, path: "index.html", content: "..." })`
   - Kiểm tra timeline & 0 lỗi: `hf_cli({ hfProjectId, args: ["timeline"] })` và `hf_cli({ hfProjectId, args: ["check", "--json"] })`
   - Mở **HyperFrames Studio live preview**: `hf_preview({ hfProjectId })` → gửi `previewUrl` cho khách xem trực tiếp.
   - Xuất bản cuối sắc nét: `hf_render({ hfProjectId, quality: "delivery", outputPath: "D:\\exports\\final.mp4" })`.

### Recipe 8: Phim Ngắn Dọc Drama V51 (`nam-drama-muse-v51`) & Cổng Kiểm Duyệt QC (`video_qc_inspect`)
Mục tiêu: Sản xuất phim ngắn dọc `9:16` chuẩn điện ảnh V51 (khóa nhân vật, `SEAT_LOCK`, `STRICT SILENCE LOCK`, font `BeVietnamPro`, nhạc drama & foley thật) và nghiệm thu qua cổng QC độc lập (`ffprobe.exe` + `faster-whisper`).

1. **Đọc skill chính & mô-đun con theo nhu cầu**:
   - `skill_read({ id: "nam-drama-muse-v51" })` → nắm 4 nguyên tắc V51 và danh sách `subModules`.
   - `skill_read_file({ id: "nam-drama-muse-v51", path: "01_Skills_Va_Dac_Vu/03_Kho_Mo_Dun_Lam_Phim/k4-chuyen-trong-nha-director/SKILL.md" })` khi cần đào sâu kịch bản K4/gia đình.
2. **Dựng phim 9:16 bằng `hf_compose`** (tự động nạp font `BeVietnamPro-SemiBold.ttf` / `BeVietnamPro-Bold.ttf` từ `studio/assets/fonts/`, kết hợp `dram_quiet_tension.mp3` / `dram_thrill.mp3` / `piano_warm_family.mp3` và 4 SFX drama foley/impact).
3. **Kiểm duyệt độc lập 2 tầng (`video_qc_inspect`)**:
   ```json
   {
     "key": "<storageKey-tu-hf_compose>",
     "hookEndSec": 4.5
   }
   ```
   - Chạy `video_qc_gate.py` (dùng `d:\muserouter\bin\ffmpeg.exe`, `d:\muserouter\bin\ffprobe.exe` và `faster-whisper` trong `.venv`), xuất 4 bảng ảnh QC (`QC_SPEAKER_LIPSYNC_STRIP.jpg`, `QC_TRANSITION_PAIRS.jpg`, …) và `.qc_audit.json`.
   - Kiểm tra lỗi nhép miệng / chuyển cảnh / hụt thoại; nếu có lỗi thì sửa bằng `hf_write_file` + `hf_render` và chạy lại `video_qc_inspect` trước khi bàn giao.

---

## 3. Xử lý Lỗi & Khắc phục Sự cố (Troubleshooting)

| Tình huống lỗi | Nguyên nhân | Cách Agent xử lý |
|---|---|---|
| Không kết nối được `http://127.0.0.1:18620` (`/health` hoặc `/mcp`) | Muse Studio chưa khởi động | Nhắc người dùng nhấp đúp `d:\muserouter\musestudio.exe` hoặc chạy `d:\muserouter\start_studio.bat`. Kiểm tra log tại `d:\muserouter\studio\studio.log`. |
| Lỗi kết nối tới `127.0.0.1:18610` / HTTP `502`/`503` | MuseRouter gateway chưa chạy hoặc hết phiên cookie muse.ai | Nhắc người dùng chạy `d:\muserouter\start_all.bat` và kiểm tra tài khoản trên gateway `18610`. |
| Lỗi từ chối kích thước ảnh | Truyền sai tỷ lệ/pixel (vd `4:3`, `512x512`, `1920x1080`) | Chỉ dùng 1 trong 3 giá trị hợp lệ: `9:16` (`1152x2016`), `16:9` (`1536x864`), `1:1` (`1024x1024`). |
| Lỗi thời lượng video | Truyền `duration < 1` hoặc `duration > 10` | Giới hạn lại `duration` trong `1..10` giây (`5`, `8`, hoặc `10`). |
| Lỗi model không được hỗ trợ | Truyền model ngoài Muse AI | Chỉ sử dụng `muse-image`, `muse-video`, `muse-chat`. |
| Không tìm thấy `apps/cli/dist/index.js` | Chưa build gói Infinite Canvas CLI | Chạy `pnpm build:cli` trong thư mục `d:\muserouter\studio\infinite_canvas`. |
