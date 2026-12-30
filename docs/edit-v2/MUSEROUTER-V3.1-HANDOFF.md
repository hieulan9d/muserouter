# Bàn giao tích hợp MuseRouter — Muse Edit Pro V3.1 (`/v2/edit`)

- **Hợp đồng**: `contract_version = 2`, `schema_revision = "V3.1"`, base path `/v2/edit`
- **Tài liệu nguồn**: `06-MUSEROUTER-V3.1-REQUIREMENTS.md`
- **Mã nguồn triển khai**: `src/muse2api/edit_v2/` (`models.py`, `auth.py`, `store.py`, `executor.py`, `service.py`, `routes.py`)
- **Kiểm thử tự động**: `tests/test_edit_v2_contract.py`
- **Bảo mật tài liệu**: Không chứa bất kỳ API key, cookie, mật khẩu hay secret thật nào. Mọi khóa xác thực trao đổi qua kênh biến môi trường/secret manager riêng.

---

## 1. Cô lập & Nguyên tắc vận hành

1. **Giữ nguyên API Creative V1 và khách đang hoạt động**:
   - Toàn bộ route hiện hữu (`/v1/chat/*`, `/v1/images/*`, `/v1/videos*`, `/v1/files*`, `/v1/media/*`, `/admin/*`) không thay đổi hành vi.
   - Kho tài khoản Edit V2 lưu tách biệt hoàn toàn trong SQLite WAL riêng (`data/edit_v2.db`, blob tại `data/edit_v2_blobs/`, kết quả tại `data/edit_v2_results/`). Tài khoản Edit không bao giờ được đưa vào Shared Creative Pool để tạo ảnh/video AI mới.
2. **Đánh giá trung thực khả năng thực tế của Muse Cloud (không giả lập, không tự fallback local)**:
   - Router hỗ trợ 2 chế độ executor cấu hình rõ ràng qua `MUSE2API_EDIT_V2_EXECUTOR`:
     - **`sandbox`** (`executor_mode: "sandbox"`, `simulated: true`, `environment: "sandbox"`): dành cho nghiệm thu hai máy A–B (R01–R21) với renderer FFmpeg 5 lớp xác định (deterministic) + kiểm tra `ffprobe`/SHA-256 + readback Skill độc lập + kiểm chứng cleanup độc lập.
     - **`muse`** (`executor_mode: "muse"`, `simulated: false`, `environment: "staging" | "production"`): chỉ bật các capability đã được xác minh trên Muse Cloud thật; **tuyệt đối không tự chuyển ngầm sang FFmpeg local**. Các năng lực chưa xác minh trên Muse Cloud thật được khai báo `false` trong `GET /v2/edit/capabilities` và từ chối trước khi nhận việc bằng HTTP **`422 UNSUPPORTED_FEATURE`**.

