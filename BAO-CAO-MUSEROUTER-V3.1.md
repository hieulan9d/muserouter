# Báo cáo triển khai MuseRouter — Muse Edit Pro V3.1 (`/v2/edit`)

- **Ngày lập**: 30/12/2026
- **Dự án**: `d:\muserouter` (`muse2api`)
- **Phạm vi**: Triển khai hợp đồng API **Muse Edit Pro V3.1** (`contract_version = 2`, `schema_revision = "V3.1"`, base `/v2/edit`) theo yêu cầu `06-MUSEROUTER-V3.1-REQUIREMENTS.md`, giữ nguyên toàn bộ API Creative V1 và khách hàng đang hoạt động.
- **Tài liệu kỹ thuật bàn giao cho Codex (MuseViral)**: `docs/edit-v2/MUSEROUTER-V3.1-HANDOFF.md`
- **Bảo mật**: Không chứa API key, cookie, mật khẩu hay secret thật.

---

## 1. Các hạng mục đã hoàn thành theo 7 ưu tiên

| # | Hạng mục ưu tiên | Trạng thái | Chi tiết triển khai |
|---|---|---|---|
| 1 | Đồng bộ danh sách tài khoản Muse | Hoàn thành | `GET /v2/edit/accounts` (cursor ổn định, tối đa 100/trang, không lộ cookie/email), `GET /v2/edit/availability`, `GET /v2/edit/accounts/{ref}/status` |
| 2 | Khóa cố định 1 tài khoản Muse cho 1 khách | Hoàn thành | SQLite WAL tách biệt (`data/edit_v2.db`), giao dịch `BEGIN IMMEDIATE` chống đua tranh (đã test 20 khách tranh 1 tài khoản cuối → đúng 1 thành công, 19 từ chối); tài khoản Edit tách hẳn khỏi Shared Creative Pool |
| 3 | Cấp, gia hạn, tạm khóa, khôi phục & thu hồi | Hoàn thành | `grant` (Admin+MFA), `reserve` + `bind` (chữ ký payOS, biên lai trễ → `409 REVIEW_REQUIRED`), `renew` (trong hạn/grace 7 ngày, chặn sau grace `410 GRACE_ENDED`), `suspend`, `restore`, `revoke` (`202 CLEANUP_PENDING`, không bao giờ `FREE` trực tiếp) |
| 4 | Đồng bộ và khôi phục Skill cá nhân | Hoàn thành (Sandbox) / Có cổng kiểm chứng (Muse Cloud) | `PUT /v2/edit/accounts/{ref}/skills` (SHA-256 canonical + CAS `expected_remote_revision`), `GET /v2/edit/accounts/{ref}/skills` (readback độc lập phát hiện `DRIFT`), chặn nội dung chưa duyệt/secret |
| 5 | Dựng phim nhiều lớp (5 lớp `V1, V2, T1, A1, A2`) | Hoàn thành (Sandbox) / Chặn trung thực nếu Muse Cloud chưa xác minh | `POST /v2/edit/projects`, `POST /v2/edit/projects/{id}/assets` (sniff MIME, SHA-256, giới hạn 100 MB/file & 2 GB/tài khoản), `POST /v2/edit/jobs` (transition `fade/slideleft/zoom`, overlay `V2`, chữ `T1` + `.srt`, mix âm thanh `A1/A2`, `480/720/1080`, chặn AI tạo mới/URL/shell) |
| 6 | Theo dõi tiến độ, hủy & tải kết quả | Hoàn thành | `GET /v2/edit/jobs/{id}` (`sequence` đơn điệu), `POST /v2/edit/jobs/{id}/cancel`, `GET /v2/edit/jobs/{id}/result?asset_id=...` (hỗ trợ `Range 206`, `ETag` SHA-256, `private, no-store`, `nosniff`, kiểm tra lại binding trên từng request) |
| 7 | Làm sạch tài khoản trước khi cấp khách mới | Hoàn thành | `POST /cleanup` → `GET /cleanup/{id}` (bằng chứng độc lập `evidence_digest`) → `POST /cleanup/{id}/finalize` (chỉ `FREE` khi `VERIFIED_CLEAN` + đúng `proof_digest`, lỗi → `QUARANTINE`; ghi `generation_tombstones` vĩnh viễn chặn thế hệ cũ `410 GENERATION_REVOKED`) |
| + | Đối soát Lost ACK | Hoàn thành | `POST /v2/edit/lookup` trả nguyên biên lai gốc lưu bền vững ≥ 120 ngày (`200` / `404 NOT_FOUND_UNPROVEN` / `409 REVIEW_REQUIRED`) |

---

## 2. Đánh giá trung thực khả năng thực tế của Muse Cloud

MuseRouter **không giả lập thành công** và **không tự chuyển ngầm từ Muse Cloud về FFmpeg local**:

