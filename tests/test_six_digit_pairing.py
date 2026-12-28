"""Security tests for the primary six-digit device-pairing flow."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import pairing_api
import identity_api
from device_registry import DeviceRegistry
from identity_store import IdentityStore


class SixDigitPairingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_store = pairing_api.store
        self.original_devices = pairing_api.devices
        self.db_path_patch = patch.object(pairing_api, "DB_PATH", Path(self.temp_dir.name) / "pairing.sqlite3")
        self.db_path_patch.start()
        self.env_patch = patch.dict(os.environ, {"VOSI_IDENTITY_CHALLENGE_SECRET": "test-only-secret-with-at-least-32-characters"})
        self.env_patch.start()
        pairing_api.store = IdentityStore(str(pairing_api.DB_PATH))
        pairing_api.devices = DeviceRegistry(pairing_api.DB_PATH)
        pairing_api._init_schema()
        pairing_api._init_code_pairing_schema()
        self.account, verify_code = pairing_api.store.create_account(
            "owner@example.test", "a-secure-test-password", "test-challenge-secret"
        )
        pairing_api.store.verify_email("owner@example.test", verify_code, "test-challenge-secret")
        _, self.token = pairing_api.store.login("owner@example.test", "a-secure-test-password")
        self.authorization = "Bearer " + self.token
        self.request = Request({
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "POST", "scheme": "https", "path": "/identity/pairing/code-claims",
            "raw_path": b"/identity/pairing/code-claims", "query_string": b"",
            "headers": [(b"host", b"api.example.test")],
            "client": ("198.51.100.22", 12345), "server": ("api.example.test", 443),
        })

    def tearDown(self):
        pairing_api.store = self.original_store
        pairing_api.devices = self.original_devices
        self.env_patch.stop()
        self.db_path_patch.stop()
        self.temp_dir.cleanup()

    def create_code(self):
        return pairing_api.create_code_pairing_request(
            pairing_api.CreateCodePairingRequest(label="Owner's phone"),
            self.authorization,
        )

    def claim(self, created, label="Redmi A7 Pro"):
        return pairing_api.claim_code_pairing_request(
            pairing_api.ClaimCodePairingRequest(
                code=created["code"], platform="android", label=label
            ),
            self.request,
        )

    def decide(self, created, decision):
        return pairing_api.decide_code_pairing_request(
            created["request_id"],
            pairing_api.CodePairingDecisionRequest(decision=decision),
            self.authorization,
        )

    def test_code_is_six_digits_hashed_and_only_owner_can_approve(self):
        created = self.create_code()
        self.assertRegex(created["code"], r"^\d{6}$")
        with pairing_api._db() as db:
            row = db.execute(
                "SELECT pairing_code_hash, state FROM identity_qr_pairings WHERE request_id = ?",
                (created["request_id"],),
            ).fetchone()
        self.assertNotEqual(row["pairing_code_hash"], created["code"])
        self.assertEqual(row["state"], "pending_code")
        claimed = self.claim(created)
        self.assertEqual(claimed["request_id"], created["request_id"])
        self.assertEqual(pairing_api.get_mobile_pairing_status(
            created["request_id"], claimed["poll_token"]
        )["state"], "pending_approval")
        self.assertEqual(pairing_api.store.list_devices(self.account["user_id"]), [])

        other, verify = pairing_api.store.create_account(
            "other@example.test", "another-secure-password", "test-challenge-secret"
        )
        pairing_api.store.verify_email("other@example.test", verify, "test-challenge-secret")
        _, other_token = pairing_api.store.login("other@example.test", "another-secure-password")
        with self.assertRaises(HTTPException) as error:
            pairing_api.decide_code_pairing_request(
                created["request_id"],
                pairing_api.CodePairingDecisionRequest(decision="approve"),
                "Bearer " + other_token,
            )
        self.assertEqual(error.exception.status_code, 404)

    def test_acceptance_exchanges_device_and_records_name(self):
        created = self.create_code()
        claimed = self.claim(created, "Redmi A7 Pro")
        decision = self.decide(created, "approve")
        self.assertEqual(decision["state"], "approved")
        self.assertEqual(decision["device_name"], "Redmi A7 Pro")
        exchanged = pairing_api.exchange_approved_pairing(
            pairing_api.PairingExchangeRequest(
                request_id=created["request_id"], poll_token=claimed["poll_token"]
            )
        )
        self.assertEqual(exchanged["device"]["label"], "Redmi A7 Pro")
        linked = pairing_api.store.list_devices(self.account["user_id"])
        self.assertEqual(len(linked), 1)
        self.assertEqual(linked[0]["device_id"], exchanged["device"]["device_id"])
        history = pairing_api.list_pairing_requests(self.authorization)["requests"]
        recorded = next(item for item in history if item["request_id"] == created["request_id"])
        self.assertEqual(recorded["state"], "exchanged")
        self.assertEqual(recorded["method"], "code")
        self.assertEqual(recorded["device_name"], "Redmi A7 Pro")
        self.assertEqual(recorded["device_id"], exchanged["device"]["device_id"])
        with self.assertRaises(HTTPException) as replay:
            pairing_api.exchange_approved_pairing(
                pairing_api.PairingExchangeRequest(
                    request_id=created["request_id"], poll_token=claimed["poll_token"]
                )
            )
        self.assertEqual(replay.exception.status_code, 409)

    def test_decline_never_links_a_device(self):
        created = self.create_code()
        claimed = self.claim(created)
        self.assertEqual(self.decide(created, "deny")["state"], "denied")
        self.assertEqual(pairing_api.get_mobile_pairing_status(
            created["request_id"], claimed["poll_token"]
        )["state"], "denied")
        with self.assertRaises(HTTPException):
            pairing_api.exchange_approved_pairing(
                pairing_api.PairingExchangeRequest(
                    request_id=created["request_id"], poll_token=claimed["poll_token"]
                )
            )
        self.assertEqual(pairing_api.store.list_devices(self.account["user_id"]), [])

    def test_qr_and_six_digit_pairing_methods_remain_independent(self):
        code_request = self.create_code()
        qr_request = pairing_api.create_pairing_request(
            pairing_api.CreatePairingRequest(label="QR Android"),
            self.request,
            self.authorization,
        )
        claimed = self.claim(code_request, "Redmi A7 Pro")
        self.assertEqual(claimed["request_id"], code_request["request_id"])
        history = pairing_api.list_pairing_requests(self.authorization)["requests"]
        methods = {item["request_id"]: item["method"] for item in history}
        self.assertEqual(methods[code_request["request_id"]], "code")
        self.assertEqual(methods[qr_request["request_id"]], "qr")

    def test_generating_a_new_code_invalidates_the_previous_unclaimed_code(self):
        with patch.object(pairing_api.secrets, "randbelow", side_effect=[123456, 123456, 654321]):
            first = self.create_code()
            second = self.create_code()
        self.assertEqual(first["code"], "123456")
        self.assertEqual(second["code"], "654321")
        with self.assertRaises(HTTPException) as invalidated:
            self.claim(first)
        self.assertEqual(invalidated.exception.status_code, 404)
        claimed = self.claim(second)
        self.assertEqual(claimed["request_id"], second["request_id"])

    def test_invalid_and_reused_codes_are_rejected(self):
        created = self.create_code()
        invalid_code = "000000" if created["code"] != "000000" else "000001"
        with self.assertRaises(HTTPException) as invalid:
            pairing_api.claim_code_pairing_request(
                pairing_api.ClaimCodePairingRequest(code=invalid_code),
                self.request,
            )
        self.assertEqual(invalid.exception.status_code, 404)
        self.claim(created)
        with self.assertRaises(HTTPException) as reused:
            self.claim(created)
        self.assertEqual(reused.exception.status_code, 404)

    def test_code_expiry_and_pending_approval_expiry(self):
        created = self.create_code()
        future = datetime.now(timezone.utc) + timedelta(seconds=301)
        with patch.object(pairing_api, "_now", return_value=future):
            with self.assertRaises(HTTPException) as expired:
                self.claim(created)
        self.assertEqual(expired.exception.status_code, 410)

        second = self.create_code()
        self.claim(second)
        with patch.object(pairing_api, "_now", return_value=future):
            with self.assertRaises(HTTPException) as approval_expired:
                self.decide(second, "approve")
        self.assertEqual(approval_expired.exception.status_code, 410)

    def test_claimed_code_keeps_its_full_approval_window(self):
        created = self.create_code()
        claim_time = datetime.fromisoformat(created["expires_at"]) - timedelta(seconds=1)
        with patch.object(pairing_api, "_now", return_value=claim_time):
            claimed = self.claim(created, "Redmi A7 Pro")

        # The original code is now expired, but the five-minute owner-approval
        # window starts when the phone claims it and must remain valid.
        after_code_expiry = datetime.fromisoformat(created["expires_at"]) + timedelta(seconds=2)
        with patch.object(pairing_api, "_now", return_value=after_code_expiry):
            requests = pairing_api.list_pairing_requests(self.authorization)
            status = pairing_api.get_mobile_pairing_status(
                created["request_id"], claimed["poll_token"]
            )
        item = next(x for x in requests["requests"] if x["request_id"] == created["request_id"])
        self.assertEqual(item["state"], "pending_approval")
        self.assertEqual(status["state"], "pending_approval")

    def test_claim_attempts_are_rate_limited(self):
        for _ in range(8):
            with self.assertRaises(HTTPException):
                pairing_api.claim_code_pairing_request(
                    pairing_api.ClaimCodePairingRequest(code="000000"),
                    self.request,
                )
        with self.assertRaises(HTTPException) as limited:
            pairing_api.claim_code_pairing_request(
                pairing_api.ClaimCodePairingRequest(code="000000"),
                self.request,
            )
        self.assertEqual(limited.exception.status_code, 429)

    def test_http_routes_complete_the_full_pairing_handshake(self):
        app = FastAPI()
        app.include_router(pairing_api.router)
        client = TestClient(app)

        created = client.post(
            "/identity/pairing/code-requests",
            headers={"Authorization": self.authorization},
            json={"label": "Owner browser"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        code_data = created.json()
        self.assertRegex(code_data["code"], r"^\d{6}$")

        non_ascii = client.post(
            "/identity/pairing/code-claims",
            json={"code": "１２３４５６", "platform": "android", "label": "Test phone"},
        )
        self.assertEqual(non_ascii.status_code, 422)

        claimed = client.post(
            "/identity/pairing/code-claims",
            json={"code": code_data["code"], "platform": "android", "label": "Redmi A7 Pro"},
        )
        self.assertEqual(claimed.status_code, 200, claimed.text)
        claim_data = claimed.json()

        pending = client.get(
            "/identity/pairing/requests",
            headers={"Authorization": self.authorization},
        )
        self.assertEqual(pending.status_code, 200, pending.text)
        self.assertEqual(pending.json()["requests"][0]["state"], "pending_approval")

        decision = client.post(
            f"/identity/pairing/requests/{code_data['request_id']}/decision",
            headers={"Authorization": self.authorization},
            json={"decision": "approve"},
        )
        self.assertEqual(decision.status_code, 200, decision.text)
        self.assertEqual(decision.json()["state"], "approved")

        status = client.get(
            f"/identity/pairing/requests/{code_data['request_id']}/mobile-status",
            headers={"X-VOSI-Pairing-Poll-Token": claim_data["poll_token"]},
        )
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json()["state"], "approved")

        exchanged = client.post(
            "/identity/pairing/exchange",
            json={"request_id": code_data["request_id"], "poll_token": claim_data["poll_token"]},
        )
        self.assertEqual(exchanged.status_code, 200, exchanged.text)
        self.assertEqual(exchanged.json()["device"]["label"], "Redmi A7 Pro")

    def test_concurrent_claims_have_exactly_one_winner(self):
        from concurrent.futures import ThreadPoolExecutor

        created = self.create_code()

        def claim_once():
            try:
                return ("success", self.claim(created)["request_id"])
            except HTTPException as error:
                return ("rejected", error.status_code)

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(lambda _: claim_once(), range(2)))
        successes = [item for item in outcomes if item[0] == "success"]
        rejected = [item for item in outcomes if item[0] == "rejected"]
        self.assertEqual(len(successes), 1, outcomes)
        self.assertEqual(len(rejected), 1, outcomes)
        self.assertEqual(rejected[0][1], 404)

    def test_owner_can_revoke_and_reconnect_device(self):
        created = self.create_code()
        claimed = self.claim(created, "Redmi A7 Pro")
        self.decide(created, "approve")
        exchanged = pairing_api.exchange_approved_pairing(
            pairing_api.PairingExchangeRequest(
                request_id=created["request_id"], poll_token=claimed["poll_token"]
            )
        )
        old_device_id = exchanged["device"]["device_id"]

        app = FastAPI()
        app.include_router(identity_api.router)
        with patch.object(identity_api, "store", pairing_api.store):
            client = TestClient(app)
            listed = client.get("/identity/devices", headers={"Authorization": self.authorization})
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(listed.json()["devices"][0]["device_id"], old_device_id)

            revoked = client.delete(
                f"/identity/devices/{old_device_id}",
                headers={"Authorization": self.authorization},
            )
            self.assertEqual(revoked.status_code, 200, revoked.text)
            self.assertTrue(revoked.json()["revoked"])
            self.assertEqual(pairing_api.store.list_devices(self.account["user_id"]), [])
            revoked_record = next(
                item for item in pairing_api.devices.list_devices()
                if item["device_id"] == old_device_id
            )
            self.assertEqual(revoked_record["status"], "revoked")

        replacement = self.create_code()
        replacement_claim = self.claim(replacement, "Redmi A7 Pro")
        self.decide(replacement, "approve")
        replacement_exchange = pairing_api.exchange_approved_pairing(
            pairing_api.PairingExchangeRequest(
                request_id=replacement["request_id"],
                poll_token=replacement_claim["poll_token"],
            )
        )
        self.assertNotEqual(replacement_exchange["device"]["device_id"], old_device_id)
        self.assertEqual(len(pairing_api.store.list_devices(self.account["user_id"])), 1)

    def test_owner_sees_pending_request_and_connection_history(self):
        created = self.create_code()
        self.claim(created, "Redmi A7 Pro")
        result = pairing_api.list_pairing_requests(self.authorization)
        item = next(x for x in result["requests"] if x["request_id"] == created["request_id"])
        self.assertEqual(item["state"], "pending_approval")
        self.assertEqual(item["method"], "code")
        self.assertEqual(item["device_name"], "Redmi A7 Pro")


if __name__ == "__main__":
    unittest.main()
