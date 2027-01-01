# Bàn giao kết nối MuseRouter Edit Pro V3.1 cho máy HUU2 (MuseViral / Codex)

- **Ngày cập nhật**: 30/12/2026
- **Endpoint chính thức**: `https://edit-admin.lamsongnt.click`
- **Base path V3.1**: `/v2/edit` (`contract_version = 2`, `schema_revision = "V3.1"`)
- **OpenAPI live**: `GET https://edit-admin.lamsongnt.click/v2/edit/openapi.json` (25 đường dẫn `/v2/edit/*`)
- **Capabilities live**: `GET https://edit-admin.lamsongnt.click/v2/edit/capabilities`
- **Trạng thái xác minh thực tế**:
  - `GET /v2/edit/capabilities` (không token) → `401 UNAUTHENTICATED`
  - `GET /v2/edit/capabilities` (có token) → `200 OK` (`state: "ready"`, `executor_mode: "muse"`, `environment: "production"`, `simulated: false`, `revision: "v3.1-prod"`)
  - `GET /v2/edit/openapi.json` (có token) → `200 OK` (`25` paths)
  - `GET /v1/edit/capabilities` → `401` (Edit V1 giữ nguyên, không bị ảnh hưởng)
  - `GET /admin/accounts` → `404` (khóa hoàn toàn ở cả ứng dụng và Cloudflare Tunnel)
- **Bảo mật**: File này **không chứa API key hay secret thật**. Chủ hệ thống chuyển 3 giá trị bí mật từ file cục bộ `d:\muserouter_edit_v1_release_data\RELEASE_EDIT_V2_CREDENTIALS.txt` sang máy HUU2 qua kênh riêng (biến môi trường / secret manager).

---

## 1. Biến môi trường cần nạp trên máy HUU2

```env
MUSEROUTER_EDIT_V2_BASE_URL=https://edit-admin.lamsongnt.click/v2/edit
MUSEROUTER_EDIT_V2_BEARER_TOKEN=<lấy từ MUSEVIRAL_EDIT_V2_TOKEN trong RELEASE_EDIT_V2_CREDENTIALS.txt>
MUSEROUTER_EDIT_V2_MFA_SECRET=<lấy từ MUSE2API_EDIT_V2_MFA_SECRET trong RELEASE_EDIT_V2_CREDENTIALS.txt>
MUSEROUTER_EDIT_V2_PAYOS_SECRET=<lấy từ MUSE2API_EDIT_V2_PAYOS_SECRET trong RELEASE_EDIT_V2_CREDENTIALS.txt>
```

Token cấp cho MuseViral (`tenant: "museviral"`, `owner: true`, `key_id: "museviral_v31"`) đã có đủ **10 scopes**:
`inventory.read`, `lease.admin`, `lease.billing`, `skills.read`, `skills.write`, `projects.write`, `jobs.read`, `jobs.write`, `results.read`, `reconcile`.

---

## 2. Khả năng thực tế đang bật trên `edit-admin.lamsongnt.click` (`executor_mode = "muse"`, `simulated = false`)

HUU2 cần đọc `GET /v2/edit/capabilities` (TTL khuyến nghị ≤ 30 giây) trước mỗi mutation và tuân thủ cờ từng thao tác:

| Capability | Trạng thái live hiện tại | Ghi chú |
|---|---|---|
| `accounts.list`, `accounts.health` | `true` | Sẵn sàng đồng bộ inventory & kiểm tra sức khỏe |
| `accounts.grant`, `accounts.renew`, `accounts.suspend`, `accounts.restore`, `accounts.revoke` | `true` | Sẵn sàng (CAS SQLite WAL, tombstone thế hệ, chống đua tranh) |
| `operations.reconcile` (`POST /lookup`) | `true` | Sẵn sàng đối soát Lost ACK (receipt lưu ≥ 120 ngày) |
| `jobs.progress`, `jobs.result` | `true` | Sẵn sàng theo dõi tiến độ & tải Range 206 + SHA-256 |
| `accounts.cleanup.request`, `accounts.cleanup.verify` | `false` | Đang tắt mặc định cho tới khi bật & xác minh live Reset Muse |
| `skills.sync`, `skills.readback` | `false` | Muse Cloud chưa có API cài Skill bền vững được xác minh |
| `render.multilayer` | `false` | Muse Cloud chưa xác minh render 5 lớp; gọi sẽ trả `422 UNSUPPORTED_FEATURE`, **không fallback local** |
| `jobs.cancel` | `false` | Muse Cloud chưa có xác nhận hủy tức thì đáng tin cậy |

