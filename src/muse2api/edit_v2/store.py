"""ACID SQLite WAL store for Muse Edit Pro V3.1 (/v2/edit).

Handles atomic CAS mutations, dedicated account leases, permanent generation tombstones,
durable 120-day idempotency receipts, skills, projects, assets, jobs, cleanups, and MFA nonces.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .models import RECEIPT_RETENTION_SECONDS

_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=FULL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS edit_accounts (
    account_ref TEXT PRIMARY KEY,
    label TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'FREE',
    health TEXT NOT NULL DEFAULT 'OK',
    version INTEGER NOT NULL DEFAULT 1,
    generation INTEGER NOT NULL DEFAULT 0,
    lease_ref TEXT,
    customer_ref TEXT,
    tenant TEXT,
    order_ref TEXT,
    grant_ref TEXT,
    grant_type TEXT,
    hold_until REAL,
    expires_at REAL,
    grace_until REAL,
    active_job_id TEXT,
    quarantine_reason TEXT,
    cookies_json TEXT NOT NULL DEFAULT '{}',
    proxy_id TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS generation_tombstones (
    account_ref TEXT NOT NULL,
    generation INTEGER NOT NULL,
    lease_ref TEXT NOT NULL,
    customer_ref TEXT NOT NULL,
    tenant TEXT NOT NULL,
    revoked_at REAL NOT NULL,
    PRIMARY KEY (account_ref, generation)
);

CREATE TABLE IF NOT EXISTS idempotency_receipts (
    tenant TEXT NOT NULL,
    operation TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    binding_json TEXT,
    account_ref TEXT,
    customer_ref TEXT,
    order_ref TEXT,
    grant_ref TEXT,
    remote_id TEXT,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    retain_until REAL NOT NULL,
    PRIMARY KEY (tenant, operation, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_receipts_lookup
    ON idempotency_receipts (tenant, operation, customer_ref, grant_ref, order_ref);

CREATE TABLE IF NOT EXISTS edit_cleanups (
    cleanup_id TEXT PRIMARY KEY,
    account_ref TEXT NOT NULL,
    lease_ref TEXT NOT NULL,
    generation INTEGER NOT NULL,
    tenant TEXT NOT NULL,
    cleanup_ref TEXT NOT NULL,
    policy TEXT NOT NULL,
    state TEXT NOT NULL,
    proof_json TEXT,
    proof_digest TEXT,
    version_at_verify INTEGER,
    verified_at REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS edit_skills (
    account_ref TEXT NOT NULL,
    generation INTEGER NOT NULL,
    tenant TEXT NOT NULL,
    sync_id TEXT NOT NULL,
    state TEXT NOT NULL,
    skill_revision TEXT NOT NULL,
    preferences_revision TEXT NOT NULL,
    manifest_digest TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    approved_context_json TEXT NOT NULL,
    active_entries_json TEXT NOT NULL,
    applied_at REAL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (account_ref, generation)
);

CREATE TABLE IF NOT EXISTS edit_projects (
    project_id TEXT PRIMARY KEY,
    project_ref TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    lease_ref TEXT NOT NULL,
    generation INTEGER NOT NULL,
    tenant TEXT NOT NULL,
    title TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS edit_assets (
    asset_id TEXT PRIMARY KEY,
    asset_ref TEXT NOT NULL,
    project_id TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    generation INTEGER NOT NULL,
    tenant TEXT NOT NULL,
    kind TEXT NOT NULL,
    filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    storage_path TEXT NOT NULL,
    expires_at REAL NOT NULL,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assets_project ON edit_assets (project_id);
CREATE INDEX IF NOT EXISTS idx_assets_account ON edit_assets (account_ref, generation);

CREATE TABLE IF NOT EXISTS edit_jobs (
    job_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    lease_ref TEXT NOT NULL,
    generation INTEGER NOT NULL,
    tenant TEXT NOT NULL,
    base_revision INTEGER NOT NULL,
    state TEXT NOT NULL,
    stage TEXT NOT NULL,
    progress INTEGER NOT NULL DEFAULT 0,
    sequence INTEGER NOT NULL DEFAULT 1,
    timeline_json TEXT NOT NULL,
    timeline_digest TEXT NOT NULL,
    output_json TEXT NOT NULL,
    skill_revision TEXT,
    skill_digest TEXT,
    result_json TEXT,
    error_json TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_account ON edit_jobs (account_ref, generation);

CREATE TABLE IF NOT EXISTS mfa_nonces (
    nonce TEXT PRIMARY KEY,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS edit_v2_security_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    event TEXT NOT NULL,
    request_id TEXT,
    job_id TEXT,
    project_id TEXT,
    account_ref TEXT,
    lease_ref TEXT,
    generation INTEGER,
    detail TEXT NOT NULL
);
"""

_MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    ("idempotency_receipts", "payload_digest", "TEXT"),
    ("idempotency_receipts", "envelope_digest", "TEXT"),
    ("edit_skills", "lease_ref", "TEXT"),
    ("edit_skills", "skill_markdown", "TEXT"),
    ("edit_skills", "bundle_digest", "TEXT"),
    ("edit_projects", "remote_thread_url", "TEXT"),
    ("edit_projects", "attached_asset_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("edit_jobs", "edit_mode", "TEXT NOT NULL DEFAULT 'multilayer'"),
    ("edit_jobs", "turn_index", "INTEGER NOT NULL DEFAULT 1"),
    ("edit_jobs", "instruction", "TEXT"),
    ("edit_jobs", "skill_bundle_json", "TEXT"),
    ("edit_jobs", "srt_asset_id", "TEXT"),
    ("edit_jobs", "logo_asset_id", "TEXT"),
)


