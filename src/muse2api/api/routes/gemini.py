"""Admin API for Gemini accounts. Each one is a browser profile the user signs in by hand."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...accounts.model import Account, AccountStatus
from ...errors import NotFound, UpstreamError
from ...services.container import Services
from ...services.gemini import GeminiService
from ..deps import get_services, require_admin_key, require_gemini

router = APIRouter(prefix="/admin/gemini", tags=["admin"],
                   dependencies=[Depends(require_admin_key)])


class GeminiAccountCreate(BaseModel):
    label: str = ""
    profile: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$",
        description="Existing folder in the Gemini profiles directory; a new one when omitted.",
    )


class GeminiAccountUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=100)
    enabled: bool | None = None


def _service(svc: Annotated[Services, Depends(get_services)]) -> GeminiService:
    return require_gemini(svc)


Gemini = Annotated[GeminiService, Depends(_service)]


def _get(gemini: GeminiService, account_id: str) -> Account:
    acc = gemini.pool.get(account_id)
    if acc is None:
        message = f"Gemini account '{account_id}' not found"
        raise NotFound(message)
    return acc


async def _open(gemini: GeminiService, acc: Account) -> dict[str, Any]:
    try:
        await gemini.driver.open_window(acc)
    except (RuntimeError, OSError) as exc:
        message = f"cannot open the Gemini window: {exc}"
        raise UpstreamError(message) from exc
    return {"account": acc.public()}


@router.get("/accounts")
async def list_accounts(gemini: Gemini) -> dict[str, Any]:
    return {"data": [a.public() for a in gemini.pool.all()],
            "driver": await gemini.driver.health()}


@router.post("/accounts")
async def create_account(body: GeminiAccountCreate, gemini: Gemini) -> dict[str, Any]:
    """Add an account and open its browser window, where the user signs in."""
    return await _open(gemini, await gemini.add_account(body.label, body.profile))


@router.post("/accounts/{account_id}/open")
async def open_window(account_id: str, gemini: Gemini) -> dict[str, Any]:
    """Open the account's window, e.g. to sign in again or solve a verification."""
    return await _open(gemini, _get(gemini, account_id))


@router.post("/accounts/{account_id}/check")
async def check_account(account_id: str, gemini: Gemini) -> dict[str, Any]:
    """See whether the account is signed in, without sending a message."""
    acc = _get(gemini, account_id)
    return {"signed_in": await gemini.check_account(acc), "account": acc.public()}


@router.patch("/accounts/{account_id}")
async def update_account(account_id: str, body: GeminiAccountUpdate, gemini: Gemini) -> dict[str, Any]:
    acc = _get(gemini, account_id)
    if body.label is not None:
        acc.label = body.label
    if body.enabled is not None:
        acc.enabled = body.enabled
    await gemini.pool.upsert(acc)
    return {"account": acc.public()}


@router.post("/accounts/{account_id}/reset")
async def reset_account(account_id: str, gemini: Gemini) -> dict[str, Any]:
    """Use the account again after signing in, or before its cooldown ends."""
    acc = _get(gemini, account_id)
    acc.status, acc.cooldown_until, acc.last_error = AccountStatus.ACTIVE, 0.0, None
    await gemini.pool.upsert(acc)
    return {"account": acc.public()}


@router.delete("/accounts/{account_id}")
async def delete_account(account_id: str, gemini: Gemini) -> dict[str, Any]:
    """Close the account's window and forget it. Its profile folder, still signed in, stays on disk."""
    await gemini.remove_account(_get(gemini, account_id))
    return {"deleted": account_id}
