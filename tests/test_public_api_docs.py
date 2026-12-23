import json
import re
import sys
import time
from types import SimpleNamespace

import pytest

from muse2api.core.models import GEMINI_MODELS


def test_public_api_docs(client):
    page = client.get("/api-docs")
    assert page.status_code == 200
    assert 'href="/api-docs"' in client.get("/dashboard").text
    assert "admin-key" not in page.text and "test-key" not in page.text
    for fragment in re.findall(r'href="#([^"]+)"', page.text):
        assert f'id="{fragment}"' in page.text
    for body in re.findall(r"-d '([^']+)'", page.text):
        model = json.loads(body)["model"]
        assert model in GEMINI_MODELS or model == "muse" or model.startswith("muse-")
    for name in GEMINI_MODELS:
        assert f"<dt>{name}</dt>" in page.text


@pytest.mark.parametrize("mode,ext", [("video", ".mp4"), ("image", ".png")])
def test_documented_python_client(client, tmp_path, monkeypatch, mode, ext):
    page = client.get("/api-docs").text
    source = re.search(r'<pre data-base>(import os, sys, time, uuid.*?)</pre>', page, re.S)[1]
    posts = []

    def request(method, url, **kwargs):
        kwargs.pop("timeout")
        kwargs.pop("allow_redirects")
        if method == "POST":
            posts.append(kwargs["headers"]["Idempotency-Key"])
        return client.request(method, url, **kwargs)

    def download(link, **kwargs):
        assert "headers" not in kwargs
        response = client.get(link)
        return Download(response)

    class Download:
        def __init__(self, response):
            self.response = response

        def __enter__(self):
            self.response.iter_content = self.response.iter_bytes
            return self.response

        def __exit__(self, *args):
            self.response.close()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MUSEROUTER_BASE_URL", "http://testserver/v1")
    monkeypatch.setenv("MUSEROUTER_API_KEY", "test-key")
    monkeypatch.setitem(sys.modules, "requests", SimpleNamespace(request=request, get=download))
    sleep = time.sleep
    monkeypatch.setattr(time, "sleep", lambda seconds: sleep(0.02))
    monkeypatch.setattr(sys, "argv", ["muse.py", mode])
    exec(source, {})
    dest = tmp_path / (posts[0] + ext)
    assert dest.stat().st_size
    dest.rename(tmp_path / "original")
    monkeypatch.setattr(sys, "argv", ["muse.py", mode, posts[0]])
    exec(source, {})
    assert len(posts) == 1
    assert dest.read_bytes() == (tmp_path / "original").read_bytes()