class EditV2Store:
    """Thread-safe SQLite WAL store with explicit IMMEDIATE transactions for CAS safety."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    def open(self) -> None:
        with self._lock:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.executescript(_SCHEMA)
            for table, col, ddl in _MIGRATIONS:
                existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
                if col not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
            self._conn = conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self.open()
        assert self._conn is not None
        return self._conn

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """Serialize writers with BEGIN IMMEDIATE for strict atomic CAS + receipt commits."""
        with self._lock:
            c = self.conn
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            yield self.conn

    def consume_mfa_nonce(self, nonce: str, expires_at: float, now: float | None = None) -> bool:
        t = time.time() if now is None else now
        with self.tx() as c:
            c.execute("DELETE FROM mfa_nonces WHERE expires_at < ?", (t - 60,))
            row = c.execute("SELECT 1 FROM mfa_nonces WHERE nonce = ?", (nonce,)).fetchone()
            if row is not None:
                return False
            c.execute("INSERT INTO mfa_nonces (nonce, expires_at) VALUES (?, ?)", (nonce, expires_at))
            return True

    def get_receipt(self, c: sqlite3.Connection, tenant: str, operation: str, idempotency_key: str) -> dict[str, Any] | None:
        row = c.execute(
            "SELECT * FROM idempotency_receipts WHERE tenant=? AND operation=? AND idempotency_key=?",
            (tenant, operation, idempotency_key),
        ).fetchone()
        return dict(row) if row is not None else None

    def save_receipt(
        self,
        c: sqlite3.Connection,
        *,
        tenant: str,
        operation: str,
        idempotency_key: str,
        request_digest: str,
        payload_digest: str | None = None,
        envelope_digest: str | None = None,
        binding: dict[str, Any] | None,
        account_ref: str | None,
        customer_ref: str | None,
        order_ref: str | None,
        grant_ref: str | None,
        remote_id: str | None,
        status_code: int,
        response: dict[str, Any],
        now: float,
    ) -> None:
        c.execute(
            """INSERT OR REPLACE INTO idempotency_receipts
               (tenant, operation, idempotency_key, request_digest, payload_digest, envelope_digest,
                binding_json, account_ref, customer_ref, order_ref, grant_ref, remote_id,
                status_code, response_json, created_at, retain_until)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                tenant,
                operation,
                idempotency_key,
                request_digest,
                payload_digest,
                envelope_digest,
                json.dumps(binding, sort_keys=True) if binding is not None else None,
                account_ref,
                customer_ref,
                order_ref,
                grant_ref,
                remote_id,
                status_code,
                json.dumps(response, ensure_ascii=False),
                now,
                now + RECEIPT_RETENTION_SECONDS,
            ),
        )

    def record_security_audit(
        self,
        *,
        event: str,
        detail: str,
        request_id: str | None = None,
        job_id: str | None = None,
        project_id: str | None = None,
        account_ref: str | None = None,
        lease_ref: str | None = None,
        generation: int | None = None,
        now: float | None = None,
    ) -> None:
        t = time.time() if now is None else now
        with self.tx() as c:
            c.execute(
                """INSERT INTO edit_v2_security_audit
                   (ts, event, request_id, job_id, project_id, account_ref, lease_ref, generation, detail)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (t, event, request_id, job_id, project_id, account_ref, lease_ref, generation, detail[:500]),
            )

    def seed_sandbox_accounts(self, count: int = 10, *, reset: bool = True, now: float | None = None) -> list[str]:
        """Reset and seed deterministic sandbox fixture accounts (never touches production accounts)."""
        t = time.time() if now is None else now
        refs: list[str] = []
        with self.tx() as c:
            if reset:
                for tbl in (
                    "edit_jobs",
                    "edit_assets",
                    "edit_projects",
                    "edit_skills",
                    "edit_cleanups",
                    "idempotency_receipts",
                    "generation_tombstones",
                    "edit_accounts",
                    "mfa_nonces",
                ):
                    c.execute(f"DELETE FROM {tbl}")
            for i in range(1, count + 1):
                ref = f"qa_account_{i:02d}"
                refs.append(ref)
                c.execute(
                    """INSERT OR REPLACE INTO edit_accounts
                       (account_ref, label, state, health, version, generation, updated_at)
                       VALUES (?, ?, 'FREE', 'OK', 1, 0, ?)""",
                    (ref, f"Sandbox Account {i:02d}", t),
                )
        return refs

    def import_account(
        self,
        *,
        account_ref: str,
        label: str,
        cookies: dict[str, str],
        proxy_id: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        t = time.time() if now is None else now
        with self.tx() as c:
            existing = c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
            if existing is not None:
                c.execute(
                    """UPDATE edit_accounts
                       SET label=?, cookies_json=?, proxy_id=?, updated_at=?
                       WHERE account_ref=?""",
                    (label, json.dumps(cookies), proxy_id, t, account_ref),
                )
            else:
                c.execute(
                    """INSERT INTO edit_accounts
                       (account_ref, label, state, health, version, generation, cookies_json, proxy_id, updated_at)
                       VALUES (?, ?, 'FREE', 'OK', 1, 0, ?, ?, ?)""",
                    (account_ref, label, json.dumps(cookies), proxy_id, t),
                )
            row = c.execute("SELECT * FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
            return dict(row)
