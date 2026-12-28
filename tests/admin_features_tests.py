"""Tests for the admin features: auto backup, VPS expiry, alerts, sales,
torrent blocking, referrals and maintenance notices.

Registered by tests/test_suite.py, which passes itself in so that the
shared helpers (_FakeTelegram, _make_bot, ...) and the same test DB are
used. Run the whole suite with: python3 tests/test_suite.py
"""
import json
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

TS = None


def register(suite_module):
    """Store the test-suite module and return the (name, fn) pairs."""
    global TS
    TS = suite_module
    return [
        ("backup_snapshot_roundtrip_rebuild_down_days",
         test_backup_snapshot_roundtrip_rebuild_down_days),
        ("backup_bot_flow_admin_only_empty_damaged",
         test_backup_bot_flow_admin_only_empty_damaged),
        ("backup_auto_tick_and_pinned_found_startup",
         test_backup_auto_tick_and_pinned_found_startup),
    ]


# ------------------------------------------------------------------ helpers

def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _clear_backup_settings():
    from stack.db import DB
    db = DB()
    try:
        db.conn.execute("DELETE FROM bot_settings WHERE key LIKE 'backup_%'")
        db.conn.commit()
    finally:
        db.close()


def _cleanup_backups():
    from stack import backup_manager as bm
    for b in bm.list_backups():
        try:
            bm.delete_backup(b["filename"])
        except Exception:
            pass
    bdir = bm.backups_dir()
    for p in bdir.glob("backup-*"):
        try:
            p.unlink()
        except OSError:
            pass


def _state_set(**kw):
    from stack import state as st
    data = st.load()
    data.update(kw)
    st.save(data)


def _purge_accounts(usernames):
    from stack.db import DB
    T = TS
    db = DB()
    try:
        for uname in usernames:
            for proto in ("vless", "vmess", "trojan", "ssh"):
                row = db.conn.execute(
                    "SELECT id FROM accounts WHERE protocol=? AND username=?",
                    (proto, uname)).fetchone()
                if row:
                    try:
                        T._purge_account_id(db, row["id"])
                    except Exception:
                        pass
            db.conn.execute("DELETE FROM accounts WHERE username=?", (uname,))
        db.conn.commit()
    finally:
        db.close()


def _ssh_patches():
    from stack import ssh_accounts as ssh, limits as lm, banner as bn
    return [
        patch.object(ssh, "_run", return_value=(0, "", "")),
        patch.object(ssh.pwd, "getpwnam", side_effect=KeyError("no user")),
        patch.object(ssh, "_detect_sshd_group", return_value=None),
        patch.object(lm, "apply_ssh_limit", return_value={"ok": True}),
        patch.object(lm, "clear_ssh_limit", return_value={"ok": True}),
        patch.object(bn, "get_message", return_value=""),
    ]


def _base_xray_cfg():
    return {"inbounds": [
        {"protocol": "vless", "settings": {"clients": []}},
        {"protocol": "vmess", "settings": {"clients": []}},
        {"protocol": "trojan", "settings": {"clients": []}},
    ]}


# ------------------------------------------------------------------ feature 1

