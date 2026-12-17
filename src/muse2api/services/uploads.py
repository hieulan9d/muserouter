"""Reusable, tenant-scoped temporary input files.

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
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core.media_refs import inspect_reference, reference_byte_limit
from ..errors import InvalidRequest, Muse2APIError, NotFound

if TYPE_CHECKING:
    from collections.abc import Iterator

FILE_ID = re.compile(r"file_[a-f0-9]{32}", re.ASCII)
UPLOAD_TTL_SECONDS = 24 * 3600
MAX_TENANT_BYTES = 256 * 1024 * 1024
MAX_TENANT_FILES = 32
MAX_STORE_BYTES = 2 * 1024 * 1024 * 1024
MAX_STORE_FILES = 256
_COLUMNS = "id, kind, mime, size, sha256, width, height, duration, audio, created_at, expires_at"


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

    def public(self) -> dict[str, Any]:
        return {"object": "file", **asdict(self)}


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


def _not_found() -> NotFound:
    return NotFound("Không tìm thấy tệp.", code="file_not_found")


def _now() -> int:
    return int(time.time())


class UploadStore:
    def __init__(self, path: Path) -> None:
        self.path = path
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
                "expires_at INTEGER NOT NULL, data BLOB NOT NULL)"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS uploads_scope ON uploads(scope)")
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

    def _insert(self, scope: str, kind: str, data: bytes, info: dict[str, Any]) -> UploadMeta:
        now = _now()
        meta = UploadMeta("file_" + uuid.uuid4().hex, kind, info["mime"], len(data),
                          hashlib.sha256(data).hexdigest(), info.get("width"), info.get("height"),
                          info.get("duration"), info.get("audio"), now, now + UPLOAD_TTL_SECONDS)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM uploads WHERE expires_at <= ?", (now,))
            count, size = conn.execute("SELECT count(*), coalesce(sum(size),0) FROM uploads WHERE scope=?",
                                       (scope,)).fetchone()
            total_count, total_size = conn.execute("SELECT count(*), coalesce(sum(size),0) FROM uploads").fetchone()
            if (count >= MAX_TENANT_FILES or size + meta.size > MAX_TENANT_BYTES
                    or total_count >= MAX_STORE_FILES or total_size + meta.size > MAX_STORE_BYTES):
                raise UploadQuota("Kho tệp đã đạt giới hạn. Xóa tệp không còn dùng hoặc chờ hết hạn.")
            conn.execute(
                f"INSERT INTO uploads (scope, {_COLUMNS}, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (scope, *asdict(meta).values(), data),
            )
        return meta

    async def create(self, scope: str, kind: str, data: bytes, declared: str) -> UploadMeta:
        info = await inspect_reference(data, kind, declared)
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
                "WHERE id=? AND scope=? AND expires_at > ?", where,
            ).fetchone()
            if row is None:
                raise _not_found()
            meta = self._meta(row)
            if not 0 < meta.size == row["length_bytes"] <= reference_byte_limit(meta.kind):
                raise _not_found()
            if expected_kind is not None and expected_kind != meta.kind:
                raise InvalidRequest("Tệp tải lên không đúng loại tham chiếu.", code="invalid_reference")
            if limit is not None and meta.size > limit:
                raise InvalidRequest("Tệp vượt giới hạn dung lượng tham chiếu.", code="reference_limit")
            if not data:
                return meta
            blob, = conn.execute("SELECT data FROM uploads WHERE id=? AND scope=? AND expires_at>?", where).fetchone()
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
            count = conn.execute("DELETE FROM uploads WHERE id=? AND scope=? AND expires_at>?",
                                 (file_id, scope, _now())).rowcount
            if not count:
                raise _not_found()

    async def delete(self, scope: str, file_id: str) -> None:
        await asyncio.to_thread(self._delete, scope, file_id)

    def _prune(self) -> int:
        with self._connect() as conn:
            return conn.execute("DELETE FROM uploads WHERE expires_at <= ?", (_now(),)).rowcount

    async def prune(self) -> int:
        return await asyncio.to_thread(self._prune) if self.path.exists() else 0
