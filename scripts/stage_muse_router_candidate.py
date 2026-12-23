"""Stage Router sources and run a synthetic smoke, without starting a listener."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "src" / "muse2api"
TOP_LEVEL = ("README.md", "pyproject.toml")


def stage() -> Path:
    raw = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "src/muse2api"],
        cwd=ROOT,
    )
    files = set(TOP_LEVEL) | {name for name in raw.decode("utf-8").split("\0") if name}
    path = Path(mkdtemp(prefix="dot-muse-router-candidate-"))
    manifest = []
    for relative in sorted(files):
        source = ROOT / relative
        if source.resolve() != source or not source.is_file():
            raise RuntimeError(f"Cannot stage missing or redirected code: {relative}")
        if relative not in TOP_LEVEL and BASE not in source.parents:
            raise RuntimeError(f"Refusing a path outside Router sources: {relative}")
        if any(part.startswith(".env") or part == "__pycache__" for part in Path(relative).parts):
            raise RuntimeError(f"Refusing generated data or a credential path: {relative}")
        target = path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        manifest.append(f"{hashlib.sha256(target.read_bytes()).hexdigest()}  {Path(relative).as_posix()}")
    (path / "source-sha256.txt").write_bytes(("\n".join(manifest) + "\n").encode())
    return path


SMOKE = """
from pathlib import Path
from tempfile import TemporaryDirectory
import muse2api
from fastapi.testclient import TestClient
from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.drivers.mock import MockDriver

assert Path.cwd().resolve() in Path(muse2api.__file__).resolve().parents
key = 'stage-example-only'
headers = {'Authorization': 'Bearer ' + key}
with TemporaryDirectory(prefix='dot-router-stage-test-') as temp:
    settings = Settings(_env_file=None, data_dir=Path(temp), driver='mock', api_key=key,
                        admin_key='stage-example-admin', warm_threads=0, keepalive_enabled=False)
    app = create_app(settings, MockDriver(delay=0))
    app.state.services.resources._metrics = lambda: {
        'cpu_percent': 10.0, 'ram_percent': 40.0, 'disk_percent': 50.0,
        'process_mb': 64.0, 'children_mb': 0.0,
    }
    with TestClient(app) as c:
        assert c.get('/healthz').json()['ok']
        assert c.get('/readyz').json()['ready']
        assert c.get('/v1/models', headers=headers).is_success
        body = {'model': 'muse-image-2.0', 'prompt': 'A synthetic holdout photo'}
        check = c.post('/v1/media/preflight', headers=headers, json=body).json()
        assert check['available'] and check['verification'] == 'mock'
        receipt = c.post('/v1/images/generations', headers={**headers, 'Idempotency-Key': 'stage-smoke'}, json=body)
        assert receipt.is_success and receipt.json()['verification'] == 'mock'
        route = receipt.json()['data'][0]['url']
        assert route.startswith('/v1/jobs/') and route.endswith('/result')
        assert c.get(route).status_code == 401 and c.get(route, headers=headers).is_success
print('Staged Router source smoke passed (mock only).')
"""


if __name__ == "__main__":
    target = stage()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("MUSE2API_")}
    env["PYTHONPATH"] = str(target / "src")
    subprocess.run([sys.executable, "-c", SMOKE], cwd=target, env=env, check=True)
    print(f"RouterCandidate={target}")
