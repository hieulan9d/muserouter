"""A process-lifetime lease for Router workers sharing one local SQLite database."""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path
from typing import BinaryIO

_OWNER = re.compile(r"[a-f0-9]{32}", re.ASCII)


def _lock(file: BinaryIO) -> None:
    if os.name == "nt":
        import msvcrt

        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


class WriterLease:
    """Only submitted V2 rows get an owner. Peers never run an owned job."""

    def __init__(self, database: Path) -> None:
        self.database = database
        self.owner = uuid.uuid4().hex
        self.file: BinaryIO | None = None

    def _path(self, owner: str) -> Path:
        return self.database.with_name(f"{self.database.stem}.writer-{owner}.lock")

    def acquire(self) -> str:
        if self.file is None:
            # Exclusive creation plus a random token avoids reading any unrelated lock.
            file = self._path(self.owner).open("x+b")
            try:
                file.write(b"\x00")
                file.flush()
                _lock(file)
            except BaseException:
                file.close()
                raise
            self.file = file
        return self.owner

    def is_alive(self, owner: object) -> bool:
        if not isinstance(owner, str) or not _OWNER.fullmatch(owner):
            return False
        if owner == self.owner:
            return self.file is not None
        try:
            with self._path(owner).open("r+b") as file:
                _lock(file)
        except FileNotFoundError:
            return False
        except OSError:
            # Access denied or an indeterminate lock state is not proof the job died.
            return True
        return False

    def close(self) -> None:
        if self.file is not None:
            self.file.close()
            self.file = None
            # Closing releases the lease; a peer that briefly has the inode open
            # cannot delay other owners or cause duplicate execution.
            try:
                self._path(self.owner).unlink()
            except OSError:
                pass
            self.owner = uuid.uuid4().hex
