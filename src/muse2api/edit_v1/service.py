"""ME-1.0 Dedicated Edit V1 service layer.

Coordinates SQLite WAL persistence (``EditV1Store``), private per-customer blob
storage (2 GB cap with within-customer dedup), generation-checked execution
(``EditExecutor``), and local Vietnamese ASR capability reporting.
"""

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
import tempfile
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .asr import LocalVietnameseASRWorker, probe_asr_capability
from .executor import (
    EDIT_STREAM_MAX_BYTES,
    EditExecutionError,
    EditExecutionResult,
    EditExecutor,
    EditJobContext,
    MockEditExecutor,
    validate_operations,
)
from .models import (
    ACTIVE_JOB_STATES,
    ALLOWED_ASSET_KINDS,
    ALLOWED_OPERATIONS,
    CONTRACT_VERSION,
    DEFAULT_HOLD_SECONDS,
    DEFAULT_STORAGE_TTL_SECONDS,
    EXPORT_HEIGHTS,
    GRACE_DAYS,
    GRACE_SECONDS,
    PREVIEW_HEIGHTS,
    STORAGE_LIMIT_BYTES,
    TEMP_FILE_LIMIT_BYTES,
    BindingRef,
    BindPayload,
    CancelPayload,
    ContextSyncPayload,
    EditErrorCode,
    EditOperation,
    EditV1Error,
    EnvelopeRequest,
    HealthState,
    JobState,
    JobSubmitPayload,
    LeaseStatus,
    LifecycleState,
    LookupPayload,
    ManualGrantPayload,
    ProjectCreatePayload,
    RenewPayload,
    ReservePayload,
    SuspendOrReleasePayload,
    canonical_digest,
    check_pre_execution_guards,
    make_support_code,
    validate_basic_operations,
)
from .store import EditV1Store

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResultStreamInfo:
    path: Path
    mime: str
    size_bytes: int
    sha256: str
    filename: str


def _customer_dir_name(customer_ref: str) -> str:
    return hashlib.sha256(customer_ref.encode("utf-8")).hexdigest()[:24]


def _envelope(
    *,
    binding: BindingRef | dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    state: str | None = None,
    remote_id: str | None = None,
    data: dict[str, Any] | None = None,
    error: dict[str, Any] | None = None,
    support_code: str | None = None,
) -> dict[str, Any]:
    b = binding.model_dump() if isinstance(binding, BindingRef) else binding
    return {
        "contract_version": CONTRACT_VERSION,
        "binding": b,
        "idempotency_key": idempotency_key,
        "state": state,
        "remote_id": remote_id,
        "data": data,
        "error": error,
        "support_code": support_code or make_support_code(),
    }


def _binding_from_lease(lease: dict[str, Any]) -> dict[str, Any]:
    return {
        "account_ref": lease["account_ref"],
        "lease_ref": lease["lease_ref"],
        "generation": int(lease["generation"]),
    }


