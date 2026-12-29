# MuseRouter Edit V1 (ME-1.0) — Rollback & Safety Guide

## 1. Staging Isolation Guarantee
- All Muse Edit V1 (ME-1.0) development and verification runs strictly inside the isolated staging worktree `d:\muserouter_edit_v1_staging` on branch `staging/muse-edit-v1-me10` (branched from `03e5652`).
- Production `d:\muserouter` and its running process (PID 4892 on port `18610`) are **100% untouched**.
- Dedicated Edit state is persisted in its own SQLite WAL database (`<MUSE2API_DATA_DIR>/edit_v1.db`) and isolated blob directory (`<MUSE2API_DATA_DIR>/edit_v1_blobs/`), completely separate from Shared Pool `accounts.json`, `tasks.json`, `v2-uploads/references.db`, and `media/`.

## 2. Instant Feature Disable (Zero-Code Rollback)
If Muse Edit V1 is ever promoted to a shared deployment and needs to be disabled immediately:
1. Revoke the `edit_v1`-scoped service API key(s) via `PATCH /admin/keys/{key_id}` with `{"revoked": true}` (blocks all `/v1/edit/*` traffic immediately without affecting Shared Pool keys).
2. Remove or disable Dedicated accounts in `edit_v1.db` (or set `MUSE2API_EDIT_EXECUTOR=mock` in non-prod).
3. Shared Pool traffic (`/v1/chat/completions`, `/v1/images/*`, `/v1/videos*`) continues uninterrupted because `Account.pool` defaults to `"shared"`.

## 3. Git Patch / Branch Rollback
If the patch `muse_edit_v1_me10.patch` was applied to a target repository and must be reverted cleanly:

```powershell
# Option A: Revert patch cleanly in reverse
git apply -R muse_edit_v1_me10.patch

# Option B: Reset branch back to pre-ME10 base commit (03e5652)
git checkout 03e5652
```

## 4. Data & Account Hygiene on Rollback
- **Never** automatically click `Reset Muse` on real `muse.ai` accounts during rollback.
- Any real `muse.ai` account that entered `ACTIVE`, `EXPIRED_GRACE`, or `QUARANTINED` must remain quarantined until manual/verified cleanup confirms zero residual chat history, VM files, and `Memory.md`/`Soul.md` entries.
- Removing `<MUSE2API_DATA_DIR>/edit_v1.db` and `<MUSE2API_DATA_DIR>/edit_v1_blobs/` wipes all local staging Edit V1 state without touching `accounts.json`, `keys.json`, `proxies.json`, or `requests.db`.