> **Lưu ý cho nghiệm thu chéo A–B (R01–R21)**: Nếu bên HUU2 muốn chạy thử toàn bộ 15 thao tác gồm render 5 lớp FFmpeg xác định (`simulated: true`), chỉ cần báo máy MuseRouter chuyển tạm `MUSE2API_EDIT_V2_EXECUTOR=sandbox` và `MUSE2API_EDIT_V2_ENVIRONMENT=sandbox` (khi đó `POST /v2/edit/sandbox/reset` sẽ mở để khởi tạo 10 tài khoản fixture sạch).

---

## 3. Quy chuẩn xác thực & Header

1. **Bearer Token (mọi request)**:
   - `Authorization: Bearer <MUSEROUTER_EDIT_V2_BEARER_TOKEN>`
2. **Scoped GET Headers (mọi lệnh `GET` theo tài khoản / dự án / job / kết quả / cleanup / skill)**:
   - `X-Edit-Account: <account_ref>`
   - `X-Edit-Lease: <lease_ref>`
   - `X-Edit-Generation: <integer >= 1>`
   - `X-Request-Id: <opaque_id>`
3. **Owner + MFA Assertion (`X-Owner-MFA-Assertion`)** — bắt buộc cho `grant`, `renew` (luồng Admin), `suspend`, `restore`, `revoke`, `cleanup`, `cleanup/finalize`:
   - Định dạng: `<base64url_nopad(canonical_json(claims))>.<hex_hmac_sha256>` ký bằng `MUSEROUTER_EDIT_V2_MFA_SECRET`.
   - `claims`:
     ```json
     {
       "audience": "muserouter.edit.v2",
       "action": "accounts.grant",
       "nonce": "unique_nonce_8_to_128_chars",
       "reason_hash": "sha256:<sha256_utf8_of_payload_reason>",
       "iat": 1799000000,
       "exp": 1799000120
     }
     ```
   - `exp - iat <= 300`, mỗi `nonce` dùng đúng 1 lần.
   - Tên `action` theo endpoint: `accounts.grant`, `accounts.renew`, `accounts.suspend`, `accounts.restore`, `accounts.revoke`, `accounts.cleanup.request`, `accounts.cleanup.finalize`, `sandbox.reset`.
4. **Chữ ký biên lai payOS (`payload.payos_receipt_signature`)** — bắt buộc cho `POST /accounts/bind` và `POST /accounts/{ref}/renew` (luồng billing không dùng MFA):
   - Định dạng: `<base64url_nopad(canonical_json(claims))>.<hex_hmac_sha256>` ký bằng `MUSEROUTER_EDIT_V2_PAYOS_SECRET`.
   - `claims` phải khớp `order_ref` (khi bind) và `receipt_ref`.

---

## 4. Danh sách Endpoint `/v2/edit`

