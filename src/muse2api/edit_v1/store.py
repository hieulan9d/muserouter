"""SQLite WAL durable store for Muse Edit V1 (ME-1.0).

All state transitions, 1:1 lease constraints, 2 GB per-customer storage
accounting, single-active-job enforcement, and idempotency records execute
inside serialized ``BEGIN IMMEDIATE`` transactions.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .models import (
    ACTIVE_JOB_STATES,
    GRACE_SECONDS,
    STORAGE_LIMIT_BYTES,
    EditErrorCode,
    EditV1Error,
    HealthState,
    JobState,
    LeaseStatus,
    LifecycleState,
    make_support_code,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS edit_accounts (
    account_ref        TEXT PRIMARY KEY,
    label              TEXT NOT NULL DEFAULT '',
    proxy_id           TEXT NOT NULL DEFAULT '',
    lifecycle_state    TEXT NOT NULL CHECK (lifecycle_state IN (
        'AVAILABLE','RESERVED','ACTIVE','EXPIRED_GRACE',
        'QUARANTINED','CLEANING','VERIFIED_CLEAN'
    )),
    health_state       TEXT NOT NULL DEFAULT 'OK' CHECK (health_state IN (
        'OK','AUTH_REQUIRED','ACCOUNT_ERROR','CLEANUP_FAILED','QUOTA_EXHAUSTED','SUSPENDED'
    )),
    generation         INTEGER NOT NULL DEFAULT 1,
    quota_json         TEXT,
    plan_expires_at    REAL,
    clean_verified_at  REAL,
    clean_proof_json   TEXT,
    last_error         TEXT,
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS edit_leases (
    lease_ref          TEXT PRIMARY KEY,
    account_ref        TEXT NOT NULL REFERENCES edit_accounts(account_ref),
    customer_ref       TEXT NOT NULL,
    status             TEXT NOT NULL CHECK (status IN (
        'RESERVED','ACTIVE','EXPIRED_GRACE','REVOKED','RELEASED'
    )),
    generation         INTEGER NOT NULL DEFAULT 1,
    version            INTEGER NOT NULL DEFAULT 1,
    ever_activated     INTEGER NOT NULL DEFAULT 0,
    grant_type         TEXT NOT NULL DEFAULT 'payos_auto',
    grant_ref          TEXT,
    grant_reason       TEXT,
    granted_by         TEXT,
    order_ref          TEXT,
    receipt_ref        TEXT,
    hold_until         REAL,
    expires_at         REAL,
    grace_until        REAL,
    activated_at       REAL,
    revoked_at         REAL,
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_edit_leases_live_account
    ON edit_leases(account_ref)
    WHERE status IN ('RESERVED','ACTIVE','EXPIRED_GRACE');

CREATE UNIQUE INDEX IF NOT EXISTS uq_edit_leases_live_customer
    ON edit_leases(customer_ref)
    WHERE status IN ('RESERVED','ACTIVE','EXPIRED_GRACE');

CREATE TABLE IF NOT EXISTS edit_projects (
    project_id         TEXT PRIMARY KEY,
    lease_ref          TEXT NOT NULL REFERENCES edit_leases(lease_ref),
    customer_ref       TEXT NOT NULL,
    account_ref        TEXT NOT NULL REFERENCES edit_accounts(account_ref),
    project_ref        TEXT NOT NULL,
    title              TEXT NOT NULL DEFAULT '',
    revision           INTEGER NOT NULL DEFAULT 1,
    muse_thread_url    TEXT,
    status             TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','DELETED')),
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_edit_projects_customer
    ON edit_projects(customer_ref, status);

CREATE TABLE IF NOT EXISTS edit_blobs (
    customer_ref       TEXT NOT NULL,
    sha256             TEXT NOT NULL,
    bytes              INTEGER NOT NULL CHECK (bytes >= 0),
    storage_path       TEXT NOT NULL,
    ref_count          INTEGER NOT NULL DEFAULT 1 CHECK (ref_count >= 0),
    created_at         REAL NOT NULL,
    PRIMARY KEY (customer_ref, sha256)
);

CREATE TABLE IF NOT EXISTS edit_storage_reservations (
    reservation_id     TEXT PRIMARY KEY,
    customer_ref       TEXT NOT NULL,
    bytes              INTEGER NOT NULL CHECK (bytes >= 0),
    created_at         REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_edit_storage_res_customer
    ON edit_storage_reservations(customer_ref);

CREATE TABLE IF NOT EXISTS edit_assets (
    asset_id           TEXT PRIMARY KEY,
    project_id         TEXT NOT NULL REFERENCES edit_projects(project_id),
    lease_ref          TEXT NOT NULL REFERENCES edit_leases(lease_ref),
    customer_ref       TEXT NOT NULL,
    kind               TEXT NOT NULL,
    filename           TEXT NOT NULL DEFAULT '',
    content_type       TEXT NOT NULL DEFAULT 'application/octet-stream',
    sha256             TEXT NOT NULL,
    bytes              INTEGER NOT NULL CHECK (bytes >= 0),
    expires_at         REAL,
    source_job_id      TEXT,
    quarantined        INTEGER NOT NULL DEFAULT 0,
    status             TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','DELETED')),
    created_at         REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_edit_assets_project
    ON edit_assets(project_id, status);

CREATE INDEX IF NOT EXISTS idx_edit_assets_customer_sha
    ON edit_assets(customer_ref, sha256, status);

CREATE TABLE IF NOT EXISTS edit_contexts (
    context_id            TEXT PRIMARY KEY,
    project_id            TEXT NOT NULL REFERENCES edit_projects(project_id),
    customer_ref          TEXT NOT NULL,
    skill_revision        TEXT NOT NULL,
    preferences_revision  TEXT NOT NULL DEFAULT '',
    context_digest        TEXT NOT NULL,
    context_json          TEXT NOT NULL,
    received_at           REAL NOT NULL,
    applied_at            REAL
);

CREATE INDEX IF NOT EXISTS idx_edit_contexts_project
    ON edit_contexts(project_id, received_at DESC);

CREATE TABLE IF NOT EXISTS edit_jobs (
    job_id             TEXT PRIMARY KEY,
    lease_ref          TEXT NOT NULL REFERENCES edit_leases(lease_ref),
    project_id         TEXT NOT NULL REFERENCES edit_projects(project_id),
    customer_ref       TEXT NOT NULL,
    account_ref        TEXT NOT NULL REFERENCES edit_accounts(account_ref),
    generation         INTEGER NOT NULL,
    base_revision      INTEGER NOT NULL DEFAULT 1,
    context_id         TEXT,
    operations_json    TEXT NOT NULL,
    output_json        TEXT NOT NULL,
    state              TEXT NOT NULL CHECK (state IN (
        'accepted','running','succeeded','failed','cancelled','unknown','needs_review'
    )),
    remote_id          TEXT,
    outputs_json       TEXT,
    error_json         TEXT,
    quarantined        INTEGER NOT NULL DEFAULT 0,
    support_code       TEXT NOT NULL,
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_edit_jobs_one_active_per_customer
    ON edit_jobs(customer_ref)
    WHERE state IN ('accepted','running','unknown');

CREATE INDEX IF NOT EXISTS idx_edit_jobs_project
    ON edit_jobs(project_id, created_at DESC);

CREATE TABLE IF NOT EXISTS edit_idempotency (
    service_scope      TEXT NOT NULL,
    operation          TEXT NOT NULL,
    idempotency_key    TEXT NOT NULL,
    request_digest     TEXT NOT NULL,
    response_json      TEXT NOT NULL,
    status_code        INTEGER NOT NULL DEFAULT 200,
    account_ref        TEXT,
    lease_ref          TEXT,
    generation         INTEGER,
    result_generation  INTEGER,
    customer_ref       TEXT,
    order_ref          TEXT,
    grant_ref          TEXT,
    created_at         REAL NOT NULL,
    PRIMARY KEY (service_scope, operation, idempotency_key)
);

CREATE TABLE IF NOT EXISTS edit_audit_log (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                 REAL NOT NULL,
    actor              TEXT NOT NULL,
    action             TEXT NOT NULL,
    account_ref        TEXT,
    lease_ref          TEXT,
    customer_ref       TEXT,
    support_code       TEXT NOT NULL,
    from_state         TEXT,
    to_state           TEXT,
    detail_json        TEXT
);

CREATE INDEX IF NOT EXISTS idx_edit_audit_ts ON edit_audit_log(ts DESC);
"""


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _mask_ref(value: str | None) -> str | None:
    if not value:
        return value
    if len(value) <= 6:
        return "***"
    return f"{value[:3]}...{value[-3:]}"


