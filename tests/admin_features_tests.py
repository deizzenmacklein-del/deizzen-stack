"""Tests for the admin features: auto backup, VPS expiry, alerts, sales,
torrent blocking, referrals and maintenance notices.

Registered by tests/test_suite.py, which passes itself in so that the
shared helpers (_FakeTelegram, _make_bot, ...) and the same test DB are
used. Run the whole suite with: python3 tests/test_suite.py
"""
import io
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
        ("backup_single_file_and_in_place_pin_update",
         test_backup_single_file_and_in_place_pin_update),
        ("backup_restore_skips_bot_env_and_keeps_admin_owner",
         test_backup_restore_skips_bot_env_and_keeps_admin_owner),
        ("vps_expiry_screen_dates_admin_only",
         test_vps_expiry_screen_dates_admin_only),
        ("vps_expiry_reminders_snooze_nodate_grant_warning",
         test_vps_expiry_reminders_snooze_nodate_grant_warning),
        ("server_alerts_dedupe_reminder_recovery_sources",
         test_server_alerts_dedupe_reminder_recovery_sources),
        ("server_alerts_restart_admin_only_screens",
         test_server_alerts_restart_admin_only_screens),
        ("sales_dashboard_totals_history_csv_expiring",
         test_sales_dashboard_totals_history_csv_expiring),
        ("torrent_blocking_xray_ssh_suspend_warn_clear",
         test_torrent_blocking_xray_ssh_suspend_warn_clear),
        ("referrals_capture_first_payment_reward_admin",
         test_referrals_capture_first_payment_reward_admin),
        ("maintenance_notice_send_schedule_cancel_backonline",
         test_maintenance_notice_send_schedule_cancel_backonline),
        ("maintenance_control_notify_schedule_history",
         test_maintenance_control_notify_schedule_history),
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
    bs.upsert_user(db, 42, "Deizzen", "")
    bs.set_user_status(db, 42, "new")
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
            assert bs.get_user(db, 42)["status"] == "approved"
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
        {"tg_id": 42, "first_name": "Deizzen", "status": "new"},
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
        assert bs.get_user(db, 42)["status"] == "approved"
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


def test_backup_single_file_and_in_place_pin_update():
    from stack.db import DB
    from stack import snapshot as sn, backup_manager as bm
    T = TS

    class PinAPI(T._FakeTelegram):
        def __init__(self):
            super().__init__()
            self.pin = None
            self.edits = []
            self.calls = []
            self.pending = None

        def _call(self, method, payload=None, timeout=20):
            self.calls.append(method)
            if method == "getChat":
                result = {"id": 42}
                if self.pin:
                    result["pinned_message"] = {
                        "message_id": self.pin[0],
                        "document": {"file_id": "F1", "file_name": self.pin[1]},
                    }
                return {"ok": True, "result": result}
            if method == "pinChatMessage":
                mid = int(payload["message_id"])
                if self.pin is None:
                    self.pin = (mid, self.pending[0], self.pending[1])
                elif self.pin[0] == mid:
                    self.pin = (mid, self.pending[0], self.pending[1])
                return {"ok": True, "result": True}
            if method == "deleteMessage":
                return {"ok": True, "result": True}
            return {"ok": True, "result": True}

        def send_document(self, chat_id, filename, data_bytes, caption=None):
            self.documents.append((chat_id, filename, len(data_bytes or b""), caption))
            mid = 700 + len(self.documents)
            self.pending = (filename, data_bytes)
            return {"ok": True, "result": {"message_id": mid,
                                           "document": {"file_name": filename}}}

        def edit_document_message(self, chat_id, message_id, filename, data_bytes, caption=None):
            self.edits.append((int(message_id), filename, len(data_bytes or b"")))
            self.pin = (int(message_id), filename, data_bytes)
            self.pending = (filename, data_bytes)
            return {"ok": True, "result": {"message_id": int(message_id),
                                           "document": {"file_name": filename}}}

    T._bot_clean_slate()
    _clear_backup_settings()
    _cleanup_backups()
    api = PinAPI()
    bot = T._make_bot(api)
    try:
        db = DB()
        T._db_ssh_account(db, "bksingle1", days=10, password="pw-single")
        db.close()
        # Manual backup creates one fixed file and pins it.
        bot.handle(T._bot_cb(42, "bu:now", first_name="Deizzen"))
        assert "Backup sent" in api.last_text(), api.last_text()
        files = [p.name for p in bm.backups_dir().glob("backup-*.tar.gz")]
        assert files == [sn.SINGLE_FILE], files
        assert len(api.documents) == 1 and api.documents[0][1] == sn.SINGLE_FILE
        assert api.pin and api.pin[0] == 701 and api.pin[1] == sn.SINGLE_FILE
        db = DB()
        st = bot._backup_state(db)
        assert st.get("pin_msg") == 701 and st.get("last_at"), st
        db.close()
        # Next backup overwrites the same file and edits the same pinned
        # message; it must not send or pin a new file.
        db = DB()
        T._db_ssh_account(db, "bksingle2", days=10, password="pw-single2")
        db.close()
        snap2 = bot._tick_auto_backup()
        assert snap2 and snap2["filename"] == sn.SINGLE_FILE, snap2
        assert len(api.documents) == 1, "second backup sent a new file"
        assert api.edits and api.edits[-1][0] == 701 and api.edits[-1][1] == sn.SINGLE_FILE, api.edits
        files = [p.name for p in bm.backups_dir().glob("backup-*.tar.gz")]
        assert files == [sn.SINGLE_FILE], files
        ok, detail, meta = sn.verify_snapshot(bm.backups_dir() / sn.SINGLE_FILE)
        assert ok and meta.get("notes") == "automatic backup", detail
        assert meta.get("counts", {}).get("ssh") == 2, meta.get("counts")
        assert api.pin[0] == 701 and api.pin[1] == sn.SINGLE_FILE
        # After a backup, a bot restart must not show BACKUP FOUND again,
        # even when the server has no accounts yet (admin only).
        db = DB()
        db.conn.execute("DELETE FROM accounts")
        db.conn.commit()
        db.close()
        sent_before = len(api.sent)
        assert bot.startup_backup_check() is None
        assert len(api.sent) == sent_before, "restart showed a backup prompt"
    finally:
        _cleanup_backups()
        _clear_backup_settings()
        _purge_accounts(["bksingle1", "bksingle2"])
        T._bot_clean_slate()


def test_backup_restore_skips_bot_env_and_keeps_admin_owner():
    from stack.db import DB
    from stack import backup_manager as bm, bot_store as bs
    T = TS
    T._bot_clean_slate()
    _clear_backup_settings()
    _cleanup_backups()
    # A legacy backup may still contain bot.env with an old ADMIN_ID.
    # Restoring it must never overwrite bot.env or any secret file.
    bdir = bm.backups_dir()
    path = bdir / "backup-legacy-env-test.tar.gz"
    copied = []
    try:
        with tarfile.open(path, "w:gz") as tf:
            manifest = json.dumps({"version": "1", "kind": "backup"}).encode()
            mi = tarfile.TarInfo("manifest.json")
            mi.size = len(manifest)
            tf.addfile(mi, io.BytesIO(manifest))
            files = {
                "etc/deizzen-stack/bot.env": b"BOT_TOKEN=old-token\nADMIN_ID=999999\n",
                "etc/deizzen-stack/secret.conf": b"BOT_TOKEN=another-old-secret\n",
                "etc/deizzen-stack/notes.txt": b"keep me\n",
            }
            for name, data in files.items():
                ti = tarfile.TarInfo(name)
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))

        def fake_copy(src, dst, *args, **kwargs):
            copied.append(str(dst))
            return dst

        real_mkdir = Path.mkdir

        def fake_mkdir(self, *args, **kwargs):
            if str(self).startswith(("/etc/", "/usr/", "/var/")):
                return None
            return real_mkdir(self, *args, **kwargs)

        with patch.object(bm, "create_backup", return_value={"filename": "safety.tar.gz"}), \
             patch.object(bm.shutil, "copy2", side_effect=fake_copy), \
             patch.object(Path, "mkdir", fake_mkdir):
            res = bm.restore_backup(path.name, restart_services=False)
        assert not any(str(d).endswith("bot.env") for d in copied), copied
        assert not any(str(d).endswith("secret.conf") for d in copied), copied
        assert any(str(d).endswith("notes.txt") for d in copied), copied
        assert res["failed_files"] == [], res
    finally:
        path.unlink(missing_ok=True)
        _cleanup_backups()
    # The admin row is approved as soon as ADMIN_ID is seen, and How It
    # Works never tells the owner or approved users to request access.
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    bot.handle(T._bot_update(42, "/start", first_name="Deizzen"))
    db = DB()
    try:
        assert bs.get_user(db, 42)["status"] == "approved"
    finally:
        db.close()
    bot.handle(T._bot_cb(42, "h", first_name="Deizzen"))
    assert "Request Access" not in api.last_text(), api.last_text()
    assert "You are the owner" in api.last_text(), api.last_text()
    cbs = T._last_callbacks(api)
    assert "ra" not in cbs and "up" in cbs and "ap" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "owner how")
    # Even an old Request Access button from an earlier message sends the
    # owner straight to the owner menu.
    bot.handle(T._bot_cb(42, "ra", first_name="Deizzen"))
    cbs = T._last_callbacks(api)
    assert "ap" in cbs and "ra" not in cbs, cbs
    T._approve_user(8803, "Ama")
    api2 = T._FakeTelegram()
    bot2 = T._make_bot(api2)
    bot2.handle(T._bot_cb(8803, "h", first_name="Ama"))
    assert "Request Access" not in api2.last_text(), api2.last_text()
    assert "ra" not in T._last_callbacks(api2), api2.texts()
    T._assert_button_rules(api2.markups()[-1], "approved how")
    api3 = T._FakeTelegram()
    bot3 = T._make_bot(api3)
    bot3.handle(T._bot_cb(8804, "h", first_name="New"))
    assert "Request Access" in api3.last_text(), api3.last_text()
    assert "ra" in T._last_callbacks(api3), api3.texts()
    T._bot_clean_slate()


# ------------------------------------------------------------------ feature 2

def _clear_vps_state():
    from stack.db import DB
    from stack import vps_expiry as vx
    db = DB()
    try:
        db.conn.execute("DELETE FROM bot_settings WHERE key LIKE 'vps_%'")
        db.conn.commit()
    finally:
        db.close()
    vx.clear_expiry()


def _cb_list(markup):
    out = []
    for row in (markup or {}).get("inline_keyboard", []):
        for b in row:
            if "callback_data" in b:
                out.append(b["callback_data"])
    return out


def test_vps_expiry_screen_dates_admin_only():
    from stack.db import DB
    from stack import vps_expiry as vx
    T = TS
    T._bot_clean_slate()
    _clear_vps_state()
    today = vx.today_local("UTC")
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    # admin panel has the VPS Expiry button
    bot.handle(T._bot_cb(42, "ap", first_name="Deizzen"))
    assert "vx" in _cb_list(api.markups()[-1]), _cb_list(api.markups()[-1])
    T._assert_button_rules(api.markups()[-1], "admin panel")
    bot.handle(T._bot_cb(42, "vx", first_name="Deizzen"))
    txt = api.last_text()
    assert "VPS EXPIRY" in txt and "Not set" in txt and "Reminders: ON" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert "vx:date" in cbs and "vx:add" in cbs and "ap" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "vps screen")
    # Set Date: prompt, invalid, past, valid -> confirm -> change -> save
    bot.handle(T._bot_cb(42, "vx:date", first_name="Deizzen"))
    assert "DD/MM/YYYY" in api.last_text(), api.last_text()
    bot.handle(T._bot_update(42, "31/02/2027", first_name="Deizzen"))
    assert "not valid" in api.last_text(), api.last_text()
    bot.handle(T._bot_update(42, "01/01/2020", first_name="Deizzen"))
    assert "in the past" in api.last_text(), api.last_text()
    target = today + timedelta(days=30)
    typed = target.strftime("%d/%m/%Y")
    bot.handle(T._bot_update(42, typed, first_name="Deizzen"))
    txt = api.last_text()
    assert "SAVE THIS DATE?" in txt and "30 days left" in txt, txt
    assert vx.format_long(target.isoformat()) in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert "vx:save" in cbs and "vx:change" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "vps confirm")
    # nothing saved before Save
    assert vx.get_expiry() == ""
    bot.handle(T._bot_cb(42, "vx:change", first_name="Deizzen"))
    assert "DD/MM/YYYY" in api.last_text()
    bot.handle(T._bot_update(42, typed, first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "vx:save", first_name="Deizzen"))
    txt = api.last_text()
    assert "Saved" in txt and "VPS EXPIRY" in txt, txt
    assert "30 days left" in txt, txt
    assert vx.format_short(target.isoformat()) in txt
    assert vx.get_expiry() == target.isoformat(), vx.get_expiry()
    # Add 1 Month moves the saved date one month ahead
    bot.handle(T._bot_cb(42, "vx:add", first_name="Deizzen"))
    want = vx.add_one_month(target).isoformat()
    assert vx.get_expiry() == want, (vx.get_expiry(), want)
    assert "1 month added" in api.last_text() and vx.format_short(want) in api.last_text()
    # non-admin cannot open or change anything
    saved_before = vx.get_expiry()
    for cb in ("ap", "vx", "vx:date", "vx:add", "vx:save", "vx:renew", "vx:later"):
        api2 = T._FakeTelegram()
        bot2 = T._make_bot(api2)
        bot2.handle(T._bot_cb(7001, cb, first_name="Eve"))
        assert "DEIZZEN only" in api2.last_text(), (cb, api2.last_text())
    assert vx.get_expiry() == saved_before
    # non-admin typing a date in the admin's flow does not save
    bot.handle(T._bot_cb(42, "vx:date", first_name="Deizzen"))
    bot.handle(T._bot_update(7001, (today + timedelta(days=50)).strftime("%d/%m/%Y"),
                             first_name="Eve"))
    assert "DEIZZEN only" in api.last_text() or "Welcome" in api.last_text(), api.last_text()
    assert vx.get_expiry() == saved_before
    bot.handle(T._bot_cb(42, "vx", first_name="Deizzen"))
    _clear_vps_state()


