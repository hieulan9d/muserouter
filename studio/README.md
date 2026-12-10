# Muse Studio — Infinite Canvas Edition

> **Dành cho AI Agent & Developer:**
> - **AI Agent Skill (Cheat-sheet & Quy chuẩn):** [`SKILL.md`](SKILL.md) *(mirror tại [`.agents/skills/muse-studio/SKILL.md`](../.agents/skills/muse-studio/SKILL.md))*
> - **AI Agent Playbook (Recipes & Troubleshooting):** [`AI_GUIDE.md`](AI_GUIDE.md)

**Muse Studio** chạy giao diện **Infinite Canvas** (tùy biến từ dự án nguồn mở MIT [`basketikun/infinite-canvas`](https://github.com/basketikun/infinite-canvas)) trên cổng **`18620`**, kết nối trực tiếp tới **MuseRouter Gateway** (`muserouter`, cổng **`18610`**) để tạo ảnh, tạo video (≤10s), quản lý ảnh tham chiếu, trò chuyện AI trên bảng vẽ vô hạn và điều khiển trực tiếp qua **MCP** — toàn bộ dự án và tài sản lưu cục bộ trong `d:\muserouter\studio\projects`.

---

## 1. Quy chuẩn Muse AI Only (Ràng buộc nghiêm ngặt)

Muse Studio được cấu hình sẵn kênh **Muse AI** (`http://127.0.0.1:18610/v1`, key `sk-muse2api-local-secret`) và khóa nghiêm ngặt chỉ dùng model **Muse AI** (mọi model ngoài Muse hoặc thông số vượt giới hạn đều bị chặn ngay tại UI & runtime):

| Hạng mục | Quy chuẩn cho phép |
|---|---|
| **Models** | Chỉ dùng Muse AI: `muse-image` (Ảnh), `muse-video` (Video), `muse-chat` (Chat) |
| **Độ phân giải Ảnh** | Chỉ 3 kích thước chuẩn:<br>• `9:16` → **`1152×2016`**<br>• `16:9` → **`1536×864`**<br>• `1:1` → **`1024×1024`** |
| **Thời lượng Video** | Từ **`1` đến tối đa `10` giây** (`1..10s`, mặc định `5s`, không hỗ trợ > 10s) |
| **Tỷ lệ Video** | `16:9`, `9:16`, `1:1` |

---

## 2. Khởi động nhanh (Windows)

### Bước 1: Chạy MuseRouter Gateway (cổng `18610`)
Nếu `muserouter` chưa chạy, khởi động bằng:
```bat
start_all.bat
```
*(Hoặc `d:\muserouter\.venv\Scripts\python.exe -m muse2api`.)*

### Bước 2: Chạy Muse Studio (cổng `18620`)
- **Cách 1 (Khuyên dùng):** Nhấp đúp **`d:\muserouter\musestudio.exe`** (ứng dụng Windows native kèm biểu tượng `∞` Infinite Canvas — tự chạy nền `node studio\infinite_canvas\apps\cli\dist\index.js serve --port 18620 --data-dir d:\muserouter\studio\projects`, ghi log vào `studio\studio.log`, mở cửa sổ Edge/Chrome app ngay lập tức và không khởi chạy trùng nếu cổng `18620` đã hoạt động).
- **Cách 2 (Terminal / PowerShell):** Nhấp đúp **`start_studio.bat`** hoặc chạy:
```powershell
.\start_studio.ps1
```

Tùy chọn dòng lệnh cho `start_studio.ps1`:
- `-Port 18625`: đổi cổng lắng nghe (hoặc đặt biến môi trường `MUSE_STUDIO_PORT`).
- `-DataDir "D:\MyProjects"`: đổi thư mục lưu dự án (hoặc đặt biến môi trường `MUSE_STUDIO_DATA_DIR`).
- `-NoBrowser`: chỉ chạy server, không tự mở trình duyệt.
- `-RegularTab`: mở như tab trình duyệt thường thay vì app window.

### Biến môi trường & Endpoints
| Biến / Endpoint | Mặc định | Mô tả |
|---|---|---|
| `MUSE_STUDIO_HOST` | `127.0.0.1` | Địa chỉ bind của Muse Studio |
| `MUSE_STUDIO_PORT` | `18620` | Cổng của Muse Studio |
| `MUSE_STUDIO_DATA_DIR` | `d:\muserouter\studio\projects` | Thư mục lưu dữ liệu dự án Infinite Canvas |
| `MUSE2API_URL` | `http://127.0.0.1:18610` | URL của MuseRouter Gateway |
| Health Check | `http://127.0.0.1:18620/health` | Kiểm tra trạng thái server (`200 {"ok":true,...}`) |
| Built-in HTTP MCP | `http://127.0.0.1:18620/mcp` | Endpoint MCP HTTP tích hợp sẵn của Infinite Canvas |

---

## 3. Cấu hình MCP cho AI Agent

Infinite Canvas tích hợp sẵn **MCP Server** (hỗ trợ cả **Stdio** và **HTTP `/mcp`**) đồng bộ trực tiếp lên bảng vẽ đang mở tại `http://127.0.0.1:18620`:

### Cách A: Stdio MCP (Antigravity / Claude Desktop / Cursor)
Thêm vào `mcp_config.json` / `claude_desktop_config.json` / `.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "muse-studio": {
      "command": "node",
      "args": [
        "d:\\muserouter\\studio\\infinite_canvas\\apps\\cli\\dist\\index.js",
        "mcp"
      ]
    }
  }
}
```

### Cách B: Streamable HTTP MCP (kết nối trực tiếp server đang chạy)
```json
{
  "mcpServers": {
    "muse-studio": {
      "url": "http://127.0.0.1:18620/mcp"
    }
  }
}
```

### Xuất Video / Ảnh ra máy tính qua MCP (`export_media`)
AI Agent có thể gọi trực tiếp MCP tool **`export_media`** (hoặc `POST http://127.0.0.1:18620/api/export-media`) để xuất bất kỳ video `.mp4` hay ảnh `.png`/`.jpg`/`.webp` nào ra thư mục tùy chọn trên PC (không cần mở trình duyệt):
- Tham số: `outputPath` (bắt buộc — đường dẫn file hoặc thư mục, tự tạo thư mục cha và tự nối đuôi file theo `mimeType`), `nodeId` hoặc `key` (ít nhất một trong hai), tùy chọn `collection` (`"auto" | "media" | "images"`), `projectId`, `overwrite` (mặc định `true`).
- Ví dụ: `export_media({ nodeId: "video-1", outputPath: "D:\\exports\\scene1.mp4" })` → trả về `{ ok: true, outputPath, bytes, mimeType, collection, key, nodeId }`.

> **Lưu ý:** Đảm bảo `muserouter` (`start_all.bat`, cổng `18610`) và Muse Studio (`musestudio.exe` / `start_studio.bat`, cổng `18620`) đang chạy trước khi AI Agent tạo ảnh/video.

*(Ngoài ra, repo vẫn giữ sẵn Python MCP bridge `d:\muserouter\studio\mcp_server.py` đi kèm FastAPI backend `python -m studio.run_studio` nếu cần chạy quy trình Python thuần/headless.)*

---

## 4. Xây dựng lại từ mã nguồn (nếu chỉnh sửa UI / Launcher)

- **Rebuild Infinite Canvas CLI + UI:**
  ```powershell
  cd d:\muserouter\studio\infinite_canvas
  pnpm build:cli
  ```
- **Rebuild `musestudio.exe`:**
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File d:\muserouter\studio\launcher\build_exe.ps1
  ```
