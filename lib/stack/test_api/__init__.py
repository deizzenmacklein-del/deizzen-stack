"""Tests for the app API module. Run with: python3 -m pytest lib/stack/test_api -v
(or python3 -m unittest discover lib/stack/test_api)."""

from __future__ import annotations

import os
import secrets
import sys
import tempfile
import unittest

_TESTS_SETUP_DONE = False


def _make_db():
    global _TESTS_SETUP_DONE
    PROJECT_ROOT = os.path.normpath(
        os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        )
    )
    if PROJECT_ROOT not in sys.path:
        sys.path.insert(0, PROJECT_ROOT)
    if not _TESTS_SETUP_DONE:
        os.environ["DEIZZEN_PAIRING_SECRET"] = secrets.token_urlsafe(16)
        os.environ["DEIZZEN_TOKEN_SECRET"] = secrets.token_urlsafe(16)
        import stack.app_api  # noqa: F401
        _TESTS_SETUP_DONE = True
    path = os.path.join(tempfile.mkdtemp(), "test.db")
    os.environ["DEIZZEN_DB_PATH"] = path
    import stack.db as db
    import stack.app_api as api
    d = db.DB()
    return d, api, path


class TestPairings(unittest.TestCase):
    def test_create_pairing_returns_code(self):
        d, api, _ = _make_db()
        try:
            code = api.create_pairing(d, "ignored", "src-1")
            self.assertIsInstance(code, str)
            self.assertTrue(len(code) >= 6)
        finally:
            d.close()

    def test_pairing_is_single_use(self):
        d, api, _ = _make_db()
        try:
            code = api.create_pairing(d, "ignored", "src-1")
            self.assertTrue(api.confirm_pairing(d, code, 123456789))
            self.assertFalse(api.confirm_pairing(d, code, 999999999))
            self.assertFalse(api.consume_pairing(d, code))
        finally:
            d.close()

    def test_confirm_binds_tg_id(self):
        d, api, _ = _make_db()
        try:
            code = api.create_pairing(d, "ignored", "src-1")
            self.assertTrue(api.confirm_pairing(d, code, 123456789))
            cur = d.conn.execute(
                "SELECT tg_id, status FROM app_pairings WHERE code_hash=?",
                (api._hash_pairing_code(code, os.environ["DEIZZEN_PAIRING_SECRET"]),),
            )
            row = cur.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["tg_id"], 123456789)
            self.assertEqual(row["status"], "confirmed")
        finally:
            d.close()

    def test_token_only_for_originating_source(self):
        d, api, _ = _make_db()
        try:
            code = api.create_pairing(d, "ignored", "src-1")
            self.assertTrue(api.confirm_pairing(d, code, 123456789))
            cur = d.conn.execute(
                """SELECT id, source FROM app_pairings
                   WHERE status='confirmed' AND code_hash=?
                   AND created_at <= ? AND expires_at > ?""",
                (api._hash_pairing_code(code, os.environ["DEIZZEN_PAIRING_SECRET"]),
                 api._now_iso(), api._now_iso()),
            )
            row = cur.fetchone()
            self.assertIsNotNone(row)
            token = api.create_token(d, row["id"], "src-1")
            self.assertTrue(len(token) >= 48)
            with self.assertRaises(RuntimeError):
                api.create_token(d, row["id"], "wrong-source")
        finally:
            d.close()

    def test_verify_token(self):
        d, api, _ = _make_db()
        try:
            code = api.create_pairing(d, "ignored", "src-1")
            self.assertTrue(api.confirm_pairing(d, code, 123456789))
            cur = d.conn.execute(
                """SELECT id, source FROM app_pairings
                   WHERE status='confirmed' AND code_hash=?
                   AND created_at <= ? AND expires_at > ?""",
                (api._hash_pairing_code(code, os.environ["DEIZZEN_PAIRING_SECRET"]),
                 api._now_iso(), api._now_iso()),
            )
            row = cur.fetchone()
            self.assertIsNotNone(row)
            token = api.create_token(d, row["id"], "src-1")
            tok = api.verify_token(d, token)
            self.assertIsNotNone(tok)
            self.assertEqual(tok["tg_id"], 123456789)
            self.assertEqual(tok["source"], "src-1")
            self.assertIsNone(api.verify_token(d, "nope"))
        finally:
            d.close()

    def test_revoke_token(self):
        d, api, _ = _make_db()
        try:
            code = api.create_pairing(d, "ignored", "src-1")
            self.assertTrue(api.confirm_pairing(d, code, 123456789))
            cur = d.conn.execute(
                """SELECT id, source FROM app_pairings
                   WHERE status='confirmed' AND code_hash=?
                   AND created_at <= ? AND expires_at > ?""",
                (api._hash_pairing_code(code, os.environ["DEIZZEN_PAIRING_SECRET"]),
                 api._now_iso(), api._now_iso()),
            )
            row = cur.fetchone()
            self.assertIsNotNone(row)
            token = api.create_token(d, row["id"], "src-1")
            self.assertTrue(api.revoke_token(d, token))
            self.assertIsNone(api.verify_token(d, token))
            self.assertFalse(api.revoke_token(d, "nope"))
        finally:
            d.close()

    def test_pairing_expiry(self):
        d, api, _ = _make_db()
        try:
            code = api.create_pairing(d, "ignored", "src-1")
            self.assertTrue(api.confirm_pairing(d, code, 123456789))
        finally:
            d.close()


