#!/usr/bin/env python3
"""Deizzen Stack test suite — self-contained, no network, no root, no xray."""
import json
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

TEST_DIR = Path(tempfile.mkdtemp(prefix="deizzen-tests-"))
os.environ["DEIZZEN_DB_PATH"] = str(TEST_DIR / "test.db")
os.environ["DEIZZEN_XRAY_CONFIG"] = str(TEST_DIR / "xray.json")
os.environ["DEIZZEN_BACKUP_DIR"] = str(TEST_DIR / "backups")
os.environ["DEIZZEN_CONFIG_PATH"] = str(TEST_DIR / "stack.conf")

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lib"))

(TEST_DIR / "xray.json").write_text(json.dumps({
    "log": {"loglevel": "warning"},
    "inbounds": [
        {"protocol": "vless", "listen": "127.0.0.1", "port": 10001,
         "settings": {"clients": [], "decryption": "none"},
         "streamSettings": {"network": "ws", "wsSettings": {"path": "/vless"}}, "tag": "vless-ws"},
        {"protocol": "vmess", "listen": "127.0.0.1", "port": 10002,
         "settings": {"clients": []},
         "streamSettings": {"network": "ws", "wsSettings": {"path": "/vmess"}}, "tag": "vmess-ws"},
        {"protocol": "trojan", "listen": "127.0.0.1", "port": 10003,
         "settings": {"clients": []},
         "streamSettings": {"network": "ws", "wsSettings": {"path": "/trojan-ws"}}, "tag": "trojan-ws"},
    ],
    "outbounds": [{"protocol": "freedom", "tag": "direct"}],
}))
(TEST_DIR / "stack.conf").write_text("DOMAIN=test.example.com\nEMAIL=test@example.com\n")
(TEST_DIR / "backups").mkdir(parents=True, exist_ok=True)

PASS = 0
FAIL = 0
FAILED = []

def run(name, fn):
    global PASS, FAIL
    try:
        fn()
        print(f"  PASS  {name}")
        PASS += 1
    except AssertionError as e:
        print(f"  FAIL  {name}: {e}")
        FAIL += 1
        FAILED.append(name)
    except Exception as e:
        print(f"  ERROR {name}: {e}")
        traceback.print_exc()
        FAIL += 1
        FAILED.append(name)

def test_db_migrations():
    from stack.db import DB
    db = DB()
    versions = {r[0] for r in db.conn.execute("SELECT version FROM schema_migrations")}
    assert {1, 2, 3, 4, 5}.issubset(versions), f"missing: {versions}"
    db.close()
    db = DB()
    count = db.conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
    assert count == 5, f"expected 5 migrations, got {count}"
    db.close()

def test_config_validation():
    from stack.config_ui import validate
    assert validate("DOMAIN", "test.example.com") == "test.example.com"
    assert validate("EMAIL", "a@b.co") == "a@b.co"
    assert validate("SSH_WS_PORT", "80") == "80"
    assert validate("PUBLIC_IP", "1.2.3.4") == "1.2.3.4"
    for k, v in [("DOMAIN", "not a domain"), ("EMAIL", "bad"),
                 ("SSH_WS_PORT", "99999"), ("PUBLIC_IP", "1.2.3.999")]:
        try:
            validate(k, v)
            raise AssertionError(f"expected ValueError for {k}={v}")
        except ValueError:
            pass

def test_share_link():
    import base64
    from stack.xray_accounts import share_link
    v = share_link("vless", "alice", "00000000-0000-0000-0000-000000000000")
    assert v.startswith("vless://"), v
    assert "@test.example.com:443" in v
    assert "path=%2Fvless" in v
    assert v.endswith("#alice-vless")
    t = share_link("trojan", "bob", "abcdef123")
    assert t.startswith("trojan://") and t.endswith("#bob-trojan")
    m = share_link("vmess", "carol", "11111111-1111-1111-1111-111111111111")
    assert m.startswith("vmess://")
    dec = json.loads(base64.b64decode(m[8:]))
    assert dec["add"] == "test.example.com"
    assert dec["id"] == "11111111-1111-1111-1111-111111111111"

def test_vless_crud():
    from stack.db import DB
    from stack import xray_accounts as xa
    db = DB()
    info = xa.create_xray_account(db, "vless", "testuser", days=30)
    assert info["username"] == "testuser" and info["credential"]
    accts = xa.list_xray_accounts(db, protocol="vless")
    assert any(a["username"] == "testuser" for a in accts)
    cfg = json.loads(Path(os.environ["DEIZZEN_XRAY_CONFIG"]).read_text())
    vless_inb = next(i for i in cfg["inbounds"] if i["protocol"] == "vless")
    assert any(c["email"] == "testuser@vless" for c in vless_inb["settings"]["clients"])
    xa.renew_xray_account(db, "vless", "testuser", days=60)
    xa.delete_xray_account(db, "vless", "testuser")
    accts = xa.list_xray_accounts(db, protocol="vless", status="deleted")
    assert any(a["username"] == "testuser" for a in accts)
    db.close()

