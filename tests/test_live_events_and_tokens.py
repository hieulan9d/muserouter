from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from contextlib import aclosing
from pathlib import Path

from fastapi.testclient import TestClient
from tests.conftest import ADMIN_KEY

from muse2api.config import Settings
from muse2api.services.events import EventBus
from muse2api.services.request_log import RequestLog

# ---- EventBus unit tests ----

async def test_event_bus_lifecycle_and_subscribe() -> None:
    bus = EventBus()
    received: list[dict] = []

    async def consumer() -> None:
        async with aclosing(bus.subscribe()) as events:  # leaving the loop alone does not close it
            async for ev in events:
                received.append(ev)
                if len(received) == 3:
                    break

    task = asyncio.create_task(consumer())
    await asyncio.sleep(0)  # let subscriber register

    bus.start_job(
        "job_1",
        kind="video",
        model="muse-video",
        prompt="A cinematic ocean wave " * 20,
        key_name="alice",
    )
    snap1 = bus.snapshot()
    assert len(snap1["active_jobs"]) == 1
    assert snap1["active_jobs"][0]["job_id"] == "job_1"
    assert snap1["active_jobs"][0]["status"] == "running"
    assert len(snap1["active_jobs"][0]["prompt"]) <= 140
    assert len(snap1["recent_events"]) == 1
    assert snap1["recent_events"][0]["type"] == "started"

    bus.update_job(
        "job_1",
        stage="generating",
        progress=45,
        account_id="acc_1",
        account_label="Acc One",
        preview="rendering frame 45",
    )
    snap2 = bus.snapshot()
    assert snap2["active_jobs"][0]["account_id"] == "acc_1"
    assert snap2["active_jobs"][0]["account_label"] == "Acc One"
    assert snap2["active_jobs"][0]["progress"] == 45
    assert snap2["active_jobs"][0]["stage"] == "generating"

    bus.finish_job(
        "job_1",
        status="succeeded",
        media_url="http://test/v1/media/vid_1.mp4",
        media_mime="video/mp4",
        total_tokens=12505,
    )
    snap3 = bus.snapshot()
    assert snap3["active_jobs"] == []
    assert len(snap3["recent_events"]) == 2
    latest = snap3["recent_events"][0]
    assert latest["type"] == "finished"
    assert latest["status"] == "succeeded"
    assert latest["media_url"] == "http://test/v1/media/vid_1.mp4"
    assert latest["media_mime"] == "video/mp4"
    assert latest["total_tokens"] == 12505

    await asyncio.wait_for(task, timeout=2.0)
    assert [e["type"] for e in received] == ["started", "update", "finished"]
    # Subscriber queue cleaned up after exit
    assert len(bus._subscribers) == 0


# ---- /admin/events SSE auth & init snapshot ----

def test_admin_events_auth_and_init_sse(client: TestClient, auth: dict[str, str], admin: dict[str, str]) -> None:
    # Missing / invalid auth -> 401
    assert client.get("/admin/events").status_code == 401
    assert client.get("/admin/events", params={"token": "wrong-key"}).status_code == 401
    assert client.get("/admin/events", headers=auth).status_code == 401

    # Valid query param ?token=<admin_key> -> 200 SSE with immediate event: init
    with client.stream("GET", "/admin/events", params={"token": ADMIN_KEY}) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        lines: list[str] = []
        for line in resp.iter_lines():
            lines.append(line)
            if line.startswith("data: "):
                break
        assert any(ln == "event: init" for ln in lines)
        data_line = next(ln for ln in lines if ln.startswith("data: "))
        payload = json.loads(data_line[len("data: "):])
        assert "active_jobs" in payload and "recent_events" in payload
        assert isinstance(payload["active_jobs"], list)
        assert isinstance(payload["recent_events"], list)

    # Valid Authorization: Bearer <admin_key> -> 200 SSE
    with client.stream("GET", "/admin/events", headers=admin) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        for line in resp.iter_lines():
            if line.startswith("data: "):
                payload = json.loads(line[len("data: "):])
                assert "active_jobs" in payload
                break


# ---- Legacy DB auto-migration & RequestLog token stats ----

