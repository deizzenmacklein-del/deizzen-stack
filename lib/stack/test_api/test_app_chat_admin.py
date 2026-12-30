"""Tests for admin account management + Telegram admin roles + Members Chat.

Run: python3 -m unittest lib.stack.test_api.test_app_chat_admin -v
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
from http.server import ThreadingHTTPServer

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
for _p in (PROJECT_ROOT, os.path.join(PROJECT_ROOT, "lib")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

ADMIN_TG = 900003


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


class AppChatAdminTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["DEIZZEN_PAIRING_SECRET"] = secrets.token_urlsafe(16)
        os.environ["DEIZZEN_TOKEN_SECRET"] = secrets.token_urlsafe(16)
        os.environ["ADMIN_ID"] = str(ADMIN_TG)
        os.environ["DEIZZEN_EXPO_PUSH_URL"] = "http://127.0.0.1:1/no-push-in-tests"
        tmp = tempfile.mkdtemp()
        os.environ["DEIZZEN_DB_PATH"] = os.path.join(tmp, "t.db")
        conf = os.path.join(tmp, "stack.conf")
        with open(conf, "w") as fh:
            fh.write("DOMAIN=test.example.com\nPUBLIC_IP=203.0.113.9\nSSH_WS_PORT=80\nTLS_PORT=443\nSSH_PORT=22\n")
        os.environ["DEIZZEN_CONFIG_PATH"] = conf
        os.environ["DEIZZEN_SPEEDTEST_DIR"] = os.path.join(tmp, "speed")
        import stack.db as dbmod
        import stack.app_api as api
        from stack import bot_store as bs
        cls.dbmod, cls.api, cls.bs = dbmod, api, bs
        cls.db = dbmod.DB()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), api.AppAPIHandler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.alice = cls._signup("alice")
        cls.bob = cls._signup("bob")
        cls.owner = cls._signup("owner")
        cls.carol = cls._signup("carol")
        bs.upsert_user(cls.db, ADMIN_TG, "Deizzen", "deizzen")
        bs.ensure_owner(cls.db, ADMIN_TG, "Deizzen", "deizzen")
        cls.db.conn.execute("UPDATE app_accounts SET tg_id=? WHERE username_lc='owner'", (ADMIN_TG,))
        cls.db.conn.commit()
        cls.alice_id = cls._acct_id("alice")
        cls.bob_id = cls._acct_id("bob")
        cls.exp = _iso(datetime.now(timezone.utc) + timedelta(days=3))
        cls.ssh_id = cls._account("alice", "ssh", 0, 50 * 1024 ** 3, cls.exp)
        cls.vless_id = cls._account("bob", "vless", 0, 0, cls.exp)
        cls.db.conn.execute("INSERT OR REPLACE INTO app_account_owner(account_id, app_account_id, created_at) VALUES (?,?,?)",
                            (cls.ssh_id, cls.alice_id, _iso(datetime.now(timezone.utc))))
        cls.db.conn.execute("INSERT OR REPLACE INTO app_account_owner(account_id, app_account_id, created_at) VALUES (?,?,?)",
                            (cls.vless_id, cls.bob_id, _iso(datetime.now(timezone.utc))))
        cls.db.conn.commit()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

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

    # ------------------------------------------------------------------ admin
    def test_01_admin_manages_all_accounts(self):
        # Admin can open and act on another member's account; a member cannot.
        st, r = _req(self.base, "GET", f"/api/app/accounts/{self.ssh_id}", self.owner)
        self.assertEqual(st, 200, r)
        self.assertTrue(r["admin_view"])
        self.assertIn("alice", r["owner"].lower())
        st, r = _req(self.base, "GET", f"/api/app/accounts/{self.ssh_id}", self.bob)
        self.assertEqual(st, 403)
        st, r = _req(self.base, "POST", f"/api/app/accounts/{self.ssh_id}/action", self.bob, {"action": "speed", "speed_mbps": 1})
        self.assertEqual(st, 403)
        # Admin sets speed on Alice's SSH account through the normal account action.
        st, r = _req(self.base, "POST", f"/api/app/accounts/{self.ssh_id}/action", self.owner, {"action": "speed", "speed_mbps": 8})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["account"]["rate_limit_kbps"], 8 * 1024)
        # Members cannot apply a direct top-up; admin can.
        st, r = _req(self.base, "POST", f"/api/app/accounts/{self.ssh_id}/action", self.alice, {"action": "topup", "gb": 5})
        self.assertEqual(st, 403)
        st, before = _req(self.base, "GET", f"/api/app/accounts/{self.ssh_id}", self.owner)
        st, r = _req(self.base, "POST", "/api/admin/accounts/action", self.owner,
                     {"account_id": self.ssh_id, "action": "topup", "gb": 5})
        self.assertEqual(st, 200, r)
        st, after = _req(self.base, "GET", f"/api/app/accounts/{self.ssh_id}", self.owner)
        self.assertEqual(int(after["quota_bytes"]), int(before["quota_bytes"]) + 5 * 1024 ** 3)
        # Admin adds and reduces days on any account.
        st, r = _req(self.base, "POST", "/api/admin/accounts/action", self.owner,
                     {"account_id": self.vless_id, "action": "add_days", "days": 30})
        self.assertEqual(st, 200, r)
        st, d = _req(self.base, "GET", f"/api/app/accounts/{self.vless_id}", self.owner)
        self.assertGreaterEqual(d["days_left"], 32)
        st, r = _req(self.base, "POST", "/api/admin/accounts/action", self.owner,
                     {"account_id": self.vless_id, "action": "reduce_days", "days": 25})
        self.assertEqual(st, 200, r)
        # Delete still needs confirmation (no OS delete runs before the check).
        st, r = _req(self.base, "POST", "/api/admin/accounts/action", self.owner,
                     {"account_id": self.vless_id, "action": "delete"})
        self.assertEqual(st, 400)
        self.assertEqual(r["error"], "confirm_required")
        # Devices action on a non-SSH account is refused with a clear message.
        st, r = _req(self.base, "POST", "/api/admin/accounts/action", self.owner,
                     {"account_id": self.vless_id, "action": "devices", "limit": 2})
        self.assertEqual(st, 400)
        self.assertEqual(r["error"], "not_ssh")
        # Non-admin cannot use admin account actions.
        st, r = _req(self.base, "POST", "/api/admin/accounts/action", self.bob,
                     {"account_id": self.ssh_id, "action": "add_days", "days": 30})
        self.assertEqual(st, 403)

    def test_02_telegram_admin_role_applied_in_app(self):
        # A Telegram user with admin role, linked to an app account, gets the admin panel.
        self.bs.upsert_user(self.db, 777001, "Helper", "helper")
        self.db.conn.execute("UPDATE bot_users SET status='admin' WHERE tg_id=?", (777001,))
        self.db.conn.commit()
        token = self._signup("helper")
        self.db.conn.execute("UPDATE app_accounts SET tg_id=? WHERE username_lc='helper'", (777001,))
        self.db.conn.commit()
        st, home = _req(self.base, "GET", "/api/app/home", token)
        self.assertEqual(st, 200)
        self.assertTrue(home["me"]["is_admin"])
        st, r = _req(self.base, "GET", "/api/admin/overview", token)
        self.assertEqual(st, 200, r)
        # A normal Telegram user linked to an app account is not an admin.
        self.bs.upsert_user(self.db, 777002, "Normal", "normal")
        self.db.conn.commit()
        self._signup("normal")
        self.db.conn.execute("UPDATE app_accounts SET tg_id=? WHERE username_lc='normal'", (777002,))
        self.db.conn.commit()
        st, tok2 = _req(self.base, "POST", "/api/app/login", body={"username": "normal", "password": "Strong1234"})
        self.assertEqual(st, 200, tok2)
        st, home2 = _req(self.base, "GET", "/api/app/home", tok2["token"])
        self.assertFalse(home2["me"]["is_admin"])
        st, r = _req(self.base, "GET", "/api/admin/overview", tok2["token"])
        self.assertEqual(st, 403)
        # Once promoted in Telegram (status admin), the same app account is admin after the right role.
        self.db.conn.execute("UPDATE bot_users SET status='approved' WHERE tg_id=?", (777001,))
        self.db.conn.commit()

    # ------------------------------------------------------------------ chat
    def test_03_members_chat(self):
        # Bob writes; Alice sees it with unread counts.
        st, r = _req(self.base, "POST", "/api/app/chat", self.bob, {"text": "Hello from Bob"})
        self.assertEqual(st, 200, r)
        bob_msg = r["message"]["id"]
        self.assertTrue(r["message"]["mine"])
        st, chat = _req(self.base, "GET", "/api/app/chat", self.alice)
        self.assertEqual(st, 200, chat)
        self.assertEqual(chat["room"], "general")
        self.assertEqual(chat["room_name"], "Members Chat")
        self.assertEqual(chat["messages"][-1]["text"], "Hello from Bob")
        self.assertFalse(chat["messages"][-1]["mine"])
        self.assertFalse(chat["messages"][-1]["can_delete"])
        self.assertEqual(chat["unread"], 1)
        st, home = _req(self.base, "GET", "/api/app/home", self.alice)
        self.assertEqual(home["chat_unread"], 1)
        st, home_b = _req(self.base, "GET", "/api/app/home", self.bob)
        self.assertEqual(home_b["chat_unread"], 0)
        # Alice marks read: unread goes to zero and home reflects it.
        st, r = _req(self.base, "POST", "/api/app/chat/read", self.alice, {"last_id": chat["latest_id"]})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["unread"], 0)
        st, home = _req(self.base, "GET", "/api/app/home", self.alice)
        self.assertEqual(home["chat_unread"], 0)
        # Alice replies. Bob can delete his own message; Bob cannot delete Alice's.
        st, r = _req(self.base, "POST", "/api/app/chat", self.alice, {"text": "Hi Bob"})
        self.assertEqual(st, 200, r)
        alice_msg = r["message"]["id"]
        st, r = _req(self.base, "GET", "/api/app/chat?after=0", self.bob)
        self.assertEqual(st, 200)
        after_ids = [m["id"] for m in r["messages"]]
        self.assertIn(alice_msg, after_ids)
        st, r = _req(self.base, "GET", f"/api/app/chat?after={bob_msg}", self.bob)
        self.assertNotIn(bob_msg, [m["id"] for m in r["messages"]])
        st, r = _req(self.base, "POST", f"/api/app/chat/{alice_msg}/delete", self.bob)
        self.assertEqual(st, 403)
        self.assertEqual(r["error"], "not_your_message")
        st, r = _req(self.base, "POST", f"/api/app/chat/{alice_msg}/delete", self.alice)
        self.assertEqual(st, 200, r)
        st, r = _req(self.base, "GET", "/api/app/chat", self.bob)
        mine = next(m for m in r["messages"] if m["id"] == alice_msg)
        self.assertTrue(mine["deleted"])
        self.assertEqual(mine["text"], "Message removed")
        # Admin can remove any message and sees the moderator flag.
        st, r = _req(self.base, "GET", "/api/app/chat", self.owner)
        self.assertTrue(r["can_moderate"])
        self.assertTrue(next(m for m in r["messages"] if m["id"] == bob_msg)["can_delete"])
        st, r = _req(self.base, "POST", f"/api/app/chat/{bob_msg}/delete", self.owner)
        self.assertEqual(st, 200, r)
        st, r = _req(self.base, "GET", "/api/app/chat", self.owner)
        self.assertTrue(next(m for m in r["messages"] if m["id"] == bob_msg)["deleted"])
        # Missing message -> 404.
        st, r = _req(self.base, "POST", "/api/app/chat/999999/delete", self.owner)
        self.assertEqual(st, 404)

    def test_04_chat_validation_and_rate_limit(self):
        st, r = _req(self.base, "POST", "/api/app/chat", self.alice, {"text": "   "})
        self.assertEqual(st, 400)
        self.assertEqual(r["error"], "empty_message")
        st, r = _req(self.base, "POST", "/api/app/chat", self.alice, {"text": "x" * 1001})
        self.assertEqual(st, 400)
        self.assertEqual(r["error"], "message_too_long")
        # Rate limit: 10 messages in the window, the 11th is refused.
        for i in range(10):
            st, r = _req(self.base, "POST", "/api/app/chat", self.carol, {"text": f"spam {i}"})
            self.assertEqual(st, 200, r)
        st, r = _req(self.base, "POST", "/api/app/chat", self.carol, {"text": "spam 11"})
        self.assertEqual(st, 429)
        self.assertEqual(r["error"], "too_fast")
        # Blocked accounts cannot read or write chat.
        self.db.conn.execute("UPDATE app_accounts SET blocked=1 WHERE username_lc='carol'")
        self.db.conn.commit()
        try:
            st, r = _req(self.base, "GET", "/api/app/chat", self.carol)
            self.assertEqual(st, 403)
            st, r = _req(self.base, "POST", "/api/app/chat", self.carol, {"text": "blocked"})
            self.assertEqual(st, 403)
        finally:
            self.db.conn.execute("UPDATE app_accounts SET blocked=0 WHERE username_lc='carol'")
            self.db.conn.commit()
        # Chat requires sign-in.
        st, r = _req(self.base, "GET", "/api/app/chat")
        self.assertEqual(st, 401)


if __name__ == "__main__":
    unittest.main()