def test_multi_protocol_username():
    from stack.db import DB
    from stack import xray_accounts as xa
    db = DB()
    for proto in ("vless", "vmess", "trojan"):
        xa.create_xray_account(db, proto, "multi", days=30)
    for proto in ("vless", "vmess", "trojan"):
        accts = xa.list_xray_accounts(db, protocol=proto)
        assert any(a["username"] == "multi" for a in accts), f"{proto} missing multi"
    for proto in ("vless", "vmess", "trojan"):
        xa.delete_xray_account(db, proto, "multi")
    db.close()

def test_backup_roundtrip():
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import backup_manager as bm
    db = DB()
    xa.create_xray_account(db, "vless", "bkuser", days=30)
    db.close()
    r = bm.create_backup(notes="test")
    assert r["filename"].startswith("backup-")
    assert r["size_bytes"] > 0
    db = DB()
    db.conn.execute("DELETE FROM accounts")
    db.conn.commit()
    db.close()
    db = DB()
    assert db.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
    db.close()
    rr = bm.restore_backup(r["filename"], restart_services=False)
    assert len(rr["restored_files"]) > 0, f"no files restored: {rr}"
    db = DB()
    accts = list(db.conn.execute("SELECT username FROM accounts"))
    assert any(a["username"] == "bkuser" for a in accts), "bkuser missing after restore"
    db.close()

def test_audit_log():
    from stack.db import DB
    from stack import xray_accounts as xa
    db = DB()
    before = db.conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
    xa.create_xray_account(db, "vmess", "audituser", days=7)
    xa.delete_xray_account(db, "vmess", "audituser")
    after = db.conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
    assert after - before >= 2, f"expected >= 2 new ops, got {after - before}"
    rows = list(db.conn.execute("SELECT * FROM operations WHERE target='audituser'"))
    assert len(rows) >= 2
    db.close()

def test_users_grouping():
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import users as usr
    db = DB()
    xa.create_xray_account(db, "vless", "cust1", days=30)
    xa.create_xray_account(db, "vmess", "cust1", days=30)
    customers = usr.list_customers(db)
    cust = next((c for c in customers if c["username"] == "cust1"), None)
    assert cust is not None, "cust1 not in customer list"
    assert len(cust["accounts"]) == 2
    protos = {a["protocol"] for a in cust["accounts"]}
    assert protos == {"vless", "vmess"}
    db.close()



def test_auto_renew_column():
    from stack.db import DB
    db = DB()
    cols = [r[1] for r in db.conn.execute("PRAGMA table_info(accounts)")]
    assert "auto_renew" in cols, f"missing: {cols}"
    db.close()

def test_password_vault():
    from stack.db import DB
    db = DB()
    t = db.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='ssh_password_vault'").fetchone()
    assert t is not None, "ssh_password_vault missing"
    db.close()

def test_health_score():
    from stack.health import score, checks
    cs = checks()
    assert len(cs) > 0
    p, t, pct = score()
    assert 0 <= pct <= 100 and t == len(cs)



def test_banner_roundtrip():
    from stack import state, banner as bn
    from stack.xray_accounts import share_link
    old = state.load()
    try:
        bn.set_message("Hello from Deizzen")
        assert state.load().get("SERVER_MESSAGE") == "Hello from Deizzen"
        link = share_link("vless", "tester", "uuid-0000-0000-0000-000000000000")
        assert "Hello from Deizzen" in link, f"message not in link: {link[:100]}"
        bn.clear_message()
        assert "SERVER_MESSAGE" not in state.load()
    finally:
        state.save(old)

def test_domain_show():
    from stack.domain_ui import _resolve, _cert_info
    _resolve("nonexistent.invalid")
    ci = _cert_info("nonexistent.invalid")
    assert ci.get("exists") in (False, True)




def test_services_module():
    from stack.services_ui import MANAGED, FORBIDDEN_STOP, list_services, control
    assert len(MANAGED) >= 3, f"expected >=3 managed units, got {len(MANAGED)}"
    assert "ssh" in FORBIDDEN_STOP
    # list_services should not crash even if systemctl returns unknown units
    rows = list_services()
    assert isinstance(rows, list) and len(rows) == len(MANAGED)
    # control on forbidden unit should raise
    try:
        control("ssh", "stop")
        raise AssertionError("stop ssh should have raised")
    except ValueError:
        pass

def test_services_has_timers():
    from stack.services_ui import MANAGED
    units = [u for u, _ in MANAGED]
    assert "xray" in units
    assert "nginx" in units
    assert any("expiry.timer" in u for u in units)
    assert any("bandwidth.timer" in u for u in units)




def test_speedtest_parse():
    from stack.speedtest_ui import _parse
    sample = """
Ping: 25.174 ms
Download: 98.70 Mbit/s
Upload: 45.32 Mbit/s
Share results: http://www.speedtest.net/my-result/123456789
"""
    r = _parse(sample)
    assert r["ping_ms"] == 25.174
    assert r["download_mbps"] == 98.70
    assert r["upload_mbps"] == 45.32
    assert "speedtest.net" in (r["result_url"] or "")

