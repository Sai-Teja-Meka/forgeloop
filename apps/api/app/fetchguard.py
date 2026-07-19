"""SSRF-hardened URL fetching for from-URL ingestion (news mode).

The threat: a user-supplied URL that points at the cloud metadata endpoint,
a loopback admin port, or an internal service — directly, via redirect, or
via a hostname that resolves to a private address (DNS rebinding).

The defenses, all tested (with an injected resolver, so no real DNS):
1. scheme allowlist (http/https only — no file://, gopher://, ...);
2. resolve the host and reject if ANY returned address is non-public, which
   defeats a multi-record rebind that hides one private answer;
3. resolve-then-connect PINNING: we connect to the exact validated IP and
   carry the original hostname as Host + TLS SNI, so httpx never re-resolves
   to a different address between our check and the connection;
4. redirects are followed manually, re-validating every hop;
5. total-time and total-byte caps.
"""

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlparse

import httpx

ALLOWED_SCHEMES = frozenset({"http", "https"})
MAX_FETCH_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 3
FETCH_TIMEOUT = httpx.Timeout(10.0, connect=5.0)

# host -> resolved IP strings. Injected in tests to simulate rebinding.
Resolver = Callable[[str], list[str]]


class FetchRejectedError(ValueError):
    """A URL failed an SSRF guard; the message is user-facing."""


def default_resolver(host: str) -> list[str]:
    return [str(info[4][0]) for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)]


def ip_is_public(ip: str) -> bool:
    """Public means routable on the internet: everything else is denied."""
    addr = ipaddress.ip_address(ip)
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def assert_public_url(url: str, resolver: Resolver = default_resolver) -> tuple[str, str, int]:
    """Validate one URL and return (host, pinned_ip, port). Raises otherwise.

    A literal-IP host is validated directly; a name is resolved and EVERY
    address must be public — one private answer rejects the whole name.
    """
    parts = urlparse(url)
    if parts.scheme not in ALLOWED_SCHEMES:
        raise FetchRejectedError(f"scheme {parts.scheme or '(none)'!r} is not allowed")
    host = parts.hostname
    if not host:
        raise FetchRejectedError("URL has no host")
    port = parts.port or (443 if parts.scheme == "https" else 80)

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not ip_is_public(host):
            raise FetchRejectedError(f"host {host} is a non-public address")
        return host, host, port

    ips = resolver(host)
    if not ips:
        raise FetchRejectedError(f"host {host!r} did not resolve")
    for ip in ips:
        if not ip_is_public(ip):
            raise FetchRejectedError(
                f"host {host!r} resolves to non-public address {ip} — refusing (SSRF guard)"
            )
    return host, ips[0], port


async def fetch_url(url: str, *, resolver: Resolver = default_resolver) -> bytes:
    """Fetch a URL under all guards, returning the body (byte-capped)."""
    async with httpx.AsyncClient(
        timeout=FETCH_TIMEOUT, follow_redirects=False, verify=True
    ) as client:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            host, pinned_ip, port = assert_public_url(current, resolver)
            parts = urlparse(current)
            # Pin the connection to the validated IP; carry hostname for Host
            # + SNI so cert verification and vhost routing still use the name.
            pinned = parts._replace(
                netloc=f"[{pinned_ip}]:{port}" if ":" in pinned_ip else f"{pinned_ip}:{port}"
            ).geturl()
            request = client.build_request(
                "GET",
                pinned,
                headers={"Host": host},
                extensions={"sni_hostname": host},
            )
            response = await client.send(request, stream=True)
            try:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise FetchRejectedError("redirect without a Location header")
                    current = str(httpx.URL(current).join(location))
                    continue
                if response.status_code >= 400:
                    raise FetchRejectedError(f"upstream returned {response.status_code}")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_FETCH_BYTES:
                        raise FetchRejectedError("fetched content exceeds 10 MiB")
                return bytes(body)
            finally:
                await response.aclose()
        raise FetchRejectedError(f"too many redirects (> {MAX_REDIRECTS})")
