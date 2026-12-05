"""Replacing an account's cookies from the dashboard."""

from __future__ import annotations


def _add(client, admin):
    res = client.post("/admin/accounts", headers=admin, json={"cookies": {"hatch_sess": "old"}})
    return res.json()["account"]["id"]


def _stored(client, account_id):
    return client.app.state.services.pool.get(account_id)


def test_cookie_string_replaces_cookies(client, admin):
    account_id = _add(client, admin)
    res = client.patch(f"/admin/accounts/{account_id}", headers=admin,
                       json={"cookies": "hatch_sess=new; hatch_vml=v"})
    assert res.status_code == 200, res.text
    assert _stored(client, account_id).cookies == {"hatch_sess": "new", "hatch_vml": "v"}


def test_cookie_export_list_keeps_expiry(client, admin):
    account_id = _add(client, admin)
    export = [{"name": "hatch_sess", "value": "new", "expirationDate": 2000000000.5}]
    res = client.patch(f"/admin/accounts/{account_id}", headers=admin, json={"cookies": export})
    assert res.status_code == 200, res.text
    assert _stored(client, account_id).cookie_expires == {"hatch_sess": 2000000000}


def test_paste_without_session_cookie_changes_nothing(client, admin):
    account_id = _add(client, admin)
    res = client.patch(f"/admin/accounts/{account_id}", headers=admin,
                       json={"label": "renamed", "cookies": "hatch_vml=v"})
    assert res.status_code == 400
    assert _stored(client, account_id).cookies == {"hatch_sess": "old"}
    assert _stored(client, account_id).label == ""
