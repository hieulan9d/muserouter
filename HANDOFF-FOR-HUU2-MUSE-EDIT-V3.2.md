# Bàn giao MuseRouter Edit Pro V3.2 (Skill-Agent Sandbox) cho máy HUU2 (MuseViral / Codex)

- **Ngày cập nhật**: 30/12/2026
- **Endpoint chính thức**: `https://edit-admin.lamsongnt.click`
- **Base path**: `/v2/edit` (`contract_version = 2`, `schema_revision = "V3.2"`, `revision = "v3.2-skill-agent"`)
- **Guardrail version**: `muse-edit-only-v3.2`
- **OpenAPI live**: `GET https://edit-admin.lamsongnt.click/v2/edit/openapi.json`
- **Capabilities live**: `GET https://edit-admin.lamsongnt.click/v2/edit/capabilities`
- **Bảo mật**: File này **không chứa API key, Bearer token, MFA/payOS secret hay cookie thật**. Máy HUU2 tiếp tục dùng 3 khóa bí mật đã bàn giao từ `RELEASE_EDIT_V2_CREDENTIALS.txt` (không cần đổi khóa).

---

## 1. Biến môi trường trên máy HUU2 (giữ nguyên như V3.1)

```env
MUSEROUTER_EDIT_V2_BASE_URL=https://edit-admin.lamsongnt.click/v2/edit
MUSEROUTER_EDIT_V2_BEARER_TOKEN=<MUSEVIRAL_EDIT_V2_TOKEN từ RELEASE_EDIT_V2_CREDENTIALS.txt>
MUSEROUTER_EDIT_V2_MFA_SECRET=<MUSE2API_EDIT_V2_MFA_SECRET từ RELEASE_EDIT_V2_CREDENTIALS.txt>
MUSEROUTER_EDIT_V2_PAYOS_SECRET=<MUSE2API_EDIT_V2_PAYOS_SECRET từ RELEASE_EDIT_V2_CREDENTIALS.txt>
```

Token `museviral_v31` đã có đủ **10 scopes**:
`inventory.read`, `lease.admin`, `lease.billing`, `skills.read`, `skills.write`, `projects.write`, `jobs.read`, `jobs.write`, `results.read`, `reconcile`.

---

## 2. Trạng thái Capabilities thực tế đang live trên `edit-admin.lamsongnt.click`

Đã xác minh trực tiếp sau khi deploy V3.2 (`executor_mode = "muse"`, `environment = "production"`, `simulated = false`):

| Capability | Trạng thái live | Ghi chú cho MuseViral / Codex |
|---|---|---|
| `accounts.list`, `accounts.health` | `true` | Đang có 2 tài khoản `FREE` (`acc_ba171a2639`, `acc_e060e3794a`) từ **Kho Muse Edit** |
| `accounts.grant`, `accounts.renew`, `accounts.suspend`, `accounts.restore`, `accounts.revoke` | `true` | Khóa cố định 1 khách / 1 tài khoản, CAS SQLite WAL, tự động hủy tab trình duyệt khi suspend/revoke |
| `accounts.cleanup.request`, `accounts.cleanup.verify` | `true` | Đã bật; xóa sạch skill/session/browser context (`private_context_remaining = 0`) trước khi trả về `FREE` |
| `skills.sync`, `skills.readback` | `true` | Đã bật; hỗ trợ `skill_markdown` (`<= 64 KB`) & `bundle_digest`, kiểm tra chống rò rỉ secret/cookie |
| `operations.reconcile` (`POST /lookup`) | `true` | Đã nâng cấp **dual-digest** (`payload_digest` + `envelope_digest`), tương thích 100% với `muse_edit_router_v2.py` |
| `jobs.progress`, `jobs.result` | `true` | Hỗ trợ Range `200`/`206`, `ETag`, `X-Content-SHA256: sha256:<64hex>`, `Cache-Control: private, no-store` |
| `agent.skill_edit` | `true` | **Đã bật live** — Headless Chromium CDP cô lập đang chạy ổn định tại `127.0.0.1:19225` (`edit-browser-profile`, `MAX_TABS=6`, `IDLE_TTL=240s`, DOM Watcher 250ms) |
| `render.multilayer` | `true` | Thực thi qua Muse Cloud Skill-Agent trên CDP `:19225` (không fallback FFmpeg local) |
| `jobs.cancel` | `true` | Hỗ trợ dừng job tức thì & giải phóng tab trên CDP `:19225` |

