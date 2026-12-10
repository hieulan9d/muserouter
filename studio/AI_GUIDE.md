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
