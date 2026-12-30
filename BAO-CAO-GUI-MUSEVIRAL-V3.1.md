# Báo cáo tích hợp & Bàn giao MuseRouter V3.1 gửi MuseViral (HUU2)

- **Ngày cập nhật**: 30/12/2026 (14:11 UTC+7)
- **Endpoint chính thức**: `https://edit-admin.lamsongnt.click`
- **Base path V3.1**: `/v2/edit` (`contract_version = 2`, `schema_revision = "V3.1"`, `revision = "v3.1-prod"`)
- **Chế độ thực thi đang chạy**: `executor_mode = "muse"`, `environment = "production"`, `simulated = false`
- **Bảo mật**: Báo cáo **không chứa bất kỳ API key, cookie hay secret thật nào**. Ba khóa bí mật (`MUSEVIRAL_EDIT_V2_TOKEN`, `MUSE2API_EDIT_V2_MFA_SECRET`, `MUSE2API_EDIT_V2_PAYOS_SECRET`) được chuyển riêng ngoài tài liệu.

---

## 1. Kết quả kiểm tra trực tiếp trên `https://edit-admin.lamsongnt.click`

Tất cả các kiểm tra dưới đây đã chạy trực tiếp qua Cloudflare Tunnel vào ngày 30/12/2026:

| Hạng mục kiểm tra | Endpoint | Kết quả thực tế |
|---|---|---|
| Chặn khi thiếu token (fail-closed) | `GET /v2/edit/capabilities` (không auth) | **HTTP `401`** (`UNAUTHENTICATED`) |
| Kiểm tra năng lực (có Bearer token) | `GET /v2/edit/capabilities` | **HTTP `200`** (`state: "ready"`, `executor_mode: "muse"`, `environment: "production"`, `simulated: false`) |
| OpenAPI versioned V3.1 | `GET /v2/edit/openapi.json` | **HTTP `200`** (`25` đường dẫn `/v2/edit/*`) |
| Đồng bộ danh sách tài khoản Muse | `GET /v2/edit/accounts` | **HTTP `200`** — trả về **2 tài khoản `FREE`** (`acc_ba171a2639`, `acc_e060e3794a`), không lộ cookie/email |
| Kiểm tra trạng thái kho tài khoản | `GET /v2/edit/availability` | **HTTP `200`** — `{"free": 2, "reserved": 0, "active": 0, "grace": 0, "quarantine": 0, "health": "OK"}` |
| Giữ nguyên Edit V1 hiện hữu | `GET /v1/edit/capabilities` | **HTTP `401`** (nguyên vẹn, tài khoản đang `ACTIVE` của V1 được bảo vệ tách biệt) |
| Chặn tuyệt đối Admin routes | `GET /admin/accounts` | **HTTP `404`** (bị chặn ở cả tầng ứng dụng và Cloudflare Tunnel) |

---

## 2. Đồng bộ Kho Muse Edit & Cô lập 1:1 (Không xung đột V1 / Creative)

- **Nguồn tài khoản**: Quản lý tập trung tại tab **Kho Muse Edit** trên MuseRouter; mọi tài khoản nạp mới vào Kho Muse Edit được tắt khỏi Shared Pool (không dùng để tạo ảnh/video AI mới) và tự động đồng bộ vào `/v2/edit` ở trạng thái `FREE`.
- **Khóa chéo V1 ↔ V3.1**:
  - Tài khoản đang `ACTIVE` trên Edit V1 (`acc_e30ebefec4`) **không** xuất hiện trong kho `FREE` của V3.1.
  - Khi V3.1 cấp (`grant`) hoặc giữ chỗ (`reserve`) một tài khoản, tài khoản đó tự động bị khóa bên V1 để **không bao giờ** xảy ra cấp trùng cho 2 khách.
  - Chỉ mở lại về `AVAILABLE` sau khi V3.1 hoàn tất quy trình dọn sạch có kiểm chứng (`cleanup/finalize`).

---

## 3. Bảng khả năng thực tế (`GET /v2/edit/capabilities`)

MuseRouter báo cáo trung thực từng năng lực của Muse Cloud và **tuyệt đối không tự chuyển ngầm sang FFmpeg local**:

| Capability | Giá trị live (`muse / production`) | Giá trị chế độ `sandbox` (A–B Test) | Trạng thái |
|---|---|---|---|
| `accounts.list` | `true` | `true` | Sẵn sàng |
| `accounts.health` | `true` | `true` | Sẵn sàng |
| `accounts.grant` (gồm `reserve` & `bind`) | `true` | `true` | Sẵn sàng |
| `accounts.renew` | `true` | `true` | Sẵn sàng |
| `accounts.suspend` | `true` | `true` | Sẵn sàng |
| `accounts.restore` | `true` | `true` | Sẵn sàng |
| `accounts.revoke` | `true` | `true` | Sẵn sàng |
| `operations.reconcile` (`POST /lookup`) | `true` | `true` | Sẵn sàng (lưu receipt ≥ 120 ngày) |
| `jobs.progress` | `true` | `true` | Sẵn sàng |
| `jobs.result` | `true` | `true` | Sẵn sàng (`200`/`206` Range + `ETag` SHA-256) |
| `accounts.cleanup.request` / `verify` | `false` | `true` | Đang khóa cổng chờ xác minh live Reset Muse (`422 UNSUPPORTED_FEATURE`) |
| `skills.sync` / `skills.readback` | `false` | `true` | Muse Cloud chưa có API cài Skill bền vững chính thức (`422 UNSUPPORTED_FEATURE`) |
| `render.multilayer` (5 lớp V1/V2/T1/A1/A2) | `false` | `true` | Muse Cloud chưa xác minh render timeline đa lớp gốc (`422 UNSUPPORTED_FEATURE`, không fallback local) |
| `jobs.cancel` | `false` | `true` | Muse Cloud chưa có xác nhận hủy tức thì đáng tin cậy (`422 UNSUPPORTED_FEATURE`) |