def test_vps_expiry_reminders_snooze_nodate_grant_warning():
    from stack.db import DB
    from stack import vps_expiry as vx, bot_store as bs, paid_flow as pf
    T = TS
    T._bot_clean_slate()
    _clear_vps_state()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    today = vx.today_local("UTC")
    fixed = datetime.combine(today, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=10)
    # 7, 3, 1, 0 day reminders, once each, at the admin's time zone (UTC here)
    iso7 = (today + timedelta(days=7)).isoformat()
    assert vx.set_expiry(iso7) == iso7
    # a last backup + paid user show up in the reminder
    db = DB()
    bot._backup_state_save(db, {"last_at": fixed.strftime("%Y-%m-%dT%H:%M:%SZ")})
    now_iso = fixed.strftime("%Y-%m-%dT%H:%M:%SZ")
    exp_iso = (fixed + timedelta(days=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.conn.execute(
        "INSERT INTO bot_paid_subs (tg_id, status, plan_key, plan_label, days, amount, "
        "access, created_at, updated_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (7701, "active", "fl31", "1 Month", 30, 450, "ssh", now_iso, now_iso, exp_iso))
    db.conn.commit()
    db.close()
    due = bot._tick_vps_expiry(now=fixed)
    assert due and due["days"] == 7, due
    sent_chat, sent_txt, sent_markup = api.sent[-1]
    assert str(sent_chat) == "42"
    assert "VPS EXPIRES IN 7 DAYS" in sent_txt, sent_txt
    assert vx.format_long(iso7) in sent_txt, sent_txt
    assert "Last backup: today" in sent_txt and "✅" in sent_txt, sent_txt
    assert "1 paid user depends on this server." in sent_txt, sent_txt
    assert _cb_list(sent_markup) == ["vx:renew", "vx:later"], sent_markup
    T._assert_button_rules(sent_markup, "vps reminder")
    assert bot._tick_vps_expiry(now=fixed) is None, "no duplicate 7-day notice"
    assert bot._tick_vps_expiry(now=fixed + timedelta(hours=5)) is None
    due3 = bot._tick_vps_expiry(now=fixed + timedelta(days=4))
    assert due3 and due3["days"] == 3, due3
    assert "VPS EXPIRES IN 3 DAYS" in api.last_text(), api.last_text()
    assert bot._tick_vps_expiry(now=fixed + timedelta(days=4)) is None
    due1 = bot._tick_vps_expiry(now=fixed + timedelta(days=6))
    assert due1 and due1["days"] == 1, due1
    assert "VPS EXPIRES IN 1 DAY" in api.last_text()
    bot._tick_vps_expiry(now=fixed + timedelta(days=6))
    assert "VPS EXPIRES IN 1 DAY" in api.last_text()
    due0 = bot._tick_vps_expiry(now=fixed + timedelta(days=7, hours=1))
    assert due0 and due0["days"] == 0, due0
    assert "VPS EXPIRES TODAY" in api.last_text(), api.last_text()
    assert bot._tick_vps_expiry(now=fixed + timedelta(days=7, hours=1)) is None
    assert bot._tick_vps_expiry(now=fixed + timedelta(days=8)) is None, "no notice after expiry day"
    # once per day: a restart does not repeat any of the notices
    sent_count = len(api.sent)
    bot2 = T._make_bot(T._FakeTelegram())
    assert bot2._tick_vps_expiry(now=fixed + timedelta(days=7, hours=1)) is None
    assert len(api.sent) == sent_count
    # Remind Later snoozes 6 hours, then the same reminder comes back once
    iso3 = (today + timedelta(days=3)).isoformat()
    vx.set_expiry(iso3)
    db = DB()
    due = bot._tick_vps_expiry(now=fixed + timedelta(days=30))
    assert due is None
    db.close()
    # fresh date T+3 with a fresh "now" at 10:00 on that day? expiry is 3 days from today,
    # so days_left is 3 at fixed and 2 at fixed+1d.
    bot.handle(T._bot_cb(42, "vx:later", first_name="Deizzen"))
    assert "SNOOZED" in api.last_text(), api.last_text()
    db = DB()
    assert bs.get_setting(db, "vps_snooze", ""), "snooze stored"
    db.close()
    # reset snooze relative to fixed clock to test expiry of snooze
    db = DB()
    vx.snooze(db, hours=6, now=fixed)
    db.close()
    assert bot._tick_vps_expiry(now=fixed + timedelta(hours=1)) is None, "snoozed"
    due = bot._tick_vps_expiry(now=fixed + timedelta(hours=7))
    assert due and due["days"] == 3, due
    assert "VPS EXPIRES IN 3 DAYS" in api.last_text()
    assert bot._tick_vps_expiry(now=fixed + timedelta(hours=7)) is None
    # I've Renewed asks for the new date, saves it, old date keys are left behind
    bot.handle(T._bot_cb(42, "vx:renew", first_name="Deizzen"))
    assert "DD/MM/YYYY" in api.last_text(), api.last_text()
    new_date = today + timedelta(days=40)
    bot.handle(T._bot_update(42, new_date.strftime("%d/%m/%Y"), first_name="Deizzen"))
    assert "SAVE THIS DATE?" in api.last_text(), api.last_text()
    bot.handle(T._bot_cb(42, "vx:save", first_name="Deizzen"))
    assert vx.get_expiry() == new_date.isoformat()
    assert "VPS EXPIRY" in api.last_text() and "Saved" in api.last_text()
    db = DB()
    kinds = [str(r[0]) for r in db.conn.execute("SELECT action FROM operations")]
    db.close()
    assert any("vps_renewed" in k for k in kinds), kinds
    # no date set (for example after a restore): ask once a day
    _clear_vps_state()
    T._approve_user(7201, "Nora", "nora")
    res = bot._tick_vps_expiry(now=fixed)
    assert res and res.get("no_date"), res
    assert "VPS EXPIRY DATE NOT SET" in api.last_text(), api.last_text()
    assert "vx:date" in _cb_list(api.markups()[-1])
    assert bot._tick_vps_expiry(now=fixed + timedelta(hours=2)) is None, "once a day"
    res2 = bot._tick_vps_expiry(now=fixed + timedelta(days=1))
    assert res2 and res2.get("no_date"), res2
    # grant warning when the plan runs past the VPS expiry date
    vx.set_expiry((today + timedelta(days=10)).isoformat())
    T._approve_user(9401, "Gwen", "gwen")
    _clear_backup_settings()
    db = DB()
    db.conn.execute("DELETE FROM bot_paid_orders")
    db.conn.commit()
    order, created, err = pf.submit_order(db, 9401, "fl31", "full", "vless",
                                          "ZZ9GRANT01 Ksh 450")
    assert order and created, (order, created, err)
    oid = order["id"]
    db.close()
    # before confirmation the warning is not there; the admin's confirm shows it
    bot.handle(T._bot_cb(42, f"pr:c:{oid}", first_name="Deizzen"))
    txt = api.last_text()
    assert "Confirmed" in txt and "VPS expires" in txt and "past it" in txt, txt
    # warning helper itself: no warning when the plan ends before the VPS date
    vx.set_expiry((today + timedelta(days=90)).isoformat())
    db = DB()
    assert vx.grant_warning(db, "", "UTC", days_pending=31) == ""
    vx.set_expiry((today + timedelta(days=5)).isoformat())
    assert vx.grant_warning(db, "", "UTC", days_pending=31).startswith("⚠️ VPS expires")
    db.close()
    _clear_vps_state()
    T._bot_clean_slate()


# ------------------------------------------------------------------ feature 3

def _health_ok():
    return [("OpenSSH", True, "active"), ("Xray", True, "active"),
            ("Nginx", True, "active"), ("SSH-HTTP", True, "active"),
            ("Expiry timer", True, "active"), ("BW timer", True, "active"),
            ("SSH usage", True, "active"), ("Cert>7d", True, "ok")]


def _health_with(label, ok=True, detail=None):
    rows = []
    for name, was_ok, was_detail in _health_ok():
        if name == label or name.startswith(str(label)):
            rows.append((label, ok, detail if detail is not None else ("active" if ok else "failed")))
        else:
            rows.append((name, was_ok, was_detail))
    return rows


def _clear_alert_state():
    from stack.db import DB
    db = DB()
    try:
        db.conn.execute("DELETE FROM bot_settings WHERE key LIKE 'server_alert%'")
        db.conn.execute("DELETE FROM bot_alert_history")
        db.conn.commit()
    finally:
        db.close()


def test_server_alerts_dedupe_reminder_recovery_sources():
    import stack.health as health
    from stack.db import DB
    from stack import server_alerts as sa
    T = TS
    T._bot_clean_slate()
    _clear_alert_state()
    _clear_backup_settings()
    today = datetime.now(timezone.utc).date()
    fixed = datetime.combine(today, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=10)
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    # Xray down -> one alert with Restart + Server Status buttons
    with patch.object(health, "checks", return_value=_health_with("Xray", False, "failed")),          patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed)
        chat, txt, markup = api.sent[-1]
        assert str(chat) == "42"
        assert "SERVER ALERT" in txt and "❌ Xray has stopped" in txt, txt
        assert "🕒 10:00" in txt, txt
        assert _cb_list(markup) == ["sa:restart:svc:Xray", "sv"], markup
        T._assert_button_rules(markup, "server alert")
        n = len(api.sent)
        bot._tick_service_alerts(now=fixed)
        bot._tick_service_alerts(now=fixed + timedelta(minutes=30))
        assert len(api.sent) == n, "one alert per problem, no repeat before an hour"
        # hourly reminder
        bot._tick_service_alerts(now=fixed + timedelta(hours=1))
        assert len(api.sent) == n + 1
        txt = api.last_text()
        assert "SERVER ALERT" in txt and "Still down after 1 hour" in txt, txt
        bot._tick_service_alerts(now=fixed + timedelta(hours=1, minutes=30))
        assert len(api.sent) == n + 1
        bot._tick_service_alerts(now=fixed + timedelta(hours=2))
        assert "Still down after 2 hours" in api.last_text(), api.last_text()
        # recovered
        with patch.object(health, "checks", return_value=_health_ok()), \
             patch.object(sa, "disk_percent", return_value=40.0):
            bot._tick_service_alerts(now=fixed + timedelta(hours=2, minutes=10))
            txt = api.last_text()
            assert "RECOVERED" in txt and "Xray is back online" in txt, txt
            count = len(api.sent)
            bot._tick_service_alerts(now=fixed + timedelta(hours=3))
            assert len(api.sent) == count
        db = DB()
        events = [r["event"] for r in sa.history(db, 10)]
        db.close()
        assert {"down", "reminder", "recovered"}.issubset(set(events)), events
    # settings: per-alert toggles
    bot.handle(T._bot_cb(42, "sa:menu", first_name="Deizzen"))
    assert "All OK" in api.last_text() and "SERVER ALERTS" in api.last_text()
    bot.handle(T._bot_cb(42, "sa:set", first_name="Deizzen"))
    txt = api.last_text()
    assert "ALERT SETTINGS" in txt and "Disk alert level: 85%" in txt, txt
    assert "dead VPS cannot send alerts" in txt, txt
    T._assert_button_rules(api.markups()[-1], "alert settings")
    bot.handle(T._bot_cb(42, "sa:t:xray", first_name="Deizzen"))
    btn_texts = [b["text"] for row in api.markups()[-1]["inline_keyboard"] for b in row]
    assert "🔕 Xray: OFF" in btn_texts, btn_texts
    db = DB()
    assert sa.get_settings(db)["toggles"]["xray"] is False
    db.close()
    with patch.object(health, "checks", return_value=_health_with("Xray", False, "failed")), \
         patch.object(sa, "disk_percent", return_value=40.0):
        n = len(api.sent)
        bot._tick_service_alerts(now=fixed + timedelta(hours=4))
        assert len(api.sent) == n, "toggle off suppresses the alert"
    bot.handle(T._bot_cb(42, "sa:t:xray", first_name="Deizzen"))
    # disk level change with validation
    bot.handle(T._bot_cb(42, "sa:disk", first_name="Deizzen"))
    assert "50 to 99" in api.last_text(), api.last_text()
    bot.handle(T._bot_update(42, "20", first_name="Deizzen"))
    assert "50 to 99" in api.last_text(), api.last_text()
    bot.handle(T._bot_update(42, "92", first_name="Deizzen"))
    assert "Disk alert level saved: 92%" in api.last_text(), api.last_text()
    db = DB()
    assert sa.get_settings(db)["disk_pct"] == 92
    db.close()
    with patch.object(health, "checks", return_value=_health_ok()), \
         patch.object(sa, "disk_percent", return_value=90.0):
        n = len(api.sent)
        bot._tick_service_alerts(now=fixed + timedelta(hours=5))
        assert len(api.sent) == n, "90% is under the 92% limit"
    with patch.object(health, "checks", return_value=_health_ok()), \
         patch.object(sa, "disk_percent", return_value=93.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=5))
        txt = api.last_text()
        assert "Disk is 93% full (limit 92%)" in txt, txt
        T._assert_button_rules(api.markups()[-1], "disk alert (no restart button)")
        assert _cb_list(api.markups()[-1]) == ["sv"], api.markups()[-1]
    with patch.object(health, "checks", return_value=_health_ok()), \
         patch.object(sa, "disk_percent", return_value=50.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=5, minutes=5))
        assert "Disk is back online" in api.last_text(), api.last_text()
    # certificate under 7 days / missing / no domain
    with patch.object(health, "checks",
                      return_value=_health_with("Cert>7d", False, "expiring")), \
         patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=6))
        assert "Certificate has under 7 days left" in api.last_text(), api.last_text()
    with patch.object(health, "checks", return_value=_health_ok()), \
         patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=6, minutes=5))
        assert "Certificate is back online" in api.last_text(), api.last_text()
    with patch.object(health, "checks",
                      return_value=_health_with("Cert", False, "missing")), \
         patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=7))
        assert "TLS certificate is missing" in api.last_text(), api.last_text()
    with patch.object(health, "checks", return_value=_health_ok()), \
         patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=7, minutes=5))
    with patch.object(health, "checks",
                      return_value=_health_with("Cert", True, "no domain")), \
         patch.object(sa, "disk_percent", return_value=40.0):
        n = len(api.sent)
        bot._tick_service_alerts(now=fixed + timedelta(hours=8))
        assert len(api.sent) == n, "no cert alert when no domain is set"
    # backup failure alert and recovery
    db = DB()
    bot._backup_state_save(db, {"last_at": "2026-12-27T03:00:00Z",
                                "last_error": "2026-12-28T03:00:00Z"})
    db.close()
    with patch.object(health, "checks", return_value=_health_ok()), \
         patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=9))
        assert "❌ Automatic backup failed" in api.last_text(), api.last_text()
        db = DB()
        bot._backup_state_save(db, {"last_at": "2026-12-28T09:00:00Z"})
        db.close()
        bot._tick_service_alerts(now=fixed + timedelta(hours=9, minutes=5))
        assert "Backup is back online" in api.last_text(), api.last_text()
    # helper service (SSH-HTTP) alert and its restart unit
    with patch.object(health, "checks", return_value=_health_with("SSH-HTTP", False, "failed")), \
         patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=10))
        txt = api.last_text()
        assert "❌ SSH-HTTP has stopped" in txt, txt
        assert "sa:restart:svc:SSH-HTTP" in _cb_list(api.markups()[-1])
        assert sa.restart_unit("svc:SSH-HTTP") == "deizzen-ssh-http"
    # Mute 1 Hour: no alert while muted, catch-up after mute ends, recovered silent
    bot.handle(T._bot_cb(42, "sa:menu", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "sa:mute", first_name="Deizzen"))
    assert "Muted for 1 hour" in api.last_text(), api.last_text()
    with patch.object(health, "checks", return_value=_health_ok()), \
         patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=10, minutes=1))
        assert "SSH-HTTP is back online" in api.last_text(), "recovered during mute (mute expired?)"
    # set a fresh mute relative to fixed clock for deterministic mute checks
    db = DB()
    sa.mute(db, 1, now=fixed)
    db.close()
    with patch.object(health, "checks", return_value=_health_with("Nginx", False, "failed")), \
         patch.object(sa, "disk_percent", return_value=40.0):
        n = len(api.sent)
        bot._tick_service_alerts(now=fixed + timedelta(minutes=30))
        assert len(api.sent) == n, "muted: no alert"
        db = DB()
        assert "svc:Nginx" in sa.get_state(db), "problem recorded while muted"
        db.close()
        bot._tick_service_alerts(now=fixed + timedelta(hours=2))
        assert len(api.sent) == n + 1, "catch-up alert after mute ends"
        assert "❌ Nginx has stopped" in api.last_text(), api.last_text()
    with patch.object(health, "checks", return_value=_health_ok()), \
         patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=2, minutes=5))
        assert "Nginx is back online" in api.last_text(), api.last_text()
    # history screen
    bot.handle(T._bot_cb(42, "sa:hist", first_name="Deizzen"))
    assert "ALERT HISTORY" in api.last_text() and "Nginx" in api.last_text(), api.last_text()
    bot.handle(T._bot_cb(42, "alrt", first_name="Deizzen"))
    cbs = _cb_list(api.markups()[-1])
    assert "sa:menu" in cbs and "sv" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "alerts hub")
    with patch.object(health, "checks", return_value=_health_ok()), \
         patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=11))
    _clear_alert_state()
    _clear_backup_settings()
    T._bot_clean_slate()


