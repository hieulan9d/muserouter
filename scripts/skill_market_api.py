"""Mount on HTMediaKey with mount_skill_market(app, require_admin).

Set MUSE_SKILL_PRIVATE_DIR outside the web root. Store immutable ZIPs under
packs/<packId>/<version>.zip. One-use tickets travel in POST bodies.
"""

import hashlib
import os
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

PackId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]


class Issue(BaseModel):
    packId: PackId
    days: int = Field(ge=0, le=36500)
    customer: str = Field(min_length=1, max_length=250)


class Right(BaseModel):
    product: Literal["muse-skill"]
    packId: PackId
    deviceId: str = Field(pattern=r"^[a-f0-9]{24}$")


class Activation(Right):
    licenseKey: str = Field(min_length=1, max_length=200)


class Check(Right):
    receipt: str = Field(min_length=1, max_length=200)


class Download(Check):
    version: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._+-]{0,99}$")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _date(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value else None


def _no_cache(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


def mount_skill_market(app: FastAPI, require_admin):
    configured = os.environ.get("MUSE_SKILL_PRIVATE_DIR", "").strip()
    if not configured or not Path(configured).is_absolute():
        raise RuntimeError("Set MUSE_SKILL_PRIVATE_DIR to an absolute private directory")
    root = Path(configured).resolve()
    admin = APIRouter(prefix="/api/admin/skills", dependencies=[Depends(require_admin), Depends(_no_cache)])
    api = APIRouter(prefix="/api/skills", dependencies=[Depends(_no_cache)])

    @contextmanager
    def database():
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(root / "skill-market.sqlite3", timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS licenses(
                id TEXT PRIMARY KEY, pack TEXT NOT NULL, customer TEXT NOT NULL,
                expires INTEGER, revoked INTEGER DEFAULT 0, key_hash TEXT UNIQUE NOT NULL,
                device TEXT, receipt_hash TEXT UNIQUE)""")
            db.execute("""CREATE TABLE IF NOT EXISTS tickets(
                token_hash TEXT PRIMARY KEY, receipt_hash TEXT NOT NULL,
                version TEXT NOT NULL, expires INTEGER NOT NULL)""")
            yield db

    @admin.post("/issue")
    def issue(body: Issue):
        key = "SKILL-" + secrets.token_hex(24).upper()
        uid = secrets.token_hex(16)
        expires = int(time.time()) + body.days * 86400 if body.days else None
        with database() as db:
            db.execute("INSERT INTO licenses(id,pack,customer,expires,key_hash) VALUES(?,?,?,?,?)",
                       (uid, body.packId, body.customer, expires, _digest(key)))
        return {"id": uid, "licenseKey": key}

    @admin.get("")
    def licenses():
        with database() as db:
            rows = db.execute("""SELECT id,pack,customer,expires,revoked,device IS NOT NULL AS bound
                                 FROM licenses ORDER BY rowid DESC""").fetchall()
        return {"items": [dict(id=r["id"], packId=r["pack"], customer=r["customer"],
                               expiresAt=_date(r["expires"]), revoked=bool(r["revoked"]),
                               bound=bool(r["bound"])) for r in rows]}

    def change(uid, revoke):
        with database() as db:
            result = db.execute("""UPDATE licenses SET device=NULL, receipt_hash=NULL,
                                   revoked=MAX(revoked,?) WHERE id=?""", (int(revoke), uid))
            if not result.rowcount:
                raise HTTPException(404)
        return {"ok": True}

    @admin.post("/{id}/revoke")
    def revoke(id: str):
        return change(id, True)

    @admin.post("/{id}/reset")
    def reset(id: str):
        return change(id, False)

    def verify(db, body):
        if isinstance(body, Activation):
            row = db.execute("SELECT * FROM licenses WHERE key_hash=?", (_digest(body.licenseKey),)).fetchone()
        else:
            row = db.execute("SELECT * FROM licenses WHERE receipt_hash=?", (_digest(body.receipt),)).fetchone()
        if (not row or row["pack"] != body.packId or row["revoked"]
                or (row["expires"] is not None and row["expires"] <= time.time())
                or row["device"] not in (None, body.deviceId)):
            raise HTTPException(403)
        return dict(valid=True, product=body.product, packId=body.packId,
                    deviceId=body.deviceId, expiresAt=_date(row["expires"]))

    @api.post("/activate")
    def activate(body: Activation):
        with database() as db:
            result = verify(db, body)
            receipt = secrets.token_urlsafe(32)
            db.execute("UPDATE licenses SET device=?,receipt_hash=? WHERE key_hash=?",
                       (body.deviceId, _digest(receipt), _digest(body.licenseKey)))
        return {**result, "receipt": receipt}

    @api.post("/status")
    def status(body: Check):
        with database() as db:
            return verify(db, body)

    def archive(pack, version):
        path = (root / "packs" / pack / (version + ".zip")).resolve()
        if not path.is_relative_to(root / "packs") or not path.is_file():
            raise HTTPException(404)
        return path

    @api.post("/download")
    def download(body: Download):
        with database() as db:
            verify(db, body)
        digest = hashlib.sha256()
        with archive(body.packId, body.version).open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        ticket = secrets.token_urlsafe(32)
        with database() as db:
            result = verify(db, body)
            now = int(time.time())
            db.execute("DELETE FROM tickets WHERE expires<=?", (now,))
            db.execute("INSERT INTO tickets VALUES(?,?,?,?)",
                       (_digest(ticket), _digest(body.receipt), body.version, now + 120))
        return {**result, "sha256": digest.hexdigest(),
                "downloadTicket": ticket}

    @api.post("/file")
    def get_file(ticket: str = Body(embed=True, min_length=1, max_length=200)):
        with database() as db:
            now = int(time.time())
            row = db.execute("""SELECT pack,version FROM tickets t JOIN licenses l USING(receipt_hash)
                                WHERE t.token_hash=? AND t.expires>? AND l.revoked=0
                                AND (l.expires IS NULL OR l.expires>?)""", (_digest(ticket), now, now)).fetchone()
            if not row:
                raise HTTPException(403)
            db.execute("DELETE FROM tickets WHERE token_hash=?", (_digest(ticket),))
        return FileResponse(archive(row["pack"], row["version"]), media_type="application/zip",
                            headers={"Cache-Control": "private, no-store"})

    app.include_router(admin)
    app.include_router(api)