def test_backup_snapshot_roundtrip_rebuild_down_days():
    from stack.db import DB
    from stack import snapshot as sn, state as st, ssh_accounts as ssh
    from stack import xray_accounts as xa, limits as lm, banner as bn
    T = TS
    import tempfile
    tmpdir = Path(tempfile.mkdtemp(prefix="deizzen-snap-"))
    db_path = str(tmpdir / "main.db")
    old_state = st.load()
    _cleanup_backups()
    db = DB(db_path)
    T._db_ssh_account(db, "bkssh1", days=20, password="pw-one")
    now_dt = datetime.now(timezone.utc)
    db.conn.execute(
        "INSERT INTO accounts (username, protocol, status, created_at, expires_at) "
        "VALUES (?,?,?,?,?)",
        ("bkxray1", "vless", "active", _iso(now_dt), _iso(now_dt + timedelta(days=25))))
    xid = db.conn.execute("SELECT id FROM accounts WHERE username='bkxray1'").fetchone()[0]
    db.conn.execute(
        "INSERT INTO protocol_credentials (account_id, protocol, credential, active) "
        "VALUES (?,?,?,1)", (xid, "vless", "cred-1"))
    db.conn.commit()
    db.close()
    _state_set(SERVER_MESSAGE="Welcome {{SERVER_NAME}}", VPS_EXPIRY="2027-01-05")
    db = DB(db_path)
    d1 = sn.digest(db)
    snap = sn.create_snapshot(db, notes="unit", now="2026-12-20T03:00:00Z")
    assert snap["filename"].startswith("backup-") and snap["filename"].endswith(".tar.gz")
    assert snap["counts"] == {"ssh": 1, "xray": 1, "users": 0, "accounts": 2}, snap["counts"]
    assert snap["size_bytes"] > 0 and snap["empty"] is False
    # digest changes when an account is added
    T._db_ssh_account(db, "bkssh2", days=7)
    assert sn.digest(db) != d1
    # tar contents: manifest, settings, db; never bot.env or a token
    with tarfile.open(snap["path"], "r:gz") as tf:
        names = tf.getnames()
        manifest = json.loads(tf.extractfile("manifest.json").read().decode())
        settings = json.loads(tf.extractfile("settings.json").read().decode())
    assert "manifest.json" in names and "settings.json" in names and sn.DB_ARCNAME in names
    assert not any("bot.env" in n for n in names), names
    assert manifest["kind"] == sn.KIND and manifest["bot_token_included"] is False
    assert "BOT_TOKEN" not in json.dumps(manifest)
    assert settings["SERVER_MESSAGE"] == "Welcome {{SERVER_NAME}}"
    ok, detail, meta = sn.verify_snapshot(snap["path"])
    assert ok and meta["counts"]["ssh"] == 1, detail
    db.close()
    # simulate total loss, then restore
    db = DB(db_path)
    for table in ("protocol_credentials", "ssh_password_vault", "ssh_account_map",
                  "bot_ownership", "accounts"):
        db.conn.execute(f"DELETE FROM {table}")
    db.conn.commit()
    db.close()
    _state_set(SERVER_MESSAGE="", VPS_EXPIRY="2027-01-05")
    res = sn.restore_snapshot(snap["path"], db_path=db_path, new_vps=True)
    assert res["ok"] and res["safety_backup"], res
    db = DB(db_path)
    names_after = {r["username"] for r in db.conn.execute("SELECT username FROM accounts")}
    assert names_after == {"bkssh1", "bkxray1"}, names_after
    # restore applies the server message and clears the old VPS date
    st_now = st.load()
    assert st_now.get("SERVER_MESSAGE") == "Welcome {{SERVER_NAME}}", st_now
    assert not st_now.get("VPS_EXPIRY"), st_now
    # rebuild from DB: SSH user + Xray client come back from rows
    saved = {}

    def fake_activate(cfg, path, previous_cfg=None):
        saved["cfg"] = json.loads(json.dumps(cfg))
        return None

    patches = _ssh_patches() + [
        patch.object(xa, "_load_config", return_value=_base_xray_cfg()),
        patch.object(xa, "_save_validate_activate", side_effect=fake_activate),
    ]
    for p in patches:
        p.start()
    try:
        rb = sn.rebuild_from_db(db)
        assert rb["ok"], rb
        assert rb["restored"] == 2, rb
        emails = []
        for inb in saved["cfg"]["inbounds"]:
            for c in inb.get("settings", {}).get("clients", []):
                emails.append((inb["protocol"], c.get("email")))
        assert ("vless", "bkxray1@vless") in emails, emails
        # running it again is safe
        rb2 = sn.rebuild_from_db(db)
        assert rb2["ok"] and rb2["restored"] == 2, rb2
        # only the active account is put back in Xray
        db.conn.execute("UPDATE accounts SET status='suspended' WHERE username='bkxray1'")
        db.conn.commit()
        rb3 = sn.rebuild_from_db(db)
        assert rb3["ok"], rb3
        emails3 = []
        for inb in saved["cfg"]["inbounds"]:
            for c in inb.get("settings", {}).get("clients", []):
                emails3.append(c.get("email"))
        assert "bkxray1@vless" not in emails3, emails3
    finally:
        for p in patches:
            p.stop()
    # down days: added once per restore, only to active accounts
    T._db_ssh_account(db, "bksusp", status="suspended", days=10)
    exp_before = _dt(db.conn.execute(
        "SELECT expires_at FROM accounts WHERE username='bkssh1'").fetchone()[0])
    susp_before = db.conn.execute(
        "SELECT expires_at FROM accounts WHERE username='bksusp'").fetchone()[0]
    changed = sn.apply_down_days(db, 5, "restore-key-1")
    assert changed == 1, changed
    exp_after = db.conn.execute(
        "SELECT expires_at FROM accounts WHERE username='bkssh1'").fetchone()[0]
    assert exp_after == _iso(exp_before + timedelta(days=5)), exp_after
    susp_after = db.conn.execute(
        "SELECT expires_at FROM accounts WHERE username='bksusp'").fetchone()[0]
    assert susp_after == susp_before
    assert sn.apply_down_days(db, 5, "restore-key-1") == 0
    assert db.conn.execute(
        "SELECT expires_at FROM accounts WHERE username='bkssh1'").fetchone()[0] == exp_after
    db.close()
    st.save(old_state)
    _cleanup_backups()
    try:
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)
    except Exception:
        pass


