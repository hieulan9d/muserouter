"""Reusable, tenant-scoped temporary input files and admin-managed sample videos.

Store the metadata and verified bytes atomically in a separate SQLite database.
There is no filename, URL, symlink, or public serving directory to resolve.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from ..core.media_refs import inspect_reference, reference_byte_limit
from ..errors import Conflict, InvalidRequest, Muse2APIError, NotFound

if TYPE_CHECKING:
    from collections.abc import Iterator

FILE_ID = re.compile(r"file_[a-f0-9]{32}", re.ASCII)
ADMIN_SAMPLE_SCOPE = "__admin_sample__"
UPLOAD_TTL_SECONDS = 24 * 3600
SAMPLE_TTL_SECONDS = 7 * 86400
MAX_TENANT_BYTES = 256 * 1024 * 1024
MAX_TENANT_FILES = 32
MAX_STORE_BYTES = 2 * 1024 * 1024 * 1024
MAX_STORE_FILES = 256
_COLUMNS = (
    "id, kind, mime, size, sha256, width, height, duration, audio, "
    "created_at, expires_at, version, status, pool, template_key, revoked_at"
)
_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("version", "INTEGER NOT NULL DEFAULT 1"),
    ("status", "TEXT NOT NULL DEFAULT 'ready'"),
    ("pool", "TEXT NOT NULL DEFAULT 'tenant'"),
    ("template_key", "TEXT"),
    ("revoked_at", "REAL"),
)

UploadStatus = Literal["ready", "processing", "failed", "revoked"]
UploadPool = Literal["tenant", "admin_sample"]


@dataclass(frozen=True)
class UploadMeta:
    id: str
    kind: str
    mime: str
    size: int
    sha256: str
    width: int | None
    height: int | None
    duration: float | None
    audio: bool | None
    created_at: int
    expires_at: int
    version: int = 1
    status: UploadStatus = "ready"
    pool: UploadPool = "tenant"
    template_key: str | None = None
    revoked_at: float | None = None

    def public(self) -> dict[str, Any]:
        return {
            "object": "file",
            "id": self.id,
            "kind": self.kind,
            "mime": self.mime,
            "size": self.size,
            "sha256": self.sha256,
            "width": self.width,
            "height": self.height,
            "duration": self.duration,
            "audio": self.audio,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "version": self.version,
            "status": self.status,
        }

    def admin_public(self) -> dict[str, Any]:
        return {
            **self.public(),
            "pool": self.pool,
            "template_key": self.template_key,
            "revoked_at": self.revoked_at,
        }


@dataclass(frozen=True, repr=False)
class StoredUpload:
    meta: UploadMeta
    data: bytes


class UploadQuota(Muse2APIError):
    status_code = 429
    error_type = "capacity_error"
    code = "file_storage_limit"


class UploadStoreUnavailable(Muse2APIError):
    status_code = 503
    code = "file_store_unavailable"


class FileExpired(Muse2APIError):
    status_code = 410
    error_type = "invalid_request_error"
    code = "file_expired"


def _not_found() -> NotFound:
    return NotFound("Không tìm thấy tệp.", code="file_not_found")


def _now() -> int:
    return int(time.time())


class UploadStore:
    def __init__(self, path: Path, *, sample_ttl_seconds: int = SAMPLE_TTL_SECONDS) -> None:
        self.path = path
        self.sample_ttl_seconds = sample_ttl_seconds
        self.slots = asyncio.Semaphore(2)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self.path.is_symlink() or self.path.parent.is_symlink():
                raise OSError("unsafe files database")
            # Create only this new private database, without touching existing data.
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
            conn = sqlite3.connect(self.path, timeout=5)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA auto_vacuum=FULL")
            conn.execute("PRAGMA secure_delete=ON")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS uploads (id TEXT PRIMARY KEY, scope TEXT NOT NULL, "
                "kind TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL, "
                "width INTEGER, height INTEGER, duration REAL, audio INTEGER, created_at INTEGER NOT NULL, "
                "expires_at INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1, "
                "status TEXT NOT NULL DEFAULT 'ready', pool TEXT NOT NULL DEFAULT 'tenant', "
                "template_key TEXT, revoked_at REAL, data BLOB NOT NULL)"
            )
            existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(uploads)").fetchall()}
            for col_name, col_ddl in _MIGRATIONS:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE uploads ADD COLUMN {col_name} {col_ddl}")
            conn.execute("CREATE INDEX IF NOT EXISTS uploads_scope ON uploads(scope)")
            conn.execute("CREATE INDEX IF NOT EXISTS uploads_pool_template ON uploads(pool, template_key)")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS media_check_cache ("
                "scope TEXT NOT NULL, kind TEXT NOT NULL, sha256 TEXT NOT NULL, "
                "validator_version TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, "
                "width INTEGER, height INTEGER, duration REAL, audio INTEGER, "
                "created_at REAL NOT NULL, "
                "PRIMARY KEY (scope, kind, sha256, validator_version))"
            )
            with conn:
                yield conn
        except (OSError, sqlite3.Error):
            raise UploadStoreUnavailable("Kho tệp tạm thời không khả dụng.") from None
        finally:
            if conn is not None:
                conn.close()

    @staticmethod
    def _meta(row: sqlite3.Row) -> UploadMeta:
        vals = dict(row)
        vals.pop("data", None)
        vals.pop("length_bytes", None)
        if vals["audio"] is not None:
            vals["audio"] = bool(vals["audio"])
        return UploadMeta(**vals)

    # --- immutable media-check probe cache ---

    def get_probe(self, scope: str, kind: str, sha256: str, validator_version: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT mime, size, width, height, duration, audio FROM media_check_cache "
                "WHERE scope=? AND kind=? AND sha256=? AND validator_version=?",
                (scope, kind, sha256, validator_version),
            ).fetchone()
            if row is None:
                return None
            return {
                "mime": row["mime"],
                "size": row["size"],
                "width": row["width"],
                "height": row["height"],
                "duration": row["duration"],
                "audio": None if row["audio"] is None else bool(row["audio"]),
            }

    def put_probe(
        self, scope: str, kind: str, sha256: str, validator_version: str, meta: dict[str, Any],
    ) -> None:
        audio = None if meta.get("audio") is None else int(bool(meta["audio"]))
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO media_check_cache "
                "(scope, kind, sha256, validator_version, mime, size, width, height, duration, audio, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    scope, kind, sha256, validator_version,
                    meta["mime"], int(meta["size"]),
                    meta.get("width"), meta.get("height"),
                    meta.get("duration"), audio, time.time(),
                ),
            )

    # --- tenant uploads (backward-compatible /v1/files) ---

    def _insert(self, scope: str, kind: str, data: bytes, info: dict[str, Any]) -> UploadMeta:
        now = _now()
        meta = UploadMeta(
            id="file_" + uuid.uuid4().hex,
            kind=kind,
            mime=info["mime"],
            size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            width=info.get("width"),
            height=info.get("height"),
            duration=info.get("duration"),
            audio=info.get("audio"),
            created_at=now,
            expires_at=now + UPLOAD_TTL_SECONDS,
            version=1,
            status="ready",
            pool="tenant",
            template_key=None,
            revoked_at=None,
        )
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM uploads WHERE expires_at <= ? AND pool = 'tenant'", (now,))
            count, size = conn.execute(
                "SELECT count(*), coalesce(sum(size),0) FROM uploads WHERE scope=? AND pool='tenant'",
                (scope,),
            ).fetchone()
            total_count, total_size = conn.execute("SELECT count(*), coalesce(sum(size),0) FROM uploads").fetchone()
            if (count >= MAX_TENANT_FILES or size + meta.size > MAX_TENANT_BYTES
                    or total_count >= MAX_STORE_FILES or total_size + meta.size > MAX_STORE_BYTES):
                raise UploadQuota("Kho tệp đã đạt giới hạn. Xóa tệp không còn dùng hoặc chờ hết hạn.")
            conn.execute(
                f"INSERT INTO uploads (scope, {_COLUMNS}, data) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    scope, meta.id, meta.kind, meta.mime, meta.size, meta.sha256,
                    meta.width, meta.height, meta.duration,
                    None if meta.audio is None else int(meta.audio),
                    meta.created_at, meta.expires_at,
                    meta.version, meta.status, meta.pool, meta.template_key, meta.revoked_at,
                    data,
                ),
            )
        return meta

    async def create(self, scope: str, kind: str, data: bytes, declared: str) -> UploadMeta:
        info = await inspect_reference(data, kind, declared, probe_cache=self, scope=scope)
        return await asyncio.to_thread(self._insert, scope, kind, data, info)

    def _get(self, scope: str, file_id: str, *, data: bool = False,
             expected_kind: str | None = None, limit: int | None = None) -> UploadMeta | StoredUpload:
        if not FILE_ID.fullmatch(file_id):
            raise _not_found()
        with self._connect() as conn:
            conn.execute("BEGIN")
            where = (file_id, scope, _now())
            row = conn.execute(
                f"SELECT {_COLUMNS}, length(data) AS length_bytes FROM uploads "
                "WHERE id=? AND scope=? AND pool='tenant' AND expires_at > ?", where,
            ).fetchone()
            if row is None:
                raise _not_found()
            meta = self._meta(row)
            if not 0 < meta.size == row["length_bytes"] <= reference_byte_limit(meta.kind):
                raise _not_found()
            if data:
                if meta.status == "revoked":
                    raise Conflict("Tệp đã bị thu hồi.", code="file_revoked")
                if meta.status in ("processing", "failed"):
                    raise Conflict("Tệp chưa sẵn sàng để sử dụng.", code="file_not_ready")
            if expected_kind is not None and expected_kind != meta.kind:
                raise InvalidRequest("Tệp tải lên không đúng loại tham chiếu.", code="invalid_reference")
            if limit is not None and meta.size > limit:
                raise InvalidRequest("Tệp vượt giới hạn dung lượng tham chiếu.", code="reference_limit")
            if not data:
                return meta
            blob, = conn.execute(
                "SELECT data FROM uploads WHERE id=? AND scope=? AND pool='tenant' AND expires_at > ?",
                where,
            ).fetchone()
            if len(blob) != meta.size or hashlib.sha256(blob).hexdigest() != meta.sha256:
                raise _not_found()
            # The immutable snapshot is independent of later deletion or expiry of the source upload.
            return StoredUpload(meta, blob)

    async def stat(self, scope: str, file_id: str) -> UploadMeta:
        row = await asyncio.to_thread(self._get, scope, file_id)
        assert isinstance(row, UploadMeta)
        return row

    async def acquire(self, scope: str, file_id: str, *, expected_kind: str | None = None,
                      limit: int | None = None) -> StoredUpload:
        row = await asyncio.to_thread(self._get, scope, file_id, data=True,
                                      expected_kind=expected_kind, limit=limit)
        assert isinstance(row, StoredUpload)
        return row

    def _delete(self, scope: str, file_id: str) -> None:
        if not FILE_ID.fullmatch(file_id):
            raise _not_found()
        with self._connect() as conn:
            count = conn.execute(
                "DELETE FROM uploads WHERE id=? AND scope=? AND pool='tenant' AND expires_at > ?",
                (file_id, scope, _now()),
            ).rowcount
            if not count:
                raise _not_found()

    async def delete(self, scope: str, file_id: str) -> None:
        await asyncio.to_thread(self._delete, scope, file_id)

    def _prune(self) -> int:
        with self._connect() as conn:
            return conn.execute("DELETE FROM uploads WHERE expires_at <= ?", (_now(),)).rowcount

    async def prune(self) -> int:
        return await asyncio.to_thread(self._prune) if self.path.exists() else 0

    # --- revoke, admin sample pool, and caller-aware resolution ---

    def _revoke(self, scope: str, file_id: str, *, pool: str = "tenant") -> UploadMeta | None:
        if not FILE_ID.fullmatch(file_id):
            return None
        now_i = _now()
        now_f = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if pool == "tenant":
                row = conn.execute(
                    f"SELECT {_COLUMNS} FROM uploads "
                    "WHERE id=? AND scope=? AND pool='tenant' AND expires_at > ?",
                    (file_id, scope, now_i),
                ).fetchone()
            else:
                row = conn.execute(
                    f"SELECT {_COLUMNS} FROM uploads WHERE id=? AND scope=? AND pool=?",
                    (file_id, scope, pool),
                ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE uploads SET status='revoked', revoked_at=? WHERE id=? AND scope=? AND pool=?",
                (now_f, file_id, scope, pool),
            )
            updated = conn.execute(
                f"SELECT {_COLUMNS} FROM uploads WHERE id=?",
                (file_id,),
            ).fetchone()
            return self._meta(updated) if updated is not None else None

    async def revoke(self, scope: str, file_id: str, *, pool: str = "tenant") -> UploadMeta | None:
        return await asyncio.to_thread(self._revoke, scope, file_id, pool=pool)

    def _insert_sample(
        self,
        data: bytes,
        info: dict[str, Any],
        *,
        template_key: str | None = None,
        ttl_seconds: int | None = None,
    ) -> UploadMeta:
        now = _now()
        ttl = self.sample_ttl_seconds if ttl_seconds is None else ttl_seconds
        sha256 = hashlib.sha256(data).hexdigest()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            total_count, total_size = conn.execute("SELECT count(*), coalesce(sum(size),0) FROM uploads").fetchone()
            if total_count >= MAX_STORE_FILES or total_size + len(data) > MAX_STORE_BYTES:
                raise UploadQuota("Kho tệp đã đạt giới hạn. Xóa tệp không còn dùng hoặc chờ hết hạn.")
            if template_key:
                max_ver, = conn.execute(
                    "SELECT coalesce(max(version), 0) FROM uploads WHERE pool='admin_sample' AND template_key=?",
                    (template_key,),
                ).fetchone()
                version = int(max_ver) + 1
            else:
                version = 1
            meta = UploadMeta(
                id="file_" + uuid.uuid4().hex,
                kind="video",
                mime=info["mime"],
                size=len(data),
                sha256=sha256,
                width=info.get("width"),
                height=info.get("height"),
                duration=info.get("duration"),
                audio=info.get("audio"),
                created_at=now,
                expires_at=now + ttl,
                version=version,
                status="ready",
                pool="admin_sample",
                template_key=template_key,
                revoked_at=None,
            )
            conn.execute(
                f"INSERT INTO uploads (scope, {_COLUMNS}, data) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ADMIN_SAMPLE_SCOPE, meta.id, meta.kind, meta.mime, meta.size, meta.sha256,
                    meta.width, meta.height, meta.duration,
                    None if meta.audio is None else int(meta.audio),
                    meta.created_at, meta.expires_at,
                    meta.version, meta.status, meta.pool, meta.template_key, meta.revoked_at,
                    data,
                ),
            )
        return meta

    async def create_sample(
        self,
        data: bytes,
        filename: str,
        *,
        template_key: str | None = None,
        ttl_seconds: int | None = None,
        declared: str = "",
    ) -> UploadMeta:
        # Never persist or resolve client filename; validate real video bytes.
        _ = filename
        info = await inspect_reference(data, "video", declared, probe_cache=self, scope=ADMIN_SAMPLE_SCOPE)
        return await asyncio.to_thread(
            self._insert_sample, data, info, template_key=template_key, ttl_seconds=ttl_seconds,
        )

    def _list_samples(self, template_key: str | None = None) -> list[UploadMeta]:
        with self._connect() as conn:
            if template_key is not None:
                rows = conn.execute(
                    f"SELECT {_COLUMNS} FROM uploads WHERE pool='admin_sample' AND template_key=? "
                    "ORDER BY created_at DESC, version DESC",
                    (template_key,),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT {_COLUMNS} FROM uploads WHERE pool='admin_sample' "
                    "ORDER BY created_at DESC, version DESC",
                ).fetchall()
            return [self._meta(r) for r in rows]

    async def list_samples(self, template_key: str | None = None) -> list[UploadMeta]:
        return await asyncio.to_thread(self._list_samples, template_key)

    def _stat_sample(self, file_id: str) -> UploadMeta:
        if not FILE_ID.fullmatch(file_id):
            raise _not_found()
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM uploads WHERE id=? AND pool='admin_sample'",
                (file_id,),
            ).fetchone()
            if row is None:
                raise _not_found()
            return self._meta(row)

    async def stat_sample(self, file_id: str) -> UploadMeta:
        return await asyncio.to_thread(self._stat_sample, file_id)

    def _delete_sample(self, file_id: str) -> None:
        if not FILE_ID.fullmatch(file_id):
            raise _not_found()
        with self._connect() as conn:
            count = conn.execute(
                "DELETE FROM uploads WHERE id=? AND pool='admin_sample'",
                (file_id,),
            ).rowcount
            if not count:
                raise _not_found()

    async def delete_sample(self, file_id: str) -> None:
        await asyncio.to_thread(self._delete_sample, file_id)

    def _get_for_caller(
        self,
        scope: str,
        file_id: str,
        *,
        allow_admin_sample: bool = False,
        data: bool = False,
        expected_kind: str | None = None,
        limit: int | None = None,
    ) -> UploadMeta | StoredUpload:
        if not FILE_ID.fullmatch(file_id):
            raise NotFound("file not found", code="file_not_found")
        with self._connect() as conn:
            conn.execute("BEGIN")
            if allow_admin_sample:
                row = conn.execute(
                    f"SELECT {_COLUMNS}, length(data) AS length_bytes FROM uploads "
                    "WHERE id=? AND ((scope=? AND pool='tenant') OR pool='admin_sample')",
                    (file_id, scope),
                ).fetchone()
            else:
                row = conn.execute(
                    f"SELECT {_COLUMNS}, length(data) AS length_bytes FROM uploads "
                    "WHERE id=? AND scope=? AND pool='tenant'",
                    (file_id, scope),
                ).fetchone()
            if row is None:
                raise NotFound("file not found", code="file_not_found")
            meta = self._meta(row)
            if meta.status == "revoked":
                raise Conflict("Tệp đã bị thu hồi.", code="file_revoked")
            if meta.status in ("processing", "failed"):
                raise Conflict("Tệp chưa sẵn sàng để sử dụng.", code="file_not_ready")
            if meta.expires_at <= _now():
                raise FileExpired("Tệp đã hết hạn.", code="file_expired")
            if not 0 < meta.size == row["length_bytes"] <= reference_byte_limit(meta.kind):
                raise NotFound("file not found", code="file_not_found")
            if expected_kind is not None and expected_kind != meta.kind:
                raise InvalidRequest("Tệp tải lên không đúng loại tham chiếu.", code="invalid_reference")
            if limit is not None and meta.size > limit:
                raise InvalidRequest("Tệp vượt giới hạn dung lượng tham chiếu.", code="reference_limit")
            if not data:
                return meta
            blob, = conn.execute("SELECT data FROM uploads WHERE id=?", (file_id,)).fetchone()
            if len(blob) != meta.size or hashlib.sha256(blob).hexdigest() != meta.sha256:
                raise NotFound("file not found", code="file_not_found")
            return StoredUpload(meta, blob)

    async def stat_for_caller(
        self,
        scope: str,
        file_id: str,
        *,
        allow_admin_sample: bool = False,
        expected_kind: str | None = None,
        limit: int | None = None,
    ) -> UploadMeta:
        row = await asyncio.to_thread(
            self._get_for_caller, scope, file_id,
            allow_admin_sample=allow_admin_sample, data=False,
            expected_kind=expected_kind, limit=limit,
        )
        assert isinstance(row, UploadMeta)
        return row

    async def acquire_for_caller(
        self,
        scope: str,
        file_id: str,
        *,
        allow_admin_sample: bool = False,
        expected_kind: str | None = None,
        limit: int | None = None,
    ) -> StoredUpload:
        row = await asyncio.to_thread(
            self._get_for_caller, scope, file_id,
            allow_admin_sample=allow_admin_sample, data=True,
            expected_kind=expected_kind, limit=limit,
        )
        assert isinstance(row, StoredUpload)
        return row
