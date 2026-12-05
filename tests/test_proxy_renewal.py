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
