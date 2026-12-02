#!/usr/bin/env python3
"""Container healthcheck probe for PrioritySuite.

Resolves the effective Gunicorn listener from (in order of precedence):
1. Explicit HEALTHCHECK_URL environment override (http/https only)
2. Active Gunicorn process command-line --bind / -b flag in /proc
3. GUNICORN_BIND environment variable (default: 0.0.0.0:8000)
"""

from __future__ import annotations

import http.client
import os
import socket
from pathlib import Path
from urllib.parse import urlparse


class _UnixHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection over a Unix domain socket."""

    def __init__(self, socket_path: str, timeout: float = 4.0) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


def _extract_bind_from_cmdline(args: list[str]) -> str | None:
    if not args or not any("gunicorn" in os.path.basename(a) for a in args[:2]):
        return None
    for idx, arg in enumerate(args):
        if arg in ("--bind", "-b") and idx + 1 < len(args):
            return args[idx + 1]
        if arg.startswith("--bind="):
            return arg.split("=", 1)[1]
        if arg.startswith("-b") and len(arg) > 2:
            return arg[2:]
    return None


def _detect_gunicorn_bind(proc_root: Path = Path("/proc")) -> str | None:
    if not proc_root.is_dir():
        return None
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        args = [part.decode("utf-8", errors="ignore") for part in raw.split(b"\x00") if part]
        bind = _extract_bind_from_cmdline(args)
        if bind:
            return bind
    return None


def _select_allowed_host() -> str:
    wildcards = {"*", "0.0.0.0", "::", "[::]"}  # nosec B104
    hosts = [
        x.strip().lstrip(".")
        for x in os.environ.get("ALLOWED_HOSTS", "127.0.0.1").split(",")
        if x.strip() and x.strip() not in wildcards
    ]
    hosts = [h for h in hosts if h and h not in wildcards]
    return hosts[0] if hosts else "127.0.0.1"


def resolve_probe_url() -> tuple[str, str]:
    hdr_host = _select_allowed_host()

    override_url = os.environ.get("HEALTHCHECK_URL", "").strip()
    if override_url:
        parsed = urlparse(override_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(
                f"Invalid HEALTHCHECK_URL '{override_url}': must use http:// or https://."
            )
        return override_url, hdr_host

    bind = (
        _detect_gunicorn_bind()
        or os.environ.get("GUNICORN_BIND", "0.0.0.0:8000").strip()
        or "0.0.0.0:8000"
    )
    if bind.startswith("unix:"):
        return bind, hdr_host

    host_part, _, port = bind.rpartition(":")
    if port.isdigit():
        host = host_part.strip("[]")
    else:
        port = "8000"
        host = bind.strip("[]")

    if host in ("::", "::1"):
        probe_host = "[::1]"
    elif host.startswith("127."):
        probe_host = host
    else:
        probe_host = "127.0.0.1"

    return f"http://{probe_host}:{port}/healthz/", hdr_host


def main() -> None:
    target, hdr_host = resolve_probe_url()
    if target.startswith("unix:"):
        socket_path = target[len("unix:") :]
        conn: http.client.HTTPConnection = _UnixHTTPConnection(socket_path, timeout=4)
        path = "/healthz/"
    else:
        parsed = urlparse(target)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port
        path = parsed.path or "/healthz/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        if parsed.scheme == "https":
            conn = http.client.HTTPSConnection(host, port=port or 443, timeout=4)
        else:
            conn = http.client.HTTPConnection(host, port=port or 80, timeout=4)

    try:
        conn.request("GET", path, headers={"Host": hdr_host})
        resp = conn.getresponse()
        resp.read()
        if resp.status != 200:
            raise SystemExit(1)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
