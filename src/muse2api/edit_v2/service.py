"""Core service implementing all 15 Muse Edit Pro V3.1 (/v2/edit) operations."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import secrets
import shutil
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..errors import UpstreamProxyError
from . import account_session
from .account_proxy import account_proxy_url
from .auth import AuthPrincipal, verify_signed_payos_receipt
from .executor import EditV2Executor, RenderJobSpec, SandboxDeterministicExecutor
from .models import (
    ACTIVE_JOB_STATES,
    ALLOWED_ASSET_KINDS,
    CAPABILITY_TTL_SECONDS,
    CONTRACT_VERSION,
    EXPIRY_NOTICE_SECONDS,
    EXPORT_HEIGHTS,
    GRACE_SECONDS,
    GUARDRAIL_VERSION,
    MAX_ACTIVE_JOBS_PER_CUSTOMER,
    MAX_FILE_BYTES,
    MAX_SKILL_MARKDOWN_BYTES,
    MAX_SKILL_PACK_BYTES,
    MAX_SKILL_PACK_ENTRIES,
    MAX_SRT_BYTES,
    PREVIEW_HEIGHTS,
    SCHEMA_REVISION,
    STORAGE_LIMIT_BYTES,
    STORAGE_TTL_SECONDS,
    BindingModel,
    EditV2Error,
    RequestEnvelope,
    canonical_digest,
    make_response_envelope,
    normalize_sha256,
    validate_multilayer_timeline,
    validate_opaque_ref,
    validate_skill_agent_instruction,
    validate_skill_agent_timeline,
    validate_skill_pack_zip,
)
from .store import EditV2Store

log = logging.getLogger(__name__)


def _sniff_mime(data: bytes, kind: str) -> str:
    head = data[:32]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"M4A ", b"M4B "):
            return "audio/mp4"
        return "video/mp4"
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    if head.startswith(b"OggS"):
        return "audio/ogg"
    if kind == "skill_pack":
        if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            return "application/zip"
        raise EditV2Error(422, "INVALID_ASSET", "skill_pack must be a valid ZIP archive.")
    if kind in ("subtitle", "srt"):
        if b"\x00" in data:
            raise EditV2Error(422, "INVALID_ASSET", "Subtitle asset contains null bytes.")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise EditV2Error(422, "INVALID_ASSET", "Subtitle asset must be valid UTF-8 SRT.") from exc
        if "-->" not in text:
            raise EditV2Error(422, "INVALID_ASSET", "Subtitle asset does not contain valid SRT timestamps.")
        return "application/x-subrip"
    raise EditV2Error(422, "INVALID_ASSET", f"Unrecognized or disallowed file signature for kind '{kind}'.")


_KIND_MIMES: dict[str, set[str]] = {
    "video": {"video/mp4"},
    "image": {"image/png", "image/jpeg", "image/webp"},
    "audio": {"audio/mpeg", "audio/mp4", "audio/wav", "audio/ogg"},
    "subtitle": {"application/x-subrip", "text/plain"},
    "srt": {"application/x-subrip", "text/plain"},
    "skill_pack": {"application/zip"},
}


class EditV2Service:
    """Isolated Muse Edit Pro V3.1 service with strict CAS, generation fencing, and durable receipts."""

    def __init__(
        self,
        data_dir: Path,
        *,
        executor: EditV2Executor | None = None,
        revision: str = "v3.1-sandbox",
        payos_secret: str = "",
        clock: Callable[[], float] = time.time,
        events: Any = None,
        on_job_finish: Callable[..., Any] | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.blobs_dir = self.data_dir / "edit_v2_blobs"
        self.work_dir = self.data_dir / "edit_v2_work"
        self.results_dir = self.data_dir / "edit_v2_results"
        for d in (self.blobs_dir, self.work_dir, self.results_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.store = EditV2Store(self.data_dir / "edit_v2.db")
        self.executor: EditV2Executor = executor or SandboxDeterministicExecutor(self.data_dir / "edit_v2_exec")
        self.revision = revision
        self.payos_secret = payos_secret
        self.clock = clock
        self.events = events
        self.on_job_finish = on_job_finish
        self.on_account_claim: Callable[[str, bool], None] | None = None
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._keep_alive: asyncio.Task[None] | None = None

    def startup(self) -> None:
        self.store.open()
        # Reconcile any in-flight jobs left from a previous worker crash/restart -> mark unknown/review
        now = self.clock()
        with self.store.tx() as c:
            # A Muse turn cannot be picked up again: its tab is gone. Say so and free the account;
            # the next turn stops whatever is still running in the thread.
            lost = json.dumps({"code": "EXECUTOR_UNAVAILABLE", "message": "MuseRouter restarted during this turn.", "retryable": True})
            for job in c.execute(
                "SELECT job_id, account_ref FROM edit_jobs WHERE edit_mode='skill_agent' "
                "AND state IN ('queued','accepted','running','cancel_requested','unknown')",
            ).fetchall():
                c.execute(
                    "UPDATE edit_jobs SET state='failed', stage='failed', error_json=?, sequence=sequence+1, updated_at=? WHERE job_id=?",
                    (lost, now, job["job_id"]),
                )
                self._clear_active_job_tx(c, job["account_ref"], job["job_id"], now)
            c.execute(
                """UPDATE edit_jobs
                   SET state='unknown', stage='interrupted', sequence=sequence+1, updated_at=?
                   WHERE state IN ('queued','accepted','running','cancel_requested')""",
                (now,),
            )
        pool = getattr(self.executor, "browser_pool", None)
        if pool is not None:
            pool.start_reaper()
            with contextlib.suppress(RuntimeError):  # no event loop: nothing to keep alive
                self._keep_alive = asyncio.get_running_loop().create_task(account_session.keep_alive(self.store, self.data_dir))

    async def shutdown(self) -> None:
        for task in [*self._tasks.values(), *([self._keep_alive] if self._keep_alive else [])]:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._tasks.clear()
        pool = getattr(self.executor, "browser_pool", None)
        if pool is not None:
            await pool.shutdown()
        self.store.close()

    # ---------------------------------------------------------------- helpers
    def _cap(self) -> dict[str, Any]:
        return self.executor.capabilities()

    def _require_op(self, op_name: str) -> None:
        ops = self._cap().get("operations") or {}
        if not ops.get(op_name, False):
            raise EditV2Error(
                422,
                "UNSUPPORTED_FEATURE",
                f"Operation '{op_name}' is not supported/enabled in the current environment.",
                details={"fields": [op_name]},
            )

    def _sync_expiry_tx(self, c: sqlite3.Connection, row: dict[str, Any], now: float) -> dict[str, Any]:
        """Auto-transition expired ACTIVE -> EXPIRED_GRACE and expired RESERVED -> FREE."""
        state = row["state"]
        if state == "RESERVED" and row["hold_until"] and now >= float(row["hold_until"]):
            c.execute(
                """UPDATE edit_accounts
                   SET state='FREE', lease_ref=NULL, customer_ref=NULL, tenant=NULL,
                       order_ref=NULL, hold_until=NULL, version=version+1, updated_at=?
                   WHERE account_ref=?""",
                (now, row["account_ref"]),
            )
            row = dict(c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (row["account_ref"],)).fetchone())
        elif state == "ACTIVE" and row["expires_at"] and now >= float(row["expires_at"]):
            c.execute(
                """UPDATE edit_accounts
                   SET state='EXPIRED_GRACE', version=version+1, updated_at=?
                   WHERE account_ref=?""",
                (now, row["account_ref"]),
            )
            row = dict(c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (row["account_ref"],)).fetchone())
        return row

    def _check_tombstone(self, c: sqlite3.Connection, account_ref: str, generation: int) -> None:
        tomb = c.execute(
            "SELECT 1 FROM generation_tombstones WHERE account_ref=? AND generation=?",
            (account_ref, generation),
        ).fetchone()
        if tomb is not None:
            raise EditV2Error(410, "GENERATION_REVOKED", "Binding generation has been permanently revoked.")

    def _load_scoped_account(
        self,
        c: sqlite3.Connection,
        principal: AuthPrincipal,
        binding: BindingModel,
        *,
        expected_account_ref: str | None = None,
        now: float,
    ) -> dict[str, Any]:
        binding.validate_opaque()
        if expected_account_ref is not None and binding.account_ref != expected_account_ref:
            raise EditV2Error(409, "BINDING_MISMATCH", "Path account_ref does not match binding.account_ref.")
        self._check_tombstone(c, binding.account_ref, binding.generation)
        raw = c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (binding.account_ref,)).fetchone()
        if raw is None:
            raise EditV2Error(404, "NOT_FOUND", "Scoped resource not found.")
        row = self._sync_expiry_tx(c, dict(raw), now)
        if row["tenant"] != principal.tenant:
            raise EditV2Error(404, "NOT_FOUND", "Scoped resource not found.")
        if row["lease_ref"] != binding.lease_ref or int(row["generation"]) != int(binding.generation):
            raise EditV2Error(409, "BINDING_MISMATCH", "Binding lease_ref or generation does not match active account binding.")
        return row

    def _check_idempotency(
        self,
        c: sqlite3.Connection,
        principal: AuthPrincipal,
        operation: str,
        env: RequestEnvelope,
    ) -> tuple[str, tuple[int, dict[str, Any]] | None]:
        validate_opaque_ref(env.idempotency_key, "idempotency_key")
        digest = canonical_digest({
            "operation": operation,
            "binding": env.binding.model_dump() if env.binding else None,
            "payload": env.payload,
        })
        existing = self.store.get_receipt(c, principal.tenant, operation, env.idempotency_key)
        if existing is not None:
            if existing["request_digest"] != digest:
                raise EditV2Error(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "Idempotency key already used with a different request payload or binding.",
                )
            return digest, (int(existing["status_code"]), json.loads(existing["response_json"]))
        return digest, None

    def _dual_digests(self, env: RequestEnvelope) -> tuple[str, str]:
        """Compute both V3.2 lookup digest variants: payload-only (_v2_wire) and binding+payload (execute_v2_operation)."""
        payload_digest = canonical_digest(env.payload)
        envelope_digest = canonical_digest({
            "binding": env.binding.model_dump() if env.binding else None,
            "payload": env.payload,
        })
        return payload_digest, envelope_digest

    async def _dispose_browser_context(self, account_ref: str, lease_ref: str, generation: int) -> None:
        pool = getattr(self.executor, "browser_pool", None)
        if pool is not None:
            await pool.dispose_lease_context(account_ref, lease_ref, generation)

    # ---------------------------------------------------------------- capabilities
    async def get_capabilities(self) -> dict[str, Any]:
        cap = await self.executor.async_capabilities()
        return make_response_envelope(
            state="ready",
            data={
                "executor_mode": cap["executor_mode"],
                "simulated": cap["simulated"],
                "environment": cap["environment"],
                "revision": self.revision,
                "schema_revision": SCHEMA_REVISION,
                "guardrail_version": GUARDRAIL_VERSION,
                "capability_ttl_seconds": CAPABILITY_TTL_SECONDS,
                "operations": cap["operations"],
                "timeline_schemas": cap["timeline_schemas"],
                "features": cap["features"],
                "limits": {
                    "storage_limit_bytes": STORAGE_LIMIT_BYTES,
                    "max_active_jobs_per_customer": MAX_ACTIVE_JOBS_PER_CUSTOMER,
                    "max_file_bytes": MAX_FILE_BYTES,
                    "max_skill_pack_bytes": MAX_SKILL_PACK_BYTES,
                    "max_skill_pack_entries": MAX_SKILL_PACK_ENTRIES,
                    "storage_ttl_seconds": STORAGE_TTL_SECONDS,
                    "preview_heights": PREVIEW_HEIGHTS,
                    "export_heights": EXPORT_HEIGHTS,
                },
            },
        )

    # ---------------------------------------------------------------- 1. List accounts
    def list_accounts(
        self,
        principal: AuthPrincipal,
        *,
        cursor: str | None = None,
        limit: int = 50,
        state: str | None = None,
    ) -> dict[str, Any]:
        self._require_op("accounts.list")
        if not principal.is_owner_token:
            raise EditV2Error(403, "SCOPE_DENIED", "Owner inventory access required.")
        if limit < 1 or limit > 100:
            raise EditV2Error(422, "INVALID_SCHEMA", "limit must be between 1 and 100.")
        now = self.clock()
        with self.store.tx() as c:
            all_rows = [self._sync_expiry_tx(c, dict(r), now) for r in c.execute("SELECT * FROM edit_accounts ORDER BY account_ref ASC").fetchall()]
            if state:
                all_rows = [r for r in all_rows if r["state"] == state]
            if cursor:
                all_rows = [r for r in all_rows if r["account_ref"] > cursor]
            page = all_rows[:limit]
            next_cursor = page[-1]["account_ref"] if len(all_rows) > limit else None
            items = [
                {
                    "account_ref": r["account_ref"],
                    "state": r["state"],
                    "health": r["health"],
                    "version": int(r["version"]),
                    "lease_ref": r["lease_ref"],
                    "generation": int(r["generation"]),
                }
                for r in page
            ]
        return make_response_envelope(
            state="OK",
            data={"items": items, "next_cursor": next_cursor, "as_of": int(now)},
        )

    # ---------------------------------------------------------------- 2. Availability / health
    def get_availability(self) -> dict[str, Any]:
        self._require_op("accounts.health")
        now = self.clock()
        counts = {"free": 0, "reserved": 0, "active": 0, "grace": 0, "quarantine": 0}
        with self.store.tx() as c:
            rows = [self._sync_expiry_tx(c, dict(r), now) for r in c.execute("SELECT * FROM edit_accounts").fetchall()]
            for r in rows:
                st = r["state"]
                if st == "FREE":
                    counts["free"] += 1
                elif st == "RESERVED":
                    counts["reserved"] += 1
                elif st == "ACTIVE":
                    counts["active"] += 1
                elif st == "EXPIRED_GRACE":
                    counts["grace"] += 1
                elif st == "QUARANTINE":
                    counts["quarantine"] += 1
        return make_response_envelope(
            state="OK",
            data={**counts, "health": "OK", "as_of": int(now)},
        )

    def get_account_status(self, principal: AuthPrincipal, account_ref: str, binding: BindingModel) -> dict[str, Any]:
        self._require_op("accounts.health")
        now = self.clock()
        with self.store.tx() as c:
            row = self._load_scoped_account(c, principal, binding, expected_account_ref=account_ref, now=now)
            exp = row["expires_at"]
            notice_3d = bool(exp and row["state"] == "ACTIVE" and 0 < (float(exp) - now) <= EXPIRY_NOTICE_SECONDS)
            return make_response_envelope(
                binding=binding.model_dump(),
                remote_id=row["lease_ref"],
                state=row["state"],
                data={
                    "state": row["state"],
                    "health": row["health"],
                    "version": int(row["version"]),
                    "expires_at": int(exp) if exp else None,
                    "grace_until": int(row["grace_until"]) if row["grace_until"] else None,
                    "active_job_id": row["active_job_id"],
                    "expiry_notice_3d": notice_3d,
                },
            )

    # ---------------------------------------------------------------- 3. Dedicated grant / reserve / bind
    def grant_account(self, principal: AuthPrincipal, env: RequestEnvelope) -> tuple[int, dict[str, Any]]:
        self._require_op("accounts.grant")
        if env.binding is not None:
            raise EditV2Error(422, "INVALID_SCHEMA", "accounts.grant requires binding=null.")
        p = env.payload
        customer_ref = validate_opaque_ref(p.get("customer_ref"), "payload.customer_ref")
        grant_ref = validate_opaque_ref(p.get("grant_ref"), "payload.grant_ref")
        validate_opaque_ref(p.get("actor_ref"), "payload.actor_ref")
        expires_at = p.get("expires_at")
        if not isinstance(expires_at, (int, float)):
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expires_at must be UTC epoch seconds.")
        req_acc = p.get("requested_account_ref")
        if req_acc is not None:
            validate_opaque_ref(req_acc, "payload.requested_account_ref")
        exp_ver = p.get("expected_account_version")
        if exp_ver is not None and type(exp_ver) is not int:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expected_account_version must be an integer.")
        now = self.clock()
        if float(expires_at) <= now:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expires_at must be in the future.")

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "accounts.grant", env)
            if replay is not None:
                return replay
            # Enforce unique active/reserved/grace account per tenant+customer
            held = c.execute(
                """SELECT account_ref FROM edit_accounts
                   WHERE tenant=? AND customer_ref=? AND state IN ('RESERVED','ACTIVE','EXPIRED_GRACE','SUSPENDING','SUSPENDED')""",
                (principal.tenant, customer_ref),
            ).fetchone()
            if held is not None:
                raise EditV2Error(409, "ACCOUNT_BUSY", "Customer already holds a dedicated Muse account.")

            if req_acc:
                raw = c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (req_acc,)).fetchone()
                if raw is None:
                    raise EditV2Error(404, "NOT_FOUND", "Requested account not found.")
                acc = self._sync_expiry_tx(c, dict(raw), now)
                if acc["state"] != "FREE":
                    raise EditV2Error(409, "ACCOUNT_BUSY", f"Requested account is not FREE (state={acc['state']}).")
                if exp_ver is not None and int(acc["version"]) != exp_ver:
                    raise EditV2Error(409, "VERSION_CONFLICT", "Account version mismatch.")
            else:
                raws = c.execute("SELECT * FROM edit_accounts WHERE state='FREE' AND health='OK' ORDER BY account_ref ASC").fetchall()
                acc = None
                for r in raws:
                    synced = self._sync_expiry_tx(c, dict(r), now)
                    if synced["state"] == "FREE":
                        acc = synced
                        break
                if acc is None:
                    raise EditV2Error(503, "NO_CAPACITY", "No clean FREE dedicated Muse account available.")

            new_gen = int(acc["generation"]) + 1
            new_ver = int(acc["version"]) + 1
            lease_ref = f"lease_{secrets.token_hex(8)}"
            grace_until = int(expires_at) + GRACE_SECONDS
            c.execute(
                """UPDATE edit_accounts
                   SET state='ACTIVE', version=?, generation=?, lease_ref=?, customer_ref=?,
                       tenant=?, grant_ref=?, grant_type='manual_grant', order_ref=NULL,
                       hold_until=NULL, expires_at=?, grace_until=?, active_job_id=NULL,
                       quarantine_reason=NULL, updated_at=?
                   WHERE account_ref=? AND version=? AND state='FREE'""",
                (
                    new_ver, new_gen, lease_ref, customer_ref, principal.tenant,
                    grant_ref, int(expires_at), grace_until, now, acc["account_ref"], acc["version"],
                ),
            )
            if c.total_changes == 0:
                raise EditV2Error(409, "VERSION_CONFLICT", "Concurrent mutation on account.")
            binding_dict = {"account_ref": acc["account_ref"], "lease_ref": lease_ref, "generation": new_gen}
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=lease_ref,
                state="ACTIVE",
                data={
                    "customer_ref": customer_ref,
                    "grant_ref": grant_ref,
                    "grant_type": "manual_grant",
                    "version": new_ver,
                    "expires_at": int(expires_at),
                    "grace_until": grace_until,
                },
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="accounts.grant",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=acc["account_ref"],
                customer_ref=customer_ref,
                order_ref=None,
                grant_ref=grant_ref,
                remote_id=lease_ref,
                status_code=201,
                response=resp,
                now=now,
            )
            if self.on_account_claim:
                self.on_account_claim(acc["account_ref"], True)
            return 201, resp

    def reserve_account(self, principal: AuthPrincipal, env: RequestEnvelope) -> tuple[int, dict[str, Any]]:
        self._require_op("accounts.grant")
        if env.binding is not None:
            raise EditV2Error(422, "INVALID_SCHEMA", "accounts.reserve requires binding=null.")
        p = env.payload
        customer_ref = validate_opaque_ref(p.get("customer_ref"), "payload.customer_ref")
        order_ref = validate_opaque_ref(p.get("order_ref"), "payload.order_ref")
        hold_until = p.get("hold_until")
        now = self.clock()
        if not isinstance(hold_until, (int, float)) or float(hold_until) <= now:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.hold_until must be a future UTC epoch timestamp.")

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "accounts.reserve", env)
            if replay is not None:
                return replay
            # Check duplicate order_ref or customer already holding an account
            dup = c.execute(
                "SELECT * FROM edit_accounts WHERE tenant=? AND (order_ref=? OR customer_ref=?) AND state IN ('RESERVED','ACTIVE','EXPIRED_GRACE','SUSPENDING','SUSPENDED')",
                (principal.tenant, order_ref, customer_ref),
            ).fetchone()
            if dup is not None:
                raise EditV2Error(409, "ACCOUNT_BUSY", "Customer or order already has an active or reserved account.")

            raws = c.execute("SELECT * FROM edit_accounts WHERE state='FREE' AND health='OK' ORDER BY account_ref ASC").fetchall()
            acc = None
            for r in raws:
                synced = self._sync_expiry_tx(c, dict(r), now)
                if synced["state"] == "FREE":
                    acc = synced
                    break
            if acc is None:
                raise EditV2Error(503, "NO_CAPACITY", "No clean FREE dedicated Muse account available.")

            new_gen = int(acc["generation"]) + 1
            new_ver = int(acc["version"]) + 1
            lease_ref = f"lease_{secrets.token_hex(8)}"
            c.execute(
                """UPDATE edit_accounts
                   SET state='RESERVED', version=?, generation=?, lease_ref=?, customer_ref=?,
                       tenant=?, order_ref=?, hold_until=?, updated_at=?
                   WHERE account_ref=? AND version=? AND state='FREE'""",
                (new_ver, new_gen, lease_ref, customer_ref, principal.tenant, order_ref, int(hold_until), now, acc["account_ref"], acc["version"]),
            )
            binding_dict = {"account_ref": acc["account_ref"], "lease_ref": lease_ref, "generation": new_gen}
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=lease_ref,
                state="RESERVED",
                data={
                    "customer_ref": customer_ref,
                    "order_ref": order_ref,
                    "version": new_ver,
                    "hold_until": int(hold_until),
                },
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="accounts.reserve",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=acc["account_ref"],
                customer_ref=customer_ref,
                order_ref=order_ref,
                grant_ref=None,
                remote_id=lease_ref,
                status_code=201,
                response=resp,
                now=now,
            )
            if self.on_account_claim:
                self.on_account_claim(acc["account_ref"], True)
            return 201, resp

    def bind_account(self, principal: AuthPrincipal, env: RequestEnvelope) -> tuple[int, dict[str, Any]]:
        self._require_op("accounts.grant")
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "accounts.bind requires scoped binding.")
        p = env.payload
        order_ref = validate_opaque_ref(p.get("order_ref"), "payload.order_ref")
        receipt_ref = validate_opaque_ref(p.get("receipt_ref"), "payload.receipt_ref")
        expires_at = p.get("expires_at")
        exp_ver = p.get("expected_version")
        now = self.clock()
        if not isinstance(expires_at, (int, float)) or float(expires_at) <= now:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expires_at must be a future UTC epoch timestamp.")
        if type(exp_ver) is not int:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expected_version must be an integer.")
        verify_signed_payos_receipt(p, secret=self.payos_secret, order_ref=order_ref, receipt_ref=receipt_ref)

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "accounts.bind", env)
            if replay is not None:
                return replay
            raw = c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (env.binding.account_ref,)).fetchone()
            if raw is None:
                raise EditV2Error(404, "NOT_FOUND", "Reserved account not found.")
            row = dict(raw)
            # Late receipt after reservation hold expired -> REVIEW_REQUIRED (never silent re-bind!)
            if row["state"] == "RESERVED" and row["hold_until"] and now >= float(row["hold_until"]):
                self._sync_expiry_tx(c, row, now)
                raise EditV2Error(409, "REVIEW_REQUIRED", "Reservation hold expired before payment receipt arrived; manual review required.")
            row = self._load_scoped_account(c, principal, env.binding, now=now)
            if row["state"] != "RESERVED" or row["order_ref"] != order_ref:
                raise EditV2Error(409, "REVIEW_REQUIRED", f"Account is not in matching RESERVED state (state={row['state']}).")
            if int(row["version"]) != exp_ver:
                raise EditV2Error(409, "VERSION_CONFLICT", "Account version mismatch.")

            new_ver = int(row["version"]) + 1
            grace_until = int(expires_at) + GRACE_SECONDS
            c.execute(
                """UPDATE edit_accounts
                   SET state='ACTIVE', version=?, grant_type='paid_order',
                       hold_until=NULL, expires_at=?, grace_until=?, updated_at=?
                   WHERE account_ref=? AND version=?""",
                (new_ver, int(expires_at), grace_until, now, row["account_ref"], row["version"]),
            )
            binding_dict = env.binding.model_dump()
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=row["lease_ref"],
                state="ACTIVE",
                data={
                    "order_ref": order_ref,
                    "receipt_ref": receipt_ref,
                    "version": new_ver,
                    "expires_at": int(expires_at),
                    "grace_until": grace_until,
                },
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="accounts.bind",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=row["account_ref"],
                customer_ref=row["customer_ref"],
                order_ref=order_ref,
                grant_ref=receipt_ref,
                remote_id=row["lease_ref"],
                status_code=200,
                response=resp,
                now=now,
            )
            return 200, resp

    # ---------------------------------------------------------------- 4. Renew
    def renew_account(
        self,
        principal: AuthPrincipal,
        account_ref: str,
        env: RequestEnvelope,
        *,
        mfa_verified: bool,
    ) -> tuple[int, dict[str, Any]]:
        self._require_op("accounts.renew")
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "accounts.renew requires scoped binding.")
        p = env.payload
        renew_ref = validate_opaque_ref(p.get("renew_ref"), "payload.renew_ref")
        exp_ver = p.get("expected_version")
        expires_at = p.get("expires_at")
        receipt_ref = p.get("receipt_ref")
        now = self.clock()
        if type(exp_ver) is not int:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expected_version must be an integer.")
        if not isinstance(expires_at, (int, float)) or float(expires_at) <= now:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expires_at must be a future UTC epoch timestamp.")
        if not mfa_verified:
            if not receipt_ref:
                raise EditV2Error(403, "OWNER_MFA_REQUIRED", "Renew requires signed payOS receipt or Owner+MFA assertion.")
            validate_opaque_ref(receipt_ref, "payload.receipt_ref")
            verify_signed_payos_receipt(p, secret=self.payos_secret, receipt_ref=receipt_ref)

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "accounts.renew", env)
            if replay is not None:
                return replay
            row = self._load_scoped_account(c, principal, env.binding, expected_account_ref=account_ref, now=now)
            if row["state"] in ("CLEANUP_PENDING", "CLEANING", "VERIFIED_CLEAN", "QUARANTINE"):
                raise EditV2Error(409, "REVIEW_REQUIRED", f"Cannot renew account in state '{row['state']}'.")
            if row["state"] not in ("ACTIVE", "EXPIRED_GRACE"):
                raise EditV2Error(409, "VERSION_CONFLICT", f"Cannot renew account in state '{row['state']}'.")
            if row["grace_until"] and now > float(row["grace_until"]):
                raise EditV2Error(410, "GRACE_ENDED", "Grace period has ended; renewal is blocked.")
            if row["active_job_id"]:
                raise EditV2Error(409, "ACCOUNT_BUSY", "Active or uncertain job in progress; reconcile before renewing.")
            if int(row["version"]) != exp_ver:
                raise EditV2Error(409, "VERSION_CONFLICT", "Account version mismatch.")

            new_ver = int(row["version"]) + 1
            grace_until = int(expires_at) + GRACE_SECONDS
            c.execute(
                """UPDATE edit_accounts
                   SET state='ACTIVE', version=?, expires_at=?, grace_until=?, updated_at=?
                   WHERE account_ref=? AND version=?""",
                (new_ver, int(expires_at), grace_until, now, row["account_ref"], row["version"]),
            )
            binding_dict = env.binding.model_dump()
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=row["lease_ref"],
                state="ACTIVE",
                data={
                    "renew_ref": renew_ref,
                    "version": new_ver,
                    "expires_at": int(expires_at),
                    "grace_until": grace_until,
                },
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="accounts.renew",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=row["account_ref"],
                customer_ref=row["customer_ref"],
                order_ref=row["order_ref"],
                grant_ref=renew_ref,
                remote_id=row["lease_ref"],
                status_code=200,
                response=resp,
                now=now,
            )
            return 200, resp

    # ---------------------------------------------------------------- 5. Suspend
    async def suspend_account(self, principal: AuthPrincipal, account_ref: str, env: RequestEnvelope) -> tuple[int, dict[str, Any]]:
        self._require_op("accounts.suspend")
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "accounts.suspend requires scoped binding.")
        p = env.payload
        exp_ver = p.get("expected_version")
        suspend_ref = validate_opaque_ref(p.get("suspend_ref"), "payload.suspend_ref")
        if type(exp_ver) is not int:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expected_version must be an integer.")
        now = self.clock()

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "accounts.suspend", env)
            if replay is not None:
                return replay
            row = self._load_scoped_account(c, principal, env.binding, expected_account_ref=account_ref, now=now)
            if row["state"] not in ("ACTIVE", "EXPIRED_GRACE", "SUSPENDING"):
                raise EditV2Error(409, "VERSION_CONFLICT", f"Cannot suspend account in state '{row['state']}'.")
            if int(row["version"]) != exp_ver:
                raise EditV2Error(409, "VERSION_CONFLICT", "Account version mismatch.")

            new_ver = int(row["version"]) + 1
            active_job = row["active_job_id"]
            new_state = "SUSPENDING" if active_job else "SUSPENDED"
            status_code = 202 if active_job else 200
            c.execute(
                "UPDATE edit_accounts SET state=?, version=?, updated_at=? WHERE account_ref=? AND version=?",
                (new_state, new_ver, now, row["account_ref"], row["version"]),
            )
            binding_dict = env.binding.model_dump()
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=row["lease_ref"],
                state=new_state,
                data={
                    "version": new_ver,
                    "admissions_closed": True,
                    "active_job_id": active_job,
                    "suspend_ref": suspend_ref,
                },
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="accounts.suspend",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=row["account_ref"],
                customer_ref=row["customer_ref"],
                order_ref=row["order_ref"],
                grant_ref=suspend_ref,
                remote_id=row["lease_ref"],
                status_code=status_code,
                response=resp,
                now=now,
            )
        if not active_job:
            await self._dispose_browser_context(row["account_ref"], row["lease_ref"], int(row["generation"]))
        return status_code, resp

    # ---------------------------------------------------------------- 6. Restore
    def restore_account(self, principal: AuthPrincipal, account_ref: str, env: RequestEnvelope) -> tuple[int, dict[str, Any]]:
        self._require_op("accounts.restore")
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "accounts.restore requires scoped binding.")
        p = env.payload
        exp_ver = p.get("expected_version")
        restore_ref = validate_opaque_ref(p.get("restore_ref"), "payload.restore_ref")
        if type(exp_ver) is not int:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expected_version must be an integer.")
        now = self.clock()

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "accounts.restore", env)
            if replay is not None:
                return replay
            row = self._load_scoped_account(c, principal, env.binding, expected_account_ref=account_ref, now=now)
            if row["state"] != "SUSPENDED":
                raise EditV2Error(409, "VERSION_CONFLICT", f"Restore requires proven SUSPENDED state (current={row['state']}).")
            if row["active_job_id"]:
                raise EditV2Error(409, "ACCOUNT_BUSY", "Cannot restore while an uncertain or active job exists.")
            if row["expires_at"] and now >= float(row["expires_at"]):
                raise EditV2Error(410, "LEASE_EXPIRED", "Lease expired while suspended; renew required instead of restore.")
            if int(row["version"]) != exp_ver:
                raise EditV2Error(409, "VERSION_CONFLICT", "Account version mismatch.")

            new_ver = int(row["version"]) + 1
            c.execute(
                "UPDATE edit_accounts SET state='ACTIVE', version=?, updated_at=? WHERE account_ref=? AND version=?",
                (new_ver, now, row["account_ref"], row["version"]),
            )
            binding_dict = env.binding.model_dump()
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=row["lease_ref"],
                state="ACTIVE",
                data={
                    "version": new_ver,
                    "health": row["health"],
                    "expires_at": int(row["expires_at"]) if row["expires_at"] else None,
                    "restore_ref": restore_ref,
                },
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="accounts.restore",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=row["account_ref"],
                customer_ref=row["customer_ref"],
                order_ref=row["order_ref"],
                grant_ref=restore_ref,
                remote_id=row["lease_ref"],
                status_code=200,
                response=resp,
                now=now,
            )
            return 200, resp

    # ---------------------------------------------------------------- 7. Revoke
    async def revoke_account(self, principal: AuthPrincipal, account_ref: str, env: RequestEnvelope) -> tuple[int, dict[str, Any]]:
        self._require_op("accounts.revoke")
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "accounts.revoke requires scoped binding.")
        p = env.payload
        exp_ver = p.get("expected_version")
        revoke_ref = validate_opaque_ref(p.get("revoke_ref"), "payload.revoke_ref")
        if type(exp_ver) is not int:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expected_version must be an integer.")
        now = self.clock()

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "accounts.revoke", env)
            if replay is not None:
                return replay
            row = self._load_scoped_account(c, principal, env.binding, expected_account_ref=account_ref, now=now)
            if row["state"] not in ("ACTIVE", "EXPIRED_GRACE", "SUSPENDING", "SUSPENDED"):
                raise EditV2Error(409, "VERSION_CONFLICT", f"Cannot revoke account in state '{row['state']}'.")
            if int(row["version"]) != exp_ver:
                raise EditV2Error(409, "VERSION_CONFLICT", "Account version mismatch.")

            new_ver = int(row["version"]) + 1
            c.execute(
                "UPDATE edit_accounts SET state='CLEANUP_PENDING', version=?, updated_at=? WHERE account_ref=? AND version=?",
                (new_ver, now, row["account_ref"], row["version"]),
            )
            binding_dict = env.binding.model_dump()
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=row["lease_ref"],
                state="CLEANUP_PENDING",
                data={
                    "version": new_ver,
                    "revoke_ref": revoke_ref,
                    "admissions_closed": True,
                    "active_job_id": row["active_job_id"],
                },
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="accounts.revoke",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=row["account_ref"],
                customer_ref=row["customer_ref"],
                order_ref=row["order_ref"],
                grant_ref=revoke_ref,
                remote_id=row["lease_ref"],
                status_code=202,
                response=resp,
                now=now,
            )
        await self._dispose_browser_context(row["account_ref"], row["lease_ref"], int(row["generation"]))
        return 202, resp

    # ---------------------------------------------------------------- 8. Cleanup request, verify, finalize
    async def request_cleanup(self, principal: AuthPrincipal, account_ref: str, env: RequestEnvelope) -> tuple[int, dict[str, Any]]:
        self._require_op("accounts.cleanup.request")
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "accounts.cleanup.request requires scoped binding.")
        p = env.payload
        exp_ver = p.get("expected_version")
        cleanup_ref = validate_opaque_ref(p.get("cleanup_ref"), "payload.cleanup_ref")
        policy = str(p.get("policy") or "dedicated_reset_v1")
        if type(exp_ver) is not int:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expected_version must be an integer.")
        now = self.clock()

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "accounts.cleanup.request", env)
            if replay is not None:
                return replay
            row = self._load_scoped_account(c, principal, env.binding, expected_account_ref=account_ref, now=now)
            grace_expired = bool(row["state"] == "EXPIRED_GRACE" and row["grace_until"] and now > float(row["grace_until"]))
            if row["state"] not in ("CLEANUP_PENDING", "QUARANTINE") and not grace_expired:
                raise EditV2Error(409, "VERSION_CONFLICT", f"Account is not eligible for cleanup (state={row['state']}).")
            if row["active_job_id"]:
                raise EditV2Error(409, "ACCOUNT_BUSY", "Cannot start cleanup while an active job is running.")
            if int(row["version"]) != exp_ver:
                raise EditV2Error(409, "VERSION_CONFLICT", "Account version mismatch.")

            cleanup_id = f"cln_{secrets.token_hex(8)}"
            new_ver = int(row["version"]) + 1
            c.execute(
                "UPDATE edit_accounts SET state='CLEANING', version=?, updated_at=? WHERE account_ref=? AND version=?",
                (new_ver, now, row["account_ref"], row["version"]),
            )
            c.execute(
                """INSERT INTO edit_cleanups
                   (cleanup_id, account_ref, lease_ref, generation, tenant, cleanup_ref, policy, state, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'CLEANING', ?, ?)""",
                (cleanup_id, row["account_ref"], row["lease_ref"], int(row["generation"]), principal.tenant, cleanup_ref, policy, now, now),
            )
            binding_dict = env.binding.model_dump()
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=cleanup_id,
                state="CLEANING",
                data={"cleanup_id": cleanup_id, "version": new_ver},
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="accounts.cleanup.request",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=row["account_ref"],
                customer_ref=row["customer_ref"],
                order_ref=row["order_ref"],
                grant_ref=cleanup_ref,
                remote_id=cleanup_id,
                status_code=202,
                response=resp,
                now=now,
            )

        # Immediately dispose browser context & execute cleanup + independent verification
        await self._dispose_browser_context(row["account_ref"], row["lease_ref"], int(row["generation"]))
        await self._execute_cleanup(cleanup_id, row["account_ref"], int(row["generation"]))
        return 202, resp

    async def _execute_cleanup(self, cleanup_id: str, account_ref: str, generation: int) -> None:
        # Remove local router blobs/projects/assets/skills for this (account_ref, generation)
        with self.store.tx() as c:
            asset_rows = c.execute(
                "SELECT storage_path FROM edit_assets WHERE account_ref=? AND generation=?",
                (account_ref, generation),
            ).fetchall()
            for ar in asset_rows:
                Path(ar["storage_path"]).unlink(missing_ok=True)
            job_rows = c.execute(
                "SELECT result_json FROM edit_jobs WHERE account_ref=? AND generation=?",
                (account_ref, generation),
            ).fetchall()
            for jr in job_rows:
                if jr["result_json"]:
                    res_meta = json.loads(jr["result_json"])
                    if p := res_meta.get("_path"):
                        Path(p).unlink(missing_ok=True)
            c.execute("DELETE FROM edit_assets WHERE account_ref=? AND generation=?", (account_ref, generation))
            c.execute("DELETE FROM edit_projects WHERE account_ref=? AND generation=?", (account_ref, generation))
            c.execute("DELETE FROM edit_skills WHERE account_ref=? AND generation=?", (account_ref, generation))
            c.execute(
                "DELETE FROM edit_jobs WHERE account_ref=? AND generation=? AND state NOT IN ('queued','accepted','running','cancel_requested')",
                (account_ref, generation),
            )
            remaining = {
                "jobs_remaining": c.execute(
                    "SELECT COUNT(*) FROM edit_jobs WHERE account_ref=? AND generation=?",
                    (account_ref, generation),
                ).fetchone()[0],
                "remote_projects_remaining": c.execute(
                    "SELECT COUNT(*) FROM edit_projects WHERE account_ref=? AND generation=?",
                    (account_ref, generation),
                ).fetchone()[0],
                "customer_assets_remaining": c.execute(
                    "SELECT COUNT(*) FROM edit_assets WHERE account_ref=? AND generation=?",
                    (account_ref, generation),
                ).fetchone()[0],
                "private_context_remaining": c.execute(
                    "SELECT COUNT(*) FROM edit_skills WHERE account_ref=?",
                    (account_ref,),
                ).fetchone()[0],
            }

        clean, proof = await self.executor.run_cleanup_and_verify(
            account_ref=account_ref,
            generation=generation,
            remaining_counts=remaining,
        )
        now = self.clock()
        with self.store.tx() as c:
            acc = dict(c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone())
            new_ver = int(acc["version"]) + 1
            if clean and proof.get("evidence_digest"):
                c.execute(
                    "UPDATE edit_accounts SET state='VERIFIED_CLEAN', version=?, updated_at=? WHERE account_ref=?",
                    (new_ver, now, account_ref),
                )
                c.execute(
                    """UPDATE edit_cleanups
                       SET state='VERIFIED_CLEAN', proof_json=?, proof_digest=?,
                           version_at_verify=?, verified_at=?, updated_at=?
                       WHERE cleanup_id=?""",
                    (json.dumps(proof, sort_keys=True), proof["evidence_digest"], new_ver, int(now), now, cleanup_id),
                )
            else:
                reason = str(proof.get("error") or "cleanup_unverified")
                c.execute(
                    "UPDATE edit_accounts SET state='QUARANTINE', quarantine_reason=?, version=?, updated_at=? WHERE account_ref=?",
                    (reason, new_ver, now, account_ref),
                )
                c.execute(
                    """UPDATE edit_cleanups
                       SET state='QUARANTINE', proof_json=?, version_at_verify=?, updated_at=?
                       WHERE cleanup_id=?""",
                    (json.dumps(proof, sort_keys=True), new_ver, now, cleanup_id),
                )

    def get_cleanup_status(
        self,
        principal: AuthPrincipal,
        account_ref: str,
        cleanup_id: str,
        binding: BindingModel,
    ) -> dict[str, Any]:
        self._require_op("accounts.cleanup.verify")
        now = self.clock()
        with self.store.tx() as c:
            acc = self._load_scoped_account(c, principal, binding, expected_account_ref=account_ref, now=now)
            row = c.execute(
                "SELECT * FROM edit_cleanups WHERE cleanup_id=? AND account_ref=? AND generation=? AND tenant=?",
                (cleanup_id, account_ref, binding.generation, principal.tenant),
            ).fetchone()
            if row is None:
                raise EditV2Error(404, "NOT_FOUND", "Cleanup record not found.")
            proof = json.loads(row["proof_json"]) if row["proof_json"] else None
            return make_response_envelope(
                binding=binding.model_dump(),
                remote_id=cleanup_id,
                state=row["state"],
                data={
                    "state": row["state"],
                    "cleanup_id": cleanup_id,
                    "proof": proof,
                    "version": int(acc["version"]),
                },
            )

    def finalize_cleanup(
        self,
        principal: AuthPrincipal,
        account_ref: str,
        cleanup_id: str,
        env: RequestEnvelope,
    ) -> tuple[int, dict[str, Any]]:
        self._require_op("accounts.cleanup.verify")
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "cleanup.finalize requires scoped binding.")
        p = env.payload
        exp_ver = p.get("expected_version")
        proof_digest = p.get("proof_digest")
        if type(exp_ver) is not int or not isinstance(proof_digest, str):
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expected_version (int) and payload.proof_digest (str) are required.")
        now = self.clock()

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "accounts.cleanup.finalize", env)
            if replay is not None:
                return replay
            acc = self._load_scoped_account(c, principal, env.binding, expected_account_ref=account_ref, now=now)
            cln = c.execute(
                "SELECT * FROM edit_cleanups WHERE cleanup_id=? AND account_ref=? AND generation=? AND tenant=?",
                (cleanup_id, account_ref, env.binding.generation, principal.tenant),
            ).fetchone()
            if cln is None:
                raise EditV2Error(404, "NOT_FOUND", "Cleanup record not found.")
            if acc["state"] != "VERIFIED_CLEAN" or cln["state"] != "VERIFIED_CLEAN":
                raise EditV2Error(409, "REVIEW_REQUIRED", f"Cleanup is not VERIFIED_CLEAN (account={acc['state']}, cleanup={cln['state']}).")
            if acc["active_job_id"]:
                raise EditV2Error(409, "ACCOUNT_BUSY", "Active job prevents cleanup finalize.")
            if int(acc["version"]) != exp_ver:
                raise EditV2Error(409, "VERSION_CONFLICT", "Account version mismatch.")
            if cln["proof_digest"] != proof_digest:
                raise EditV2Error(409, "REVIEW_REQUIRED", "Cleanup proof_digest mismatch; possible forgery or drift.")

            prev_gen = int(acc["generation"])
            new_ver = int(acc["version"]) + 1
            # Permanent generation tombstone (survives reuse!)
            c.execute(
                """INSERT OR REPLACE INTO generation_tombstones
                   (account_ref, generation, lease_ref, customer_ref, tenant, revoked_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (account_ref, prev_gen, acc["lease_ref"], acc["customer_ref"] or "", principal.tenant, now),
            )
            c.execute(
                """UPDATE edit_accounts
                   SET state='FREE', version=?, lease_ref=NULL, customer_ref=NULL, tenant=NULL,
                       order_ref=NULL, grant_ref=NULL, grant_type=NULL, hold_until=NULL,
                       expires_at=NULL, grace_until=NULL, active_job_id=NULL,
                       quarantine_reason=NULL, updated_at=?
                   WHERE account_ref=? AND version=?""",
                (new_ver, now, account_ref, acc["version"]),
            )
            c.execute("UPDATE edit_cleanups SET state='FINALIZED', updated_at=? WHERE cleanup_id=?", (now, cleanup_id))

            binding_dict = env.binding.model_dump()
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=cleanup_id,
                state="FREE",
                data={
                    "version": new_ver,
                    "previous_generation": prev_gen,
                    "binding_revoked": True,
                },
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="accounts.cleanup.finalize",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=account_ref,
                customer_ref=acc["customer_ref"],
                order_ref=acc["order_ref"],
                grant_ref=cleanup_id,
                remote_id=cleanup_id,
                status_code=200,
                response=resp,
                now=now,
            )
            if self.on_account_claim:
                self.on_account_claim(account_ref, False)
            return 200, resp

    # ---------------------------------------------------------------- 9 & 10. Skills sync & readback
    async def sync_skills(self, principal: AuthPrincipal, account_ref: str, env: RequestEnvelope) -> tuple[int, dict[str, Any]]:
        self._require_op("skills.sync")
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "skills.sync requires scoped binding.")
        p = env.payload
        skill_rev = validate_opaque_ref(p.get("skill_revision"), "payload.skill_revision")
        pref_rev = validate_opaque_ref(p.get("preferences_revision"), "payload.preferences_revision")
        exp_remote = p.get("expected_remote_revision")
        if exp_remote is not None:
            validate_opaque_ref(exp_remote, "payload.expected_remote_revision")
        manifest = p.get("manifest")
        manifest_digest = p.get("manifest_digest")
        approved_context = p.get("approved_context") or {}
        skill_markdown = p.get("skill_markdown")
        raw_bundle_digest = p.get("bundle_digest")
        if not isinstance(manifest, dict) or not isinstance(manifest_digest, str) or not isinstance(approved_context, dict):
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.manifest, manifest_digest, and approved_context are required.")
        if skill_markdown is not None:
            if not isinstance(skill_markdown, str) or len(skill_markdown.encode("utf-8")) > MAX_SKILL_MARKDOWN_BYTES:
                raise EditV2Error(422, "INVALID_SCHEMA", "payload.skill_markdown must be UTF-8 <= 64 KB.")
            if any(tok in skill_markdown.lower() for tok in ("hatch_sess=", "bearer mev2_", "mfa_secret")):
                raise EditV2Error(422, "INVALID_SCHEMA", "payload.skill_markdown must not contain secrets or cookies.")
        bundle_digest: str | None = None
        if raw_bundle_digest is not None:
            if not isinstance(raw_bundle_digest, str):
                raise EditV2Error(422, "INVALID_SCHEMA", "payload.bundle_digest must be a 64-hex SHA-256 string.")
            bundle_digest = normalize_sha256(raw_bundle_digest)
        # Reject forbidden raw chats / unapproved memories / executable ZIP / secrets
        for bad_k in ("raw_chats", "unapproved_memories", "zip_bytes", "executable", "cookies", "password", "api_key"):
            if bad_k in p or bad_k in approved_context:
                raise EditV2Error(422, "UNSUPPORTED_FEATURE", f"Forbidden skill payload field '{bad_k}'.", details={"fields": [bad_k]})
        computed_digest = canonical_digest(manifest)
        if normalize_sha256(manifest_digest) != normalize_sha256(computed_digest):
            raise EditV2Error(422, "INVALID_SCHEMA", "manifest_digest does not match canonical UTF-8 JSON SHA-256 of manifest.")

        now = self.clock()
        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "skills.sync", env)
            if replay is not None:
                return replay
            acc = self._load_scoped_account(c, principal, env.binding, expected_account_ref=account_ref, now=now)
            if acc["state"] != "ACTIVE":
                raise EditV2Error(410 if acc["state"] == "EXPIRED_GRACE" else 409, "LEASE_EXPIRED" if acc["state"] == "EXPIRED_GRACE" else "ACCOUNT_BUSY", f"Skills sync requires ACTIVE account (state={acc['state']}).")
            existing = c.execute(
                "SELECT * FROM edit_skills WHERE account_ref=? AND generation=?",
                (account_ref, env.binding.generation),
            ).fetchone()
            current_rev = existing["skill_revision"] if existing is not None else None
            if exp_remote is not None and current_rev != exp_remote:
                raise EditV2Error(409, "SKILL_DRIFT", f"Remote skill_revision mismatch (expected={exp_remote}, actual={current_rev}).")

        sync_id = f"sync_{secrets.token_hex(8)}"
        applied = await self.executor.sync_skills(
            account_ref=account_ref,
            generation=env.binding.generation,
            sync_id=sync_id,
            skill_revision=skill_rev,
            preferences_revision=pref_rev,
            manifest_digest=computed_digest,
            manifest=manifest,
            approved_context=approved_context,
            skill_markdown=skill_markdown,
            bundle_digest=bundle_digest,
        )
        # Independent readback before declaring APPLIED (Received != Applied!)
        readback = await self.executor.readback_skills(account_ref=account_ref, generation=env.binding.generation)
        if not readback or readback.get("manifest_digest") != computed_digest or readback.get("skill_revision") != skill_rev:
            raise EditV2Error(409, "SKILL_DRIFT", "Independent skill readback did not match applied manifest.")

        with self.store.tx() as c:
            c.execute(
                """INSERT OR REPLACE INTO edit_skills
                   (account_ref, generation, lease_ref, tenant, sync_id, state, skill_revision, preferences_revision,
                    manifest_digest, manifest_json, approved_context_json, active_entries_json,
                    skill_markdown, bundle_digest, applied_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'APPLIED', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    account_ref, env.binding.generation, env.binding.lease_ref, principal.tenant, sync_id, skill_rev, pref_rev,
                    computed_digest, json.dumps(manifest, sort_keys=True), json.dumps(approved_context, sort_keys=True),
                    json.dumps(readback.get("active_entries") or []), skill_markdown, bundle_digest, applied["applied_at"], now,
                ),
            )
            binding_dict = env.binding.model_dump()
            eff_bundle = bundle_digest or normalize_sha256(computed_digest)
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=account_ref,
                state="APPLIED",
                data={
                    "state": "APPLIED",
                    "sync_id": sync_id,
                    "skill_revision": skill_rev,
                    "preferences_revision": pref_rev,
                    "manifest_digest": computed_digest,
                    "bundle_digest": eff_bundle,
                    "digest": f"sha256:{eff_bundle}",
                    "applied_at": int(applied["applied_at"]),
                },
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="skills.sync",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=account_ref,
                customer_ref=acc["customer_ref"],
                order_ref=acc["order_ref"],
                grant_ref=sync_id,
                remote_id=sync_id,
                status_code=200,
                response=resp,
                now=now,
            )
            return 200, resp

    async def readback_skills(self, principal: AuthPrincipal, account_ref: str, binding: BindingModel) -> dict[str, Any]:
        self._require_op("skills.readback")
        now = self.clock()
        with self.store.tx() as c:
            self._load_scoped_account(c, principal, binding, expected_account_ref=account_ref, now=now)
            stored = c.execute(
                "SELECT * FROM edit_skills WHERE account_ref=? AND generation=? AND tenant=?",
                (account_ref, binding.generation, principal.tenant),
            ).fetchone()
        remote = await self.executor.readback_skills(account_ref=account_ref, generation=binding.generation)
        if stored is None and remote is None:
            return make_response_envelope(
                binding=binding.model_dump(),
                state="EMPTY",
                data={
                    "state": "EMPTY",
                    "sync_id": None,
                    "skill_revision": None,
                    "preferences_revision": None,
                    "manifest_digest": None,
                    "applied_at": None,
                    "active_entries": [],
                },
            )
        if stored is None or remote is None or remote.get("manifest_digest") != stored["manifest_digest"] or remote.get("skill_revision") != stored["skill_revision"]:
            return make_response_envelope(
                binding=binding.model_dump(),
                remote_id=stored["sync_id"] if stored else None,
                state="DRIFT",
                data={
                    "state": "DRIFT",
                    "sync_id": remote.get("sync_id") if remote else (stored["sync_id"] if stored else None),
                    "skill_revision": remote.get("skill_revision") if remote else None,
                    "preferences_revision": remote.get("preferences_revision") if remote else None,
                    "manifest_digest": remote.get("manifest_digest") if remote else None,
                    "applied_at": remote.get("applied_at") if remote else None,
                    "active_entries": remote.get("active_entries", []) if remote else [],
                },
            )
        eff_bundle = stored["bundle_digest"] or normalize_sha256(stored["manifest_digest"])
        cfg = json.loads(stored["approved_context_json"]) if stored["approved_context_json"] else {}
        return make_response_envelope(
            binding=binding.model_dump(),
            remote_id=stored["sync_id"],
            state="APPLIED",
            data={
                "state": "APPLIED",
                "sync_id": stored["sync_id"],
                "skill_revision": stored["skill_revision"],
                "preferences_revision": stored["preferences_revision"],
                "manifest_digest": stored["manifest_digest"],
                "bundle_digest": eff_bundle,
                "digest": f"sha256:{eff_bundle}",
                "has_skill_markdown": bool(stored["skill_markdown"]),
                "config": cfg,
                "applied_at": int(stored["applied_at"]) if stored["applied_at"] else None,
                "active_entries": remote.get("active_entries") or [],
            },
        )

    # ---------------------------------------------------------------- 11. Projects, Assets, Multilayer Render
    def create_project(self, principal: AuthPrincipal, env: RequestEnvelope) -> tuple[int, dict[str, Any]]:
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "projects.create requires scoped binding.")
        p = env.payload
        project_ref = validate_opaque_ref(p.get("project_ref"), "payload.project_ref")
        title = str(p.get("title") or project_ref).strip()[:160]
        now = self.clock()

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "projects.create", env)
            if replay is not None:
                return replay
            acc = self._load_scoped_account(c, principal, env.binding, now=now)
            if acc["state"] != "ACTIVE":
                raise EditV2Error(410 if acc["state"] == "EXPIRED_GRACE" else 409, "LEASE_EXPIRED" if acc["state"] == "EXPIRED_GRACE" else "ACCOUNT_BUSY", f"Cannot create project in account state '{acc['state']}'.")

            project_id = f"proj_{secrets.token_hex(8)}"
            c.execute(
                """INSERT INTO edit_projects
                   (project_id, project_ref, account_ref, lease_ref, generation, tenant, title, revision, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                (project_id, project_ref, acc["account_ref"], acc["lease_ref"], int(acc["generation"]), principal.tenant, title, now, now),
            )
            binding_dict = env.binding.model_dump()
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=project_id,
                state="ACTIVE",
                data={"project_id": project_id, "project_ref": project_ref, "revision": 1},
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="projects.create",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=acc["account_ref"],
                customer_ref=acc["customer_ref"],
                order_ref=acc["order_ref"],
                grant_ref=project_ref,
                remote_id=project_id,
                status_code=201,
                response=resp,
                now=now,
            )
            return 201, resp

    def get_project(self, principal: AuthPrincipal, project_id: str, binding: BindingModel) -> dict[str, Any]:
        now = self.clock()
        with self.store.tx() as c:
            self._load_scoped_account(c, principal, binding, now=now)
            proj = c.execute(
                "SELECT * FROM edit_projects WHERE project_id=? AND account_ref=? AND generation=? AND tenant=?",
                (project_id, binding.account_ref, binding.generation, principal.tenant),
            ).fetchone()
            if proj is None:
                raise EditV2Error(404, "NOT_FOUND", "Project not found.")
            return make_response_envelope(
                binding=binding.model_dump(),
                remote_id=project_id,
                state="ACTIVE",
                data={
                    "project_id": proj["project_id"],
                    "project_ref": proj["project_ref"],
                    "title": proj["title"],
                    "revision": int(proj["revision"]),
                },
            )

    def upload_asset(
        self,
        principal: AuthPrincipal,
        project_id: str,
        env: RequestEnvelope,
        file_bytes: bytes,
    ) -> tuple[int, dict[str, Any]]:
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "assets.upload requires scoped binding.")
        p = env.payload
        asset_ref = validate_opaque_ref(p.get("asset_ref"), "payload.asset_ref")
        kind = str(p.get("kind") or "").lower()
        if kind not in ALLOWED_ASSET_KINDS:
            raise EditV2Error(422, "INVALID_ASSET", f"Unsupported asset kind '{kind}'.")
        filename = str(p.get("filename") or f"{asset_ref}.bin").strip()[:160]
        if "/" in filename or "\\" in filename or ".." in filename:
            raise EditV2Error(422, "INVALID_ASSET", "Invalid filename.")
        declared_bytes = p.get("bytes")
        declared_sha = p.get("sha256")
        max_for_kind = MAX_SKILL_PACK_BYTES if kind == "skill_pack" else (MAX_SRT_BYTES if kind in ("srt", "subtitle") else MAX_FILE_BYTES)
        if type(declared_bytes) is not int or declared_bytes <= 0 or declared_bytes > max_for_kind:
            raise EditV2Error(422, "INVALID_ASSET", f"Asset size must be in 1..{max_for_kind} bytes for kind '{kind}'.")
        if not isinstance(declared_sha, str):
            raise EditV2Error(422, "INVALID_ASSET", "payload.sha256 is required.")
        expected_sha = normalize_sha256(declared_sha)

        if len(file_bytes) != declared_bytes:
            raise EditV2Error(422, "INVALID_ASSET", f"Uploaded bytes ({len(file_bytes)}) do not match declared bytes ({declared_bytes}).")
        actual_sha = hashlib.sha256(file_bytes).hexdigest()
        if actual_sha != expected_sha:
            raise EditV2Error(422, "INVALID_ASSET", "Uploaded file SHA-256 mismatch.")
        sniffed_mime = _sniff_mime(file_bytes, kind)
        if sniffed_mime not in _KIND_MIMES[kind]:
            raise EditV2Error(422, "INVALID_ASSET", f"Sniffed MIME '{sniffed_mime}' does not match kind '{kind}'.")
        if kind == "skill_pack":
            validate_skill_pack_zip(file_bytes)

        now = self.clock()
        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "assets.upload", env)
            if replay is not None:
                return replay
            acc = self._load_scoped_account(c, principal, env.binding, now=now)
            if acc["state"] != "ACTIVE":
                raise EditV2Error(410 if acc["state"] == "EXPIRED_GRACE" else 409, "LEASE_EXPIRED" if acc["state"] == "EXPIRED_GRACE" else "ACCOUNT_BUSY", f"Cannot upload asset in account state '{acc['state']}'.")
            proj = c.execute(
                "SELECT * FROM edit_projects WHERE project_id=? AND account_ref=? AND generation=? AND tenant=?",
                (project_id, acc["account_ref"], int(acc["generation"]), principal.tenant),
            ).fetchone()
            if proj is None:
                raise EditV2Error(404, "NOT_FOUND", "Project not found.")
            used_bytes = c.execute(
                "SELECT COALESCE(SUM(bytes), 0) FROM edit_assets WHERE account_ref=? AND generation=?",
                (acc["account_ref"], int(acc["generation"])),
            ).fetchone()[0]
            if int(used_bytes) + len(file_bytes) > STORAGE_LIMIT_BYTES:
                raise EditV2Error(422, "INVALID_ASSET", "Account storage limit exceeded.")

            asset_id = f"ast_{secrets.token_hex(8)}"
            acc_dir = self.blobs_dir / f"{acc['account_ref']}_g{acc['generation']}"
            acc_dir.mkdir(parents=True, exist_ok=True)
            ext = Path(filename).suffix or ".bin"
            dest = acc_dir / f"{asset_id}{ext}"
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            tmp.write_bytes(file_bytes)
            tmp.replace(dest)

            expires_at = int(now + STORAGE_TTL_SECONDS)
            c.execute(
                """INSERT INTO edit_assets
                   (asset_id, asset_ref, project_id, account_ref, generation, tenant, kind,
                    filename, mime_type, bytes, sha256, storage_path, expires_at, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    asset_id, asset_ref, project_id, acc["account_ref"], int(acc["generation"]),
                    principal.tenant, kind, filename, sniffed_mime, len(file_bytes), actual_sha,
                    str(dest), expires_at, now,
                ),
            )
            binding_dict = env.binding.model_dump()
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=asset_id,
                state="ACTIVE",
                data={
                    "asset_id": asset_id,
                    "asset_ref": asset_ref,
                    "project_id": project_id,
                    "kind": kind,
                    "mime_type": sniffed_mime,
                    "expires_at": expires_at,
                    "bytes": len(file_bytes),
                    "sha256": actual_sha,
                },
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="assets.upload",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=acc["account_ref"],
                customer_ref=acc["customer_ref"],
                order_ref=acc["order_ref"],
                grant_ref=asset_ref,
                remote_id=asset_id,
                status_code=201,
                response=resp,
                now=now,
            )
            return 201, resp

    async def submit_job(self, principal: AuthPrincipal, env: RequestEnvelope, *, request_id: str = "") -> tuple[int, dict[str, Any]]:
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "jobs.submit requires scoped binding.")
        p = env.payload
        edit_mode = str(p.get("edit_mode") or "multilayer").strip().lower()
        if edit_mode not in ("multilayer", "skill_agent"):
            raise EditV2Error(422, "UNSUPPORTED_FEATURE", f"Unsupported edit_mode '{edit_mode}'.", details={"fields": ["payload.edit_mode"]})

        cap = await self.executor.async_capabilities()
        ops = cap.get("operations") or {}
        if edit_mode == "skill_agent":
            if not ops.get("agent.skill_edit", False):
                raise EditV2Error(422, "UNSUPPORTED_FEATURE", "Operation 'agent.skill_edit' is not enabled/ready.", details={"fields": ["agent.skill_edit"]})
        elif not ops.get("render.multilayer", False):
            raise EditV2Error(422, "UNSUPPORTED_FEATURE", "Operation 'render.multilayer' is not supported/enabled.", details={"fields": ["render.multilayer"]})

        project_id = validate_opaque_ref(p.get("project_id"), "payload.project_id")
        base_rev = p.get("base_revision")
        if type(base_rev) is not int or base_rev < 1:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.base_revision must be an integer >= 1.")
        timeline = p.get("timeline")
        output = p.get("output")
        skill_rev = p.get("skill_revision")
        skill_digest = p.get("skill_digest")
        turn_index = int(p.get("turn_index") or 1)
        instruction = ""
        skill_bundle: dict[str, Any] | None = None
        srt_asset_id = p.get("srt_asset_id")
        logo_asset_id = p.get("logo_asset_id")
        if edit_mode == "skill_agent":
            if type(p.get("turn_index", 1)) is not int or turn_index < 1:
                raise EditV2Error(422, "INVALID_SCHEMA", "payload.turn_index must be an integer >= 1.")
            try:
                instruction = validate_skill_agent_instruction(p.get("instruction"))
                validate_skill_agent_timeline(timeline)
            except EditV2Error as exc:
                if exc.code == "GENERATIVE_TOOL_BLOCKED":
                    self.store.record_security_audit(
                        event="GENERATIVE_TOOL_BLOCKED",
                        detail="pre_admission_instruction_blocked",
                        request_id=request_id,
                        project_id=project_id,
                        account_ref=env.binding.account_ref,
                        lease_ref=env.binding.lease_ref,
                        generation=env.binding.generation,
                        now=self.clock(),
                    )
                raise
            sb = p.get("skill_bundle")
            if not isinstance(sb, dict) or not sb.get("skill_pack_asset_id"):
                raise EditV2Error(422, "INVALID_SCHEMA", "payload.skill_bundle with skill_pack_asset_id is required for skill_agent.")
            skill_bundle = dict(sb)

        now = self.clock()
        supported_features = set(cap.get("features") or [])

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "jobs.submit", env)
            if replay is not None:
                return replay
            acc = self._load_scoped_account(c, principal, env.binding, now=now)
            if acc["state"] == "EXPIRED_GRACE":
                raise EditV2Error(410, "LEASE_EXPIRED", "Account lease expired; new jobs are blocked during grace.")
            if acc["state"] != "ACTIVE":
                raise EditV2Error(409, "ACCOUNT_BUSY", f"New jobs are blocked in account state '{acc['state']}'.")
            if acc["active_job_id"]:
                if edit_mode == "skill_agent":
                    raise EditV2Error(409, "ACCOUNT_BUSY", "Account already has an active job.", details={"active_job_id": acc["active_job_id"]})
                raise EditV2Error(429, "JOB_LIMIT", "Account already has an active or uncertain job.")
            proj = c.execute(
                "SELECT * FROM edit_projects WHERE project_id=? AND account_ref=? AND generation=? AND tenant=?",
                (project_id, acc["account_ref"], int(acc["generation"]), principal.tenant),
            ).fetchone()
            if proj is None:
                raise EditV2Error(404, "NOT_FOUND", "Project not found.")
            if int(proj["revision"]) != base_rev:
                raise EditV2Error(409, "VERSION_CONFLICT", "Project base_revision mismatch.")

            # Optional Skill proof verification
            if skill_rev or skill_digest:
                sk = c.execute(
                    "SELECT * FROM edit_skills WHERE account_ref=? AND generation=? AND tenant=?",
                    (acc["account_ref"], int(acc["generation"]), principal.tenant),
                ).fetchone()
                if sk is None or (skill_rev and sk["skill_revision"] != skill_rev) or (skill_digest and sk["manifest_digest"] != skill_digest):
                    raise EditV2Error(409, "SKILL_DRIFT", "Requested skill_revision/skill_digest does not match applied account skills.")

            asset_rows = c.execute(
                "SELECT * FROM edit_assets WHERE project_id=? AND account_ref=? AND generation=? AND tenant=? AND expires_at > ?",
                (project_id, acc["account_ref"], int(acc["generation"]), principal.tenant, now),
            ).fetchall()
            owned_assets = {
                r["asset_id"]: {
                    "kind": r["kind"],
                    "path": Path(r["storage_path"]),
                    "mime_type": r["mime_type"],
                    "sha256": r["sha256"],
                }
                for r in asset_rows
            }
            if edit_mode == "skill_agent":
                assert skill_bundle is not None
                for req_aid, label in (
                    (skill_bundle.get("skill_pack_asset_id"), "skill_bundle.skill_pack_asset_id"),
                    (srt_asset_id, "srt_asset_id"),
                    (logo_asset_id, "logo_asset_id"),
                ):
                    if req_aid is not None and str(req_aid) not in owned_assets:
                        raise EditV2Error(422, "INVALID_ASSET", f"Referenced {label} '{req_aid}' not found or expired in scoped project.")
            validate_multilayer_timeline(timeline, output, owned_assets, supported_features=supported_features)

            earlier: list[dict[str, Any]] = []
            if edit_mode == "skill_agent":
                # Only the files of this request go to Muse, not everything the project ever held.
                used = {str(item["asset_id"]) for lane in (timeline.get("tracks") or {}).values() for item in lane if item.get("asset_id")}
                used |= {str(a) for a in (skill_bundle["skill_pack_asset_id"], srt_asset_id, logo_asset_id) if a}
                owned_assets = {aid: info for aid, info in owned_assets.items() if aid in used}
                earlier = [
                    json.loads(r["result_json"]) for r in c.execute(
                        """SELECT result_json FROM edit_jobs WHERE project_id=? AND account_ref=? AND generation=?
                           AND state='succeeded' AND result_json IS NOT NULL ORDER BY created_at DESC, rowid DESC""",
                        (project_id, acc["account_ref"], int(acc["generation"])),
                    ).fetchall()
                ]
            known_results = [str(r["sha256"]).lower() for r in earlier]
            previous_result = next(
                ({"path": r["_path"], "sha256": str(r["sha256"]).lower()} for r in earlier[:1] if os.path.isfile(r["_path"])), None)  # noqa: ASYNC240

            job_id = f"job_{secrets.token_hex(8)}"
            tl_digest = canonical_digest(timeline)
            remote_thread_url = proj["remote_thread_url"]
            acc_cookies = json.loads(acc["cookies_json"] or "{}")
            c.execute(
                """INSERT INTO edit_jobs
                   (job_id, project_id, account_ref, lease_ref, generation, tenant, base_revision,
                    edit_mode, turn_index, instruction, skill_bundle_json, srt_asset_id, logo_asset_id,
                    state, stage, progress, sequence, timeline_json, timeline_digest, output_json,
                    skill_revision, skill_digest, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'accepted', 'queued', 0, 1, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    job_id, project_id, acc["account_ref"], acc["lease_ref"], int(acc["generation"]),
                    principal.tenant, base_rev, edit_mode, turn_index, instruction or None,
                    json.dumps(skill_bundle, ensure_ascii=False) if skill_bundle else None,
                    srt_asset_id, logo_asset_id,
                    json.dumps(timeline, ensure_ascii=False), tl_digest,
                    json.dumps(output, ensure_ascii=False), skill_rev, skill_digest, now, now,
                ),
            )
            c.execute(
                "UPDATE edit_accounts SET active_job_id=?, updated_at=? WHERE account_ref=?",
                (job_id, now, acc["account_ref"]),
            )
            binding_dict = env.binding.model_dump()
            resp_data: dict[str, Any] = {
                "job_id": job_id,
                "project_id": project_id,
                "execution_account_ref": acc["account_ref"],
                "generation": int(acc["generation"]),
                "timeline_digest": tl_digest,
                "edit_mode": edit_mode,
                "turn_index": turn_index,
                "state": "accepted",
                "stage": "queued",
                "progress": 0,
                "sequence": 1,
            }
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=job_id,
                state="accepted",
                data=resp_data,
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="jobs.submit",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=acc["account_ref"],
                customer_ref=acc["customer_ref"],
                order_ref=acc["order_ref"],
                grant_ref=project_id,
                remote_id=job_id,
                status_code=202,
                response=resp,
                now=now,
            )

        task = asyncio.create_task(
            self._run_render_job(
                job_id=job_id,
                project_id=project_id,
                account_ref=acc["account_ref"],
                lease_ref=acc["lease_ref"],
                generation=int(acc["generation"]),
                timeline=timeline,
                output=output,
                asset_map=owned_assets,
                edit_mode=edit_mode,
                turn_index=turn_index,
                instruction=instruction,
                skill_bundle=skill_bundle,
                srt_asset_id=srt_asset_id,
                logo_asset_id=logo_asset_id,
                previous_result=previous_result,
                known_results=known_results,
                remote_thread_url=remote_thread_url,
                account_cookies=acc_cookies,
                proxy_id=str(acc["proxy_id"] or ""),
                request_id=request_id,
            ),
        )
        self._tasks[job_id] = task
        return 202, resp

    async def _run_render_job(
        self,
        *,
        job_id: str,
        project_id: str,
        account_ref: str,
        lease_ref: str,
        generation: int,
        timeline: dict[str, Any],
        output: dict[str, Any],
        asset_map: dict[str, dict[str, Any]],
        edit_mode: str = "multilayer",
        turn_index: int = 1,
        instruction: str = "",
        skill_bundle: dict[str, Any] | None = None,
        srt_asset_id: str | None = None,
        logo_asset_id: str | None = None,
        previous_result: dict[str, Any] | None = None,
        known_results: list[str] | None = None,
        remote_thread_url: str | None = None,
        account_cookies: dict[str, str] | None = None,
        proxy_id: str = "",
        request_id: str = "",
    ) -> None:
        with self.store.read() as c:
            acc_info = c.execute("SELECT label FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
        acc_label = str((acc_info["label"] if acc_info else "") or account_ref)
        if self.events is not None:
            self.events.start_job(
                job_id,
                kind="video",
                model="muse-edit-v2",
                prompt=f"[Turn {turn_index}] {(instruction or edit_mode)[:110]}",
                key_name="muse-edit",
                account_id=account_ref,
                account_label=acc_label,
            )

        def on_progress(stage: str, pct: int) -> None:
            now = self.clock()
            with self.store.tx() as c:
                row = c.execute("SELECT state, stage, progress FROM edit_jobs WHERE job_id=?", (job_id,)).fetchone()
                if row is None or row["state"] in ("succeeded", "failed", "cancelled"):
                    return
                new_state = "cancel_requested" if row["state"] == "cancel_requested" else "running"
                new_pct = max(int(row["progress"]), min(99, int(pct)))
                if (new_state, stage, new_pct) == (row["state"], row["stage"], row["progress"]):
                    return  # the page is looked at four times a second
                c.execute(
                    "UPDATE edit_jobs SET state=?, stage=?, progress=?, sequence=sequence+1, updated_at=? WHERE job_id=?",
                    (new_state, stage, new_pct, now, job_id),
                )
            if self.events is not None:
                self.events.update_job(
                    job_id,
                    stage=stage,
                    progress=new_pct,
                    account_id=account_ref,
                    account_label=acc_label,
                )

        def on_thread_url(url: str) -> None:
            with self.store.tx() as c:
                c.execute(
                    "UPDATE edit_projects SET remote_thread_url=?, updated_at=? WHERE project_id=?",
                    (url, self.clock(), project_id),
                )

        def on_audit(event: str, detail: str) -> None:
            self.store.record_security_audit(
                event=event,
                detail=detail,
                request_id=request_id,
                job_id=job_id,
                project_id=project_id,
                account_ref=account_ref,
                lease_ref=lease_ref,
                generation=generation,
                now=self.clock(),
            )

        def assert_active() -> None:
            with self.store.read() as c:
                acc = c.execute("SELECT generation, lease_ref, state FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
                if acc is None or acc["lease_ref"] != lease_ref or int(acc["generation"]) != generation:
                    raise EditV2Error(410, "GENERATION_REVOKED", "Account binding revoked during render.")
                job = c.execute("SELECT cancel_requested FROM edit_jobs WHERE job_id=?", (job_id,)).fetchone()
                if job and int(job["cancel_requested"]):
                    raise asyncio.CancelledError("cancelled")

        work_dir = self.work_dir / job_id
        out_path = self.results_dir / f"{account_ref}_g{generation}" / f"{job_id}.mp4"
        try:
            proxy_url = None
            if edit_mode == "skill_agent":
                try:
                    proxy_url = await asyncio.to_thread(account_proxy_url, self.data_dir, account_ref, proxy_id) or None
                except UpstreamProxyError as exc:
                    raise EditV2Error(502, "MUSE_PROXY_FAILED", str(exc)) from None
                if account_cookies:
                    account_cookies = (await account_session.renew(
                        self.store, self.data_dir, account_ref, proxy_url, wake=True)).cookies
            spec = RenderJobSpec(
                job_id=job_id,
                project_id=project_id,
                account_ref=account_ref,
                lease_ref=lease_ref,
                generation=generation,
                timeline=timeline,
                output=output,
                asset_map=asset_map,
                work_dir=work_dir,
                output_path=out_path,
                on_progress=on_progress,
                assert_active=assert_active,
                edit_mode=edit_mode,
                turn_index=turn_index,
                instruction=instruction,
                skill_bundle=skill_bundle,
                srt_asset_id=srt_asset_id,
                logo_asset_id=logo_asset_id,
                previous_result=previous_result,
                known_results=known_results or [],
                remote_thread_url=remote_thread_url,
                account_cookies=account_cookies or {},
                account_proxy_url=proxy_url,
                on_thread_url=on_thread_url,
                on_audit=on_audit,
            )
            if edit_mode == "skill_agent":
                verified = await self.executor.render_skill_agent(spec)
            else:
                verified = await self.executor.render_multilayer(spec)
            now = self.clock()
            result_meta = {
                "asset_id": verified.asset_id,
                "bytes": verified.bytes,
                "sha256": verified.sha256.lower(),
                "mime_type": verified.mime_type,
                "duration_sec": round(verified.duration_ms / 1000.0, 3),
                "duration_ms": verified.duration_ms,
                "width": verified.width,
                "height": verified.height,
                "video_codec": verified.video_codec,
                "audio_codec": verified.audio_codec,
                "expires_at": int(now + STORAGE_TTL_SECONDS),
                "_path": str(verified.path),
            }
            done_stage = "succeeded" if edit_mode == "skill_agent" else "finalized"
            with self.store.tx() as c:
                c.execute(
                    """UPDATE edit_jobs
                       SET state='succeeded', stage=?, progress=100, sequence=sequence+1,
                           result_json=?, updated_at=?
                       WHERE job_id=? AND state NOT IN ('succeeded','failed','cancelled')""",
                    (done_stage, json.dumps(result_meta), now, job_id),
                )
                self._clear_active_job_tx(c, account_ref, job_id, now)
            if self.events is not None:
                self.events.finish_job(job_id, status="succeeded")
            if self.on_job_finish is not None:
                with contextlib.suppress(Exception):
                    await self.on_job_finish(job_id, "succeeded", now, None, account_ref)
        except asyncio.CancelledError:
            now = self.clock()
            with self.store.tx() as c:
                c.execute(
                    """UPDATE edit_jobs
                       SET state='cancelled', stage='cancelled', sequence=sequence+1, updated_at=?
                       WHERE job_id=? AND state NOT IN ('succeeded','failed','cancelled')""",
                    (now, job_id),
                )
                self._clear_active_job_tx(c, account_ref, job_id, now)
            if self.events is not None:
                self.events.finish_job(job_id, status="cancelled", error="cancelled")
            if self.on_job_finish is not None:
                with contextlib.suppress(Exception):
                    await self.on_job_finish(job_id, "cancelled", now, "cancelled", account_ref)
        except Exception as exc:
            now = self.clock()
            with self.store.read() as c:
                at = c.execute("SELECT stage FROM edit_jobs WHERE job_id=?", (job_id,)).fetchone()
            # A timeout has no text of its own; say at least where it happened.
            log.warning("edit job %s failed at %s: %s: %s", job_id, at and at["stage"], type(exc).__name__, str(exc)[:300])
            err = {
                "code": getattr(exc, "code", "EXECUTOR_UNAVAILABLE"),
                "message": str(exc)[:300] or f"{type(exc).__name__} at {at and at['stage']}",
                "retryable": bool(getattr(exc, "retryable", False)),
            }
            with self.store.tx() as c:
                c.execute(
                    """UPDATE edit_jobs
                       SET state='failed', stage='failed', sequence=sequence+1, error_json=?, updated_at=?
                       WHERE job_id=? AND state NOT IN ('succeeded','failed','cancelled')""",
                    (json.dumps(err), now, job_id),
                )
                self._clear_active_job_tx(c, account_ref, job_id, now)
            if self.events is not None:
                self.events.finish_job(job_id, status="failed", error=err["message"])
            if self.on_job_finish is not None:
                with contextlib.suppress(Exception):
                    await self.on_job_finish(job_id, "failed", now, err["message"], account_ref)
        finally:
            self._tasks.pop(job_id, None)
            shutil.rmtree(work_dir, ignore_errors=True)

    def _clear_active_job_tx(self, c: sqlite3.Connection, account_ref: str, job_id: str, now: float) -> None:
        acc = c.execute("SELECT state, active_job_id FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
        if acc is None or acc["active_job_id"] != job_id:
            return
        if acc["state"] == "SUSPENDING":
            c.execute(
                "UPDATE edit_accounts SET active_job_id=NULL, state='SUSPENDED', version=version+1, updated_at=? WHERE account_ref=?",
                (now, account_ref),
            )
        else:
            c.execute(
                "UPDATE edit_accounts SET active_job_id=NULL, updated_at=? WHERE account_ref=?",
                (now, account_ref),
            )

    # ---------------------------------------------------------------- 12. Progress
    def get_job_progress(self, principal: AuthPrincipal, job_id: str, binding: BindingModel) -> dict[str, Any]:
        self._require_op("jobs.progress")
        now = self.clock()
        with self.store.tx() as c:
            self._load_scoped_account(c, principal, binding, now=now)
            job = c.execute(
                "SELECT * FROM edit_jobs WHERE job_id=? AND account_ref=? AND generation=? AND tenant=?",
                (job_id, binding.account_ref, binding.generation, principal.tenant),
            ).fetchone()
            if job is None:
                raise EditV2Error(404, "NOT_FOUND", "Job not found.")
            data: dict[str, Any] = {
                "job_id": job["job_id"],
                "project_id": job["project_id"],
                "edit_mode": job["edit_mode"] or "multilayer",
                "turn_index": int(job["turn_index"] or 1),
                "state": job["state"],
                "stage": job["stage"],
                "progress": int(job["progress"]),
                "sequence": int(job["sequence"]),
                "updated_at": int(job["updated_at"]),
            }
            top_err = None
            if job["result_json"]:
                res = json.loads(job["result_json"])
                data["result"] = {k: v for k, v in res.items() if not k.startswith("_")}
            if job["error_json"]:
                top_err = json.loads(job["error_json"])
                data["error"] = top_err
            return make_response_envelope(
                binding=binding.model_dump(),
                remote_id=job_id,
                state=job["state"],
                data=data,
                error=top_err,
            )

    # ---------------------------------------------------------------- 13. Cancel
    async def cancel_job(self, principal: AuthPrincipal, job_id: str, env: RequestEnvelope) -> tuple[int, dict[str, Any]]:
        self._require_op("jobs.cancel")
        if env.binding is None:
            raise EditV2Error(422, "INVALID_SCHEMA", "jobs.cancel requires scoped binding.")
        p = env.payload
        project_id = validate_opaque_ref(p.get("project_id"), "payload.project_id")
        cancel_ref = validate_opaque_ref(p.get("cancel_ref"), "payload.cancel_ref")
        exp_seq = p.get("expected_sequence")
        if exp_seq is not None and type(exp_seq) is not int:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.expected_sequence must be an integer.")
        now = self.clock()

        with self.store.tx() as c:
            digest, replay = self._check_idempotency(c, principal, "jobs.cancel", env)
            if replay is not None:
                return replay
            acc = self._load_scoped_account(c, principal, env.binding, now=now)
            job = c.execute(
                "SELECT * FROM edit_jobs WHERE job_id=? AND project_id=? AND account_ref=? AND generation=? AND tenant=?",
                (job_id, project_id, acc["account_ref"], int(acc["generation"]), principal.tenant),
            ).fetchone()
            if job is None:
                raise EditV2Error(404, "NOT_FOUND", "Job not found.")
            if job["state"] == "succeeded":
                raise EditV2Error(409, "VERSION_CONFLICT", "Job already succeeded; result is retained and cannot be cancelled.")
            if job["state"] in ("failed", "cancelled"):
                raise EditV2Error(409, "VERSION_CONFLICT", f"Job is already terminal (state={job['state']}).")
            if exp_seq is not None and int(job["sequence"]) != exp_seq:
                raise EditV2Error(409, "VERSION_CONFLICT", f"Job sequence mismatch (expected={exp_seq}, actual={job['sequence']}).")

            new_seq = int(job["sequence"]) + 1
            c.execute(
                "UPDATE edit_jobs SET state='cancel_requested', cancel_requested=1, sequence=?, updated_at=? WHERE job_id=?",
                (new_seq, now, job_id),
            )
            binding_dict = env.binding.model_dump()
            resp = make_response_envelope(
                binding=binding_dict,
                idempotency_key=env.idempotency_key,
                remote_id=job_id,
                state="cancel_requested",
                data={"job_id": job_id, "state": "cancel_requested", "sequence": new_seq, "cancel_ref": cancel_ref},
            )
            self.store.save_receipt(
                c,
                tenant=principal.tenant,
                operation="jobs.cancel",
                idempotency_key=env.idempotency_key,
                request_digest=digest,
                payload_digest=self._dual_digests(env)[0],
                envelope_digest=self._dual_digests(env)[1],
                binding=binding_dict,
                account_ref=acc["account_ref"],
                customer_ref=acc["customer_ref"],
                order_ref=acc["order_ref"],
                grant_ref=cancel_ref,
                remote_id=job_id,
                status_code=202,
                response=resp,
                now=now,
            )

        if not await self.executor.cancel_job(job_id) and (task := self._tasks.get(job_id)):
            task.cancel()
        return 202, resp

    # ---------------------------------------------------------------- 14. Result
    def resolve_job_result(
        self,
        principal: AuthPrincipal,
        job_id: str,
        asset_id: str,
        binding: BindingModel,
    ) -> dict[str, Any]:
        self._require_op("jobs.result")
        now = self.clock()
        with self.store.tx() as c:
            acc = self._load_scoped_account(c, principal, binding, now=now)
            if acc["state"] in ("CLEANUP_PENDING", "CLEANING", "VERIFIED_CLEAN", "QUARANTINE"):
                raise EditV2Error(410, "GENERATION_REVOKED", "Account binding is revoked; result access denied.")
            if acc["state"] == "EXPIRED_GRACE" and acc["grace_until"] and now > float(acc["grace_until"]):
                raise EditV2Error(410, "GRACE_ENDED", "Grace period ended; result access denied.")
            job = c.execute(
                "SELECT * FROM edit_jobs WHERE job_id=? AND account_ref=? AND generation=? AND tenant=?",
                (job_id, binding.account_ref, binding.generation, principal.tenant),
            ).fetchone()
            if job is None:
                raise EditV2Error(404, "NOT_FOUND", "Result not found.")
            if job["state"] != "succeeded" or not job["result_json"]:
                raise EditV2Error(409, "VERSION_CONFLICT", f"Job result is not available (state={job['state']}).")
            res = json.loads(job["result_json"])
            if res.get("asset_id") != asset_id:
                raise EditV2Error(404, "NOT_FOUND", "Result asset_id not found.")
            if res.get("expires_at") and now >= float(res["expires_at"]):
                raise EditV2Error(404, "RESULT_EXPIRED", "Result artifact has expired.")
            path = Path(res["_path"])
            if not path.is_file():
                raise EditV2Error(404, "RESULT_EXPIRED", "Result file is no longer present.")
            return {**res, "path": path}

    # ---------------------------------------------------------------- 15. Lookup / Reconcile lost ACK
    def lookup_receipt(self, principal: AuthPrincipal, env: RequestEnvelope) -> tuple[int, dict[str, Any]]:
        self._require_op("operations.reconcile")
        p = env.payload
        operation = str(p.get("operation") or "").strip()
        orig_key = validate_opaque_ref(p.get("original_idempotency_key"), "payload.original_idempotency_key")
        req_digest = p.get("request_digest")
        if not operation:
            raise EditV2Error(422, "INVALID_SCHEMA", "payload.operation is required.")

        with self.store.read() as c:
            rec = self.store.get_receipt(c, principal.tenant, operation, orig_key)
            if rec is None:
                raise EditV2Error(404, "NOT_FOUND_UNPROVEN", "Original receipt not found; absence is not proof of non-execution.")
            if req_digest:
                known_digests = {d for d in (rec["request_digest"], rec.get("payload_digest"), rec.get("envelope_digest")) if d}
                if req_digest not in known_digests:
                    raise EditV2Error(409, "IDEMPOTENCY_CONFLICT", "Original receipt request_digest mismatch.")
            if env.binding is not None:
                stored_b = json.loads(rec["binding_json"]) if rec["binding_json"] else None
                if stored_b and stored_b.get("account_ref") != env.binding.account_ref:
                    raise EditV2Error(409, "REVIEW_REQUIRED", "Lookup binding does not match original receipt binding.")
            else:
                # Unbound lookup (grant/reserve): verify customer_ref/grant_ref/order_ref if supplied
                if p.get("customer_ref") and rec["customer_ref"] != p.get("customer_ref"):
                    raise EditV2Error(409, "REVIEW_REQUIRED", "Lookup customer_ref mismatch.")
                if p.get("grant_ref") and rec["grant_ref"] != p.get("grant_ref"):
                    raise EditV2Error(409, "REVIEW_REQUIRED", "Lookup grant_ref mismatch.")
                if p.get("order_ref") and rec["order_ref"] != p.get("order_ref"):
                    raise EditV2Error(409, "REVIEW_REQUIRED", "Lookup order_ref mismatch.")

            orig_resp = json.loads(rec["response_json"])
            orig_resp["lookup_correlation"] = {
                "lookup_idempotency_key": env.idempotency_key,
                "original_status_code": int(rec["status_code"]),
                "operation": operation,
            }
            return 200, orig_resp