class EditV1Store:
    """Thread-safe SQLite WAL persistence layer for Dedicated Edit V1."""

    def __init__(self, db_path: Path, *, storage_limit_bytes: int = STORAGE_LIMIT_BYTES) -> None:
        self.db_path = Path(db_path)
        self.storage_limit_bytes = storage_limit_bytes
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    def open(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is not None:
                return self._conn
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(
                str(self.db_path),
                check_same_thread=False,
                isolation_level=None,
                timeout=10.0,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.executescript(_SCHEMA)
            # Safe migration for existing staging DBs created before Group 4 columns
            have_cols = {r[1] for r in conn.execute("PRAGMA table_info(edit_idempotency)").fetchall()}
            for col, col_type in (
                ("account_ref", "TEXT"),
                ("lease_ref", "TEXT"),
                ("generation", "INTEGER"),
                ("result_generation", "INTEGER"),
                ("customer_ref", "TEXT"),
                ("order_ref", "TEXT"),
                ("grant_ref", "TEXT"),
            ):
                if col not in have_cols:
                    conn.execute(f"ALTER TABLE edit_idempotency ADD COLUMN {col} {col_type}")
            have_lease_cols = {r[1] for r in conn.execute("PRAGMA table_info(edit_leases)").fetchall()}
            for col, col_type in (
                ("grant_type", "TEXT NOT NULL DEFAULT 'payos_auto'"),
                ("grant_ref", "TEXT"),
                ("grant_reason", "TEXT"),
                ("granted_by", "TEXT"),
            ):
                if col not in have_lease_cols:
                    conn.execute(f"ALTER TABLE edit_leases ADD COLUMN {col} {col_type}")
            self._conn = conn
            return conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Acquire the process lock and a SQLite ``BEGIN IMMEDIATE`` write transaction."""
        with self._lock:
            conn = self.open()
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            yield self.open()

    # ------------------------------------------------------------------ Audit
    def _audit(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str,
        action: str,
        support_code: str | None = None,
        account_ref: str | None = None,
        lease_ref: str | None = None,
        customer_ref: str | None = None,
        from_state: str | None = None,
        to_state: str | None = None,
        detail: dict[str, Any] | None = None,
        now: float | None = None,
    ) -> str:
        code = support_code or make_support_code()
        # Never log raw cookies, secrets, or unmasked personal data
        safe_detail = {}
        for k, v in (detail or {}).items():
            kl = k.lower()
            if any(bad in kl for bad in ("cookie", "password", "secret", "token", "auth", "key")):
                continue
            safe_detail[k] = v
        conn.execute(
            """INSERT INTO edit_audit_log
               (ts, actor, action, account_ref, lease_ref, customer_ref, support_code, from_state, to_state, detail_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                now if now is not None else time.time(),
                actor,
                action,
                account_ref,
                lease_ref,
                _mask_ref(customer_ref),
                code,
                from_state,
                to_state,
                json.dumps(safe_detail, ensure_ascii=False, separators=(",", ":")) if safe_detail else None,
            ),
        )
        return code

    # ------------------------------------------------------------------ Startup Reconciliation
    def reconcile_on_startup(self, *, now: float | None = None) -> dict[str, int]:
        """Mark interrupted accepted/running jobs as ``unknown`` (never auto-resubmit) and clear stale reservations."""
        ts = now if now is not None else time.time()
        with self.transaction() as conn:
            res_cur = conn.execute("DELETE FROM edit_storage_reservations")
            rows = conn.execute(
                "SELECT job_id, account_ref, lease_ref, customer_ref, state, support_code FROM edit_jobs "
                "WHERE state IN ('accepted', 'running')"
            ).fetchall()
            err = json.dumps(
                {
                    "code": EditErrorCode.PROVIDER_UNCERTAIN.value,
                    "message": "Server restarted while job was in flight; reconciliation required.",
                },
                separators=(",", ":"),
            )
            for row in rows:
                conn.execute(
                    "UPDATE edit_jobs SET state='unknown', error_json=?, updated_at=? WHERE job_id=?",
                    (err, ts, row["job_id"]),
                )
                self._audit(
                    conn,
                    actor="startup",
                    action="job_interrupted",
                    account_ref=row["account_ref"],
                    lease_ref=row["lease_ref"],
                    customer_ref=row["customer_ref"],
                    support_code=row["support_code"],
                    from_state=row["state"],
                    to_state=JobState.UNKNOWN.value,
                    detail={"job_id": row["job_id"]},
                    now=ts,
                )
            return {
                "interrupted_jobs": len(rows),
                "cleared_storage_reservations": res_cur.rowcount,
            }

    # ------------------------------------------------------------------ Idempotency
    def get_idempotency(
        self,
        service_scope: str,
        operation: str,
        idempotency_key: str,
    ) -> dict[str, Any] | None:
        with self.read() as conn:
            row = conn.execute(
                "SELECT * FROM edit_idempotency WHERE service_scope=? AND operation=? AND idempotency_key=?",
                (service_scope, operation, idempotency_key),
            ).fetchone()
            return _row_dict(row)

    def has_idempotency_in_other_scope(
        self,
        service_scope: str,
        operation: str,
        idempotency_key: str,
    ) -> bool:
        with self.read() as conn:
            row = conn.execute(
                "SELECT 1 FROM edit_idempotency WHERE service_scope!=? AND operation=? AND idempotency_key=? LIMIT 1",
                (service_scope, operation, idempotency_key),
            ).fetchone()
            return row is not None

    def _check_idempotency_tx(
        self,
        conn: sqlite3.Connection,
        service_scope: str,
        operation: str,
        idempotency_key: str,
        request_digest: str,
    ) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT request_digest, response_json, status_code FROM edit_idempotency "
            "WHERE service_scope=? AND operation=? AND idempotency_key=?",
            (service_scope, operation, idempotency_key),
        ).fetchone()
        if row is None:
            return None
        if row["request_digest"] != request_digest:
            raise EditV1Error(
                EditErrorCode.IDEMPOTENCY_CONFLICT,
                f"Idempotency key '{idempotency_key}' for '{operation}' was already used with a different payload.",
                details={"operation": operation, "idempotency_key": idempotency_key},
            )
        return json.loads(row["response_json"])

    def _save_idempotency_tx(
        self,
        conn: sqlite3.Connection,
        service_scope: str,
        operation: str,
        idempotency_key: str,
        request_digest: str,
        response: dict[str, Any],
        status_code: int = 200,
        now: float | None = None,
        *,
        account_ref: str | None = None,
        lease_ref: str | None = None,
        generation: int | None = None,
        result_generation: int | None = None,
        customer_ref: str | None = None,
        order_ref: str | None = None,
        grant_ref: str | None = None,
    ) -> None:
        resp_binding = response.get("binding") if isinstance(response, dict) else None
        if isinstance(resp_binding, dict):
            account_ref = account_ref or resp_binding.get("account_ref")
            lease_ref = lease_ref or resp_binding.get("lease_ref")
            if result_generation is None and resp_binding.get("generation") is not None:
                result_generation = int(resp_binding["generation"])
        if generation is None:
            generation = result_generation
        conn.execute(
            """INSERT INTO edit_idempotency
               (service_scope, operation, idempotency_key, request_digest, response_json, status_code,
                account_ref, lease_ref, generation, result_generation, customer_ref, order_ref, grant_ref, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                service_scope,
                operation,
                idempotency_key,
                request_digest,
                json.dumps(response, ensure_ascii=False, separators=(",", ":")),
                status_code,
                account_ref,
                lease_ref,
                generation,
                result_generation,
                customer_ref,
                order_ref,
                grant_ref,
                now if now is not None else time.time(),
            ),
        )

    # ------------------------------------------------------------------ Accounts (Admin / Inventory)
    def register_account(
        self,
        account_ref: str,
        *,
        label: str = "",
        proxy_id: str = "",
        lifecycle_state: LifecycleState = LifecycleState.AVAILABLE,
        health_state: HealthState = HealthState.OK,
        clean_verified: bool = True,
        plan_expires_at: float | None = None,
        quota: dict[str, Any] | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = now if now is not None else time.time()
        clean_ts = ts if (clean_verified and lifecycle_state in (LifecycleState.AVAILABLE, LifecycleState.VERIFIED_CLEAN)) else None
        clean_proof = json.dumps({"method": "initial_provisioning", "verified_at": ts}) if clean_ts else None
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO edit_accounts
                   (account_ref, label, proxy_id, lifecycle_state, health_state, generation,
                    quota_json, plan_expires_at, clean_verified_at, clean_proof_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(account_ref) DO UPDATE SET
                    label=excluded.label,
                    proxy_id=excluded.proxy_id,
                    plan_expires_at=COALESCE(excluded.plan_expires_at, edit_accounts.plan_expires_at),
                    quota_json=COALESCE(excluded.quota_json, edit_accounts.quota_json),
                    updated_at=excluded.updated_at""",
                (
                    account_ref,
                    label,
                    proxy_id,
                    lifecycle_state.value,
                    health_state.value,
                    json.dumps(quota) if quota is not None else None,
                    plan_expires_at,
                    clean_ts,
                    clean_proof,
                    ts,
                    ts,
                ),
            )
            self._audit(
                conn,
                actor="admin",
                action="register_account",
                account_ref=account_ref,
                to_state=lifecycle_state.value,
                detail={"health_state": health_state.value, "clean_verified": bool(clean_ts)},
                now=ts,
            )
            row = conn.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
            return dict(row)

    def get_account(self, account_ref: str) -> dict[str, Any] | None:
        with self.read() as conn:
            return _row_dict(
                conn.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
            )

    def set_account_health(
        self,
        account_ref: str,
        health_state: HealthState,
        *,
        last_error: str | None = None,
        quota: dict[str, Any] | None = None,
        actor: str = "admin",
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = now if now is not None else time.time()
        with self.transaction() as conn:
            acc = conn.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
            if acc is None:
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Dedicated account '{account_ref}' not found.")
            prev = acc["health_state"]
            conn.execute(
                "UPDATE edit_accounts SET health_state=?, last_error=?, quota_json=COALESCE(?, quota_json), updated_at=? "
                "WHERE account_ref=?",
                (health_state.value, last_error, json.dumps(quota) if quota is not None else None, ts, account_ref),
            )
            self._audit(
                conn,
                actor=actor,
                action="health_change",
                account_ref=account_ref,
                from_state=prev,
                to_state=health_state.value,
                detail={"last_error": (last_error or "")[:200]},
                now=ts,
            )
            return dict(conn.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone())

    def transition_cleanup(
        self,
        account_ref: str,
        target: LifecycleState,
        *,
        clean_proof: dict[str, Any] | str | None = None,
        error_message: str | None = None,
        actor: str = "admin",
        now: float | None = None,
    ) -> dict[str, Any]:
        """Controlled cleanup transitions: QUARANTINED -> CLEANING -> VERIFIED_CLEAN -> AVAILABLE (or CLEANUP_FAILED)."""
        ts = now if now is not None else time.time()
        allowed: dict[tuple[str, str], bool] = {
            (LifecycleState.QUARANTINED.value, LifecycleState.CLEANING.value): True,
            (LifecycleState.CLEANING.value, LifecycleState.VERIFIED_CLEAN.value): True,
            (LifecycleState.CLEANING.value, LifecycleState.QUARANTINED.value): True,  # on CLEANUP_FAILED
            (LifecycleState.VERIFIED_CLEAN.value, LifecycleState.AVAILABLE.value): True,
        }
        with self.transaction() as conn:
            acc = conn.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
            if acc is None:
                raise EditV1Error(EditErrorCode.NOT_FOUND, f"Dedicated account '{account_ref}' not found.")
            cur = acc["lifecycle_state"]
            if (cur, target.value) not in allowed:
                raise EditV1Error(
                    EditErrorCode.INVALID_REQUEST,
                    f"Illegal lifecycle transition {cur} -> {target.value}.",
                )
            if target == LifecycleState.AVAILABLE:
                if acc["health_state"] != HealthState.OK.value or acc["clean_verified_at"] is None:
                    raise EditV1Error(
                        EditErrorCode.CLEANUP_FAILED,
                        "Account cannot become AVAILABLE without VERIFIED_CLEAN proof and OK health.",
                    )
            if target == LifecycleState.VERIFIED_CLEAN:
                if not clean_proof:
                    raise EditV1Error(
                        EditErrorCode.CLEANUP_FAILED,
                        "clean_proof is required to transition to VERIFIED_CLEAN.",
                    )
                proof_obj = {"note": clean_proof, "verified_at": ts} if isinstance(clean_proof, str) else clean_proof
                conn.execute(
                    "UPDATE edit_accounts SET lifecycle_state=?, health_state='OK', clean_verified_at=?, "
                    "clean_proof_json=?, last_error=NULL, updated_at=? WHERE account_ref=?",
                    (target.value, ts, json.dumps(proof_obj, separators=(",", ":")), ts, account_ref),
                )
            elif target == LifecycleState.QUARANTINED and cur == LifecycleState.CLEANING:
                conn.execute(
                    "UPDATE edit_accounts SET lifecycle_state='QUARANTINED', health_state='CLEANUP_FAILED', "
                    "clean_verified_at=NULL, clean_proof_json=NULL, last_error=?, updated_at=? WHERE account_ref=?",
                    (error_message or "Cleanup verification failed", ts, account_ref),
                )
            else:
                conn.execute(
                    "UPDATE edit_accounts SET lifecycle_state=?, updated_at=? WHERE account_ref=?",
                    (target.value, ts, account_ref),
                )
            self._audit(
                conn,
                actor=actor,
                action="lifecycle_transition",
                account_ref=account_ref,
                from_state=cur,
                to_state=target.value,
                detail={"error": error_message} if error_message else {"verified": target == LifecycleState.VERIFIED_CLEAN},
                now=ts,
            )
            return dict(conn.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone())

    def count_available_accounts(self) -> int:
        with self.read() as conn:
            row = conn.execute(
                """SELECT COUNT(*) AS c FROM edit_accounts a
                   WHERE a.lifecycle_state = 'AVAILABLE'
                     AND a.health_state = 'OK'
                     AND a.clean_verified_at IS NOT NULL
                     AND NOT EXISTS (
                         SELECT 1 FROM edit_leases l
                         WHERE l.account_ref = a.account_ref
                           AND l.status IN ('RESERVED','ACTIVE','EXPIRED_GRACE')
                     )"""
            ).fetchone()
            return int(row["c"]) if row else 0

    def admin_inventory(self) -> dict[str, Any]:
        with self.read() as conn:
            accounts = [dict(r) for r in conn.execute("SELECT * FROM edit_accounts ORDER BY created_at ASC").fetchall()]
            leases = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM edit_leases WHERE status IN ('RESERVED','ACTIVE','EXPIRED_GRACE')"
                ).fetchall()
            ]
            active_jobs = {
                r["customer_ref"]: r["job_id"]
                for r in conn.execute(
                    "SELECT customer_ref, job_id FROM edit_jobs WHERE state IN ('accepted','running','unknown')"
                ).fetchall()
            }
        lease_by_acc = {l["account_ref"]: l for l in leases}
        by_lifecycle: dict[str, int] = {s.value: 0 for s in LifecycleState}
        by_health: dict[str, int] = {h.value: 0 for h in HealthState}
        items = []
        for acc in accounts:
            by_lifecycle[acc["lifecycle_state"]] = by_lifecycle.get(acc["lifecycle_state"], 0) + 1
            by_health[acc["health_state"]] = by_health.get(acc["health_state"], 0) + 1
            lease = lease_by_acc.get(acc["account_ref"])
            items.append({
                "account_ref": acc["account_ref"],
                "label": acc["label"],
                "lifecycle_state": acc["lifecycle_state"],
                "health_state": acc["health_state"],
                "generation": acc["generation"],
                "clean_verified": acc["clean_verified_at"] is not None,
                "plan_expires_at": acc["plan_expires_at"],
                "quota": json.loads(acc["quota_json"]) if acc["quota_json"] else None,
                "last_error": acc["last_error"],
                "lease": (
                    {
                        "lease_ref": lease["lease_ref"],
                        "customer_ref_masked": _mask_ref(lease["customer_ref"]),
                        "status": lease["status"],
                        "version": lease["version"],
                        "generation": lease["generation"],
                        "hold_until": lease["hold_until"],
                        "expires_at": lease["expires_at"],
                        "grace_until": lease["grace_until"],
                        "active_job_id": active_jobs.get(lease["customer_ref"]),
                    }
                    if lease
                    else None
                ),
            })
        return {
            "total": len(accounts),
            "available_ready": self.count_available_accounts(),
            "by_lifecycle": by_lifecycle,
            "by_health": by_health,
            "accounts": items,
        }

    def admin_audit_logs(self, *, limit: int = 100, account_ref: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(500, limit))
        with self.read() as conn:
            if account_ref:
                rows = conn.execute(
                    "SELECT * FROM edit_audit_log WHERE account_ref=? ORDER BY id DESC LIMIT ?",
                    (account_ref, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM edit_audit_log ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("detail_json"):
                d["detail"] = json.loads(d.pop("detail_json"))
            else:
                d.pop("detail_json", None)
                d["detail"] = None
            out.append(d)
        return out

    # ------------------------------------------------------------------ Storage Accounting (2 GB / customer)
    def customer_storage_usage(self, customer_ref: str) -> dict[str, int]:
        with self.read() as conn:
            return self._customer_storage_usage_tx(conn, customer_ref)

    def _customer_storage_usage_tx(self, conn: sqlite3.Connection, customer_ref: str) -> dict[str, int]:
        blob_row = conn.execute(
            "SELECT COALESCE(SUM(bytes), 0) AS b FROM edit_blobs WHERE customer_ref=? AND ref_count > 0",
            (customer_ref,),
        ).fetchone()
        res_row = conn.execute(
            "SELECT COALESCE(SUM(bytes), 0) AS b FROM edit_storage_reservations WHERE customer_ref=?",
            (customer_ref,),
        ).fetchone()
        used = int(blob_row["b"]) + int(res_row["b"])
        return {
            "bytes_used": used,
            "bytes_limit": self.storage_limit_bytes,
            "bytes_available": max(0, self.storage_limit_bytes - used),
        }

    def reserve_storage_space(
        self,
        customer_ref: str,
        sha256: str | None,
        bytes_requested: int,
        *,
        now: float | None = None,
    ) -> tuple[bool, str | None]:
        """Atomically reserve storage space BEFORE writing bytes to disk.

        Returns ``(dedup_hit, reservation_id)``. If the same customer already owns
        an active blob with ``sha256``, ``dedup_hit`` is True and 0 bytes are charged.
        """
        if bytes_requested < 0:
            raise EditV1Error(EditErrorCode.INVALID_REQUEST, "bytes_requested must be >= 0.")
        ts = now if now is not None else time.time()
        with self.transaction() as conn:
            if sha256:
                existing = conn.execute(
                    "SELECT bytes, ref_count FROM edit_blobs WHERE customer_ref=? AND sha256=? AND ref_count > 0",
                    (customer_ref, sha256),
                ).fetchone()
                if existing is not None:
                    return True, None
            usage = self._customer_storage_usage_tx(conn, customer_ref)
            if usage["bytes_used"] + bytes_requested > self.storage_limit_bytes:
                to_free = (usage["bytes_used"] + bytes_requested) - self.storage_limit_bytes
                raise EditV1Error(
                    EditErrorCode.STORAGE_FULL,
                    f"Customer storage limit ({self.storage_limit_bytes} bytes) exceeded; free at least {to_free} bytes.",
                    details={
                        "bytes_limit": self.storage_limit_bytes,
                        "bytes_used": usage["bytes_used"],
                        "bytes_requested": bytes_requested,
                        "bytes_needed": bytes_requested,
                        "bytes_to_free": to_free,
                    },
                )
            res_id = "sres_" + secrets.token_hex(8)
            conn.execute(
                "INSERT INTO edit_storage_reservations (reservation_id, customer_ref, bytes, created_at) VALUES (?, ?, ?, ?)",
                (res_id, customer_ref, bytes_requested, ts),
            )
            return False, res_id

    def release_storage_reservation(self, reservation_id: str | None) -> None:
        if not reservation_id:
            return
        with self.transaction() as conn:
            conn.execute("DELETE FROM edit_storage_reservations WHERE reservation_id=?", (reservation_id,))

    # ------------------------------------------------------------------ Reaper
    def reaper_tick(self, *, now: float | None = None) -> dict[str, int]:
        """Expire overdue RESERVED holds, lock expired ACTIVE leases into EXPIRED_GRACE, and quarantine after 7d grace."""
        ts = now if now is not None else time.time()
        released_holds = 0
        expired_to_grace = 0
        grace_to_quarantine = 0
        with self.transaction() as conn:
            # 1. Release expired RESERVED holds (never activated -> directly back to AVAILABLE)
            holds = conn.execute(
                "SELECT * FROM edit_leases WHERE status='RESERVED' AND hold_until IS NOT NULL AND hold_until <= ?",
                (ts,),
            ).fetchall()
            for lease in holds:
                new_gen = int(lease["generation"]) + 1
                conn.execute(
                    "UPDATE edit_leases SET status='RELEASED', generation=?, version=version+1, updated_at=? WHERE lease_ref=?",
                    (new_gen, ts, lease["lease_ref"]),
                )
                target_state = (
                    LifecycleState.AVAILABLE.value
                    if lease["ever_activated"] == 0
                    else LifecycleState.QUARANTINED.value
                )
                conn.execute(
                    "UPDATE edit_accounts SET lifecycle_state=?, generation=?, updated_at=? WHERE account_ref=?",
                    (target_state, new_gen, ts, lease["account_ref"]),
                )
                self._audit(
                    conn,
                    actor="reaper",
                    action="reserve_expired",
                    account_ref=lease["account_ref"],
                    lease_ref=lease["lease_ref"],
                    customer_ref=lease["customer_ref"],
                    from_state=LifecycleState.RESERVED.value,
                    to_state=target_state,
                    now=ts,
                )
                released_holds += 1

            # 2. ACTIVE -> EXPIRED_GRACE at expires_at UTC
            expired = conn.execute(
                "SELECT * FROM edit_leases WHERE status='ACTIVE' AND expires_at IS NOT NULL AND expires_at <= ?",
                (ts,),
            ).fetchall()
            for lease in expired:
                grace_until = lease["grace_until"] or (float(lease["expires_at"]) + GRACE_SECONDS)
                conn.execute(
                    "UPDATE edit_leases SET status='EXPIRED_GRACE', grace_until=?, version=version+1, updated_at=? "
                    "WHERE lease_ref=?",
                    (grace_until, ts, lease["lease_ref"]),
                )
                conn.execute(
                    "UPDATE edit_accounts SET lifecycle_state='EXPIRED_GRACE', updated_at=? WHERE account_ref=?",
                    (ts, lease["account_ref"]),
                )
                self._audit(
                    conn,
                    actor="reaper",
                    action="lease_expired",
                    account_ref=lease["account_ref"],
                    lease_ref=lease["lease_ref"],
                    customer_ref=lease["customer_ref"],
                    from_state=LifecycleState.ACTIVE.value,
                    to_state=LifecycleState.EXPIRED_GRACE.value,
                    detail={"grace_until": grace_until},
                    now=ts,
                )
                expired_to_grace += 1

            # 3. EXPIRED_GRACE -> QUARANTINED after 7-day grace
            over_grace = conn.execute(
                "SELECT * FROM edit_leases WHERE status='EXPIRED_GRACE' AND grace_until IS NOT NULL AND grace_until <= ?",
                (ts,),
            ).fetchall()
            for lease in over_grace:
                new_gen = int(lease["generation"]) + 1
                conn.execute(
                    "UPDATE edit_leases SET status='REVOKED', generation=?, version=version+1, revoked_at=?, updated_at=? "
                    "WHERE lease_ref=?",
                    (new_gen, ts, ts, lease["lease_ref"]),
                )
                conn.execute(
                    "UPDATE edit_accounts SET lifecycle_state='QUARANTINED', generation=?, "
                    "clean_verified_at=NULL, clean_proof_json=NULL, updated_at=? WHERE account_ref=?",
                    (new_gen, ts, lease["account_ref"]),
                )
                self._audit(
                    conn,
                    actor="reaper",
                    action="grace_expired_quarantine",
                    account_ref=lease["account_ref"],
                    lease_ref=lease["lease_ref"],
                    customer_ref=lease["customer_ref"],
                    from_state=LifecycleState.EXPIRED_GRACE.value,
                    to_state=LifecycleState.QUARANTINED.value,
                    now=ts,
                )
                grace_to_quarantine += 1

        return {
            "released_holds": released_holds,
            "expired_to_grace": expired_to_grace,
            "grace_to_quarantine": grace_to_quarantine,
        }
