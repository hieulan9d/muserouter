"""Optional offline Dashboard integration: disposable browser + ASGI mock + synthetic files.

Run from the repository root with a Python that has Playwright, Chromium and the
project dev dependencies. Requires local FFmpeg and ffprobe. No TCP listener,
real browser profile, saved credentials, remote model or persistent Router data.
"""
from __future__ import annotations

import io
import json
import os
import re
import secrets
import tempfile
import wave
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright  # pyright: ignore[reportMissingImports]

from muse2api.accounts.media import MediaEvidence, VerifiedCombination, VerifiedSlot
from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.core.media_refs import _run
from muse2api.drivers.mock import MockDriver, _solid_png

ORIGIN = "https://router.invalid"


def run(tmp: Path) -> None:
    exact_prompt = "  Tạo video dài 30 giây, quay cận một chiếc đèn thử.\nGiữ nguyên các tệp mẫu.  "
    key = secrets.token_hex(16)
    settings = Settings(
        _env_file=None, data_dir=tmp / "data", driver="mock", api_key=secrets.token_hex(16),
        admin_key=key, keepalive_enabled=False,
    )
    app = create_app(settings, MockDriver(delay=0))
    # Only host pressure sampling is synthetic. Other suites can consume RAM
    # concurrently; leave the actual admission queue and runner behavior intact.
    app.state.services.resources._metrics = lambda: {
        "cpu_percent": 5, "ram_percent": 30, "disk_percent": 10,
        "process_mb": 32, "children_mb": 0,
    }
    allowed = {"/dashboard", "/admin/status", "/admin/accounts", "/admin/keys",
               "/admin/proxies", "/admin/license", "/v1/models"}
    errors: list[str] = []
    submissions: list[dict] = []
    outcomes: list[dict] = []
    preflights: list[str] = []
    submitted_preflights: list[dict] = []
    downloads: list[str] = []
    withheld = False
    profile = "mock"
    model = "muse-video-2.0"
    proof = VerifiedCombination(model, 30, "16:9", (
        VerifiedSlot("image", "first_frame", "image/png", 65536),
        VerifiedSlot("video", "previous_video", "video/webm", 1048576, 5),
        VerifiedSlot("audio", "voice", "audio/wav", 65536, 5),
    ))
    drop_first_response = True
    lookups = 0

    audio = io.BytesIO()
    with wave.open(audio, "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        output.writeframes(b"\0\0" * 16000)
    clip = tmp / "fixture.webm"
    _run("ffmpeg", [
        "-nostdin", "-f", "lavfi", "-i", "testsrc2=size=96x64:rate=12",
        "-t", "1", "-an", "-c:v", "libvpx", "-threads", "1", str(clip),
    ])
    pic = {"name": "local-only.png", "mimeType": "image/png", "buffer": _solid_png(64, 64, (4, 12, 64))}
    refs = [
        pic,
        {"name": "local-only.wav", "mimeType": "audio/wav", "buffer": audio.getvalue()},
        {"name": "local-only.webm", "mimeType": "video/webm", "buffer": clip.read_bytes()},
    ]
    with TestClient(app) as client, sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(service_workers="block", offline=True, viewport={"width": 1280, "height": 768})
        ctx.add_init_script("localStorage.setItem('muse2api.adminKey'," + json.dumps(key) + ")")
        page = ctx.new_page()
        page.on("pageerror", lambda err: errors.append(type(err).__name__))
        page.set_default_timeout(6000)

        def dispatch(route) -> None:
            nonlocal drop_first_response, lookups
            request = route.request
            u = urlsplit(request.url)
            if u.hostname != "router.invalid":
                errors.append("unexpected origin")
                return route.abort()
            if u.path == "/admin/events":
                return route.fulfill(status=204)
            if u.path in ("/admin/updates/check", "/favicon.ico"):
                return route.fulfill(json={})
            if not (u.path in allowed or u.path.startswith(("/v1/media/", "/v1/videos", "/v1/images/generations", "/v1/jobs/", "/v1/media/preflight"))):
                errors.append("unexpected path")
                return route.abort()
            if request.method not in ("GET", "POST") or (request.method == "POST" and u.path not in (
                "/v1/videos", "/v1/images/generations", "/v1/media/preflight",
            )):
                errors.append("unexpected method")
                return route.abort()
            headers = {k: v for k, v in request.headers.items() if k in ("authorization", "idempotency-key", "content-type")}
            if u.path == "/v1/media/preflight":
                assert request.method == "POST" and "idempotency-key" not in headers
                preflights.append(profile)
                if profile == "unauthorized":
                    return route.fulfill(status=401, json={"error":{"code":"invalid_api_key"}})
                if profile != "mock":
                    return route.fulfill(json={"object":"media.preflight", "model":model,
                        "duration":30,"duration_source":"prompt","requested_duration":30,
                        "available":False,"verification":"unverified","reason":"reference_unverified"})
                submitted_preflights.append(request.post_data_json)
            if u.path.startswith("/v1/jobs/"):
                assert headers.get("authorization") == "Bearer " + key
                downloads.append(u.path)
            if request.method == "POST" and u.path != "/v1/media/preflight":
                assert profile == "mock" and headers["idempotency-key"].startswith("dash-")
                submissions.append(request.post_data_json)
            if u.path.endswith("/by-key/current"):
                lookups += 1
            res = client.request(request.method, u.path, headers=headers, content=request.post_data_buffer)
            if profile == "unauthorized" and u.path == "/v1/models":
                return route.fulfill(status=401, json={"error": {"code": "invalid_api_key"}})
            if profile in ("verified", "stale", "ui_seen", "unbound"):
                if u.path == "/admin/status":
                    return route.fulfill(json={**res.json(), "driver": {"driver": "browser", "ok": True},
                        "capabilities":{"video_v2": profile != "unbound"}})
                if u.path == "/admin/accounts":
                    observations = MediaEvidence(seen=(model,), verified=() if profile == "ui_seen" else (proof,))
                    caps = observations.public(checked_at=123, fresh=profile != "stale", eligible=True)
                    return route.fulfill(json={"data": [{"id": "fixture", "enabled": True, "status": "active",
                        "readiness": {"state": "eligible", "media_capabilities": caps}}]})
                if u.path == "/v1/models":
                    return route.fulfill(json={"data": [{"kind": "video", "id": model,
                        "available": True, "verification": "verified"}]})
            if u.path == "/v1/models" and withheld:
                result = res.json()
                for entry in result["data"]:
                    if "verification" in entry:
                        entry.update(available=False, verification="unverified")
                return route.fulfill(json=result)
            if request.method == "POST" and u.path != "/v1/media/preflight" and drop_first_response:
                drop_first_response = False
                return route.abort("connectionreset")
            if u.path.startswith(("/v1/videos", "/v1/images/generations")):
                outcome = res.json()
                if outcome.get("status") == "succeeded":
                    outcomes.append(outcome)
            route.fulfill(status=res.status_code, body=res.content, headers={
        k: v for k, v in res.headers.items() if k.lower() in {"content-type","content-length",
          "x-muse-sha256","x-muse-artifact-state"}
    })

        ctx.route("**/*", dispatch)
        page.goto(ORIGIN + "/dashboard#chat")
        loc = page.locator
        expect(loc("#page-chat")).to_be_visible()
        loc('[data-mode="video"]').click()
        expect(loc("#chat-duration")).to_have_value("")
        # Production offers default chat only. Exercise retained strict-version
        # handlers with an explicit opt-in fixture in this offline browser only.
        def select_strict(kind):
            selector = loc("#chat-model")
            expect(selector.locator("option")).to_have_count(1)
            expect(selector).to_have_value("muse-" + kind)
            strict = "muse-" + kind + "-2.0"
            selector.evaluate("(s, id) => s.add(new Option(id,id))", strict)
            selector.select_option(strict)

        expect(loc("#chat-attach-count")).to_contain_text("0/10")
        expect(loc("[data-pick-kind=audio]")).to_be_visible()
        expect(loc("[data-pick-kind=video]")).to_be_visible()
        select_strict("video")
        expect(loc("#chat-duration")).to_have_value("")
        expect(loc("#chat-duration option:checked")).to_have_text("Theo prompt")
        loc("#chat-duration").select_option("20")
        loc("#chat-model").select_option("muse-video")
        expect(loc("#chat-duration")).to_have_value("")
        loc("#chat-model").select_option("muse-video-2.0")
        expect(loc("#chat-duration")).to_have_value("20")
        loc("#chat-duration").select_option("")
        loc("#chat-ratio").select_option("16:9")
        expect(loc("#media-state")).to_contain_text("Mô phỏng")
        loc("#chat-file").set_input_files(refs)
        expect(loc(".ref-row")).to_have_count(3)
        expect(loc("#chat-send")).to_be_enabled()
        loc("[data-ref-name]").first.fill("label-private")
        loc("[data-ref-role]").nth(0).select_option("first_frame")
        loc("[data-ref-role]").nth(1).select_option("voice")
        loc("[data-ref-role]").nth(2).select_option("previous_video")
        loc('[data-move="-1"]').nth(2).click()
        expect(loc("[data-ref-role]").nth(1)).to_have_value("previous_video")
        loc('[data-move="-1"]').nth(1).click()
        expect(loc("#chat-send")).to_be_disabled()
        expect(loc("#media-state")).to_contain_text("khung đầu")
        loc('[data-move="-1"]').nth(1).click()
        loc("#chat-input").fill(exact_prompt)
        loc("#chat-example").click()
        sample = loc(".media-template").text_content()
        assert all(value not in sample for value in ["private", "base64", "local-only", key])
        assert "previous_video" in sample
        sample_data = json.loads(sample.split("\n\n", 1)[1])
        assert "duration" not in sample_data and "seconds" not in sample_data
        assert "30 giây" in sample_data["prompt"] and sample_data["prompt"] != exact_prompt
        loc("#modal-actions button").first.click()
        loc('[data-mode="image"]').click()
        expect(loc(".ref-row")).to_have_count(3)
        expect(loc("#chat-send")).to_be_disabled()
        loc('[data-mode="video"]').click()
        select_strict("video")
        expect(loc("#chat-duration")).to_have_value("")
        expect(loc("#chat-ratio")).to_have_value("16:9")
        expect(loc("#chat-input")).to_have_value(exact_prompt)
        for w in [375, 768, 1280]:
            page.set_viewport_size({"width": w, "height": 768})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1"), w
        withheld = True
        loc("#chat-refresh").click()
        expect(loc("#chat-send")).to_be_disabled()
        expect(loc("#media-state")).to_contain_text("chưa thể gửi")
        loc("#chat-input").press("Enter")
        assert not submissions
        withheld = False
        for profile in ["verified", "ui_seen", "verified", "stale", "unbound"]:
            loc("#chat-refresh").click()
            if profile == "verified":
                expect(loc("#media-state")).to_contain_text("1 tài khoản khớp")
                expect(loc("#chat-send")).to_be_enabled()
                loc("#chat-duration").select_option("29")
                expect(loc("#chat-send")).to_be_disabled()
                loc("#chat-duration").select_option("")
                expect(loc("#chat-send")).to_be_enabled()
            else:
                expect(loc("#media-state")).to_contain_text("chưa có bộ kết nối" if profile == "unbound" else "Chưa có một tài khoản")
                expect(loc("#chat-send")).to_be_disabled()
        assert not submissions
        profile = "mock"
        loc("#chat-refresh").click()
        expect(loc("#chat-send")).to_be_enabled()
        expect(loc("#chat-log .bot").last).to_contain_text("Đạt trong mô phỏng")
        expect(loc("#chat-log .bot").last).to_contain_text("Đã nhận 30 giây từ prompt")
        assert "mock" in preflights and not submissions
        loc("#chat-duration").select_option("10")
        loc("#chat-send").click()
        expect(loc("#chat-log .bot").last).to_contain_text("không khớp")
        expect(loc("#chat-input")).to_have_value(exact_prompt)
        expect(loc(".ref-row")).to_have_count(3)
        assert not submissions
        loc("#chat-duration").select_option("")
        loc("#chat-send").click()
        expect(loc("#modal-body")).to_contain_text("mô phỏng")
        expect(loc("#modal-body")).to_contain_text("Đã nhận 30 giây từ prompt")
        loc("#modal-actions button").last.click()
        expect(loc("#chat-log .bot").last).to_contain_text("3/3", timeout=30000)
        assert len(submissions) == lookups == 1
        assert submissions[0] == submitted_preflights[-1]
        assert "duration" not in submissions[0] and "seconds" not in submissions[0]
        assert submissions[0]["prompt"] == exact_prompt
        assert submissions[0]["previous_video"]["order"] == 1
        assert submissions[0]["reference_audios"][0]["order"] == 2
        assert "local-only" not in json.dumps(submissions)
        assert [r["role"] for r in outcomes[0]["reference_receipts"]] == ["first_frame", "previous_video", "voice"]
        assert outcomes[0]["output_check"]["duration"] == 30
        assert outcomes[0]["requested_duration"] == outcomes[0]["actual_duration"] == 30
        assert outcomes[0]["duration_source"] == "prompt"
        assert outcomes[0]["output_check"]["audio"] is True
        assert outcomes[0]["verification"] == "mock"
        expect(loc("#media-pending")).to_be_hidden()
        expect(loc("#chat-log .bot").last.locator("video")).to_have_attribute("src", re.compile(r"^blob:"))
        assert len(downloads) == 1
        expect(loc("#chat-attach-bar")).to_be_hidden()
        loc('[data-mode="image"]').click()
        select_strict("image")
        loc("#chat-file").set_input_files([pic])
        loc("#chat-input").fill("A simple drawing in a square frame.")
        loc("#chat-send").click()
        loc("#modal-actions button").last.click()
        expect(loc("#chat-log .bot").last).to_contain_text("1/1", timeout=15000)
        expect(loc("#chat-log .bot").last.locator("img")).to_have_attribute("src", re.compile(r"^blob:"))
        assert len(downloads) == 2
        assert len(submissions) == 2
        loc("#chat-model").select_option("muse-image")
        loc("#chat-file").set_input_files([pic])
        loc("#chat-input").fill("A simple drawing in a square frame.")
        loc("#chat-send").click()
        expect(loc("#chat-log .bot").last.locator("img")).to_have_attribute("src", re.compile(r"^/v1/media/"), timeout=15000)
        assert len(submissions) == 3 and len(submissions[-1]["reference_images"]) == 1
        assert "image" not in submissions[-1]
        loc('[data-mode="video"]').click()
        select_strict("video")
        loc("#chat-input").fill("Quay cận một chiếc đèn thử lúc bình minh.")
        expect(loc("#chat-duration")).to_have_value("")
        loc("#chat-send").click()
        expect(loc("#modal-body")).to_contain_text("Muse tự chọn thời lượng")
        loc("#modal-actions button").last.click()
        expect(loc("#chat-log .bot").last.locator("video")).to_have_attribute("src", re.compile(r"^blob:"), timeout=30000)
        assert len(submissions) == 4 and len(downloads) == 3
        assert "duration" not in submissions[-1] and "seconds" not in submissions[-1]
        assert outcomes[-1]["requested_duration"] is None and outcomes[-1]["duration_source"] == "auto"
        assert outcomes[-1]["actual_duration"] > 0
        loc("#chat-model").select_option("muse-video")
        expect(loc("#chat-duration")).to_have_value("")
        loc("#chat-file").set_input_files(refs)
        expect(loc("#chat-attach-count")).to_contain_text("1/10")
        expect(loc("#chat-attach-count")).to_contain_text("1/5")
        loc("#chat-input").fill("Synthetic legacy lamp.")
        loc("#chat-send").click()
        expect(loc("#chat-log .bot").last.locator("video")).to_have_attribute("src", re.compile(r"^/v1/media/"), timeout=30000)
        assert len(submissions) == 5
        assert "duration" not in submissions[-1] and "seconds" not in submissions[-1]
        assert submissions[-1]["model"] == "muse-video"
        for order, kind in enumerate(("images", "audios", "videos")):
            assert submissions[-1]["reference_" + kind][0]["order"] == order
        profile = "unauthorized"
        loc("#chat-input").fill("Check")
        loc("#chat-refresh").click()
        expect(loc("#login")).to_be_visible()
        assert len(submissions) == 5
        assert not errors, errors
        browser.close()
    print("Offline browser OK: V2 prompt/30s mixed refs and lost POST, rejected conflict, V2 auto, V1 video, V2/V1 images; one generation POST each.")


if __name__ == "__main__":
    for env_key in list(os.environ):
        if env_key.upper().startswith("MUSE2API_"):
            del os.environ[env_key]
    with tempfile.TemporaryDirectory(prefix="muse-dashboard-offline-") as root:
        run(Path(root))
