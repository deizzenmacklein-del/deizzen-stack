"""End-to-end tests for the Pulse feed: media upload, photo posts, delete, report, admin moderation."""
import base64
import unittest

from stack.test_api.test_app_features import _make_server, _req

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class PulseTests(unittest.TestCase):
    srv = base = d = feat = None
    alice_token = bob_token = owner_token = ""

    @classmethod
    def setUpClass(cls):
        cls.srv, cls.d, cls.base, cls.feat = _make_server()
        st, res = _req(cls.base, "POST", "/api/app/signup", None, {"username": "alice", "password": "Pz9vLx47Qm"})
        cls.alice_token = res["token"]
        st, res = _req(cls.base, "POST", "/api/app/signup", None, {"username": "bob", "password": "Pz9vLx47Qm"})
        cls.bob_token = res["token"]
        st, res = _req(cls.base, "POST", "/api/app/signup", None, {"username": "owner", "password": "Pz9vLx47Qm"})
        cls.owner_token = res["token"]
        import sqlite3
        cls.d.conn.execute("UPDATE app_accounts SET tg_id=900001 WHERE username_lc='owner'")
        cls.d.conn.commit()

    @classmethod
    def tearDownClass(cls):
        cls.d.close()
        cls.srv.shutdown()

    def test_upload_requires_signin(self):
        import urllib.request
        req = urllib.request.Request(self.base + "/api/app/media", data=b"x", method="POST",
                                     headers={"Content-Type": "image/png"})
        try:
            urllib.request.urlopen(req)
            self.fail("expected error")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 401)

    def test_upload_rejects_bad_type(self):
        import urllib.request
        req = urllib.request.Request(self.base + "/api/app/media", data=b"x", method="POST",
                                     headers={"Authorization": "Bearer " + self.alice_token,
                                              "Content-Type": "application/zip"})
        try:
            urllib.request.urlopen(req)
            self.fail("expected error")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 400)

    def test_upload_rejects_too_large(self):
        import urllib.request
        big = b"x" * (5 * 1024 * 1024 + 1)
        req = urllib.request.Request(self.base + "/api/app/media", data=big, method="POST",
                                     headers={"Authorization": "Bearer " + self.alice_token,
                                              "Content-Type": "image/png"})
        try:
            urllib.request.urlopen(req)
            self.fail("expected error")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 400)

    def test_full_pulse_flow(self):
        import urllib.request
        # alice uploads a photo
        req = urllib.request.Request(self.base + "/api/app/media", data=PNG, method="POST",
                                     headers={"Authorization": "Bearer " + self.alice_token,
                                              "Content-Type": "image/png", "X-File-Name": "cat.png"})
        up = urllib.request.urlopen(req)
        self.assertEqual(up.status, 200)
        media_id = int(__import__("json").loads(up.read())["media_id"])

        # alice posts it
        st, res = _req(self.base, "POST", "/api/app/community/posts", self.alice_token,
                       {"text": "My first pulse", "media_id": media_id})
        self.assertEqual(st, 200, res)
        post_id = res["id"]

        # bob cannot delete alice's post
        st, res = _req(self.base, "POST", f"/api/app/community/posts/{post_id}/delete", self.bob_token, {})
        self.assertEqual(st, 403)

        # bob reports it
        st, res = _req(self.base, "POST", f"/api/app/community/posts/{post_id}/report", self.bob_token,
                       {"reason": "test report"})
        self.assertEqual(st, 200, res)

        # feed shows media + mine flags
        st, res = _req(self.base, "GET", "/api/app/pulse", self.bob_token, None)
        self.assertEqual(st, 200)
        post = next(p for p in res["posts"] if p["id"] == post_id)
        self.assertEqual(post["media"]["id"], media_id)
        self.assertFalse(post["mine"])

        # bob cannot attach alice's media to his own post
        st, res = _req(self.base, "POST", "/api/app/community/posts", self.bob_token,
                       {"text": "steal", "media_id": media_id})
        self.assertEqual(st, 400)

        # admin sees the report
        st, res = _req(self.base, "GET", "/api/admin/community/reports", self.owner_token, None)
        self.assertEqual(st, 200)
        self.assertTrue(any(r["post_id"] == post_id for r in res["reports"]))

        # admin deletes it
        st, res = _req(self.base, "POST", "/api/admin/community/reports/decide", self.owner_token,
                       {"post_id": post_id, "action": "delete"})
        self.assertEqual(st, 200, res)

        # it is gone from the feed
        st, res = _req(self.base, "GET", "/api/app/pulse", self.bob_token, None)
        self.assertFalse(any(p["id"] == post_id for p in res["posts"]))

    def test_delete_own_post(self):
        st, res = _req(self.base, "POST", "/api/app/community/posts", self.bob_token, {"text": "mine"})
        self.assertEqual(st, 200)
        pid = res["id"]
        st, res = _req(self.base, "POST", f"/api/app/community/posts/{pid}/delete", self.bob_token, {})
        self.assertEqual(st, 200)
        st, res = _req(self.base, "GET", "/api/app/pulse", self.bob_token, None)
        self.assertFalse(any(p["id"] == pid for p in res["posts"]))

    def test_media_roundtrip(self):
        import urllib.request
        req = urllib.request.Request(self.base + "/api/app/media", data=PNG, method="POST",
                                     headers={"Authorization": "Bearer " + self.alice_token,
                                              "Content-Type": "image/png"})
        mid = int(__import__("json").loads(urllib.request.urlopen(req).read())["media_id"])
        got = urllib.request.urlopen(urllib.request.Request(
            self.base + f"/api/app/media/{mid}",
            headers={"Authorization": "Bearer " + self.bob_token}))
        self.assertEqual(got.status, 200)
        self.assertEqual(got.read(), PNG)


if __name__ == "__main__":
    unittest.main()
