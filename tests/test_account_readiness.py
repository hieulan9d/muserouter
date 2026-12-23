import pytest

from muse2api.accounts.model import Account
from muse2api.accounts.readiness import account_scope
from muse2api.errors import AccountUnavailable


def test_readiness_api_auth_and_pre_dispatch(client, auth, admin):
    pool=client.app.state.services.pool
    pool.readiness_enabled=True
    assert client.get("/v1/availability").status_code==401
    assert client.get("/v1/availability?kind=image",headers=auth).json()["state"]=="unavailable"
    assert client.get("/admin/accounts",headers=admin).json()["availability"]["state"]=="unavailable"
    response=client.post("/v1/chat/completions",headers=auth,json={
        "model":"muse-chat","messages":[{"role":"user","content":"offline"}]})
    assert response.status_code==503
    assert response.json()["error"]["acceptance"]=="not_created"
    assert not client.app.state.services.events.active_jobs


async def test_readiness_scoped_and_recovers(settings):
    from muse2api.app import create_app
    from muse2api.drivers.mock import MockDriver
    pool=create_app(settings, MockDriver(delay=0)).state.services.pool
    pool.readiness_enabled=True
    account=await pool.upsert(Account(cookies={"dummy":"one"}))
    assert pool.availability()["state"]=="unknown"
    scope=account_scope(account)
    await pool.record_readiness(account,"unknown","provider",scope)
    assert pool.availability()["reason"]=="provider"
    assert pool._candidates([])[0]==[]
    assert not pool.has_alternative([])
    await pool.record_readiness(account,"signed_out","account",scope)
    assert pool.availability()["state"]=="unavailable"
    with pytest.raises(AccountUnavailable):
        pool.require_ready("image")
    await pool.record_readiness(account,"eligible",None,scope)
    assert pool._candidates([])[0]==[account]
    assert pool.has_alternative([])
    assert pool.readiness(account).last_recovered_at is not None
    account.cookies={"dummy":"two"}
    await pool.record_readiness(account,"eligible",None,scope)
    assert pool.availability()["state"]=="unknown"
    assert pool._candidates([])[0]==[]
    assert not pool.has_alternative([])


@pytest.mark.parametrize("auth_path,challenge,ready,expected",[
    ("/thread/new",False,True,"eligible"),
    ("/login",False,False,"signed_out"),
    ("/",False,False,"signed_out"),
    ("/thread/new",True,True,"challenge"),
    ("/thread/new",False,False,"unknown"),
])
async def test_browser_probe_only_navigates_and_reads(auth_path,challenge,ready,expected,monkeypatch):
    from types import SimpleNamespace

    from muse2api.drivers.browser import dom
    from muse2api.drivers.browser.driver import BrowserDriver
    commands=[]
    async def send(method,params):
        commands.append(method)
    async def evaluate(expr,timeout):
        if expr==dom.PAGE_STATE:
            return {"ready":ready,"path":auth_path,"inputEnabled":ready,"hasInput":ready,"hydration":"hydrated"}
        return {"host":"muse.ai","path":auth_path,"challenge":challenge,"account":auth_path in ("/","/login"),
                "targetVisible":ready,"targetEditable":ready,"alternatives":0 if auth_path=="/" else 1}
    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def isolated(account):
        yield "isolated"
    async def open_tab(account,*,context_id):
        assert context_id=="isolated"
        return SimpleNamespace(target_id='probe',session=SimpleNamespace(send=send,evaluate=evaluate))
    async def close_tab(target_id, session):
        commands.append("close")
    async def pause(_):
        pass
    monkeypatch.setattr("muse2api.drivers.browser.driver.asyncio.sleep",pause)
    driver=SimpleNamespace(_open_tab=open_tab,_isolated_probe_context=isolated,_close_probe_target=close_tab)
    state, reason, evidence=await BrowserDriver.probe_readiness(driver,Account())
    assert state==expected
    assert evidence["alternate_visible_count"]==(0 if auth_path=="/" else 1)
    assert commands==["Page.navigate","close"]

def test_existing_image_idempotency_receipt_remains_visible_while_gated(client, auth):
    headers={**auth,"Idempotency-Key":"exact-existing-image"}
    request={"model":"muse-image","prompt":"offline mock","async":True}
    accepted=client.post("/v1/images/generations",headers=headers,json=request)
    assert accepted.status_code==200
    client.app.state.services.pool.readiness_enabled=True
    replay=client.post("/v1/images/generations",headers=headers,json=request)
    assert replay.status_code==200
    assert replay.json()["id"]==accepted.json()["id"]
    denied=client.post("/v1/images/generations",headers={**auth,"Idempotency-Key":"new-image"},json=request)
    assert denied.status_code==503
    assert denied.json()["error"]["acceptance"]=="not_created"

async def test_recover_rejected_session_only_after_fresh_browser_check(settings):
    from muse2api.accounts.model import AccountStatus
    from muse2api.app import create_app
    from muse2api.drivers.mock import MockDriver
    pool=create_app(settings, MockDriver(delay=0)).state.services.pool
    pool.readiness_enabled=True
    account=await pool.upsert(Account(cookies={"dummy":"one"}))
    old=account_scope(account)
    account.status=AccountStatus.INVALID
    evidence=dict(same_origin=True,new_thread_path=True,target_visible=True,target_editable=True,
                  auth_ui=False,challenge_ui=False)
    await pool.record_readiness(account,"eligible",None,old,evidence)
    assert account.status==AccountStatus.INVALID
    scope=account_scope(account)
    await pool.record_readiness(account,"unknown","network",scope)
    assert not pool.has_alternative([])
    await pool.record_readiness(account,"eligible",None,scope,evidence)
    assert pool.has_alternative([])
    assert pool.readiness(account).last_recovered_at
    assert (await pool.store.load())[0].status==AccountStatus.ACTIVE