def test_server_alerts_restart_admin_only_screens():
    import stack.health as health
    from stack.db import DB
    from stack import server_alerts as sa
    T = TS
    T._bot_clean_slate()
    _clear_alert_state()
    _clear_backup_settings()
    today = datetime.now(timezone.utc).date()
    fixed = datetime.combine(today, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=14)
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    bot.handle(T._bot_cb(42, "sa:menu", first_name="Deizzen"))
    assert "SERVER ALERTS" in api.last_text() and "All OK" in api.last_text()
    T._assert_button_rules(api.markups()[-1], "server alerts menu")
    # create an open Xray alert so the menu shows it with a Restart button
    with patch.object(health, "checks", return_value=_health_with("Xray", False, "failed")), \
         patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed)
    bot.handle(T._bot_cb(42, "sa:menu", first_name="Deizzen"))
    txt = api.last_text()
    assert "1 problem open" in txt and "Xray" in txt, txt
    assert "sa:restart:svc:Xray" in _cb_list(api.markups()[-1]), _cb_list(api.markups()[-1])
    # non-admin is refused on every alert action and nothing changes
    for cb in ("sa", "sa:menu", "sa:set", "sa:t:xray", "sa:disk", "sa:mute", "sa:hist",
               "sa:restart:svc:Xray", "sa:restart:svc:Xray:yes"):
        api2 = T._FakeTelegram()
        bot2 = T._make_bot(api2)
        bot2.handle(T._bot_cb(7002, cb, first_name="Eve"))
        assert "DEIZZEN only" in api2.last_text(), (cb, api2.last_text())
    db = DB()
    assert sa.get_settings(db)["toggles"]["xray"] is True
    assert sa.get_settings(db)["disk_pct"] == 85
    assert "svc:Xray" in sa.get_state(db)
    db.close()
    # restart asks for confirmation; Cancel returns to the menu
    bot.handle(T._bot_cb(42, "sa:restart:svc:Xray", first_name="Deizzen"))
    txt = api.last_text()
    assert "RESTART XRAY?" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert cbs == ["sa:restart:svc:Xray:yes", "sa:menu"], cbs
    T._assert_button_rules(api.markups()[-1], "restart confirm")
    with patch.object(sa, "restart_service") as m_restart:
        bot.handle(T._bot_cb(42, "sa:menu", first_name="Deizzen"))
        assert not m_restart.called, "Cancel must not restart"
    # confirm: success
    with patch.object(sa, "restart_service", return_value=(0, "ok", "")) as m_restart:
        bot.handle(T._bot_cb(42, "sa:restart:svc:Xray:yes", first_name="Deizzen"))
        m_restart.assert_called_once_with("xray")
        txt = api.last_text()
        assert "RESTARTED" in txt and "Xray was restarted" in txt, txt
    # confirm: failure is reported
    with patch.object(sa, "restart_service", return_value=(1, "", "unit failed")) as m_restart:
        bot.handle(T._bot_cb(42, "sa:restart:svc:SSH-HTTP:yes", first_name="Deizzen"))
        m_restart.assert_called_once_with("deizzen-ssh-http")
        txt = api.last_text()
        assert "RESTART FAILED" in txt and "unit failed" in txt, txt
    # non-restartable alerts just open the menu the menu button
    with patch.object(sa, "restart_service") as m_restart:
        bot.handle(T._bot_cb(42, "sa:restart:disk:yes", first_name="Deizzen"))
        assert not m_restart.called
        assert "SERVER ALERTS" in api.last_text()
    # history screen lists the events
    bot.handle(T._bot_cb(42, "sa:hist", first_name="Deizzen"))
    assert "ALERT HISTORY" in api.last_text() and "Xray" in api.last_text(), api.last_text()
    # recovery clears the state; screen shows all clear again
    with patch.object(health, "checks", return_value=_health_ok()), \
         patch.object(sa, "disk_percent", return_value=40.0):
        bot._tick_service_alerts(now=fixed + timedelta(hours=1))
    assert "RECOVERED" in api.last_text(), api.last_text()
    bot.handle(T._bot_cb(42, "sa:menu", first_name="Deizzen"))
    assert "All OK" in api.last_text(), api.last_text()
    _clear_alert_state()
    _clear_backup_settings()
    T._bot_clean_slate()


# ------------------------------------------------------------------ feature 4

def _insert_order(db, tg_id, amount, when, plan="1 Month", days=31, status="granted",
                  code="CODE00001"):
    ts = when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.conn.execute(
        "INSERT INTO bot_paid_orders (tg_id, plan_key, plan_label, days, amount, access, "
        "xray_proto, message, code_norm, status, created_at, decided_at, granted_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tg_id, "fl31", plan, days, amount, "ssh", "", f"{code} Ksh{amount}", code, status,
         ts, ts, ts if status == "granted" else None))
    db.conn.commit()