| Nhóm thao tác | Chế độ `sandbox` (A–B Staging) | Chế độ `muse` (Muse Cloud thực tế) | Ghi chú thực tế |
|---|---|---|---|
| `accounts.list`, `accounts.health` | `true` (`PASS_ROUTER_SANDBOX`) | `true` | Inventory cursor ổn định, không lộ cookie/email |
| `accounts.grant`, `reserve`, `bind`, `renew`, `suspend`, `restore`, `revoke` | `true` (`PASS_ROUTER_SANDBOX`) | `true` | SQLite WAL `BEGIN IMMEDIATE` CAS + tombstone thế hệ |
| `operations.reconcile` (`POST /lookup`) | `true` (`PASS_ROUTER_SANDBOX`) | `true` | Receipt bền vững lưu tối thiểu 120 ngày |
| `jobs.progress`, `jobs.result` | `true` (`PASS_ROUTER_SANDBOX`) | `true` | Sequence đơn điệu, hỗ trợ Range 206 + ETag SHA-256 |
| `accounts.cleanup.request`, `accounts.cleanup.verify` | `true` (`PASS_ROUTER_SANDBOX`) | Mặc định `false` (cổng `MUSE2API_EDIT_V2_MUSE_CLEANUP_ENABLED`) | Chỉ `FREE` khi có bằng chứng độc lập; lỗi/mơ hồ → `QUARANTINE` |
| `skills.sync`, `skills.readback` | `true` (`PASS_ROUTER_SANDBOX`) | Mặc định `false` (cổng `MUSE2API_EDIT_V2_MUSE_SKILLS_ENABLED`) | Muse Cloud chưa có API cài Skill bền vững chính thức; chưa bật cho tới khi xác minh readback VM |
| `render.multilayer` (5 lớp V1/V2/T1/A1/A2) | `true` (`PASS_ROUTER_SANDBOX`) | Mặc định `false` (cổng `MUSE2API_EDIT_V2_MUSE_MULTILAYER_ENABLED`) | Muse Cloud hiện chưa xác minh render timeline 5 lớp gốc; trả `422 UNSUPPORTED_FEATURE`, không fallback local |
| `jobs.cancel` | `true` (`PASS_ROUTER_SANDBOX`) | `false` (`BLOCKED`) | Muse Cloud không có xác nhận hủy tức thì đáng tin cậy |

---

## 2. Xác thực & Bảo mật

### 2.1. Bearer Token có phân quyền (Server-to-Server)
- Header: `Authorization: Bearer <SCOPED_SERVER_TOKEN>`
- Cấu hình token trên máy chủ MuseRouter qua biến môi trường `MUSE2API_EDIT_V2_TOKENS` (JSON map từ token → `{tenant, scopes, owner, key_id}`).
- Các scope hỗ trợ:
  - `inventory.read`, `lease.admin`, `lease.billing`, `skills.read`, `skills.write`, `projects.write`, `jobs.read`, `jobs.write`, `results.read`, `reconcile`.
- Thiếu hoặc sai token → `401 UNAUTHENTICATED`; thiếu scope → `403 SCOPE_DENIED`.

### 2.2. Khẳng định Owner + MFA (`X-Owner-MFA-Assertion`)
Bắt buộc cho các thao tác quản trị: `accounts.grant`, `accounts.renew` (luồng Admin không qua payOS), `accounts.suspend`, `accounts.restore`, `accounts.revoke`, `accounts.cleanup.request`, `accounts.cleanup.finalize`, `sandbox.reset`.
- Định dạng: `<base64url(canonical_json_claims)>.<hex_hmac_sha256>` ký bằng `MUSE2API_EDIT_V2_MFA_SECRET`.
- Claims bắt buộc:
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
- Ràng buộc máy chủ: `exp - iat <= 300` giây, `exp > now`, mỗi `nonce` chỉ dùng một lần (lưu trong bảng `mfa_nonces`).

### 2.3. Biên lai payOS đã ký (`payos_receipt_signature`)
Bắt buộc cho `POST /v2/edit/accounts/bind` và `POST /v2/edit/accounts/{ref}/renew` (luồng billing không dùng MFA):
- Định dạng: `<base64url(canonical_json_claims)>.<hex_hmac_sha256>` ký bằng `MUSE2API_EDIT_V2_PAYOS_SECRET`.
- Claims đối chiếu: `order_ref` (khi bind) và `receipt_ref`.

### 2.4. Header phạm vi cho mọi lệnh `GET` theo tài khoản
Mọi `GET` theo tài khoản/dự án/job/kết quả bắt buộc gửi header (không đưa bí mật vào URL):
- `X-Edit-Account`: `<account_ref>` (opaque, 1–128 ký tự `[A-Za-z0-9_.:-]`)
- `X-Edit-Lease`: `<lease_ref>`
- `X-Edit-Generation`: `<integer >= 1>`
- `X-Request-Id`: `<opaque_request_id>` (khuyến nghị)

---

## 3. Envelope chung & Mã lỗi

