"""One event-loop-local admission queue shared by all generation requests."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any, Literal

import psutil
from pydantic import BaseModel, ConfigDict, Field

from ..errors import Muse2APIError

log = logging.getLogger(__name__)
_PRESETS = {"ultra": (1, 15), "eco": (2, 30), "balanced": (4, 60), "high": (8, 180), "turbo": (20, 20)}
_SAMPLE_SECONDS = 2.0
_MAX_PAUSE_SECONDS = 30.0
_QUEUE_SIZE = 128


class QueueFull(Muse2APIError):
    status_code = 503
    code = "queue_full"


class _Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["auto", "ultra", "eco", "balanced", "high", "turbo", "custom"] = "auto"
    max_concurrent: int = Field(default=4, ge=1, le=32)
    idle_seconds: int = Field(default=60, ge=0, le=3600)
    ram_mb: int = Field(default=0, ge=0, le=1048576)


def _resolve(settings: _Settings) -> _Settings:
    mode = settings.mode
    if mode == "custom":
        return settings
    if mode == "auto":
        gb = psutil.virtual_memory().total / (1024 ** 3)
        mode = "ultra" if gb <= 4.5 else "eco" if gb <= 8.5 else "balanced" if gb <= 16.5 else "high"
    settings.max_concurrent, settings.idle_seconds = _PRESETS[mode]
    return settings


def _rss(process: psutil.Process) -> int:
    try:
        return process.memory_info().rss
    except (psutil.Error, OSError):
        return 0  # child exited during collection, or not readable


class ResourceController:
    def __init__(self, data_dir: Path) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        self._file = data_dir / "resources.json"
        self._active = 0
        self._probe_active = 0
        self._waiting: deque[asyncio.Event] = deque()
        self._sample_at = 0.0
        self._cached: dict[str, float] = {}
        try:
            settings = _Settings.model_validate_json(self._file.read_bytes())
        except FileNotFoundError:
            settings = _Settings()
        except (ValueError, OSError):
            log.warning("Cannot read resource preferences, using automatic mode")
            settings = _Settings()
        self._settings = _resolve(settings)

    def configure(self, changes: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(changes, dict):
            raise ValueError("Expected a settings object")
        settings = _resolve(_Settings.model_validate(self._settings.model_dump() | changes))
        temp = self._file.with_suffix(".tmp")
        temp.write_text(settings.model_dump_json(), encoding="utf-8")
        temp.replace(self._file)
        self._settings = settings
        self._notify_head()
        return self.snapshot()

    @property
    def effective_idle_seconds(self) -> int:
        return self._settings.idle_seconds

    @property
    def effective_max_concurrent(self) -> int:
        return self._settings.max_concurrent

    def _metrics(self) -> dict[str, float]:
        now = time.monotonic()
        if not self._cached or now >= self._sample_at:
            proc = psutil.Process()
            try:
                children = proc.children(recursive=True)
            except (psutil.Error, OSError):
                children = []
            self._cached = {
                "cpu_percent": psutil.cpu_percent(),
                "ram_percent": psutil.virtual_memory().percent,
                "disk_percent": psutil.disk_usage(str(self._file.parent)).percent,
                "process_mb": round(_rss(proc) / 1048576, 1),
                "children_mb": round(sum(map(_rss, children)) / 1048576, 1),
            }
            self._sample_at = now + _SAMPLE_SECONDS
        return self._cached

    def _capacity(self, metrics: dict[str, float]) -> tuple[int, str]:
        cap = self._settings.max_concurrent
        budget = self._settings.ram_mb
        rss = metrics["process_mb"] + metrics["children_mb"]
        ram = metrics["ram_percent"]
        if budget and rss >= budget:
            return 0, "paused"
        if cap >= 10:
            if ram >= 95:
                return 0, "paused"
            for threshold, ratio in ((90, 0.1), (85, 0.3), (80, 0.5), (75, 0.7)):
                if ram >= threshold:
                    slots = max(1, round(cap * ratio))
                    return min(slots, max(1, cap // 2)) if metrics["cpu_percent"] >= 90 else slots, "reduced"
        elif ram >= 85:
            return 0, "paused"
        if metrics["ram_percent"] >= 75 or metrics["cpu_percent"] >= 90:
            return max(1, cap // 2), "reduced"
        return cap, "normal"

    def snapshot(self) -> dict[str, Any]:
        metrics = self._metrics()
        limit, pressure = self._capacity(metrics)
        return {
            **metrics, "active": self._active, "waiting": len(self._waiting),
            "limit": limit, "pressure": pressure, "settings": self._settings.model_dump(),
        }

    def _notify_head(self) -> None:
        if self._waiting:
            self._waiting[0].set()

    @contextmanager
    def probe_slot(self, *, limit: int = 1):
        """Try once without lining up in front of customers. No acquired ticket on deferral."""
        if self._probe_active >= min(limit, 2):
            yield "probe_busy"
            return
        if self._waiting:
            yield "customers"
            return
        metrics = self._metrics()
        slots, pressure = self._capacity(metrics)
        if pressure == "paused" or metrics["ram_percent"] >= 85:
            yield "ram"
            return
        if metrics["cpu_percent"] >= 90:
            yield "cpu"
            return
        if (self._active + self._probe_active >= slots or
                (self._probe_active and (pressure != "normal" or slots - self._active < 3
                 or metrics["cpu_percent"] >= 70 or metrics["ram_percent"] >= 70))):
            yield "capacity"
            return
        self._probe_active += 1
        try:
            yield None
        finally:
            self._probe_active -= 1
            self._notify_head()

    @asynccontextmanager
    async def slot(self, kind: str) -> AsyncIterator[None]:
        if len(self._waiting) >= _QUEUE_SIZE:
            raise QueueFull(f"Generation queue full, retry {kind} later")
        ticket = asyncio.Event()
        self._waiting.append(ticket)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _MAX_PAUSE_SECONDS
        try:
            # Only the head samples pressure. Others sleep until they reach the front.
            while self._waiting[0] is not ticket:
                await ticket.wait()
            while True:
                metrics = self._metrics()
                limit, pressure = self._capacity(metrics)
                # A soft budget below the idle footprint must not deadlock the queue.
                occupied = self._active + int(self._probe_active)
                if occupied < limit or (not occupied and metrics["ram_percent"] < 95
                                        and loop.time() >= deadline):
                    break
                ticket.clear()
                if pressure == "normal":
                    await ticket.wait()
                else:
                    timer = loop.call_later(_SAMPLE_SECONDS, ticket.set)
                    try:
                        await ticket.wait()
                    finally:
                        timer.cancel()
            self._active += 1
        finally:
            self._waiting.remove(ticket)
            self._notify_head()
        started = time.time()
        start_rss = metrics["process_mb"]
        try:
            yield
        finally:
            self._active -= 1
            self._notify_head()
            log.info("Finished %s started_at=%s router_rss_start_mb=%s router_rss_end_mb=%s",
                     kind, started, start_rss, round(_rss(psutil.Process()) / 1048576, 1))
