"""Tests for phone push alerts (app_push + /api/app/push/*) over real HTTP.

A local fake Expo push endpoint records every message, so no network or
Firebase account is needed. Run:
    python3 -m unittest lib.stack.test_api.test_app_push -v
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
for _p in (PROJECT_ROOT, os.path.join(PROJECT_ROOT, "lib")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

ADMIN_TG = 900002
SENT = []
FAIL_TOKENS = set()


class _FakeExpo(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        if isinstance(body, dict):
            body = [body]
        tickets = []
        for msg in body:
            SENT.append(msg)
            if msg.get("to") in FAIL_TOKENS:
                tickets.append({"status": "error", "details": {"error": "DeviceNotRegistered"}})
            else:
                tickets.append({"status": "ok", "id": "ticket-" + secrets.token_hex(4)})
        data = json.dumps({"data": tickets}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def _req(base, method, path, token=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode())
        except Exception:
            payload = {"error": "http_%d" % exc.code}
        return exc.code, payload


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class AppPushTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = ThreadingHTTPServer(("127.0.0.1", 0), _FakeExpo)
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()
        os.environ["DEIZZEN_EXPO_PUSH_URL"] = f"http://127.0.0.1:{cls.fake.server_address[1]}/push"
        os.environ["DEIZZEN_PAIRING_SECRET"] = secrets.token_urlsafe(16)
        os.environ["DEIZZEN_TOKEN_SECRET"] = secrets.token_urlsafe(16)
        os.environ["ADMIN_ID"] = str(ADMIN_TG)
        tmp = tempfile.mkdtemp()
        os.environ["DEIZZEN_DB_PATH"] = os.path.join(tmp, "push.db")
        conf = os.path.join(tmp, "stack.conf")
        with open(conf, "w") as fh:
            fh.write("DOMAIN=test.example.com\nPUBLIC_IP=203.0.113.9\nSSH_WS_PORT=80\nTLS_PORT=443\nSSH_PORT=22\n")
        os.environ["DEIZZEN_CONFIG_PATH"] = conf
        os.environ["DEIZZEN_SPEEDTEST_DIR"] = os.path.join(tmp, "speed")
        import stack.db as dbmod
        import stack.app_api as api
        import stack.app_features as feat
        import stack.app_push as push
        from stack import bot_store as bs
        cls.dbmod, cls.api, cls.feat, cls.push, cls.bs = dbmod, api, feat, push, bs
        cls.db = dbmod.DB()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), api.AppAPIHandler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.alice = cls._signup("alice")
        cls.bob = cls._signup("bob")
        cls.owner = cls._signup("owner")
        bs.upsert_user(cls.db, ADMIN_TG, "Deizzen", "deizzen")
        bs.ensure_owner(cls.db, ADMIN_TG, "Deizzen", "deizzen")
        cls.db.conn.execute("UPDATE app_accounts SET tg_id=? WHERE username_lc='owner'", (ADMIN_TG,))
        cls.db.conn.commit()
        cls.alice_id = cls._acct_id("alice")
        cls.bob_id = cls._acct_id("bob")
        cls.alice_account = cls._account("alice", "ssh", 0, 0, _iso(datetime.now(timezone.utc) + timedelta(days=3)))
        cls.db.conn.execute("INSERT OR REPLACE INTO app_account_owner(account_id, app_account_id, created_at) VALUES (?,?,?)",
                            (cls.alice_account, cls.alice_id, _iso(datetime.now(timezone.utc))))
        cls.db.conn.commit()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.fake.shutdown()
        cls.fake.server_close()

    @classmethod
    def _signup(cls, name):
        st, r = _req(cls.base, "POST", "/api/app/signup", body={"username": name, "password": "Strong1234"})
        assert st == 200, (st, r)
        return r["token"]

    @classmethod
    def _acct_id(cls, name):
        return int(cls.db.conn.execute("SELECT id FROM app_accounts WHERE username_lc=?", (name,)).fetchone()[0])

    @classmethod
    def _account(cls, username, protocol, used, quota, expires):
        cls.db.conn.execute(
            "INSERT INTO accounts (username, protocol, status, created_at, expires_at, used_bytes, quota_bytes) "
            "VALUES (?,?,'active',?,?,?,?)",
            (username, protocol, "2026-01-01T00:00:00Z", expires, int(used), int(quota)))
        aid = int(cls.db.conn.execute("SELECT id FROM accounts WHERE username=?", (username,)).fetchone()[0])
        cls.db.conn.commit()
        return aid

    def _clear(self):
        SENT.clear()

    def _sent_to(self, token):
        return [m for m in SENT if m.get("to") == token]

    def test_01_register_validation_and_profile(self):
        self._clear()
        st, r = _req(self.base, "POST", "/api/app/push/register", body={"token": "ExponentPushToken[a-1]"})
        self.assertEqual(st, 401)
        st, r = _req(self.base, "POST", "/api/app/push/register", self.alice, {"token": "not-a-token"})
        self.assertEqual(st, 400)
        self.assertEqual(r["error"], "invalid_push_token")
        st, r = _req(self.base, "POST", "/api/app/push/register", self.alice,
                     {"token": "ExponentPushToken[alice-device-1]", "platform": "android", "device_id": "emu-1"})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["devices"], 1)
        st, r = _req(self.base, "POST", "/api/app/push/register", self.bob,
                     {"token": "ExponentPushToken[bob-device-1]", "platform": "android", "device_id": "emu-2"})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["devices"], 1)
        st, prof = _req(self.base, "GET", "/api/app/profile", self.alice)
        self.assertEqual(st, 200)
        self.assertEqual(prof["push"]["devices"], 1)
        # re-register same device with a new token deactivates the old one
        st, r = _req(self.base, "POST", "/api/app/push/register", self.alice,
                     {"token": "ExponentPushToken[alice-device-2]", "platform": "android", "device_id": "emu-1"})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["devices"], 1)
        st, prof = _req(self.base, "GET", "/api/app/profile", self.alice)
        self.assertEqual(prof["push"]["devices"], 1)
        # put device 1 back for the rest of the tests
        st, r = _req(self.base, "POST", "/api/app/push/register", self.alice,
                     {"token": "ExponentPushToken[alice-device-1]", "platform": "android", "device_id": "emu-1"})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["devices"], 1)

    def test_02_payment_decision_push(self):
        self._clear()
        st, r = _req(self.base, "POST", "/api/app/orders", self.alice, {"plan_key": "st14", "access": "ssh"})
        self.assertEqual(st, 200, r)
        oid = r["order"]["id"]
        st, r = _req(self.base, "POST", f"/api/app/orders/{oid}/message", self.alice, {"message": "QWE12ABC3D paid"})
        self.assertEqual(st, 200, r)
        st, r = _req(self.base, "POST", f"/api/admin/orders/{oid}/decide", self.owner, {"action": "grant"})
        self.assertEqual(st, 200, r)
        msgs = self._sent_to("ExponentPushToken[alice-device-1]")
        self.assertEqual(len(msgs), 1, SENT)
        self.assertEqual(msgs[0]["title"], "Payment confirmed")
        self.assertEqual(msgs[0]["channelId"], "payments")
        self.assertIn("2 Weeks", msgs[0]["body"])
        self.assertEqual(msgs[0]["data"]["kind"], "order_granted")
        # reject path: request for renew
        self._clear()
        st, r = _req(self.base, "POST", "/api/app/accounts/renew", self.alice,
                     {"account_id": self.alice_account, "days": 30, "message": "ZZZ99YYY8X paid"})
        self.assertEqual(st, 200, r)
        rid = r["request"]["id"]
        self._clear()
        st, r = _req(self.base, "POST", f"/api/admin/requests/{rid}/decide", self.owner, {"action": "reject"})
        self.assertEqual(st, 200, r)
        msgs = self._sent_to("ExponentPushToken[alice-device-1]")
        self.assertEqual(len(msgs), 1, SENT)
        self.assertEqual(msgs[0]["title"], "Request not approved")
        self.assertEqual(msgs[0]["channelId"], "payments")

    def test_03_announcements_broadcast_and_notice(self):
        self._clear()
        st, r = _req(self.base, "POST", "/api/admin/broadcast", self.owner, {"text": "Hello everyone", "audience": "all"})
        self.assertEqual(st, 200, r)
        for tok in ("ExponentPushToken[alice-device-1]", "ExponentPushToken[bob-device-1]"):
            msgs = self._sent_to(tok)
            self.assertTrue(msgs, tok)
            self.assertEqual(msgs[-1]["title"], "Announcement")
            self.assertEqual(msgs[-1]["body"], "Hello everyone")
            self.assertEqual(msgs[-1]["channelId"], "announcements")
        self._clear()
        st, r = _req(self.base, "POST", "/api/admin/notice", self.owner,
                     {"message": "Maintenance at midnight", "duration_min": 30, "audience": "all"})
        self.assertEqual(st, 200, r)
        msgs = self._sent_to("ExponentPushToken[alice-device-1]")
        self.assertEqual(len(msgs), 1, SENT)
        self.assertEqual(msgs[0]["title"], "Server notice")
        self.assertEqual(msgs[0]["body"], "Maintenance at midnight")

    def test_04_alert_switches(self):
        self._clear()
        st, r = _req(self.base, "POST", "/api/app/profile/alerts", self.alice, {"key": "ann", "value": False})
        self.assertEqual(st, 200, r)
        st, r = _req(self.base, "POST", "/api/admin/broadcast", self.owner, {"text": "Second announcement", "audience": "all"})
        self.assertEqual(st, 200, r)
        self.assertEqual(len(self._sent_to("ExponentPushToken[alice-device-1]")), 0)
        self.assertEqual(len(self._sent_to("ExponentPushToken[bob-device-1]")), 1)
        # payments always pass even with announcements off
        self._clear()
        st, r = _req(self.base, "POST", "/api/app/profile/alerts", self.alice, {"key": "data", "value": False})
        self.assertEqual(st, 200, r)
        n = self.push.notify_app_account(self.db, self.alice_id, "order_rejected", "Your order was rejected.")
        self.assertEqual(n, 1)
        self.assertEqual(self._sent_to("ExponentPushToken[alice-device-1]")[0]["title"], "Payment not confirmed")
        st, r = _req(self.base, "POST", "/api/app/profile/alerts", self.alice, {"key": "ann", "value": True})
        self.assertEqual(st, 200, r)
        st, r = _req(self.base, "POST", "/api/app/profile/alerts", self.alice, {"key": "data", "value": True})
        self.assertEqual(st, 200, r)

    def test_05_data_alerts_once_per_level(self):
        self._clear()
        gb = 1024 ** 3
        self.db.conn.execute("UPDATE accounts SET used_bytes=?, quota_bytes=?, expires_at=? WHERE id=?",
                             (int(45 * gb), int(50 * gb), _iso(datetime.now(timezone.utc) + timedelta(days=3)),
                              self.alice_account))
        self.db.conn.commit()
        out = self.push.run_data_alerts(self.db)
        self.assertTrue(any(p["kind"] == "data_80" for p in out), out)
        msgs = self._sent_to("ExponentPushToken[alice-device-1]")
        self.assertEqual(len(msgs), 1, SENT)
        self.assertEqual(msgs[0]["title"], "Data almost finished")
        self.assertEqual(msgs[0]["channelId"], "data")
        self.assertIn("90%", msgs[0]["body"])
        # second run: no duplicate
        self._clear()
        self.push.run_data_alerts(self.db)
        self.assertEqual(len(self._sent_to("ExponentPushToken[alice-device-1]")), 0)
        # full quota -> 100% alert
        self.db.conn.execute("UPDATE accounts SET used_bytes=? WHERE id=?", (int(50 * gb), self.alice_account))
        self.db.conn.commit()
        out = self.push.run_data_alerts(self.db)
        self.assertTrue(any(p["kind"] == "data_100" for p in out), out)
        msgs = self._sent_to("ExponentPushToken[alice-device-1]")
        self.assertEqual(len(msgs), 1, SENT)
        self.assertEqual(msgs[0]["title"], "Data finished")
        # data switch off -> no push, and top-up re-arms the 80% alert
        st, r = _req(self.base, "POST", "/api/app/profile/alerts", self.alice, {"key": "data", "value": False})
        self.assertEqual(st, 200, r)
        self.db.conn.execute("UPDATE accounts SET used_bytes=?, quota_bytes=? WHERE id=?",
                             (int(48 * gb), int(60 * gb), self.alice_account))
        self.db.conn.commit()
        self._clear()
        self.push.run_data_alerts(self.db)
        self.assertEqual(len(self._sent_to("ExponentPushToken[alice-device-1]")), 0)
        st, r = _req(self.base, "POST", "/api/app/profile/alerts", self.alice, {"key": "data", "value": True})
        self.assertEqual(st, 200, r)
        out = self.push.run_data_alerts(self.db)
        self.assertTrue(any(p["kind"] == "data_80" for p in out), out)

    def test_06_expiry_alerts_12h_and_ended(self):
        self._clear()
        now = datetime.now(timezone.utc)
        self.db.conn.execute("UPDATE accounts SET expires_at=?, status='active' WHERE id=?",
                             (_iso(now + timedelta(hours=6)), self.alice_account))
        self.db.conn.commit()
        out = self.push.run_expiry_alerts(self.db)
        self.assertTrue(any(p["kind"] == "expiry_12h" and p["account_id"] == self.alice_account for p in out), out)
        msgs = self._sent_to("ExponentPushToken[alice-device-1]")
        self.assertEqual(len(msgs), 1, SENT)
        self.assertEqual(msgs[0]["title"], "Account expires soon")
        self.assertEqual(msgs[0]["channelId"], "expiry")
        self.assertIn("about 6 hours", msgs[0]["body"])
        # no duplicate on next run
        self._clear()
        self.push.run_expiry_alerts(self.db)
        self.assertEqual(len(self._sent_to("ExponentPushToken[alice-device-1]")), 0)
        # expired account
        self.db.conn.execute("UPDATE accounts SET expires_at=?, status='expired' WHERE id=?",
                             (_iso(now - timedelta(hours=1)), self.alice_account))
        self.db.conn.commit()
        out = self.push.run_expiry_alerts(self.db)
        self.assertTrue(any(p["kind"] == "expiry_ended" for p in out), out)
        msgs = self._sent_to("ExponentPushToken[alice-device-1]")
        self.assertEqual(len(msgs), 1, SENT)
        self.assertEqual(msgs[0]["title"], "Account expired")
        # paid plan ending in 5 hours
        self._clear()
        self.db.conn.execute("UPDATE app_accounts SET plan_expires_at=? WHERE id=?",
                             (_iso(now + timedelta(hours=5)), self.alice_id))
        self.db.conn.commit()
        out = self.push.run_expiry_alerts(self.db)
        self.assertTrue(any(p["kind"] == "expiry_12h" and p["account_id"] is None for p in out), out)
        msgs = self._sent_to("ExponentPushToken[alice-device-1]")
        self.assertEqual(len(msgs), 1, SENT)
        self.assertIn("plan ends", msgs[0]["body"])
        # data switch off does not stop expiry alerts; expiry switch does
        st, r = _req(self.base, "POST", "/api/app/profile/alerts", self.alice, {"key": "expiry", "value": False})
        self.assertEqual(st, 200, r)
        self._clear()
        self.assertEqual(self.push.notify_app_account(self.db, self.alice_id, "expiry_12h", "Test expiry msg", dedupe="t1"), 0)
        st, r = _req(self.base, "POST", "/api/app/profile/alerts", self.alice, {"key": "expiry", "value": True})
        self.assertEqual(st, 200, r)

    def test_07_dead_token_removed(self):
        FAIL_TOKENS.add("ExponentPushToken[bob-device-1]")
        try:
            self._clear()
            st, r = _req(self.base, "POST", "/api/admin/broadcast", self.owner, {"text": "Dead token test", "audience": "all"})
            self.assertEqual(st, 200, r)
            self.assertEqual(len(self._sent_to("ExponentPushToken[bob-device-1]")), 1)
            st, prof = _req(self.base, "GET", "/api/app/profile", self.bob)
            self.assertEqual(prof["push"]["devices"], 0)
            self._clear()
            st, r = _req(self.base, "POST", "/api/admin/broadcast", self.owner, {"text": "After dead token", "audience": "all"})
            self.assertEqual(st, 200, r)
            self.assertEqual(len(self._sent_to("ExponentPushToken[bob-device-1]")), 0)
            self.assertEqual(len(self._sent_to("ExponentPushToken[alice-device-1]")), 1)
        finally:
            FAIL_TOKENS.discard("ExponentPushToken[bob-device-1]")

    def test_08_bot_notify_hook_for_linked_account(self):
        # Bob's app account is linked to a Telegram ID; bs.notify pushes to the app.
        self.db.conn.execute("UPDATE app_accounts SET tg_id=? WHERE username_lc='bob'", (555002,))
        self.db.conn.commit()
        st, r = _req(self.base, "POST", "/api/app/push/register", self.bob,
                     {"token": "ExponentPushToken[bob-device-3]", "platform": "android", "device_id": "emu-3"})
        self.assertEqual(st, 200, r)
        self._clear()
        self.bs.notify(self.db, 555002, "renewal_approved", "Your renewal for 'bobx' was approved: +30 days.")
        msgs = self._sent_to("ExponentPushToken[bob-device-3]")
        self.assertEqual(len(msgs), 1, SENT)
        self.assertEqual(msgs[0]["title"], "Request approved")
        self.assertEqual(msgs[0]["channelId"], "payments")
        self.assertIn("+30 days", msgs[0]["body"])

    def test_09_unregister(self):
        self._clear()
        st, r = _req(self.base, "POST", "/api/app/push/unregister", self.alice,
                     {"token": "ExponentPushToken[alice-device-1]"})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["devices"], 0)
        st, r = _req(self.base, "POST", "/api/admin/broadcast", self.owner, {"text": "No devices now", "audience": "all"})
        self.assertEqual(st, 200, r)
        self.assertEqual(len(self._sent_to("ExponentPushToken[alice-device-1]")), 0)
        # Network failure never breaks an API request.
        os.environ["DEIZZEN_EXPO_PUSH_URL"] = "http://127.0.0.1:1/unreachable"
        try:
            st, r = _req(self.base, "POST", "/api/app/push/register", self.alice,
                         {"token": "ExponentPushToken[alice-device-9]", "platform": "android", "device_id": "emu-9"})
            self.assertEqual(st, 200, r)
            n = self.push.notify_app_account(self.db, self.alice_id, "order_granted", "Offline push test")
            self.assertEqual(n, 0)
        finally:
            os.environ["DEIZZEN_EXPO_PUSH_URL"] = f"http://127.0.0.1:{self.fake.server_address[1]}/push"


if __name__ == "__main__":
    unittest.main()
