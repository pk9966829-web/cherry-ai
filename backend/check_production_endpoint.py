#!/usr/bin/env python3
"""Check production DNS, TLS hostname/expiry, and HTTPS readiness without secrets."""
from __future__ import annotations

import argparse
import json
import socket
import ssl
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlparse


def check_endpoint(url: str, expected_ip: str | None = None, timeout: float = 8.0) -> dict:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Endpoint must be an HTTPS URL without embedded credentials.")
    host = parsed.hostname
    port = parsed.port or 443
    records = sorted({item[4][0] for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})
    if not records:
        raise RuntimeError("DNS lookup returned no addresses.")
    if expected_ip and expected_ip not in records:
        raise RuntimeError("DNS addresses do not include the expected deployment IP.")

    context = ssl.create_default_context()
    with socket.create_connection((host, port), timeout=timeout) as raw:
        with context.wrap_socket(raw, server_hostname=host) as tls:
            cert = tls.getpeercert()
            expiry = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
            if expiry <= datetime.now(timezone.utc):
                raise RuntimeError("TLS certificate is expired.")

    request = urllib.request.Request(url.rstrip("/") + "/health/ready", headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            if response.status != 200:
                raise RuntimeError(f"Readiness endpoint returned HTTP {response.status}.")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Readiness endpoint returned HTTP {exc.code}.") from None
    return {"hostname": host, "dns_addresses": records, "tls_valid": True, "certificate_expires_at_utc": expiry.isoformat(), "readiness_http_status": 200}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Public API origin, e.g. https://api.example.com")
    parser.add_argument("--expected-ip", help="Optional expected public IPv4/IPv6 address.")
    parser.add_argument("--timeout", type=float, default=8.0)
    args = parser.parse_args()
    if not 1 <= args.timeout <= 30:
        parser.error("--timeout must be between 1 and 30 seconds")
    result = check_endpoint(args.url, args.expected_ip, args.timeout)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Production DNS/TLS/readiness check failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
