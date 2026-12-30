"""End-to-end tests for app_features over real HTTP (AppAPIHandler + temp SQLite).

Run: python3 -m unittest lib/stack.test_api.test_app_features -v  (from repo root)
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
from http.server import ThreadingHTTPServer

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
for _p in (PROJECT_ROOT, os.path.join(PROJECT_ROOT, "lib")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

ADMIN_TG = 900001


def _make_server():
    os.environ["DEIZZEN_PAIRING_SECRET"] = secrets.token_urlsafe(16)
    os.environ["DEIZZEN_TOKEN_SECRET"] = secrets.token_urlsafe(16)
    os.environ["ADMIN_ID"] = str(ADMIN_TG)
    tmp = tempfile.mkdtemp()
    os.environ["DEIZZEN_DB_PATH"] = os.path.join(tmp, "test.db")
    conf = os.path.join(tmp, "stack.conf")
    with open(conf, "w") as fh:
        fh.write("DOMAIN=test.example.com\nPUBLIC_IP=203.0.113.9\nSSH_WS_PORT=80\nTLS_PORT=443\n"
                 "SSH_PORT=22\nSERVER_MESSAGE=Welcome to Deizzen\n")
    os.environ["DEIZZEN_CONFIG_PATH"] = conf
    os.environ["DEIZZEN_SPEEDTEST_DIR"] = os.path.join(tmp, "speed")
    import stack.db as dbmod
    import stack.app_api as api
    import stack.app_features as feat
    d = dbmod.DB()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), api.AppAPIHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    return srv, d, base, feat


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


class AppFeaturesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.db, cls.base, cls.feat = _make_server()
        import stack.telegram_bot as bot
        cls.bot = bot
        cls._orig_create = bot.create_account

        def fake_create(protocol, fields, db=None, tg_id=None):
            db = db or cls.db
            username = fields["username"]
            expires = "2099-01-01T00:00:00Z"
            try:
                from datetime import datetime, timedelta, timezone
                days = int(fields.get("days") or 1)
                expires = (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                pass
            db.conn.execute(
                "INSERT INTO accounts (username, protocol, status, created_at, expires_at, notes) "
                "VALUES (?,?,'active',?,?,?)",
                (username, protocol, "2026-01-01T00:00:00Z", expires, "app"))
            aid = db.conn.execute("SELECT id FROM accounts WHERE username=?", (username,)).fetchone()[0]
            if protocol == "ssh":
                db.conn.execute("INSERT OR REPLACE INTO ssh_account_map(account_id, linux_username, uid) VALUES (?,?,?)",
                                (aid, username, 1000))
                db.conn.execute(
                    "INSERT OR REPLACE INTO ssh_password_vault(account_id, password_b64, updated_at) VALUES (?,?,?)",
                    (aid, __import__("base64").b64encode((fields.get("password") or "pw").encode()).decode(),
                     "2026-01-01T00:00:00Z"))
            else:
                db.conn.execute(
                    "INSERT OR REPLACE INTO protocol_credentials(account_id, protocol, credential, active) VALUES (?,?,?,1)",
                    (aid, protocol, "cred-" + username))
            from stack import account_limits as al
            al.set_creation_limits(db, protocol, username,
                                   quota_gb=float(fields.get("quota_gb") or 0),
                                   device_limit=int(fields.get("device_limit") or 0),
                                   speed_mbps=0)
            if tg_id is not None:
                from stack import bot_store as bs
                bs.set_owner(db, aid, tg_id)
            db.conn.commit()
            return "receipt", aid

        cls.fake_create = fake_create
        bot.create_account = fake_create
        # User A (app only, new)
        st, r = _req(cls.base, "POST", "/api/app/signup", body={"username": "alice", "password": "Strong1234"})
        assert st == 200, (st, r)
        cls.alice_token = r["token"]
        cls.alice_id = r["me"].get("app_username") and None
        st, me = _req(cls.base, "GET", "/api/me", cls.alice_token)
        assert st == 200
        cls.alice_me = me
        # User B
        st, r = _req(cls.base, "POST", "/api/app/signup", body={"username": "bob", "password": "Strong1234"})
        assert st == 200, (st, r)
        cls.bob_token = r["token"]
        # Admin app account linked to ADMIN_TG
        st, r = _req(cls.base, "POST", "/api/app/signup", body={"username": "owner", "password": "Strong1234"})
        assert st == 200, (st, r)
        cls.admin_token = r["token"]
        from stack import bot_store as bs
        bs.upsert_user(cls.db, ADMIN_TG, "Deizzen", "deizzen")
        bs.ensure_owner(cls.db, ADMIN_TG, "Deizzen", "deizzen")
        cls.db.conn.execute("UPDATE app_accounts SET tg_id=? WHERE username_lc='owner'", (ADMIN_TG,))
        cls.db.conn.commit()

    @classmethod
    def tearDownClass(cls):
        cls.bot.create_account = cls._orig_create
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_01_signup_no_approval_and_trial(self):
        st, home = _req(self.base, "GET", "/api/app/home", self.alice_token)
        self.assertEqual(st, 200)
        me = home["me"]
        self.assertTrue(me["approved"])
        self.assertEqual(me["plan_state"]["mode"], "trial")
        self.assertEqual(me["plan_state"]["days_left"], 2)
        self.assertEqual(len(home["plans"]), 5)
        self.assertIn("health", home)
        self.assertIn("stats", home)

    def test_02_create_trial_limits(self):
        # invalid protocol
        st, r = _req(self.base, "POST", "/api/app/create", self.alice_token, {"protocol": "ftp"})
        self.assertEqual(st, 400)
        # too many days -> capped to trial days
        st, r = _req(self.base, "POST", "/api/app/create", self.alice_token,
                     {"protocol": "ssh", "days": 30, "data_gb": 10, "device_limit": 1, "password": "auto"})
        self.assertEqual(st, 200, r)
        acct = r["account"]
        self.assertEqual(acct["protocol"], "ssh")
        self.assertLessEqual(acct["days_left"], 2)
        self.assertIn("payloads", acct)
        self.assertEqual(len(acct["payloads"]), 2)
        self.assertIn("CONNECT test.example.com", acct["payloads"][0]["value"])
        self.assertTrue(acct["password"])
        # second SSH refused (trial: one SSH)
        st, r = _req(self.base, "POST", "/api/app/create", self.alice_token, {"protocol": "ssh"})
        self.assertEqual(st, 403)
        self.assertEqual(r["error"], "trial_limit")
        # one xray allowed
        st, r = _req(self.base, "POST", "/api/app/create", self.alice_token, {"protocol": "vless"})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["account"]["protocol"], "vless")
        self.assertIn("vless://", r["account"]["link"])
        # second xray refused
        st, r = _req(self.base, "POST", "/api/app/create", self.alice_token, {"protocol": "trojan"})
        self.assertEqual(st, 403)
        self.assertEqual(r["error"], "trial_limit")

    def test_03_account_list_ownership(self):
        st, r = _req(self.base, "GET", "/api/app/accounts", self.alice_token)
        self.assertEqual(st, 200)
        self.assertEqual(len(r["accounts"]), 2)
        aid = r["accounts"][0]["id"]
        # Bob cannot read or act on Alice's account
        st, r2 = _req(self.base, "GET", f"/api/app/accounts/{aid}", self.bob_token)
        self.assertEqual(st, 403)
        st, r2 = _req(self.base, "POST", f"/api/app/accounts/{aid}/action", self.bob_token, {"action": "on"})
        self.assertEqual(st, 403)
        # Search/filter
        st, r3 = _req(self.base, "GET", "/api/app/accounts?q=vless", self.alice_token)
        self.assertEqual(len(r3["accounts"]), 1)

    def test_04_account_detail_actions(self):
        st, r = _req(self.base, "GET", "/api/app/accounts", self.alice_token)
        ssh = next(a for a in r["accounts"] if a["protocol"] == "ssh")
        xray = next(a for a in r["accounts"] if a["protocol"] == "vless")
        st, d = _req(self.base, "GET", f"/api/app/accounts/{ssh['id']}", self.alice_token)
        self.assertEqual(st, 200)
        self.assertEqual(len(d["payloads"]), 2)
        self.assertIn("SSH ACCOUNT CREATED", d["receipt_text"])
        self.assertEqual(d["links"][0]["value"], "test.example.com:80")
        # Xray link after reset (credential rotates only in xray config; fake path)
        st, d2 = _req(self.base, "GET", f"/api/app/accounts/{xray['id']}", self.alice_token)
        self.assertIn("vless://", d2["link"])
        # device limit and speed limit edits are stored (DB-level checks)
        st, res = _req(self.base, "POST", f"/api/app/accounts/{ssh['id']}/action", self.alice_token,
                       {"action": "devices", "limit": 2})
        self.assertEqual(st, 200, res)
        st, res = _req(self.base, "POST", f"/api/app/accounts/{ssh['id']}/action", self.alice_token,
                       {"action": "speed", "speed_mbps": 5})
        self.assertEqual(st, 200, res)
        self.assertEqual(res["account"]["rate_limit_kbps"], 5 * 1024)
        st, d3 = _req(self.base, "GET", f"/api/app/accounts/{ssh['id']}", self.alice_token)
        self.assertEqual(d3["device_limit"], 2)
        self.assertEqual(d3["max_speed_mbps"], 5.0)
        # delete requires confirm
        st, res = _req(self.base, "POST", f"/api/app/accounts/{xray['id']}/action", self.alice_token,
                       {"action": "delete"})
        self.assertEqual(st, 400)
        self.assertEqual(res["error"], "confirm_required")

    def test_05_renew_topup_requests_and_code_reuse(self):
        st, r = _req(self.base, "GET", "/api/app/accounts", self.alice_token)
        ssh = next(a for a in r["accounts"] if a["protocol"] == "ssh")
        st, res = _req(self.base, "POST", "/api/app/accounts/renew", self.alice_token,
                       {"account_id": ssh["id"], "days": 30, "message": "QWE12ABC3D confirmed"})
        self.assertEqual(st, 200, res)
        req_id = res["request"]["id"]
        # same M-Pesa code cannot be reused
        st, res2 = _req(self.base, "POST", "/api/app/accounts/topup", self.alice_token,
                        {"account_id": ssh["id"], "gb": 5, "message": "QWE12ABC3D confirmed"})
        self.assertEqual(st, 409)
        self.assertEqual(res2["error"], "code_used")
        # admin approves renew
        st, before = _req(self.base, "GET", f"/api/app/accounts/{ssh['id']}", self.alice_token)
        st, out = _req(self.base, "POST", f"/api/admin/requests/{req_id}/decide", self.admin_token,
                       {"action": "approve"})
        self.assertEqual(st, 200, out)
        st, after = _req(self.base, "GET", f"/api/app/accounts/{ssh['id']}", self.alice_token)
        self.assertGreater(after["expires_at"], before["expires_at"])
        # topup with a fresh code then approve
        st, res3 = _req(self.base, "POST", "/api/app/accounts/topup", self.alice_token,
                        {"account_id": ssh["id"], "gb": 5, "message": "ZZZ99YYY8X paid"})
        self.assertEqual(st, 200, res3)
        st, out = _req(self.base, "POST", f"/api/admin/requests/{res3['request']['id']}/decide",
                       self.admin_token, {"action": "approve"})
        self.assertEqual(st, 200, out)

    def test_06_orders_flow(self):
        st, plans = _req(self.base, "GET", "/api/app/plans", self.alice_token)
        self.assertEqual(st, 200)
        self.assertEqual(plans["mpesa"], "0114489522")
        # starter ssh order without proto ok; full plan needs proto
        st, r = _req(self.base, "POST", "/api/app/orders", self.alice_token,
                     {"plan_key": "st14", "access": "ssh"})
        self.assertEqual(st, 200, r)
        oid = r["order"]["id"]
        self.assertEqual(r["order"]["status"], "awaiting_payment")
        st, r = _req(self.base, "POST", f"/api/app/orders/{oid}/message", self.alice_token,
                     {"message": "MNO45PQR6S confirmed"})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["order"]["status"], "pending")
        # non-admin cannot decide
        st, r = _req(self.base, "POST", f"/api/admin/orders/{oid}/decide", self.alice_token, {"action": "grant"})
        self.assertEqual(st, 403)
        # admin sees it and grants
        st, pay = _req(self.base, "GET", "/api/admin/payments?status=pending", self.admin_token)
        self.assertEqual(st, 200)
        self.assertTrue(any(o["id"] == oid for o in pay["orders"]))
        st, r = _req(self.base, "POST", f"/api/admin/orders/{oid}/decide", self.admin_token, {"action": "grant"})
        self.assertEqual(st, 200, r)
        # Plan is now active with 14 days, mode paid; standard allows 2 accounts
        st, home = _req(self.base, "GET", "/api/app/home", self.alice_token)
        self.assertEqual(home["me"]["plan_state"]["mode"], "paid")
        self.assertEqual(home["me"]["plan_state"]["days_left"], 14)
        # second pending order rejected
        st, r2 = _req(self.base, "POST", "/api/app/orders", self.alice_token,
                      {"plan_key": "fl31", "access": "full", "xray_proto": "vless"})
        self.assertEqual(st, 200, r2)
        oid2 = r2["order"]["id"]
        st, r3 = _req(self.base, "POST", f"/api/app/orders/{oid2}/message", self.alice_token,
                      {"message": "ABC78DEF9G paid"})
        self.assertEqual(st, 200)
        st, r4 = _req(self.base, "POST", f"/api/admin/orders/{oid2}/decide", self.admin_token, {"action": "reject"})
        self.assertEqual(st, 200)
        st, r5 = _req(self.base, "POST", f"/api/app/orders/{oid2}/message", self.alice_token,
                      {"message": "XYZ11UVW2T paid"})
        self.assertEqual(st, 409)

    def test_07_profile_features(self):
        st, p = _req(self.base, "GET", "/api/app/profile", self.alice_token)
        self.assertEqual(st, 200)
        self.assertEqual(p["timezone"], "Africa/Nairobi")
        self.assertEqual(p["mpesa"], "0114489522")
        self.assertEqual(p["owner"], "@deizzen")
        st, r = _req(self.base, "POST", "/api/app/profile/timezone", self.alice_token, {"timezone": "Europe/London"})
        self.assertEqual(st, 200, r)
        st, p = _req(self.base, "GET", "/api/app/profile", self.alice_token)
        self.assertEqual(p["timezone"], "Europe/London")
        st, r = _req(self.base, "POST", "/api/app/profile/timezone", self.alice_token, {"timezone": "Not/AZone"})
        self.assertEqual(st, 400)
        st, r = _req(self.base, "POST", "/api/app/profile/alerts", self.alice_token, {"key": "ann", "value": False})
        self.assertEqual(st, 200)
        self.assertFalse(r["alerts"]["ann"])
        st, r = _req(self.base, "POST", "/api/app/profile/terms", self.alice_token, {"agree": False})
        self.assertEqual(st, 400)
        st, r = _req(self.base, "POST", "/api/app/profile/terms", self.alice_token, {"agree": True})
        self.assertEqual(st, 200)
        self.assertIn("notifications", p)
        st, notes = _req(self.base, "GET", "/api/app/notifications", self.alice_token)
        self.assertEqual(st, 200)
        self.assertGreater(len(notes["notifications"]), 0)
        st, seen = _req(self.base, "POST", "/api/app/profile/notifications/seen", self.alice_token, {})
        self.assertEqual(seen["unread"], 0)
        st, ref = _req(self.base, "GET", "/api/app/referrals", self.alice_token)
        self.assertEqual(st, 200)
        self.assertFalse(ref["available"])

    def test_08_servers(self):
        st, s = _req(self.base, "GET", "/api/app/servers", self.alice_token)
        self.assertEqual(st, 200)
        self.assertEqual(s["server"]["domain"], "test.example.com")
        self.assertEqual(s["server"]["server_message"], "Welcome to Deizzen")
        self.assertIn("protocols", s)
        self.assertFalse(s["is_admin"])
        st, s2 = _req(self.base, "GET", "/api/app/servers", self.admin_token)
        self.assertTrue(s2["is_admin"])

    def test_09_admin(self):
        st, o = _req(self.base, "GET", "/api/admin/overview", self.admin_token)
        self.assertEqual(st, 200, o)
        self.assertIn("user_counts", o)
        st, u = _req(self.base, "GET", "/api/admin/users?kind=app", self.admin_token)
        self.assertEqual(st, 200)
        alice = next(x for x in u["users"] if x["username"] == "alice")
        # block alice -> her token is refused
        st, r = _req(self.base, "POST", "/api/admin/users/action", self.admin_token,
                     {"kind": "app", "id": alice["id"], "action": "block"})
        self.assertEqual(st, 200, r)
        st, home = _req(self.base, "GET", "/api/app/home", self.alice_token)
        self.assertEqual(st, 403)
        st, r = _req(self.base, "POST", "/api/admin/users/action", self.admin_token,
                     {"kind": "app", "id": alice["id"], "action": "unblock"})
        self.assertEqual(st, 200)
        st, home = _req(self.base, "GET", "/api/app/home", self.alice_token)
        self.assertEqual(st, 200)
        # add days
        st, r = _req(self.base, "POST", "/api/admin/users/action", self.admin_token,
                     {"kind": "app", "id": alice["id"], "action": "add_days", "days": 5})
        self.assertEqual(st, 200, r)
        st, home = _req(self.base, "GET", "/api/app/home", self.alice_token)
        self.assertEqual(home["me"]["plan_state"]["days_left"], 19)
        # accounts list / add days on account
        st, accs = _req(self.base, "GET", "/api/admin/accounts", self.admin_token)
        self.assertEqual(st, 200)
        self.assertGreaterEqual(accs["count"], 2)
        aid = accs["accounts"][0]["id"]
        st, r = _req(self.base, "POST", "/api/admin/accounts/action", self.admin_token,
                     {"account_id": aid, "action": "reduce_days", "days": 1})
        self.assertEqual(st, 200, r)
        # plans
        st, pl = _req(self.base, "GET", "/api/admin/plans", self.admin_token)
        self.assertEqual(st, 200)
        std = next(x for x in pl["plans"] if x["name"] == "Standard")
        st, r = _req(self.base, "POST", f"/api/admin/plans/{std['id']}", self.admin_token, {"max_devices": 3})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["plan"]["max_devices"], 3)
        st, r = _req(self.base, "POST", f"/api/admin/plans/{std['id']}", self.admin_token, {"max_devices": 2})
        self.assertEqual(st, 200)
        # broadcast + notification
        st, r = _req(self.base, "POST", "/api/admin/broadcast", self.admin_token,
                     {"text": "Hello from the admin", "audience": "all"})
        self.assertEqual(st, 200, r)
        self.assertGreaterEqual(r["app_sent"], 1)
        st, notes = _req(self.base, "GET", "/api/app/notifications", self.alice_token)
        self.assertTrue(any(n["kind"] == "broadcast" for n in notes["notifications"]))
        # maintenance toggle + notice
        st, r = _req(self.base, "POST", "/api/admin/maintenance", self.admin_token, {"on": True})
        self.assertEqual(st, 200)
        st, home = _req(self.base, "GET", "/api/app/home", self.alice_token)
        self.assertTrue(home["maintenance"])
        st, r = _req(self.base, "POST", "/api/admin/maintenance", self.admin_token, {"on": False})
        self.assertEqual(st, 200)
        st, r = _req(self.base, "POST", "/api/admin/notice", self.admin_token,
                     {"audience": "all", "duration_min": 30, "message": "Short maintenance"})
        self.assertEqual(st, 200, r)
        # alerts / activity / server / sales / vps / torrent
        st, r = _req(self.base, "GET", "/api/admin/alerts", self.admin_token)
        self.assertEqual(st, 200)
        st, r = _req(self.base, "GET", "/api/admin/activity?limit=10", self.admin_token)
        self.assertEqual(st, 200)
        self.assertGreater(len(r["activity"]), 0)
        st, r = _req(self.base, "GET", "/api/admin/server", self.admin_token)
        self.assertEqual(st, 200)
        st, r = _req(self.base, "GET", "/api/admin/sales", self.admin_token)
        self.assertEqual(st, 200)
        self.assertEqual(r["app_totals"]["month"], 250)
        st, r = _req(self.base, "POST", "/api/admin/vps-expiry", self.admin_token, {"date": "2027-01-15"})
        self.assertEqual(st, 200, r)
        st, r = _req(self.base, "GET", "/api/admin/server", self.admin_token)
        self.assertEqual(r["vps_expiry"], "2027-01-15")
        st, r = _req(self.base, "POST", "/api/admin/torrent", self.admin_token, {"on": False})
        # On a VPS with Xray this is 200; without an Xray config it reports a clear error.
        self.assertIn(st, (200, 400))
        st, r = _req(self.base, "GET", "/api/admin/payments?status=pending", self.admin_token)
        self.assertEqual(st, 200)

    def test_10_non_admin_denied(self):
        for path in ("/api/admin/overview", "/api/admin/users", "/api/admin/accounts",
                     "/api/admin/payments", "/api/admin/plans", "/api/admin/sales",
                     "/api/admin/alerts", "/api/admin/activity", "/api/admin/server"):
            st, r = _req(self.base, "GET", path, self.bob_token)
            self.assertEqual(st, 403, path)
        st, r = _req(self.base, "POST", "/api/admin/maintenance", self.bob_token, {"on": True})
        self.assertEqual(st, 403)
        st, r = _req(self.base, "GET", "/api/admin/overview", None)
        self.assertEqual(st, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)
