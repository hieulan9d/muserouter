"""Package only the public client examples and specification, never Router data."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = Path("examples/muse-v2")
FIXED = (
    Path("docs/muse-v2-api.vi.md"),
    Path("docs/muse-v2-openapi.json"),
    *(EXAMPLES / name for name in (".env.example", "client.py", "client.mjs", "curl-client.ps1",
                                  "browser-backend.mjs", "MuseRouter-V2.postman_collection.json")),
)
TOKEN = re.compile(r"(?i)\b(?:muse_[a-z0-9_-]{32,}|sk-(?:live-|proj-)?[a-z0-9_-]{24,})\b")


def package(output: Path) -> tuple[int, str]:
    payloads = tuple(
        EXAMPLES / "payloads" / p.name for p in sorted((ROOT / EXAMPLES / "payloads").glob("*.json"))
    )
    if not payloads:
        raise RuntimeError("No example JSON requests were found.")
    checked = []
    for relative in sorted((*FIXED, *payloads), key=Path.as_posix):
        source = ROOT / relative
        if source.is_symlink() or source.resolve() != source or not source.is_file():
            raise RuntimeError(f"Refusing to package a missing, redirected or unexpected path: {relative}")
        raw = source.read_bytes()
        if len(raw) > 512 * 1024:
            raise RuntimeError(f"Unexpectedly large public sample: {relative}")
        text = raw.decode("utf-8")
        if TOKEN.search(text):
            raise RuntimeError(f"Credential-like content in a public sample: {relative}")
        if relative.suffix.lower() == ".json":
            json.loads(text)
        checked.append((relative.as_posix(), raw))
    if not output.parent.is_dir() or output.suffix.lower() != ".zip":
        raise RuntimeError("Output must be a .zip in an existing directory.")
    with ZipFile(output, "x") as archive:
        for relative, raw in checked:
            entry = ZipInfo("MuseRouter-V2-client-kit/" + relative, date_time=(2026, 12, 17, 0, 0, 0))
            entry.compress_type = ZIP_DEFLATED
            archive.writestr(entry, raw)
    with ZipFile(output) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("Client kit integrity check failed.")
    return len(checked), hashlib.sha256(output.read_bytes()).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    entries, digest = package(options.output)
    print(f"{entries} checked files; SHA-256 {digest}")