### Request Envelope (cho POST / PUT)
```json
{
  "contract_version": 2,
  "binding": {
    "account_ref": "qa_account_01",
    "lease_ref": "lease_xxxxxxxx",
    "generation": 1
  },
  "idempotency_key": "qa_key_001",
  "payload": {}
}
```
*(Các thao tác unbound như `accounts.grant`, `accounts.reserve`, `sandbox.reset`, và `lookup` của grant/reserve gửi `"binding": null`.)*

### Response Envelope
```json
{
  "contract_version": 2,
  "binding": {"account_ref": "qa_account_01", "lease_ref": "lease_xxxxxxxx", "generation": 1},
  "idempotency_key": "qa_key_001",
  "remote_id": "lease_xxxxxxxx",
  "state": "ACTIVE",
  "data": {"version": 2},
  "error": null
}
```

### Error Envelope
```json
{
  "contract_version": 2,
  "binding": null,
  "idempotency_key": null,
  "remote_id": null,
  "state": "error",
  "data": null,
  "error": {
    "code": "UNSUPPORTED_FEATURE",
    "message": "Operation 'render.multilayer' is not supported/enabled in the current environment.",
    "retryable": false,
    "request_id": "req_xxxxxxxx",
    "details": {"fields": ["render.multilayer"]}
  }
}
```

**Bảng mã lỗi chuẩn**:
- `400/422`: `INVALID_SCHEMA`, `INVALID_ASSET`, `UNSUPPORTED_FEATURE`
- `401/403`: `UNAUTHENTICATED`, `SCOPE_DENIED`, `OWNER_MFA_REQUIRED`
- `404`: `NOT_FOUND`, `RESULT_EXPIRED`, `NOT_FOUND_UNPROVEN` (không tiết lộ ID của khách khác)
- `409`: `VERSION_CONFLICT`, `BINDING_MISMATCH`, `IDEMPOTENCY_CONFLICT`, `ACCOUNT_BUSY`, `SKILL_DRIFT`, `REVIEW_REQUIRED`
- `410`: `LEASE_EXPIRED`, `GRACE_ENDED`, `GENERATION_REVOKED`
- `429`: `RATE_LIMIT`, `JOB_LIMIT`
- `502/503`: `NO_CAPACITY`, `EXECUTOR_UNAVAILABLE`

---

## 4. Danh sách đầy đủ Endpoint (`/v2/edit`)