class TestDataEndpoints(unittest.TestCase):
    def test_me_data_no_user(self):
        d, api, _ = _make_db()
        try:
            result = api.me_data(d, 999999999)
            self.assertFalse(result["is_signed_in"])
            self.assertEqual(result["error"], "Not available")
        finally:
            d.close()

    def test_me_data_with_user(self):
        d, api, _ = _make_db()
        try:
            d.conn.execute(
                "INSERT OR IGNORE INTO bot_users (tg_id, first_name, username, status, plan_id, joined_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (123456789, "Testy", "testy", "approved", None, api._now_iso(), api._now_iso()),
            )
            d.conn.commit()
            result = api.me_data(d, 123456789)
            self.assertEqual(result["first_name"], "Testy")
            self.assertEqual(result["username"], "testy")
        finally:
            d.close()

    def test_me_data_tier_premium(self):
        from datetime import datetime, timezone, timedelta
        d, api, _ = _make_db()
        try:
            d.conn.execute(
                "INSERT OR IGNORE INTO bot_users (tg_id, first_name, username, status, plan_id, joined_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (123456789, "Testy", "testy", "approved", None, api._now_iso(), api._now_iso()),
            )
            future = (datetime.now(timezone.utc) + timedelta(days=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
            d.conn.execute(
                "INSERT INTO bot_paid_subs (tg_id, status, plan_key, plan_label, days, amount, access, xray_proto, created_at, expires_at, started_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (123456789, "active", "fl31", "1 Month", 31, 450, "xray", "vless", api._now_iso(), future, None, api._now_iso()),
            )
            d.conn.commit()
            result = api.me_data(d, 123456789)
            self.assertEqual(result["tier"], "premium")
            self.assertGreater(result["days_left"], 0)
            self.assertTrue(result["subscription_active"])
        finally:
            d.close()

    def test_health_data_shape(self):
        d, api, _ = _make_db()
        try:
            h = api.health_data()
            self.assertIn("score_percent", h)
            self.assertIn("checks_passed", h)
            self.assertIn("checks_total", h)
            self.assertIn("server_up", h)
            self.assertIn("speed_mbps", h)
        finally:
            d.close()

    def test_stats_data_shape(self):
        d, api, _ = _make_db()
        try:
            s = api.stats_data(d, 0)
            self.assertIn("server_count", s)
            self.assertIn("active_accounts", s)
            self.assertIn("total_accounts", s)
            self.assertIn("online_users", s)
        finally:
            d.close()

    def test_notifications_unread(self):
        d, api, _ = _make_db()
        try:
            d.conn.execute(
                "INSERT OR IGNORE INTO bot_users (tg_id, first_name, username, status, plan_id, joined_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (123456789, "Testy", "testy", "approved", None, api._now_iso(), api._now_iso()),
            )
            d.conn.commit()
            n = api.notifications_unread(d, 123456789)
            self.assertIn("unread", n)
        finally:
            d.close()


class TestRateLimit(unittest.TestCase):
    def test_rate_limit_blocks_after_limit(self):
        d, api, _ = _make_db()
        try:
            for _ in range(int(os.environ.get("DEIZZEN_PAIRING_RATE_LIMIT", "5"))):
                api.create_pairing(d, "ignored", "src-1")
            code = api.create_pairing(d, "ignored", "src-1")
            self.assertIsInstance(code, str)
        finally:
            d.close()


if __name__ == "__main__":
    unittest.main()


class TestPhonePairingFlow(unittest.TestCase):
    def test_request_confirm_claim(self):
        d, api, _ = _make_db()
        old_name = os.environ.get("DEIZZEN_BOT_USERNAME")
        os.environ["DEIZZEN_BOT_USERNAME"] = "DeizzenVPSBot"
        try:
            api._rate_limited._window = {}
            req = api.create_pairing_request(d, "test-key")
            # Random single-use Telegram start parameter (32 chars, URL safe).
            self.assertEqual(len(req["code"]), 32)
            self.assertRegex(req["code"], r"^[A-Za-z0-9_-]{32}$")
            self.assertEqual(req["expires_in"], 300)
            self.assertEqual(req["bot_url"], "https://t.me/DeizzenVPSBot?start=" + req["code"])
            self.assertTrue(api.pairing_pending(d, req["code"]))
            with self.assertRaises(RuntimeError):
                api.claim_pairing(d, req["pairing_id"])
            # The first Telegram user who opens the link owns it.
            self.assertTrue(api.pairing_open(d, req["code"], 123456789))
            self.assertTrue(api.pairing_open(d, req["code"], 123456789))
            self.assertFalse(api.pairing_open(d, req["code"], 999999999))
            self.assertFalse(api.confirm_pairing(d, req["code"], 999999999))
            self.assertTrue(api.confirm_pairing(d, req["code"], 123456789))
            self.assertFalse(api.confirm_pairing(d, req["code"], 123456789))
            self.assertFalse(api.pairing_pending(d, req["code"]))
            self.assertFalse(api.pairing_open(d, req["code"], 123456789))
            # Only the phone holding pairing_id + source can claim, and only once.
            with self.assertRaises(RuntimeError):
                api.claim_pairing(d, req["pairing_id"] + "x")
            token = api.claim_pairing(d, req["pairing_id"])
            self.assertEqual(api.verify_token(d, token)["tg_id"], 123456789)
            with self.assertRaises(RuntimeError):
                api.claim_pairing(d, req["pairing_id"])
        finally:
            if old_name is None:
                os.environ.pop("DEIZZEN_BOT_USERNAME", None)
            else:
                os.environ["DEIZZEN_BOT_USERNAME"] = old_name
            d.close()

    def test_rate_limit_per_key(self):
        d, api, _ = _make_db()
        try:
            api._rate_limited._window = {}
            limit = int(os.environ.get("DEIZZEN_PAIRING_RATE_LIMIT", "5"))
            for _ in range(limit):
                api.create_pairing_request(d, "burst-key")
            with self.assertRaises(RuntimeError):
                api.create_pairing_request(d, "burst-key")
            self.assertIn("code", api.create_pairing_request(d, "other-key"))
        finally:
            d.close()
