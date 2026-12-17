"""Local media storage for generated images/videos and helpers for image inputs."""

from __future__ import annotations

import asyncio
import base64
import io
import ipaddress
import mimetypes
import re
import socket
import ssl
import time
import uuid
from pathlib import Path

import h11
import httpx

from ..errors import InvalidRequest, NotFound

DEFAULT_IMAGE_MIME = "image/png"
DEFAULT_IMAGE_TIMEOUT = 20.0
MAX_VIDEO_BYTES = 50 * 1024 * 1024  # videos travel to the page as base64 over CDP

_EXT_BY_MIME = {
    DEFAULT_IMAGE_MIME: ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
}
_MIME_BY_EXT = {extension: mime for mime, extension in _EXT_BY_MIME.items()}
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_\-]+\.[A-Za-z0-9]+$")


class MediaStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, data: bytes, mime: str, prefix: str = "m") -> str:
        ext = _EXT_BY_MIME.get(mime.split(";", maxsplit=1)[0].strip().lower(), ".bin")
        # Media URLs are public bearer links. Keep the full random identifier.
        name = f"{prefix}_{uuid.uuid4().hex}{ext}"
        if not _SAFE_NAME.fullmatch(name):
            raise ValueError("Invalid media prefix.")
        with (self.root / name).open("xb") as stream:
            stream.write(data)
        return name

    def path_of(self, name: str) -> Path:
        # Old filenames remain valid. A replaced link or Windows reparse point
        # is not the original media and must look exactly like a missing file.
        if _SAFE_NAME.fullmatch(name):
            p = self.root / name
            try:
                info = p.lstat()
                if (not p.is_symlink() and not getattr(info, "st_file_attributes", 0) & 0x400
                        and info.st_nlink == 1 and p.is_file()
                        and p.resolve().parent == self.root.resolve()):
                    return p
            except (OSError, RuntimeError):
                pass
        raise NotFound("media not found")

    def prune(self, max_age_seconds: float) -> int:
        """Delete stored media files older than ``max_age_seconds``.

        Only removes files whose names match the store's safe pattern, so a
        foreign file dropped into the directory is never touched. Returns the
        number of deleted files.
        """
        if max_age_seconds <= 0:
            return 0
        cutoff = time.time() - max_age_seconds
        removed = 0
        for child in self.root.iterdir():
            if not _SAFE_NAME.fullmatch(child.name) or child.is_symlink():
                continue
            try:
                if child.is_file() and child.stat().st_mtime < cutoff:
                    child.unlink()
                    removed += 1
            except (FileNotFoundError, PermissionError):
                # Another cleanup removed it, or a Windows client is reading it.
                continue
        return removed

    @staticmethod
    def mime_of(name: str) -> str:
        # The same retained bytes must have the same MIME on every host. In
        # particular, Windows may register .mov as video/mov, not video/quicktime.
        return _MIME_BY_EXT.get(Path(name).suffix.lower()) or mimetypes.guess_type(name)[0] or "application/octet-stream"


_MAX_FETCH_BYTES = 20 * 1024 * 1024  # 20 MiB cap on server-side image fetches
_MAX_REDIRECTS = 5


def _assert_public_url(url: str) -> str:
    """Validate syntax; validate and pin the actual peer separately on every hop."""
    if len(url) > 8192:
        raise InvalidRequest("Media URL exceeds the length limit.")
    try:
        parsed = httpx.URL(url)
    except (ValueError, httpx.InvalidURL):
        raise InvalidRequest("Invalid media URL.") from None
    if (
        parsed.scheme not in ("http", "https") or not parsed.raw_host or parsed.userinfo
        or b"%" in parsed.raw_host or "\\" in url
        or (parsed.port is not None and not 1 <= parsed.port <= 65535)
    ):
        raise InvalidRequest("Media must use a public http(s) URL without credentials.")
    return url


def _is_private_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for any non-public address class (SSRF guard)."""
    return (
        not ip.is_global
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or (isinstance(ip, ipaddress.IPv6Address) and (
            ip.is_site_local or ip.sixtofour is not None or ip.teredo is not None
        ))
    )


async def _assert_public_host(hostname: str) -> str:
    """Fail closed on mixed answers and return a single validated numeric address."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            hostname, None, type=socket.SOCK_STREAM,
        )
    except (socket.gaierror, UnicodeError):
        raise InvalidRequest("Media host does not resolve.") from None
    checked: list[str] = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if _is_private_ip(ip):
            raise InvalidRequest("Media URL must resolve to a public IP address.")
        checked.append(str(ip))
    if not checked:
        raise InvalidRequest("Media host does not resolve.")
    return checked[0]