def _insert_sub(db, tg_id, status, expires_at, plan="1 Month", days=30, amount=450):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    exp = expires_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if expires_at else None
    cur = db.conn.execute(
        "INSERT INTO bot_paid_subs (tg_id, status, plan_key, plan_label, days, amount, access, "
        "created_at, updated_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (tg_id, status, "fl31", plan, days, amount, "ssh", ts, ts, exp))
    db.conn.commit()
    return cur.lastrowid


def _btn_texts_of(markup):
    return [b["text"] for row in (markup or {}).get("inline_keyboard", []) for b in row]


def test_sales_dashboard_totals_history_csv_expiring():
    import csv as csv_mod
    import io
    from stack.db import DB
    from stack import sales as sl, bot_store as bs
    T = TS
    T._bot_clean_slate()
    _approve = T._approve_user
    _approve(8101, "John", "john")
    _approve(8102, "Mary", "mary")
    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    prev_month_time = month_start - timedelta(hours=2)
    this_month_far = today_start + timedelta(minutes=1)  # still inside today's bounds
    db = DB()
    _insert_order(db, 8101, 450, this_month_far, code="SALES00001")
    _insert_order(db, 8102, 350, this_month_far, code="SALES00002")
    _insert_order(db, 8101, 450, prev_month_time, code="SALES00003")
    _insert_order(db, 8102, 999, this_month_far, status="pending", code="SALES00004")
    _insert_order(db, 8101, 777, this_month_far, status="rejected", code="SALES00005")
    sub_john = _insert_sub(db, 8101, "active", now + timedelta(days=2))
    _insert_sub(db, 8102, "active", now + timedelta(days=20))
    _insert_sub(db, 8103, "expired", now - timedelta(days=2))
    _insert_sub(db, 8104, "active", now - timedelta(days=1))
    db.close()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    # admin panel has Sales; screen shows today/month/active/expiring
    bot.handle(T._bot_cb(42, "ap", first_name="Deizzen"))
    assert "sl" in _cb_list(api.markups()[-1]), _cb_list(api.markups()[-1])
    bot.handle(T._bot_cb(42, "sl", first_name="Deizzen"))
    txt = api.last_text()
    assert "💰 SALES" in txt and "Today: Ksh 800" in txt and "This month: Ksh 800" in txt, txt
    assert "Active subscribers: 2" in txt and "Expiring in 3 days: 1" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert "sl:h" in cbs and "sl:e" in cbs and "ap" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "sales dashboard")
    # History: approved payments only (pending and rejected excluded)
    bot.handle(T._bot_cb(42, "sl:h", first_name="Deizzen"))
    txt = api.last_text()
    assert "SALES HISTORY" in txt and "John" in txt and "Mary" in txt, txt
    assert "1 Month" in txt and "Ksh 450" in txt and "3 payments" in txt, txt
    assert "Ksh 999" not in txt and "Ksh 777" not in txt, txt
    cbs = _cb_list(api.markups()[-1])
    for want in ("sl:s", "sl:m", "sl:csv", "sl", "m:main"):
        assert want in cbs, (want, cbs)
    T._assert_button_rules(api.markups()[-1], "sales history")
    # Search by name, then by a query with no match
    bot.handle(T._bot_cb(42, "sl:s", first_name="Deizzen"))
    assert "SEARCH SALES" in api.last_text(), api.last_text()
    bot.handle(T._bot_update(42, "mary", first_name="Deizzen"))
    txt = api.last_text()
    assert "SALES SEARCH" in txt and "1 found" in txt and "Mary" in txt, txt
    assert "John" not in txt, txt
    bot.handle(T._bot_cb(42, "sl:s", first_name="Deizzen"))
    bot.handle(T._bot_update(42, "john", first_name="Deizzen"))
    txt = api.last_text()
    assert "2 found" in txt and "John" in txt, txt
    bot.handle(T._bot_cb(42, "sl:s", first_name="Deizzen"))
    bot.handle(T._bot_update(42, "nobody-here", first_name="Deizzen"))
    assert "0 found" in api.last_text() and "No matching" in api.last_text(), api.last_text()
    # By Month: this month and the previous month
    cur_month = now.strftime("%Y-%m")
    prev_month = prev_month_time.strftime("%Y-%m")
    bot.handle(T._bot_cb(42, "sl:m", first_name="Deizzen"))
    txt = api.last_text()
    assert "SALES BY MONTH" in txt and "Ksh 800" in txt and "Ksh 450" in txt, txt
    assert f"sl:mo:{cur_month}" in _cb_list(api.markups()[-1])
    assert f"sl:mo:{prev_month}" in _cb_list(api.markups()[-1])
    T._assert_button_rules(api.markups()[-1], "sales months")
    bot.handle(T._bot_cb(42, f"sl:mo:{prev_month}", first_name="Deizzen"))
    txt = api.last_text()
    assert "Total: Ksh 450" in txt and "1 payments" in txt and "John" in txt, txt
    assert f"sl:csv:{prev_month}" in _cb_list(api.markups()[-1])
    T._assert_button_rules(api.markups()[-1], "sales month")
    # Export CSV (all) goes only to the admin and holds approved payments only
    bot.handle(T._bot_cb(42, "sl:csv", first_name="Deizzen"))
    assert "CSV EXPORT SENT" in api.last_text(), api.last_text()
    chat_id, fname, size, caption = api.documents[-1]
    assert str(chat_id) == "42" and fname == "sales.csv" and size > 0, api.documents[-1]
    # month export
    bot.handle(T._bot_cb(42, f"sl:csv:{prev_month}", first_name="Deizzen"))
    chat_id, fname, size, caption = api.documents[-1]
    assert fname == f"sales-{prev_month}.csv" and str(chat_id) == "42", api.documents[-1]
    # CSV content + formula injection protection
    db = DB()
    bs.upsert_user(db, 8105, "=SUM(A1)", "+evil")
    _insert_order(db, 8105, 100, this_month_far, code="SALES00006")
    db.conn.execute("UPDATE bot_users SET first_name=? WHERE tg_id=8105", ("=SUM(A1)",))
    db.conn.commit()
    raw = sl.csv_bytes(db, "UTC")
    db.close()
    rows = list(csv_mod.reader(io.StringIO(raw.decode("utf-8-sig"))))
    assert rows[0][0] == "Date" and "Amount (Ksh)" in rows[0], rows[0]
    assert len(rows) == 5, rows  # header + 4 approved payments
    flat = [c for r in rows[1:] for c in r]
    assert any(r[1] == "'=SUM(A1)" for r in rows[1:]), rows[1:]
    assert any(r[2] == "'+evil" for r in rows[1:]), rows[1:]
    for r in rows[1:]:
        for c in r:
            assert not (c[:1] in ("=", "+", "-", "@")), f"unsafe CSV cell: {c!r}"
    # Expiring in 3 days list with Remind and Message buttons
    bot.handle(T._bot_cb(42, "sl:e", first_name="Deizzen"))
    txt = api.last_text()
    assert "EXPIRING IN 3 DAYS" in txt and "John" in txt, txt
    assert "Mary" not in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert f"sl:rem:{sub_john}" in cbs and f"sl:msg:{sub_john}" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "sales expiring")
    # Remind sends the user a reminder with renew buttons
    before_sent = len(api.sent)
    bot.handle(T._bot_cb(42, f"sl:rem:{sub_john}", first_name="Deizzen"))
    assert "REMINDER SENT" in api.last_text() and "John" in api.last_text(), api.last_text()
    user_msgs = [(t, m) for c, t, m in api.sent if str(c) == "8101"]
    assert user_msgs and "YOUR PLAN ENDS SOON" in user_msgs[-1][0], user_msgs
    assert "py" in _cb_list(user_msgs[-1][1]), user_msgs[-1][1]
    assert len(api.sent) == before_sent + 1
    # Message sends a custom text to that subscriber
    bot.handle(T._bot_cb(42, f"sl:msg:{sub_john}", first_name="Deizzen"))
    assert "MESSAGE TO John" in api.last_text(), api.last_text()
    bot.handle(T._bot_update(42, "Please renew today to stay online", first_name="Deizzen"))
    assert "MESSAGE SENT" in api.last_text(), api.last_text()
    user_msgs = [(t, m) for c, t, m in api.sent if str(c) == "8101"]
    assert "MESSAGE FROM DEIZZEN" in user_msgs[-1][0] and "Please renew today" in user_msgs[-1][0]
    # inactive subscription: no reminder
    db = DB()
    old_sub = _insert_sub(db, 8106, "expired", now - timedelta(days=1))
    db.close()
    bot.handle(T._bot_cb(42, f"sl:rem:{old_sub}", first_name="Deizzen"))
    assert "NOT ACTIVE" in api.last_text(), api.last_text()
    # non-admin is refused on every sales action
    docs_before = len(api.documents)
    sent_before = len(api.sent)
    for cb in ("sl", "sl:h", "sl:s", "sl:m", f"sl:mo:{cur_month}", "sl:csv", "sl:e",
               f"sl:rem:{sub_john}", f"sl:msg:{sub_john}"):
        api2 = T._FakeTelegram()
        bot2 = T._make_bot(api2)
        bot2.handle(T._bot_cb(7004, cb, first_name="Eve"))
        assert "DEIZZEN only" in api2.last_text(), (cb, api2.last_text())
    assert len(api.documents) == docs_before and len(api.sent) == sent_before
    # empty state
    T._bot_clean_slate()
    api3 = T._FakeTelegram()
    bot3 = T._make_bot(api3)
    bot3.handle(T._bot_cb(42, "sl", first_name="Deizzen"))
    txt = api3.last_text()
    assert "Today: Ksh 0" in txt and "This month: Ksh 0" in txt and "Expiring in 3 days: 0" in txt, txt
    bot3.handle(T._bot_cb(42, "sl:h", first_name="Deizzen"))
    assert "No approved payments yet" in api3.last_text(), api3.last_text()
    bot3.handle(T._bot_cb(42, "sl:e", first_name="Deizzen"))
    assert "No subscribers expiring" in api3.last_text(), api3.last_text()
    # money format with thousands separator
    assert sl.money(6450) == "Ksh 6,450" and sl.money(800) == "Ksh 800"
    T._bot_clean_slate()


# ------------------------------------------------------------------ feature 5

def _clear_torrent_state():
    from stack.db import DB
    from stack import torrent as tb
    db = DB()
    try:
        db.conn.execute("DELETE FROM bot_settings WHERE key LIKE 'torrent%'")
        db.conn.execute("DELETE FROM bot_torrent_attempts")
        db.conn.execute("DELETE FROM bot_torrent_daily")
        db.conn.commit()
    finally:
        db.close()
    tb.reset_seen()