| # | Method & Path | Scope / Auth | Mô tả & HTTP trả về |
|---|---|---|---|
| 0a | `GET /v2/edit/capabilities` | `inventory.read` | Trả capability từng thao tác, `executor_mode`, `simulated`, `timeline_schemas`, `features`, `limits`, `capability_ttl_seconds: 30` (`200`) |
| 0b | `GET /v2/edit/openapi.json` | `inventory.read` | OpenAPI 3.1 lọc riêng các route `/v2/edit/*` (`200`) |
| 1 | `GET /v2/edit/accounts?cursor=&limit=50&state=` | `inventory.read` + Owner | Liệt kê tài khoản (tối đa 100/trang), cursor ổn định, không lộ cookie/email (`200`) |
| 2a | `GET /v2/edit/availability` | `inventory.read` | Thống kê `free`, `reserved`, `active`, `grace`, `quarantine`, `health`, `as_of` (`200`) |
| 2b | `GET /v2/edit/accounts/{ref}/status` | `inventory.read` + Scoped Headers | Trạng thái phiên, `version`, `expires_at`, `grace_until`, `active_job_id`, `expiry_notice_3d` (`200`) |
| 3a | `POST /v2/edit/accounts/grant` | `lease.admin` + Owner+MFA (`binding=null`) | Cấp cố định 1 tài khoản `FREE` cho 1 khách, CAS `expected_account_version` (`201 ACTIVE`) |
| 3b | `POST /v2/edit/accounts/reserve` | `lease.billing` (`binding=null`) | Giữ chỗ tài khoản `FREE` trước thanh toán (`201 RESERVED`) |
| 3c | `POST /v2/edit/accounts/bind` | `lease.billing` + `payos_receipt_signature` | Chuyển `RESERVED` → `ACTIVE`; biên lai trễ sau `hold_until` → `409 REVIEW_REQUIRED` (`200 ACTIVE`) |
| 4 | `POST /v2/edit/accounts/{ref}/renew` | `lease.billing` (+ payOS) hoặc `lease.admin` (+ MFA) | Gia hạn giữ nguyên binding trong `ACTIVE` hoặc `EXPIRED_GRACE`; chặn sau grace (`410 GRACE_ENDED`) (`200 ACTIVE`) |
| 5 | `POST /v2/edit/accounts/{ref}/suspend` | `lease.admin` + Owner+MFA | Chặn việc mới (`admissions_closed=true`), giữ binding/dữ liệu/hạn; `200 SUSPENDED` hoặc `202 SUSPENDING` nếu còn job đang chạy |
| 6 | `POST /v2/edit/accounts/{ref}/restore` | `lease.admin` + Owner+MFA | Khôi phục từ `SUSPENDED` còn hạn (`200 ACTIVE`); hết hạn trả `410 LEASE_EXPIRED` |
| 7 | `POST /v2/edit/accounts/{ref}/revoke` | `lease.admin` + Owner+MFA | Thu hồi → `202 CLEANUP_PENDING`, không bao giờ trả về `FREE` trực tiếp |
| 8a | `POST /v2/edit/accounts/{ref}/cleanup` | `lease.admin` + Owner+MFA | Bắt đầu dọn sạch tài khoản → `202 CLEANING` (chạy kiểm chứng độc lập → `VERIFIED_CLEAN` hoặc `QUARANTINE`) |
| 8b | `GET /v2/edit/accounts/{ref}/cleanup/{id}` | `lease.admin` + Scoped Headers | Đọc trạng thái & bằng chứng `proof` (`evidence_digest`, các bộ đếm = 0, `session_reset`) (`200`) |
| 8c | `POST /v2/edit/accounts/{ref}/cleanup/{id}/finalize` | `lease.admin` + Owner+MFA | Kiểm tra `VERIFIED_CLEAN` + CAS + `proof_digest` khớp → ghi `generation_tombstones` vĩnh viễn + unbind nguyên tử → `200 FREE` |
| 9 | `PUT /v2/edit/accounts/{ref}/skills` | `skills.write` + Scoped Binding | Kiểm tra SHA-256 canonical UTF-8 của `manifest`, CAS `expected_remote_revision`, ghi + readback xác minh trước khi trả `200 APPLIED` |
| 10 | `GET /v2/edit/accounts/{ref}/skills` | `skills.read` + Scoped Headers | Readback độc lập metadata Skill (`APPLIED` / `EMPTY` / `DRIFT`) (`200`) |
| 11a | `POST /v2/edit/projects` / `GET /v2/edit/projects/{id}` | `projects.write` | Tạo dự án (`201`) và đọc dự án theo phạm vi (`200`) |
| 11b | `POST /v2/edit/projects/{id}/assets` | `projects.write` (multipart `metadata` + `file`) | Kiểm tra magic bytes MIME, SHA-256, giới hạn `100 MB/file`, `2 GB/account`, TTL `7 ngày` (`201`) |
| 11c | `POST /v2/edit/jobs` | `jobs.write` + Scoped Binding | Xác thực timeline 5 lớp + skill digest + 1 job/khách; từ chối tính năng chưa hỗ trợ `422` trước khi xếp hàng (`202 accepted`) |
| 12 | `GET /v2/edit/jobs/{id}` | `jobs.read` + Scoped Headers | Theo dõi tiến độ (`queued/accepted/running/succeeded/failed/cancelled/unknown`), `sequence` đơn điệu, kèm metadata `result` khi xong (`200`) |
| 13 | `POST /v2/edit/jobs/{id}/cancel` | `jobs.write` + Scoped Binding | Hủy job đang chạy (`202 cancel_requested`); nếu đã `succeeded` giữ nguyên kết quả và trả `409 VERSION_CONFLICT` |
| 14 | `GET /v2/edit/jobs/{id}/result?asset_id=...` | `results.read` + Scoped Headers | Tải trực tiếp (`200`) hoặc `Range` (`206`), kiểm tra lại binding/generation trên mỗi request; header `ETag`, `X-Content-SHA256`, `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff` |
| 15 | `POST /v2/edit/lookup` | `reconcile` | Đối soát Lost ACK bằng `operation` + `original_idempotency_key` (+ `request_digest`/binding); trả `200` receipt gốc nguyên bản, `404 NOT_FOUND_UNPROVEN`, hoặc `409 REVIEW_REQUIRED` |
| SB | `POST /v2/edit/sandbox/reset` | `lease.admin` + Owner+MFA (chỉ khi `environment=sandbox`) | Reset & khởi tạo `N` tài khoản fixture sạch (`qa_account_01..NN`) cho nghiệm thu A–B (`200`) |