class EditV1Service:
    """Core service implementing all ME-1.0 endpoints and invariants."""

    def __init__(
        self,
        data_dir: Path,
        *,
        executor: EditExecutor | None = None,
        asr_worker: LocalVietnameseASRWorker | None = None,
        storage_limit_bytes: int = STORAGE_LIMIT_BYTES,
        storage_ttl_seconds: int = DEFAULT_STORAGE_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
        account_resolver: Callable[[str], Any] | None = None,
        admin_test_only: bool = True,
        public_customer_enabled: bool = False,
        dedicated_driver: Any | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.blobs_dir = self.data_dir / "edit_v1_blobs"
        self.work_dir = self.data_dir / "edit_v1_work"
        self.blobs_dir.mkdir(parents=True, exist_ok=True)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.store = EditV1Store(self.data_dir / "edit_v1.db", storage_limit_bytes=storage_limit_bytes)
        self.asr_worker = asr_worker or LocalVietnameseASRWorker()
        self.executor: EditExecutor = executor or MockEditExecutor(asr_worker=self.asr_worker)
        self.storage_limit_bytes = storage_limit_bytes
        self.storage_ttl_seconds = storage_ttl_seconds
        self.clock = clock
        self.account_resolver = account_resolver
        self.admin_test_only = bool(admin_test_only)
        self.public_customer_enabled = bool(public_customer_enabled)
        self.dedicated_driver = dedicated_driver
        self._running_tasks: dict[str, asyncio.Task[None]] = {}
        self._reaper_task: asyncio.Task[None] | None = None

    def startup(self) -> dict[str, int]:
        self.store.open()
        return self.store.reconcile_on_startup(now=self.clock())

    async def start_reaper(self, interval_seconds: float = 30.0) -> None:
        if self._reaper_task is not None and not self._reaper_task.done():
            return

        async def _loop() -> None:
            while True:
                await asyncio.sleep(interval_seconds)
                try:
                    self.reaper_tick()
                except Exception:
                    log.exception("edit_v1 reaper tick failed")

        self._reaper_task = asyncio.create_task(_loop())

    async def shutdown(self) -> None:
        if self._reaper_task is not None:
            self._reaper_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reaper_task
            self._reaper_task = None
        for task in list(self._running_tasks.values()):
            if not task.done():
                task.cancel()
        if self._running_tasks:
            await asyncio.gather(*self._running_tasks.values(), return_exceptions=True)
        self._running_tasks.clear()
        if self.dedicated_driver is not None:
            with contextlib.suppress(Exception):
                await self.dedicated_driver.shutdown()
        self.store.close()

    async def wait_for_job(self, job_id: str, timeout: float = 30.0) -> None:
        task = self._running_tasks.get(job_id)
        if task is not None:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)

    def _now(self) -> float:
        return float(self.clock())

    def _require_contract_version(self, version: int) -> None:
        if version != CONTRACT_VERSION:
            raise EditV1Error(
                EditErrorCode.INVALID_REQUEST,
                f"Unsupported contract_version {version}; expected {CONTRACT_VERSION}.",
            )

    def _check_admin_test_only_gate(self, payload: dict[str, Any]) -> None:
        """Enforce admin_test_only / public_customer_enabled=False server-side."""
        if self.public_customer_enabled:
            return
        if (
            payload.get("public_customer") is True
            or str(payload.get("audience") or "").lower() == "public"
            or str(payload.get("channel") or "").lower() in ("public", "public_customer")
        ):
            raise EditV1Error(
                EditErrorCode.OPERATION_FORBIDDEN,
                "Muse Edit V1 is currently restricted to admin_test_only (public_customer_enabled=false).",
            )

    # ------------------------------------------------------------------ Capabilities
    def capabilities(self) -> dict[str, Any]:
        asr_cap = dict(self.asr_worker.capability().to_dict() if self.asr_worker else probe_asr_capability())
        asr_cap["enabled"] = bool(asr_cap.get("enabled", False))
        raw_mode = str(getattr(self.executor, "mode", "mock") or "mock").lower()
        executor_mode = "muse" if raw_mode in ("muse", "muse_cloud") else "mock"
        simulated = executor_mode == "mock"
        return _envelope(
            state="ready",
            data={
                "contract_version": CONTRACT_VERSION,
                "edit_enabled": True,
                "executor_mode": executor_mode,
                "simulated": simulated,
                "admin_test_only": self.admin_test_only,
                "public_customer_enabled": self.public_customer_enabled,
                "operations": sorted(ALLOWED_OPERATIONS),
                "export_heights": list(EXPORT_HEIGHTS),
                "preview_heights": list(PREVIEW_HEIGHTS),
                "limits": {
                    "max_file_bytes": EDIT_STREAM_MAX_BYTES,
                    "storage_limit_bytes": self.storage_limit_bytes,
                    "storage_bytes_per_customer": self.storage_limit_bytes,
                    "edit_stream_max_bytes": EDIT_STREAM_MAX_BYTES,
                    "max_edit_stream_bytes": EDIT_STREAM_MAX_BYTES,
                    "max_active_jobs_per_customer": 1,
                    "storage_ttl_seconds": self.storage_ttl_seconds,
                    "grace_days": GRACE_DAYS,
                    "temp_file_limit_bytes": TEMP_FILE_LIMIT_BYTES,
                },
                "asr_vi": asr_cap,
                "cancel_supported": bool(getattr(self.executor, "cancel_supported", False)),
                "storage_ttl_seconds": self.storage_ttl_seconds,
                "available_accounts": self.store.count_available_accounts(),
            },
        )

    # ------------------------------------------------------------------ Lease Validation Helpers
    def _verify_binding_tx(
        self,
        conn: sqlite3.Connection,
        binding: BindingRef | None,
        *,
        allowed_statuses: tuple[str, ...],
        require_not_expired: bool = True,
        require_healthy: bool = False,
        now: float,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if binding is None:
            raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Missing required binding.")
        lease_row = conn.execute(
            "SELECT * FROM edit_leases WHERE lease_ref=?",
            (binding.lease_ref,),
        ).fetchone()
        if lease_row is None:
            raise EditV1Error(EditErrorCode.BINDING_MISMATCH, f"Lease '{binding.lease_ref}' not found.")
        lease = dict(lease_row)
        if lease["account_ref"] != binding.account_ref:
            raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Account does not match lease.")
        if int(lease["generation"]) != int(binding.generation):
            raise EditV1Error(
                EditErrorCode.BINDING_MISMATCH,
                f"Stale generation {binding.generation}; current generation is {lease['generation']}.",
                details={"expected_generation": lease["generation"], "provided_generation": binding.generation},
            )
        acc_row = conn.execute(
            "SELECT * FROM edit_accounts WHERE account_ref=?",
            (lease["account_ref"],),
        ).fetchone()
        if acc_row is None:
            raise EditV1Error(EditErrorCode.ACCOUNT_ERROR, "Backing dedicated account missing.")
        account = dict(acc_row)

        # Enforce immediate UTC expiry transition/blocking at expires_at
        if lease["status"] == LeaseStatus.ACTIVE.value and lease["expires_at"] is not None and now >= float(lease["expires_at"]):
            if require_not_expired:
                raise EditV1Error(
                    EditErrorCode.LEASE_EXPIRED,
                    "Subscription lease has expired at expires_at UTC.",
                    details={"expires_at": lease["expires_at"], "grace_until": lease["grace_until"]},
                )
        if lease["status"] == LeaseStatus.EXPIRED_GRACE.value and require_not_expired:
            raise EditV1Error(
                EditErrorCode.LEASE_EXPIRED,
                "Subscription lease is in EXPIRED_GRACE; renew to restore Edit access.",
                details={"expires_at": lease["expires_at"], "grace_until": lease["grace_until"]},
            )
        if lease["status"] not in allowed_statuses:
            if lease["status"] in (LeaseStatus.EXPIRED_GRACE.value, LeaseStatus.REVOKED.value, LeaseStatus.RELEASED.value):
                raise EditV1Error(
                    EditErrorCode.LEASE_EXPIRED,
                    f"Lease status '{lease['status']}' does not permit this operation.",
                )
            raise EditV1Error(
                EditErrorCode.BINDING_MISMATCH,
                f"Lease status '{lease['status']}' is not valid for this operation.",
            )

        if require_healthy and account["health_state"] != HealthState.OK.value:
            hs = account["health_state"]
            code_map = {
                HealthState.AUTH_REQUIRED.value: EditErrorCode.AUTH_REQUIRED,
                HealthState.QUOTA_EXHAUSTED.value: EditErrorCode.QUOTA_EXHAUSTED,
                HealthState.SUSPENDED.value: EditErrorCode.SUSPENDED,
                HealthState.ACCOUNT_ERROR.value: EditErrorCode.ACCOUNT_ERROR,
                HealthState.CLEANUP_FAILED.value: EditErrorCode.CLEANUP_FAILED,
            }
            raise EditV1Error(
                code_map.get(hs, EditErrorCode.ACCOUNT_ERROR),
                f"Dedicated account is unavailable (health={hs}).",
                details={"health_state": hs, "last_error": account["last_error"]},
            )
        return lease, account

    # ------------------------------------------------------------------ Account Lifecycle
    def reserve(self, req: EnvelopeRequest, *, service_scope: str = "default") -> dict[str, Any]:
        self._require_contract_version(req.contract_version)
        self._check_admin_test_only_gate(req.payload)
        payload = ReservePayload.model_validate(req.payload)
        now = self._now()
        hold_until = payload.hold_until if payload.hold_until is not None else (now + DEFAULT_HOLD_SECONDS)
        if hold_until <= now:
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, "hold_until must be in the future.")
        digest = canonical_digest(req.payload)
        support_code = make_support_code()

        # Reap overdue holds first so freed capacity is visible
        self.store.reaper_tick(now=now)

        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(conn, service_scope, "reserve", req.idempotency_key, digest):
                return cached
            existing_cust = conn.execute(
                "SELECT lease_ref, status FROM edit_leases WHERE customer_ref=? AND status IN ('RESERVED','ACTIVE','EXPIRED_GRACE')",
                (payload.customer_ref,),
            ).fetchone()
            if existing_cust is not None:
                raise EditV1Error(
                    EditErrorCode.BINDING_MISMATCH,
                    "Customer already holds a live dedicated lease.",
                    details={"existing_status": existing_cust["status"]},
                    support_code=support_code,
                )
            acc = conn.execute(
                """SELECT * FROM edit_accounts a
                   WHERE a.lifecycle_state = 'AVAILABLE'
                     AND a.health_state = 'OK'
                     AND a.clean_verified_at IS NOT NULL
                     AND NOT EXISTS (
                         SELECT 1 FROM edit_leases l
                         WHERE l.account_ref = a.account_ref
                           AND l.status IN ('RESERVED','ACTIVE','EXPIRED_GRACE')
                     )
                   ORDER BY a.created_at ASC
                   LIMIT 1"""
            ).fetchone()
            if acc is None:
                raise EditV1Error(
                    EditErrorCode.NO_CAPACITY,
                    "No clean, healthy dedicated Muse account is available to reserve.",
                    support_code=support_code,
                )
            lease_ref = "lease_" + secrets.token_hex(8)
            new_gen = int(acc["generation"]) + 1
            conn.execute(
                "UPDATE edit_accounts SET lifecycle_state='RESERVED', generation=?, updated_at=? WHERE account_ref=?",
                (new_gen, now, acc["account_ref"]),
            )
            conn.execute(
                """INSERT INTO edit_leases
                   (lease_ref, account_ref, customer_ref, status, generation, version, ever_activated,
                    order_ref, hold_until, created_at, updated_at)
                   VALUES (?, ?, ?, 'RESERVED', ?, 1, 0, ?, ?, ?, ?)""",
                (lease_ref, acc["account_ref"], payload.customer_ref, new_gen, payload.order_ref, hold_until, now, now),
            )
            binding = {"account_ref": acc["account_ref"], "lease_ref": lease_ref, "generation": new_gen}
            resp = _envelope(
                binding=binding,
                idempotency_key=req.idempotency_key,
                state=LifecycleState.RESERVED.value,
                remote_id=lease_ref,
                data={
                    "binding": binding,
                    "hold_until": hold_until,
                    "version": 1,
                },
                support_code=support_code,
            )
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.RESERVE.value,
                req.idempotency_key,
                digest,
                resp,
                200,
                now,
                account_ref=acc["account_ref"],
                lease_ref=lease_ref,
                generation=new_gen,
                result_generation=new_gen,
                customer_ref=payload.customer_ref,
                order_ref=payload.order_ref,
            )
            self.store._audit(
                conn,
                actor=service_scope,
                action="reserve",
                account_ref=acc["account_ref"],
                lease_ref=lease_ref,
                customer_ref=payload.customer_ref,
                support_code=support_code,
                from_state=LifecycleState.AVAILABLE.value,
                to_state=LifecycleState.RESERVED.value,
                detail={"order_ref": payload.order_ref, "hold_until": hold_until},
                now=now,
            )
            return resp

    def grant_manual(self, req: EnvelopeRequest, *, service_scope: str = "default") -> dict[str, Any]:
        """Owner-only manual grant flow (``grant_type='manual_grant'``). Never forges payment receipts."""
        self._require_contract_version(req.contract_version)
        self._check_admin_test_only_gate(req.payload)
        if "receipt_ref" in req.payload or "order_ref" in req.payload:
            raise EditV1Error(
                EditErrorCode.INVALID_REQUEST,
                "Manual grant must not include payment receipt_ref or order_ref.",
            )
        if str(req.payload.get("caller_role") or "").strip().lower() != "owner":
            raise EditV1Error(
                EditErrorCode.OPERATION_FORBIDDEN,
                "Manual grant requires caller_role='owner'.",
            )
        try:
            payload = ManualGrantPayload.model_validate(req.payload)
        except ValidationError as exc:
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, f"Invalid manual grant payload: {exc}") from None

        now = self._now()
        if payload.expires_at <= now:
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, "expires_at must be in the future.")
        digest = canonical_digest(req.payload)
        support_code = make_support_code()

        self.store.reaper_tick(now=now)

        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(
                conn, service_scope, EditOperation.GRANT_MANUAL.value, req.idempotency_key, digest
            ):
                return cached
            existing_grant = conn.execute(
                "SELECT lease_ref FROM edit_leases WHERE grant_ref=? LIMIT 1",
                (payload.grant_ref,),
            ).fetchone()
            if existing_grant is not None:
                raise EditV1Error(
                    EditErrorCode.IDEMPOTENCY_CONFLICT,
                    f"grant_ref '{payload.grant_ref}' has already been used.",
                    support_code=support_code,
                )
            existing_cust = conn.execute(
                "SELECT lease_ref, status FROM edit_leases WHERE customer_ref=? AND status IN ('RESERVED','ACTIVE','EXPIRED_GRACE')",
                (payload.customer_ref,),
            ).fetchone()
            if existing_cust is not None:
                raise EditV1Error(
                    EditErrorCode.BINDING_MISMATCH,
                    "Customer already holds a live dedicated lease.",
                    details={"existing_status": existing_cust["status"]},
                    support_code=support_code,
                )
            acc = conn.execute(
                """SELECT * FROM edit_accounts a
                   WHERE a.lifecycle_state = 'AVAILABLE'
                     AND a.health_state = 'OK'
                     AND a.clean_verified_at IS NOT NULL
                     AND NOT EXISTS (
                         SELECT 1 FROM edit_leases l
                         WHERE l.account_ref = a.account_ref
                           AND l.status IN ('RESERVED','ACTIVE','EXPIRED_GRACE')
                     )
                   ORDER BY a.created_at ASC
                   LIMIT 1"""
            ).fetchone()
            if acc is None:
                raise EditV1Error(
                    EditErrorCode.NO_CAPACITY,
                    "No clean, healthy dedicated Muse account is available for manual grant.",
                    support_code=support_code,
                )
            lease_ref = "lease_" + secrets.token_hex(8)
            new_gen = int(acc["generation"]) + 1
            grace_until = payload.expires_at + GRACE_SECONDS
            conn.execute(
                "UPDATE edit_accounts SET lifecycle_state='ACTIVE', generation=?, updated_at=? WHERE account_ref=?",
                (new_gen, now, acc["account_ref"]),
            )
            conn.execute(
                """INSERT INTO edit_leases
                   (lease_ref, account_ref, customer_ref, status, generation, version, ever_activated,
                    grant_type, grant_ref, grant_reason, granted_by, expires_at, grace_until, activated_at,
                    created_at, updated_at)
                   VALUES (?, ?, ?, 'ACTIVE', ?, 1, 1, 'manual_grant', ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    lease_ref,
                    acc["account_ref"],
                    payload.customer_ref,
                    new_gen,
                    payload.grant_ref,
                    payload.reason,
                    payload.granted_by,
                    payload.expires_at,
                    grace_until,
                    now,
                    now,
                    now,
                ),
            )
            binding = {"account_ref": acc["account_ref"], "lease_ref": lease_ref, "generation": new_gen}
            resp = _envelope(
                binding=binding,
                idempotency_key=req.idempotency_key,
                state=LifecycleState.ACTIVE.value,
                remote_id=lease_ref,
                data={
                    "binding": binding,
                    "grant_type": "manual_grant",
                    "grant_ref": payload.grant_ref,
                    "granted_by": payload.granted_by,
                    "reason": payload.reason,
                    "version": 1,
                    "expires_at": payload.expires_at,
                    "grace_until": grace_until,
                },
                support_code=support_code,
            )
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.GRANT_MANUAL.value,
                req.idempotency_key,
                digest,
                resp,
                200,
                now,
                account_ref=acc["account_ref"],
                lease_ref=lease_ref,
                generation=new_gen,
                result_generation=new_gen,
                customer_ref=payload.customer_ref,
                grant_ref=payload.grant_ref,
            )
            self.store._audit(
                conn,
                actor=payload.granted_by,
                action="grant_manual",
                account_ref=acc["account_ref"],
                lease_ref=lease_ref,
                customer_ref=payload.customer_ref,
                support_code=support_code,
                from_state=LifecycleState.AVAILABLE.value,
                to_state=LifecycleState.ACTIVE.value,
                detail={"grant_ref": payload.grant_ref, "reason": payload.reason, "expires_at": payload.expires_at},
                now=now,
            )
            return resp

    def bind(self, req: EnvelopeRequest, *, service_scope: str = "default") -> dict[str, Any]:
        self._require_contract_version(req.contract_version)
        self._check_admin_test_only_gate(req.payload)
        payload = BindPayload.model_validate(req.payload)
        now = self._now()
        if payload.expires_at <= now:
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, "expires_at must be in the future.")
        digest = canonical_digest(req.payload)
        support_code = make_support_code()

        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(conn, service_scope, "bind", req.idempotency_key, digest):
                return cached
            lease, _acc = self._verify_binding_tx(
                conn,
                req.binding,
                allowed_statuses=(LeaseStatus.RESERVED.value,),
                require_not_expired=False,
                require_healthy=True,
                now=now,
            )
            if int(lease["version"]) != payload.expected_version:
                raise EditV1Error(
                    EditErrorCode.VERSION_CONFLICT,
                    f"Expected version {payload.expected_version}, actual {lease['version']}.",
                    support_code=support_code,
                )
            if lease["hold_until"] is not None and now > float(lease["hold_until"]):
                raise EditV1Error(EditErrorCode.LEASE_EXPIRED, "Reservation hold has expired.", support_code=support_code)

            new_gen = int(lease["generation"]) + 1
            new_ver = int(lease["version"]) + 1
            grace_until = payload.expires_at + GRACE_SECONDS
            conn.execute(
                """UPDATE edit_leases
                   SET status='ACTIVE', generation=?, version=?, ever_activated=1,
                       order_ref=?, receipt_ref=?, expires_at=?, grace_until=?, activated_at=?, updated_at=?
                   WHERE lease_ref=?""",
                (new_gen, new_ver, payload.order_ref, payload.receipt_ref, payload.expires_at, grace_until, now, now, lease["lease_ref"]),
            )
            conn.execute(
                "UPDATE edit_accounts SET lifecycle_state='ACTIVE', generation=?, updated_at=? WHERE account_ref=?",
                (new_gen, now, lease["account_ref"]),
            )
            binding = {"account_ref": lease["account_ref"], "lease_ref": lease["lease_ref"], "generation": new_gen}
            resp = _envelope(
                binding=binding,
                idempotency_key=req.idempotency_key,
                state=LifecycleState.ACTIVE.value,
                remote_id=lease["lease_ref"],
                data={
                    "binding": binding,
                    "version": new_ver,
                    "expires_at": payload.expires_at,
                    "grace_until": grace_until,
                },
                support_code=support_code,
            )
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.BIND.value,
                req.idempotency_key,
                digest,
                resp,
                200,
                now,
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                generation=int(lease["generation"]),
                result_generation=new_gen,
                customer_ref=lease["customer_ref"],
                order_ref=payload.order_ref,
            )
            self.store._audit(
                conn,
                actor=service_scope,
                action="bind",
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                customer_ref=lease["customer_ref"],
                support_code=support_code,
                from_state=LifecycleState.RESERVED.value,
                to_state=LifecycleState.ACTIVE.value,
                detail={"order_ref": payload.order_ref, "expires_at": payload.expires_at},
                now=now,
            )
            return resp

    def renew(self, req: EnvelopeRequest, *, service_scope: str = "default") -> dict[str, Any]:
        self._require_contract_version(req.contract_version)
        payload = RenewPayload.model_validate(req.payload)
        now = self._now()
        if payload.expires_at <= now:
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, "expires_at must be in the future.")
        digest = canonical_digest(req.payload)
        support_code = make_support_code()

        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(conn, service_scope, "renew", req.idempotency_key, digest):
                return cached
            lease, _acc = self._verify_binding_tx(
                conn,
                req.binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value, LeaseStatus.EXPIRED_GRACE.value),
                require_not_expired=False,
                require_healthy=False,
                now=now,
            )
            if int(lease["version"]) != payload.expected_version:
                raise EditV1Error(
                    EditErrorCode.VERSION_CONFLICT,
                    f"Expected version {payload.expected_version}, actual {lease['version']}.",
                    support_code=support_code,
                )
            if lease["grace_until"] is not None and now >= float(lease["grace_until"]):
                raise EditV1Error(
                    EditErrorCode.LEASE_EXPIRED,
                    "7-day grace window has ended; account cannot be renewed on this lease.",
                    support_code=support_code,
                )
            prev_status = lease["status"]
            new_gen = int(lease["generation"]) + 1
            new_ver = int(lease["version"]) + 1
            grace_until = payload.expires_at + GRACE_SECONDS
            conn.execute(
                """UPDATE edit_leases
                   SET status='ACTIVE', generation=?, version=?, order_ref=?, receipt_ref=?,
                       expires_at=?, grace_until=?, updated_at=?
                   WHERE lease_ref=?""",
                (new_gen, new_ver, payload.order_ref, payload.receipt_ref, payload.expires_at, grace_until, now, lease["lease_ref"]),
            )
            conn.execute(
                "UPDATE edit_accounts SET lifecycle_state='ACTIVE', generation=?, updated_at=? WHERE account_ref=?",
                (new_gen, now, lease["account_ref"]),
            )
            binding = {"account_ref": lease["account_ref"], "lease_ref": lease["lease_ref"], "generation": new_gen}
            resp = _envelope(
                binding=binding,
                idempotency_key=req.idempotency_key,
                state=LifecycleState.ACTIVE.value,
                remote_id=lease["lease_ref"],
                data={
                    "binding": binding,
                    "version": new_ver,
                    "expires_at": payload.expires_at,
                    "grace_until": grace_until,
                },
                support_code=support_code,
            )
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.RENEW.value,
                req.idempotency_key,
                digest,
                resp,
                200,
                now,
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                generation=int(lease["generation"]),
                result_generation=new_gen,
                customer_ref=lease["customer_ref"],
                order_ref=payload.order_ref,
            )
            self.store._audit(
                conn,
                actor=service_scope,
                action="renew",
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                customer_ref=lease["customer_ref"],
                support_code=support_code,
                from_state=prev_status,
                to_state=LifecycleState.ACTIVE.value,
                detail={"order_ref": payload.order_ref, "expires_at": payload.expires_at},
                now=now,
            )
            return resp

    def suspend(self, req: EnvelopeRequest, *, service_scope: str = "default") -> dict[str, Any]:
        self._require_contract_version(req.contract_version)
        payload = SuspendOrReleasePayload.model_validate(req.payload)
        now = self._now()
        digest = canonical_digest(req.payload)
        support_code = make_support_code()

        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(conn, service_scope, "suspend", req.idempotency_key, digest):
                return cached
            lease, _acc = self._verify_binding_tx(
                conn,
                req.binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value, LeaseStatus.EXPIRED_GRACE.value),
                require_not_expired=False,
                now=now,
            )
            if int(lease["version"]) != payload.expected_version:
                raise EditV1Error(
                    EditErrorCode.VERSION_CONFLICT,
                    f"Expected version {payload.expected_version}, actual {lease['version']}.",
                    support_code=support_code,
                )
            prev_status = lease["status"]
            new_gen = int(lease["generation"]) + 1
            new_ver = int(lease["version"]) + 1
            grace_until = lease["grace_until"] or (now + GRACE_SECONDS)
            conn.execute(
                "UPDATE edit_leases SET status='EXPIRED_GRACE', generation=?, version=?, grace_until=?, updated_at=? WHERE lease_ref=?",
                (new_gen, new_ver, grace_until, now, lease["lease_ref"]),
            )
            conn.execute(
                "UPDATE edit_accounts SET lifecycle_state='EXPIRED_GRACE', generation=?, updated_at=? WHERE account_ref=?",
                (new_gen, now, lease["account_ref"]),
            )
            binding = {"account_ref": lease["account_ref"], "lease_ref": lease["lease_ref"], "generation": new_gen}
            resp = _envelope(
                binding=binding,
                idempotency_key=req.idempotency_key,
                state=LifecycleState.EXPIRED_GRACE.value,
                remote_id=lease["lease_ref"],
                data={"binding": binding, "version": new_ver, "grace_until": grace_until, "reason": payload.reason},
                support_code=support_code,
            )
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.SUSPEND.value,
                req.idempotency_key,
                digest,
                resp,
                200,
                now,
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                generation=int(lease["generation"]),
                result_generation=new_gen,
                customer_ref=lease["customer_ref"],
            )
            self.store._audit(
                conn,
                actor=service_scope,
                action="suspend",
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                customer_ref=lease["customer_ref"],
                support_code=support_code,
                from_state=prev_status,
                to_state=LifecycleState.EXPIRED_GRACE.value,
                detail={"reason": payload.reason},
                now=now,
            )
            return resp

    def release(self, req: EnvelopeRequest, *, service_scope: str = "default") -> dict[str, Any]:
        """Release a lease.

        ME-1.0 rule: ONLY an unused verified reservation (``RESERVED`` with
        ``ever_activated == 0``) returns directly to ``AVAILABLE``. Any account
        that was ever activated/used goes to ``QUARANTINED`` (never auto-clicks Reset Muse).
        """
        self._require_contract_version(req.contract_version)
        payload = SuspendOrReleasePayload.model_validate(req.payload)
        now = self._now()
        digest = canonical_digest(req.payload)
        support_code = make_support_code()

        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(conn, service_scope, "release", req.idempotency_key, digest):
                return cached
            lease, _acc = self._verify_binding_tx(
                conn,
                req.binding,
                allowed_statuses=(LeaseStatus.RESERVED.value, LeaseStatus.ACTIVE.value, LeaseStatus.EXPIRED_GRACE.value),
                require_not_expired=False,
                now=now,
            )
            if int(lease["version"]) != payload.expected_version:
                raise EditV1Error(
                    EditErrorCode.VERSION_CONFLICT,
                    f"Expected version {payload.expected_version}, actual {lease['version']}.",
                    support_code=support_code,
                )
            prev_status = lease["status"]
            new_gen = int(lease["generation"]) + 1
            new_ver = int(lease["version"]) + 1
            unused_reservation = (lease["status"] == LeaseStatus.RESERVED.value and int(lease["ever_activated"]) == 0)
            if unused_reservation:
                new_lease_status = LeaseStatus.RELEASED.value
                new_acc_state = LifecycleState.AVAILABLE.value
                conn.execute(
                    "UPDATE edit_leases SET status=?, generation=?, version=?, revoked_at=?, updated_at=? WHERE lease_ref=?",
                    (new_lease_status, new_gen, new_ver, now, now, lease["lease_ref"]),
                )
                conn.execute(
                    "UPDATE edit_accounts SET lifecycle_state=?, generation=?, updated_at=? WHERE account_ref=?",
                    (new_acc_state, new_gen, now, lease["account_ref"]),
                )
            else:
                new_lease_status = LeaseStatus.REVOKED.value
                new_acc_state = LifecycleState.QUARANTINED.value
                conn.execute(
                    "UPDATE edit_leases SET status=?, generation=?, version=?, revoked_at=?, updated_at=? WHERE lease_ref=?",
                    (new_lease_status, new_gen, new_ver, now, now, lease["lease_ref"]),
                )
                conn.execute(
                    "UPDATE edit_accounts SET lifecycle_state=?, generation=?, clean_verified_at=NULL, "
                    "clean_proof_json=NULL, updated_at=? WHERE account_ref=?",
                    (new_acc_state, new_gen, now, lease["account_ref"]),
                )
            binding = {"account_ref": lease["account_ref"], "lease_ref": lease["lease_ref"], "generation": new_gen}
            resp = _envelope(
                binding=binding,
                idempotency_key=req.idempotency_key,
                state=new_acc_state,
                remote_id=lease["lease_ref"],
                data={
                    "binding": binding,
                    "version": new_ver,
                    "returned_to_available": unused_reservation,
                    "quarantined": not unused_reservation,
                    "reason": payload.reason,
                },
                support_code=support_code,
            )
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.RELEASE.value,
                req.idempotency_key,
                digest,
                resp,
                200,
                now,
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                generation=int(lease["generation"]),
                result_generation=new_gen,
                customer_ref=lease["customer_ref"],
            )
            self.store._audit(
                conn,
                actor=service_scope,
                action="release",
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                customer_ref=lease["customer_ref"],
                support_code=support_code,
                from_state=prev_status,
                to_state=new_acc_state,
                detail={"reason": payload.reason, "unused_reservation": unused_reservation},
                now=now,
            )
            return resp

    def status(self, binding: BindingRef) -> dict[str, Any]:
        now = self._now()
        with self.store.read() as conn:
            lease, acc = self._verify_binding_tx(
                conn,
                binding,
                allowed_statuses=(
                    LeaseStatus.RESERVED.value,
                    LeaseStatus.ACTIVE.value,
                    LeaseStatus.EXPIRED_GRACE.value,
                ),
                require_not_expired=False,
                now=now,
            )
            active_row = conn.execute(
                "SELECT job_id FROM edit_jobs WHERE customer_ref=? AND state IN ('accepted','running','unknown') LIMIT 1",
                (lease["customer_ref"],),
            ).fetchone()
            storage = self.store._customer_storage_usage_tx(conn, lease["customer_ref"])
        effective_state = acc["lifecycle_state"]
        if lease["status"] == LeaseStatus.ACTIVE.value and lease["expires_at"] is not None and now >= float(lease["expires_at"]):
            effective_state = LifecycleState.EXPIRED_GRACE.value
        return _envelope(
            binding=_binding_from_lease(lease),
            state=effective_state,
            remote_id=lease["lease_ref"],
            data={
                "state": effective_state,
                "health": acc["health_state"],
                "version": int(lease["version"]),
                "expires_at": lease["expires_at"],
                "grace_until": lease["grace_until"],
                "quota": json.loads(acc["quota_json"]) if acc["quota_json"] else None,
                "active_job_id": active_row["job_id"] if active_row else None,
                "storage": storage,
            },
        )

    # ------------------------------------------------------------------ Projects
    def create_project(self, req: EnvelopeRequest, *, service_scope: str = "default") -> dict[str, Any]:
        self._require_contract_version(req.contract_version)
        payload = ProjectCreatePayload.model_validate(req.payload)
        now = self._now()
        digest = canonical_digest(req.payload)
        support_code = make_support_code()

        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(conn, service_scope, "create_project", req.idempotency_key, digest):
                return cached
            lease, _acc = self._verify_binding_tx(
                conn,
                req.binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value,),
                require_not_expired=True,
                require_healthy=False,
                now=now,
            )
            project_id = "proj_" + secrets.token_hex(8)
            conn.execute(
                """INSERT INTO edit_projects
                   (project_id, lease_ref, customer_ref, account_ref, project_ref, title, revision, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 1, 'ACTIVE', ?, ?)""",
                (project_id, lease["lease_ref"], lease["customer_ref"], lease["account_ref"], payload.project_ref, payload.title, now, now),
            )
            resp = _envelope(
                binding=_binding_from_lease(lease),
                idempotency_key=req.idempotency_key,
                state="ACTIVE",
                remote_id=project_id,
                data={
                    "project_id": project_id,
                    "project_ref": payload.project_ref,
                    "revision": 1,
                },
                support_code=support_code,
            )
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.CREATE_PROJECT.value,
                req.idempotency_key,
                digest,
                resp,
                200,
                now,
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                generation=int(lease["generation"]),
                result_generation=int(lease["generation"]),
                customer_ref=lease["customer_ref"],
            )
            return resp

    def get_project(self, binding: BindingRef, project_id: str) -> dict[str, Any]:
        now = self._now()
        with self.store.read() as conn:
            lease, _acc = self._verify_binding_tx(
                conn,
                binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value,),
                require_not_expired=True,
                now=now,
            )
            proj = conn.execute(
                "SELECT * FROM edit_projects WHERE project_id=? AND status='ACTIVE'",
                (project_id,),
            ).fetchone()
            if proj is None:
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Project '{project_id}' not found.")
            if proj["customer_ref"] != lease["customer_ref"]:
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Project does not belong to this customer.")
            assets = [
                {
                    "asset_id": r["asset_id"],
                    "kind": r["kind"],
                    "filename": r["filename"],
                    "content_type": r["content_type"],
                    "bytes": int(r["bytes"]),
                    "sha256": r["sha256"],
                    "expires_at": r["expires_at"],
                    "source_job_id": r["source_job_id"],
                }
                for r in conn.execute(
                    "SELECT * FROM edit_assets WHERE project_id=? AND status='ACTIVE' AND quarantined=0 ORDER BY created_at ASC",
                    (project_id,),
                ).fetchall()
            ]
            ctx = conn.execute(
                "SELECT context_id, skill_revision, preferences_revision, context_digest, received_at, applied_at "
                "FROM edit_contexts WHERE project_id=? ORDER BY received_at DESC LIMIT 1",
                (project_id,),
            ).fetchone()
        return _envelope(
            binding=_binding_from_lease(lease),
            state="ACTIVE",
            remote_id=project_id,
            data={
                "project_id": proj["project_id"],
                "project_ref": proj["project_ref"],
                "title": proj["title"],
                "revision": int(proj["revision"]),
                "has_thread": bool(proj["muse_thread_url"]),
                "assets": assets,
                "latest_context": dict(ctx) if ctx else None,
            },
        )

    def delete_project(
        self,
        binding: BindingRef,
        project_id: str,
        *,
        idempotency_key: str,
        service_scope: str = "default",
    ) -> dict[str, Any]:
        now = self._now()
        digest = canonical_digest({"project_id": project_id})
        support_code = make_support_code()
        blobs_to_unlink: list[Path] = []

        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(conn, service_scope, "delete_project", idempotency_key, digest):
                return cached
            lease, _acc = self._verify_binding_tx(
                conn,
                binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value,),
                require_not_expired=True,
                now=now,
            )
            proj = conn.execute("SELECT * FROM edit_projects WHERE project_id=?", (project_id,)).fetchone()
            if proj is None or proj["status"] == "DELETED":
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Project '{project_id}' not found.")
            if proj["customer_ref"] != lease["customer_ref"]:
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Project does not belong to this customer.")
            busy = conn.execute(
                "SELECT job_id FROM edit_jobs WHERE project_id=? AND state IN ('accepted','running','unknown') LIMIT 1",
                (project_id,),
            ).fetchone()
            if busy is not None:
                raise EditV1Error(
                    EditErrorCode.ASSET_IN_USE,
                    f"Cannot delete project '{project_id}' while job '{busy['job_id']}' is active.",
                    details={"active_job_id": busy["job_id"]},
                    support_code=support_code,
                )
            assets = conn.execute(
                "SELECT asset_id, sha256 FROM edit_assets WHERE project_id=? AND status='ACTIVE'",
                (project_id,),
            ).fetchall()
            for a in assets:
                conn.execute("UPDATE edit_assets SET status='DELETED' WHERE asset_id=?", (a["asset_id"],))
                conn.execute(
                    "UPDATE edit_blobs SET ref_count = MAX(0, ref_count - 1) WHERE customer_ref=? AND sha256=?",
                    (lease["customer_ref"], a["sha256"]),
                )
                blob = conn.execute(
                    "SELECT storage_path, ref_count FROM edit_blobs WHERE customer_ref=? AND sha256=?",
                    (lease["customer_ref"], a["sha256"]),
                ).fetchone()
                if blob is not None and int(blob["ref_count"]) == 0:
                    blobs_to_unlink.append(Path(blob["storage_path"]))
                    conn.execute(
                        "DELETE FROM edit_blobs WHERE customer_ref=? AND sha256=?",
                        (lease["customer_ref"], a["sha256"]),
                    )
            conn.execute("UPDATE edit_projects SET status='DELETED', updated_at=? WHERE project_id=?", (now, project_id))
            resp = _envelope(
                binding=_binding_from_lease(lease),
                idempotency_key=idempotency_key,
                state="DELETED",
                remote_id=project_id,
                data={"project_id": project_id, "deleted": True, "released_assets": len(assets)},
                support_code=support_code,
            )
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.DELETE_PROJECT.value,
                idempotency_key,
                digest,
                resp,
                200,
                now,
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                generation=int(lease["generation"]),
                result_generation=int(lease["generation"]),
                customer_ref=lease["customer_ref"],
            )

        for path in blobs_to_unlink:
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
        return resp

    # ------------------------------------------------------------------ Assets (2 GB Accounting + Within-Customer Dedup)
    async def upload_asset(
        self,
        *,
        binding: BindingRef,
        idempotency_key: str,
        project_id: str,
        kind: str,
        filename: str,
        content_type: str,
        declared_bytes: int,
        declared_sha256: str,
        chunks: AsyncIterator[bytes] | bytes,
        service_scope: str = "default",
    ) -> dict[str, Any]:
        """Atomically reserve 2 GB customer quota BEFORE writing, stream-verify bytes & SHA-256, and commit."""
        if kind not in ALLOWED_ASSET_KINDS:
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, f"Unsupported asset kind '{kind}'.")
        if declared_bytes <= 0:
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, "Asset bytes must be > 0.")
        declared_sha256 = declared_sha256.strip().lower()
        if len(declared_sha256) != 64:
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, "sha256 must be a 64-char hex digest.")

        now = self._now()
        digest = canonical_digest(
            {"project_id": project_id, "kind": kind, "filename": filename, "bytes": declared_bytes},
            file_sha256=declared_sha256,
        )
        support_code = make_support_code()

        # Check idempotency + binding + project ownership first
        with self.store.read() as conn:
            if cached := self.store._check_idempotency_tx(conn, service_scope, "upload_asset", idempotency_key, digest):
                return cached
            lease, _acc = self._verify_binding_tx(
                conn,
                binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value,),
                require_not_expired=True,
                now=now,
            )
            proj = conn.execute(
                "SELECT project_id, customer_ref FROM edit_projects WHERE project_id=? AND status='ACTIVE'",
                (project_id,),
            ).fetchone()
            if proj is None:
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Project '{project_id}' not found.")
            if proj["customer_ref"] != lease["customer_ref"]:
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Project does not belong to this customer.")
            customer_ref = str(lease["customer_ref"])
            lease_ref = str(lease["lease_ref"])

        # Atomic storage reservation BEFORE writing any bytes to disk
        dedup_hit, res_id = self.store.reserve_storage_space(
            customer_ref, declared_sha256, declared_bytes, now=now,
        )

        cust_dir = self.blobs_dir / _customer_dir_name(customer_ref)
        cust_dir.mkdir(parents=True, exist_ok=True)
        final_path = cust_dir / declared_sha256
        tmp_path: Path | None = None
        actual_bytes = 0
        hasher = hashlib.sha256()

        try:
            fd, tmp_name = tempfile.mkstemp(dir=cust_dir, prefix=".upload_", suffix=".tmp")
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as fh:
                    if isinstance(chunks, (bytes, bytearray)):
                        actual_bytes = len(chunks)
                        hasher.update(chunks)
                        if not dedup_hit:
                            fh.write(chunks)
                    else:
                        async for chunk in chunks:
                            if not chunk:
                                continue
                            actual_bytes += len(chunk)
                            if actual_bytes > declared_bytes:
                                raise EditV1Error(
                                    EditErrorCode.INVALID_REQUEST,
                                    f"Stream exceeded declared_bytes ({declared_bytes}).",
                                )
                            hasher.update(chunk)
                            if not dedup_hit:
                                fh.write(chunk)
            except BaseException:
                tmp_path.unlink(missing_ok=True)
                raise

            actual_sha256 = hasher.hexdigest()
            if actual_bytes != declared_bytes:
                tmp_path.unlink(missing_ok=True)
                raise EditV1Error(
                    EditErrorCode.INVALID_REQUEST,
                    f"Byte count mismatch: declared {declared_bytes}, received {actual_bytes}.",
                )
            if actual_sha256 != declared_sha256:
                tmp_path.unlink(missing_ok=True)
                raise EditV1Error(
                    EditErrorCode.INVALID_REQUEST,
                    "SHA-256 mismatch between metadata and uploaded file stream.",
                )

            if dedup_hit and final_path.is_file():
                tmp_path.unlink(missing_ok=True)
            else:
                tmp_path.replace(final_path)
            tmp_path = None

            asset_id = "ast_" + secrets.token_hex(8)
            expires_at = now + self.storage_ttl_seconds
            with self.store.transaction() as conn:
                if res_id:
                    conn.execute("DELETE FROM edit_storage_reservations WHERE reservation_id=?", (res_id,))
                    res_id = None
                if cached := self.store._check_idempotency_tx(conn, service_scope, "upload_asset", idempotency_key, digest):
                    return cached
                existing_blob = conn.execute(
                    "SELECT ref_count FROM edit_blobs WHERE customer_ref=? AND sha256=?",
                    (customer_ref, actual_sha256),
                ).fetchone()
                if existing_blob is not None:
                    conn.execute(
                        "UPDATE edit_blobs SET ref_count = ref_count + 1 WHERE customer_ref=? AND sha256=?",
                        (customer_ref, actual_sha256),
                    )
                else:
                    conn.execute(
                        """INSERT INTO edit_blobs (customer_ref, sha256, bytes, storage_path, ref_count, created_at)
                           VALUES (?, ?, ?, ?, 1, ?)""",
                        (customer_ref, actual_sha256, actual_bytes, str(final_path), now),
                    )
                conn.execute(
                    """INSERT INTO edit_assets
                       (asset_id, project_id, lease_ref, customer_ref, kind, filename, content_type,
                        sha256, bytes, expires_at, quarantined, status, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'ACTIVE', ?)""",
                    (asset_id, project_id, lease_ref, customer_ref, kind, filename, content_type,
                     actual_sha256, actual_bytes, expires_at, now),
                )
                usage = self.store._customer_storage_usage_tx(conn, customer_ref)
                resp = _envelope(
                    binding=binding,
                    idempotency_key=idempotency_key,
                    state="ACTIVE",
                    remote_id=asset_id,
                    data={
                        "asset_id": asset_id,
                        "project_id": project_id,
                        "kind": kind,
                        "bytes": actual_bytes,
                        "sha256": actual_sha256,
                        "dedup_hit": dedup_hit,
                        "expires_at": expires_at,
                        "storage": usage,
                    },
                    support_code=support_code,
                )
                self.store._save_idempotency_tx(
                    conn,
                    service_scope,
                    EditOperation.UPLOAD_ASSET.value,
                    idempotency_key,
                    digest,
                    resp,
                    200,
                    now,
                    account_ref=binding.account_ref,
                    lease_ref=lease_ref,
                    generation=int(binding.generation),
                    result_generation=int(binding.generation),
                    customer_ref=customer_ref,
                )
                return resp
        finally:
            if res_id:
                self.store.release_storage_reservation(res_id)
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    tmp_path.unlink(missing_ok=True)

    def delete_asset(
        self,
        binding: BindingRef,
        asset_id: str,
        *,
        idempotency_key: str,
        service_scope: str = "default",
    ) -> dict[str, Any]:
        """Delete an asset ONLY if not referenced by any active job (or active project's running job)."""
        now = self._now()
        digest = canonical_digest({"asset_id": asset_id})
        support_code = make_support_code()
        unlink_path: Path | None = None

        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(conn, service_scope, "delete_asset", idempotency_key, digest):
                return cached
            lease, _acc = self._verify_binding_tx(
                conn,
                binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value,),
                require_not_expired=True,
                now=now,
            )
            asset = conn.execute(
                "SELECT * FROM edit_assets WHERE asset_id=? AND status='ACTIVE'",
                (asset_id,),
            ).fetchone()
            if asset is None:
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Asset '{asset_id}' not found.")
            if asset["customer_ref"] != lease["customer_ref"]:
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Asset does not belong to this customer.")
            # Block if referenced by an active project or active job
            active_jobs = conn.execute(
                "SELECT job_id, operations_json FROM edit_jobs WHERE customer_ref=? AND state IN ('accepted','running','unknown')",
                (lease["customer_ref"],),
            ).fetchall()
            for j in active_jobs:
                if asset_id in (j["operations_json"] or ""):
                    raise EditV1Error(
                        EditErrorCode.ASSET_IN_USE,
                        f"Asset '{asset_id}' is referenced by active job '{j['job_id']}'.",
                        details={"active_job_id": j["job_id"]},
                        support_code=support_code,
                    )
            proj_active = conn.execute(
                "SELECT project_id FROM edit_projects WHERE project_id=? AND status='ACTIVE'",
                (asset["project_id"],),
            ).fetchone()
            if proj_active is not None:
                raise EditV1Error(
                    EditErrorCode.ASSET_IN_USE,
                    f"Asset '{asset_id}' is still referenced by active project '{asset['project_id']}'.",
                    details={"project_id": asset["project_id"]},
                    support_code=support_code,
                )
            conn.execute("UPDATE edit_assets SET status='DELETED' WHERE asset_id=?", (asset_id,))
            conn.execute(
                "UPDATE edit_blobs SET ref_count = MAX(0, ref_count - 1) WHERE customer_ref=? AND sha256=?",
                (lease["customer_ref"], asset["sha256"]),
            )
            blob = conn.execute(
                "SELECT storage_path, ref_count FROM edit_blobs WHERE customer_ref=? AND sha256=?",
                (lease["customer_ref"], asset["sha256"]),
            ).fetchone()
            if blob is not None and int(blob["ref_count"]) == 0:
                unlink_path = Path(blob["storage_path"])
                conn.execute(
                    "DELETE FROM edit_blobs WHERE customer_ref=? AND sha256=?",
                    (lease["customer_ref"], asset["sha256"]),
                )
            usage = self.store._customer_storage_usage_tx(conn, lease["customer_ref"])
            resp = _envelope(
                binding=_binding_from_lease(lease),
                idempotency_key=idempotency_key,
                state="DELETED",
                remote_id=asset_id,
                data={"asset_id": asset_id, "deleted": True, "storage": usage},
                support_code=support_code,
            )
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.DELETE_ASSET.value,
                idempotency_key,
                digest,
                resp,
                200,
                now,
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                generation=int(lease["generation"]),
                result_generation=int(lease["generation"]),
                customer_ref=lease["customer_ref"],
            )

        if unlink_path is not None:
            with contextlib.suppress(OSError):
                unlink_path.unlink(missing_ok=True)
        return resp

    # ------------------------------------------------------------------ Context Sync
    def sync_context(self, req: EnvelopeRequest, *, service_scope: str = "default") -> dict[str, Any]:
        """Persist immutable Skill/Preferences/Project context.

        ME-1.0: ``received_at`` (confirmed received) is distinct from ``applied_at``
        (confirmed applied during a job execution).
        """
        self._require_contract_version(req.contract_version)
        payload = ContextSyncPayload.model_validate(req.payload)
        now = self._now()
        digest = canonical_digest(req.payload)
        support_code = make_support_code()

        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(conn, service_scope, "sync_context", req.idempotency_key, digest):
                return cached
            lease, _acc = self._verify_binding_tx(
                conn,
                req.binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value,),
                require_not_expired=True,
                now=now,
            )
            proj = conn.execute(
                "SELECT project_id, customer_ref FROM edit_projects WHERE project_id=? AND status='ACTIVE'",
                (payload.project_id,),
            ).fetchone()
            if proj is None:
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Project '{payload.project_id}' not found.")
            if proj["customer_ref"] != lease["customer_ref"]:
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Project does not belong to this customer.")

            context_id = "ctx_" + secrets.token_hex(8)
            conn.execute(
                """INSERT INTO edit_contexts
                   (context_id, project_id, customer_ref, skill_revision, preferences_revision,
                    context_digest, context_json, received_at, applied_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
                (
                    context_id,
                    payload.project_id,
                    lease["customer_ref"],
                    payload.skill_revision,
                    payload.preferences_revision,
                    payload.context_digest,
                    json.dumps(payload.context, ensure_ascii=False, separators=(",", ":")),
                    now,
                ),
            )
            resp = _envelope(
                binding=_binding_from_lease(lease),
                idempotency_key=req.idempotency_key,
                state="received",
                remote_id=context_id,
                data={
                    "context_id": context_id,
                    "project_id": payload.project_id,
                    "skill_revision": payload.skill_revision,
                    "preferences_revision": payload.preferences_revision,
                    "context_digest": payload.context_digest,
                    "received_at": now,
                    "applied_at": None,
                    "applied": False,
                },
                support_code=support_code,
            )
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.SYNC_CONTEXT.value,
                req.idempotency_key,
                digest,
                resp,
                200,
                now,
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                generation=int(lease["generation"]),
                result_generation=int(lease["generation"]),
                customer_ref=lease["customer_ref"],
            )
            return resp

    # ------------------------------------------------------------------ Jobs (Persist Before Send, Max 1 Active/Customer, No Auto-Failover)
    def submit_job(self, req: EnvelopeRequest, *, service_scope: str = "default") -> dict[str, Any]:
        self._require_contract_version(req.contract_version)
        self._check_admin_test_only_gate(req.payload)
        check_pre_execution_guards(req.payload, path="payload")
        payload = JobSubmitPayload.model_validate(req.payload)
        now = self._now()
        digest = canonical_digest(req.payload)
        support_code = make_support_code()

        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(conn, service_scope, "submit_job", req.idempotency_key, digest):
                return cached
            lease, _acc = self._verify_binding_tx(
                conn,
                req.binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value,),
                require_not_expired=True,
                require_healthy=True,
                now=now,
            )
            proj = conn.execute(
                "SELECT * FROM edit_projects WHERE project_id=? AND status='ACTIVE'",
                (payload.project_id,),
            ).fetchone()
            if proj is None:
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Project '{payload.project_id}' not found.")
            if proj["customer_ref"] != lease["customer_ref"]:
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Project does not belong to this customer.")

            # Gather customer's owned active assets for this project
            asset_rows = conn.execute(
                """SELECT a.asset_id, b.storage_path
                   FROM edit_assets a
                   JOIN edit_blobs b ON b.customer_ref = a.customer_ref AND b.sha256 = a.sha256
                   WHERE a.customer_ref=? AND a.status='ACTIVE' AND a.quarantined=0""",
                (lease["customer_ref"],),
            ).fetchall()
            owned_asset_paths: dict[str, Path] = {r["asset_id"]: Path(r["storage_path"]) for r in asset_rows}
            owned_asset_ids = set(owned_asset_paths.keys())

            # Validate operations & output (both model-level and executor-level)
            validate_basic_operations(payload.operations, payload.output, owned_asset_ids)
            try:
                norm_ops, norm_out = validate_operations(
                    payload.operations,
                    payload.output.model_dump(),
                    owned_asset_ids,
                )
            except EditExecutionError as exc:
                raise EditV1Error(
                    exc.code,
                    exc.message,
                    status_code=exc.http_status,
                    details=exc.details,
                    support_code=support_code,
                ) from None

            context_payload: dict[str, Any] | None = None
            if payload.context_id:
                ctx_row = conn.execute(
                    "SELECT * FROM edit_contexts WHERE context_id=? AND project_id=? AND customer_ref=?",
                    (payload.context_id, payload.project_id, lease["customer_ref"]),
                ).fetchone()
                if ctx_row is None:
                    raise EditV1Error(
                        EditErrorCode.NOT_FOUND,
                        f"Context '{payload.context_id}' not found for project '{payload.project_id}'.",
                    )
                context_payload = json.loads(ctx_row["context_json"])

            # Enforce max 1 active job per customer across ALL projects/tabs
            busy = conn.execute(
                "SELECT job_id FROM edit_jobs WHERE customer_ref=? AND state IN ('accepted','running','unknown') LIMIT 1",
                (lease["customer_ref"],),
            ).fetchone()
            if busy is not None:
                raise EditV1Error(
                    EditErrorCode.EDIT_BUSY,
                    "Customer already has an active Edit job in progress.",
                    details={"active_job_id": busy["job_id"]},
                    support_code=support_code,
                )

            job_id = "ejob_" + secrets.token_hex(8)
            # Persist job BEFORE dispatching to executor!
            conn.execute(
                """INSERT INTO edit_jobs
                   (job_id, lease_ref, project_id, customer_ref, account_ref, generation,
                    base_revision, context_id, operations_json, output_json, state, remote_id,
                    quarantined, support_code, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'accepted', ?, 0, ?, ?, ?)""",
                (
                    job_id,
                    lease["lease_ref"],
                    payload.project_id,
                    lease["customer_ref"],
                    lease["account_ref"],
                    int(lease["generation"]),
                    payload.base_revision,
                    payload.context_id,
                    json.dumps(norm_ops, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(norm_out, ensure_ascii=False, separators=(",", ":")),
                    job_id,
                    support_code,
                    now,
                    now,
                ),
            )
            resp = _envelope(
                binding=_binding_from_lease(lease),
                idempotency_key=req.idempotency_key,
                state=JobState.ACCEPTED.value,
                remote_id=job_id,
                data={
                    "job_id": job_id,
                    "project_id": payload.project_id,
                    "execution_account_ref": lease["account_ref"],
                    "generation": int(lease["generation"]),
                    "state": JobState.ACCEPTED.value,
                },
                support_code=support_code,
            )
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.SUBMIT_JOB.value,
                req.idempotency_key,
                digest,
                resp,
                202,
                now,
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                generation=int(lease["generation"]),
                result_generation=int(lease["generation"]),
                customer_ref=lease["customer_ref"],
            )
            self.store._audit(
                conn,
                actor=service_scope,
                action="submit_job",
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                customer_ref=lease["customer_ref"],
                support_code=support_code,
                to_state=JobState.ACCEPTED.value,
                detail={"job_id": job_id, "project_id": payload.project_id},
                now=now,
            )
            job_snapshot = {
                "job_id": job_id,
                "customer_ref": lease["customer_ref"],
                "account_ref": lease["account_ref"],
                "lease_ref": lease["lease_ref"],
                "generation": int(lease["generation"]),
                "project_id": payload.project_id,
                "thread_url": proj["muse_thread_url"],
                "context_id": payload.context_id,
                "operations": norm_ops,
                "output": norm_out,
                "asset_paths": owned_asset_paths,
                "context_payload": context_payload,
                "support_code": support_code,
            }

        # Schedule background execution after durable commit
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(self._run_job(job_snapshot))
            self._running_tasks[job_snapshot["job_id"]] = task
            task.add_done_callback(lambda _t, jid=job_snapshot["job_id"]: self._running_tasks.pop(jid, None))
        except RuntimeError:
            # No running loop (e.g. pure sync unit test); caller can run _run_job explicitly
            pass
        return resp

    def _assert_job_lease_valid(self, lease_ref: str, account_ref: str, start_generation: int) -> None:
        """Checked before upload, before submit, and before download/persist.

        Allows an in-flight job to complete cleanly on the SAME account if the
        SAME active lease was renewed (generation incremented), while IMMEDIATELY
        blocking if the lease expired, was suspended, or was released/revoked.
        """
        now = self._now()
        with self.store.read() as conn:
            lease = conn.execute("SELECT * FROM edit_leases WHERE lease_ref=?", (lease_ref,)).fetchone()
            if lease is None or lease["account_ref"] != account_ref:
                raise EditExecutionError(EditErrorCode.BINDING_MISMATCH.value, "Lease/account binding mismatch.", http_status=403)
            if lease["status"] != LeaseStatus.ACTIVE.value or (
                lease["expires_at"] is not None and now >= float(lease["expires_at"])
            ):
                raise EditExecutionError(
                    EditErrorCode.LEASE_EXPIRED.value,
                    "Lease expired or suspended mid-job; output quarantined for reconciliation.",
                    http_status=403,
                )
            if int(lease["generation"]) < start_generation:
                raise EditExecutionError(
                    EditErrorCode.BINDING_MISMATCH.value,
                    "Lease generation regressed unexpectedly.",
                    http_status=403,
                )

    async def _run_job(self, snap: dict[str, Any]) -> None:
        job_id = snap["job_id"]
        job_work_dir = self.work_dir / job_id
        job_work_dir.mkdir(parents=True, exist_ok=True)
        now = self._now()

        with self.store.transaction() as conn:
            conn.execute(
                "UPDATE edit_jobs SET state='running', updated_at=? WHERE job_id=? AND state='accepted'",
                (now, job_id),
            )

        muse_account = self.account_resolver(snap["account_ref"]) if self.account_resolver else None
        ctx = EditJobContext(
            job_id=job_id,
            customer_ref=snap["customer_ref"],
            account_ref=snap["account_ref"],
            lease_ref=snap["lease_ref"],
            generation=snap["generation"],
            project_id=snap["project_id"],
            thread_url=snap["thread_url"],
            operations=snap["operations"],
            output=snap["output"],
            asset_paths=snap["asset_paths"],
            output_dir=job_work_dir,
            context_payload=snap["context_payload"],
            assert_lease_valid=lambda: self._assert_job_lease_valid(
                snap["lease_ref"], snap["account_ref"], snap["generation"]
            ),
            muse_account=muse_account,
        )

        try:
            ctx.assert_lease_valid()
            result: EditExecutionResult = await self.executor.execute(ctx)
            # Re-verify lease & generation BEFORE publishing result
            ctx.assert_lease_valid()
            self._commit_job_success(snap, result)
        except asyncio.CancelledError:
            # Never fake cancelled on shutdown/disconnect; mark unknown if not explicitly confirmed
            with self.store.transaction() as conn:
                row = conn.execute("SELECT state FROM edit_jobs WHERE job_id=?", (job_id,)).fetchone()
                if row and row["state"] in ("accepted", "running"):
                    err = {"code": EditErrorCode.PROVIDER_UNCERTAIN.value, "message": "Job interrupted; reconciliation required."}
                    conn.execute(
                        "UPDATE edit_jobs SET state='unknown', error_json=?, updated_at=? WHERE job_id=?",
                        (json.dumps(err), self._now(), job_id),
                    )
            raise
        except EditExecutionError as exc:
            self._commit_job_error(snap, exc)
        except Exception as exc:
            self._commit_job_error(
                snap,
                EditExecutionError(
                    EditErrorCode.PROVIDER_UNCERTAIN.value,
                    f"Unexpected executor error: {type(exc).__name__}",
                    http_status=502,
                    uncertain=True,
                ),
            )
        finally:
            shutil.rmtree(job_work_dir, ignore_errors=True)

    def _commit_job_success(self, snap: dict[str, Any], result: EditExecutionResult) -> None:
        now = self._now()
        customer_ref = snap["customer_ref"]
        cust_dir = self.blobs_dir / _customer_dir_name(customer_ref)
        cust_dir.mkdir(parents=True, exist_ok=True)
        persisted_outputs: list[dict[str, Any]] = []

        # Copy verified outputs into customer's private blob store & account against 2 GB cap
        for art in result.outputs:
            dedup_hit, res_id = self.store.reserve_storage_space(
                customer_ref, art.sha256, art.size_bytes, now=now,
            )
            final_path = cust_dir / art.sha256
            try:
                if not (dedup_hit and final_path.is_file()):
                    shutil.copy2(art.path, final_path)
                with self.store.transaction() as conn:
                    if res_id:
                        conn.execute("DELETE FROM edit_storage_reservations WHERE reservation_id=?", (res_id,))
                        res_id = None
                    existing_blob = conn.execute(
                        "SELECT ref_count FROM edit_blobs WHERE customer_ref=? AND sha256=?",
                        (customer_ref, art.sha256),
                    ).fetchone()
                    if existing_blob is not None:
                        conn.execute(
                            "UPDATE edit_blobs SET ref_count = ref_count + 1 WHERE customer_ref=? AND sha256=?",
                            (customer_ref, art.sha256),
                        )
                    else:
                        conn.execute(
                            "INSERT INTO edit_blobs (customer_ref, sha256, bytes, storage_path, ref_count, created_at) "
                            "VALUES (?, ?, ?, ?, 1, ?)",
                            (customer_ref, art.sha256, art.size_bytes, str(final_path), now),
                        )
                    conn.execute(
                        """INSERT INTO edit_assets
                           (asset_id, project_id, lease_ref, customer_ref, kind, filename, content_type,
                            sha256, bytes, expires_at, source_job_id, quarantined, status, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'ACTIVE', ?)""",
                        (
                            art.asset_id,
                            snap["project_id"],
                            snap["lease_ref"],
                            customer_ref,
                            art.kind,
                            art.path.name,
                            art.mime,
                            art.sha256,
                            art.size_bytes,
                            now + self.storage_ttl_seconds,
                            snap["job_id"],
                            now,
                        ),
                    )
                persisted_outputs.append(art.to_dict())
            finally:
                if res_id:
                    self.store.release_storage_reservation(res_id)

        with self.store.transaction() as conn:
            conn.execute(
                "UPDATE edit_jobs SET state='succeeded', outputs_json=?, error_json=NULL, updated_at=? WHERE job_id=?",
                (json.dumps(persisted_outputs, separators=(",", ":")), now, snap["job_id"]),
            )
            conn.execute(
                "UPDATE edit_projects SET revision = revision + 1, muse_thread_url = COALESCE(?, muse_thread_url), updated_at=? "
                "WHERE project_id=?",
                (result.thread_url, now, snap["project_id"]),
            )
            if snap["context_id"]:
                conn.execute(
                    "UPDATE edit_contexts SET applied_at = COALESCE(applied_at, ?) WHERE context_id=?",
                    (now, snap["context_id"]),
                )
            self.store._audit(
                conn,
                actor="runtime",
                action="job_succeeded",
                account_ref=snap["account_ref"],
                lease_ref=snap["lease_ref"],
                customer_ref=customer_ref,
                support_code=snap["support_code"],
                from_state=JobState.RUNNING.value,
                to_state=JobState.SUCCEEDED.value,
                detail={"job_id": snap["job_id"], "outputs": len(persisted_outputs)},
                now=now,
            )

    def _commit_job_error(self, snap: dict[str, Any], exc: EditExecutionError) -> None:
        now = self._now()
        quarantined = 0
        if exc.code in (EditErrorCode.LEASE_EXPIRED.value, EditErrorCode.BINDING_MISMATCH.value):
            target_state = JobState.NEEDS_REVIEW.value
            quarantined = 1
        elif exc.uncertain or exc.code == EditErrorCode.PROVIDER_UNCERTAIN.value:
            target_state = JobState.UNKNOWN.value
        else:
            target_state = JobState.FAILED.value

        err_obj = {"code": exc.code, "message": exc.message}
        if exc.details:
            err_obj["details"] = exc.details

        with self.store.transaction() as conn:
            conn.execute(
                "UPDATE edit_jobs SET state=?, error_json=?, quarantined=?, updated_at=? WHERE job_id=?",
                (target_state, json.dumps(err_obj, ensure_ascii=False, separators=(",", ":")), quarantined, now, snap["job_id"]),
            )
            # Keep binding intact on AUTH_REQUIRED / QUOTA_EXHAUSTED; update health_state only
            if exc.code == EditErrorCode.AUTH_REQUIRED.value:
                conn.execute(
                    "UPDATE edit_accounts SET health_state='AUTH_REQUIRED', last_error=?, updated_at=? WHERE account_ref=?",
                    (exc.message[:300], now, snap["account_ref"]),
                )
            elif exc.code == EditErrorCode.QUOTA_EXHAUSTED.value:
                conn.execute(
                    "UPDATE edit_accounts SET health_state='QUOTA_EXHAUSTED', last_error=?, updated_at=? WHERE account_ref=?",
                    (exc.message[:300], now, snap["account_ref"]),
                )
            self.store._audit(
                conn,
                actor="runtime",
                action="job_failed",
                account_ref=snap["account_ref"],
                lease_ref=snap["lease_ref"],
                customer_ref=snap["customer_ref"],
                support_code=snap["support_code"],
                from_state=JobState.RUNNING.value,
                to_state=target_state,
                detail={"job_id": snap["job_id"], "error_code": exc.code, "quarantined": bool(quarantined)},
                now=now,
            )

    # ------------------------------------------------------------------ Lookup / Get / Cancel / Result
    def lookup(self, req: EnvelopeRequest, *, service_scope: str = "default") -> dict[str, Any]:
        """Read-only idempotency lookup with strict ownership & binding verification (never auto-resubmits)."""
        self._require_contract_version(req.contract_version)
        try:
            payload = LookupPayload.model_validate(req.payload)
        except ValidationError as exc:
            raise EditV1Error(
                EditErrorCode.INVALID_REQUEST,
                f"Invalid lookup payload: {exc}",
            ) from None
        op_name = payload.operation.value
        row = self.store.get_idempotency(service_scope, op_name, payload.idempotency_key)
        if row is None:
            if self.store.has_idempotency_in_other_scope(service_scope, op_name, payload.idempotency_key):
                raise EditV1Error(
                    EditErrorCode.BINDING_MISMATCH,
                    "Lookup denied: idempotency key belongs to another service scope.",
                )
            raise EditV1Error(
                EditErrorCode.NOT_FOUND,
                "No persisted record found for this operation and idempotency_key (not proof of non-acceptance on lost ACK).",
                details={"operation": op_name, "idempotency_key": payload.idempotency_key},
            )
        stored = json.loads(row["response_json"])

        if op_name in (EditOperation.RESERVE.value, EditOperation.GRANT_MANUAL.value):
            # Reserve / manual grant lookup: binding may be null, but service_scope + customer_ref/order_ref/grant_ref must match
            if row.get("service_scope") != service_scope:
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, f"{op_name} lookup service scope mismatch.")
            if payload.customer_ref is not None and payload.customer_ref != row.get("customer_ref"):
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, f"{op_name} lookup customer_ref mismatch.")
            if payload.order_ref is not None and payload.order_ref != row.get("order_ref"):
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, f"{op_name} lookup order_ref mismatch.")
            if payload.grant_ref is not None and payload.grant_ref != row.get("grant_ref"):
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, f"{op_name} lookup grant_ref mismatch.")
            if req.binding is not None:
                valid_gens = {g for g in (row.get("generation"), row.get("result_generation")) if g is not None}
                if (
                    req.binding.account_ref != row.get("account_ref")
                    or req.binding.lease_ref != row.get("lease_ref")
                    or req.binding.generation not in valid_gens
                ):
                    raise EditV1Error(EditErrorCode.BINDING_MISMATCH, f"{op_name} lookup binding mismatch.")
            return stored

        # All non-reserve operations MUST supply a binding matching account_ref, lease_ref, AND generation
        if req.binding is None:
            raise EditV1Error(
                EditErrorCode.BINDING_MISMATCH,
                f"Binding (account_ref, lease_ref, generation) is required to lookup '{op_name}'.",
            )
        valid_gens = {g for g in (row.get("generation"), row.get("result_generation")) if g is not None}
        if (
            req.binding.account_ref != row.get("account_ref")
            or req.binding.lease_ref != row.get("lease_ref")
            or req.binding.generation not in valid_gens
        ):
            raise EditV1Error(
                EditErrorCode.BINDING_MISMATCH,
                "Lookup binding does not match the recorded account_ref, lease_ref, and generation.",
            )
        return stored

    def get_job(self, binding: BindingRef, job_id: str) -> dict[str, Any]:
        now = self._now()
        with self.store.read() as conn:
            lease, _acc = self._verify_binding_tx(
                conn,
                binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value,),
                require_not_expired=True,
                now=now,
            )
            job = conn.execute("SELECT * FROM edit_jobs WHERE job_id=?", (job_id,)).fetchone()
            if job is None:
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Job '{job_id}' not found.")
            if job["customer_ref"] != lease["customer_ref"]:
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Job does not belong to this customer.")
        outputs = json.loads(job["outputs_json"]) if (job["outputs_json"] and not job["quarantined"]) else []
        error = json.loads(job["error_json"]) if job["error_json"] else None
        return _envelope(
            binding=_binding_from_lease(lease),
            state=job["state"],
            remote_id=job["job_id"],
            data={
                "job_id": job["job_id"],
                "project_id": job["project_id"],
                "state": job["state"],
                "execution_account_ref": job["account_ref"],
                "generation": int(job["generation"]),
                "outputs": outputs,
                "quarantined": bool(job["quarantined"]),
                "error": error,
            },
            error=error,
            support_code=job["support_code"],
        )

    async def cancel_job(self, req: EnvelopeRequest, job_id: str, *, service_scope: str = "default") -> dict[str, Any]:
        """Request job cancellation. ONLY reports ``cancelled`` when executor confirms it."""
        self._require_contract_version(req.contract_version)
        _payload = CancelPayload.model_validate(req.payload)
        now = self._now()
        digest = canonical_digest({"job_id": job_id, **req.payload})
        support_code = make_support_code()

        with self.store.read() as conn:
            if cached := self.store._check_idempotency_tx(
                conn, service_scope, EditOperation.CANCEL_JOB.value, req.idempotency_key, digest
            ):
                return cached
            lease, _acc = self._verify_binding_tx(
                conn,
                req.binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value,),
                require_not_expired=True,
                now=now,
            )
            job = conn.execute("SELECT * FROM edit_jobs WHERE job_id=?", (job_id,)).fetchone()
            if job is None:
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Job '{job_id}' not found.")
            if job["customer_ref"] != lease["customer_ref"]:
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Job does not belong to this customer.")
            current_state = job["state"]

        if current_state not in ACTIVE_JOB_STATES:
            resp = _envelope(
                binding=_binding_from_lease(lease),
                idempotency_key=req.idempotency_key,
                state=current_state,
                remote_id=job_id,
                data={"job_id": job_id, "state": current_state, "cancel_confirmed": current_state == JobState.CANCELLED.value},
                support_code=support_code,
            )
            with self.store.transaction() as conn:
                if cached := self.store._check_idempotency_tx(
                    conn, service_scope, EditOperation.CANCEL_JOB.value, req.idempotency_key, digest
                ):
                    return cached
                self.store._save_idempotency_tx(
                    conn,
                    service_scope,
                    EditOperation.CANCEL_JOB.value,
                    req.idempotency_key,
                    digest,
                    resp,
                    200,
                    now,
                    account_ref=lease["account_ref"],
                    lease_ref=lease["lease_ref"],
                    generation=int(lease["generation"]),
                    result_generation=int(lease["generation"]),
                    customer_ref=lease["customer_ref"],
                )
            return resp

        confirmed = await self.executor.cancel(job_id)
        if confirmed:
            running_task = self._running_tasks.get(job_id)
            if running_task and not running_task.done():
                running_task.cancel()
            with self.store.transaction() as conn:
                conn.execute(
                    "UPDATE edit_jobs SET state='cancelled', updated_at=? WHERE job_id=? AND state IN ('accepted','running','unknown')",
                    (now, job_id),
                )
            final_state = JobState.CANCELLED.value
        else:
            final_state = current_state

        resp = _envelope(
            binding=_binding_from_lease(lease),
            idempotency_key=req.idempotency_key,
            state=final_state,
            remote_id=job_id,
            data={"job_id": job_id, "state": final_state, "cancel_confirmed": bool(confirmed)},
            support_code=support_code,
        )
        with self.store.transaction() as conn:
            if cached := self.store._check_idempotency_tx(
                conn, service_scope, EditOperation.CANCEL_JOB.value, req.idempotency_key, digest
            ):
                return cached
            self.store._save_idempotency_tx(
                conn,
                service_scope,
                EditOperation.CANCEL_JOB.value,
                req.idempotency_key,
                digest,
                resp,
                200,
                now,
                account_ref=lease["account_ref"],
                lease_ref=lease["lease_ref"],
                generation=int(lease["generation"]),
                result_generation=int(lease["generation"]),
                customer_ref=lease["customer_ref"],
            )
        return resp

    def get_job_result(self, binding: BindingRef, job_id: str, asset_id: str) -> ResultStreamInfo:
        """Authorize and resolve a verified, non-quarantined job output for private streaming."""
        now = self._now()
        with self.store.read() as conn:
            lease, _acc = self._verify_binding_tx(
                conn,
                binding,
                allowed_statuses=(LeaseStatus.ACTIVE.value,),
                require_not_expired=True,
                now=now,
            )
            job = conn.execute("SELECT * FROM edit_jobs WHERE job_id=?", (job_id,)).fetchone()
            if job is None:
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Job '{job_id}' not found.")
            if job["customer_ref"] != lease["customer_ref"]:
                raise EditV1Error(EditErrorCode.BINDING_MISMATCH, "Job does not belong to this customer.")
            if job["quarantined"] or job["state"] != JobState.SUCCEEDED.value:
                raise EditV1Error(
                    EditErrorCode.LEASE_EXPIRED if job["quarantined"] else EditErrorCode.NOT_FOUND,
                    f"Job '{job_id}' result is not downloadable (state={job['state']}, quarantined={bool(job['quarantined'])}).",
                )
            asset = conn.execute(
                """SELECT a.*, b.storage_path
                   FROM edit_assets a
                   JOIN edit_blobs b ON b.customer_ref = a.customer_ref AND b.sha256 = a.sha256
                   WHERE a.asset_id=? AND a.source_job_id=? AND a.customer_ref=? AND a.status='ACTIVE' AND a.quarantined=0""",
                (asset_id, job_id, lease["customer_ref"]),
            ).fetchone()
            if asset is None:
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Output asset '{asset_id}' not found for job '{job_id}'.")
            if asset["expires_at"] is not None and now >= float(asset["expires_at"]):
                raise EditV1Error(
                    EditErrorCode.NOT_FOUND,
                    f"Output asset '{asset_id}' has expired; re-import from customer private storage.",
                    details={"expired": True},
                )
            path = Path(asset["storage_path"])
            if not path.is_file():
                raise EditV1Error(EditErrorCode.NOT_FOUND, "Persisted artifact file is missing from storage.")
            return ResultStreamInfo(
                path=path,
                mime=asset["content_type"],
                size_bytes=int(asset["bytes"]),
                sha256=asset["sha256"],
                filename=asset["filename"] or f"{asset_id}.mp4",
            )

    # ------------------------------------------------------------------ Admin / Reaper Passthroughs
    def admin_inventory(self) -> dict[str, Any]:
        return self.store.admin_inventory()

    def admin_audit_logs(self, *, limit: int = 100, account_ref: str | None = None) -> list[dict[str, Any]]:
        return self.store.admin_audit_logs(limit=limit, account_ref=account_ref)

    def reaper_tick(self, *, now: float | None = None) -> dict[str, int]:
        return self.store.reaper_tick(now=now if now is not None else self._now())

    async def reset_and_verify_clean_account(self, account_ref: str) -> dict[str, Any]:
        """Run QUARANTINED -> CLEANING -> executor.reset_and_verify_clean -> VERIFIED_CLEAN -> AVAILABLE."""
        acc = self.store.get_account(account_ref)
        if acc is None:
            raise EditV1Error(EditErrorCode.NOT_FOUND, f"Dedicated account '{account_ref}' not found.")
        cur = acc["lifecycle_state"]
        if cur == LifecycleState.QUARANTINED.value:
            self.store.transition_cleanup(account_ref, LifecycleState.CLEANING, actor="admin")
        elif cur != LifecycleState.CLEANING.value:
            raise EditV1Error(
                EditErrorCode.INVALID_REQUEST,
                f"Account '{account_ref}' must be QUARANTINED or CLEANING to run reset-clean (current={cur}).",
            )

        reset_fn = getattr(self.executor, "reset_and_verify_clean", None)
        if not callable(reset_fn):
            self.store.transition_cleanup(
                account_ref,
                LifecycleState.QUARANTINED,
                error_message="Active executor does not implement reset_and_verify_clean.",
                actor="admin",
            )
            raise EditV1Error(
                EditErrorCode.CLEANUP_FAILED,
                "Active executor does not implement reset_and_verify_clean.",
            )

        muse_acc = self.account_resolver(account_ref) if self.account_resolver else None
        target_arg = muse_acc if muse_acc is not None else account_ref
        try:
            verified, proof = await reset_fn(target_arg)
        except Exception as exc:
            self.store.transition_cleanup(
                account_ref,
                LifecycleState.QUARANTINED,
                error_message=f"Reset Muse failed: {exc}",
                actor="admin",
            )
            raise EditV1Error(
                EditErrorCode.CLEANUP_FAILED,
                f"Reset Muse & verification failed: {exc}",
            ) from None

        if not verified:
            self.store.transition_cleanup(
                account_ref,
                LifecycleState.QUARANTINED,
                error_message=str((proof or {}).get("reason") or "Independent clean verification returned False."),
                actor="admin",
            )
            raise EditV1Error(
                EditErrorCode.CLEANUP_FAILED,
                "Account failed independent clean verification and remains QUARANTINED (CLEANUP_FAILED).",
                details={"clean_proof": proof},
            )

        self.store.transition_cleanup(
            account_ref,
            LifecycleState.VERIFIED_CLEAN,
            clean_proof=proof or {"verified": True},
            actor="admin",
        )
        final_acc = self.store.transition_cleanup(
            account_ref,
            LifecycleState.AVAILABLE,
            actor="admin",
        )
        return {"account": final_acc, "verified": True, "clean_proof": proof}