def test_torrent_blocking_xray_ssh_suspend_warn_clear():
    from stack.db import DB
    from stack import torrent as tb, xray_accounts as xa, account_limits as al
    T = TS
    T._bot_clean_slate()
    _clear_torrent_state()
    base = _base_xray_cfg()
    base["outbounds"] = [{"protocol": "freedom", "tag": "direct"}]
    base["routing"] = {"rules": [
        {"type": "field", "domain": ["example.com"], "outboundTag": "direct"}]}
    # Xray rules: sniffing + bittorrent routing rule + blackhole outbound
    on_cfg, changed = tb.apply_xray_block(base, True)
    assert changed is True
    rules = on_cfg["routing"]["rules"]
    assert rules[0] == {"type": "field", "protocol": ["bittorrent"], "outboundTag": "block"}, rules
    assert {"type": "field", "domain": ["example.com"], "outboundTag": "direct"} in rules
    assert any(o.get("tag") == "block" and o.get("protocol") == "blackhole"
               for o in on_cfg["outbounds"])
    for inb in on_cfg["inbounds"]:
        sn = inb["sniffing"]
        assert sn["enabled"] is True, sn
        assert {"http", "tls", "quic"}.issubset(set(sn["destOverride"])), sn
    again, changed2 = tb.apply_xray_block(on_cfg, True)
    assert changed2 is False
    assert sum(1 for r in again["routing"]["rules"] if "bittorrent" in (r.get("protocol") or [])) == 1
    off_cfg, changed3 = tb.apply_xray_block(on_cfg, False)
    assert changed3 is True
    assert not any(r.get("protocol") == ["bittorrent"] for r in off_cfg["routing"]["rules"])
    assert {"type": "field", "domain": ["example.com"], "outboundTag": "direct"} in off_cfg["routing"]["rules"]
    _o2, changed4 = tb.apply_xray_block(off_cfg, False)
    assert changed4 is False
    assert len(base["routing"]["rules"]) == 1, "input config must not be mutated"
    # set_blocking persists, reverts on failure, and keeps unrelated config
    db = DB()
    saved = {}

    def fake_activate(cfg, path, previous=None):
        saved["cfg"] = json.loads(json.dumps(cfg))

    def fake_load(*_a, **_k):
        return json.loads(json.dumps(saved.get("cfg", base)))

    with patch.object(xa, "xray_config_path", return_value=Path("/tmp/xray-test.json")), \
         patch.object(xa, "_load_config", side_effect=fake_load), \
         patch.object(xa, "_save_validate_activate", side_effect=fake_activate):
        res = tb.set_blocking(db, True)
        assert res["changed"] is True and res["enabled"] is True
        assert tb.is_on(db) is True
        assert any("bittorrent" in (r.get("protocol") or []) for r in saved["cfg"]["routing"]["rules"])
        res = tb.set_blocking(db, False)
        assert res["changed"] is True and tb.is_on(db) is False
        assert not any("bittorrent" in (r.get("protocol") or []) for r in saved["cfg"]["routing"]["rules"])
        tb.set_on_setting(db, False)
        with patch.object(xa, "_save_validate_activate", side_effect=RuntimeError("xray test failed")):
            try:
                tb.set_blocking(db, True)
                raise AssertionError("set_blocking should fail when xray rejects the config")
            except RuntimeError:
                pass
        assert tb.is_on(db) is False, "a failed apply must not flip the setting"
    db.close()
    # bot screen + toggle flow
    _clear_torrent_state()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    now_utc = datetime.now(timezone.utc)
    today = now_utc.date()
    fixed = datetime.combine(today, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=10)
    db = DB()
    aid_john = T._db_ssh_account(db, "john", tg_id=8201, days=20)
    aid_mary = T._db_ssh_account(db, "mary", days=15)
    now_iso = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    xid = db.conn.execute(
        "INSERT INTO accounts (username, protocol, status, created_at) VALUES (?,?,?,?)",
        ("xuser", "vless", "active", now_iso)).lastrowid
    db.conn.commit()
    tb.record_attempt(db, aid_john, "john", "ssh", count=9, now=fixed)
    tb.record_attempt(db, aid_mary, "mary", "ssh", count=3, now=fixed)
    exp_john = db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (aid_john,)).fetchone()[0]
    exp_x = db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (xid,)).fetchone()[0]
    db.close()
    bot.handle(T._bot_cb(42, "ap", first_name="Deizzen"))
    assert "tb" in _cb_list(api.markups()[-1]), _cb_list(api.markups()[-1])
    bot.handle(T._bot_cb(42, "tb", first_name="Deizzen"))
    txt = api.last_text()
    assert "TORRENT BLOCKING: ON" in txt and "Blocked today: 12" in txt, txt
    assert "Top account: john (9)" in txt, txt
    assert "SSH is only partly protected" in txt and "No browsing history" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    for want in ("tb:off", "tb:list", f"tb:sus:{aid_john}", "ap"):
        assert want in cbs, (want, cbs)
    T._assert_button_rules(api.markups()[-1], "torrent screen")
    saved = {"cfg": json.loads(json.dumps(on_cfg))}
    with patch.object(xa, "xray_config_path", return_value=Path("/tmp/xray-test.json")), \
         patch.object(xa, "_load_config", side_effect=fake_load), \
         patch.object(xa, "_save_validate_activate", side_effect=fake_activate):
        bot.handle(T._bot_cb(42, "tb:off", first_name="Deizzen"))
        txt = api.last_text()
        assert "TORRENT BLOCKING: OFF" in txt and "blocking is OFF" in txt, txt
        assert not any("bittorrent" in (r.get("protocol") or []) for r in saved["cfg"]["routing"]["rules"])
        db = DB()
        assert tb.is_on(db) is False
        db.close()
        assert "tb:on" in _cb_list(api.markups()[-1])
        with patch.object(xa, "_save_validate_activate", side_effect=RuntimeError("bad xray")):
            bot.handle(T._bot_cb(42, "tb:on", first_name="Deizzen"))
        assert "Could not change Torrent blocking" in api.last_text(), api.last_text()
        assert "bad xray" in api.last_text(), api.last_text()
        db = DB()
        assert tb.is_on(db) is False, "failed toggle stays OFF"
        db.close()
        bot.handle(T._bot_cb(42, "tb:on", first_name="Deizzen"))
        txt = api.last_text()
        assert "TORRENT BLOCKING: ON" in txt and "Blocking is ON" in txt, txt
        assert any("bittorrent" in (r.get("protocol") or []) for r in saved["cfg"]["routing"]["rules"])
        db = DB()
        assert tb.is_on(db) is True
        db.close()
    # per-user list and user screen
    bot.handle(T._bot_cb(42, "tb:list", first_name="Deizzen"))
    txt = api.last_text()
    assert "TORRENT PER-USER VIEW" in txt and "john" in txt and "mary" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert f"tb:u:{aid_john}" in cbs and f"tb:u:{aid_mary}" in cbs and "tb" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "torrent list")
    bot.handle(T._bot_cb(42, f"tb:u:{aid_john}", first_name="Deizzen"))
    txt = api.last_text()
    assert "TORRENT USER: john" in txt and "Attempts: 9 (today: 9)" in txt, txt
    assert "Last attempt: today, 10:00" in txt and "Warning sent: never" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    for want in (f"tb:warn:{aid_john}", f"tb:sus:{aid_john}", f"tb:clear:{aid_john}", "tb:list"):
        assert want in cbs, (want, cbs)
    T._assert_button_rules(api.markups()[-1], "torrent user screen")
    # Warn sends the exact warning to the owner and records it
    bot.handle(T._bot_cb(42, f"tb:warn:{aid_john}", first_name="Deizzen"))
    assert "Warning sent" in api.last_text(), api.last_text()
    msgs = [(t, m) for c, t, m in api.sent if str(c) == "8201"]
    assert msgs and msgs[-1][0] == "⚠️ Torrenting isn't allowed. Repeated attempts may suspend your account.", msgs
    assert "Warning sent: today" in api.last_text(), api.last_text()
    # Suspend asks first; Cancel changes nothing
    bot.handle(T._bot_cb(42, f"tb:sus:{aid_john}", first_name="Deizzen"))
    txt = api.last_text()
    assert "SUSPEND JOHN?" in txt and "reversible and adds no days" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert cbs == [f"tb:sus:{aid_john}:yes", f"tb:u:{aid_john}"], cbs
    T._assert_button_rules(api.markups()[-1], "torrent suspend confirm")

    def fake_off(db2, username):
        db2.conn.execute("UPDATE accounts SET status='suspended' WHERE username=?", (username,))
        db2.conn.commit()
        return {"ok": True}

    with patch.object(al, "turn_off_ssh", side_effect=fake_off) as m_off:
        bot.handle(T._bot_cb(42, f"tb:u:{aid_john}", first_name="Deizzen"))
        assert not m_off.called, "Cancel must not suspend"
        bot.handle(T._bot_cb(42, f"tb:sus:{aid_john}:yes", first_name="Deizzen"))
        assert m_off.called
        assert "no days were added" in api.last_text(), api.last_text()
    db = DB()
    row = db.conn.execute("SELECT status, expires_at FROM accounts WHERE id=?", (aid_john,)).fetchone()
    assert row["status"] == "suspended", row
    assert row["expires_at"] == exp_john, "suspension must not add days"
    db.close()
    with patch.object(al, "turn_off_ssh") as m_off:
        bot.handle(T._bot_cb(42, f"tb:sus:{aid_john}:yes", first_name="Deizzen"))
        assert not m_off.called, "already suspended account is not suspended again"
        assert "not active" in api.last_text(), api.last_text()
    # Xray suspend is reversible and adds no days
    with patch.object(al, "set_xray_account_enabled", return_value=True) as m_x:
        bot.handle(T._bot_cb(42, f"tb:sus:{xid}:yes", first_name="Deizzen"))
        assert m_x.called
        assert m_x.call_args[0][1:] == ("vless", "xuser", False), m_x.call_args
        assert "no days were added" in api.last_text(), api.last_text()
    db = DB()
    assert db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (xid,)).fetchone()[0] == exp_x
    db.close()
    # Clear attempts removes the account's rows and updates today's numbers
    bot.handle(T._bot_cb(42, f"tb:clear:{aid_john}", first_name="Deizzen"))
    txt = api.last_text()
    assert "Attempts cleared" in txt and "Attempts: 0 (today: 0)" in txt, txt
    db = DB()
    assert db.conn.execute("SELECT 1 FROM bot_torrent_attempts WHERE account_id=?", (aid_john,)).fetchone() is None
    assert db.conn.execute("SELECT 1 FROM bot_torrent_daily WHERE account_id=?", (aid_john,)).fetchone() is None
    db.close()
    bot.handle(T._bot_cb(42, "tb", first_name="Deizzen"))
    txt = api.last_text()
    assert "Blocked today: 3" in txt and "Top account: mary (3)" in txt, txt
    # SSH detection: dedupe, port filter, never auto-suspend, no browsing history
    db = DB()
    tb.reset_seen()
    fixed2 = datetime.combine(today, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=11)
    res = tb.scan_ssh_attempts(
        db, now=fixed2,
        sockets=[(200, 6881, "9.9.9.9:6881"), (200, 6881, "9.9.9.9:6881"),
                 (201, 6882, "9.9.9.9:6882"), (202, 80, "9.9.9.9:80")],
        user_lookup=lambda pid: "mary")
    assert res == [{"account_id": aid_mary, "username": "mary", "protocol": "ssh", "count": 2}], res
    assert tb.attempt_info(db, aid_mary)["attempts"] == 5
    res2 = tb.scan_ssh_attempts(db, now=fixed2 + timedelta(minutes=1),
                                sockets=[(200, 6881, "9.9.9.9:6881")],
                                user_lookup=lambda pid: "mary")
    assert res2 == [], "the same open socket is not counted twice"
    res3 = tb.scan_ssh_attempts(db, now=fixed2 + timedelta(minutes=12),
                                sockets=[(200, 6881, "9.9.9.9:6881")],
                                user_lookup=lambda pid: "mary")
    assert res3 and res3[0]["count"] == 1, res3
    row = db.conn.execute("SELECT status FROM accounts WHERE id=?", (aid_mary,)).fetchone()
    assert row["status"] == "active", "detection must never suspend automatically"
    cols_attempts = {r[1] for r in db.conn.execute("PRAGMA table_info(bot_torrent_attempts)")}
    cols_daily = {r[1] for r in db.conn.execute("PRAGMA table_info(bot_torrent_daily)")}
    db.close()
    assert cols_attempts == {"account_id", "username", "protocol", "attempts", "last_at", "warned_at"}, cols_attempts
    assert cols_daily == {"day", "account_id", "count"}, cols_daily
    # tick skips when OFF and scans when ON; startup applies the rules once
    db = DB()
    tb.set_on_setting(db, False)
    db.close()
    with patch.object(tb, "scan_ssh_attempts") as m_scan:
        assert bot._tick_torrent() is None and not m_scan.called
    db = DB()
    tb.set_on_setting(db, True)
    db.close()
    with patch.object(tb, "scan_ssh_attempts", return_value=[{"account_id": aid_mary}]) as m_scan:
        assert bot._tick_torrent() == [{"account_id": aid_mary}] and m_scan.called
    db = DB()
    db.conn.execute("DELETE FROM bot_settings WHERE key='torrent_xray_applied'")
    db.conn.commit()
    saved["cfg"] = json.loads(json.dumps(base))
    with patch.object(xa, "xray_config_path", return_value=Path("/tmp/xray-test.json")), \
         patch.object(xa, "_load_config", side_effect=fake_load), \
         patch.object(xa, "_save_validate_activate", side_effect=fake_activate) as m_act:
        r1 = tb.ensure_applied(db)
        assert r1.get("ok") and m_act.call_count == 1, r1
        r2 = tb.ensure_applied(db)
        assert r2.get("changed") is False and m_act.call_count == 1, r2
    db.close()
    # non-admin cannot touch any torrent action
    sent_before = len(api.sent)
    for cb in ("tb", "tb:on", "tb:off", "tb:list", f"tb:u:{aid_mary}",
               f"tb:warn:{aid_mary}", f"tb:sus:{aid_mary}", f"tb:sus:{aid_mary}:yes",
               f"tb:clear:{aid_mary}"):
        api2 = T._FakeTelegram()
        bot2 = T._make_bot(api2)
        bot2.handle(T._bot_cb(7005, cb, first_name="Eve"))
        assert "DEIZZEN only" in api2.last_text(), (cb, api2.last_text())
    assert len(api.sent) == sent_before
    db = DB()
    assert tb.is_on(db) is True
    assert tb.attempt_info(db, aid_mary)["attempts"] > 0
    db.close()
    _clear_torrent_state()
    _purge_accounts(["john", "mary", "xuser"])
    T._bot_clean_slate()


# ------------------------------------------------------------------ feature 6

def _clear_referral_state():
    from stack.db import DB
    db = DB()
    try:
        db.conn.execute("DELETE FROM bot_settings WHERE key LIKE 'referral_%'")
        db.conn.execute("DELETE FROM bot_referrals")
        db.conn.commit()
    finally:
        db.close()


