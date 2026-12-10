"""Upstream proxies: URL parsing and a loopback relay for Chromium.

Chromium cannot take a username and password in a proxy address, so a browser
context points at a :class:`ProxyRelay` on 127.0.0.1, which opens the tunnel
through the real proxy. It fails closed: when the proxy cannot be used the
request fails, and nothing here ever connects to a target directly.

Error messages and ``repr`` never contain the password.
"""

from __future__ import annotations

import asyncio
import base64
import collections
import contextlib
import ipaddress
import logging
import re
import ssl
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, unquote

log = logging.getLogger(__name__)

SCHEMES = ("http", "https", "socks5")
CONNECT_TIMEOUT = 15.0
_HEAD_TIMEOUT = 15.0
_CHUNK = 65536
_HOST_RE = re.compile(r"^[A-Za-z0-9._\-]+$")


class ProxyConfigError(ValueError):
    """The proxy address is not usable."""


class TunnelError(OSError):
    """The proxy could not open a tunnel to the target."""


_PACE_WINDOW_S = 65.0
_PACE_MAX_IN_WINDOW = 6
_PACE_MIN_GAP_S = 1.5
_AUTH_COOLDOWN_S = 120.0


class _AuthPacer:
    """Sliding-window rate limiter + fail2ban circuit breaker per SOCKS5 credential."""

    def __init__(self) -> None:
        self.timestamps: collections.deque[float] = collections.deque()
        self.blocked_until: float = 0.0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock: asyncio.Lock | None = None

    def lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._loop is not loop:
            self._loop = loop
            self._lock = asyncio.Lock()
        return self._lock


_AUTH_PACERS: dict[tuple[str, str], _AuthPacer] = {}


def _managed_socks5(proxy: ProxyAddress | str) -> ProxyAddress | None:
    if not proxy:
        return None
    if isinstance(proxy, str):
        try:
            addr = parse_proxy(proxy)
        except ProxyConfigError:
            return None
    else:
        addr = proxy
    if (
        addr.scheme != "socks5"
        or not addr.username
        or addr.host in ("127.0.0.1", "::1", "localhost")
        or addr.host.endswith(".example")
        or addr.host == "example.com"
    ):
        return None
    return addr


def _get_pacer(addr: ProxyAddress) -> _AuthPacer:
    key = (addr.scheme, addr.username)
    pacer = _AUTH_PACERS.get(key)
    if pacer is None:
        pacer = _AuthPacer()
        _AUTH_PACERS[key] = pacer
    return pacer


