from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.drivers.mock import MockDriver
from muse2api.services.resources import ResourceController

API_KEY = "test-key"
ADMIN_KEY = "admin-key"


@pytest.fixture(autouse=True)
def isolate_mock_queue_from_host_load(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    # Most fixtures exercise requests/jobs, not Windows' current background load.
    # At >=85% host RAM the real sampler pauses every mock request for up to 30s.
    # Resource policy and actual metric sampling are still exercised unmodified
    # in test_resources.py; subprocess fixtures provide their own synthetic sample.
    if request.fspath.basename == "test_resources.py":
        return
    monkeypatch.setattr(ResourceController, "_metrics", lambda _self: {
        "cpu_percent": 10.0, "ram_percent": 40.0, "disk_percent": 50.0,
        "process_mb": 64.0, "children_mb": 0.0,
    })


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        data_dir=tmp_path / "data",
        api_key=API_KEY,
        admin_key=ADMIN_KEY,
        driver="mock",
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings, MockDriver(delay=0))
    with TestClient(app) as c:
        yield c


@pytest.fixture
def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {API_KEY}"}


@pytest.fixture
def admin() -> dict[str, str]:
    return {"Authorization": f"Bearer {ADMIN_KEY}"}
