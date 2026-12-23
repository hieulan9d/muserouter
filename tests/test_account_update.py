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


def test_account_priority_create_update_and_validation(client, admin):
    # Default priority is 3.
    account_id = _add(client, admin)
    assert _stored(client, account_id).priority == 3

    # Create with explicit priority 1.
    res = client.post("/admin/accounts", headers=admin,
                      json={"label": "vip", "cookies": {"hatch_sess": "v"}, "priority": 1})
    assert res.status_code == 200, res.text
    assert res.json()["account"]["priority"] == 1
    assert _stored(client, res.json()["account"]["id"]).priority == 1

    # Patch priority to 2.
    patch = client.patch(f"/admin/accounts/{account_id}", headers=admin, json={"priority": 2})
    assert patch.status_code == 200, patch.text
    assert patch.json()["account"]["priority"] == 2
    assert _stored(client, account_id).priority == 2

    # Out-of-range priority is rejected.
    bad_low = client.patch(f"/admin/accounts/{account_id}", headers=admin, json={"priority": 0})
    bad_high = client.patch(f"/admin/accounts/{account_id}", headers=admin, json={"priority": 6})
    assert bad_low.status_code == 400
    assert bad_high.status_code == 400
    assert _stored(client, account_id).priority == 2
