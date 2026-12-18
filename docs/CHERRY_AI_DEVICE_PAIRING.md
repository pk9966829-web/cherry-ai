# CHERRY AI six-digit device pairing

Six-digit pairing is the primary way to connect an Android device to a CHERRY AI account. QR pairing remains available as an optional fallback and continues to use its existing email-approval flow.

## Owner flow

1. Sign in to the CHERRY AI website and open **Connect your phone**.
2. Generate a six-digit code. It is shown once and expires after five minutes.
3. The Android device enters the code in **Devices → Six-digit pairing code**.
4. The website receives a pending request showing the device's reported model name.
5. The account owner explicitly chooses **Accept device** or **Decline**.
6. Only after acceptance can the Android app exchange its one-time polling credential for a device credential. The website then shows the linked device and its status.

Declining, expiration, invalid codes, and replay attempts do not link a device. The owner can revoke a linked device from the website; the device must pair again to reconnect.

## Backend configuration

The pairing-code digest uses HMAC-SHA-256. Configure a secret of at least 32 characters:

- VOSI_IDENTITY_CHALLENGE_SECRET is used as the default HMAC key.
- VOSI_PAIRING_CODE_PEPPER is optional and, when configured, takes precedence. Use a separate random secret for production.

Do not commit either secret. The same configured secret must remain available to the backend while codes are active. Rotating it invalidates outstanding codes.

The code is valid for five minutes. After a device claims it, the owner has a separate five-minute approval window. Claims are rate-limited to eight attempts per client IP and 120 attempts globally per five-minute window. Attempts are persisted in SQLite; old rate-limit buckets are pruned.

## API flow

- POST /identity/pairing/code-requests — authenticated owner creates a code.
- POST /identity/pairing/code-claims — Android claims the code and receives a one-time polling token.
- GET /identity/pairing/requests — authenticated owner polls pending requests and recent history.
- POST /identity/pairing/requests/{request_id}/decision — authenticated owner accepts or declines.
- GET /identity/pairing/requests/{request_id}/mobile-status — Android polls with X-VOSI-Pairing-Poll-Token.
- POST /identity/pairing/exchange — Android exchanges an approved request for a device credential.

The website also uses the existing /identity/devices endpoints to display linked devices and revoke device access. Pairing and device credentials are never placed in URLs.

## Android backend URL

The Android app must point to the same CHERRY AI backend as the website. Use HTTPS for public deployments. For local testing on the same Wi-Fi, use the computer's private LAN IP and keep the backend bound to 0.0.0.0; do not use 127.0.0.1 on the phone.

## Validation

From the repository root:

~~~powershell
python -m unittest discover -s tests -p "test_qr_pairing.py" -v
python -m unittest discover -s tests -p "test_six_digit_pairing.py" -v
~~~

The device-pairing GitHub Actions workflow additionally checks JavaScript syntax, the web production build, and the Android debug APK build.
