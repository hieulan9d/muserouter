# 11 — MuseRouter to MuseViral (Dot / HUU2) Integration Handoff — Edit V1 (ME-1.0 Release Hardened)

- **Contract Version**: `ME-1.0` (`contract_version: 1`, decisions `1C, 2A, 3A, 4B`)
- **Staging Branch**: `staging/muse-edit-v1-me10` (base commit `03e5652`, isolated worktree `d:\muserouter_edit_v1_staging`)
- **Fixed Admin-Only Release Endpoint**: `https://edit-admin.lamsongnt.click` (via Cloudflare Named Tunnel `muserouter` -> loopback `127.0.0.1:18619`, with `/admin/*` blocked at both app layer and tunnel ingress)
- **Production Shared Pool Status**: `d:\muserouter` (PID 4892, port `18610`) is **100% untouched**.
- **OpenAPI Spec**: `docs/edit-v1/openapi-edit-v1.yaml` (validated with `yaml.safe_load` & 100% `$ref` resolution)
- **JSON Fixtures**: `docs/edit-v1/fixtures/01-capabilities.response.json` .. `10-e2e-runnable-sequence.json` + `fixtures/INDEX.md`

---

## 1. Strict Security Isolation (Release Hardening)

1. **`edit_v1` API Key Isolation**:
   - Any key created with `edit_v1: true` is **strictly restricted to `/v1/edit/*` only**.
   - Calling ANY non-edit or admin route (`/v1/chat/completions`, `/v1/responses`, `/v1/images/*`, `/v1/videos*`, `/v1/files*`, `/v1/media/*`, `/v1/models`, `/v1/jobs*`, `/admin/*`, `/admin/edit/*`) with an `edit_v1` key returns **HTTP `403`**.
2. **Dedicated Edit-Only Service Mode (`MUSE2API_EDIT_ONLY_SERVICE=true`)**:
   - When `MUSE2API_EDIT_ONLY_SERVICE=true`, the FastAPI app mounts **ONLY `/healthz` and `/v1/edit/*`**.
   - All `/admin/*`, `/admin/edit/*`, `/v1/chat/*`, `/v1/images/*`, `/v1/videos*`, `/v1/files*`, `/v1/responses*`, `/v1/models`, `/dashboard`, and `/readyz` return **HTTP `404`**.
   - Additionally, `/admin/*` is blocked at the Cloudflare Named Tunnel `muserouter` ingress rules for `https://edit-admin.lamsongnt.click`.
3. **Server-Side Admin-Test-Only Gate**:
   - `admin_test_only = true` and `public_customer_enabled = false` are enforced server-side.
   - Any `reserve`, `bind`, or `submit_job` payload carrying `public_customer: true`, `audience: "public"`, or `channel: "public_customer"` while `public_customer_enabled = false` is rejected with **HTTP `403 OPERATION_FORBIDDEN`**.

---

## 2. Exact Live Response States (`envelope.state` & `data`)