---

## 4. Cấu hình xác thực phía MuseViral (HUU2)

### Biến môi trường cần nạp
```env
MUSEROUTER_EDIT_V2_BASE_URL=https://edit-admin.lamsongnt.click/v2/edit
MUSEROUTER_EDIT_V2_BEARER_TOKEN=<nhận qua kênh bảo mật>
MUSEROUTER_EDIT_V2_MFA_SECRET=<nhận qua kênh bảo mật>
MUSEROUTER_EDIT_V2_PAYOS_SECRET=<nhận qua kênh bảo mật>
```

- **Scopes đã cấp cho token MuseViral** (`tenant: "museviral"`, `owner: true`, đủ 10 scopes):
  `inventory.read`, `lease.admin`, `lease.billing`, `skills.read`, `skills.write`, `projects.write`, `jobs.read`, `jobs.write`, `results.read`, `reconcile`.
- **Scoped GET headers bắt buộc**: `X-Edit-Account`, `X-Edit-Lease`, `X-Edit-Generation`, `X-Request-Id`.
- **Owner+MFA (`X-Owner-MFA-Assertion`)**: `<base64url_nopad(canonical_json)>.<hex_hmac_sha256>` với `audience: "muserouter.edit.v2"`, `action`, `nonce` (dùng 1 lần), `reason_hash: "sha256:<sha256(reason)>"`, `iat`, `exp` (`exp - iat <= 300`).
- **Biên lai payOS (`payload.payos_receipt_signature`)**: `<base64url_nopad(canonical_json)>.<hex_hmac_sha256>` chứa `order_ref` và `receipt_ref`.

---

## 5. Kết quả kiểm thử tự động (Ma trận R01–R21 & Hồi quy Creative V1)

- **Bộ test**: `tests/test_edit_v2_contract.py` + bộ test hồi quy Creative V1 (`test_video_recovery.py`, `test_image_diagnostics.py`, `test_pool.py`, `test_gemini_quota.py`).
- **Kết quả**: **119 passed, 0 failed** (9.76s).
- **Đã xác minh đầy đủ**:
  - Đua tranh 20 khách lấy 1 tài khoản cuối (R02) & chặn thiếu MFA (R03).
  - Reserve → chữ ký payOS → Bind lặp 20 lần cùng key & biên lai trễ trả `409 REVIEW_REQUIRED` (R04).
  - Nhắc hạn 3 ngày, hết hạn chặn việc mới, gia hạn trong grace, suspend/restore, revoke → cleanup fail → `QUARANTINE`, giả mạo `proof_digest` bị chặn `409`, finalize → `FREE`, cấp khách mới tăng `generation++` và chặn vĩnh viễn thế hệ cũ `410 GENERATION_REVOKED` (R05–R09, R19).
  - Đồng bộ/readback/xóa/drift Skill (R10–R11).
  - Render 5 lớp thật (`V1`+fade, `V2` logo, `T1` chữ+SRT, `A1` audio) kiểm chứng `ffprobe` + SHA-256 + `Range 206` + chặn khách khác `404` + Lost ACK `/lookup` + kiểm chứng `MuseCloudV2Executor` trả `422 UNSUPPORTED_FEATURE` (R12–R17, R20).
  - Toàn bộ API Creative V1 và Shared Pool không bị ảnh hưởng (R21).

---

## 6. Bước tiếp theo đề xuất cho MuseViral

1. Nạp 3 biến môi trường bí mật trên máy HUU2 và chạy kiểm tra `GET /v2/edit/capabilities`, `GET /v2/edit/openapi.json`, `GET /v2/edit/accounts`.
2. Bật trước các luồng **quản lý kho & vòng đời tài khoản** (`accounts.list`, `health`, `grant/reserve/bind`, `renew`, `suspend`, `restore`, `revoke`, `operations.reconcile`) đã sẵn sàng `true` trên `edit-admin.lamsongnt.click`.
3. Giữ các luồng đang `false` (`render.multilayer`, `skills.*`, `jobs.cancel`, `accounts.cleanup.*`) ở trạng thái `BLOCKED` cho đến khi hai bên hoàn tất xác minh trên Muse Cloud thực tế hoặc chạy đợt nghiệm thu chéo A–B trên chế độ `sandbox`.
