"""Zero-egress network/config and runtime DNS/socket verifier for EngineRoom self-hosted profile (AC7)."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from samestack.config import REPO_ROOT, load_models_config

_LOCAL_HOSTNAMES = {
    "localhost",
    "127.0.0.1",
    "::1",
    "host.docker.internal",
    "engineroom",
    "engineroom-vllm",
}


def is_local_or_private_host_str(host: str) -> bool:
    norm = host.strip().lower().rstrip(".")
    if not norm or norm in _LOCAL_HOSTNAMES:
        return True
    try:
        ip = ipaddress.ip_address(norm)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def is_local_or_private_host(url: str) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    if not host:
        return False
    return is_local_or_private_host_str(host)


@dataclass(slots=True)
class EgressAuditResult:
    external_destinations: list[str] = field(default_factory=list)
    total_outbound_requests: int = 0

    @property
    def passed(self) -> bool:
        return len(self.external_destinations) == 0


def verify_selfhosted_config(path: Path | None = None) -> EgressAuditResult:
    """Inspect all configured endpoints in configs/models.selfhosted.yaml to prove zero external URLs."""
    cfg_path = path or (REPO_ROOT / "configs/models.selfhosted.yaml")
    aliases = load_models_config(cfg_path)
    audit = EgressAuditResult()
    for alias in aliases.values():
        endpoints = [alias.primary, *alias.fallbacks]
        for ep in endpoints:
            if ep.provider in {"local"}:
                continue
            audit.total_outbound_requests += 1
            if ep.provider != "engineroom" or not ep.base_url or not is_local_or_private_host(ep.base_url):
                audit.external_destinations.append(f"{alias.name}:{ep.provider}:{ep.base_url or 'default-cloud'}")
    return audit


@dataclass(slots=True)
class EgressMonitor(AbstractContextManager["EgressMonitor"]):
    """Runtime socket guard proving zero external DNS/TCP lookups during self-hosted runs."""

    external_destinations: list[str] = field(default_factory=list)
    local_destinations: list[str] = field(default_factory=list)
    total_local_requests: int = 0
    _orig_getaddrinfo: Callable[..., Any] | None = field(default=None, init=False, repr=False)
    _orig_connect: Callable[..., Any] | None = field(default=None, init=False, repr=False)
    _orig_connect_ex: Callable[..., Any] | None = field(default=None, init=False, repr=False)

    @property
    def passed(self) -> bool:
        return len(self.external_destinations) == 0

    def _check_host(self, host: bytes | str | None, *, count: bool = True) -> None:
        if host is None:
            return
        host_str = host.decode("utf-8", errors="ignore") if isinstance(host, bytes) else host
        if is_local_or_private_host_str(host_str):
            if count:
                self.total_local_requests += 1
            if host_str and host_str not in self.local_destinations:
                self.local_destinations.append(host_str)
            return
        if host_str not in self.external_destinations:
            self.external_destinations.append(host_str)
        raise RuntimeError(f"Zero-egress violation: external destination blocked for host '{host_str}'")

    def __enter__(self) -> EgressMonitor:
        orig_gai = socket.getaddrinfo
        orig_connect = socket.socket.connect
        orig_connect_ex = socket.socket.connect_ex
        self._orig_getaddrinfo = orig_gai
        self._orig_connect = orig_connect
        self._orig_connect_ex = orig_connect_ex
        monitor = self

        def guarded_getaddrinfo(
            host: bytes | str | None,
            port: bytes | str | int | None,
            family: int = 0,
            type: int = 0,  # noqa: A002
            proto: int = 0,
            flags: int = 0,
        ) -> Any:
            monitor._check_host(host, count=True)
            return orig_gai(host, port, family, type, proto, flags)

        def _extract_ip(address: Any) -> str | None:
            if isinstance(address, tuple) and address:
                return str(address[0])
            return None

        def guarded_connect(sock: socket.socket, address: Any) -> Any:
            monitor._check_host(_extract_ip(address), count=sock.family in (socket.AF_INET, socket.AF_INET6))
            return orig_connect(sock, address)

        def guarded_connect_ex(sock: socket.socket, address: Any) -> int:
            monitor._check_host(_extract_ip(address), count=sock.family in (socket.AF_INET, socket.AF_INET6))
            return orig_connect_ex(sock, address)

        socket.getaddrinfo = guarded_getaddrinfo  # type: ignore[assignment]
        socket.socket.connect = guarded_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = guarded_connect_ex  # type: ignore[method-assign]
        return self

    def __exit__(self, *_exc_info: object) -> None:
        if self._orig_getaddrinfo is not None:
            socket.getaddrinfo = self._orig_getaddrinfo  # type: ignore[assignment]
            self._orig_getaddrinfo = None
        if self._orig_connect is not None:
            socket.socket.connect = self._orig_connect  # type: ignore[method-assign]
            self._orig_connect = None
        if self._orig_connect_ex is not None:
            socket.socket.connect_ex = self._orig_connect_ex  # type: ignore[method-assign]
            self._orig_connect_ex = None
