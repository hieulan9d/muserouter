"""Background task manager for long-running jobs (video generation, batch images, ...)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from enum import Enum
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field, ValidationError

from ..errors import Muse2APIError

if TYPE_CHECKING:
    from .resources import ResourceController

log = logging.getLogger(__name__)

Runner = Callable[[Callable[[int], None]], Awaitable[dict[str, Any]]]


class TaskStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Task(BaseModel):
    id: str = Field(default_factory=lambda: "task_" + uuid.uuid4().hex[:16])
    kind: str
    status: TaskStatus = TaskStatus.QUEUED
    progress: int = 0
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    request: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None

    @property
    def finished(self) -> bool:
        return self.status in (TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED)


class TaskManager:
    def __init__(self, path: Path, *, max_kept: int = 500,
                 resources: ResourceController | None = None,
                 on_finish: Callable[[Task], Awaitable[None]] | None = None) -> None:
        self.path = path
        self.max_kept = max_kept
        self.resources = resources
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
    def _interrupt(task: Task) -> bool:
        if task.finished:
            return False
        task.status = TaskStatus.FAILED
        task.error = {"message": "interrupted by server restart", "code": "interrupted"}
        task.updated_at = time.time()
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
                if self._interrupt(task):
                    interrupted.append(task.id)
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

    def _delete(self, ids: set[str]) -> None:
        if not ids:
            return
        with self._lock, self._open() as db:
            db.executemany("DELETE FROM tasks WHERE id=?", ((i,) for i in ids))
        for task_id in ids:
            self._tasks.pop(task_id, None)
            self._finished.pop(task_id, None)
        self._keys = {k: v for k, v in self._keys.items() if v not in ids}

    def _trim(self) -> None:
        excess = len(self._finished) - self.max_kept
        if excess > 0:
            self._delete(set(islice(self._finished, excess)))

    def _insert(self, task: Task, digest: str | None = None) -> None:
        with self._lock, self._open() as db:
            db.execute("INSERT INTO tasks(id, body, digest) VALUES (?, ?, ?)",
                       (task.id, task.model_dump_json(), digest))
        self._tasks[task.id] = task
        if digest:
            self._keys[digest] = task.id

    async def _complete(self, task: Task) -> None:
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

    def list(self, limit: int = 100) -> list[Task]:
        return sorted(self._tasks.values(), key=lambda t: t.created_at, reverse=True)[:limit]

    @staticmethod
    def _digest(kind: str, key: str) -> str:
        return hashlib.sha256(f"{kind}\0{key}".encode()).hexdigest()

    def find_by_key(self, kind: str, key: str | None) -> Task | None:
        return self.get(self._keys.get(self._digest(kind, key), "")) if key else None

    def submit(self, kind: str, request: dict[str, Any], runner: Runner, *,
               idempotency_key: str | None = None) -> Task:
        existing = self.find_by_key(kind, idempotency_key)
        if existing is not None:
            return existing
        task = Task(kind=kind, request=request)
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
        def progress(p: int) -> None:
            task.progress = max(task.progress, min(99, p))
            task.updated_at = time.time()

        self._unstarted.remove(task.id)
        try:
            async with self.resources.slot(task.kind) if self.resources else nullcontext():
                task.status = TaskStatus.RUNNING
                task.result = await runner(progress)
            task.status = TaskStatus.SUCCEEDED
            task.progress = 100
        except asyncio.CancelledError:
            task.status = TaskStatus.CANCELLED
        except Muse2APIError as exc:
            task.status = TaskStatus.FAILED
            task.error = {"message": exc.message, "code": exc.code}
        except Exception as exc:
            log.exception("task %s crashed", task.id)
            task.status = TaskStatus.FAILED
            task.error = {"message": str(exc), "code": "internal_error"}
        finally:
            self._running.pop(task.id, None)
            await self._complete(task)

    def clear(self, *, failed_only: bool = False) -> int:
        """Forget finished tasks; queued and running ones always stay."""
        gone = {t.id for t in self._tasks.values()
                if t.finished and (not failed_only or t.status == TaskStatus.FAILED)}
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
        running = list(self._running.values())
        for task_id in list(self._running):
            await self.cancel(task_id)
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        if self._db is not None:
            self._db.close()
            self._db = None
