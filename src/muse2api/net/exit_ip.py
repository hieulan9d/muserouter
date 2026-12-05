"""On-demand proxy check: which IP does the outside world see through it?"""

from __future__ import annotations

import ipaddress
import time
from typing import Any

import httpx

from .proxy import ProxyRelay, parse_proxy

EXIT_IP_URL = "https://api.ipify.org?format=json"
_TIMEOUT = 20.0


async def probe_proxy(url: str) -> dict[str, Any]:
    """``{ok, exit_ip, latency_ms, error}``, going through the same relay as the
    browser does. Never falls back to a direct request."""
    relay = ProxyRelay(parse_proxy(url))
    await relay.start()
    started = time.monotonic()
    exit_ip, error = "", ""
    try:
        async with httpx.AsyncClient(proxy=relay.url, trust_env=False,
                                     timeout=_TIMEOUT) as client:
            response = await client.get(EXIT_IP_URL)
            response.raise_for_status()
            exit_ip = str(ipaddress.ip_address(str(response.json()["ip"])))
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        error = relay.last_error or f"request through the proxy failed ({type(exc).__name__})"
    finally:
        await relay.close()
    return {"ok": bool(exit_ip), "exit_ip": exit_ip,
            "latency_ms": int((time.monotonic() - started) * 1000), "error": error}
