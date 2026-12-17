"""Measure reference-transfer cost locally using synthetic data and MockDriver.

This uses ASGI in one process. It does not start a server, read account data,
open browser tabs, use a production credential, or call a provider.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import random
import statistics
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import psutil
from fastapi.testclient import TestClient
from PIL import Image

from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.drivers.mock import MockDriver


def input_jpeg() -> bytes:
    # Same payload on every platform and in both transport modes.
    rgb = random.Random(20261217).randbytes(512 * 512 * 3)
    with Image.frombytes("RGB", (512, 512), rgb) as image, io.BytesIO() as encoded:
        image.save(encoded, format="JPEG", quality=85)
        return encoded.getvalue()


def run(root: Path, transport: str, count: int) -> dict[str, object]:
    credential = "benchmark-only-mock-key"
    settings = Settings(_env_file=None, data_dir=root, api_key=credential, admin_key="benchmark-only-mock-admin",
                        driver="mock", keepalive_enabled=False, warm_threads=0)
    process = psutil.Process()
    jpeg = input_jpeg()
    auth = {"Authorization": "Bearer " + credential}
    payload_bytes = 0
    media_uploads = 0
    peak_rss = process.memory_info().rss
    elapsed_jobs = []
    ids = set()
    with TestClient(create_app(settings, MockDriver(delay=0))) as client:
        started = time.perf_counter()
        cpu_started = time.process_time()
        if transport == "upload":
            response = client.post("/v1/files", headers=auth, data={"kind": "image"},
                                   files={"file": ("synthetic.jpg", jpeg, "image/jpeg")})
            response.raise_for_status()
            ref = {"file_id": response.json()["id"], "role": "style", "order": 0}
            payload_bytes += len(response.request.content)
            media_uploads += 1
        else:
            ref = {"source": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii"),
                   "role": "style", "order": 0}
        for index in range(count):
            t0 = time.perf_counter()
            response = client.post("/v1/images/generations", headers={
                **auth, "Idempotency-Key": f"bench-v2-{index}",
            }, json={"model": "muse-image-2.0", "size": "1:1", "prompt": "Synthetic reference throughput fixture.",
                     "reference_images": [ref]})
            response.raise_for_status()
            reply = response.json()
            assert reply["verification"] == "mock" and reply.get("id")
            ids.add(reply["id"])
            elapsed_jobs.append(time.perf_counter() - t0)
            peak_rss = max(peak_rss, process.memory_info().rss)
            payload_bytes += len(response.request.content)
        assert len(ids) == count
        return {"transport": transport, "decoded_reference_bytes": len(jpeg), "job_posts": count,
                "upload_posts": media_uploads, "request_body_bytes": payload_bytes, "provider_posts": 0,
                "median_job_ms": round(statistics.median(elapsed_jobs) * 1000, 2),
                "wall_ms": round((time.perf_counter() - started) * 1000, 2),
                "cpu_ms": round((time.process_time() - cpu_started) * 1000, 2),
                "sampled_peak_rss_mib": round(peak_rss / (1024 * 1024), 2)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport", required=True, choices=["inline", "upload"])
    parser.add_argument("--count", type=int, default=12)
    options = parser.parse_args()
    if not 1 <= options.count <= 50:
        parser.error("--count must be from 1 to 50")
    for key in list(os.environ):
        if key.upper().startswith("MUSE2API_"):
            del os.environ[key]
    with TemporaryDirectory(prefix="dot-muse-v2-mock-bench-") as directory:
        print(json.dumps(run(Path(directory), options.transport, options.count)))
