#!/usr/bin/env python3
"""Bounded public-HTTPS downloader for untrusted media URLs.

The downloader rejects credentials, non-HTTPS schemes, non-443 ports, and
hosts that resolve to loopback, private, link-local, multicast, reserved, or
otherwise non-global IP addresses. Redirect targets receive the same checks.
Files are streamed with a strict size cap and moved into place atomically.
Logs contain only the source hostname, never its path or query string.
"""

from __future__ import annotations

import argparse
import ipaddress
import os
from pathlib import Path
import re
import signal
import socket
import sys
from urllib.parse import SplitResult, urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)


USER_AGENT = "tokyo503-safe-media/1"
ABSOLUTE_MAX_BYTES = 1 << 30  # 1 GiB hard ceiling.


class DownloadRejected(ValueError):
    """Raised when a URL or download violates the media safety policy."""


def _resolved_public_ips(hostname: str, port: int) -> set[str]:
    lowered = hostname.rstrip(".").lower()
    if lowered == "localhost" or lowered.endswith(".localhost"):
        raise DownloadRejected("local hostname is not allowed")

    try:
        candidates = {str(ipaddress.ip_address(lowered))}
    except ValueError:
        try:
            answers = socket.getaddrinfo(
                lowered,
                port,
                type=socket.SOCK_STREAM,
            )
        except socket.gaierror as exc:
            raise DownloadRejected("hostname did not resolve") from exc
        candidates = {answer[4][0] for answer in answers}

    if not candidates:
        raise DownloadRejected("hostname did not resolve")

    for candidate in candidates:
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError as exc:
            raise DownloadRejected("invalid resolved address") from exc
        if not address.is_global:
            raise DownloadRejected("non-public address is not allowed")
    return candidates


def validate_https_url(url: str) -> SplitResult:
    if not isinstance(url, str) or not url.strip():
        raise DownloadRejected("URL is empty")
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() != "https":
        raise DownloadRejected("only HTTPS URLs are allowed")
    if parsed.username is not None or parsed.password is not None:
        raise DownloadRejected("URL credentials are not allowed")
    if not parsed.hostname:
        raise DownloadRejected("URL hostname is missing")
    try:
        port = parsed.port or 443
    except ValueError as exc:
        raise DownloadRejected("URL port is invalid") from exc
    if port != 443:
        raise DownloadRejected("only HTTPS port 443 is allowed")
    _resolved_public_ips(parsed.hostname, port)
    return parsed


def safe_origin(url: str) -> str:
    """Return a log-safe origin without credentials, path, query, or fragment."""
    try:
        parsed = urlsplit(url)
        raw_host = parsed.hostname or "invalid-host"
        host = raw_host.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        host = "invalid-host"
    host = re.sub(r"[^A-Za-z0-9.:-]", "_", host)[:253]
    return f"https://{host}"


class SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_https_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _timeout_handler(signum, frame):
    del signum, frame
    raise TimeoutError("download deadline exceeded")


def download(
    url: str,
    destination: str | os.PathLike[str],
    *,
    max_bytes: int,
    timeout: int,
    min_bytes: int = 1,
) -> int:
    validate_https_url(url)
    if not 1 <= max_bytes <= ABSOLUTE_MAX_BYTES:
        raise DownloadRejected("max_bytes is outside the allowed range")
    if not 1 <= min_bytes <= max_bytes:
        raise DownloadRejected("min_bytes is outside the allowed range")
    if not 1 <= timeout <= 900:
        raise DownloadRejected("timeout is outside the allowed range")

    target = Path(destination)
    partial = target.with_name(f"{target.name}.part")
    partial.unlink(missing_ok=True)
    request = Request(url, headers={"User-Agent": USER_AGENT})
    opener = build_opener(ProxyHandler({}), SafeRedirectHandler())

    previous_handler = None
    deadline_enabled = hasattr(signal, "SIGALRM")
    try:
        if deadline_enabled:
            previous_handler = signal.getsignal(signal.SIGALRM)
            signal.signal(signal.SIGALRM, _timeout_handler)
            signal.alarm(timeout)

        total = 0
        with opener.open(request, timeout=min(timeout, 60)) as response:
            validate_https_url(response.geturl())
            declared = response.headers.get("Content-Length")
            if declared:
                try:
                    declared_size = int(declared)
                except ValueError as exc:
                    raise DownloadRejected("invalid Content-Length") from exc
                if declared_size > max_bytes:
                    raise DownloadRejected("declared file is too large")

            with partial.open("wb") as handle:
                while True:
                    chunk = response.read(1 << 16)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise DownloadRejected("download exceeded size limit")
                    handle.write(chunk)

        if total < min_bytes:
            raise DownloadRejected("download is smaller than required")
        os.replace(partial, target)
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    finally:
        if deadline_enabled:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous_handler)

    print(f"safe_download: {safe_origin(url)} -> {target.name} ({total} bytes)")
    return total


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("value must be positive")
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("destination")
    parser.add_argument("--max-bytes", required=True, type=_positive_int)
    parser.add_argument("--min-bytes", default=1, type=_positive_int)
    parser.add_argument("--timeout", default=180, type=_positive_int)
    args = parser.parse_args(argv)
    try:
        download(
            args.url,
            args.destination,
            max_bytes=args.max_bytes,
            min_bytes=args.min_bytes,
            timeout=args.timeout,
        )
    except Exception as exc:
        print(
            f"::warning::safe download from {safe_origin(args.url)} failed "
            f"({type(exc).__name__})",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