| Method & Path | Mô tả |
|---|---|
| `GET /v2/edit/capabilities` | Trả capability, limits, `executor_mode`, `simulated`, `revision` |
| `GET /v2/edit/openapi.json` | OpenAPI 3.1 đầy đủ của `/v2/edit/*` |
| `GET /v2/edit/accounts?cursor=&limit=50&state=` | Liệt kê tài khoản (Owner + `inventory.read`) |
| `GET /v2/edit/availability` | Tổng hợp `free/reserved/active/grace/quarantine` |
| `GET /v2/edit/accounts/{ref}/status` | Trạng thái tài khoản, `expiry_notice_3d`, `version`, `active_job_id` |
| `POST /v2/edit/accounts/grant` | Cấp cố định tài khoản `FREE` (`binding: null`, MFA) → `201 ACTIVE` |
| `POST /v2/edit/accounts/reserve` | Giữ chỗ tài khoản `FREE` (`binding: null`) → `201 RESERVED` |
| `POST /v2/edit/accounts/bind` | Kích hoạt sau thanh toán payOS → `200 ACTIVE` (trễ hạn giữ chỗ → `409 REVIEW_REQUIRED`) |
| `POST /v2/edit/accounts/{ref}/renew` | Gia hạn trong hạn / grace 7 ngày → `200 ACTIVE` |
| `POST /v2/edit/accounts/{ref}/suspend` | Tạm khóa, chặn việc mới → `200 SUSPENDED` / `202 SUSPENDING` |
| `POST /v2/edit/accounts/{ref}/restore` | Khôi phục tài khoản đang `SUSPENDED` còn hạn → `200 ACTIVE` |
| `POST /v2/edit/accounts/{ref}/revoke` | Thu hồi → `202 CLEANUP_PENDING` (không bao giờ `FREE` trực tiếp) |
| `POST /v2/edit/accounts/{ref}/cleanup` | Yêu cầu làm sạch & kiểm chứng → `202 CLEANING` |
| `GET /v2/edit/accounts/{ref}/cleanup/{id}` | Kiểm tra trạng thái & bằng chứng `proof.evidence_digest` |
| `POST /v2/edit/accounts/{ref}/cleanup/{id}/finalize` | Xác nhận `proof_digest` + CAS → ghi tombstone + unbind → `200 FREE` |
| `PUT /v2/edit/accounts/{ref}/skills` | Đồng bộ Skill (SHA-256 + CAS + readback xác minh) |
| `GET /v2/edit/accounts/{ref}/skills` | Đọc lại metadata Skill (`APPLIED` / `EMPTY` / `DRIFT`) |
| `POST /v2/edit/projects` / `GET /v2/edit/projects/{id}` | Tạo & đọc dự án theo phạm vi |
| `POST /v2/edit/projects/{id}/assets` | Upload multipart (`metadata` JSON envelope + `file`), giới hạn 100 MB/file, 2 GB/tài khoản |
| `POST /v2/edit/jobs` | Gửi lệnh dựng phim 5 lớp (`V1, V2, T1, A1, A2`) → `202 accepted` |
| `GET /v2/edit/jobs/{id}` | Tiến độ đơn điệu (`sequence`, `progress`, `result`) |
| `POST /v2/edit/jobs/{id}/cancel` | Hủy job đang chạy → `202 cancel_requested` |
| `GET /v2/edit/jobs/{id}/result?asset_id=...` | Tải kết quả `200`/`206` Range, `ETag`, `X-Content-SHA256`, `private, no-store` |
| `POST /v2/edit/lookup` | Đối soát Lost ACK trả nguyên biên lai gốc (`200` / `404 NOT_FOUND_UNPROVEN` / `409 REVIEW_REQUIRED`) |

---

## 5. Lệnh kiểm tra kết nối nhanh trên máy HUU2

```bash
# 1. Kiểm tra capabilities
curl -sS -H "Authorization: Bearer $MUSEROUTER_EDIT_V2_BEARER_TOKEN" \
  https://edit-admin.lamsongnt.click/v2/edit/capabilities

# 2. Kiểm tra OpenAPI
curl -sS -H "Authorization: Bearer $MUSEROUTER_EDIT_V2_BEARER_TOKEN" \
  https://edit-admin.lamsongnt.click/v2/edit/openapi.json | head -c 500

# 3. Kiểm tra danh sách & tình trạng kho tài khoản
curl -sS -H "Authorization: Bearer $MUSEROUTER_EDIT_V2_BEARER_TOKEN" \
  https://edit-admin.lamsongnt.click/v2/edit/availability
```

*(Tài liệu kỹ thuật chi tiết hơn và bảng kết quả 119/119 test R01–R21 nằm tại `docs/edit-v2/MUSEROUTER-V3.1-HANDOFF.md`.)*
