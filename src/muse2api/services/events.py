"""In-memory async pub/sub event bus for real-time swarm live monitoring (SSE)."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator
from contextvars import ContextVar
from typing import Any

# Active job_id for the current async task/request; read by Gateway on account lease.
current_job_id: ContextVar[str | None] = ContextVar("current_job_id", default=None)

_MAX_RECENT_EVENTS = 80
_SUBSCRIBER_QUEUE_SIZE = 256


class EventBus:
    """Tracks active generation jobs and broadcasts lifecycle events to SSE clients."""

    def __init__(self, *, max_recent: int = _MAX_RECENT_EVENTS) -> None:
        self.active_jobs: dict[str, dict[str, Any]] = {}
        self.recent_events: deque[dict[str, Any]] = deque(maxlen=max_recent)
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._seq: int = 0

    def _next_id(self) -> str:
        self._seq += 1
        return f"ev_{self._seq}"

    def _active_list(self) -> list[dict[str, Any]]:
        now = time.time()
        out: list[dict[str, Any]] = []
        for job in self.active_jobs.values():
            copy = dict(job)
            copy["elapsed_ms"] = max(0, int((now - float(copy["started_at"])) * 1000))
            out.append(copy)
        return out

    def _make_event(self, ev_type: str, job: dict[str, Any], ts: float) -> dict[str, Any]:
        return {
            "id": self._next_id(),
            "ts": ts,
            "type": ev_type,
            "job_id": job["job_id"],
            "kind": job["kind"],
            "model": job["model"],
            "key_name": job["key_name"],
            "account_id": job["account_id"],
            "account_label": job["account_label"],
            "stage": job["stage"],
            "progress": job["progress"],
            "prompt": job["prompt"],
            "media_url": job["media_url"],
            "media_mime": job["media_mime"],
            "status": job["status"],
            "error": job["error"],
            "elapsed_ms": job["elapsed_ms"],
            "total_tokens": job["total_tokens"],
        }

    def _broadcast(self, payload: dict[str, Any]) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass

    def start_job(
        self,
        job_id: str,
        *,
        kind: str,
        model: str = "",
        prompt: str = "",
        key_name: str = "admin",
        account_id: str = "",
        account_label: str = "",
    ) -> None:
        now = time.time()
        job: dict[str, Any] = {
            "job_id": job_id,
            "kind": kind,
            "model": model or "",
            "prompt": (prompt or "")[:140],
            "key_name": key_name or "admin",
            "account_id": account_id or "",
            "account_label": account_label or account_id or "",
            "stage": "queued",
            "progress": None,
            "preview": "",
            "media_url": "",
            "media_mime": "",
            "status": "running",
            "error": "",
            "started_at": now,
            "finished_at": None,
            "elapsed_ms": 0,
            "total_tokens": 0,
        }
        self.active_jobs[job_id] = job
        ev = self._make_event("started", job, now)
        self.recent_events.appendleft(ev)
        self._broadcast({
            "type": "started",
            "job": dict(job),
            "event": ev,
            "active_jobs": self._active_list(),
        })

    def update_job(
        self,
        job_id: str,
        *,
        stage: str | None = None,
        progress: int | float | None = None,
        account_id: str | None = None,
        account_label: str | None = None,
        preview: str | None = None,
    ) -> None:
        job = self.active_jobs.get(job_id)
        if job is None:
            return
        if stage is not None:
            job["stage"] = stage
        if progress is not None:
            # A new account can restart at zero; only finish_job reports success.
            job["progress"] = max(job["progress"] or 0, min(99, int(progress)))
        if account_id is not None:
            job["account_id"] = account_id
            if account_label is None and not job["account_label"]:
                job["account_label"] = account_id
        if account_label is not None:
            job["account_label"] = account_label
        if preview is not None:
            job["preview"] = preview[:160]
        job["elapsed_ms"] = max(0, int((time.time() - float(job["started_at"])) * 1000))
        self._broadcast({
            "type": "update",
            "job": dict(job),
            "active_jobs": self._active_list(),
        })

    def finish_job(
        self,
        job_id: str,
        *,
        status: str = "succeeded",
        media_url: str = "",
        media_mime: str = "",
        error: str = "",
        total_tokens: int = 0,
    ) -> None:
        job = self.active_jobs.pop(job_id, None)
        if job is None:
            return
        now = time.time()
        job["status"] = status
        job["stage"] = "done" if status == "succeeded" else "failed"
        job["finished_at"] = now
        job["elapsed_ms"] = max(0, int((now - float(job["started_at"])) * 1000))
        if status == "succeeded" and job["progress"] is not None:
            job["progress"] = 100
        job["media_url"] = media_url or ""
        job["media_mime"] = media_mime or ""
        job["error"] = (error or "")[:300]
        job["total_tokens"] = int(total_tokens or 0)
        ev = self._make_event("finished", job, now)
        self.recent_events.appendleft(ev)
        self._broadcast({
            "type": "finished",
            "job": dict(job),
            "event": ev,
            "active_jobs": self._active_list(),
        })

    def snapshot(self) -> dict[str, Any]:
        return {
            "active_jobs": self._active_list(),
            "recent_events": list(self.recent_events),
        }

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=_SUBSCRIBER_QUEUE_SIZE)
        self._subscribers.add(q)
        try:
            while True:
                yield await q.get()
        finally:
            self._subscribers.discard(q)
