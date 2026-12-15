"""Outbound URL safety.

Scraped URLs and operator-supplied domains are untrusted input. Before any
provider fetches a URL, it must be public HTTP(S): no loopback, private,
link-local, metadata or otherwise non-global address.

This is a pre-flight check. It stops the obvious SSRF cases; it is not a
defence against a DNS-rebinding attacker who controls the authoritative DNS for
a hostname. Deployments that accept arbitrary URLs from untrusted users should
also egress through a filtering proxy.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata",
    "metadata.google.internal",
    "instance-data",
}

_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")


class UnsafeUrl(ValueError):
    """Raised when a URL must not be fetched."""


def ensure_public_url(url: str) -> str:
    """Validate ``url`` and return it unchanged, or raise :class:`UnsafeUrl`."""
    parts = urlparse((url or "").strip())
    if parts.scheme not in {"http", "https"}:
        raise UnsafeUrl(f"unsupported scheme: {parts.scheme or 'none'}")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeUrl("missing host")
    if host in _BLOCKED_HOSTNAMES or host.endswith(_BLOCKED_SUFFIXES):
        raise UnsafeUrl(f"blocked host: {host}")

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        _check_address(literal, host)
        return url

    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise UnsafeUrl(f"cannot resolve host {host}") from exc
    if not infos:
        raise UnsafeUrl(f"cannot resolve host {host}")
    for info in infos:
        _check_address(ipaddress.ip_address(info[4][0].split("%")[0]), host)
    return url


def _check_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address, host: str) -> None:
    if not address.is_global:
        raise UnsafeUrl(f"non-public address for {host}: {address}")
