"""The proxy a Muse Edit account goes out through.

Muse Edit may run as its own process with its own data directory, while the proxy list
and later proxy changes live with the shared pool. ``shared_data_dir.txt`` in the Edit
data directory (or ``MUSE2API_SHARED_DATA_DIR``) says where that is.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from ..accounts.model import Account
from ..accounts.proxy_store import ProxyStore
from ..errors import UpstreamProxyError

POINTER = "shared_data_dir.txt"


def shared_data_dir(data_dir: Path) -> Path:
    named = os.environ.get("MUSE2API_SHARED_DATA_DIR", "").strip()
    pointer = Path(data_dir) / POINTER
    if not named and pointer.is_file():
        named = pointer.read_text(encoding="utf-8-sig").strip()
    return Path(named) if named else Path(data_dir)


def account_proxy_url(data_dir: Path, account_ref: str, proxy_id: str) -> str:
    """Its proxy URL, read fresh; "" only when none is set. Raises when it cannot be known."""
    shared = shared_data_dir(data_dir)
    try:
        if shared != Path(data_dir) and not shared.is_dir():
            raise FileNotFoundError
        accounts = shared / "accounts.json"
        rows = json.loads(accounts.read_text(encoding="utf-8") or "[]") if accounts.is_file() else []
        chosen = next((str(r.get("proxy_id") or "") for r in rows if r.get("id") == account_ref), "")
    except (OSError, ValueError, AttributeError) as exc:
        message = f"cannot read the shared account list ({type(exc).__name__})"
        raise UpstreamProxyError(message) from None
    return ProxyStore(shared / "proxies.json").resolve(Account(id=account_ref, proxy_id=chosen or proxy_id))
