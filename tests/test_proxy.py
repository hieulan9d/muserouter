"""Proxy parsing and the loopback relay, against fake proxies on this machine."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import shutil
import ssl
import subprocess
from pathlib import Path

import pytest

from muse2api.net.proxy import (
    ProxyAddress,
    ProxyConfigError,
    ProxyRelay,
    TunnelError,
    open_tunnel,
    parse_proxy,
)

USER, SECRET = "user", "p@ss:w#rd"
# Never resolvable: a relay that connected directly could not reach it.
TARGET = "target.invalid"


# ---------------------------------------------------------------- parsing
@pytest.mark.parametrize(("raw", "url"), [
    ("1.2.3.4:8080", "http://1.2.3.4:8080"),
    ("1.2.3.4:8080:u:p:q", "http://u:p%3Aq@1.2.3.4:8080"),
    ("socks5h://u:p@host.example:1080", "socks5://u:p@host.example:1080"),
    ("HTTPS://host.example:443/", "https://host.example:443"),
    ("http://u:a@b#c@host:1", "http://u:a%40b%23c@host:1"),
    ("socks5://[::1]:1080", "socks5://[::1]:1080"),
])
def test_parse(raw: str, url: str) -> None:
    parsed = parse_proxy(raw)
    assert parsed.url == url
    assert parse_proxy(parsed.url) == parsed


@pytest.mark.parametrize("raw", [
    "", "host", "ftp://host:1", "host:0", "host:70000", "host:abc", "ho st:1",
    "http://u:secretvalue@:80", "a:1:secretvalue",
])
def test_parse_rejects_without_echoing_input(raw: str) -> None:
    with pytest.raises(ProxyConfigError) as info:
        parse_proxy(raw)
    assert "secretvalue" not in str(info.value)


def test_password_is_masked() -> None:
    parsed = parse_proxy("host:1:u:secretvalue")
    assert parsed.masked == "http://u:***@host:1"
    assert "secretvalue" not in repr(parsed)


# ---------------------------------------------------------------- fake proxies
async def _echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(1024):
        writer.write(data)
        await writer.drain()


async def _fake_http(reader, writer, seen: list[str]) -> None:
    head = (await reader.readuntil(b"\r\n\r\n")).decode()
    token = base64.b64encode(f"{USER}:{SECRET}".encode()).decode()
    if f"Proxy-Authorization: Basic {token}" not in head:
        writer.write(b"HTTP/1.1 407 Proxy Authentication Required\r\n\r\n")
        return
    seen.append(head.split()[1])
    writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
    await _echo(reader, writer)


async def _fake_socks(reader, writer, seen: list[str]) -> None:
    _, count = await reader.readexactly(2)
    await reader.readexactly(count)
    writer.write(b"\x05\x02")
    _, ulen = await reader.readexactly(2)
    user = await reader.readexactly(ulen)
    secret = await reader.readexactly((await reader.readexactly(1))[0])
    if (user.decode(), secret.decode()) != (USER, SECRET):
        writer.write(b"\x01\x01")
        return
    writer.write(b"\x01\x00")
    *_, kind = await reader.readexactly(4)
    assert kind == 3
    name = await reader.readexactly((await reader.readexactly(1))[0])
    port = int.from_bytes(await reader.readexactly(2), "big")
    seen.append(f"{name.decode()}:{port}")
    writer.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
    await _echo(reader, writer)


@contextlib.asynccontextmanager
async def fake_proxy(handler, ssl_context: ssl.SSLContext | None = None):
    seen: list[str] = []
    writers: list[asyncio.StreamWriter] = []

    async def serve(reader, writer):
        writers.append(writer)
        with contextlib.suppress(OSError, asyncio.IncompleteReadError):
            await handler(reader, writer, seen)
            await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=ssl_context)
    try:
        yield server.sockets[0].getsockname()[1], seen
    finally:
        server.close()
        for writer in writers:
            writer.close()


async def _through_relay(relay: ProxyRelay) -> tuple[bytes, bytes]:
    """CONNECT to TARGET through the relay; return (status line, echoed bytes)."""
    port = int(relay.url.rsplit(":", 1)[1])
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(f"CONNECT {TARGET}:443 HTTP/1.1\r\n\r\n".encode())
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        if b" 200 " not in head:
            return head.split(b"\r\n")[0], b""
        writer.write(b"ping")
        return head.split(b"\r\n")[0], await asyncio.wait_for(reader.readexactly(4), 10)
    finally:
        writer.close()


@pytest.mark.parametrize(("scheme", "handler"), [("http", _fake_http), ("socks5", _fake_socks)])
async def test_relay_tunnels_with_credentials(scheme, handler) -> None:
    async with fake_proxy(handler) as (port, seen):
        relay = ProxyRelay(ProxyAddress(scheme, "127.0.0.1", port, USER, SECRET))
        await relay.start()
        try:
            status, echoed = await _through_relay(relay)
        finally:
            await relay.close()
    assert b"200" in status
    assert echoed == b"ping"
    assert seen == [f"{TARGET}:443"]


@pytest.mark.parametrize(("scheme", "handler"), [("http", _fake_http), ("socks5", _fake_socks)])
async def test_wrong_password_fails_closed(scheme, handler) -> None:
    async with fake_proxy(handler) as (port, seen):
        relay = ProxyRelay(ProxyAddress(scheme, "127.0.0.1", port, USER, "wrong-secret"))
        await relay.start()
        try:
            status, _ = await _through_relay(relay)
        finally:
            await relay.close()
    assert b"502" in status
    assert seen == []
    assert "username or password" in relay.last_error
    assert "wrong-secret" not in relay.last_error


async def test_dead_proxy_fails_closed() -> None:
    async with fake_proxy(_fake_http) as (port, _):
        pass  # closed again: nothing listens on this port now
    proxy = ProxyAddress("http", "127.0.0.1", port)
    with pytest.raises(TunnelError):
        await open_tunnel(proxy, TARGET, 443, timeout=5)


async def test_relay_only_accepts_connect() -> None:
    relay = ProxyRelay(ProxyAddress("http", "127.0.0.1", 1))
    await relay.start()
    try:
        port = int(relay.url.rsplit(":", 1)[1])
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET http://example.invalid/ HTTP/1.1\r\n\r\n")
        assert b"405" in await asyncio.wait_for(reader.read(100), 10)
        writer.close()
    finally:
        await relay.close()


# ---------------------------------------------------------------- https proxy
@pytest.fixture
def certificate(tmp_path: Path) -> tuple[Path, Path]:
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("openssl is needed to make a test certificate")
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    config = tmp_path / "openssl.cnf"
    config.write_text(
        "[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
        "[dn]\nCN=localhost\n[ext]\nsubjectAltName=IP:127.0.0.1\n"
        "basicConstraints=critical,CA:TRUE\n", encoding="ascii")
    subprocess.run(  # noqa: S603 - fixed arguments
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-config", str(config), "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True)
    return cert, key


async def test_https_proxy_is_encrypted_and_verified(certificate) -> None:
    cert, key = certificate
    server_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    server_context.load_cert_chain(cert, key)
    async with fake_proxy(_fake_http, server_context) as (port, seen):
        proxy = ProxyAddress("https", "127.0.0.1", port, USER, SECRET)
        # The default trust store does not know this certificate.
        with pytest.raises(TunnelError):
            await open_tunnel(proxy, TARGET, 443, timeout=10)
        trusted = ssl.create_default_context(cafile=str(cert))
        _, writer = await open_tunnel(proxy, TARGET, 443, timeout=10, ssl_context=trusted)
        writer.close()
    assert seen == [f"{TARGET}:443"]