---

## 5. Timeline 5 lớp & Chính sách kích thước đầu ra

- **Schema**: `timeline.schema_version = 3`
- **5 làn (lanes)**: `V1` (video/ảnh chính + `transitions` `fade`/`slideleft`/`zoom` với `duration_ms <= half shortest clip`, hỗ trợ `zoom_in` 1.0→1.06 cho ảnh tĩnh), `V2` (overlay ảnh/video/logo với `x, y, scale, opacity, start_ms, in_ms, out_ms`), `T1` (chữ UTF-8 `Arial`/`Tahoma`, màu `#RRGGBB`, `outline` và/hoặc `asset_id` phụ đề `.srt`), `A1` & `A2` (mix âm thanh với `volume`, `fade_in_ms`, `fade_out_ms` trong `0..5000ms`).
- **Tỷ lệ & fit**: `ratio` ∈ `{9:16, 16:9, 1:1, 4:5}`, `fit` ∈ `{contain, cover}`.
- **Kích thước đầu ra chính xác (H.264 + AAC MP4)**:
  - `9:16`: `480×854` (preview), `720×1280` / `1080×1920` (export)
  - `16:9`: `854×480` (preview), `1280×720` / `1920×1080` (export)
  - `1:1`: `480×480`, `720×720`, `1080×1080`
  - `4:5`: `480×600`, `720×900`, `1080×1350`
- **Chặn tuyệt đối**: mọi trường `ai_prompt`, `generate`, `shell`, `cmd`, URL ngoài, đường dẫn hệ thống, hoặc tài sản của khách khác bị từ chối ngay trước khi nhận việc (`422`).

---

## 6. Kết quả kiểm thử tự động (Ma trận R01–R21)

Lệnh chạy: `pytest tests/test_edit_v2_contract.py tests/test_video_recovery.py tests/test_image_diagnostics.py tests/test_pool.py tests/test_gemini_quota.py -q`

- **Kết quả**: **119 passed, 0 failed** (trong đó `tests/test_edit_v2_contract.py`: 7/7 nhóm kiểm thử passed trong 2.92s).