def check_proxy_auth_circuit(
    proxy: ProxyAddress | str,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> float:
    """Seconds remaining in auth cooldown circuit breaker (0.0 if clear)."""
    addr = _managed_socks5(proxy)
    if addr is None:
        return 0.0
    pacer = _AUTH_PACERS.get((addr.scheme, addr.username))
    if pacer is None:
        return 0.0
    return max(0.0, pacer.blocked_until - clock())


def note_proxy_auth_failure(
    proxy: ProxyAddress | str,
    *,
    cooldown_s: float = _AUTH_COOLDOWN_S,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Open the circuit breaker so :1080 receives zero auth requests during cooldown."""
    addr = _managed_socks5(proxy)
    if addr is None:
        return
    pacer = _get_pacer(addr)
    pacer.blocked_until = max(pacer.blocked_until, clock() + cooldown_s)
    pacer.timestamps.clear()


def note_proxy_auth_success(proxy: ProxyAddress | str) -> None:
    """Clear any auth cooldown state once a SOCKS5 handshake succeeds."""
    addr = _managed_socks5(proxy)
    if addr is None:
        return
    pacer = _AUTH_PACERS.get((addr.scheme, addr.username))
    if pacer is not None:
        pacer.blocked_until = 0.0


async def pace_proxy_handshake(
    proxy: ProxyAddress | str,
    *,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Space out new authenticated SOCKS5 handshakes so providers like NordVPN
    do not trip anti-burst auth limits and reject valid credentials."""
    addr = _managed_socks5(proxy)
    if addr is None:
        return
    pacer = _get_pacer(addr)
    async with pacer.lock():
        now = clock()
        while pacer.timestamps and pacer.timestamps[0] <= now - _PACE_WINDOW_S:
            pacer.timestamps.popleft()
        wait = 0.0
        if len(pacer.timestamps) >= _PACE_MAX_IN_WINDOW:
            wait = max(wait, _PACE_WINDOW_S - (now - pacer.timestamps[0]) + 0.05)
        if pacer.timestamps:
            wait = max(wait, _PACE_MIN_GAP_S - (now - pacer.timestamps[-1]))
        if wait > 0:
            await sleep(wait)
            now = clock()
            while pacer.timestamps and pacer.timestamps[0] <= now - _PACE_WINDOW_S:
                pacer.timestamps.popleft()
        pacer.timestamps.append(now)


def _bracket(host: str) -> str:
    return f"[{host}]" if ":" in host else host


@dataclass(frozen=True)
class ProxyAddress:
    scheme: str
    host: str
    port: int
    username: str = ""
    password: str = field(default="", repr=False)

    def _format(self, password: str) -> str:
        auth = ""
        if self.username or self.password:
            auth = f"{quote(self.username, safe='')}:{password}@"
        return f"{self.scheme}://{auth}{_bracket(self.host)}:{self.port}"

    @property
    def url(self) -> str:
        """The full address, password included."""
        return self._format(quote(self.password, safe=""))

    @property
    def masked(self) -> str:
        return self._format("***")


def _port(raw: str) -> int:
    if not raw.isascii() or not raw.isdigit() or not 0 < int(raw) < 65536:
        message = "proxy port must be a number from 1 to 65535"
        raise ProxyConfigError(message)
    return int(raw)


def _host(raw: str) -> str:
    if raw.startswith("[") and raw.endswith("]"):
        try:
            return str(ipaddress.IPv6Address(raw[1:-1]))
        except ValueError:
            message = "proxy host is not a valid IPv6 address"
            raise ProxyConfigError(message) from None
    if not _HOST_RE.match(raw):
        message = "proxy host is missing or has invalid characters"
        raise ProxyConfigError(message)
    return raw


def parse_proxy(raw: str) -> ProxyAddress:
    """Accepts ``scheme://[user:pass@]host:port``, ``host:port`` and
    ``host:port:user:pass`` (the last two mean HTTP). ``socks5h`` is stored as
    ``socks5``: names are always resolved by the proxy."""
    text = raw.strip()
    if not text:
        message = "proxy address is empty"
        raise ProxyConfigError(message)
    if any(ch.isspace() or not ch.isprintable() for ch in text):
        message = "proxy address must not contain spaces or control characters"
        raise ProxyConfigError(message)
    username = password = ""
    if "://" in text:
        scheme, _, rest = text.partition("://")
        scheme = scheme.lower()
        scheme = "socks5" if scheme == "socks5h" else scheme
        if scheme not in SCHEMES:
            message = "proxy scheme must be http, https, socks5 or socks5h"
            raise ProxyConfigError(message)
        auth, at, address = rest.rstrip("/").rpartition("@")
        if at:
            user, _, secret = auth.partition(":")
            username, password = unquote(user), unquote(secret)
        host, colon, port = address.rpartition(":")
        if not colon:
            message = "proxy address needs host:port"
            raise ProxyConfigError(message)
    else:
        scheme = "http"
        parts = text.split(":", 3)
        if len(parts) not in (2, 4):
            message = "use scheme://user:pass@host:port, host:port or host:port:user:pass"
            raise ProxyConfigError(message)
        host, port = parts[0], parts[1]
        if len(parts) == 4:
            username, password = parts[2], parts[3]
    return ProxyAddress(scheme, _host(host), _port(port), username, password)


# ---------------------------------------------------------------- tunnels
async def _http_connect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                        proxy: ProxyAddress, host: str, port: int) -> None:
    target = f"{_bracket(host)}:{port}"
    lines = [f"CONNECT {target} HTTP/1.1", f"Host: {target}"]
    if proxy.username or proxy.password:
        token = base64.b64encode(f"{proxy.username}:{proxy.password}".encode()).decode()
        lines.append(f"Proxy-Authorization: Basic {token}")
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
    await writer.drain()
    head = await reader.readuntil(b"\r\n\r\n")
    status = head.split(b"\r\n", 1)[0].split()
    code = status[1].decode("ascii", "replace") if len(status) > 1 else "?"
    if code == "407":
        message = "proxy rejected the username or password (HTTP 407)"
        raise TunnelError(message)
    if code != "200":
        message = f"proxy refused the tunnel (HTTP {code[:3]})"
        raise TunnelError(message)


async def _socks5_connect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                          proxy: ProxyAddress, host: str, port: int) -> None:
    has_auth = bool(proxy.username or proxy.password)
    # Offer only password auth when we have credentials.
    writer.write(b"\x05\x01\x02" if has_auth else b"\x05\x01\x00")
    await writer.drain()
    version, method = await reader.readexactly(2)
    if version != 5 or method != (2 if has_auth else 0):
        message = "SOCKS5 proxy refused the authentication method"
        raise TunnelError(message)
    if has_auth:
        user, secret = proxy.username.encode(), proxy.password.encode()
        if len(user) > 255 or len(secret) > 255:
            message = "SOCKS5 username or password is too long"
            raise TunnelError(message)
        writer.write(bytes((1, len(user))) + user + bytes((len(secret),)) + secret)
        await writer.drain()
        if (await reader.readexactly(2))[1] != 0:
            note_proxy_auth_failure(proxy)
            message = "proxy rejected the username or password (SOCKS5)"
            raise TunnelError(message)
    name = host.encode("idna")
    if len(name) > 255:
        message = "target host name is too long"
        raise TunnelError(message)
    # Address type 3 (domain name): the proxy resolves it, so no DNS leak.
    writer.write(b"\x05\x01\x00\x03" + bytes((len(name),)) + name + port.to_bytes(2, "big"))
    await writer.drain()
    _, reply, _, kind = await reader.readexactly(4)
    if reply != 0:
        message = f"SOCKS5 proxy could not connect (code {reply})"
        raise TunnelError(message)
    if kind == 3:
        size = (await reader.readexactly(1))[0]
    elif kind in (1, 4):
        size = 4 if kind == 1 else 16
    else:
        message = "invalid SOCKS5 reply"
        raise TunnelError(message)
    await reader.readexactly(size + 2)
    note_proxy_auth_success(proxy)


