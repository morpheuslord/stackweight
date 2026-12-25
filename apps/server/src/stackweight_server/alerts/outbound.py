"""Posting to an address that a person typed in, without giving them the server's network.

A webhook is a way to make this server send a request. So the address has to be HTTPS on a
host whose every address is public. The name is looked up once and the connection goes to the
address that was checked, or a name that answers differently the second time would get past the
check. Redirects are not followed, no proxy is used, time is limited, and of the answer only
its status is read.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import ssl
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

import httpx

__all__ = ["Outbound", "OutboundError", "check_address", "is_public"]

TIMEOUT_SECONDS: Final = 10.0
"""For everything: the lookup, the connection and the answer."""
MAX_ADDRESS: Final = 2048
_MOST_TRIED: Final = 2
_AGAIN: Final = frozenset({408, 425, 429})
_NAT64: Final = ipaddress.ip_network("64:ff9b::/96")

type Resolve = Callable[[str, int], Awaitable[Sequence[str]]]


class OutboundError(Exception):
    """A request was not made, or was refused. The text is safe to show.

    Attributes:
        again: Whether another try may work.
    """

    def __init__(self, message: str, *, again: bool = False) -> None:
        """Keep the reason."""
        super().__init__(message)
        self.again = again


def is_public(address: str) -> bool:
    """Whether an IP address is on the public internet, also when it is wrapped in another."""
    try:
        ip = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.sixtofour is not None or ip.teredo is not None:
            return False
        inner = ip.ipv4_mapped
        if inner is None and ip in _NAT64:
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            return is_public(str(inner))
    return ip.is_global and not ip.is_multicast


def check_address(text: str) -> httpx.URL:
    """Return an address a webhook may have.

    Raises:
        OutboundError: It is not HTTPS, holds a login, or names this machine or its network.
    """
    given = text.strip()
    if len(given) > MAX_ADDRESS or not given.isprintable():
        raise OutboundError("The address is too long, or has signs that cannot be in one.")
    try:
        url = httpx.URL(given)
    except httpx.InvalidURL:
        raise OutboundError("This is not a valid address.") from None
    if url.scheme != "https" or not url.host:
        raise OutboundError("The address must start with https://.")
    if url.userinfo:
        raise OutboundError("The address cannot hold a user name or password.")
    host = url.host.strip("[]").rstrip(".").lower()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.endswith((".localhost", ".local", ".internal")):
            raise OutboundError(_PRIVATE) from None
    else:
        if not is_public(host):
            raise OutboundError(_PRIVATE)
    return url.copy_with(fragment=None)


_PRIVATE: Final = "The address is on a private network. Only public addresses can be used."


async def _look_up(host: str, port: int) -> Sequence[str]:
    loop = asyncio.get_running_loop()
    found = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(row[4][0]) for row in found))


@dataclass(slots=True)
class Outbound:
    """Posts to checked addresses.

    Attributes:
        transport: Used instead of the network, by tests.
        resolve: Looks a host up.
        allowed: Which IP addresses may be connected to.
        trust: The certificates to trust; the usual ones when not given.
    """

    transport: httpx.AsyncBaseTransport | None = None
    resolve: Resolve = _look_up
    allowed: Callable[[str], bool] = is_public
    trust: ssl.SSLContext | None = None

    async def post(self, address: str, body: bytes, headers: Mapping[str, str]) -> int:
        """Send ``body``; return the status of an answer that took it.

        Raises:
            OutboundError: It was not sent or not taken.
        """
        url = check_address(address)
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                status = await self._post(url, body, headers)
        except TimeoutError:
            raise OutboundError("There was no answer within 10 seconds.", again=True) from None
        if 200 <= status < 300:
            return status
        if 300 <= status < 400:
            raise OutboundError(f"It answered with a redirect ({status}), which is not followed.")
        raise OutboundError(f"It answered {status}.", again=status >= 500 or status in _AGAIN)

    async def _post(self, url: httpx.URL, body: bytes, headers: Mapping[str, str]) -> int:
        host, port = url.host, url.port or 443
        try:
            found = await self.resolve(host, port)
        except OSError:
            raise OutboundError("The host name was not found.", again=True) from None
        if not found:
            raise OutboundError("The host name was not found.", again=True)
        if not all(self.allowed(ip) for ip in found):
            raise OutboundError(_PRIVATE)
        failed: httpx.TransportError | None = None
        client = httpx.AsyncClient(
            transport=self.transport,
            verify=self.trust or True,
            follow_redirects=False,
            trust_env=False,
            timeout=TIMEOUT_SECONDS,
        )
        async with client:
            for ip in found[:_MOST_TRIED]:
                try:
                    # To the address that was checked; the certificate is still the name's.
                    async with client.stream(
                        "POST",
                        url.copy_with(host=ip),
                        content=body,
                        headers={**headers, "Host": url.netloc.decode("ascii")},
                        extensions={"sni_hostname": url.raw_host.decode("ascii")},
                    ) as response:
                        return response.status_code
                except httpx.ConnectError as exc:
                    failed = exc
                except httpx.TransportError as exc:
                    # It may have arrived, so the other address is not tried at once.
                    failed = exc
                    break
        if isinstance(failed.__cause__ if failed else None, ssl.SSLError) or (
            failed is not None and "CERTIFICATE" in str(failed)
        ):
            raise OutboundError("Its certificate is not valid.", again=True)
        raise OutboundError("It could not be reached.", again=True)
