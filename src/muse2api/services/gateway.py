"""Gateway: runs driver calls on pooled accounts with automatic failover."""

from __future__ import annotations

import asyncio
import logging
import types
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, nullcontext
from functools import wraps
from typing import Any, TypeVar, cast

from ..accounts.model import Account
from ..accounts.pool import AccountPool, Lease
from ..core.models import IMAGE_V2, MEDIA_V2
from ..drivers.base import ChatRequest, ImageRequest, MediaResult, MuseDriver, VideoRequest
from ..errors import (
    AccountUnavailable,
    NoAccountAvailable,
    UpstreamError,
    UpstreamRefused,
    UpstreamTimeout,
)
from .events import EventBus, current_job_id
from .request_log import note_account
from .resources import ResourceController
from .tasks import active_generation, media_dispatched, note_media_phase, note_not_created

# Only failures proving the generation was not accepted can move to another
# account. A disconnect after clicking Send is not such proof; Muse's own definite
# refusal is (note_not_created), and only a quota refusal is worth another account.
_MEDIA_SAFE_FAILOVER = frozenset({
    "media_preflight_connection", "upstream_auth_failed",
    "upstream_proxy_failed", "upstream_quota_exhausted",
})

log = logging.getLogger(__name__)
T = TypeVar("T")

_ANONYMOUS = Account(id="anonymous", label="driver without accounts")
MediaRequest = ImageRequest | VideoRequest


_T = TypeVar("_T")


class _AsyncContextManager(AbstractAsyncContextManager[_T]):
    """Compact async-context-manager decorator (stdlib-compatible semantics)."""

    def __init__(self, func: Callable[..., AsyncIterator[_T]], args: tuple[Any, ...],
                 kwargs: dict[str, Any]) -> None:
        self._func = func
        self._args = args
        self._kwargs = kwargs
        self._agen: AsyncGenerator[_T, Any] | None = None

    async def __aenter__(self) -> _T:
        agen = self._func(*self._args, **self._kwargs)
        self._agen = cast(AsyncGenerator[_T, Any], agen)
        return await self._agen.__anext__()

    async def __aexit__(self, typ: type[BaseException] | None,
                        value: BaseException | None,
                        traceback: types.TracebackType | None) -> bool:
        if self._agen is None:
            return False
        try:
            if typ is not None:
                await self._agen.athrow(cast(BaseException, value))
            else:
                await self._agen.__anext__()
        except StopAsyncIteration:
            return False
        except BaseException as exc:
            if typ is not None and issubclass(typ, type(exc)):
                return False
            raise
        return False


def _asynccontextmanager(
    func: Callable[..., AsyncIterator[_T]],
) -> Callable[..., _AsyncContextManager[_T]]:
    @wraps(func)
    def helper(*args: Any, **kwargs: Any) -> _AsyncContextManager[_T]:
        return _AsyncContextManager(func, args, kwargs)

    return helper


