"""Keep the Muse sign-in of Edit accounts alive.

muse.ai hands out short-lived cookies and replaces them on its session endpoint. The
shared pool renews its accounts every hour; an account moved to Edit is switched off
there, so Edit must renew its own copy or the account is signed out after a while.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from ..drivers.base import SessionInfo
from ..errors import UpstreamAuthError, UpstreamError, UpstreamProxyError
from ..upstream import muse
from .account_proxy import account_proxy_url, shared_data_dir
from .models import EditV2Error
from .store import EditV2Store

log = logging.getLogger(__name__)
RENEW_EVERY_S = 3600.0
WAKE_S = 8.0  # only a head start: Muse often does not tell the state, and the page waits by itself


def _shared_cookies(data_dir: Path, account_ref: str) -> dict[str, str]:
    try:
        rows = json.loads((shared_data_dir(data_dir) / "accounts.json").read_text(encoding="utf-8") or "[]")
        return next((dict(r.get("cookies") or {}) for r in rows if r.get("id") == account_ref), {})
    except (OSError, ValueError, AttributeError):
        return {}


async def renew(store: EditV2Store, data_dir: Path, account_ref: str, proxy_url: str | None,
                *, wake: bool = False) -> SessionInfo:
    """Renew and save the cookies of an account; return the ones to use.

    ``wake`` also starts its cloud workspace. Muse puts an unused one to sleep, and the
    page then says "Connecting..." and takes no message.

    Raises MUSE_LOGIN_REQUIRED only when muse.ai itself rejects every copy. When it
    cannot be asked, the saved cookies are returned and the page has the last word."""
    with store.read() as c:
        row = c.execute("SELECT cookies_json FROM edit_accounts WHERE account_ref=?", (account_ref,)).fetchone()
    saved = row["cookies_json"] if row else "{}"
    own = json.loads(saved or "{}")
    shared = await asyncio.to_thread(_shared_cookies, data_dir, account_ref)
    copies = [own, *([shared] if shared.get("hatch_sess") not in (None, "", own.get("hatch_sess")) else [])]
    for cookies in copies:
        if muse.missing_session_cookies(cookies):
            continue
        try:
            info = await muse.renew_session(cookies, wake_vm=wake, confirm_s=WAKE_S, proxy=proxy_url or "")
        except UpstreamAuthError:
            continue
        except (UpstreamError, UpstreamProxyError, OSError, TimeoutError, muse.httpx.HTTPError) as exc:
            log.warning("edit account %s not renewed: %s", account_ref, type(exc).__name__)
            return SessionInfo(ok=False, cookies=cookies)
        with store.tx() as c:  # not over cookies that were imported meanwhile
            c.execute("UPDATE edit_accounts SET cookies_json=? WHERE account_ref=? AND cookies_json=?",
                      (json.dumps(info.cookies), account_ref, saved))
        if wake:
            log.info("edit account %s workspace: %s -> %s", account_ref, info.meta.get("vm_state"), info.meta.get("vm_state_after"))
        return info
    raise EditV2Error(502, "MUSE_LOGIN_REQUIRED", "The sign-in of this Muse account has expired; import it again.")


async def keep_alive(store: EditV2Store, data_dir: Path, first_after: float = 30.0) -> None:
    await asyncio.sleep(first_after)
    while True:
        with store.read() as c:
            rows = c.execute("SELECT account_ref, proxy_id FROM edit_accounts WHERE cookies_json NOT IN ('', '{}') "
                             "AND active_job_id IS NULL").fetchall()
        for row in rows:
            try:
                url = await asyncio.to_thread(account_proxy_url, data_dir, row["account_ref"], row["proxy_id"])
                await renew(store, data_dir, row["account_ref"], url)
            except Exception as exc:  # one bad account must not stop the others
                log.warning("edit account %s: %s", row["account_ref"], str(exc)[:200])
            await asyncio.sleep(2)
        await asyncio.sleep(RENEW_EVERY_S)
