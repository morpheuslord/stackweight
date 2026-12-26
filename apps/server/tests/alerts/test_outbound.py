"""An address a person typed never gives them the server's own network."""

from __future__ import annotations

import asyncio
import ssl
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from stackweight_server.alerts.outbound import Outbound, OutboundError, check_address, is_public


@pytest.mark.parametrize(
    "ip",
    [
        *("127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254"),
        "0.0.0.0",  # noqa: S104
        *("100.64.0.1", "224.0.0.1", "255.255.255.255", "198.18.0.1", "192.0.2.1"),
        *("::1", "::", "fe80::1", "fe80::1%eth0", "fc00::1", "ff02::1", "fd00:ec2::254"),
        *("::ffff:127.0.0.1", "::ffff:169.254.169.254", "64:ff9b::a00:1", "2002:7f00:1::"),
        "not an address",
    ],
)
def test_private_addresses_are_known_in_every_form(ip: str) -> None:
    assert not is_public(ip)


@pytest.mark.parametrize("ip", ["93.184.216.34", "2606:4700::1111", "::ffff:8.8.8.8"])
def test_public_addresses(ip: str) -> None:
    assert is_public(ip)


@pytest.mark.parametrize(
    "url",
    [
        *("http://hooks.example.com/x", "ftp://example.com", "example.com", "https://", ""),
        *("https://localhost/x", "https://redis:6379", "https://127.0.0.1/", "https://[::1]/"),
        *("https://app.local/", "https://metadata.google.internal/", "https://10.1.2.3/x"),
        *("https://user:pw@example.com/", "https://example.com/\nHost: x"),
        "https://x.y/" + "a" * 3000,
        *("https://localhost./", "https://a.localhost"),
    ],
)  # fmt: skip
def test_an_address_that_cannot_be_used(url: str) -> None:
    with pytest.raises(OutboundError):
        check_address(url)


def answering(status: int = 200, seen: list[httpx.Request] | None = None) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, headers={"Location": "http://169.254.169.254/"})

    return httpx.MockTransport(handle)


def resolving(*ips: str):  # type: ignore[no-untyped-def]
    async def resolve(_host: str, _port: int) -> Sequence[str]:
        return ips

    return resolve


async def test_it_connects_to_the_address_that_was_checked() -> None:
    seen: list[httpx.Request] = []
    out = Outbound(answering(seen=seen), resolving("93.184.216.34"))
    assert await out.post("https://hooks.example.com/a?b=c", b"{}", {"X-A": "1"}) == 200
    (request,) = seen
    assert request.url.host == "93.184.216.34"
    assert request.url.raw_path == b"/a?b=c"
    assert request.headers["Host"] == "hooks.example.com"
    assert request.extensions["sni_hostname"] == "hooks.example.com"


@pytest.mark.parametrize("ips", [("10.0.0.1",), ("93.184.216.34", "10.0.0.1"), ()])
async def test_a_name_with_any_private_address_is_refused(ips: tuple[str, ...]) -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(OutboundError) as caught:
        await Outbound(answering(seen=seen), resolving(*ips)).post("https://a.example", b"", {})
    assert seen == []
    assert caught.value.again is (ips == ())


@pytest.mark.parametrize(
    ("status", "again"), [(301, False), (400, False), (404, False), (429, True), (503, True)]
)
async def test_what_an_answer_means(status: int, again: bool) -> None:
    seen: list[httpx.Request] = []
    out = Outbound(answering(status, seen), resolving("93.184.216.34"))
    with pytest.raises(OutboundError, match=str(status)) as caught:
        await out.post("https://a.example", b"", {})
    assert caught.value.again is again
    assert len(seen) == 1  # a redirect is not followed


async def test_the_reason_never_holds_the_address() -> None:
    def refuse(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("could not connect to https://a.example/T0/SECRET")

    out = Outbound(httpx.MockTransport(refuse), resolving("93.184.216.34"))
    with pytest.raises(OutboundError) as caught:
        await out.post("https://a.example/T0/SECRET", b"", {})
    assert "SECRET" not in str(caught.value)
    assert caught.value.again


def certificate(folder: Path, name: str) -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """Return a server's and a client's side of a certificate for ``name``."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = folder / "cert.pem"
    pem.write_bytes(
        cert.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    server.load_cert_chain(pem)
    return server, ssl.create_default_context(cafile=str(pem))


async def test_over_a_real_connection_the_certificate_is_the_names(tmp_path: Path) -> None:
    """The connection goes to an IP address and is still only good for the name."""
    server_side, trust = certificate(tmp_path, "hooks.example.com")
    heard: list[bytes] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        heard.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=server_side)
    port = server.sockets[0].getsockname()[1]
    out = Outbound(None, resolving("127.0.0.1"), allowed=lambda _ip: True, trust=trust)
    async with server:
        assert await out.post(f"https://hooks.example.com:{port}/x", b"hi", {}) == 204
        assert f"Host: hooks.example.com:{port}".encode() in heard[0]
        with pytest.raises(OutboundError, match="certificate"):
            await out.post(f"https://other.example.com:{port}/x", b"hi", {})
    assert len(heard) == 1
