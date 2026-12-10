from __future__ import annotations

import sys
from pathlib import Path

# Allow running directly via `python studio/run_studio.py`
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import uvicorn  # noqa: E402

from studio.config import studio_host, studio_port  # noqa: E402


def main() -> None:
    host = studio_host()
    port = studio_port()
    uvicorn.run(
        "studio.server:app",
        host=host,
        port=port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