| Nhóm kiểm thử | Hạng mục ma trận | Trạng thái | Bằng chứng xác minh |
|---|---|---|---|
| `test_r01_inventory_availability_capabilities_and_openapi` | R01 | `PASS_ROUTER_SANDBOX` | 10 tài khoản fixture, cursor ổn định, `capabilities` + `/v2/edit/openapi.json` khớp schema, không lộ secret |
| `test_r02_r03_concurrency_race_and_mfa_guard` | R02, R03 | `PASS_ROUTER_SANDBOX` | 20 khách tranh 1 tài khoản cuối → đúng 1 `201`, 19 `409/503`; thiếu MFA → `403 OWNER_MFA_REQUIRED` |
| `test_r04_reserve_signed_payos_bind_idempotent_and_late_review` | R04 | `PASS_ROUTER_SANDBOX` | Reserve → ký payOS → Bind lặp 20 lần cùng key → 1 binding duy nhất; biên lai trễ → `409 REVIEW_REQUIRED` |
| `test_r05_r06_r07_r08_r09_lifecycle_cleanup_proof_and_reuse_tombstone` | R05–R09, R19 | `PASS_ROUTER_SANDBOX` | Nhắc hạn 3 ngày, hết hạn chặn việc mới, gia hạn trong grace giữ nguyên binding, suspend/restore, revoke → `CLEANUP_PENDING`, lỗi cleanup → `QUARANTINE`, giả mạo `proof_digest` → `409`, finalize → `FREE`, cấp cho khách B tăng `generation++`, thế hệ cũ của A bị chặn `410 GENERATION_REVOKED` |
| `test_r10_r11_skills_sync_readback_delete_and_drift` | R10, R11 | `PASS_ROUTER_SANDBOX` | Đồng bộ common/industry/personal + readback khớp SHA-256; sai CAS → `409 SKILL_DRIFT`; xóa skill cá nhân biến mất trên readback |
| `test_r12_r13_r14_r16_r17_multilayer_render_range_lookup_and_muse_cloud_honesty` | R12–R14, R16, R17, R20 | `PASS_ROUTER_SANDBOX` | Render thật 5 lớp (V1+fade, V2 logo, T1 chữ+SRT, A1 audio) qua FFmpeg, kiểm chứng `ffprobe` (`480×854`, `h264`, `aac`, `~3.5s`) + SHA-256 + `Range 206` + chặn khách B `404` + `POST /lookup` trả receipt gốc + `MuseCloudV2Executor` trả `422 UNSUPPORTED_FEATURE` không fallback local |
| `test_r15_r21_cancel_running_job_and_creative_v1_untouched` | R15, R21 | `PASS_ROUTER_SANDBOX` | Hủy job đang chạy → `cancel_requested` → `cancelled`; tài khoản Edit tách biệt khỏi Shared Pool (`pool.all() == 0`), `/v1/models` và toàn bộ bộ test Creative V1 giữ nguyên xanh |

---

## 7. Hướng dẫn Codex bên MuseViral kết nối Staging Sandbox

1. **Khởi chạy MuseRouter ở chế độ Sandbox V3.1** (trên máy chủ staging riêng, không ảnh hưởng production):
   - Đặt `MUSE2API_EDIT_V2_EXECUTOR=sandbox`, `MUSE2API_EDIT_V2_ENVIRONMENT=sandbox`, cấu hình `MUSE2API_EDIT_V2_TOKENS`, `MUSE2API_EDIT_V2_MFA_SECRET`, `MUSE2API_EDIT_V2_PAYOS_SECRET` qua biến môi trường.
2. **Đọc `GET /v2/edit/capabilities` và `GET /v2/edit/openapi.json`** trước khi bật adapter; luôn tôn trọng cờ `operations.*` và `features[]`.
3. **Chạy `POST /v2/edit/sandbox/reset`** (kèm `X-Owner-MFA-Assertion`) để khởi tạo 10 tài khoản fixture sạch cho bộ nghiệm thu chéo A–B (R01–R21).
4. **Chuyển lên Muse Cloud thật (`MUSE2API_EDIT_V2_EXECUTOR=muse`)**: chỉ bật từng cờ `MUSE2API_EDIT_V2_MUSE_*_ENABLED=true` sau khi có bằng chứng xác minh thực tế trên Muse Cloud; mọi tính năng chưa bật sẽ tự động giữ trạng thái `BLOCKED` (`422 UNSUPPORTED_FEATURE`) để MuseViral không gặp thành công giả.
