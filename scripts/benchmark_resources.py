"""Offline queue benchmark. Run with python -m scripts.benchmark_resources."""

import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from muse2api.app import create_app
from muse2api.config import Settings
from muse2api.drivers.mock import MockDriver


def benchmark(root: Path) -> None:
    settings = Settings(_env_file=None, data_dir=root, driver="mock",
                        admin_key="benchmark-admin", api_key="benchmark-client")
    with TestClient(create_app(settings, MockDriver(delay=0.025))) as client:
        client.headers["Authorization"] = "Bearer benchmark-admin"
        client.put("/admin/resources", json={"mode": "eco"}).raise_for_status()
        ids = set()
        start = time.monotonic()
        for i in range(50):
            response = client.post("/v1/videos", json={"prompt": f"sample {i}"})
            ids.add(response.raise_for_status().json()["id"])
        peaks = dict.fromkeys(["active", "waiting", "process_mb", "cpu_percent"], 0)
        while time.monotonic() - start < 90:
            snapshot = client.get("/admin/resources").raise_for_status().json()
            for key in peaks:
                peaks[key] = max(peaks[key], snapshot[key])
            rows = client.get("/admin/tasks").raise_for_status().json()["data"]
            if any(t["status"] in {"failed", "cancelled"} for t in rows):
                raise RuntimeError("Unexpected mock failure")
            if len(ids) == 50 and {t["id"] for t in rows if t["status"] == "succeeded"} == ids:
                if peaks["active"] > 2:
                    raise RuntimeError("Eco concurrency exceeded")
                print(json.dumps({"completed": len(ids), "seconds": round(time.monotonic() - start, 2),
                                  "sampled_peaks": peaks}))
                return
            time.sleep(0.1)
        raise TimeoutError("Mock batch timed out. Check system memory pressure.")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        benchmark(Path(temp))