class Gateway:
    def __init__(
        self,
        pool: AccountPool,
        driver: MuseDriver,
        *,
        max_failover: int = 2,
        events: EventBus | None = None,
        resources: ResourceController | None = None,
    ) -> None:
        self.pool = pool
        self.driver = driver
        self.max_failover = max_failover
        self.events = events
        self.resources = resources

    def require_media_ready(self, req: MediaRequest) -> None:
        """A ready chat composer alone is not proof that an explicit V2 job can run."""
        if req.model not in MEDIA_V2:
            return
        caps = self.driver.capabilities
        supported = caps.image_v2 if req.model == IMAGE_V2 else caps.video_v2
        if self.driver.requires_account:
            self.pool.require_media_ready(req)
        elif self.driver.name != "mock":
            raise AccountUnavailable(category="model_unverified")
        if not supported:
            raise AccountUnavailable(category="model_unverified")

    def media_available(self, model: str) -> bool:
        """A cheap rejection before fetching private reference URLs. Never authorizes a send."""
        caps = self.driver.capabilities
        supported = caps.image_v2 if model == IMAGE_V2 else caps.video_v2
        if not supported or model not in MEDIA_V2:
            return False
        if not self.driver.requires_account:
            return self.driver.name == "mock"
        return self.pool.media_available(model)

    def _filter(self, req: MediaRequest | None) -> dict[str, MediaRequest]:
        if req is not None and req.model in MEDIA_V2 and self.driver.requires_account:
            return {"media_request": req}
        return {}

    def _note_leased(self, account: Account) -> None:
        note_account(account.id)
        note_media_phase(accountId=account.id, phase="leased", remoteRef=None, principalProof=None)
        if self.events is not None and (job_id := current_job_id.get()):
            self.events.update_job(
                job_id,
                account_id=account.id,
                account_label=account.label or account.id,
                stage="generating",
            )

    @_asynccontextmanager
    async def _lease(self, exclude: list[str], hint: str | None,
                     kind: str | None = None, req: MediaRequest | None = None) -> AsyncIterator[Lease]:
        if not self.driver.requires_account and not self.pool.all():
            self._note_leased(_ANONYMOUS)
            yield Lease(_ANONYMOUS)
            return
        async with self.pool.lease(exclude=exclude, hint=hint, kind=kind, **self._filter(req)) as lease:
            self._note_leased(lease.account)
            scope = epoch = None
            # Only a reviewed browser binding can supply both provider and
            # session identity. A legacy chat attachment alone cannot prove
            # that it was freshly generated for this exact request.
            if (req is not None and req.model in MEDIA_V2 and self.driver.requires_account
                    and self.driver.name == "browser" and self.pool.readiness_enabled):
                from ..drivers.browser.driver import BrowserDriver
                from ..drivers.browser.verification import registered_binding

                if (type(self.driver) is BrowserDriver and self.driver.settings.driver == "browser"
                        and registered_binding(self.driver.media_binding) is not None):
                    scope = self.pool.readiness_scope(lease.account)
                    epoch = self.pool.readiness(lease.account).epoch
            yield lease
            if scope and req is not None and lease.error is None:
                try:
                    if self.pool.readiness(lease.account).epoch is epoch:
                        self._defer_generation(lease.account, scope, req)
                except Exception:
                    # An optional health signal must not mask returned media
                    # or become an upstream failure or replay trigger.
                    log.warning("No usable session freshness receipt")

    def _defer_generation(self, account: Account, scope: str, req: MediaRequest) -> None:
        """Bind fresh dispatch to the same current lease, then wait for full local QC."""
        task = active_generation()
        kind = "image" if isinstance(req, ImageRequest) else "video"
        if (task is None or current_job_id.get() != task.id or task.kind != kind
                or req.model not in MEDIA_V2 or task.request.get("model") != req.model
                or task.request.get("simulated") is not False
                or task._fresh_generation is not None or not media_dispatched()):
            return
        execution = task.execution
        refs = ("remoteRef", "principalProof", "providerResultRef")
        identity = tuple(execution.get(k) for k in refs)
        if (execution.get("accountId") != account.id or execution.get("correlation") != "verified"
                or execution.get("actualModel") != req.model
                or execution.get("selectedModel") != req.model
                or not all(isinstance(value, str) and value for value in identity)):
            return
        ticket = self.pool.issue_success_ticket(account, scope, kind=kind)
        if not ticket:
            return
        cancel = req.cancel

        async def confirmed() -> None:
            evidence = task.execution
            check = evidence.get("outputCheck") or {}
            if (cancel is not None and cancel.is_set() or evidence.get("state") != "completed"
                    or evidence.get("accountId") != account.id or evidence.get("correlation") != "verified"
                    or tuple(evidence.get(k) for k in refs) != identity
                    or evidence.get("actualModel") != task.request.get("model")
                    or not check.get("artifact_id") or not check.get("sha256")
                    or not any(artifact.get("kind") == kind
                               and artifact.get("routerResultId") == check["artifact_id"]
                               and artifact.get("sha256") == check["sha256"]
                               for artifact in evidence.get("localArtifacts", []))):
                return
            await self.pool.record_generation_success(
                account, scope, kind=kind, verified=True, ticket=ticket,
            )

        task._fresh_generation = confirmed

    def _should_retry(self, exc: UpstreamError, attempt: int, tried: list[str],
                      kind: str | None = None, req: MediaRequest | None = None) -> bool:
        # With no other account to switch to, a retry would only replace the real
        # error with "no usable account in pool".
        return ((kind not in ("image", "video") or (exc.code in _MEDIA_SAFE_FAILOVER and not media_dispatched()))
                and exc.retryable and attempt < self.max_failover
                and self.pool.has_alternative(tried, kind, **self._filter(req)))

    async def chat_stream(self, req: ChatRequest) -> AsyncIterator[str]:
        tried: list[str] = []
        for attempt in range(self.max_failover + 1):
            slot = self.resources.slot("chat") if self.resources else nullcontext()
            async with slot, self._lease(tried, req.conversation_hint) as lease:
                emitted = False
                try:
                    async for delta in self.driver.chat_stream(lease.account, req):
                        emitted = True
                        yield delta
                except UpstreamError as exc:
                    lease.fail(exc)
                    tried.append(lease.account.id)
                    # Once text reached the client we cannot transparently switch accounts.
                    if emitted or not self._should_retry(exc, attempt, tried):
                        raise
                    log.warning("chat failed on %s (%s), failing over", lease.account.id, exc)
                    continue
                return

    async def chat_complete(self, req: ChatRequest) -> str:
        """Non-streaming chat: the driver's final reply text, with failover."""
        async with self.resources.slot("chat") if self.resources else nullcontext():
            return await self._run(lambda acc: self.driver.chat_complete(acc, req),
                                   hint=req.conversation_hint)

    async def _run(self, fn: Callable[[Account], Awaitable[T]], hint: str | None = None,
                   kind: str | None = None, req: MediaRequest | None = None) -> T:
        tried: list[str] = []
        for attempt in range(self.max_failover + 1):
            async with self._lease(tried, hint, kind, req) as lease:
                try:
                    return await fn(lease.account)
                except UpstreamError as exc:
                    lease.fail(exc)
                    tried.append(lease.account.id)
                    note_not_created(exc)
                    if not self._should_retry(exc, attempt, tried, kind, req):
                        if kind == "video" and (
                            exc.code in {"video_workspace_stalled", "video_wait_expired"}
                            or (exc.code not in _MEDIA_SAFE_FAILOVER and exc.retryable)
                        ):
                            raise UpstreamTimeout(
                                "Chưa xác minh được kết quả tạo video. Kiểm tra lịch sử trước khi gửi lại.",
                                code="media_submission_unknown",
                            ) from exc
                        raise
                    log.warning("call failed on %s (%s), failing over", lease.account.id, exc)
        message = "unreachable"
        raise AssertionError(message)

    async def generate_image(self, req: ImageRequest) -> list[MediaResult]:
        self.require_media_ready(req)
        if self.driver.name == "gemini":
            # Its errors already say what happened and whether anything was sent.
            try:
                return await self._run(lambda acc: self.driver.generate_image(acc, req), kind="image", req=req)
            except NoAccountAvailable as exc:
                exc.acceptance = "not_created"
                raise
        # Keep the same job and exclude each failing account for its entire lifetime.
        limit = max(0, self.max_failover)
        tried: list[str] = []
        for attempt in range(limit + 1):
            if req.cancel and req.cancel.is_set():
                raise asyncio.CancelledError
            try:
                async with self._lease(tried, None, "image", req) as lease:
                    try:
                        result = await self.driver.generate_image(lease.account, req)
                    except UpstreamError as exc:
                        lease.fail(exc)
                        tried.append(lease.account.id)
                        note_not_created(exc)
                        raise
                if not result or any(not item.data for item in result):
                    raise UpstreamRefused("Muse AI không trả về tệp ảnh.", code="image_not_generated")
                return result
            except UpstreamRefused as exc:
                if exc.code == "upstream_quota_exhausted" and self._should_retry(exc, attempt, tried, "image", req):
                    log.warning("image refused on %s (%s), failing over", tried[-1], exc)
                    continue
                raise
            except (UpstreamError, ConnectionError, TimeoutError) as exc:
                if isinstance(exc, UpstreamError) and exc.code == "media_preflight_connection":
                    if media_dispatched():
                        raise UpstreamTimeout("Submission requires reconciliation.", code="media_submission_unknown") from exc
                    if not exc.retryable or attempt >= (limit if self.pool.all() else min(2, limit)):
                        raise
                    if self.pool.all() and not self.pool.has_alternative(tried, "image", **self._filter(req)):
                        raise
                    log.warning("Lỗi kết nối trước khi gửi ảnh, thử lại %d/%d", attempt + 1, limit)
                    await asyncio.sleep(min(2.0, 0.5 * 2**attempt))
                    continue
                if isinstance(exc, UpstreamTimeout) and exc.code in {"image_workspace_stalled", "image_wait_expired"}:
                    raise UpstreamTimeout(
                        "Chưa xác minh được kết quả tạo ảnh. Kiểm tra lịch sử trước khi gửi lại.",
                        code="media_submission_unknown",
                    ) from exc
                if isinstance(exc, (UpstreamTimeout, TimeoutError)):
                    raise UpstreamTimeout(
                        "Hết thời gian chờ ảnh. Kiểm tra lịch sử trước khi gửi lại.",
                        code="media_submission_unknown",
                    ) from exc
                if isinstance(exc, UpstreamError) and exc.code in {
                    "upstream_auth_failed", "upstream_proxy_failed", "upstream_quota_exhausted",
                }:
                    if attempt < limit and self._should_retry(exc, attempt, tried, "image", req):
                        continue
                    message = {
                        "upstream_auth_failed": "Muse AI không xác thực được tài khoản.",
                        "upstream_proxy_failed": "Không kết nối được với Muse AI qua proxy.",
                        "upstream_quota_exhausted": "Tài khoản Muse AI đã hết hạn mức.",
                    }[exc.code]
                    if exc.muse_message:
                        message = f"{message.rstrip('.')} — Muse: {exc.muse_message}"
                    failure = type(exc)(message, code=exc.code, provider_code=exc.provider_code,
                                        cooldown_until=exc.cooldown_until, muse_message=exc.muse_message)
                    failure.acceptance = exc.acceptance
                    raise failure from exc
                if isinstance(exc, UpstreamError) and exc.code != "upstream_error":
                    raise
                if isinstance(exc, ConnectionError):
                    raise UpstreamTimeout("Mất kết nối khi tạo ảnh. Kiểm tra lịch sử trước khi gửi lại.",
                                          code="media_submission_unknown") from exc
                raise UpstreamError("Tạo hoặc nhận ảnh thất bại. Kiểm tra lịch sử trước khi gửi lại.",
                                    code="media_submission_unknown") from exc
        raise AssertionError("unreachable")

    async def chat_complete_on(self, account_id: str, req: ChatRequest) -> str:
        """One reply from the named account, with no failover: tells whether it can."""
        async with self.pool.lease_account(account_id) as lease:
            self._note_leased(lease.account)
            return await self.driver.chat_complete(lease.account, req)

    async def generate_video(self, req: VideoRequest) -> MediaResult:
        self.require_media_ready(req)
        return await self._run(lambda acc: self.driver.generate_video(acc, req), kind="video", req=req)

    async def generate_video_on(self, account_id: str, req: VideoRequest) -> MediaResult:
        """One video on the named account, with no failover: tells whether it can."""
        self.require_media_ready(req)
        async with self.pool.lease_account(account_id, kind="video", **self._filter(req)) as lease:
            self._note_leased(lease.account)
            try:
                return await self.driver.generate_video(lease.account, req)
            except UpstreamError as exc:
                note_not_created(exc)
                raise