async def _public_hop(url: httpx.URL, limit: int) -> tuple[bytes, str] | str:
    """One pinned request. No proxy, cookies, automatic redirects or signed-URL logs."""
    hostname = url.raw_host.decode("ascii")
    ip = await _assert_public_host(hostname)
    https = url.scheme == "https"
    # Use the original host for SNI, certificate verification and Host, but do not
    # resolve it twice. h11 handles HTTP framing without decompression or redirects.
    reader, writer = await asyncio.open_connection(
        ip, url.port or (443 if https else 80), flags=socket.AI_NUMERICHOST,
        ssl=await asyncio.to_thread(ssl.create_default_context) if https else None,
        server_hostname=hostname if https else None,
    )
    try:
        session = h11.Connection(h11.CLIENT)
        writer.write(session.send(h11.Request(
            method="GET", target=url.raw_path,
            headers=[(b"Host", url.netloc), (b"Accept-Encoding", b"identity"),
                     (b"Connection", b"close")],
        )))
        writer.write(session.send(h11.EndOfMessage()))
        await writer.drain()
        mime = ""
        body = io.BytesIO()
        while True:
            event = session.next_event()
            if event is h11.NEED_DATA:
                session.receive_data(await reader.read(65536))
            elif isinstance(event, h11.Response):
                headers = httpx.Headers(event.headers)
                if event.status_code in (301, 302, 303, 307, 308):
                    location = headers.get("location")
                    if not location:
                        raise InvalidRequest("Media redirect missing location.")
                    return str(url.join(location))
                if event.status_code != 200:
                    raise InvalidRequest("Media URL did not return a complete file.")
                if headers.get("content-encoding", "identity").lower() != "identity":
                    raise InvalidRequest("Encoded media downloads are not accepted.")
                if int(headers.get("content-length", "0")) > limit:
                    raise InvalidRequest("Media download exceeds the size limit.")
                mime = headers.get("content-type", "").split(";", 1)[0].strip().lower()
            elif isinstance(event, h11.Data):
                if body.tell() + len(event.data) > limit:
                    raise InvalidRequest("Media download exceeds the size limit.")
                body.write(event.data)
            elif isinstance(event, h11.EndOfMessage):
                if not body.tell():
                    raise InvalidRequest("Empty media download.")
                return body.getvalue(), mime
            elif not isinstance(event, h11.InformationalResponse):
                raise InvalidRequest("Incomplete media response.")
    finally:
        writer.close()


async def fetch_public_media(url: str, limit: int) -> tuple[bytes, str]:
    async def fetch() -> tuple[bytes, str]:
        current = url
        for _ in range(_MAX_REDIRECTS + 1):
            parsed = httpx.URL(_assert_public_url(current))
            result = await _public_hop(parsed, limit)
            if not isinstance(result, str):
                return result
            if parsed.scheme == "https" and httpx.URL(result).scheme != "https":
                raise InvalidRequest("Insecure media redirect.")
            current = result
        raise InvalidRequest("Media URL exceeded redirect limit.")

    try:
        return await asyncio.wait_for(fetch(), timeout=DEFAULT_IMAGE_TIMEOUT)
    except (OSError, asyncio.TimeoutError, h11.ProtocolError, httpx.InvalidURL, ValueError):
        # Neither the URL (possibly signed) nor source headers belong in task history.
        raise InvalidRequest("Could not retrieve media.", code="reference_connection_failed") from None


async def _fetch_public_image(url: str) -> tuple[bytes, str]:
    data, mime = await fetch_public_media(url, _MAX_FETCH_BYTES)
    return data, mime or DEFAULT_IMAGE_MIME


async def load_image_ref(ref: str) -> tuple[bytes, str]:
    """Decode a data URL or download an http(s) URL. Returns ``(bytes, mime)``."""
    ref = ref.strip()
    if ref.startswith("data:"):
        header, _, payload = ref.partition(",")
        mime = header[5:].split(";")[0] or DEFAULT_IMAGE_MIME
        try:
            data = base64.b64decode(payload)
        except ValueError as exc:
            message = "invalid base64 image data"
            raise InvalidRequest(message) from exc
        if mime.startswith("video/") and len(data) > MAX_VIDEO_BYTES:
            message = "video exceeds 50 MiB"
            raise InvalidRequest(message)
        return data, mime
    if ref.startswith(("http://", "https://")):
        return await _fetch_public_image(ref)
    try:
        return base64.b64decode(ref, validate=True), DEFAULT_IMAGE_MIME
    except ValueError as exc:
        message = "image must be a data URL, http(s) URL or base64 string"
        raise InvalidRequest(message) from exc
