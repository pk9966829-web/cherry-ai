#!/usr/bin/env python3
"""Send one explicitly requested SMTP diagnostic email; never print credentials."""
from __future__ import annotations

import argparse
import os
import smtplib
import ssl
import sys
from email.message import EmailMessage


def send_test_email(recipient: str, timeout: float = 15.0) -> None:
    host = os.environ.get("VOSI_SMTP_HOST", "").strip()
    port = int(os.environ.get("VOSI_SMTP_PORT", "587"))
    username = os.environ.get("VOSI_SMTP_USERNAME", "").strip()
    password = os.environ.get("VOSI_SMTP_PASSWORD", "")
    sender = os.environ.get("VOSI_SMTP_FROM", "").strip()
    if not all((host, username, password, sender, recipient.strip())):
        raise ValueError("SMTP host, username, password, sender and test recipient must be configured.")
    if port not in (465, 587):
        raise ValueError("SMTP diagnostic supports only implicit TLS port 465 or STARTTLS port 587.")
    message = EmailMessage()
    message["Subject"] = "CHERRY AI production SMTP diagnostic"
    message["From"] = sender
    message["To"] = recipient.strip()
    message.set_content("This is a requested CHERRY AI SMTP delivery diagnostic. No account data is included.")
    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=timeout, context=context) as client:
            client.login(username, password)
            client.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=timeout) as client:
            client.ehlo()
            client.starttls(context=context)
            client.ehlo()
            client.login(username, password)
            client.send_message(message)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--send", action="store_true", help="Required explicit opt-in to send one email.")
    parser.add_argument("--to", default=os.environ.get("VOSI_SMTP_TEST_TO", ""), help="Diagnostic recipient.")
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args()
    if not args.send:
        parser.error("Refusing to send unless --send is explicitly supplied.")
    if not 1 <= args.timeout <= 30:
        parser.error("--timeout must be between 1 and 30 seconds")
    send_test_email(args.to, args.timeout)
    print("SMTP diagnostic message accepted by the configured SMTP server.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"SMTP diagnostic failed ({type(exc).__name__}); verify host, port, TLS and credentials.", file=sys.stderr)
        raise SystemExit(1)
