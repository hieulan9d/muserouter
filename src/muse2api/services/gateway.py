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
from ..drivers.base import ChatRequest, ImageRequest, MediaResult, MuseDriver, VideoRequest
from ..errors import UpstreamError, UpstreamRefused, UpstreamTimeout

from .events import EventBus, current_job_id
from .request_log import note_account
from .resources import ResourceController

# Only failures proving the generation was not accepted can move to another
# account. A disconnect after clicking Send is not such proof.
_MEDIA_SAFE_FAILOVER = frozenset({
    "media_preflight_connection", "upstream_auth_failed",
    "upstream_proxy_failed", "upstream_quota_exhausted",
})

from .tasks import note_media_phase

log = logging.getLogger(__name__)
T = TypeVar("T")

_ANONYMOUS = Account(id="anonymous", label="driver without accounts")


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
                     kind: str | None = None) -> AsyncIterator[Lease]:
        if not self.driver.requires_account and not self.pool.all():
            self._note_leased(_ANONYMOUS)
            yield Lease(_ANONYMOUS)
            return
        async with self.pool.lease(exclude=exclude, hint=hint, kind=kind) as lease:
            self._note_leased(lease.account)
            yield lease

    def _should_retry(self, exc: UpstreamError, attempt: int, tried: list[str],
                      kind: str | None = None) -> bool:
        # With no other account to switch to, a retry would only replace the real
        # error with "no usable account in pool".
        return ((kind not in ("image", "video") or exc.code in _MEDIA_SAFE_FAILOVER)
                and exc.retryable and attempt < self.max_failover
                and self.pool.has_alternative(tried, kind))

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
                   kind: str | None = None) -> T:
        tried: list[str] = []
        for attempt in range(self.max_failover + 1):
            async with self._lease(tried, hint, kind) as lease:
                try:
                    return await fn(lease.account)
                except UpstreamError as exc:
                    lease.fail(exc)
                    tried.append(lease.account.id)
                    if not self._should_retry(exc, attempt, tried, kind):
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
        # Keep the same job and exclude each failing account for its entire lifetime.
        limit = max(0, self.max_failover)
        tried: list[str] = []
        for attempt in range(limit + 1):
            if req.cancel and req.cancel.is_set():
                raise asyncio.CancelledError
            try:
                async with self._lease(tried, None, "image") as lease:
                    try:
                        result = await self.driver.generate_image(lease.account, req)
                    except UpstreamError as exc:
                        lease.fail(exc)
                        tried.append(lease.account.id)
                        raise
                if not result or any(not item.data for item in result):
                    raise UpstreamRefused("Muse AI không trả về tệp ảnh.", code="image_not_generated")
                return result
            except UpstreamRefused:
                raise
            except (UpstreamError, ConnectionError, TimeoutError) as exc:
                if isinstance(exc, UpstreamError) and exc.code == "media_preflight_connection":
                    if not exc.retryable or attempt >= (limit if self.pool.all() else min(2, limit)):
                        raise
                    if self.pool.all() and not self.pool.has_alternative(tried, "image"):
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
                    if attempt < limit and self._should_retry(exc, attempt, tried, "image"):
                        continue
                    message = {
                        "upstream_auth_failed": "Muse AI không xác thực được tài khoản.",
                        "upstream_proxy_failed": "Không kết nối được với Muse AI qua proxy.",
                        "upstream_quota_exhausted": "Tài khoản Muse AI đã hết hạn mức.",
                    }[exc.code]
                    raise type(exc)(message, code=exc.code) from exc
                if isinstance(exc, UpstreamError) and exc.code != "upstream_error":
                    raise
                if isinstance(exc, ConnectionError):
                    raise UpstreamTimeout("Mất kết nối khi tạo ảnh. Kiểm tra lịch sử trước khi gửi lại.",
                                          code="media_submission_unknown") from exc
                raise UpstreamError("Tạo hoặc nhận ảnh thất bại. Kiểm tra lịch sử trước khi gửi lại.",
                                    code="media_submission_unknown") from exc
        raise AssertionError("unreachable")

    async def generate_video(self, req: VideoRequest) -> MediaResult:
        return await self._run(lambda acc: self.driver.generate_video(acc, req), kind="video")

    async def generate_video_on(self, account_id: str, req: VideoRequest) -> MediaResult:
        """One video on the named account, with no failover: tells whether it can."""
        async with self.pool.lease_account(account_id) as lease:
            self._note_leased(lease.account)
            return await self.driver.generate_video(lease.account, req)