def test_backup_bot_flow_admin_only_empty_damaged():
    from stack.db import DB
    from stack import snapshot as sn, bot_store as bs, backup_manager as bm
    T = TS
    T._bot_clean_slate()
    _clear_backup_settings()
    _cleanup_backups()
    T._approve_user(6201, "Bak", "bak")
    db = DB()
    T._db_ssh_account(db, "bkbot1", days=20, password="pw-bot")
    db.close()
    _state_set(SERVER_MESSAGE="Hello {{SERVER_NAME}}", VPS_EXPIRY="2027-01-05")
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    bot.handle(T._bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "bk", first_name="Deizzen"))
    assert "BACKUP & RESTORE" in api.last_text() and "sensitive" in api.last_text()
    assert "bu:now" in api.all_callbacks() or api.events[-1][1] is not None
    last_cb = []
    for row in api.events[-1][1]["inline_keyboard"]:
        for b in row:
            if "callback_data" in b:
                last_cb.append(b["callback_data"])
    for want in ("bu:now", "bu:restore", "bu:set", "bu:hist"):
        assert want in last_cb, (want, last_cb)
    # manual backup: sends the document to the admin only
    bot.handle(T._bot_cb(42, "bu:now", first_name="Deizzen"))
    assert "Backup sent" in api.last_text(), api.last_text()
    assert len(api.documents) == 1 and str(api.documents[0][0]) == "42"
    assert api.documents[0][1].startswith("backup-")
    db = DB()
    st = bot._backup_state(db)
    assert st.get("last_at") and st.get("digest"), st
    # settings: auto toggle, time validation
    bot.handle(T._bot_cb(42, "bu:set", first_name="Deizzen"))
    assert "Auto-backup: ON" in api.last_text(), api.last_text()
    bot.handle(T._bot_cb(42, "bu:auto", first_name="Deizzen"))
    assert bs.get_setting(db, "backup_auto", "1") == "0"
    assert "Auto-backup: OFF" in api.last_text()
    bot.handle(T._bot_cb(42, "bu:auto", first_name="Deizzen"))
    assert bs.get_setting(db, "backup_auto", "1") == "1"
    bot.handle(T._bot_cb(42, "bu:time", first_name="Deizzen"))
    bot.handle(T._bot_update(42, "25:99", first_name="Deizzen"))
    assert "Please type a time" in api.last_text(), api.last_text()
    bot.handle(T._bot_update(42, "04:30", first_name="Deizzen"))
    assert bs.get_setting(db, "backup_daily_at", "") == "04:30"
    assert "BACKUP SETTINGS" in api.last_text()
    bot.handle(T._bot_cb(42, "bu:hist", first_name="Deizzen"))
    assert "BACKUP HISTORY" in api.last_text()
    # old snapshot for the "8 days down" prompt
    snap2 = sn.create_snapshot(db, now="2026-12-20T03:00:00Z")
    db.conn.execute("DELETE FROM accounts")
    db.conn.commit()
    db.close()
    _state_set(SERVER_MESSAGE="", VPS_EXPIRY="2027-02-01")
    bot.handle(T._bot_cb(42, "bu:restore", first_name="Deizzen"))
    assert "RESTORE A BACKUP" in api.last_text(), api.last_text()
    cbs = []
    for row in api.events[-1][1]["inline_keyboard"]:
        for b in row:
            if "callback_data" in b:
                cbs.append(b["callback_data"])
    assert f"br:{snap2['filename']}" in cbs, cbs
    bot.handle(T._bot_cb(42, f"br:{snap2['filename']}", first_name="Deizzen"))
    assert "Restore this backup" in api.last_text(), api.last_text()
    patches = _ssh_patches() + [
        patch.object(sn, "run_connection_tests",
                     return_value={"working": True, "domain": "deizzen.test", "checks": []}),
    ]
    for p in patches:
        p.start()
    try:
        bot.handle(T._bot_cb(42, "bu:go", first_name="Deizzen"))
        assert "GIVE DAYS BACK" in api.last_text(), api.last_text()
        assert "8 days" in api.last_text(), api.last_text()
        cbs = []
        for row in api.events[-1][1]["inline_keyboard"]:
            for b in row:
                if "callback_data" in b:
                    cbs.append(b["callback_data"])
        for want in ("bu:days", "bu:daysx", "bu:none"):
            assert want in cbs, (want, cbs)
        db = DB()
        exp0 = db.conn.execute(
            "SELECT expires_at FROM accounts WHERE username='bkbot1'").fetchone()[0]
        db.close()
        bot.handle(T._bot_cb(42, "bu:days", first_name="Deizzen"))
        txt = api.last_text()
        assert "RESTORE COMPLETE" in txt and "accounts restored" in txt, txt
        assert "8 days added" in txt and "deizzen.test: working" in txt, txt
        db = DB()
        exp1 = db.conn.execute(
            "SELECT expires_at FROM accounts WHERE username='bkbot1'").fetchone()[0]
        assert exp1 == _iso(_dt(exp0) + timedelta(days=8)), (exp0, exp1)
        st_now = __import__("stack.state", fromlist=["load"]).load()
        assert st_now.get("SERVER_MESSAGE") == "Hello {{SERVER_NAME}}", st_now
        assert not st_now.get("VPS_EXPIRY"), st_now
        db.close()
        # running the same restore again does not give days twice
        bot.handle(T._bot_cb(42, f"br:{snap2['filename']}", first_name="Deizzen"))
        bot.handle(T._bot_cb(42, "bu:go", first_name="Deizzen"))
        txt = api.last_text()
        assert "RESTORE COMPLETE" in txt and "GIVE DAYS BACK" not in txt, txt
        db = DB()
        exp2 = db.conn.execute(
            "SELECT expires_at FROM accounts WHERE username='bkbot1'").fetchone()[0]
        assert exp2 == exp0, (exp0, exp2)
        db.close()
    finally:
        for p in patches:
            p.stop()
    # damaged file is refused; data stays
    bdir = bm.backups_dir()
    bad = bdir / "backup-damaged.tar.gz"
    bad.write_bytes(b"this is not a tar file")
    bot.handle(T._bot_cb(42, "bu:restore", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "br:backup-damaged.tar.gz", first_name="Deizzen"))
    assert "DAMAGED" in api.last_text(), api.last_text()
    db = DB()
    assert db.conn.execute(
        "SELECT COUNT(*) FROM accounts WHERE username='bkbot1'").fetchone()[0] == 1
    db.close()
    # path tricks are refused
    bot.handle(T._bot_cb(42, "br:../deizzen.db", first_name="Deizzen"))
    assert "DAMAGED" in api.last_text() or "doesn't look right" in api.last_text()
    try:
        bad.unlink()
    except OSError:
        pass
    # an empty backup is refused and never replaces data
    import tempfile
    tmp_empty_dir = tempfile.mkdtemp(prefix="deizzen-empty-")
    empty_db = DB(str(Path(tmp_empty_dir) / "empty.db"))
    empty_snap = sn.create_snapshot(empty_db)
    empty_db.close()
    assert empty_snap["empty"] is True
    ok, detail, _meta = sn.verify_snapshot(empty_snap["path"])
    assert not ok and "empty" in detail.lower(), detail
    try:
        sn.restore_snapshot(empty_snap["path"])
        raise AssertionError("empty backup restore should fail")
    except RuntimeError:
        pass
    db = DB()
    assert db.conn.execute(
        "SELECT COUNT(*) FROM accounts WHERE username='bkbot1'").fetchone()[0] == 1
    db.close()
    _cleanup_backups()
    # non-admin cannot use any backup action
    docs_before = len(api.documents)
    for cb in ("bk", "bu:now", f"br:{snap2['filename']}", "bu:go", "bf:yes", "bf:fresh"):
        bot.handle(T._bot_cb(6201, cb, first_name="Bak"))
        assert "DEIZZEN only" in api.last_text(), (cb, api.last_text())
    assert len(api.documents) == docs_before
    _purge_accounts(["bkbot1"])


