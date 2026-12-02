#!/usr/bin/env python3
"""Container healthcheck probe for PrioritySuite.

Resolves the effective Gunicorn listener from (in order of precedence):
1. Explicit HEALTHCHECK_URL environment override
2. Active Gunicorn process command-line --bind / -b flag in /proc
3. GUNICORN_BIND environment variable (default: 0.0.0.0:8000)
"""

from __future__ import annotations

import os
import urllib.request
from pathlib import Path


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


def _detect_gunicorn_bind() -> str | None:
    proc = Path("/proc")
    if not proc.is_dir():
        return None
    for entry in proc.iterdir():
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


def resolve_probe_url() -> tuple[str, str]:
    hosts = [
        x.strip()
        for x in os.environ.get("ALLOWED_HOSTS", "127.0.0.1").split(",")
        if x.strip() and x.strip() != "*"
    ]
    hdr_host = hosts[0].lstrip(".") if hosts else "127.0.0.1"
    if hdr_host in ("0.0.0.0", "::", "[::]"):
        hdr_host = "127.0.0.1"

    override_url = os.environ.get("HEALTHCHECK_URL", "").strip()
    if override_url:
        return override_url, hdr_host

    bind = (
        _detect_gunicorn_bind()
        or os.environ.get("GUNICORN_BIND", "0.0.0.0:8000").strip()
        or "0.0.0.0:8000"
    )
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
    url, hdr_host = resolve_probe_url()
    req = urllib.request.Request(url, headers={"Host": hdr_host})
    with urllib.request.urlopen(req, timeout=4) as resp:
        if resp.status != 200:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