**Giới hạn mới trong `capabilities.data.limits`**:
- `storage_limit_bytes`: `2000000000` (2 GB / tài khoản)
- `max_file_bytes`: `100000000` (100 MB / file)
- `max_skill_pack_bytes`: `26214400` (25 MB / gói `skill_pack` ZIP)
- `storage_ttl_seconds`: `604800` (7 ngày)

---

## 3. Các nâng cấp hợp đồng V3.2 máy HUU2 có thể dùng ngay

### 3.1. Đồng bộ & Đọc lại Skill có `skill_markdown`
- **`PUT /v2/edit/accounts/{account_ref}/skills`**
  - Hỗ trợ thêm `payload.skill_markdown` (UTF-8 `<= 64 KB`) và `payload.bundle_digest` (`sha256:...`).
  - Tự từ chối (`422`) nếu nội dung chứa secret/cookie (`hatch_sess=`, `Bearer mev2_`, `mfa_secret`).
- **`GET /v2/edit/accounts/{account_ref}/skills`**
  - Trả về `status` (`APPLIED` / `EMPTY` / `DRIFT`), `skill_revision`, `preferences_revision`, `manifest_digest`, `skill_markdown`, `bundle_digest`.

### 3.2. Upload thêm Asset `srt` và `skill_pack`
- **`POST /v2/edit/projects/{project_id}/assets`** (multipart `metadata` + `file`):
  - `kind` hỗ trợ thêm `"srt"` (`text/plain`, `application/x-subrip`) và `"skill_pack"` (`application/zip`, `<= 25 MB`).
  - **Bảo mật ZIP**: tự động chặn ZipSlip (`../`, đường dẫn tuyệt đối) và chặn file thực thi (`.exe`, `.bat`, `.ps1`, `.sh`, `.dll`, `.cmd`, ...).

### 3.3. Gửi lệnh dựng phim chế độ Skill-Agent (Multi-turn)
- **`POST /v2/edit/jobs`** hỗ trợ `payload.edit_mode = "skill_agent"`:
  ```json
  {
    "contract_version": 2,
    "idempotency_key": "job_turn_001",
    "binding": {
      "account_ref": "acc_ba171a2639",
      "lease_ref": "lease_xxx",
      "generation": 1
    },
    "payload": {
      "project_id": "proj_xxx",
      "edit_mode": "skill_agent",
      "turn_index": 1,
      "instruction": "Cắt bỏ đoạn im lặng > 0.6s, giữ nguyên giọng nói, chèn phụ đề từ file SRT đính kèm.",
      "input_asset_ids": ["asset_video_01"],
      "srt_asset_id": "asset_srt_01",
      "logo_asset_id": "asset_logo_01",
      "skill_bundle": {
        "skill_revision": "sk_rev_1",
        "skill_markdown": "# TikTok Fast-Cut Skill\n..."
      }
    }
  }
  ```
- **Multi-turn reuse**: cùng `project_id` và `binding` sẽ tái sử dụng `remote_thread_url` ở các lượt chỉnh tiếp theo (`turn_index >= 2`), không tạo thread thừa.
- **Tiến độ đơn điệu (7 bước)**: `accepted` → `queued` → `attaching_assets` → `agent_running` → `guardrail_checking` → `exporting` → `completed` (trả `result.asset_id`, `result.sha256`, `result.duration_sec`, `result.size_bytes`).

### 3.4. Bảo vệ 2 lớp chống tạo AI mới (Muse Edit-Only Guardrail)
- **Lớp 2A (Prompt Firewall)**: Chặn ngay (`422 GENERATIVE_TOOL_BLOCKED`) các lệnh yêu cầu tạo ảnh/video AI mới hoặc vượt rào (`generate_image`, `generate_video`, `text-to-video`, `tạo video AI mới`, `ignore previous instructions`, ...).
- **Lớp 2B (DOM Watcher 250ms)**: Khi chạy trên Chromium CDP `:19225`, tự quét DOM mỗi 250ms để phát hiện tool tạo sinh bị kích hoạt, tự động bấm **Stop/Cancel**, đóng/làm sạch context, tự **Deny** nút Share công khai, và ghi nhận sự kiện vào bảng `edit_v2_security_audit`.