def test_backup_auto_tick_and_pinned_found_startup():
    from stack.db import DB
    from stack import snapshot as sn, bot_store as bs, users_sync as usync
    T = TS
    T._bot_clean_slate()
    _clear_backup_settings()
    _cleanup_backups()
    db = DB()
    db.conn.execute("DELETE FROM accounts")
    db.conn.commit()
    # prepare a real snapshot file with data, then wipe the DB
    T._db_ssh_account(db, "bkpinned1", days=15, password="pw-pin")
    T._approve_user(7777, "Pin", "pin")
    snap = sn.create_snapshot(db, now="2026-12-18T03:00:00Z")
    db.conn.execute("DELETE FROM accounts")
    db.conn.execute("DELETE FROM bot_users")
    db.conn.commit()
    db.close()
    src_dir = Path(snap["path"]).parent
    src_file = snap["path"]

    def fake_find(api, admin_id):
        return {"kind": "snapshot", "file_name": snap["filename"], "file_id": "F1",
                "message_id": 5, "caption": ""}

    def fake_download(path_or_api, doc=None, dest_dir=None):
        # called as download_pinned_backup(api, doc, dest)
        dest = Path(dest_dir) / doc["file_name"]
        dest.write_bytes(Path(src_file).read_bytes())
        return str(dest)

    api = T._FakeTelegram()
    bot = T._make_bot(api)
    with patch.object(sn, "find_pinned_backup", side_effect=fake_find), \
         patch.object(sn, "download_pinned_backup", side_effect=fake_download):
        info = bot.startup_backup_check()
        assert info and info["kind"] == "snapshot", info
        assert "BACKUP FOUND" in api.last_text(), api.last_text()
        assert str(api.sent[-1][0]) == "42"
        cbs = []
        for row in api.events[-1][1]["inline_keyboard"]:
            for b in row:
                if "callback_data" in b:
                    cbs.append(b["callback_data"])
        assert "bf:go" in cbs and "bf:fresh" in cbs, cbs
        # confirm, cancel, then start fresh
        bot.handle(T._bot_cb(42, "bf:go", first_name="Deizzen"))
        assert "RESTORE THIS BACKUP?" in api.last_text(), api.last_text()
        bot.handle(T._bot_cb(42, "bf:cancel", first_name="Deizzen"))
        assert "BACKUP FOUND" in api.last_text(), api.last_text()
        bot.handle(T._bot_cb(42, "bf:fresh", first_name="Deizzen"))
        assert "START FRESH" in api.last_text(), api.last_text()
        db = DB()
        assert bot._backup_state(db).get("digest"), "digest saved after fresh start"
        assert db.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
        db.close()
        # fresh choice: the check does not ask again
        assert bot.startup_backup_check() is None
        # clear the fresh mark: now the admin restores
        db = DB()
        bstate = bot._backup_state(db)
        bstate.pop("fresh", None)
        bot._backup_state_save(db, bstate)
        db.close()
        assert bot.startup_backup_check() is not None
        bot.handle(T._bot_cb(42, "bf:go", first_name="Deizzen"))
        patches = _ssh_patches() + [
            patch.object(sn, "run_connection_tests",
                         return_value={"working": True, "domain": "deizzen.test", "checks": []}),
        ]
        for p in patches:
            p.start()
        try:
            bot.handle(T._bot_cb(42, "bf:yes", first_name="Deizzen"))
            txt = api.last_text()
            assert "RESTORE COMPLETE" in txt or "GIVE DAYS BACK" in txt, txt
            if "GIVE DAYS BACK" in txt:
                bot.handle(T._bot_cb(42, "bu:none", first_name="Deizzen"))
                assert "RESTORE COMPLETE" in api.last_text(), api.last_text()
            db = DB()
            assert db.conn.execute(
                "SELECT COUNT(*) FROM accounts WHERE username='bkpinned1'").fetchone()[0] == 1
            assert bs.get_user(db, 7777) is not None
            db.close()
        finally:
            for p in patches:
                p.stop()
    # damaged pinned file: reported, nothing changed
    T._bot_clean_slate()
    _clear_backup_settings()
    db = DB()
    db.conn.execute("DELETE FROM accounts")
    db.conn.commit()
    db.close()

    def fake_download_bad(path_or_api, doc=None, dest_dir=None):
        dest = Path(dest_dir) / doc["file_name"]
        dest.write_bytes(b"damaged pinned file")
        return str(dest)

    def fake_find_bad(api, admin_id):
        return {"kind": "snapshot", "file_name": "backup-20261218-030000-000000.tar.gz",
                "file_id": "F2", "message_id": 5, "caption": ""}

    with patch.object(sn, "find_pinned_backup", side_effect=fake_find_bad), \
         patch.object(sn, "download_pinned_backup", side_effect=fake_download_bad):
        assert bot.startup_backup_check() is None
        assert "PINNED BACKUP IS DAMAGED" in api.last_text(), api.last_text()
    db = DB()
    assert db.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
    db.close()
    # old users-only pinned backup is still restorable
    old_file = src_dir / "bot-users.json"
    old_file.write_text(json.dumps([
        {"tg_id": 8801, "first_name": "Old", "status": "approved"},
        {"tg_id": 8802, "first_name": "Old2", "status": "approved"},
    ]))

    def fake_find_users(api, admin_id):
        return {"kind": "users", "file_name": "bot-users.json", "file_id": "F3",
                "message_id": 5, "caption": ""}

    def fake_download_users(path_or_api, doc=None, dest_dir=None):
        dest = Path(dest_dir) / doc["file_name"]
        dest.write_bytes(old_file.read_bytes())
        return str(dest)

    # make "fresh" not block the check
    db = DB()
    bstate = bot._backup_state(db)
    bstate.pop("fresh", None)
    bot._backup_state_save(db, bstate)
    db.close()
    with patch.object(sn, "find_pinned_backup", side_effect=fake_find_users), \
         patch.object(sn, "download_pinned_backup", side_effect=fake_download_users):
        info = bot.startup_backup_check()
        assert info and info["kind"] == "users", info
        assert "BACKUP FOUND" in api.last_text(), api.last_text()
        bot.handle(T._bot_cb(42, "bf:go", first_name="Deizzen"))
        bot.handle(T._bot_cb(42, "bf:yes", first_name="Deizzen"))
        assert "RESTORE COMPLETE" in api.last_text(), api.last_text()
        db = DB()
        assert bs.get_user(db, 8801) is not None and bs.get_user(db, 8802) is not None
        assert bs.get_user(db, 8801)["status"] == "approved"
        db.close()
    # auto tick: unchanged data = no new backup; changed data = one backup
    _clear_backup_settings()
    _bot_clean = T._bot_clean_slate
    _bot_clean()
    _cleanup_backups()
    db = DB()
    T._db_ssh_account(db, "bkauto1", days=10)
    db.close()
    # first tick records the baseline without uploading (daily time 23:59
    # is not due yet at 01:00 UTC in the test time zone)
    db = DB()
    bs.set_setting(db, "backup_daily_at", "23:59")
    db.close()
    early = datetime(2026, 12, 27, 1, 0, 0, tzinfo=timezone.utc)
    assert bot._tick_auto_backup(now=early) is None
    db = DB()
    bstate = bot._backup_state(db)
    assert bstate.get("digest"), "baseline digest stored"
    bot._backup_state_save(db, bstate)
    db.close()
    docs0 = len(api.documents)
    assert bot._tick_auto_backup(now=early) is None, "no change, no backup"
    assert len(api.documents) == docs0
    db = DB()
    T._db_ssh_account(db, "bkauto2", days=10)
    db.close()
    snap3 = bot._tick_auto_backup(now=early)
    assert snap3 and snap3["filename"].startswith("backup-"), snap3
    assert len(api.documents) == docs0 + 1
    # no duplicate right after
    assert bot._tick_auto_backup(now=early) is None
    assert len(api.documents) == docs0 + 1
    # daily backup at the set time even when data did not change
    db = DB()
    bs.set_setting(db, "backup_daily_at", "03:00")
    db.close()
    later = datetime(2026, 12, 28, 4, 0, 0, tzinfo=timezone.utc)
    snap4 = bot._tick_auto_backup(now=later)
    assert snap4 is not None, "daily backup should run after the set time"
    assert bot._tick_auto_backup(now=later) is None, "daily backup once per day"
    # auto-off blocks everything
    db = DB()
    bs.set_setting(db, "backup_auto", "0")
    T._db_ssh_account(db, "bkauto3", days=10)
    db.close()
    assert bot._tick_auto_backup() is None
    # prune keeps only the newest 7 files
    db = DB()
    bs.set_setting(db, "backup_auto", "1")
    db.close()
    for _i in range(9):
        db = DB()
        s = sn.create_snapshot(db)
        db.close()
    removed = sn.prune_snapshots()
    assert len(removed) >= 1
    import stack.backup_manager as bm
    left = [p.name for p in bm.backups_dir().glob("backup-*.tar.gz")]
    assert len(left) <= 7, left
    _cleanup_backups()
    try:
        old_file.unlink()
    except OSError:
        pass
    _purge_accounts(["bkpinned1", "bkauto1", "bkauto2", "bkauto3"])
    from stack import state as st
    _state_set(SERVER_MESSAGE="", VPS_EXPIRY="")