async def test_request_log_legacy_migration_and_token_stats(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_requests.db"
    # Create a legacy schema without prompt_tokens / completion_tokens / total_tokens
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE requests (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            ts          REAL    NOT NULL,
            method      TEXT    NOT NULL,
            path        TEXT    NOT NULL,
            model       TEXT,
            key_id      TEXT,
            key_name    TEXT,
            account_id  TEXT,
            status_code INTEGER NOT NULL,
            latency_ms  INTEGER NOT NULL,
            stream      INTEGER NOT NULL DEFAULT 0,
            poll        INTEGER NOT NULL DEFAULT 0,
            error       TEXT,
            client_ip   TEXT,
            user_agent  TEXT,
            task_id     TEXT
        );
    """)
    now = time.time()
    conn.execute(
        "INSERT INTO requests (ts, method, path, model, key_id, key_name, account_id, "
        "status_code, latency_ms) VALUES (?, 'POST', '/v1/chat/completions', 'gpt-4o', "
        "'k_old', 'old-key', 'acc_1', 200, 50)",
        (now - 60,),
    )
    conn.commit()
    conn.close()

    rlog = RequestLog(db_path)
    await rlog.open()

    # Legacy row preserved with 0 tokens
    rows_before = (await rlog.query())["data"]
    assert len(rows_before) == 1
    assert rows_before[0]["prompt_tokens"] == 0
    assert rows_before[0]["completion_tokens"] == 0
    assert rows_before[0]["total_tokens"] == 0

    # Add new rows with token counts
    await rlog.add({
        "ts": now - 30,
        "method": "POST",
        "path": "/v1/chat/completions",
        "model": "gpt-4o",
        "key_id": "k_new",
        "key_name": "alice",
        "account_id": "acc_1",
        "status_code": 200,
        "latency_ms": 120,
        "prompt_tokens": 100,
        "completion_tokens": 250,
        "total_tokens": 350,
    })
    await rlog.add({
        "ts": now - 10,
        "method": "POST",
        "path": "/v1/images/generations",
        "model": "muse-image",
        "key_id": "k_new",
        "key_name": "alice",
        "account_id": "acc_2",
        "status_code": 200,
        "latency_ms": 500,
        "prompt_tokens": 20,
        "completion_tokens": 1000,
        "total_tokens": 1020,
    })

    st = await rlog.stats("1h")
    assert st["totals"]["prompt_tokens"] == 120
    assert st["totals"]["completion_tokens"] == 1250
    assert st["totals"]["total_tokens"] == 1370
    assert st["totals"]["requests"] == 3

    by_key = {row["key_id"]: row for row in st["by_key"]}
    assert by_key["k_new"]["key_name"] == "alice"
    assert by_key["k_new"]["requests"] == 2
    assert by_key["k_new"]["prompt_tokens"] == 120
    assert by_key["k_new"]["completion_tokens"] == 1250
    assert by_key["k_new"]["total_tokens"] == 1370

    by_acc = {row["account_id"]: row for row in st["by_account"]}
    assert by_acc["acc_1"]["total_tokens"] == 350
    assert by_acc["acc_2"]["total_tokens"] == 1020

    by_model = {row["model"]: row for row in st["by_model"]}
    assert by_model["gpt-4o"]["total_tokens"] == 350
    assert by_model["muse-image"]["total_tokens"] == 1020

    await rlog.close()


# ---- End-to-end API token tracking + live events ----

def test_end_to_end_tokens_and_events(
    client: TestClient,
    admin: dict[str, str],
    settings: Settings,
) -> None:
    key = client.post("/admin/keys", headers=admin, json={"name": "tester"}).json()
    headers = {"Authorization": f"Bearer {key['api_key']}"}

    # 1. Non-streaming chat
    r_chat = client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "gpt-4o", "messages": [{"role": "user", "content": "Hello world from test!"}]},
    )
    assert r_chat.status_code == 200

    # 2. Streaming chat
    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers=headers,
        json={"model": "gpt-4o", "stream": True, "messages": [{"role": "user", "content": "Stream test prompt"}]},
    ) as r_stream:
        assert r_stream.status_code == 200
        list(r_stream.iter_lines())

    # 3. Sync image generation
    r_img = client.post(
        "/v1/images/generations",
        headers=headers,
        json={"prompt": "a red fox in snow", "n": 2},
    )
    assert r_img.status_code == 200

    # 4. Video generation (async)
    r_vid = client.post(
        "/v1/videos",
        headers=headers,
        json={"prompt": "ocean sunset waves", "duration": 5},
    )
    assert r_vid.status_code == 200
    vid_id = r_vid.json()["id"]
    for _ in range(100):
        st_vid = client.get(f"/v1/videos/{vid_id}", headers=headers).json()
        if st_vid["status"] in ("succeeded", "failed", "completed"):
            break
        time.sleep(0.01)

    # Check /admin/stats
    stats = client.get("/admin/stats", headers=admin, params={"window": "1h"}).json()
    assert stats["totals"]["total_tokens"] >= 14500  # 2*1000 (image) + 5*2500 (video) + chats
    assert stats["totals"]["prompt_tokens"] > 0
    assert stats["totals"]["completion_tokens"] > 0

    by_key = {row["key_name"]: row for row in stats["by_key"]}
    assert "tester" in by_key
    assert by_key["tester"]["requests"] == 4
    assert by_key["tester"]["total_tokens"] == stats["totals"]["total_tokens"]

    # Check /admin/requests rows carry token fields
    reqs = client.get("/admin/requests", headers=admin, params={"hide_polls": "true"}).json()["data"]
    assert len(reqs) == 4
    for row in reqs:
        assert row["total_tokens"] > 0
        assert row["prompt_tokens"] > 0
        assert row["completion_tokens"] > 0

    # Check EventBus snapshot via /admin/events
    with client.stream("GET", "/admin/events", params={"token": ADMIN_KEY}) as resp:
        assert resp.status_code == 200
        data_line = next(ln for ln in resp.iter_lines() if ln.startswith("data: "))
        snap = json.loads(data_line[len("data: "):])
        finished = [ev for ev in snap["recent_events"] if ev["type"] == "finished"]
        kinds = {ev["kind"] for ev in finished}
        assert {"chat", "image", "video"}.issubset(kinds)
        img_ev = next(ev for ev in finished if ev["kind"] == "image")
        assert img_ev["media_url"].startswith("http")
        assert img_ev["media_mime"].startswith("image/")
        assert img_ev["total_tokens"] >= 2000
        vid_ev = next(ev for ev in finished if ev["kind"] == "video")
        assert vid_ev["media_url"].startswith("http")
        assert vid_ev["media_mime"].startswith("video/")
        assert vid_ev["total_tokens"] >= 12500
