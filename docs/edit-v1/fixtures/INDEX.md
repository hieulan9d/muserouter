# Muse Edit V1 (ME-1.0) — Fixtures Index & Mapping to MuseViral (Dot)

| Fixture File | Endpoint(s) Covered | Notes & Alignment |
|---|---|---|
| `01-capabilities.response.json` | `GET /v1/edit/capabilities` (real Muse Cloud mode) | `executor_mode: "muse"`, `simulated: false`, `admin_test_only: true`, `public_customer_enabled: false`, real `asr_vi.enabled: true` (`faster-whisper small` on RTX 2060 CUDA), exact limits (`250 MiB` stream, `2,000,000,000 B` storage, `604800s` TTL) |
| `01b-capabilities-mock.response.json` | `GET /v1/edit/capabilities` (mock staging mode) | Explicitly sets `simulated: true` when `executor_mode: "mock"` even when `edit_enabled: true` |
| `02-accounts-reserve.json` | `POST /v1/edit/accounts/reserve` | `binding: null`, `200 RESERVED`, `503 NO_CAPACITY` |
| `03-accounts-bind-renew-status.json` | `POST /accounts/bind`, `POST /accounts/renew`, `GET /accounts/status` | **Flow 1 (`payos_auto`)**: Paid checkout flow (`reserve` + `bind` with verified payOS `order_ref` & `receipt_ref`), monotonic `generation` increments (`2 -> 3 -> 4`) on the same `account_ref` |
| `03b-accounts-grant-manual.json` | `POST /accounts/grant-manual`, `POST /lookup` (`grant_manual`) | **Flow 2 (`manual_grant`)**: Owner-only manual provisioning (`caller_role: "owner"`, `grant_ref`, `reason`, `granted_by`) — strictly forbids fake `order_ref`/`receipt_ref` (`400 INVALID_REQUEST`) and non-owner callers (`403 OPERATION_FORBIDDEN`) |
| `04-accounts-suspend-release.json` | `POST /accounts/suspend`, `POST /accounts/release` (used -> `QUARANTINED`) | Never auto-clicks Reset Muse (`reset_muse_triggered: false`) |
| `04b-accounts-release-unused.json` | `POST /accounts/release` (unused `RESERVED` -> `AVAILABLE`) | Unused reservation returns directly to `AVAILABLE` |
| `05-projects.json` | `POST /projects`, `GET /projects/{id}`, `DELETE /projects/{id}` | Binding headers + `Idempotency-Key` on DELETE |
| `06-assets-multipart.json` | `POST /v1/edit/assets` | Multipart `metadata` JSON envelope + `file` binary stream |
| `07-context-sync.json` | `POST /v1/edit/context/sync` | Distinguishes `received_at` vs `applied_at` |
| `08-jobs-and-lookup.json` | `POST /jobs`, `GET /jobs/{id}`, `POST /jobs/{id}/cancel`, `POST /lookup`, `GET /jobs/{id}/result` | Includes `cancel`, `lookup` for `reserve` (`binding: null`, scoped), and `lookup` for lost ACK (`unknown`, `PROVIDER_UNCERTAIN`, `auto_resubmitted: false`) |
| `09-errors.json` | All stable ME-1.0 error envelopes | `409 EDIT_BUSY`, `507 STORAGE_FULL`, `403 OPERATION_FORBIDDEN`, `400 UNSUPPORTED_OUTPUT`, `403 LEASE_EXPIRED`, `403 BINDING_MISMATCH`, `502 PROVIDER_UNCERTAIN`, `503 ASR_UNAVAILABLE` |
| `10-e2e-runnable-sequence.json` | Full ordered E2E flow | 5 videos + logo upload -> `context/sync` -> `concat` + `trim` + `overlay` -> `preview` 480p -> `export` 1080p -> `result` SHA-256 -> `renew` |

## Differences / Items Not Yet Present vs MuseViral's 21 Examples
1. **Binary `.mp4`/`.png` payloads** are intentionally excluded from JSON fixtures to keep the handoff ZIP lightweight and clean; `tests/test_edit_v1_me10.py` synthesizes real FFmpeg clips (including a >50 MiB stream fixture) at test time.
2. **Real `Reset Muse` automated cleanup (`QUARANTINED -> CLEANING -> VERIFIED_CLEAN -> AVAILABLE`)** remains manual/gated (`BLOCKED` until commercial & data-deletion approval); `/admin/edit/accounts/{ref}/cleanup` accepts explicit verification proof only.
3. **Timestamps in request payloads (`hold_until`, `expires_at`)** use Unix UTC epoch floats (e.g. `1801137600.0`) matching `edit_v1/models.py`.
