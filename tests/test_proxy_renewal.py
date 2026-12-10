"""Session renewal through a proxy: the route used and how failures are classed."""

from __future__ import annotations

import httpx
import pytest

from muse2api.accounts.keepalive import renew_account
from muse2api.accounts.model import Account, AccountStatus
from muse2api.accounts.pool import AccountPool
from muse2api.accounts.store import JsonAccountStore
from muse2api.drivers.http.driver import HttpDriver
from muse2api.errors import UpstreamAuthError, UpstreamProxyError
from muse2api.upstream import muse

PROXY = "http://u:secretvalue@proxy.example:8080"


def _fake_client(monkeypatch, handler) -> list[dict]:
    """Replace httpx.AsyncClient; return the keyword arguments it was given."""
    real, seen = httpx.AsyncClient, []

    def build(**kwargs):
        seen.append(dict(kwargs))
        kwargs.pop("proxy", None)
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(muse.httpx, "AsyncClient", build)
    return seen


async def test_renewal_uses_only_the_given_proxy(monkeypatch) -> None:
    seen = _fake_client(monkeypatch, lambda _: httpx.Response(200, json={"status": "assigned"}))
    assert (await muse.renew_session({"hatch_sess": "x"}, proxy=PROXY)).ok
    assert (seen[0]["proxy"], seen[0]["trust_env"]) == (PROXY, False)
    await muse.renew_session({"hatch_sess": "x"})
    assert "proxy" not in seen[1]
    assert "trust_env" not in seen[1]


@pytest.mark.parametrize(("status", "proxy", "error"), [
    (401, PROXY, UpstreamAuthError),
    (401, "", UpstreamAuthError),
    (403, "", UpstreamAuthError),
    (403, PROXY, UpstreamProxyError),
])
async def test_rejections(monkeypatch, status, proxy, error) -> None:
    _fake_client(monkeypatch, lambda _: httpx.Response(status))
    with pytest.raises(error):
        await muse.renew_session({"hatch_sess": "x"}, proxy=proxy)


async def test_unreachable_proxy_keeps_the_account(monkeypatch, settings, tmp_path) -> None:
    def refuse(request):
        message = f"cannot connect to {PROXY}"
        raise httpx.ConnectError(message, request=request)

    _fake_client(monkeypatch, refuse)
    pool = AccountPool(JsonAccountStore(tmp_path / "accounts.json"))
    account = await pool.upsert(Account(cookies={"hatch_sess": "x"}, proxy_id="px_1"))
    driver = HttpDriver(settings)
    driver.resolve_proxy = lambda _: PROXY
    result = await renew_account(pool, driver, account.id)
    assert result["ok"] is False
    assert "secretvalue" not in result["error"]
    assert account.status == AccountStatus.ACTIVE
    assert "proxy" in account.last_error


async def test_pace_proxy_handshake_limits_authenticated_socks5() -> None:
    from muse2api.net.proxy import _AUTH_PACERS, pace_proxy_handshake

    _AUTH_PACERS.clear()
    now = [100.0]
    sleeps: list[float] = []

    async def fake_sleep(dt: float) -> None:
        sleeps.append(round(dt, 3))
        now[0] += dt

    nord = "socks5://svc_user:secret@dallas.us.socks.nordhold.net:1080"
    try:
        for _ in range(7):
            await pace_proxy_handshake(nord, sleep=fake_sleep, clock=lambda: now[0])

        # First 6 calls spaced by at least 1.5s; 7th call waits for the 65s window to slide.
        assert len(sleeps) == 6
        assert sleeps[:5] == [1.5] * 5
        assert sleeps[5] > 50.0

        # Exempt proxies (local / test .example / HTTP) never sleep.
        exempt_sleeps: list[float] = []

        async def no_sleep(dt: float) -> None:
            exempt_sleeps.append(dt)

        for url in (
            "socks5://u:p@proxy.example:1080",
            "socks5://u:p@127.0.0.1:1080",
            "http://u:p@dallas.us.socks.nordhold.net:8080",
        ):
            await pace_proxy_handshake(url, sleep=no_sleep, clock=lambda: now[0])
        assert exempt_sleeps == []
    finally:
        _AUTH_PACERS.clear()


async def test_proxy_error_trips_auth_circuit_breaker_without_retry(monkeypatch) -> None:
    from muse2api.net.proxy import _AUTH_PACERS, check_proxy_auth_circuit

    _AUTH_PACERS.clear()
    calls = 0
    now = 500.0
    nord = "socks5://svc_user:secret@dallas.us.socks.nordhold.net:1080"

    def handler(request):
        nonlocal calls
        calls += 1
        raise httpx.ProxyError("Invalid username/password", request=request)

    _fake_client(monkeypatch, handler)

    async def no_sleep(_dt: float) -> None:
        return None

    try:
        with pytest.raises(UpstreamProxyError, match="ProxyError"):
            await muse.renew_session(
                {"hatch_sess": "x"}, wake_vm=False, proxy=nord, sleep=no_sleep, clock=lambda: now
            )
        assert calls == 1
        assert check_proxy_auth_circuit(nord, clock=lambda: now) > 100.0

        # Immediate second call fails fast from the circuit breaker with zero network traffic.
        with pytest.raises(UpstreamProxyError, match="cooldown"):
            await muse.renew_session(
                {"hatch_sess": "x"}, wake_vm=False, proxy=nord, sleep=no_sleep, clock=lambda: now
            )
        assert calls == 1
    finally:
        _AUTH_PACERS.clear()


async def test_renew_account_clears_error_and_cooling_when_ok(monkeypatch, settings, tmp_path) -> None:
    _fake_client(monkeypatch, lambda _: httpx.Response(200, json={"status": "assigned"}))
    pool = AccountPool(JsonAccountStore(tmp_path / "accounts.json"))
    account = await pool.upsert(Account(
        cookies={"hatch_sess": "x"},
        status=AccountStatus.COOLING,
        cooldown_until=9999999999.0,
        last_error="session request through the proxy failed (ProxyError)",
    ))
    driver = HttpDriver(settings)
    result = await renew_account(pool, driver, account.id)
    assert result["ok"] is True
    updated = pool.get(account.id)
    assert updated is not None
    assert updated.status == AccountStatus.ACTIVE
    assert updated.cooldown_until == 0.0
    assert updated.last_error is None