| Route | HTTP | `envelope.state` | Notes |
|---|---|---|---|
| `GET /v1/edit/capabilities` | `200` | `"ready"` | `asr_vi.enabled: bool`, `asr_vi.device: "cpu"`, `simulated: bool`, `admin_test_only: true`, `public_customer_enabled: false` |
| `POST /v1/edit/accounts/reserve` | `200` | `"RESERVED"` | `data`: `binding`, `hold_until`, `version` |
| `POST /v1/edit/accounts/bind` / `renew` | `200` | `"ACTIVE"` | `data`: `binding`, `version`, `expires_at`, `grace_until` |
| `POST /v1/edit/accounts/suspend` | `200` | `"EXPIRED_GRACE"` | `data`: `binding`, `version`, `grace_until`, `reason` |
| `POST /v1/edit/accounts/release` | `200` | `"AVAILABLE"` or `"QUARANTINED"` | Unused `RESERVED` -> `"AVAILABLE"`; ever `ACTIVE` -> `"QUARANTINED"` (never clicks Reset Muse) |
| `GET /v1/edit/accounts/status` | `200` | `"RESERVED" \| "ACTIVE" \| "EXPIRED_GRACE"` | `data`: `state`, `health`, `version`, `expires_at`, `grace_until`, `quota`, `active_job_id`, `storage` |
| `POST /v1/edit/projects` / `GET /projects/{id}` | `200` | `"ACTIVE"` | **UPPERCASE** `"ACTIVE"` |
| `DELETE /v1/edit/projects/{id}` | `200` | `"DELETED"` | Blocked (`409`) if active job or referenced assets exist |
| `POST /v1/edit/assets` | `200` | `"ACTIVE"` | **UPPERCASE** `"ACTIVE"` (not `"stored"`); `data`: `asset_id`, `project_id`, `kind`, `bytes`, `sha256`, `dedup_hit`, `expires_at`, `storage` |
| `DELETE /v1/edit/assets/{id}` | `200` | `"DELETED"` | Blocked (`409 ASSET_IN_USE`) if referenced |
| `POST /v1/edit/context/sync` | `200` | `"received"` | `data.applied_at: null`, `data.applied: false` until job runs |
| `POST /v1/edit/jobs` | `202` | `"accepted"` | `data`: `job_id`, `project_id`, `execution_account_ref`, `generation`, `state` |
| `POST /v1/edit/lookup` | `200` | *(original `state`)* | 12 canonical operations; strict `service_scope` + `binding` (`account_ref` + `lease_ref` + pre/post `generation`) |
| `GET /v1/edit/jobs/{id}` | `200` | `"accepted" \| "running" \| "succeeded" \| "failed" \| "cancelled" \| "unknown" \| "needs_review"` | — |
| `POST /v1/edit/jobs/{id}/cancel` | `200` | `"cancelled"` (only if confirmed) | `data`: `job_id`, `state`, `cancel_confirmed` |
| `GET /v1/edit/jobs/{id}/result` | `200` | *(binary stream)* | `Content-Type`, `Content-Length`, `X-Content-SHA256`, `X-Edit-Asset-Id`, `Cache-Control: private, no-store` |

---

## 3. Owner Admin-Only Testing Flow (No Real Payment on Admin Release)

On the **admin-only release** (`https://edit-admin.lamsongnt.click`, `admin_test_only = true`, `public_customer_enabled = false`):
- The owner's MuseViral admin test harness calls `POST /v1/edit/accounts/reserve` and `POST /v1/edit/accounts/bind` using an admin-test `order_ref` / `receipt_ref` (e.g. `admin_test_ord_...` / `admin_test_rcpt_...`) **without processing real customer payOS payments**.
- **STRICT PROHIBITION FOR PRODUCTION**: Fake/synthetic `receipt_ref` values are **strictly forbidden** on any future public customer release. Public customer `bind`/`renew` must only fire after verified payOS webhook settlement.
- **Lease TTL & Reuse Across Restarts**: Choose a reasonable `expires_at` (e.g. 7–30 days for owner admin testing) and persist the returned `{account_ref, lease_ref, generation}` in MuseViral. Both `edit_v1.db` (SQLite WAL) and `edit_projects.muse_thread_url` survive service restarts — simply reuse the existing binding headers without re-reserving. If renewing, update `generation` to the new returned value.

---

## 4. Connecting MuseViral (HUU2) Safely (Zero Secrets in Docs/ZIP)

- **Endpoint**: `https://edit-admin.lamsongnt.click` (routed via Cloudflare Named Tunnel `muserouter` to `127.0.0.1:18619`, with `/admin/*` blocked at tunnel ingress AND `MUSE2API_EDIT_ONLY_SERVICE=true` in the app).
- **Authentication**: Set `Authorization: Bearer <EDIT_V1_SERVICE_KEY>` via out-of-band environment variable / secret manager on HUU2. **NEVER** place raw API keys or Muse cookies in chat, Git, or ZIP bundles.
- **Isolated Staging Muse Cloud Config**:
  ```powershell
  $env:MUSE2API_HOST = "127.0.0.1"
  $env:MUSE2API_PORT = "18619"
  $env:MUSE2API_EDIT_ONLY_SERVICE = "true"
  $env:MUSE2API_EDIT_EXECUTOR = "muse"
  $env:MUSE2API_EDIT_ADMIN_TEST_ONLY = "true"
  $env:MUSE2API_EDIT_PUBLIC_CUSTOMER_ENABLED = "false"
  $env:MUSE2API_EDIT_CDP_PORT = "19225"
  $env:MUSE2API_EDIT_PROFILE_DIR = "D:\muserouter_edit_v1_release_data\chrome_edit_profile"
  ```
