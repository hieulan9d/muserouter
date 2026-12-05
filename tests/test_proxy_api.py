"""The proxy list: admin API, attaching to accounts, and failing closed."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from muse2api.accounts.model import Account
from muse2api.accounts.proxy_store import ProxyStore
from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.drivers.mock import MockDriver
from muse2api.errors import ProxyStoreError, UpstreamProxyError

SECRET = "hunter2secret"
URL = f"socks5://bob:{SECRET}@proxy.example:1080"


def _add_proxy(client: TestClient, admin, **body) -> dict:
    response = client.post("/admin/proxies", headers=admin, json=body or {"url": URL})
    assert response.status_code == 200, response.text
    assert SECRET not in response.text
    return response.json()["data"][0]


def _add_account(client: TestClient, admin, **extra):
    return client.post("/admin/accounts", headers=admin,
                       json={"label": "a1", "cookies": {"hatch_sess": "x" * 20}, **extra})


def test_add_attach_and_never_show_password(client, admin, settings) -> None:
    proxy = _add_proxy(client, admin)
    assert proxy["url"] == "socks5://bob:***@proxy.example:1080"
    created = _add_account(client, admin, proxy_id=proxy["id"])
    assert created.json()["account"]["proxy_id"] == proxy["id"]
    for path in ("/admin/proxies", "/admin/accounts"):
        assert SECRET not in client.get(path, headers=admin).text
    listed = client.get("/admin/proxies", headers=admin).json()["data"][0]
    assert listed["accounts"] == [created.json()["account"]["id"]]
    assert SECRET in settings.proxies_file.read_text(encoding="utf-8")


def test_bulk_add_reports_bad_lines(client, admin) -> None:
    text = f"# comment\nUS-01 | host-a:1:u:{SECRET}\nnot a proxy {SECRET}\nhost-b:2"
    response = client.post("/admin/proxies", headers=admin, json={"text": text})
    assert SECRET not in response.text
    body = response.json()
    assert [p["name"] for p in body["data"]] == ["US-01", "host-b:2"]
    assert [e["line"] for e in body["errors"]] == [3]


def test_bad_single_address_is_400(client, admin) -> None:
    response = client.post("/admin/proxies", headers=admin, json={"url": f"ftp://u:{SECRET}@h:1"})
    assert response.status_code == 400
    assert SECRET not in response.text


def test_update_keeps_password_unless_a_new_address_is_given(client, admin, settings) -> None:
    proxy = _add_proxy(client, admin)
    client.patch(f"/admin/proxies/{proxy['id']}", headers=admin, json={"name": "new", "url": ""})
    stored = json.loads(settings.proxies_file.read_text(encoding="utf-8"))[0]
    assert (stored["name"], SECRET in stored["url"]) == ("new", True)


def test_proxy_in_use_cannot_be_deleted(client, admin) -> None:
    proxy = _add_proxy(client, admin)
    account = _add_account(client, admin, proxy_id=proxy["id"]).json()["account"]
    # A disabled account still counts.
    client.patch(f"/admin/accounts/{account['id']}", headers=admin, json={"enabled": False})
    response = client.delete(f"/admin/proxies/{proxy['id']}", headers=admin)
    assert response.status_code == 409
    assert "a1" in response.text
    # Leaving proxy_id out keeps the proxy; "" removes it.
    kept = client.patch(f"/admin/accounts/{account['id']}", headers=admin, json={"label": "a1"})
    assert kept.json()["account"]["proxy_id"] == proxy["id"]
    client.patch(f"/admin/accounts/{account['id']}", headers=admin, json={"proxy_id": ""})
    assert client.delete(f"/admin/proxies/{proxy['id']}", headers=admin).status_code == 200


def test_unknown_proxy_id_is_refused(client, admin) -> None:
    assert _add_account(client, admin, proxy_id="px_nope").status_code == 400
    assert client.get("/admin/accounts", headers=admin).json()["data"] == []
    account = _add_account(client, admin).json()["account"]
    response = client.patch(f"/admin/accounts/{account['id']}", headers=admin,
                            json={"proxy_id": "px_nope"})
    assert response.status_code == 400


def test_missing_proxy_blocks_the_account(tmp_path) -> None:
    store = ProxyStore(tmp_path / "proxies.json")
    assert store.resolve(Account()) == ""
    with pytest.raises(UpstreamProxyError):
        store.resolve(Account(proxy_id="px_gone"))
    with pytest.raises(UpstreamProxyError):
        MockDriver().resolve_proxy(Account(proxy_id="px_gone"))


def test_unreadable_file_blocks_proxied_accounts_and_is_kept(tmp_path) -> None:
    path = tmp_path / "proxies.json"
    path.write_text(f'[{{"url": "{URL}"', encoding="utf-8")
    store = ProxyStore(path)
    assert store.resolve(Account()) == ""
    with pytest.raises(UpstreamProxyError):
        store.resolve(Account(proxy_id="px_any"))
    with pytest.raises(ProxyStoreError) as info:
        store.add("host:1")
    assert SECRET not in str(info.value)
    assert path.read_text(encoding="utf-8").startswith("[{")


def test_old_accounts_file_still_loads(settings: Settings, admin) -> None:
    settings.ensure_dirs()
    settings.accounts_file.write_text('[{"id": "acc_old", "label": "old"}]', encoding="utf-8")
    with TestClient(create_app(settings, MockDriver(delay=0))) as client:
        assert client.get("/admin/accounts", headers=admin).json()["data"][0]["proxy_id"] == ""


def test_test_result_is_stored(client, admin, monkeypatch) -> None:
    async def fake(url: str) -> dict:
        assert SECRET in url
        return {"ok": True, "exit_ip": "203.0.113.7", "latency_ms": 5, "error": ""}

    monkeypatch.setattr("muse2api.api.routes.admin.probe_proxy", fake)
    proxy = _add_proxy(client, admin)
    assert client.post(f"/admin/proxies/{proxy['id']}/test", headers=admin).json()["ok"]
    listed = client.get("/admin/proxies", headers=admin).json()["data"][0]
    assert listed["last_test"]["exit_ip"] == "203.0.113.7"


def test_unsaved_address_can_be_tested_and_is_not_stored(client, admin, monkeypatch) -> None:
    async def fake(url: str) -> dict:
        return {"ok": url == URL, "exit_ip": "203.0.113.7", "latency_ms": 5, "error": ""}

    monkeypatch.setattr("muse2api.api.routes.admin.probe_proxy", fake)
    response = client.post("/admin/proxies/test-url", headers=admin, json={"url": URL})
    assert response.json()["ok"]
    assert client.get("/admin/proxies", headers=admin).json()["data"] == []
