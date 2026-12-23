# Chuẩn Đóng Gói Skill Pack Đa Agent (`swarm_templates`)

Tài liệu này mô tả cấu trúc chuẩn **`schemaVersion: 1`** để đóng gói, chia sẻ, nhập (GitHub / ZIP / thư mục) và chạy bất kỳ **Skill Pack Đa Agent (Multi-Agent Swarm)** nào trong **Muse Studio — Chợ Skill**.

---

## 1. Cấu trúc Thư mục của một Skill Pack

Mỗi Skill Pack là một thư mục nằm trong `d:\muserouter\studio\swarm_templates\<pack-id>\`:

```text
<pack-id>/
├── workflow.json                  # Khai báo metadata, danh sách agents[] và quy trình steps[]
├── 01_Skills_Theo_Vai_Tro/        # (hoặc agents/) Thư mục chứa từng vai trò Agent
│   ├── 00_coordinator/
│   │   ├── AGENT.md               # Chỉ dẫn vai trò chính của Agent
│   │   └── skills/                # (Tùy chọn) Các mô-đun SKILL.md chuyên sâu
│   ├── 01_role_showrunner/
│   │   └── AGENT.md
│   └── ...
├── 02_Cong_Cu_Va_Scripts/         # (Tùy chọn) Script Python hỗ trợ (QC, ledger, driver...)
├── 03_Tai_Nguyen_Mau/             # (Tùy chọn) BGM, SFX, Font mẫu đi kèm pack
└── README.md                      # Mô tả tổng quan pack
```

> **Tự động nhận diện (Auto-Detect):** Khi nhập một Skill Pack thô từ GitHub/ZIP/thư mục chưa có `workflow.json`, Muse Studio tự động quét các thư mục con chứa `AGENT.md` hoặc `SKILL.md` (sắp xếp theo tiền tố `00_`, `01_`, `02_`, …) và tự sinh `workflow.json` hợp lệ.

---

## 2. Cấu trúc `workflow.json` (`schemaVersion: 1`)

### Metadata gốc
| Trường | Kiểu | Bắt buộc | Mô tả |
|---|---|---|---|
| `schemaVersion` | `1` | Có | Phiên bản schema (hiện tại là `1`) |
| `id` | `string` | Có | Mã định danh duy nhất (`[a-z0-9-]+`), trùng tên thư mục |
| `name` | `string` | Có | Tên hiển thị tiếng Việt trên Chợ Skill |
| `version` | `string` | Có | SemVer (vd `"5.2.0"`) |
| `category` | `string` | Có | Nhóm chuyên môn (`video-drama`, `commercial-tvc`, `animation`, …) |
| `pricing` | `object` | Có | `{ "type": "free" }` hoặc `{ "type": "paid", "priceVnd": 499000, "buyUrl": "..." }` |
| `tags` | `string[]` | Nên có | Nhãn lọc trên Chợ Skill (`["9:16", "drama", "6-agent", "qc-gate", "ffmpeg"]`) |

### Mảng `agents[]`
Mỗi phần tử ánh xạ 1 AI Agent vào đúng thư mục vai trò của nó:
```json
{
  "id": "showrunner",
  "name": "Biên kịch Showrunner",
  "role": "showrunner",
  "folder": "01_Skills_Theo_Vai_Tro/01_role_showrunner",
  "defaultModel": "muse-chat",
  "temperature": 0.7
}
```
- `folder`: đường dẫn tương đối bên trong pack chứa `AGENT.md` (hoặc `SKILL.md`).
- `defaultModel`: luôn khóa trong hệ sinh thái Muse AI (`"muse-chat"`).

### Mảng `steps[]` — 4 Loại Khối Chuẩn (Generic Block Types)

Động cơ Đa Agent của Muse Studio chạy tuần tự mảng `steps[]` với 4 loại khối chuẩn:

1. **`type: "agent"`** — Agent tư duy / viết kịch bản / bàn giao bằng `muse-chat`:
   - `agentId`: ID agent thực thi.
   - `outputFile` / `outputFormat`: tên file đầu ra (vd `"01_blueprint/episode_blueprint.json"`, `"json"` hoặc `"markdown"`).
   - `promptTemplate` *(tùy chọn)*: mẫu yêu cầu cấu trúc JSON/đầu ra cụ thể cho agent.
   - `syncToCanvas`: `true` nếu bước cuối cần đồng bộ video/ảnh kết quả lên Bảng vẽ.

2. **`type: "media"`** — Tạo ảnh keyframe hàng loạt bằng `muse-image` (hoặc chạy script tạo ảnh tùy chỉnh của pack):
   - `agentId`: ID agent phụ trách.
   - `mediaKind`: `"image"`.
   - `aspectRatio` & `size`: chỉ dùng 3 chuẩn Muse AI (`"9:16"` / `"1152x2016"`, `"16:9"` / `"1536x864"`, `"1:1"` / `"1024x1024"`).
   - `sourceStepId`: bước chứa blueprint đầu vào.
   - `refineWithAgent` *(tùy chọn)*: `true` để agent (vd `@director`) tinh chỉnh góc máy/khung hình/prompt trong blueprint trước khi chạy `scriptPath`.
   - `scriptPath` & `scriptArgs` *(tùy chọn)*: chạy script Python/Node riêng của pack (xem Mục 2.1).

3. **`type: "script"`** — Quay video từng cảnh (`muse-video`, tối đa `10s`) + Hậu kỳ ghép phim + QC:
   - `agentId`: ID agent sản xuất (`producer`).
   - `mediaKind`: `"video"`, `aspectRatio`: `"9:16"` | `"16:9"` | `"1:1"`, `maxDuration`: `10`.
   - `concurrency`: số luồng quay song song (mặc định `5`).
   - `postEngine`: `"ffmpeg"` hoặc `"hyperframes"`, `allowHyperframes`: `true | false`.
   - `scriptPath` & `scriptArgs` / `scriptStages` *(tùy chọn)*: cắm trực tiếp script dựng phim riêng của Skill Pack.

4. **`type: "gate"`** — Cổng kiểm duyệt QC (Tự động hoặc Tạm dừng chờ người duyệt):
   - `agentId`: ID agent kiểm duyệt (`qc_auditor`).
   - `targetStepId`: bước cần kiểm duyệt.
   - `retryStepId` & `maxRetries`: bước quay lại nếu `FAIL` (tối đa `maxRetries` lần).
   - `pauseInGatedMode`: `true` → tạm dừng ở trạng thái `waiting_gate` khi người dùng chọn chế độ *Duyệt từng chặng*.

### 2.1. Cắm Script Dựng Riêng của Pack (`scriptPath`, `scriptArgs`, `scriptStages`)
Bất kỳ bước `media` hoặc `script` nào đều có thể khai báo script Python (`.py`, chạy bằng `.venv\Scripts\python.exe`) hoặc Node (`.js`/`.mjs`) đi kèm trong Skill Pack:
- `scriptPath`: đường dẫn tương đối bên trong project/pack (vd `"02_Cong_Cu_Va_Scripts/swarm_episode_runner_template.py"`).
- `scriptArgs`: mảng tham số dòng lệnh cho 1 lần chạy.
- `scriptStages`: mảng gồm nhiều mảng tham số để chạy tuần tự nhiều giai đoạn (vd Stage 2 rồi Stage 3), stream log realtime về giao diện qua SSE.
- **Biến thay thế (Template Tokens)** được động cơ tự động điền vào `scriptArgs` / `scriptStages`:
  - `{{runDir}}` — thư mục lượt chạy hiện tại (`projects/swarms/<project>/runs/<runId>`)
  - `{{projectDir}}` — thư mục dự án Swarm
  - `{{packDir}}` — thư mục gói Skill Pack gốc
  - `{{inputsDir}}` — thư mục ảnh tham chiếu (`inputs/`)
  - `{{assetsDir}}` — thư mục tài nguyên âm thanh/font (`03_Tai_Nguyen_Mau/` hoặc `studio/assets/`)
  - `{{episodeId}}` — mã tập phim
- **Biến môi trường được bơm sẵn**: `MUSE_API_BASE`, `MUSE_BASE_URL`, `MUSE_API_KEY`, `FFMPEG_BIN`, `FFPROBE_BIN`, `PYTHONIOENCODING=utf-8`.

---

## 3. Đăng ký trên `catalog.json`

File `d:\muserouter\studio\swarm_templates\catalog.json` khai báo danh mục hiển thị trong **Chợ Skill** (bao gồm cả gói miễn phí cài sẵn và gói trả phí/sắp ra mắt):
- `source`: `{ "type": "local", "path": "<pack-id>" }`, `{ "type": "github", "url": "..." }`, hoặc `{ "type": "store", "path": "<pack-id>" }`.
- `pricing`: `{ "type": "free" }` hoặc `{ "type": "paid", "priceVnd": <số>, "buyUrl": "<url>" }`.
- `comingSoon`: `true | false`.

---

## 4. Quy tắc Ràng buộc Muse AI (Bắt buộc cho mọi Pack)
- **Models**: chỉ dùng `muse-chat`, `muse-image`, `muse-video`.
- **Ảnh**: chỉ 3 độ phân giải `9:16 (1152x2016)`, `16:9 (1536x864)`, `1:1 (1024x1024)`.
- **Video**: thời lượng tối đa **`10` giây** (`1..10s`).