- **Chế độ `sandbox` (`MUSE2API_EDIT_V2_EXECUTOR=sandbox`)**:
  - `executor_mode = "sandbox"`, `simulated = true`.
  - Hỗ trợ đầy đủ 15 nhóm thao tác + render 5 lớp thật bằng FFmpeg + xác minh `ffprobe`/SHA-256 + `POST /v2/edit/sandbox/reset` để nghiệm thu chéo hai máy A–B (R01–R21).
- **Chế độ `muse` (`MUSE2API_EDIT_V2_EXECUTOR=muse`)**:
  - `executor_mode = "muse"`, `simulated = false`.
  - Các nhóm quản lý kho, vòng đời thuê, đối soát `/lookup`, theo dõi tiến độ/tải kết quả: `true`.
  - Các năng lực chưa xác minh ổn định trên Muse Cloud thật (`render.multilayer`, `skills.sync`, `skills.readback`, `accounts.cleanup.*`) mặc định `false` (chỉ mở qua cờ môi trường sau khi có bằng chứng xác minh thực tế); `jobs.cancel` là `false`.
  - Mọi yêu cầu gọi tính năng đang `false` bị từ chối ngay trước khi nhận việc bằng **HTTP `422 UNSUPPORTED_FEATURE`**.

---

## 3. Danh sách tệp mã nguồn & tài liệu

### Tệp mới tạo
- `src/muse2api/edit_v2/__init__.py`
- `src/muse2api/edit_v2/models.py`
- `src/muse2api/edit_v2/auth.py`
- `src/muse2api/edit_v2/store.py`
- `src/muse2api/edit_v2/executor.py`
- `src/muse2api/edit_v2/service.py`
- `src/muse2api/edit_v2/routes.py`
- `tests/test_edit_v2_contract.py`
- `docs/edit-v2/MUSEROUTER-V3.1-HANDOFF.md`

### Tệp đã tích hợp (không thay đổi hành vi `/v1/*`)
- `src/muse2api/services/container.py`
- `src/muse2api/app.py`
- `src/muse2api/api/routes/__init__.py`

---

## 4. Kết quả kiểm thử tự động

Chạy lệnh:
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_edit_v2_contract.py tests/test_video_recovery.py tests/test_image_diagnostics.py tests/test_pool.py tests/test_gemini_quota.py -q
```

- **Tổng kết**: **119 passed, 0 failed** (9.76s).
- **Bao phủ đầy đủ ma trận R01–R21**:
  - `R01`: Inventory cursor ổn định, `/capabilities`, `/openapi.json`, không lộ secret.
  - `R02–R03`: 20 khách đua 1 tài khoản cuối (đúng 1 được cấp), chặn thiếu MFA (`403 OWNER_MFA_REQUIRED`).
  - `R04`: `reserve` → chữ ký payOS → `bind` lặp 20 lần (1 binding duy nhất), biên lai trễ (`409 REVIEW_REQUIRED`).
  - `R05–R09, R19`: Nhắc hạn 3 ngày, hết hạn chặn việc mới, gia hạn trong grace, suspend/restore, revoke → cleanup fail → `QUARANTINE`, giả mạo `proof_digest` bị chặn `409`, finalize → `FREE`, cấp khách B tăng `generation++`, thế hệ cũ của A bị chặn `410 GENERATION_REVOKED`.
  - `R10–R11`: Đồng bộ/readback/xóa Skill, sai CAS bị chặn `409 SKILL_DRIFT`.
  - `R12–R14, R16–R17, R20`: Render thật 5 lớp (V1+fade, V2 logo, T1 chữ+SRT, A1 audio) kiểm chứng `ffprobe` (`480×854`, `h264`, `aac`, `~3.5s`) + SHA-256 + `Range 206` + chặn truy cập chéo tài khoản `404` + đối soát Lost ACK `/lookup` + kiểm chứng `MuseCloudV2Executor` trả `422 UNSUPPORTED_FEATURE`.
  - `R15, R21`: Hủy job đang chạy (`cancel_requested` → `cancelled`), không ảnh hưởng Creative V1 và Shared Pool.

---

## 5. Ghi chú triển khai & Bước tiếp theo

- **Trạng thái hiện tại**: Mã nguồn và kiểm thử đã sẵn sàng trên nhánh làm việc; **chưa tự khởi động lại production gateway** và **chưa tự đẩy lên git** để tránh ảnh hưởng phiên đang chạy.
- **Bàn giao sang MuseViral / Codex**: Gửi file `docs/edit-v2/MUSEROUTER-V3.1-HANDOFF.md` (đã gồm đủ endpoint, schema, xác thực, ma trận khả năng thực tế và bằng chứng kiểm thử, không có API key).
