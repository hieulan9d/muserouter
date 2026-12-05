"""Browser driver: one context per account, each on that account's proxy."""

from __future__ import annotations

import itertools

import pytest

from muse2api.accounts import Account
from muse2api.config import Settings
from muse2api.drivers.browser import driver as driver_module
from muse2api.drivers.browser.driver import BrowserDriver, _Tab
from muse2api.errors import UpstreamProxyError
from muse2api.net.proxy import TunnelError

SECRET = "secretvalue"
PROXIES = {"px_a": f"http://u:{SECRET}@a.example:1", "px_b": "socks5://b.example:2"}


class _FakeSession:
    closed = False

    async def close(self) -> None:
        self.closed = True


class _FakeBrowser:
    closed = False

    def __init__(self) -> None:
        self.ids = itertools.count(1)
        self.created: dict[str, dict] = {}
        self.disposed: list[str] = []

    async def send(self, method: str, params: dict) -> dict:
        if method == "Target.createBrowserContext":
            context_id = f"ctx{next(self.ids)}"
            self.created[context_id] = params
            return {"browserContextId": context_id}
        if method == "Target.disposeBrowserContext":
            self.disposed.append(params["browserContextId"])
        return {}


@pytest.fixture
async def driver(tmp_path, monkeypatch):
    drv = BrowserDriver(Settings(_env_file=None, data_dir=tmp_path, account_max_concurrency=2))  # type: ignore[call-arg]
    drv._browser = _FakeBrowser()  # type: ignore[assignment]
    proxies = dict(PROXIES)

    def resolve(account: Account) -> str:
        if not account.proxy_id:
            return ""
        if account.proxy_id not in proxies:
            message = "gone"
            raise UpstreamProxyError(message)
        return proxies[account.proxy_id]

    async def fake_open(account: Account) -> _Tab:
        context_id = await drv._context(account)
        return _Tab(account.id, context_id, "t", _FakeSession())  # type: ignore[arg-type]

    monkeypatch.setattr(drv, "_open_tab", fake_open)
    drv.resolve_proxy = resolve  # type: ignore[method-assign]
    drv.proxies = proxies  # type: ignore[attr-defined]
    yield drv
    await drv._close_relays()


async def test_each_account_gets_its_own_relay(driver) -> None:
    a = await driver._checkout(Account(id="a", proxy_id="px_a"))
    b = await driver._checkout(Account(id="b", proxy_id="px_b"))
    plain = await driver._checkout(Account(id="c"))
    created = driver._browser.created
    servers = [created[t.context_id].get("proxyServer") for t in (a, b)]
    assert servers[0] != servers[1]
    assert all(s.startswith("http://127.0.0.1:") for s in servers)
    assert "proxyServer" not in created[plain.context_id]
    assert SECRET not in str(created)


async def test_change_lets_the_busy_tab_finish_on_the_old_context(driver) -> None:
    account = Account(id="a", proxy_id="px_a")
    busy = await driver._checkout(account)
    account.proxy_id = "px_b"
    await driver.proxy_changed(account)
    assert driver._browser.disposed == []
    new = await driver._checkout(account)
    assert new.context_id != busy.context_id
    assert driver._routes[new.context_id][0] == PROXIES["px_b"]
    await driver._checkin(busy)
    assert driver._browser.disposed == [busy.context_id]
    assert busy.context_id not in driver._routes
    assert driver._contexts["a"] == new.context_id


async def test_idle_tab_is_not_reused_after_a_silent_change(driver) -> None:
    account = Account(id="a")
    direct = await driver._checkout(account)
    await driver._checkin(direct)
    account.proxy_id = "px_a"
    proxied = await driver._checkout(account)
    assert direct.closed
    assert proxied.context_id != direct.context_id
    assert direct.context_id in driver._browser.disposed


async def test_editing_the_proxy_address_replaces_the_context(driver) -> None:
    account = Account(id="a", proxy_id="px_a")
    first = await driver._checkout(account)
    await driver._checkin(first)
    driver.proxies["px_a"] = "http://other.example:9"
    assert (await driver._checkout(account)).context_id != first.context_id


async def test_missing_proxy_closes_the_tabs_and_refuses(driver) -> None:
    account = Account(id="a", proxy_id="px_a")
    tab = await driver._checkout(account)
    await driver._checkin(tab)
    del driver.proxies["px_a"]
    with pytest.raises(UpstreamProxyError):
        await driver._checkout(account)
    assert tab.closed
    assert len(driver._browser.created) == 1  # no direct context in its place


async def test_dead_proxy_is_reported_as_such(driver, monkeypatch) -> None:
    async def fail(*_args) -> None:
        message = "cannot connect to the proxy"
        raise TunnelError(message)

    monkeypatch.setattr(driver_module, "check_tunnel", fail)
    tab = await driver._checkout(Account(id="a", proxy_id="px_a"))
    with pytest.raises(UpstreamProxyError) as info:
        await driver._blame_proxy(tab)
    assert SECRET not in str(info.value)
    await driver._blame_proxy(await driver._checkout(Account(id="c")))  # no proxy: silent