def test_referrals_capture_first_payment_reward_admin():
    from stack.db import DB
    from stack import referrals as rf, bot_store as bs, paid_flow as pf, account_limits as al
    T = TS
    T._bot_clean_slate()
    _clear_referral_state()
    _purge_accounts(["refalice"])
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    bot.config["BOT_USERNAME"] = "deizzen_test_bot"
    assert bot._bot_username() == "deizzen_test_bot"
    link = rf.link_for(8301, bot._bot_username())
    assert link == "https://t.me/deizzen_test_bot?start=ref_8301", link
    share = rf.share_url(link)
    assert share.startswith("https://t.me/share/url?url=https%3A%2F%2Ft.me%2Fdeizzen_test_bot%3Fstart%3Dref_8301"), share

    # Alice is the referrer; she joins first (new user), then gets approved.
    bot.handle(T._bot_update(8301, "/start", first_name="Alice"))
    T._approve_user(8301, "Alice", "alice")
    # A user who already exists before clicking a ref link is not linked.
    bot.handle(T._bot_update(8304, "/start", first_name="Old"))
    bot.handle(T._bot_update(8304, "/start ref_8301", first_name="Old"))
    # Self-invite, unknown referrer and garbage codes are ignored.
    bot.handle(T._bot_update(8301, "/start ref_8301", first_name="Alice"))
    bot.handle(T._bot_update(8305, "/start ref_999999", first_name="NoRef"))
    bot.handle(T._bot_update(8305, "/start ref_abc", first_name="NoRef"))
    db = DB()
    try:
        assert bs.get_user(db, 8304)["referred_by"] in (0, None)
        assert db.conn.execute("SELECT 1 FROM bot_referrals WHERE referred_tg=?", (8304,)).fetchone() is None
        assert db.conn.execute("SELECT 1 FROM bot_referrals WHERE referred_tg=8301").fetchone() is None
        assert db.conn.execute("SELECT 1 FROM bot_referrals WHERE referred_tg=8305").fetchone() is None
        assert rf.capture(db, 8301, "ref_8301", is_new=True) is False, "self invite never links"
    finally:
        db.close()

    # Deep link: brand-new Bob starts with Alice's link -> linked once.
    sent_before = len(api.sent)
    bot.handle(T._bot_update(8302, "/start ref_8301", first_name="Bob"))
    assert "Welcome" in api.last_text() or "DEIZZEN" in api.last_text(), api.last_text()
    assert len(api.sent) == sent_before + 1  # normal welcome, no extra spam
    # Bob clicks a second link: first referrer stays.
    bot.handle(T._bot_update(8302, "/start ref_8304", first_name="Bob"))
    db = DB()
    try:
        row = db.conn.execute("SELECT * FROM bot_referrals WHERE referred_tg=8302").fetchone()
        assert row and row["referrer_tg"] == 8301 and row["status"] == "invited", dict(row) if row else None
        assert bs.get_user(db, 8302)["referred_by"] == 8301
    finally:
        db.close()

    # User invite screen: text, link, stats, Share Link url button, Back.
    bot.handle(T._bot_cb(8301, "iv", first_name="Alice"))
    txt = api.last_text()
    assert "🎁 INVITE A FRIEND" in txt, txt
    assert "Get 3 free days when your friend" in txt and "makes their first payment." in txt, txt
    assert link in txt, txt
    assert "👥 Invited: 1 | ✅ Paid: 0" in txt and "🏆 Days earned: 0" in txt, txt
    btns = api.markups()[-1]["inline_keyboard"]
    assert len(btns) == 1 and len(btns[0]) == 2, btns
    share_btn, back_btn = btns[0]
    assert "📤 Share Link" in share_btn["text"] and share_btn.get("url") == share, share_btn
    assert "⬅️ Back" in back_btn["text"] and back_btn.get("callback_data") == "up", back_btn
    # Entry point: the user panel has the Invite a Friend button.
    bot.handle(T._bot_cb(8301, "up", first_name="Alice"))
    assert "iv" in _cb_list(api.markups()[-1]), _cb_list(api.markups()[-1])
    T._assert_button_rules(api.markups()[-1], "user panel with invite")
    # Pending user cannot open the invite screen.
    bot.handle(T._bot_cb(8305, "iv", first_name="NoRef"))
    assert "INVITE A FRIEND" not in api.last_text(), api.last_text()

    # Alice has an active paid plan + one linked SSH account before Bob pays.
    now_dt = datetime.now(timezone.utc)
    exp0 = now_dt + timedelta(days=10)
    db = DB()
    try:
        sid = _insert_sub(db, 8301, "active", exp0, plan="1 Month", days=30, amount=450)
        aid = T._db_ssh_account(db, "refalice", tg_id=8301, days=10)
        db.conn.execute(
            "INSERT INTO bot_paid_sub_accounts(account_id, sub_id, tg_id, kind, created_at) "
            "VALUES (?,?,?,?,?)",
            (aid, sid, 8301, "ssh", now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")))
        db.conn.commit()
        exp_before = db.conn.execute("SELECT expires_at FROM bot_paid_subs WHERE id=?", (sid,)).fetchone()[0]
        acc_before = db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (aid,)).fetchone()[0]
    finally:
        db.close()

    # Bob pays through the real flow; Alice is rewarded only at admin Confirm.
    T._approve_user(8302, "Bob", "bob")
    bot.handle(T._bot_cb(8302, "py:p:fl31", first_name="Bob"))
    bot.handle(T._bot_cb(8302, "py:xv:vless:fl31", first_name="Bob"))
    bot.handle(T._bot_cb(8302, "py:go:fl31:full:vless", first_name="Bob"))
    bot.handle(T._bot_cb(8302, "py:paid:fl31:full:vless", first_name="Bob"))
    bot.handle(T._bot_update(8302, "QWE12ABC3D Ksh450", first_name="Bob"))
    bot.handle(T._bot_cb(8302, "py:sub", first_name="Bob"))
    db = DB()
    try:
        oid = pf.pending_order(db, 8302)["id"]
        assert rf.user_stats(db, 8301)["paid"] == 0
    finally:
        db.close()
    # Admin says Yes, but nothing is granted (and no reward) before Confirm.
    bot.handle(T._bot_cb(42, f"pr:g:{oid}", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, f"pr:y:{oid}", first_name="Deizzen"))
    db = DB()
    try:
        assert rf.user_stats(db, 8301)["paid"] == 0
    finally:
        db.close()
    with patch.object(al, "_run", return_value=(0, "", "")):
        bot.handle(T._bot_cb(42, f"pr:c:{oid}", first_name="Deizzen"))
    assert "Confirmed" in api.last_text(), api.last_text()
    alice_msgs = [(t, m) for c, t, m in api.sent if str(c) == "8301"]
    assert alice_msgs, "referrer must be notified"
    rtxt, rmarkup = alice_msgs[-1]
    assert rtxt == "🎉 You earned 3 free days!", rtxt
    assert "🟢 Referrals: ON" not in rtxt
    T._assert_button_rules(rmarkup, "referral reward notice")
    db = DB()
    try:
        row = db.conn.execute("SELECT * FROM bot_referrals WHERE referred_tg=8302").fetchone()
        assert row["status"] == "rewarded" and row["days"] == 3 and row["rewarded_at"], dict(row)
        sub = db.conn.execute("SELECT * FROM bot_paid_subs WHERE id=?", (sid,)).fetchone()
        exp_after = datetime.strptime(sub["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        exp_b = datetime.strptime(exp_before, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        assert abs((exp_after - exp_b).total_seconds() - 3 * 86400) < 5, (exp_before, sub["expires_at"])
        acc_after = datetime.strptime(
            db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (aid,)).fetchone()[0],
            "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        acc_b = datetime.strptime(acc_before, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        assert abs((acc_after - acc_b).total_seconds() - 3 * 86400) < 5, (acc_before, acc_after)
        assert rf.user_stats(db, 8301) == {"invited": 1, "paid": 1, "days": 3}
        # No second reward for the same friend, even with another granted order.
        assert rf.reward_on_grant(db, 8302, oid) is None
        assert db.conn.execute("SELECT COUNT(*) FROM bot_referrals WHERE referred_tg=8302").fetchone()[0] == 1
        exp_mid = sub["expires_at"]
    finally:
        db.close()
    bot.handle(T._bot_cb(42, f"pr:c:{oid}", first_name="Deizzen"))
    assert "already handled" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert db.conn.execute("SELECT expires_at FROM bot_paid_subs WHERE id=?", (sid,)).fetchone()[0] == exp_mid
    finally:
        db.close()

    # Trial-like join (no paid order) never rewards: Tia joins with the link.
    bot.handle(T._bot_update(8303, "/start ref_8301", first_name="Tia"))
    db = DB()
    try:
        row = db.conn.execute("SELECT status FROM bot_referrals WHERE referred_tg=8303").fetchone()
        assert row["status"] == "invited", dict(row)
        assert rf.user_stats(db, 8301)["paid"] == 1, "no reward before a first payment"
        assert rf.user_stats(db, 8301)["invited"] == 2
    finally:
        db.close()

    # Screen now shows the new stats.
    bot.handle(T._bot_cb(8301, "iv", first_name="Alice"))
    txt = api.last_text()
    assert "👥 Invited: 2 | ✅ Paid: 1" in txt and "🏆 Days earned: 3" in txt, txt

    # Admin screen: status, days, counts, top referrer, callbacks, admin-only.
    bot.handle(T._bot_cb(42, "ap", first_name="Deizzen"))
    assert "rf" in _cb_list(api.markups()[-1]), _cb_list(api.markups()[-1])
    T._assert_button_rules(api.markups()[-1], "admin panel with referrals")
    bot.handle(T._bot_cb(42, "rf", first_name="Deizzen"))
    txt = api.last_text()
    assert "🎁 REFERRALS" in txt and "🟢 Referrals: ON" in txt, txt
    assert "🎁 Reward: 3 free days" in txt, txt
    assert "👥 Invited: 2 | ✅ Paid: 1" in txt and "🏆 Days earned: 3" in txt, txt
    assert "🥇 Top referrer: Alice (1 paid, 3 days)" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    for want in ("rf:days", "rf:off", "rf:top", "ap"):
        assert want in cbs, (want, cbs)
    T._assert_button_rules(api.markups()[-1], "referrals admin screen")
    # Change days: prompt, invalid input, valid input.
    bot.handle(T._bot_cb(42, "rf:days", first_name="Deizzen"))
    assert "REFERRAL REWARD DAYS" in api.last_text(), api.last_text()
    T._assert_button_rules(api.markups()[-1], "referral days prompt")
    bot.handle(T._bot_update(42, "0", first_name="Deizzen"))
    assert "Send a whole number from 1 to 30" in api.last_text(), api.last_text()
    bot.handle(T._bot_update(42, "abc", first_name="Deizzen"))
    assert "Send a whole number from 1 to 30" in api.last_text(), api.last_text()
    bot.handle(T._bot_update(42, "31", first_name="Deizzen"))
    assert "Send a whole number from 1 to 30" in api.last_text(), api.last_text()
    bot.handle(T._bot_update(42, "5", first_name="Deizzen"))
    txt = api.last_text()
    assert "Reward set to 5 free days" in txt and "🎁 Reward: 5 free days" in txt, txt
    # Back from the prompt keeps the admin screen.
    bot.handle(T._bot_cb(42, "rf:days", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "rf", first_name="Deizzen"))
    assert "🎁 REFERRALS" in api.last_text(), api.last_text()
    # Turn off: new ref clicks are not tracked; turn on: tracked again.
    bot.handle(T._bot_cb(42, "rf:off", first_name="Deizzen"))
    txt = api.last_text()
    assert "🔴 Referrals: OFF" in txt and "rf:on" in _cb_list(api.markups()[-1]), txt
    bot.handle(T._bot_update(8306, "/start ref_8301", first_name="OffUser"))
    bot.handle(T._bot_cb(42, "rf:on", first_name="Deizzen"))
    txt = api.last_text()
    assert "🟢 Referrals: ON" in txt, txt
    bot.handle(T._bot_update(8307, "/start ref_8301", first_name="NewUser"))
    db = DB()
    try:
        assert db.conn.execute("SELECT 1 FROM bot_referrals WHERE referred_tg=8306").fetchone() is None, \
            "no capture while referrals are OFF"
        row = db.conn.execute("SELECT referrer_tg, status FROM bot_referrals WHERE referred_tg=8307").fetchone()
        assert row and row["referrer_tg"] == 8301 and row["status"] == "invited"
    finally:
        db.close()
    # Top referrers screen.
    bot.handle(T._bot_cb(42, "rf:top", first_name="Deizzen"))
    txt = api.last_text()
    assert "🏆 TOP REFERRERS" in txt, txt
    assert "1. Alice — 👥 3 invited | ✅ 1 paid | 🏆 3 days" in txt, txt
    assert "rf" in _cb_list(api.markups()[-1]) and "m:main" in _cb_list(api.markups()[-1])
    T._assert_button_rules(api.markups()[-1], "top referrers screen")
    # Referrer without an active plan (Old): reward is kept as a bonus plan; days = 5.
    bot.handle(T._bot_update(8308, "/start ref_8304", first_name="BonusFriend"))
    db = DB()
    try:
        row = db.conn.execute("SELECT referrer_tg, status FROM bot_referrals WHERE referred_tg=8308").fetchone()
        assert row and row["referrer_tg"] == 8304 and row["status"] == "invited"
        _insert_order(db, 8308, 450, datetime.now(timezone.utc), status="pending", code="CODE77777")
        oid2 = pf.pending_order(db, 8308)["id"]
        res = pf.grant_order(db, oid2)
        assert res and res.get("reward"), res
        rw = res["reward"]
        assert rw["referrer_tg"] == 8304 and rw["days"] == 5, rw
        assert rw["method"] == "bonus_sub", rw
        sub = pf.get_subscription(db, 8304)
        assert sub["status"] == "active" and sub["plan_label"] == "Referral Bonus", sub
        assert int(sub["days_pending"]) == 5 and int(sub["amount"]) == 0, sub
        assert pf.subscription_is_current(sub), sub
        # The friend cannot earn a second reward, and Alice's plan is untouched.
        _insert_order(db, 8308, 450, datetime.now(timezone.utc), status="pending", code="CODE88888")
        oid3 = pf.pending_order(db, 8308)["id"]
        res3 = pf.grant_order(db, oid3)
        assert res3 and "reward" not in res3, res3
        alice_sub = pf.get_subscription(db, 8301)
        assert int(alice_sub["days_pending"]) == 0, alice_sub
    finally:
        db.close()
    # Non-admin cannot use any referral admin action.
    for cb in ("rf", "rf:off", "rf:on", "rf:days", "rf:top"):
        api2 = T._FakeTelegram()
        bot2 = T._make_bot(api2)
        bot2.handle(T._bot_cb(8301, cb, first_name="Alice"))
        assert "DEIZZEN only" in api2.last_text(), (cb, api2.last_text())
    _clear_referral_state()
    _purge_accounts(["refalice"])
    T._bot_clean_slate()
    _clear_referral_state()


# ------------------------------------------------------------------ feature 7

def _clear_notice_state():
    from stack.db import DB
    from stack import maintenance_notice as mn
    db = DB()
    try:
        mn.ensure_tables(db)
        db.conn.execute("DELETE FROM bot_maintenance_deliveries")
        db.conn.execute("DELETE FROM bot_maintenance_notices")
        db.conn.commit()
    finally:
        db.close()


def _user_texts(api, tg, needle):
    return [t for c, t, _m in api.sent if str(c) == str(tg) and needle in t]


def test_maintenance_control_notify_schedule_history():
    from stack.db import DB
    from stack import maintenance_notice as mn
    T = TS
    T._bot_clean_slate()
    _clear_notice_state()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    T._approve_user(8411, "Amy", "amy")
    T._approve_user(8412, "Bob", "bob")

    def maint_on():
        db = DB()
        try:
            from stack import bot_store as bs
            return bs.maintenance_on(db)
        finally:
            db.close()

    # Notify Everyone + Turn ON: notice goes out first, then maintenance is ON.
    bot.handle(T._bot_cb(42, "mt", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "mt:on", first_name="Deizzen"))
    with patch("time.sleep", side_effect=lambda s: None):
        bot.handle(T._bot_cb(42, "mt:go:all", first_name="Deizzen"))
    txt = api.last_text()
    assert "MAINTENANCE IS ON" in txt and "Notice sent: 2" in txt and "Failed: 0" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert "mt" in cbs and "m:main" in cbs and any(c.startswith("mnt:bo:") for c in cbs), cbs
    T._assert_button_rules(api.markups()[-1], "notify and turn on report")
    assert maint_on()
    for tg in (8411, 8412):
        assert _user_texts(api, tg, "Maintenance starts now") == [mn.notice_text(30)], tg
    db = DB()
    try:
        row = mn.recent_notices(db, 1)[0]
        nid = int(row["id"])
        assert row["status"] == "sent" and int(row["auto_maint"]) == 1, row
        assert int(row["sent"]) == 2 and int(row["failed"]) == 0, row
    finally:
        db.close()

    # History shows the sent notice and that it turned maintenance ON.
    bot.handle(T._bot_cb(42, "mt:hist", first_name="Deizzen"))
    txt = api.last_text()
    assert "NOTICE HISTORY" in txt and f"#{nid}" in txt and "turns ON" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert "mt" in cbs and "m:main" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "notice history")

    # Turn OFF + Back Online: confirm first, then OFF and users are told.
    bot.handle(T._bot_cb(42, "mt:off:notify", first_name="Deizzen"))
    txt = api.last_text()
    assert "TURN OFF + BACK ONLINE NOTICE" in txt and "sent to 2 users" in txt, txt
    assert maint_on(), "confirm screen must not turn maintenance OFF yet"
    cbs = _cb_list(api.markups()[-1])
    assert "mt:off:go" in cbs and "mt" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "turn off confirm")
    bot.handle(T._bot_cb(42, "mt:off:go", first_name="Deizzen"))
    txt = api.last_text()
    assert "MAINTENANCE IS OFF" in txt and "Back-online notice sent: 2" in txt, txt
    assert not maint_on()
    for tg in (8411, 8412):
        assert _user_texts(api, tg, "We're Back Online!") == [mn.BACK_TEXT], tg

    # If every notice fails, maintenance stays OFF and the admin sees why.
    orig_send = api.send_message

    def block_all(chat_id, text, reply_markup=None, parse_mode="HTML"):
        if "Maintenance starts now" in text:
            raise RuntimeError("Forbidden: bot was blocked by the user")
        return orig_send(chat_id, text, reply_markup=reply_markup, parse_mode=parse_mode)

    bot.handle(T._bot_cb(42, "mt:on", first_name="Deizzen"))
    with patch.object(api, "send_message", side_effect=block_all), \
         patch("time.sleep", side_effect=lambda s: None):
        bot.handle(T._bot_cb(42, "mt:go:all", first_name="Deizzen"))
    txt = api.last_text()
    assert "NOTICE NOT SENT" in txt and "MAINTENANCE STAYS OFF" in txt, txt
    assert "Failed: 2" in txt, txt
    assert not maint_on(), "maintenance must stay OFF when nobody was notified"
    assert len(_user_texts(api, 8411, "Maintenance starts now")) == 1

    # Schedule + Turn ON: notice is scheduled, maintenance stays OFF until sent.
    bot.handle(T._bot_cb(42, "mt:sched", first_name="Deizzen"))
    txt = api.last_text()
    assert "Maintenance will turn ON when this notice is sent" in txt, txt
    assert "ap" not in _cb_list(api.markups()[-1]), "scheduled flow must go back to Maintenance"
    bot.handle(T._bot_cb(42, "mnt:d:30", first_name="Deizzen"))
    txt = api.last_text()
    assert "Who should get this notice?" in txt and "turn ON" in txt, txt
    bot.handle(T._bot_cb(42, "mnt:a:active", first_name="Deizzen"))
    assert "turn ON" in api.last_text(), api.last_text()
    bot.handle(T._bot_cb(42, "mnt:w:sched", first_name="Deizzen"))
    assert "turn ON" in api.last_text(), api.last_text()
    bot.handle(T._bot_update(42, "23:15", first_name="Deizzen"))
    txt = api.last_text()
    assert "PREVIEW" in txt and "Maintenance turns ON when this notice is sent" in txt, txt
    send_btn = [b for row in api.markups()[-1]["inline_keyboard"] for b in row][0]
    sid = int(send_btn["callback_data"].split(":")[-1])
    bot.handle(T._bot_cb(42, f"mnt:send:{sid}", first_name="Deizzen"))
    txt = api.last_text()
    assert "NOTICE SCHEDULED" in txt and "Maintenance will turn ON" in txt, txt
    assert not maint_on(), "scheduled notice must not turn maintenance ON early"
    db = DB()
    try:
        row = mn.get_notice(db, sid)
        assert row["status"] == "scheduled" and int(row["auto_maint"]) == 1, row
        due = mn._parse(row["start_at"])
    finally:
        db.close()
    with patch("time.sleep", side_effect=lambda s: None):
        assert bot._tick_maintenance_notices(now=due - timedelta(minutes=1)) == []
    assert not maint_on()
    api_after = T._FakeTelegram()
    bot2 = T._make_bot(api_after)
    with patch("time.sleep", side_effect=lambda s: None):
        reps = bot2._tick_maintenance_notices(now=due + timedelta(seconds=5))
    assert len(reps) == 1 and reps[0].get("sent") == 2, reps
    assert maint_on(), "scheduled auto notice must turn maintenance ON when sent"
    for tg in (8411, 8412):
        assert _user_texts(api_after, tg, "Scheduled maintenance at 23:15"), tg
    admin_msgs = [t for c, t, _m in api_after.sent if str(c) == "42"]
    assert admin_msgs and "SCHEDULED NOTICE SENT" in admin_msgs[-1], admin_msgs
    assert "Maintenance is now ON" in admin_msgs[-1], admin_msgs
    _clear_notice_state()
    T._bot_clean_slate()


def test_maintenance_notice_send_schedule_cancel_backonline():
    from stack.db import DB
    from stack import maintenance_notice as mn
    T = TS
    T._bot_clean_slate()
    _clear_notice_state()
    api = T._FakeTelegram()
    bot = T._make_bot(api)
    T._approve_user(8401, "Ann", "ann")
    T._approve_user(8402, "Ben", "ben")
    T._approve_user(8403, "Cid", "cid")
    # Cid is pending, so "Active Only" has 2 users and "Everyone" has 3.
    db = DB()
    try:
        from stack import bot_store as bs
        bs.set_user_status(db, 8403, "pending")
    finally:
        db.close()

    # Admin-only: normal users cannot see or trigger any notice action.
    for cb in ("mt", "mt:on", "mt:go:none", "mt:off", "mt:hist",
               "mnt", "mnt:d:30", "mnt:w:now", "mnt:send:1", "mnt:cancel:1",
               "mnt:bo:1", "mnt:bo:1:yes"):
        api2 = T._FakeTelegram()
        bot2 = T._make_bot(api2)
        bot2.handle(T._bot_cb(8401, cb, first_name="Ann"))
        assert "DEIZZEN only" in api2.last_text(), (cb, api2.last_text())

    # Maintenance Control: tapping mt opens a safe menu and never toggles.
    bot.handle(T._bot_cb(42, "mt", first_name="Deizzen"))
    txt = api.last_text()
    assert "🛠️ MAINTENANCE CONTROL" in txt and "Status: ▶️ OFF" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    for want in ("mt:on", "mt:go:none", "mnt", "mt:sched", "mt:hist", "ap"):
        assert want in cbs, (want, cbs)
    T._assert_button_rules(api.markups()[-1], "maintenance control off")
    bot.handle(T._bot_cb(42, "mt", first_name="Deizzen"))
    db = DB()
    try:
        from stack import bot_store as bs
        assert not bs.maintenance_on(db), "mt must not toggle maintenance"
    finally:
        db.close()
    # Turn ON screen: confirm first, explicit no-notice option, then ON.
    bot.handle(T._bot_cb(42, "mt:on", first_name="Deizzen"))
    txt = api.last_text()
    assert "TURN MAINTENANCE ON" in txt and "Nothing changes until you confirm" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    for want in ("mt:go:all", "mt:go:active", "mt:go:none", "mt:sched", "mt"):
        assert want in cbs, (want, cbs)
    T._assert_button_rules(api.markups()[-1], "maintenance turn on screen")
    bot.handle(T._bot_cb(42, "mt:go:none", first_name="Deizzen"))
    txt = api.last_text()
    assert "MAINTENANCE CONTROL" in txt and "Maintenance is ON" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    for want in ("mt:off", "mt:off:notify", "mt:hist", "ap"):
        assert want in cbs, (want, cbs)
    T._assert_button_rules(api.markups()[-1], "maintenance control on")
    db = DB()
    try:
        from stack import bot_store as bs
        assert bs.maintenance_on(db)
    finally:
        db.close()
    bot.handle(T._bot_cb(42, "mt:off", first_name="Deizzen"))
    assert "Maintenance is OFF" in api.last_text(), api.last_text()
    db = DB()
    try:
        from stack import bot_store as bs
        assert not bs.maintenance_on(db)
    finally:
        db.close()
    # Admin panel has the Notice button.
    bot.handle(T._bot_cb(42, "ap", first_name="Deizzen"))
    assert "mnt" in _cb_list(api.markups()[-1]), _cb_list(api.markups()[-1])
    T._assert_button_rules(api.markups()[-1], "admin panel with notice")

    # Notice home: durations, custom, back.
    bot.handle(T._bot_cb(42, "mnt", first_name="Deizzen"))
    txt = api.last_text()
    assert "📢 MAINTENANCE NOTICE" in txt and "Pick how long" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    for want in ("mnt:d:30", "mnt:d:60", "mnt:custom", "ap"):
        assert want in cbs, (want, cbs)
    T._assert_button_rules(api.markups()[-1], "notice home")
    # 30 Minutes -> audience screen.
    bot.handle(T._bot_cb(42, "mnt:d:30", first_name="Deizzen"))
    txt = api.last_text()
    assert "⏱️ Duration: 30 minutes" in txt and "Who should get this notice?" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert "mnt:a:all" in cbs and "mnt:a:active" in cbs and "mnt" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "notice audience")
    # Back returns home; Custom validates typed minutes.
    bot.handle(T._bot_cb(42, "mnt", first_name="Deizzen"))
    assert "📢 MAINTENANCE NOTICE" in api.last_text()
    bot.handle(T._bot_cb(42, "mnt:custom", first_name="Deizzen"))
    assert "CUSTOM DURATION" in api.last_text(), api.last_text()
    T._assert_button_rules(api.markups()[-1], "custom duration prompt")
    for bad in ("0", "abc", "721"):
        bot.handle(T._bot_update(42, bad, first_name="Deizzen"))
        assert "Send a whole number from 1 to 720" in api.last_text(), (bad, api.last_text())
    bot.handle(T._bot_update(42, "45", first_name="Deizzen"))
    txt = api.last_text()
    assert "⏱️ Duration: 45 minutes" in txt and "Who should get this notice?" in txt, txt
    # Everyone -> when screen; Back returns to audience keeping duration.
    bot.handle(T._bot_cb(42, "mnt:a:all", first_name="Deizzen"))
    txt = api.last_text()
    assert "⏱️ Duration: 45 minutes" in txt and "👥 Audience: Everyone (3 users)" in txt, txt
    assert "When should it start?" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert "mnt:w:now" in cbs and "mnt:w:sched" in cbs and "mnt:aud" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "notice when screen")
    bot.handle(T._bot_cb(42, "mnt:aud", first_name="Deizzen"))
    assert "Who should get this notice?" in api.last_text() and "45 minutes" in api.last_text()
    bot.handle(T._bot_cb(42, "mnt:a:active", first_name="Deizzen"))
    assert "👥 Audience: Active Only (2 users)" in api.last_text(), api.last_text()

    # Preview for NOW, then Cancel: nothing is sent and the row is cancelled.
    bot.handle(T._bot_cb(42, "mnt:w:now", first_name="Deizzen"))
    txt = api.last_text()
    assert "📢 PREVIEW" in txt and "🛠️ Maintenance starts now," in txt, txt
    assert "for about 45 minutes. Your connection" in txt and "may drop. Thank you for your patience 🙏" in txt, txt
    assert "👥 Audience: Active Only (2 users)" in txt and "🕒 Starts: Now" in txt, txt
    btn_pairs = [(b["text"], b.get("callback_data")) for row in api.markups()[-1]["inline_keyboard"] for b in row]
    assert len(btn_pairs) == 2 and btn_pairs[0][0] == "✅ Send to 2 Users", btn_pairs
    assert btn_pairs[1][0] == "❌ Cancel", btn_pairs
    nid = int(btn_pairs[0][1].split(":")[-1])
    cid = int(btn_pairs[1][1].split(":")[-1])
    assert nid == cid
    T._assert_button_rules(api.markups()[-1], "notice preview")
    db = DB()
    try:
        row = mn.get_notice(db, nid)
        assert row["status"] == "pending" and row["audience"] == "active" and int(row["duration_min"]) == 45
    finally:
        db.close()
    bot.handle(T._bot_cb(42, f"mnt:cancel:{nid}", first_name="Deizzen"))
    assert "Notice cancelled" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert mn.get_notice(db, nid)["status"] == "cancelled"
    finally:
        db.close()
    assert not _user_texts(api, 8401, "maintenance") and not _user_texts(api, 8402, "maintenance")

    # NOW send to Active Only (2 users). Ben hits a 429: sleep retry_after and retry once.
    bot.handle(T._bot_cb(42, "mnt", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "mnt:d:60", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "mnt:a:active", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "mnt:w:now", first_name="Deizzen"))
    txt = api.last_text()
    assert "🛠️ Maintenance starts now," in txt and "for about 60 minutes" in txt, txt
    assert "👥 Audience: Active Only (2 users)" in txt, txt
    send_btn = [b for row in api.markups()[-1]["inline_keyboard"] for b in row][0]
    assert send_btn["text"] == "✅ Send to 2 Users", send_btn
    nid2 = int(send_btn["callback_data"].split(":")[-1])

    orig_send = api.send_message
    flaky = {"fail_once": True}

    def flaky_send(chat_id, text, reply_markup=None, parse_mode="HTML"):
        if str(chat_id) == "8402" and flaky["fail_once"] and "maintenance" in text.lower():
            flaky["fail_once"] = False
            err = RuntimeError("telegram sendMessage HTTP 429")
            err.retry_after = 2
            raise err
        return orig_send(chat_id, text, reply_markup=reply_markup, parse_mode=parse_mode)

    sleeps = []
    with patch.object(api, "send_message", side_effect=flaky_send), \
         patch("time.sleep", side_effect=lambda s: sleeps.append(s)):
        bot.handle(T._bot_cb(42, f"mnt:send:{nid2}", first_name="Deizzen"))
    txt = api.last_text()
    assert "📬 DELIVERY REPORT" in txt, txt
    assert "✅ Sent: 2" in txt and "❌ Failed: 0" in txt, txt
    assert "👥 Audience: Active Only" in txt and "⏱️ Duration: 60 minutes" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert f"mnt:bo:{nid2}" in cbs and "mnt" in cbs and "m:main" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "delivery report")
    assert 2.0 in sleeps, ("retry_after sleep missing", sleeps)
    notice_txt = mn.notice_text(60)
    assert _user_texts(api, 8401, "Maintenance starts now") == [notice_txt]
    assert _user_texts(api, 8402, "Maintenance starts now") == [notice_txt]
    assert not _user_texts(api, 8403, "Maintenance starts now"), "Active Only must skip pending users"
    db = DB()
    try:
        row = mn.get_notice(db, nid2)
        assert row["status"] == "sent" and int(row["sent"]) == 2 and int(row["failed"]) == 0, row
        assert row["sent_at"], row
        dels = db.conn.execute(
            "SELECT tg_id, status FROM bot_maintenance_deliveries WHERE notice_id=? AND kind='notice' "
            "ORDER BY tg_id", (nid2,)).fetchall()
        assert [(int(r["tg_id"]), r["status"]) for r in dels] == [(8401, "sent"), (8402, "sent")], [dict(r) for r in dels]
    finally:
        db.close()
    # Tapping send again never sends a second copy.
    bot.handle(T._bot_cb(42, f"mnt:send:{nid2}", first_name="Deizzen"))
    assert "📬 DELIVERY REPORT" in api.last_text() and "✅ Sent: 2" in api.last_text()
    assert len(_user_texts(api, 8401, "Maintenance starts now")) == 1
    assert len(_user_texts(api, 8402, "Maintenance starts now")) == 1

    # NOW send to Everyone (3 users); Cid is unreachable -> report shows failed.
    bot.handle(T._bot_cb(42, "mnt", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "mnt:d:30", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "mnt:a:all", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "mnt:w:now", first_name="Deizzen"))
    txt = api.last_text()
    assert "👥 Audience: Everyone (3 users)" in txt, txt
    send_btn = [b for row in api.markups()[-1]["inline_keyboard"] for b in row][0]
    assert send_btn["text"] == "✅ Send to 3 Users", send_btn
    nid3 = int(send_btn["callback_data"].split(":")[-1])

    def partial_send(chat_id, text, reply_markup=None, parse_mode="HTML"):
        if str(chat_id) == "8403" and "maintenance" in text.lower():
            raise RuntimeError("Forbidden: bot was blocked by the user")
        return orig_send(chat_id, text, reply_markup=reply_markup, parse_mode=parse_mode)

    with patch.object(api, "send_message", side_effect=partial_send), \
         patch("time.sleep", side_effect=lambda s: None):
        bot.handle(T._bot_cb(42, f"mnt:send:{nid3}", first_name="Deizzen"))
    txt = api.last_text()
    assert "📬 DELIVERY REPORT" in txt, txt
    assert "✅ Sent: 2" in txt and "❌ Failed: 1" in txt, txt
    assert "👥 Audience: Everyone" in txt, txt
    db = DB()
    try:
        row = mn.get_notice(db, nid3)
        assert row["status"] == "sent" and int(row["sent"]) == 2 and int(row["failed"]) == 1, row
        fail = db.conn.execute(
            "SELECT tg_id, detail FROM bot_maintenance_deliveries WHERE notice_id=? AND status='failed'",
            (nid3,)).fetchall()
        assert len(fail) == 1 and int(fail[0]["tg_id"]) == 8403 and "Forbidden" in fail[0]["detail"]
    finally:
        db.close()
    # Notice home now offers "We're Back Online" and shows no scheduled notice.
    bot.handle(T._bot_cb(42, "mnt", first_name="Deizzen"))
    cbs = _cb_list(api.markups()[-1])
    assert f"mnt:bo:{nid3}" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "notice home with back online")

    # We're Back Online: preview, send to same audience, report, no duplicates.
    bot.handle(T._bot_cb(42, f"mnt:bo:{nid3}", first_name="Deizzen"))
    txt = api.last_text()
    assert "WE'RE BACK ONLINE" in txt and "We're Back Online!" in txt, txt
    assert "Send to 3 users?" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert f"mnt:bo:{nid3}:yes" in cbs and "mnt" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "back online confirm")
    with patch("time.sleep", side_effect=lambda s: None):
        bot.handle(T._bot_cb(42, f"mnt:bo:{nid3}:yes", first_name="Deizzen"))
    txt = api.last_text()
    assert "📬 BACK ONLINE REPORT" in txt and "✅ Sent: 3" in txt and "❌ Failed: 0" in txt, txt
    T._assert_button_rules(api.markups()[-1], "back online report")
    for tg in (8401, 8402, 8403):
        msgs = _user_texts(api, tg, "We're Back Online!")
        assert msgs == [mn.BACK_TEXT], (tg, msgs)
    db = DB()
    try:
        row = mn.get_notice(db, nid3)
        assert int(row["back_sent"]) == 2, row
    finally:
        db.close()
    bot.handle(T._bot_cb(42, f"mnt:bo:{nid3}:yes", first_name="Deizzen"))
    assert "already sent" in api.last_text(), api.last_text()
    for tg in (8401, 8402, 8403):
        assert len(_user_texts(api, tg, "We're Back Online!")) == 1, "back online must not be sent twice"

    # SCHEDULE: typed time, preview with the exact scheduled text, confirm, restart, tick.
    bot.handle(T._bot_cb(42, "mnt", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "mnt:d:30", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "mnt:a:all", first_name="Deizzen"))
    bot.handle(T._bot_cb(42, "mnt:w:sched", first_name="Deizzen"))
    txt = api.last_text()
    assert "SCHEDULE MAINTENANCE" in txt and "HH:MM" in txt, txt
    assert "mnt:when" in _cb_list(api.markups()[-1])
    T._assert_button_rules(api.markups()[-1], "schedule time prompt")
    for bad in ("25:00", "22:60", "abc", "2200"):
        bot.handle(T._bot_update(42, bad, first_name="Deizzen"))
        assert "Send the time as HH:MM" in api.last_text(), (bad, api.last_text())
    bot.handle(T._bot_update(42, "22:00", first_name="Deizzen"))
    txt = api.last_text()
    expected_preview = ("🛠️ Scheduled maintenance at 22:00,\n"
                        "for about 30 minutes. Your connection\n"
                        "may drop. Thank you for your patience 🙏")
    assert "📢 PREVIEW" in txt and expected_preview in txt, txt
    assert "👥 Audience: Everyone (3 users)" in txt, txt
    assert "🕒 Starts: " in txt and "22:00" in txt, txt
    send_btn = [b for row in api.markups()[-1]["inline_keyboard"] for b in row][0]
    assert send_btn["text"] == "✅ Send to 3 Users", send_btn
    nid4 = int(send_btn["callback_data"].split(":")[-1])
    T._assert_button_rules(api.markups()[-1], "scheduled preview")
    db = DB()
    try:
        row = mn.get_notice(db, nid4)
        assert row["status"] == "pending" and row["message"] == expected_preview, row
        start_at = mn._parse(row["start_at"])
        assert start_at is not None and (start_at - datetime.now(timezone.utc)).total_seconds() > 60
    finally:
        db.close()
    # Confirm -> scheduled (not sent yet).
    bot.handle(T._bot_cb(42, f"mnt:send:{nid4}", first_name="Deizzen"))
    txt = api.last_text()
    assert "NOTICE SCHEDULED" in txt and "Starts: " in txt and "30 minutes" in txt, txt
    assert "Everyone (3 users)" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert f"mnt:cancel:{nid4}" in cbs and "mnt" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "scheduled confirm screen")
    assert not _user_texts(api, 8401, "Scheduled maintenance"), "scheduled notice must wait"
    db = DB()
    try:
        assert mn.get_notice(db, nid4)["status"] == "scheduled"
    finally:
        db.close()
    # Home shows the scheduled notice with a cancel button.
    bot.handle(T._bot_cb(42, "mnt", first_name="Deizzen"))
    txt = api.last_text()
    assert "⏳ Scheduled:" in txt and "30 minutes" in txt, txt
    cbs = _cb_list(api.markups()[-1])
    assert f"mnt:cancel:{nid4}" in cbs, cbs
    T._assert_button_rules(api.markups()[-1], "notice home with scheduled notice")
    # A tick before the start time does nothing.
    assert bot._tick_maintenance_notices(now=start_at - timedelta(minutes=1)) == []
    assert not _user_texts(api, 8401, "Scheduled maintenance")
    # After a restart (new bot object), the due tick sends once and reports to admin.
    api_after = T._FakeTelegram()
    bot2 = T._make_bot(api_after)
    with patch("time.sleep", side_effect=lambda s: None):
        reps = bot2._tick_maintenance_notices(now=start_at + timedelta(seconds=5))
    assert len(reps) == 1 and reps[0].get("sent") == 3 and reps[0].get("failed") == 0, reps
    for tg in (8401, 8402, 8403):
        assert _user_texts(api_after, tg, "Scheduled maintenance at 22:00") == [expected_preview], tg
    admin_msgs = [t for c, t, _m in api_after.sent if str(c) == "42"]
    assert admin_msgs and "SCHEDULED NOTICE SENT" in admin_msgs[-1] and "✅ Sent: 3" in admin_msgs[-1], admin_msgs
    db = DB()
    try:
        row = mn.get_notice(db, nid4)
        assert row["status"] == "sent" and int(row["sent"]) == 3 and int(row["failed"]) == 0, row
    finally:
        db.close()
    # Another tick never sends a duplicate.
    with patch("time.sleep", side_effect=lambda s: None):
        assert bot2._tick_maintenance_notices(now=start_at + timedelta(minutes=2)) == []
    for tg in (8401, 8402, 8403):
        assert len(_user_texts(api_after, tg, "Scheduled maintenance at 22:00")) == 1
    # Admin gets the report screen buttons after a scheduled send.
    bot.handle(T._bot_cb(42, f"mnt:send:{nid4}", first_name="Deizzen"))
    assert "📬 DELIVERY REPORT" in api.last_text() and "✅ Sent: 3" in api.last_text()

    # Cancel a scheduled notice before it is due: nothing is sent.
    api2 = T._FakeTelegram()
    bot3 = T._make_bot(api2)
    bot3.handle(T._bot_cb(42, "mnt", first_name="Deizzen"))
    bot3.handle(T._bot_cb(42, "mnt:d:30", first_name="Deizzen"))
    bot3.handle(T._bot_cb(42, "mnt:a:active", first_name="Deizzen"))
    bot3.handle(T._bot_cb(42, "mnt:w:sched", first_name="Deizzen"))
    bot3.handle(T._bot_update(42, "23:30", first_name="Deizzen"))
    send_btn = [b for row in api2.markups()[-1]["inline_keyboard"] for b in row][0]
    nid5 = int(send_btn["callback_data"].split(":")[-1])
    bot3.handle(T._bot_cb(42, f"mnt:send:{nid5}", first_name="Deizzen"))
    assert "NOTICE SCHEDULED" in api2.last_text()
    db = DB()
    try:
        row = mn.get_notice(db, nid5)
        assert row["status"] == "scheduled"
        due_at = mn._parse(row["start_at"])
    finally:
        db.close()
    bot3.handle(T._bot_cb(42, f"mnt:cancel:{nid5}", first_name="Deizzen"))
    txt = api2.last_text()
    assert "Notice cancelled" in txt and "NOTICE SCHEDULED" not in txt, txt
    db = DB()
    try:
        assert mn.get_notice(db, nid5)["status"] == "cancelled"
    finally:
        db.close()
    with patch("time.sleep", side_effect=lambda s: None):
        assert bot3._tick_maintenance_notices(now=due_at + timedelta(minutes=1)) == []
    assert not _user_texts(api2, 8401, "Scheduled maintenance at 23:30")
    assert not _user_texts(api2, 8402, "Scheduled maintenance at 23:30")
    # Cancelling an already sent notice does nothing.
    bot3.handle(T._bot_cb(42, f"mnt:cancel:{nid4}", first_name="Deizzen"))
    assert "can no longer be cancelled" in api2.last_text(), api2.last_text()
    # Interrupted send resumes only the missing recipients after a restart.
    db = DB()
    try:
        nid6 = mn.create_notice(db, "all", mn._now(), 30, mn.notice_text(30))
        assert mn.claim(db, nid6, "pending", "sending")
        db.conn.execute(
            "INSERT INTO bot_maintenance_deliveries(notice_id, kind, tg_id, status, detail, sent_at) "
            "VALUES (?,?,?,?,?,?)",
            (nid6, "notice", 8401, "sent", "", mn._now()))
        db.conn.commit()
    finally:
        db.close()
    api3 = T._FakeTelegram()
    bot4 = T._make_bot(api3)
    with patch("time.sleep", side_effect=lambda s: None):
        reps = bot4._tick_maintenance_notices()
    assert len(reps) == 1 and reps[0].get("processed") == 2, reps
    assert not _user_texts(api3, 8401, "Maintenance starts now"), "already delivered user skipped"
    assert len(_user_texts(api3, 8402, "Maintenance starts now")) == 1
    assert len(_user_texts(api3, 8403, "Maintenance starts now")) == 1
    db = DB()
    try:
        row = mn.get_notice(db, nid6)
        assert row["status"] == "sent" and int(row["sent"]) == 3 and int(row["failed"]) == 0, row
    finally:
        db.close()
    _clear_notice_state()
    T._bot_clean_slate()
