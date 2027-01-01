"""Background task manager for long-running jobs (video generation, batch images, ...)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from enum import Enum
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field, PrivateAttr, ValidationError

from ..core.models import MEDIA_V2
from ..errors import Conflict, Muse2APIError
from .writer_lease import WriterLease

if TYPE_CHECKING:
    from ..core.media import MediaStore
    from .resources import ResourceController

log = logging.getLogger(__name__)

media_phase: ContextVar[Callable[..., None] | None] = ContextVar("media_phase", default=None)


def note_media_phase(**fields) -> None:
    if callback := media_phase.get():
        callback(**fields)


def note_not_created(exc: Exception) -> None:
    """Muse answered that it made nothing: that send is settled, so it neither needs
    reconciliation nor stops another account from taking the job."""
    if getattr(exc, "acceptance", None) == "not_created" and media_dispatched():
        note_media_phase(phase="refused")


# Adapter must verify expected provider principal before making an authenticated lookup.
Reconciler = Callable[[str, str, str, str], Awaitable[dict[str, Any] | None]]


Runner = Callable[[Callable[[int], None]], Awaitable[dict[str, Any]]]


class TaskStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Task(BaseModel):
    # Ephemeral, single-use health evidence. Never serialized, reloaded from
    # the ledger, or invoked by reconciliation / downloads of retained files.
    _fresh_generation: Callable[[], Awaitable[None]] | None = PrivateAttr(default=None)
    id: str = Field(default_factory=lambda: "task_" + uuid.uuid4().hex[:16])
    kind: str
    status: TaskStatus = TaskStatus.QUEUED
    progress: int = 0
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    request: dict[str, Any] = Field(default_factory=dict)
    execution: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None

    @property
    def finished(self) -> bool:
        return self.status in (TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED)


class TaskManager:
    def __init__(self, path: Path, *, max_kept: int = 500,
                 resources: ResourceController | None = None,
                 media: MediaStore | None = None,
                 private_media: MediaStore | None = None,
                 reconcile: Reconciler | None = None,
                 on_finish: Callable[[Task], Awaitable[None]] | None = None) -> None:
        self.path = path
        self.max_kept = max_kept
        self.resources = resources
        self.media = media
        self.private_media = private_media
        self._writer_lease = WriterLease(path)
        self.reconcile = reconcile
        self._recovery_worker: asyncio.Task[None] | None = None
        # Runs in the task's own context, so it still sees the submitting request's state.
        self.on_finish = on_finish
        self._tasks: dict[str, Task] = {}
        self._running: dict[str, asyncio.Task[None]] = {}
        self._unstarted: set[str] = set()
        self._db: sqlite3.Connection | None = None
        self._lock = threading.Lock()
        self._keys: dict[str, str] = {}
        # Only completed jobs count towards retention. Never evict a live runner.
        self._finished: dict[str, None] = {}

    def _import_json(self, db: sqlite3.Connection) -> None:
        """Import once, even if the user subsequently clears all history."""
        if self.path.suffix != ".json" or not self.path.is_file():
            return
        try:
            items = json.loads(self.path.read_text(encoding="utf-8-sig") or "[]")
            if not isinstance(items, list):
                raise ValueError("expected a task list")
        except ValueError:
            log.warning("Invalid task history, leaving %s untouched", self.path)
            return
        for index, item in enumerate(items):
            try:
                task = Task.model_validate(item)
            except ValidationError:
                log.warning("Skipping invalid task at index %d in %s", index, self.path)
                continue
            db.execute("INSERT OR IGNORE INTO tasks(id, body) VALUES (?, ?)",
                       (task.id, task.model_dump_json()))

    @staticmethod
    def _normalize_outcome(task: Task) -> None:
        if task.kind not in ("image", "video"):
            return
        if task.status == TaskStatus.SUCCEEDED:
            task.execution.update(state="completed")
        elif task.execution.get("phase") == "output_rejected" and task.error:
            task.error.update(category="output_invalid", retryable=False, acceptance="accepted")
            task.execution.update(state="output_rejected")
        elif (task.status == TaskStatus.CANCELLED or
              (task.execution.get("phase") == "dispatching" and
               task.execution.get("state") != "confirmed_failure")) or (task.error or {}).get("code") in (
            "media_submission_unknown", "interrupted", "image_partial"
        ):
            task.error = {**(task.error or {"code": "cancelled", "message": "cancelled"}),
                          "providerCode": (task.error or {}).get("providerCode", (task.error or {}).get("code")),
                          "code": (task.error or {}).get("code") if (task.error or {}).get("code") in
                          ("interrupted", "media_submission_unknown") else "media_submission_unknown",
                          "category": "reconciliation_required", "retryable": False, "acceptance": "unknown"}
            task.execution.update(state="paused_unknown",
                                  recovery="manual_redacted" if task.execution.get("recovery") == "manual_redacted" else
                                  "scheduled_lookup" if all(task.execution.get(k) for k in
                                  ("remoteRef", "principalProof", "accountId")) else "manual_unmatchable")
        elif (task.status == TaskStatus.FAILED and task.request.get("model") in MEDIA_V2
              and task.execution.get("state") != "confirmed_failure"):
            task.execution.update(state="failed_before_send")
            if task.error:
                code = task.error.get("code", "")
                task.error.setdefault("acceptance", "not_created")
                task.error.setdefault("retryable", code in (
                    "account_unavailable", "no_account_available", "media_preflight_connection",
                    "upstream_auth_failed", "upstream_proxy_failed", "upstream_quota_exhausted",
                ))

    @staticmethod
    def _interrupt(task: Task) -> bool:
        if task.finished:
            return False
        task.status = TaskStatus.FAILED
        task.error = {"message": "interrupted by server restart", "code": "interrupted"}
        task.updated_at = time.time()
        TaskManager._normalize_outcome(task)
        return True

    def _open(self) -> sqlite3.Connection:
        if self._db is not None:
            return self._db
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # ASGI lifespan and requests can run on different threads.
        db = sqlite3.connect(self.path.with_suffix(".db"), check_same_thread=False)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS tasks "
                           "(id TEXT PRIMARY KEY, body TEXT NOT NULL, digest TEXT)")
                db.execute("CREATE INDEX IF NOT EXISTS idx_tasks_digest ON tasks(digest)")
                db.execute("CREATE TABLE IF NOT EXISTS retired_media_keys (digest TEXT PRIMARY KEY)")
                if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                    self._import_json(db)
                    db.execute("PRAGMA user_version=1")
        except Exception:
            db.close()
            raise
        self._db = db
        return db

    async def load(self) -> None:
        interrupted = []
        with self._lock, self._open() as db:
            for body, digest in db.execute("SELECT body, digest FROM tasks").fetchall():
                task = Task.model_validate_json(body)
                if (not task.finished and task.request.get("model") in MEDIA_V2
                        and self._writer_lease.is_alive(task.execution.get("writerId"))):
                    # A different worker is alive. Don't adopt or trim its running job.
                    continue
                if self._interrupt(task):
                    # Don't overwrite a peer's newer state between the snapshot and this update.
                    written = db.execute("UPDATE tasks SET body=? WHERE id=? AND body=?",
                                         (task.model_dump_json(), task.id, body))
                    if not written.rowcount:
                        continue
                    interrupted.append(task.id)
                elif task.finished and (task.error or task.status == TaskStatus.CANCELLED):
                    old_execution = dict(task.execution)
                    self._normalize_outcome(task)
                    if task.execution != old_execution:
                        db.execute("UPDATE tasks SET body=? WHERE id=?", (task.model_dump_json(), task.id))
                self._tasks[task.id] = task
                if digest:
                    self._keys[digest] = task.id
            self._finished = dict.fromkeys(t.id for t in sorted(
                self._tasks.values(), key=lambda t: t.updated_at))
            for task_id in interrupted:
                self._finished.pop(task_id)
                self._finished[task_id] = None
        self._trim()
        if self.reconcile and self._recovery_worker is None:
            self._recovery_worker = asyncio.create_task(self._run_reconciliation())

    async def _run_reconciliation(self) -> None:
        while True:
            await self.reconcile_due()
            await asyncio.sleep(5)

    async def reconcile_due(self) -> None:
        """Use original account and verified reference only; never submit work."""
        if self.reconcile is None:
            return
        now = time.time()
        candidates = [task for task in self._tasks.values() if
                      task.execution.get("state") == "paused_unknown" and
                      task.execution.get("accountId") and task.execution.get("remoteRef") and
                      task.execution.get("principalProof") and
                      task.execution.get("attempt", 0) < 4 and task.execution.get("nextAt", 0) <= now]
        for task in sorted(candidates, key=lambda t: t.execution.get("nextAt", 0))[:3]:
            execution = task.execution
            attempt = execution.get("attempt", 0) + 1
            delay = (10, 30, 120, 300)[attempt - 1]
            self._note_phase(task, attempt=attempt, delayMs=delay * 1000, nextAt=time.time() + delay)
            try:
                outcome = await asyncio.wait_for(self.reconcile(
                    execution["accountId"], task.kind, execution["remoteRef"], execution["principalProof"]), timeout=8)
            except Exception:
                continue
            # The trusted adapter must return exact identity on every positive look-up.
            if task.execution is not execution or execution.get("state") != "paused_unknown":
                continue  # owner cleared the history while the lookup was pending
            if not isinstance(outcome, dict) or any(outcome.get(k) != v for k, v in (
                ("accountId", execution["accountId"]), ("kind", task.kind), ("remoteRef", execution["remoteRef"]),
                ("principalProof", execution["principalProof"])
            )):
                continue
            v2 = task.request.get("model") in MEDIA_V2
            if outcome.get("status") == "completed" and self._valid_recovery_result(task.kind, outcome.get("result"), v2=v2):
                result = outcome["result"]
                if v2:
                    from .media_output import verify_recovered

                    try:
                        store = self.private_media if task.request.get("private_output") else self.media
                        review = await verify_recovered(task, store, result) if store else None
                    except Exception:
                        review = None
                    if task.execution is not execution or execution.get("state") != "paused_unknown":
                        continue
                    if not review:
                        self._note_phase(task, recovery="pending_artifact_verification")
                        continue
                    self._note_phase(task, recovery="matched_artifact", **review["execution"])
                    if review.get("error"):
                        task.status, task.error = TaskStatus.FAILED, review["error"]
                        await self._complete(task)
                        continue
                    result = review["result"]
                task.status = TaskStatus.SUCCEEDED
                task.progress, task.result, task.error = 100, result, None
                await self._complete(task)
            elif outcome.get("status") in ("confirmed_not_accepted", "provider_terminal_failure"):
                task.status = TaskStatus.FAILED
                task.error = {"code": outcome["status"], "category": "confirmed_failure",
                              "message": "Provider reconciled this exact submission", "retryable": True,
                              "acceptance": "not_accepted" if outcome["status"] == "confirmed_not_accepted" else "terminal_failure"}
                self._note_phase(task, state="confirmed_failure")
                await self._complete(task)

    @staticmethod
    def _valid_recovery_result(kind: str, result, *, v2: bool = False) -> bool:
        def valid_media(item):
            return (isinstance(item, dict) and isinstance(item.get("url"), str) and
                    re.fullmatch(r"/v1/media/[A-Za-z0-9_-]+\.(?:" + suffix + r")", item["url"], re.ASCII))

        suffix = ("mp4|webm|mov" if v2 else "mp4|webm") if kind == "video" else "png|jpe?g|webp"
        if not isinstance(result, dict):
            return False
        if kind == "video":
            return bool(valid_media(result))
        rows = result.get("data")
        return bool(isinstance(rows, list) and rows and all(valid_media(row) for row in rows))

    @contextmanager
    def track_phase(self, task: Task):
        token = media_phase.set(lambda **fields: self._note_phase(task, **fields))
        active = _active_task.set(task)
        try:
            yield
        finally:
            _active_task.reset(active)
            media_phase.reset(token)

    def _delete(self, ids: set[str]) -> None:
        if not ids:
            return
        with self._lock, self._open() as db:
            # A history retention policy must not convert a previously used V2 key
            # into a fresh paid generation. Keep only the scoped one-way digest.
            db.executemany(
                "INSERT OR IGNORE INTO retired_media_keys(digest) "
                "SELECT digest FROM tasks WHERE id=? AND digest IS NOT NULL",
                ((i,) for i in ids if self._tasks[i].request.get("model") in MEDIA_V2),
            )
            db.executemany("DELETE FROM tasks WHERE id=?", ((i,) for i in ids))
        for task_id in ids:
            self._tasks.pop(task_id, None)
            self._finished.pop(task_id, None)
        self._keys = {k: v for k, v in self._keys.items() if v not in ids}

    def _trim(self) -> None:
        # Keep ambiguous records and their scopes: hiding them is not proof of nonacceptance.
        closed = [tid for tid in self._finished if self._tasks[tid].execution.get("state") != "paused_unknown"]
        excess = len(closed) - self.max_kept
        if excess > 0:
            self._delete(set(islice(closed, excess)))

    def _insert(self, task: Task, digest: str | None = None) -> None:
        with self._lock, self._open() as db:
            # Acquire write lock immediately for atomic cross-process idempotency.
            # Unlike a UNIQUE migration, this leaves existing histories (including any old duplicates) intact.
            db.execute("BEGIN IMMEDIATE")
            inserted = db.execute(
                "INSERT INTO tasks(id, body, digest) SELECT ?, ?, ? "
                "WHERE ? IS NULL OR (NOT EXISTS(SELECT 1 FROM tasks WHERE digest=?) "
                "AND NOT EXISTS(SELECT 1 FROM retired_media_keys WHERE digest=?))",
                (task.id, task.model_dump_json(), digest, digest, digest, digest),
            )
            if not inserted.rowcount:
                if digest and db.execute("SELECT 1 FROM retired_media_keys WHERE digest=?", (digest,)).fetchone():
                    raise Conflict("Prior V2 submission history removed. No automatic replay.",
                                   code="idempotency_retired")
                raise Conflict("Another Router has reserved this operation; reconcile before retrying.",
                               code="idempotency_conflict")
        self._tasks[task.id] = task
        if digest:
            self._keys[digest] = task.id

    def _note_phase(self, task: Task, **fields) -> None:
        if fields.get("phase") == "dispatching" and "dispatchAt" in fields:
            audit = task.execution.get("dispatchHistory", [])
            evidence = {"accountId": task.execution.get("accountId"),
                        **{k: fields[k] for k in ("dispatchAt", "dispatchPrompt", "inputDigests", "inputDigest")
                           if k in fields}}
            task.execution["dispatchHistory"] = [*audit[-15:], evidence]
        elif fields.get("phase") == "refused" and task.execution.get("dispatchHistory"):
            task.execution["dispatchHistory"][-1]["outcome"] = "not_created"
        if artifact := fields.pop("localArtifact", None):
            task.execution.setdefault("localArtifacts", []).append(artifact)
        task.execution.update(fields)
        with self._lock, self._open() as db:
            db.execute("UPDATE tasks SET body=? WHERE id=?", (task.model_dump_json(), task.id))

    async def _complete(self, task: Task) -> None:
        self._normalize_outcome(task)
        task.updated_at = time.time()
        with self._lock, self._open() as db:
            db.execute("UPDATE tasks SET body=? WHERE id=?", (task.model_dump_json(), task.id))
        self._finished[task.id] = None
        self._trim()
        if self.on_finish:
            try:
                await self.on_finish(task)
            except Exception:
                log.exception("on_finish hook failed for task %s", task.id)

    def get(self, task_id: str) -> Task | None:
        return self._tasks.get(task_id)

    def _persisted_v2_view(self, body: str) -> Task:
        task = Task.model_validate_json(body)
        if not task.finished and not self._writer_lease.is_alive(task.execution.get("writerId")):
            # A read never writes task metadata or triggers a new job.
            self._interrupt(task)
        return task

    def get_for_api(self, task_id: str) -> Task | None:
        """V2 polling may use another Router process, including after a restart."""
        with self._lock:
            row = self._open().execute("SELECT body FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row:
            task = Task.model_validate_json(row[0])
            if task.request.get("model") in MEDIA_V2:
                if not task.finished and not self._writer_lease.is_alive(task.execution.get("writerId")):
                    self._interrupt(task)
                return task
        return self.get(task_id) if (legacy := self.get(task_id)) and legacy.request.get("model") not in MEDIA_V2 else None

    async def wait(self, task: Task) -> None:
        """A disconnected synchronous HTTP client must not cancel submitted work."""
        if running := self._running.get(task.id):
            await asyncio.shield(running)

    def list(self, limit: int = 100) -> list[Task]:
        return sorted(self._tasks.values(), key=lambda t: t.created_at, reverse=True)[:limit]

    @staticmethod
    def _digest(kind: str, key: str) -> str:
        return hashlib.sha256(f"{kind}\0{key}".encode()).hexdigest()

    def find_by_key(self, kind: str, key: str | None) -> Task | None:
        return self.get(self._keys.get(self._digest(kind, key), "")) if key else None

    def find_persisted_by_key(self, kind: str, key: str | None) -> Task | None:
        """Return the exact reserved V2 job without new work. Fail closed on old ambiguous rows."""
        if not key:
            return None
        with self._lock:
            rows = self._open().execute("SELECT body FROM tasks WHERE digest=? LIMIT 2",
                                        (self._digest(kind, key),)).fetchall()
        if len(rows) > 1:
            raise Conflict("Không thể xác định tác vụ duy nhất của khóa này.", code="idempotency_conflict")
        if not rows:
            return None
        task = Task.model_validate_json(rows[0][0])
        if task.request.get("model") in MEDIA_V2:
            return self._persisted_v2_view(rows[0][0])
        return task

    def guard_legacy_sync(self, kind: str, key: str) -> None:
        """A legacy sync job cannot consume a key belonging to live or retired V2 work."""
        digest = self._digest(kind, key)
        with self._lock:
            db = self._open()
            if db.execute("SELECT 1 FROM retired_media_keys WHERE digest=?", (digest,)).fetchone():
                raise Conflict("Prior V2 submission history removed.", code="idempotency_retired")
            if any(Task.model_validate_json(row[0]).request.get("model") in MEDIA_V2
                   for row in db.execute("SELECT body FROM tasks WHERE digest=?", (digest,))):
                raise Conflict("Key already used with another model.", code="idempotency_conflict")

    def reject_retired_key(self, kind: str, key: str) -> None:
        """Avoid another outbound reference download, even before the atomic insertion barrier."""
        with self._lock:
            if self._open().execute("SELECT 1 FROM retired_media_keys WHERE digest=?",
                                    (self._digest(kind, key),)).fetchone():
                raise Conflict("Prior V2 submission history removed.", code="idempotency_retired")

    def ensure_admission_unclaimed(self, kind: str, key: str) -> None:
        """Supplying a novel validation error must not eclipse a persisted prior receipt."""
        digest = self._digest(kind, key)
        with self._lock:
            db = self._open()
            if db.execute("SELECT 1 FROM retired_media_keys WHERE digest=?", (digest,)).fetchone():
                raise Conflict("Prior V2 submission history removed.", code="idempotency_retired")
            if db.execute("SELECT 1 FROM tasks WHERE digest=?", (digest,)).fetchone():
                raise Conflict("A Router reserved this operation; reconcile before retrying.",
                               code="idempotency_conflict")

    def submit(self, kind: str, request: dict[str, Any], runner: Runner, *,
               idempotency_key: str | None = None) -> Task:
        # V2's admission adapter checks persisted rows and compares signatures.
        # Never return an unchecked cached row to this caller instead of insertion.
        v2 = bool(request.get("private_output"))
        existing = None if v2 else self.find_by_key(kind, idempotency_key)
        if existing is not None:
            return existing
        execution = {"writerId": self._writer_lease.acquire()} if v2 else {}
        task = Task(kind=kind, request=request, execution=execution)
        self._insert(task, self._digest(kind, idempotency_key) if idempotency_key else None)
        self._unstarted.add(task.id)
        self._running[task.id] = asyncio.create_task(self._run(task, runner))
        return task

    def start_sync(self, kind: str, request: dict[str, Any]) -> Task:
        """Record a synchronous generation as a running task in history."""
        task = Task(kind=kind, status=TaskStatus.RUNNING, request=request)
        self._insert(task)
        return task

    async def finish_sync(
        self,
        task: Task,
        *,
        result: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        cancelled: bool = False,
    ) -> None:
        """Complete a synchronous task, persist it, and fire the on_finish hook."""
        if cancelled:
            task.status = TaskStatus.CANCELLED
        elif error is not None:
            task.status = TaskStatus.FAILED
            task.error = error
        else:
            task.status = TaskStatus.SUCCEEDED
            task.progress = 100
            task.result = result
        await self._complete(task)

    async def _run(self, task: Task, runner: Runner) -> None:
        last_write = 0.0

        def progress(p: int) -> None:
            nonlocal last_write
            previous = task.progress
            task.progress = max(task.progress, min(99, p))
            task.updated_at = time.time()
            # Save observed—not synthetic—progress for another worker serving a poll.
            if task.request.get("private_output") and task.progress != previous and time.monotonic() - last_write >= 0.25:
                self._note_phase(task)
                last_write = time.monotonic()

        self._unstarted.remove(task.id)
        token = media_phase.set(lambda **fields: self._note_phase(task, **fields))
        active = _active_task.set(task)
        try:
            async with self.resources.slot(task.kind) if self.resources else nullcontext():
                task.status = TaskStatus.RUNNING
                self._note_phase(task, state="running")
                task.result = await runner(progress)
            task.status = TaskStatus.SUCCEEDED
            task.progress = 100
        except asyncio.CancelledError:
            task.status = TaskStatus.CANCELLED
        except Muse2APIError as exc:
            task.status = TaskStatus.FAILED
            task.error = exc.to_body()["error"]
            task.error.pop("type", None)
        except Exception as exc:
            log.exception("task %s crashed", task.id)
            task.status = TaskStatus.FAILED
            task.error = {"message": str(exc), "code": "internal_error"}
        finally:
            _active_task.reset(active)
            media_phase.reset(token)
            self._running.pop(task.id, None)
            generation, task._fresh_generation = task._fresh_generation, None
            await self._complete(task)
            if (generation is not None and task.status == TaskStatus.SUCCEEDED
                    and task.result and task.error is None):
                try:
                    await generation()
                except Exception:
                    # Session scheduling is best effort, not a request failure,
                    # and never a reason to replay an accepted operation.
                    log.warning("Skipped session freshness update")

    def clear(self, *, failed_only: bool = False) -> int:
        """Forget finished tasks; queued and running ones always stay."""
        # Explicit history cleanup removes forensic content but keeps the
        # scoped digest and local task ID. Retiring that tombstone could turn an
        # old repost into a fresh paid submission.
        for task in self._tasks.values():
            if task.execution.get("state") != "paused_unknown" or (failed_only and task.status != TaskStatus.FAILED):
                continue
            task.request = {k: v for k, v in task.request.items() if k in {"model", "scope", "signature"}}
            task.execution = {"state": "paused_unknown", "recovery": "manual_redacted"}
            if task.error:
                task.error = {k: v for k, v in task.error.items()
                              if k in ("code", "category", "retryable", "acceptance")}
                task.error["message"] = "Prior submission remains unresolved; diagnostic data cleared"
            self._note_phase(task)
        gone = {t.id for t in self._tasks.values()
                if t.finished and t.execution.get("state") != "paused_unknown" and (not failed_only or t.status == TaskStatus.FAILED)}
        self._delete(gone)
        return len(gone)

    async def cancel(self, task_id: str) -> bool:
        running = self._running.get(task_id)
        if running is None:
            return False
        running.cancel()
        if task_id in self._unstarted:
            # Cancellation before the coroutine's first step skips its finally block.
            self._unstarted.remove(task_id)
            self._running.pop(task_id)
            await self.finish_sync(self._tasks[task_id], cancelled=True)
        return True

    async def shutdown(self) -> None:
        if self._recovery_worker:
            self._recovery_worker.cancel()
            await asyncio.gather(self._recovery_worker, return_exceptions=True)
            self._recovery_worker = None
        running = list(self._running.values())
        for task_id in list(self._running):
            await self.cancel(task_id)
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        if self._db is not None:
            self._db.close()
            self._db = None
        self._writer_lease.close()


_active_task: ContextVar[Task | None] = ContextVar("active_media_task", default=None)


def active_generation() -> Task | None:
    """Only return the current, running foreground generation; never a replay."""
    task = _active_task.get()
    if task and task.status == TaskStatus.RUNNING and task.execution.get("state") == "running":
        return task
    return None


def media_dispatched() -> bool:
    """Once dispatch begins, a later auth/proxy error cannot authorize replay.

    Sends that Muse definitely refused do not count."""
    task = _active_task.get()
    return bool(task and (task.execution.get("phase") == "dispatching" or any(
        sent.get("outcome") != "not_created" for sent in task.execution.get("dispatchHistory", []))))