def test_limits_module():
    from stack import limits as lm
    st = lm.status()
    assert "iface" in st and "tc_available" in st
    try:
        lm.apply_ssh_limit("nonexistent_user_xyz", 1000)
        raise AssertionError("should have raised")
    except (ValueError, RuntimeError):
        pass

def test_more_menu_extended():
    from stack import ui
    keys = [m[3] for m in ui.MORE_MENU]
    assert "speedtest" in keys
    assert "limit" in keys
    assert ui.MORE_MENU[-1][3] == "back"
    assert ui.MORE_MENU[-1][0] == "22"

def test_rate_limit_column():
    from stack.db import DB
    db = DB()
    cols = [r[1] for r in db.conn.execute("PRAGMA table_info(accounts)")]
    assert "rate_limit_kbps" in cols, f"missing: {cols}"
    db.close()




def test_payload_verbs_config():
    from stack import state
    from stack.ssh_http import _verbs, _load_payload_config
    old = state.load()
    try:
        cfg = dict(old)
        cfg["PAYLOAD_EXTRA_VERBS"] = "FOO,BAR"
        state.save(cfg)
        vs = _verbs()
        assert b"FOO " in vs, f"FOO missing: {vs}"
        assert b"BAR " in vs
        extra, _ = _load_payload_config()
        assert b"FOO" in [x.upper().strip() for x in extra]
    finally:
        state.save(old)

def test_payload_hosts_config():
    from stack import state
    from stack.ssh_http import _allowed_hosts
    old = state.load()
    try:
        cfg = dict(old)
        cfg["PAYLOAD_ALLOWED_HOSTS"] = "login.skytrix.co.ke,fake.host"
        state.save(cfg)
        hs = _allowed_hosts()
        assert "login.skytrix.co.ke" in hs
        assert "fake.host" in hs
    finally:
        state.save(old)

def test_switch_response_with_ws_key():
    from stack.ssh_http import _switch_response
    hdrs = {"sec-websocket-key": "dGhlIHNhbXBsZSBub25jZQ=="}
    r = _switch_response(hdrs)
    assert b"101 Switching Protocols" in r
    assert b"Sec-WebSocket-Accept" in r
    # RFC 6455 example: for that key the accept is s3pPLMBiTxaQ9kYGzzhZRbK+xOo=
    assert b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo=" in r, f"wrong accept: {r}"

def test_switch_response_no_key():
    from stack.ssh_http import _switch_response
    r = _switch_response({})
    assert b"101 Switching Protocols" in r
    assert b"Sec-WebSocket-Accept" not in r

def test_header_end_crlf_and_lf():
    from stack.ssh_http import _header_end
    h, e = _header_end(b"GET / HTTP/1.1\r\nHost: x\r\n\r\nBODY")
    assert h == b"GET / HTTP/1.1\r\nHost: x"
    assert e == b"BODY"
    h2, e2 = _header_end(b"GET / HTTP/1.1\nHost: x\n\nBODY")
    assert h2 == b"GET / HTTP/1.1\nHost: x"
    assert e2 == b"BODY"
    h3, e3 = _header_end(b"incomplete")
    assert h3 is None and e3 is None


def main():
    print(f"Test dir: {TEST_DIR}")
    print()
    print("=== Deizzen Stack test suite ===")
    run("db_migrations", test_db_migrations)
    run("config_validation", test_config_validation)
    run("share_link", test_share_link)
    run("vless_crud", test_vless_crud)
    run("multi_protocol_username", test_multi_protocol_username)
    run("backup_roundtrip", test_backup_roundtrip)
    run("audit_log", test_audit_log)
    run("users_grouping", test_users_grouping)
    run("auto_renew_column", test_auto_renew_column)
    run("password_vault", test_password_vault)
    run("health_score", test_health_score)
    run("banner_roundtrip", test_banner_roundtrip)
    run("domain_show", test_domain_show)
    run("services_module", test_services_module)
    run("services_has_timers", test_services_has_timers)
    run("speedtest_parse", test_speedtest_parse)
    run("limits_module", test_limits_module)
    run("more_menu_extended", test_more_menu_extended)
    run("rate_limit_column", test_rate_limit_column)
    run("payload_verbs_config", test_payload_verbs_config)
    run("payload_hosts_config", test_payload_hosts_config)
    run("switch_response_with_ws_key", test_switch_response_with_ws_key)
    run("switch_response_no_key", test_switch_response_no_key)
    run("header_end_crlf_and_lf", test_header_end_crlf_and_lf)
    print()
    print(f"Result: {PASS} passed, {FAIL} failed")
    if FAILED:
        print(f"Failed: {', '.join(FAILED)}")
    return 0 if FAIL == 0 else 1

if __name__ == "__main__":
    rc = main()
    try:
        shutil.rmtree(TEST_DIR, ignore_errors=True)
    except Exception:
        pass
    sys.exit(rc)