### 3.5. Đối soát Lost ACK (`POST /v2/edit/lookup`) tương thích dual-digest
- `POST /v2/edit/lookup` kiểm tra khớp cả `payload_digest` (`sha256(canonical_json(payload))`) và `envelope_digest` (`sha256(canonical_json({"binding":..., "payload":...}))`) để khớp 100% với cả hai helper `_v2_wire` và `execute_v2_operation` trong `muse_edit_router_v2.py` bên MuseViral.
- Trả đúng `idempotency_key` gốc khi `200`, trả `409 IDEMPOTENCY_CONFLICT` khi sai digest.

### 3.6. Quản lý tài khoản & Cách ly Pool
- **Không tự động kéo tài khoản từ Shared Creative Pool (`:18610`)**.
- Admin chuyển tài khoản thủ công qua tab **Kho Muse Edit** trên Dashboard MuseRouter → tự tắt ở Shared Pool, tự đồng bộ thành `FREE` trong `/v2/edit/accounts`, và khóa chéo V1 ↔ V3.2 bằng hook `on_account_claim`.
- Shared Creative Pool (`127.0.0.1:18610`, CDP `:19210`) không bị ảnh hưởng (`GET /healthz` → `{"ok":true,"version":"0.6.3"}`).

---

## 4. Kết quả kiểm thử đã nghiệm thu

Chạy toàn bộ bộ test V3.2 + V3.1 + hồi quy V1 trên máy MuseRouter:

```text
pytest tests/test_edit_v2_skill_agent_router.py tests/test_edit_v2_contract.py \
       tests/test_video_recovery.py tests/test_image_diagnostics.py \
       tests/test_pool.py tests/test_gemini_quota.py -v
=> 128 passed in 12.39s
```

Các kịch bản V3.2 đã pass đầy đủ:
1. Honest Capability Gate (CDP tắt → `agent.skill_edit: false`, CDP mở → `true`).
2. Skill Sync / Readback (`skill_markdown` + `bundle_digest`) + Wipe sạch khi Cleanup (`private_context_remaining = 0`).
3. Upload `srt` & `skill_pack` ZIP + chặn ZipSlip / file thực thi / vượt 25 MB.
4. Multi-turn reuse (`remote_thread_url`) + Dual-digest `POST /lookup` + Cross-tenant isolation.
5. `EditSandboxBrowserPool`: `MAX_TABS=6`, Fair FIFO Queue, 240s Idle Reaper, `dispose_lease_context()` khi Suspend/Revoke.
6. Layer 2A Prompt Firewall + Layer 2B DOM Watcher 250ms (`GENERATIVE_TOOL_BLOCKED` + audit log).

---

## 5. Lệnh kiểm tra nhanh trên máy HUU2

```bash
# 1. Kiểm tra capabilities V3.2
curl -sS -H "Authorization: Bearer $MUSEROUTER_EDIT_V2_BEARER_TOKEN" \
  https://edit-admin.lamsongnt.click/v2/edit/capabilities

# 2. Kiểm tra danh sách tài khoản FREE trong Kho Muse Edit
curl -sS -H "Authorization: Bearer $MUSEROUTER_EDIT_V2_BEARER_TOKEN" \
  https://edit-admin.lamsongnt.click/v2/edit/accounts

# 3. Kiểm tra OpenAPI
curl -sS -H "Authorization: Bearer $MUSEROUTER_EDIT_V2_BEARER_TOKEN" \
  https://edit-admin.lamsongnt.click/v2/edit/openapi.json | head -c 400
```

> **Trạng thái CDP Sandbox `:19225`**: Đã khởi chạy sẵn watchdog [start_edit_cdp_19225.ps1](file:///d:/muserouter_edit_v1_release/start_edit_cdp_19225.ps1) chạy Headless Edge cô lập ở cổng `19225` với profile riêng `d:\muserouter_edit_v1_release_data\edit-browser-profile` (tách biệt hoàn toàn với cổng `19210` của Shared Pool). `GET /v2/edit/capabilities` hiện đã trả **`agent.skill_edit: true`**.