async def open_tunnel(
    proxy: ProxyAddress, host: str, port: int, *,
    timeout: float = CONNECT_TIMEOUT, ssl_context: ssl.SSLContext | None = None,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """A connection to ``host:port`` through ``proxy``. Raises :class:`TunnelError`."""

    async def connect() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if proxy.scheme == "https":
            reader, writer = await asyncio.open_connection(
                proxy.host, proxy.port,
                ssl=ssl_context or ssl.create_default_context(), server_hostname=proxy.host)
        else:
            reader, writer = await asyncio.open_connection(proxy.host, proxy.port)
        try:
            handshake = _socks5_connect if proxy.scheme == "socks5" else _http_connect
            await handshake(reader, writer, proxy, host, port)
        except BaseException:
            writer.close()
            raise
        return reader, writer

    if (rem := check_proxy_auth_circuit(proxy)) > 0:
        message = f"SOCKS5 proxy cooling down after auth rate-limit ({int(rem) + 1}s left)"
        raise TunnelError(message)
    await pace_proxy_handshake(proxy)
    try:
        return await asyncio.wait_for(connect(), timeout)
    except TunnelError:
        raise
    except asyncio.TimeoutError:
        message = "proxy did not answer in time"
        raise TunnelError(message) from None
    except ssl.SSLError:
        message = "TLS connection to the proxy failed (is it really an https proxy?)"
        raise TunnelError(message) from None
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        message = "proxy closed the connection or sent an invalid reply"
        raise TunnelError(message) from None
    except (OSError, UnicodeError) as exc:
        message = f"cannot connect to the proxy ({type(exc).__name__})"
        raise TunnelError(message) from None


async def check_tunnel(proxy: ProxyAddress, host: str, port: int = 443) -> None:
    _, writer = await open_tunnel(proxy, host, port)
    writer.close()


# ---------------------------------------------------------------- relay
async def _pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(_CHUNK):
        writer.write(data)
        await writer.drain()


class ProxyRelay:
    """HTTP CONNECT server on 127.0.0.1 that forwards through one upstream proxy."""

    def __init__(self, proxy: ProxyAddress, *, ssl_context: ssl.SSLContext | None = None) -> None:
        self.proxy = proxy
        self.last_error = ""
        self._ssl_context = ssl_context
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self.url = ""

    async def start(self) -> str:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"
        return self.url

    async def close(self) -> None:
        server, self._server = self._server, None
        if server is None:
            return
        server.close()
        for writer in list(self._writers):
            writer.close()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(server.wait_closed(), 2.0)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)
        upstream: asyncio.StreamWriter | None = None
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), _HEAD_TIMEOUT)
            request = head.split(b"\r\n", 1)[0].decode("latin-1").split()
            if len(request) != 3 or request[0].upper() != "CONNECT":
                await self._reply(writer, "405 Method Not Allowed")
                return
            host, _, port = request[1].rpartition(":")
            try:
                upstream_reader, upstream = await open_tunnel(
                    self.proxy, host.strip("[]"), _port(port), ssl_context=self._ssl_context)
            except (TunnelError, ProxyConfigError) as exc:
                self.last_error = str(exc)
                log.warning("proxy %s: %s", self.proxy.masked, exc)
                await self._reply(writer, "502 Bad Gateway")
                return
            self._writers.add(upstream)
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await self._tunnel(reader, writer, upstream_reader, upstream)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError,
                asyncio.LimitOverrunError) as exc:
            log.debug("proxy relay connection ended: %s", type(exc).__name__)
        finally:
            for w in (writer, upstream):
                if w is not None:
                    self._writers.discard(w)
                    w.close()

    @staticmethod
    async def _tunnel(reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                      upstream_reader: asyncio.StreamReader,
                      upstream: asyncio.StreamWriter) -> None:
        tasks = [asyncio.create_task(_pump(reader, upstream)),
                 asyncio.create_task(_pump(upstream_reader, writer))]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    @staticmethod
    async def _reply(writer: asyncio.StreamWriter, status: str) -> None:
        writer.write(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                     .encode())
        await writer.drain()
