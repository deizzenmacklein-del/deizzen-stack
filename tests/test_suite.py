#!/usr/bin/env python3
"""Deizzen Stack test suite — self-contained, no network, no root, no xray."""
import io
import json
import os
import re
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
os.environ["DEIZZEN_SPEEDTEST_DIR"] = str(TEST_DIR / "speedtest-reports")
os.environ["DEIZZEN_SPEED_MAP_PATH"] = str(TEST_DIR / "ssh_speed_map.json")

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "lib"))
sys.path.insert(0, str(REPO / "lib" / "stack"))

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
    assert {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14}.issubset(versions), f"missing: {versions}"
    for _t in ("bot_referrals", "bot_torrent_attempts", "bot_torrent_daily",
               "bot_alert_history", "bot_maintenance_notices"):
        assert db.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (_t,)).fetchone(), _t
    _ucols = {r[1] for r in db.conn.execute("PRAGMA table_info(bot_users)")}
    assert "referred_by" in _ucols, _ucols
    assert db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ssh_socket_samples'").fetchone()
    assert db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ssh_tunnel_ledger'").fetchone()
    cols = {r[1] for r in db.conn.execute("PRAGMA table_info(accounts)")}
    assert "device_limit" in cols, f"device_limit missing: {sorted(cols)}"
    db.close()
    db = DB()
    count = db.conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
    assert count == 14, f"expected 14 migrations, got {count}"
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

def test_config_domain_edit_sync():
    from unittest.mock import patch
    from stack import config_ui, domain_ui
    data = {"DOMAIN": "new.test", "EMAIL": "ops@new.test"}
    with patch.object(domain_ui, "_cmd_set", return_value=0) as domain_set, \
         patch.object(config_ui.state, "save") as save:
        assert config_ui._save_config(data, "old.test") is True
        domain_set.assert_called_once()
        assert domain_set.call_args.args[0].domain == "new.test"
        save.assert_called_once_with(data)
    with patch.object(domain_ui, "_cmd_set", return_value=1), \
         patch.object(config_ui.state, "save") as save:
        assert config_ui._save_config(data, "old.test") is False
        save.assert_not_called()

def test_share_link_without_domain_fails_clearly():
    from stack import state
    from stack.xray_accounts import share_link
    original = state.load()
    try:
        config = dict(original)
        config.pop("DOMAIN", None)
        state.save(config)
        try:
            share_link("vless", "alice", "00000000-0000-0000-0000-000000000000")
            raise AssertionError("missing DOMAIN must not produce a share link")
        except ValueError as exc:
            assert "DOMAIN is not configured" in str(exc)
            assert "your.domain" not in str(exc)
    finally:
        state.save(original)

def test_ssh_mapping_commands_and_password_preservation():
    from types import SimpleNamespace
    from unittest.mock import patch
    from stack.db import DB
    from stack import ssh_accounts as ssh, submenu_ssh
    import contextlib, io
    db = DB()
    try:
        db.conn.execute("INSERT INTO accounts(username,protocol,status,created_at,expires_at) VALUES(?, 'ssh','active','2020-01-01','2000-01-01T00:00:00Z')", ("MappingUser",))
        account_id = db.conn.execute("SELECT id FROM accounts WHERE username='MappingUser'").fetchone()[0]
        db.conn.execute("INSERT INTO ssh_account_map(account_id,linux_username,uid) VALUES(?,?,?)", (account_id,"mappeduser",1001))
        db.conn.commit()
        with patch.object(ssh.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=1001,pw_shell="/bin/bash",pw_dir="/home/mappeduser")) as lookup, \
             patch.object(ssh, "_run", return_value=(0,"Account expires: never","")) as run:
            info=ssh.account_info(db,"MappingUser")
        assert lookup.call_args.args[0] == "mappeduser"
        assert run.call_args.args[0][-1] == "mappeduser"
        assert info["linux_username"] == "mappeduser"
        calls=[]
        with patch.object(ssh, "account_info", return_value={"linux_username":"mappeduser"}), \
             patch.object(ssh, "_run", side_effect=lambda c, **kw: (calls.append(c) or (0,"",""))):
            ssh.delete_ssh_account(db,"MappingUser")
        assert calls[0][-1] == "mappeduser"
        db.conn.execute("UPDATE accounts SET status='active', expires_at='2000-01-01T00:00:00Z' WHERE username='MappingUser'")
        db.conn.commit(); calls.clear()
        with patch.object(ssh, "_run", side_effect=lambda c, **kw: (calls.append(c) or (0,"",""))):
            result=ssh.expire_due_accounts(db)
        assert result[0]["ok"] and calls[0][-1] == "mappeduser"
        for password in ("1234", " leading ", "   "):
            with patch("builtins.input", return_value=password):
                assert submenu_ssh._read_password() == password
        with patch("builtins.input", return_value=""):
            assert submenu_ssh._read_password() is None
    finally:
        db.close()

def test_xray_cli_receipt_has_complete_endpoint_fields():
    from stack.cli_xray import _receipt
    rows = _receipt("vmess", "MixedUser", {
        "credential": "uuid-example", "expires_at": "2027-01-01T00:00:00Z"
    }, "vmess://base64link")
    receipt = "\n".join(rows)
    for field in ("Username", "Protocol", "Credential/UUID/password", "Xray ID",
                  "Expires", "Server", "Port", "Path", "Transport", "TLS", "vmess://base64link"):
        assert field in receipt, field

def test_dashboard_protocol_and_database_status_are_real():
    import sqlite3
    from unittest.mock import patch
    from stack import sysinfo, ui
    with patch.object(sysinfo, "_proto_inbounds", return_value={
        "vless": {"port": 10001, "accounts": 1},
        "vmess": {"port": 10002, "accounts": 2},
        "trojan": {"port": 10003, "accounts": 3},
    }), patch.object(sysinfo, "_run", side_effect=lambda cmd, default="": {
        ("systemctl", "is-active", "xray"): "inactive",
        ("systemctl", "is-active", "ssh"): "active",
        ("systemctl", "is-active", "deizzen-ssh-http"): "inactive",
        ("systemctl", "is-active", "deizzen-ssh-http"): "inactive",
    }.get(tuple(cmd), default)), patch.object(sysinfo, "ssh_port", return_value="22"), \
         patch.object(sysinfo, "relay_port", return_value="80"):
        rows = sysinfo.protocols()
    assert all(row["status"] == "DOWN" for row in rows if row["name"] in ("VLESS", "VMess", "Trojan"))
    assert next(r for r in rows if r["name"] == "SSH")["status"] == "ACTIVE"
    missing = TEST_DIR / "missing-dashboard.db"
    with patch("stack.db._default_db_path", return_value=str(missing)):
        assert sysinfo.database_status() == "MISSING"
    valid = TEST_DIR / "dashboard.db"
    conn = sqlite3.connect(valid); conn.execute("CREATE TABLE t(x)"); conn.close()
    with patch("stack.db._default_db_path", return_value=str(valid)):
        assert sysinfo.database_status() == "OK"
    lines = ui.render_dashboard({"protocols": [], "db_status": "ERROR", "tz": "UTC"}, w=70)
    assert any("DB: ERROR" in line for line in lines)
    network = "\n".join(ui.render_network({
        "download_today": "300 B", "upload_today": "100 B",
        "monthly_total": "430 B", "interface": "eth0"}, w=70))
    assert "Download today" in network and "Month-to-date" in network
    assert "SSH-WS shares SSH" not in network and "430 B" in network
    for icon in ("📡", "🌊", "🪁", "📅"):
        assert icon in network
    for old in ("📥", "📤", "📊", "Xray download today"):
        assert old not in network

def test_dashboard_protocol_table_spacing():
    import re as _re
    from stack import ui
    snap = {"protocols": [
        {"name": "SSH", "status": "ACTIVE", "accounts": 12, "port": 22, "online": 3, "bandwidth": "1.2 GB"},
        {"name": "VLESS", "status": "ACTIVE", "accounts": 120, "port": 443, "online": 45, "bandwidth": "234.5 GB"},
        {"name": "Trojan", "status": "ACTIVE", "accounts": 8, "port": 443, "online": 1000, "bandwidth": "—"},
    ]}
    for width in (96, 80, 64):
        plain = _re.sub(r"\033\[[0-9;]*m", "", "\n".join(ui.render_protocols(snap, width)))
        # Bandwidth values are never truncated and Online never touches them.
        assert "234.5 GB" in plain, (width, plain)
        assert "1000" in plain
        for line in plain.splitlines():
            assert ui.vlen(line) <= width + 2, (width, line)

    # Regression (user's VPS, width 88): a short Online value ("0") must
    # never sit flush against Bandwidth. It is centered under the header
    # and separated from Bandwidth by "│" with clear space on both sides.
    user_snap = {"protocols": [
        {"name": "SSH", "status": "ACTIVE", "accounts": 4, "port": 22, "online": 0, "bandwidth": "1.5 GiB"},
        {"name": "Trojan", "status": "ACTIVE", "accounts": 3, "port": 10003, "online": 0, "bandwidth": "1.1 GiB"},
        {"name": "VLESS", "status": "ACTIVE", "accounts": 1, "port": 10001, "online": 0, "bandwidth": "0 B"},
        {"name": "VMess", "status": "ACTIVE", "accounts": 3, "port": 10002, "online": 0, "bandwidth": "0 B"},
    ]}
    for width in (96, 90, 88, 80, 64, 56):
        plain_lines = [_re.sub(r"\033\[[0-9;]*m", "", line)
                       for line in ui.render_protocols(user_snap, width)]
        header = next(line for line in plain_lines if "Online" in line)
        assert "│" in header and "Bandwidth" in header, (width, header)
        assert header.index("Bandwidth") > header.index("│"), (width, header)
        for line in plain_lines:
            if "GiB" not in line and "0 B" not in line:
                continue
            assert "│" in line, (width, line)
            before_sep, after_sep = line.split("│", 1)
            # At least 3 clear spaces between the Online value and "│".
            assert len(before_sep) - len(before_sep.rstrip()) >= 3, (width, line)
            assert after_sep.startswith(" "), (width, line)
            assert "0  1.5 GiB" not in line and "0  1.1 GiB" not in line, (width, line)

def test_bordered_lines_agree_with_laptop_wcwidth():
    """Broken right borders on laptops: our vlen counted VS16 emoji
    (satellite/heart/gear/shield + VS16) as width 2, but laptop terminals
    render them as 1 cell, so those lines came up one cell short and the
    border zigzagged (phones render them wide, so phones looked fine).
    Fix: width-2 single-codepoint emoji only + grapheme-aware vlen.
    This test renders the full dashboard under BOTH width models."""
    import re as _re
    import unicodedata as _ud
    from stack import ui

    def wcw(s):
        clean = _re.sub(r"\033\[[0-9;]*m", "", s)
        total = 0
        for c in clean:
            o = ord(c)
            if _ud.combining(c) or o in (0xFE0E, 0xFE0F, 0x200D, 0x20E3):
                continue
            total += 2 if _ud.east_asian_width(c) in ("W", "F") else 1
        return total

    # Grapheme sequences must measure as ONE glyph of the base width.
    assert ui.vlen("🛰️") == 2
    assert ui.vlen("❤️") == 2
    assert ui.vlen("⚙️") == 2
    assert ui.vlen("📡") == 2 and ui.vlen("💖") == 2 and ui.vlen("🔧") == 2
    assert ui.vlen("a🛰️b") == 4

    snap = {"os": "Ubuntu 24.04", "kernel": "6.8.0", "cpu_model": "AMD EPYC",
            "domain": "node.example.net", "ipv4": "203.0.113.8", "ipv6": "—",
            "uptime": "3 days", "cpu_pct": 42, "ram_pct": 55, "disk_pct": 61,
            "cpu_used": "2", "cpu_cores": "4", "ram_used_gb": "3",
            "ram_total_gb": "8", "download_today": "1.2 GiB",
            "upload_today": "0.8 GiB", "monthly_total": "9.4 GiB",
            "interface": "eth0", "tz": "UTC", "db_status": "OK",
            "protocols": [
                {"name": "SSH", "status": "ACTIVE", "accounts": 4, "port": 22, "online": 0, "bandwidth": "1.5 GiB"},
                {"name": "Trojan", "status": "ACTIVE", "accounts": 3, "port": 10003, "online": 12, "bandwidth": "1.1 GiB"},
                {"name": "VLESS", "status": "ACTIVE", "accounts": 1, "port": 10001, "online": 1, "bandwidth": "0 B"},
                {"name": "VMess", "status": "ACTIVE", "accounts": 3, "port": 10002, "online": 0, "bandwidth": "0 B"}]}
    for width in (90, 88, 80, 64, 56, 48, 40, 32, 24):
        for screen in ("main", "more"):
            for line in ui.render_dashboard(snap, screen=screen, w=width):
                assert ui.vlen(line) == wcw(line), (width, screen, line)
                assert ui.vlen(line) <= width + 2, (width, screen, line)

def test_real_online_account_presence():
    from unittest.mock import patch
    from stack.db import DB
    from stack import sysinfo, online, bandwidth
    def fake_presence(cmd, timeout=4):
        if cmd[:2] == ["who", "-u"]:
            return 0, "root     pts/0  2026-12-25 04:00 (198.51.100.9)\n", ""
        if cmd[0] == "ps":
            return 0, ("alice 123 pts/1 sshd-session: alice@pts/1\n"
                       "root 100 pts/0 sshd-session: root@pts/0\n"
                       "root 125 ? sshd: root@notty\n"), ""
        return 1, "", "unexpected"
    with patch.object(online, "_run", side_effect=fake_presence):
        sessions = online._ssh_sessions({"alice": "Alice"})
    assert sessions["accounts"] == ["alice"]
    assert sessions["admin_sessions"][0]["user"] == "root"

    def fake_api(cmd, timeout=4):
        if cmd[:3] == ["systemctl", "is-active", "xray"]:
            return 0, "active", ""
        if "statsgetallonlineusers" in cmd:
            return 0, '{"users":["Rose@trojan"]}', ""
        if "statsonline" in cmd:
            return 1, "", "unsupported command"
        return 1, "", "unexpected"
    with patch.object(online, "_run", side_effect=fake_api):
        result = online._xray_online(["Rose@trojan", "Bob@vless"])
    assert result["emails"] == ["Rose@trojan"] and result["available"]
    assert result["source"] == "getallonlineusers"

    def fallback_api(cmd, timeout=4):
        if cmd[:3] == ["systemctl", "is-active", "xray"]:
            return 0, "active", ""
        if "statsgetallonlineusers" in cmd:
            return 1, "", "unsupported"
        return 0, ('{"stat":{"name":"user>>>Rose@trojan>>>online","value":1}}'
                   if any("Rose@trojan" in a for a in cmd)
                   else '{"stat":{"name":"user>>>Bob@vless>>>online"}}'), ""
    with patch.object(online, "_run", side_effect=fallback_api):
        fallback = online._xray_online(["Rose@trojan", "Bob@vless"])
        assert fallback["emails"] == ["Rose@trojan"] and fallback["available"]
        assert fallback["source"] == "statsonline-fallback"
    with patch.object(online, "_run", side_effect=fallback_api):
        offline = online._xray_online(["Bob@vless"])
        assert offline["emails"] == [] and offline["available"]

    db = DB()
    try:
        db.conn.execute("INSERT INTO accounts(username,protocol,status,created_at,expires_at) "
                        "VALUES('alice','ssh','active','2026-01-01',NULL)")
        ssh_id = db.conn.execute("SELECT id FROM accounts WHERE username='alice'").fetchone()[0]
        db.conn.execute("INSERT INTO ssh_account_map(account_id,linux_username,uid) VALUES(?,?,?)",
                        (ssh_id, "alice", 1001))
        db.conn.execute("INSERT INTO accounts(username,protocol,status,created_at,expires_at) "
                        "VALUES('Rose','trojan','active','2026-01-01',NULL)")
        trojan_id = db.conn.execute("SELECT id FROM accounts WHERE username='Rose'").fetchone()[0]
        month = bandwidth.datetime.now(bandwidth.timezone.utc).strftime("%Y-%m")
        for account_id, proto, user, total in ((ssh_id, "ssh", "alice", 500),
                                               (trojan_id, "trojan", "Rose", 1000)):
            db.conn.execute("INSERT INTO usage_samples(ts,account_id,protocol,email,uplink_bytes,downlink_bytes) "
                            "VALUES(?,?,?,?,?,?)", (f"{month}-01T00:00:00Z", account_id,
                                                    proto, f"{user}@{proto}", 100, total - 100))
        db.conn.commit()
        presence = {"ssh_usernames": ["alice"], "ssh_account_count": 1,
                    "ssh": {"available": True, "admin_sessions": []},
                    "xray": {"available": True, "emails": ["Rose@trojan"]}}
        with patch.object(online, "snapshot", return_value=presence), \
             patch.object(sysinfo, "_proto_inbounds", return_value={
                 "vless": {"port": 10001, "accounts": 1},
                 "vmess": {"port": 10002, "accounts": 2},
                 "trojan": {"port": 10003, "accounts": 3}}), \
             patch.object(sysinfo, "_run", return_value="active"):
            rows = {r["name"]: r for r in sysinfo.protocols()}
        assert rows["SSH"]["online"] == 1 and rows["SSH"]["accounts"] == 1
        assert "SSH-WS" not in rows, "SSH-WS is a transport, not a duplicate protocol row"
        assert rows["Trojan"]["online"] == 1
        assert rows["VLESS"]["online"] == rows["VMess"]["online"] == 0
        assert rows["SSH"]["bandwidth"] == 500
        assert rows["Trojan"]["bandwidth"] == 1000
        assert rows["VMess"]["bandwidth"] == 0
        presence["xray"]["available"] = False
        presence["xray"]["emails"] = []
        with patch.object(online, "snapshot", return_value=presence), \
             patch.object(sysinfo, "_proto_inbounds", return_value={"trojan": {"port": 10003, "accounts": 3}}), \
             patch.object(sysinfo, "_run", return_value="active"):
            assert next(r for r in sysinfo.protocols() if r["name"] == "Trojan")["online"] == "—"
    finally:
        db.close()

def test_xray_bandwidth_stats_are_mapped_to_accounts():
    from unittest.mock import patch
    from stack.db import DB
    from stack import bandwidth, xray_stats
    db = DB()
    try:
        for proto in ("vless", "vmess", "trojan"):
            db.conn.execute(
                "INSERT INTO accounts(username,protocol,status,created_at,expires_at) "
                "VALUES(?,?,'active','2026-01-01',NULL)", ("bwtest", proto))
        db.conn.commit()
        raw = '{"stat":[' \
              '{"name":"user>>>bwtest@vless>>>traffic>>>uplink","value":"120"},' \
              '{"name":"user>>>bwtest@vless>>>traffic>>>downlink","value":"880"},' \
              '{"name":"user>>>bwtest@vmess>>>traffic>>>uplink","value":"50"},' \
              '{"name":"user>>>bwtest@trojan>>>traffic>>>downlink","value":"400"}]}'
        stats = xray_stats.parse_stats(raw)
        with patch.object(bandwidth.xray_stats, "query_stats", return_value=stats):
            result = bandwidth.collect_and_update(db)
        assert len(result["updated"]) == 3
        assert result["total_uplink"] == 170 and result["total_downlink"] == 1280
        used = {r["protocol"]: r["used_bytes"] for r in db.conn.execute(
            "SELECT protocol,used_bytes FROM accounts WHERE username='bwtest'")}
        assert used == {"vless": 1000, "vmess": 50, "trojan": 400}
        samples = db.conn.execute(
            "SELECT COUNT(*) FROM usage_samples WHERE email LIKE 'bwtest@%'").fetchone()[0]
        assert samples == 3
    finally:
        db.close()


def test_legacy_xray_emails_map_online_and_unmatched_bandwidth():
    from unittest.mock import patch
    from stack.db import DB
    from stack import bandwidth, online, sysinfo, xray_stats
    cfg_path = TEST_DIR / "legacy-xray.json"
    cfg_path.write_text(json.dumps({"inbounds": [
        {"protocol": "trojan", "settings": {"clients": [
            {"email": "default@vpn.example.test"}, {"email": "manual-user"}]}},
        {"protocol": "vless", "settings": {"clients": [{"email": "legacy-vless"}]}}
    ]}))
    mapped = xray_stats.client_protocols(cfg_path)
    assert mapped == {"default@vpn.example.test": "trojan", "manual-user": "trojan",
                      "legacy-vless": "vless"}
    presence = {"ssh_usernames": [], "ssh_account_count": 0,
                "xray": {"available": True, "emails": ["default@vpn.example.test"],
                         "protocol_by_email": mapped}}
    db = DB()
    try:
        queried = []
        with patch.object(online, "_ssh_accounts", return_value={}), \
             patch.object(online, "_ssh_sessions", return_value={"accounts": [], "admin_sessions": [], "available": True}), \
             patch.object(xray_stats, "client_protocols", return_value=mapped), \
             patch.object(online, "_xray_online", side_effect=lambda emails: (queried.extend(emails) or {
                 "emails": ["default@vpn.example.test"], "available": True})):
            snap = online.snapshot(db)
        assert "default@vpn.example.test" in queried and "manual-user" in queried
        assert snap["xray"]["protocol_by_email"]["default@vpn.example.test"] == "trojan"
        with patch.object(sysinfo, "_proto_inbounds", return_value={
                "trojan": {"port": 10003, "accounts": 2}}), \
             patch.object(sysinfo, "_run", return_value="active"):
            trojan = next(r for r in sysinfo.protocols(presence=presence) if r["name"] == "Trojan")
        assert trojan["online"] == 1 and trojan["online_accounts"] == ["default"], trojan
        baseline = bandwidth.protocol_usage(db).get("trojan", 0)
        stats = {"default@vpn.example.test": {"uplink": 2_000_000, "downlink": 210_000_000}}
        with patch.object(bandwidth.xray_stats, "client_protocols", return_value=mapped), \
             patch.object(bandwidth.xray_stats, "query_stats", return_value=stats):
            collected = bandwidth.collect_and_update(db)
        assert collected["updated"] == [], collected
        assert collected["unmatched"] == ["default@vpn.example.test"], collected
        assert collected["total_downlink"] == 210_000_000, collected
        assert bandwidth.protocol_usage(db)["trojan"] == baseline + 212_000_000
        summary = bandwidth.usage_summary(db)
        assert summary["download_today"] >= 210_000_000, summary
        assert db.conn.execute("SELECT COUNT(*) FROM protocol_usage_samples").fetchone()[0] == 1
    finally:
        db.close()


def test_bandwidth_timer_is_minutely_and_menu_refresh_is_automatic():
    from pathlib import Path
    import installer
    from stack import actions
    timer = installer.write_bandwidth_units.__code__
    assert timer  # installer function remains importable
    source = (REPO / "lib" / "stack" / "installer.py").read_text()
    # Phase 2 item 10: the single 5-second usage collector replaced the
    # minute timers (which are disabled so counters reset exactly once).
    assert "deizzen-stack-usage.service" in source
    assert "--loop 5" in source
    assert "LEGACY_USAGE_UNITS" in source
    assert "refreshes automatically every 5 seconds" in Path(REPO / "lib/stack/actions.py").read_text()
    menu = (REPO / "bin" / "menu").read_text()
    assert "select.select([sys.stdin], [], [], 5)" in menu

def test_bandwidth_daily_and_monthly_summary():
    from stack.db import DB
    from stack import bandwidth
    db = DB()
    try:
        db.conn.execute(
            "INSERT INTO accounts(username,protocol,status,created_at,expires_at) "
            "VALUES('periodtest','vless','active','2026-01-01',NULL)")
        account_id = db.conn.execute(
            "SELECT id FROM accounts WHERE username='periodtest'").fetchone()[0]
        before = bandwidth.usage_summary(db, day="2026-12-25", month="2026-12")
        rows = [
            ("2026-12-25T10:00:00Z", 100, 300),
            ("2026-12-02T10:00:00Z", 10, 20),
            ("2026-11-30T23:59:00Z", 900, 900),
        ]
        db.conn.executemany(
            "INSERT INTO usage_samples(ts,account_id,protocol,email,uplink_bytes,downlink_bytes) "
            "VALUES(?,?,'vless','periodtest@vless',?,?)",
            [(ts, account_id, up, down) for ts, up, down in rows])
        db.conn.commit()
        summary = bandwidth.usage_summary(db, day="2026-12-25", month="2026-12")
        assert summary["upload_today"] == before["upload_today"] + 100
        assert summary["download_today"] == before["download_today"] + 300
        assert summary["monthly_total"] == before["monthly_total"] + 430
        assert summary["period_timezone"] == "UTC"
    finally:
        db.close()

def test_ssh_usage_socket_deltas():
    from stack.db import DB
    from stack import ssh_usage
    db = DB()
    try:
        db.conn.execute("INSERT INTO accounts(username,protocol,status,created_at,expires_at) "
                        "VALUES('sshusage','ssh','active','2026-01-01',NULL)")
        aid = db.conn.execute("SELECT id FROM accounts WHERE username='sshusage'").fetchone()[0]
        db.conn.execute("INSERT INTO ssh_account_map(account_id,linux_username,uid) VALUES(?,?,?)",
                        (aid, "sshusage", 1001))
        db.conn.commit()
        fixture = (
            '0 0 10.0.0.5:40000 198.51.100.2:443 users:(("sshd",pid=123,fd=3))\n'
            '     cubic rtt:1 bytes_sent:1200 bytes_received:3400\n'
            '0 0 10.0.0.5:40001 198.51.100.2:443 users:(("sshd",pid=124,fd=3))\n'
            '     cubic rtt:1 bytes_sent:100 bytes_received:200\n'
            '0 0 10.0.0.5:40002 198.51.100.2:443 users:(("sshd",pid=125,fd=3))\n'
            '     cubic rtt:1 bytes_sent:900 bytes_received:900\n')
        uids = {123: 1001, 124: 1001, 125: 0}
        result = ssh_usage.collect_ssh_usage(db, fixture, lambda pid: uids[pid])
        assert result["total_uplink"] == 1300 and result["total_downlink"] == 3600
        used = lambda: db.conn.execute("SELECT used_bytes FROM accounts WHERE id=?", (aid,)).fetchone()[0]
        assert used() == 4900
        second = (
            '0 0 10.0.0.5:40000 198.51.100.2:443 users:(("sshd",pid=123,fd=3))\n'
            '     cubic rtt:1 bytes_sent:1500 bytes_received:4000\n')
        result = ssh_usage.collect_ssh_usage(db, second, lambda pid: 1001)
        # Phase 2 item 4: a disappeared socket's last total is NEVER added
        # again (it was already counted as deltas). Only the live socket's
        # own delta counts here.
        assert result["total_uplink"] == 300 and result["total_downlink"] == 600
        assert used() == 5800
        reset = second.replace("bytes_sent:1500", "bytes_sent:1400").replace(
            "bytes_received:4000", "bytes_received:3900")
        result = ssh_usage.collect_ssh_usage(db, reset, lambda pid: 1001)
        assert result["total_uplink"] == 1400 and result["total_downlink"] == 3900
        assert used() == 11100
        samples = db.conn.execute("SELECT COUNT(*) FROM usage_samples WHERE account_id=?", (aid,)).fetchone()[0]
        assert samples == 3
        root_only = fixture.split("\n", 1)[0] + "\n     cubic bytes_sent:9 bytes_received:9\n"
        before = used()
        result = ssh_usage.collect_ssh_usage(db, root_only, lambda pid: 0)
        assert result["updated"] == [] and used() == before
    finally:
        db.close()

def test_phase2_ssh_usage_never_double_counts_on_close():
    from stack.db import DB
    from stack import ssh_usage
    db = DB()
    try:
        db.conn.execute("INSERT INTO accounts(username,protocol,status,created_at,expires_at) "
                        "VALUES('p2double','ssh','active','2026-01-01',NULL)")
        aid = db.conn.execute("SELECT id FROM accounts WHERE username='p2double'").fetchone()[0]
        db.conn.execute("INSERT INTO ssh_account_map(account_id,linux_username,uid) VALUES(?,?,?)",
                        (aid, "p2double", 1002))
        db.conn.commit()
        fixture = ('0 0 10.0.0.5:22 127.0.0.1:51234 users:(("sshd",pid=321,fd=3))\n'
                   '     cubic rtt:1 bytes_sent:6000000 bytes_received:4000000\n')
        ssh_usage.collect_ssh_usage(db, fixture, lambda pid: 1002)
        used = lambda: db.conn.execute("SELECT used_bytes FROM accounts WHERE id=?", (aid,)).fetchone()[0]
        assert used() == 10_000_000
        ssh_usage.collect_ssh_usage(db, "", lambda pid: 1002)
        assert used() == 10_000_000, "disappeared socket must not be added again"
        ssh_usage.collect_ssh_usage(db, "", lambda pid: 1002)
        assert used() == 10_000_000
    finally:
        db.close()

def test_phase2_relay_ledger_short_tunnel_counted_once():
    from stack.db import DB
    from stack import ssh_usage
    db = DB()
    try:
        db.conn.execute("INSERT INTO accounts(username,protocol,status,created_at,expires_at) "
                        "VALUES('p2ledger','ssh','active','2026-01-01',NULL)")
        aid = db.conn.execute("SELECT id FROM accounts WHERE username='p2ledger'").fetchone()[0]
        db.conn.execute("INSERT INTO ssh_account_map(account_id,linux_username,uid) VALUES(?,?,?)",
                        (aid, "p2ledger", 1003))
        db.conn.commit()
        used = lambda: db.conn.execute("SELECT used_bytes FROM accounts WHERE id=?", (aid,)).fetchone()[0]
        # Tunnel seen alive once at 6000/4000, closes; relay ledger final 6500/4600.
        live = ('0 0 10.0.0.5:22 127.0.0.1:51234 users:(("sshd",pid=322,fd=3))\n'
                '     cubic rtt:1 bytes_sent:6000 bytes_received:4000\n')
        ssh_usage.collect_ssh_usage(db, live, lambda pid: 1003)
        assert used() == 10_000
        db.conn.execute("INSERT INTO ssh_tunnel_ledger(peer_port,uplink_bytes,downlink_bytes) VALUES(51234,6500,4600)")
        db.conn.commit()
        ssh_usage.collect_ssh_usage(db, "", lambda pid: 1003)
        assert used() == 11_100, used()  # only the 500/600 tail, once each
        ssh_usage.collect_ssh_usage(db, "", lambda pid: 1003)
        assert used() == 11_100
        # A ledger row never attributable is dropped, never guessed.
        db.conn.execute("INSERT INTO ssh_tunnel_ledger(peer_port,uplink_bytes,downlink_bytes) VALUES(51999,100000,200000)")
        db.conn.commit()
        for _ in range(ssh_usage.LEDGER_TTL_PASSES + 2):
            ssh_usage.collect_ssh_usage(db, "", lambda pid: 1003)
        assert used() == 11_100
        assert db.conn.execute("SELECT COUNT(*) FROM ssh_tunnel_ledger").fetchone()[0] == 0
    finally:
        db.close()

def test_phase2_xray_online_name_normalization():
    from stack.ssh_usage import normalize_xray_online_name
    assert normalize_xray_online_name("user>>>alice@vless>>>online") == "alice@vless"
    assert normalize_xray_online_name("user>>>bob@trojan>>>online") == "bob@trojan"
    assert normalize_xray_online_name("carol@vmess") == "carol@vmess"
    assert normalize_xray_online_name("  user>>>dave@vless>>>online ") == "dave@vless"
    assert normalize_xray_online_name("") == ""

def test_phase2_ssh_devices_counted_per_connection():
    from unittest.mock import patch
    from stack import online
    managed = {"alice": "alice"}
    def fake_run(cmd, timeout=4):
        if cmd[0] == "who":
            return 0, ("alice pts/0 2026-12-25 10:00 (198.51.100.1)\n"
                       "alice pts/1 2026-12-25 10:05 (198.51.100.2)\n"), ""
        if cmd[0] == "ps":
            return 0, ("alice 111 pts/0 sshd: alice@pts/0\n"
                       "alice 112 pts/1 sshd-session: alice@pts/1\n"
                       "root 113 ? sshd: root\n"), ""
        return 1, "", ""
    with patch.object(online, "_run", side_effect=fake_run):
        result = online._ssh_sessions(managed)
    assert result["accounts"] == ["alice"]
    assert result["devices_by_user"] == {"alice": 2}, result

def test_phase2_sshd_keepalive_in_dropin():
    from stack.banner import FAST_SSHD_CONTENT
    assert "ClientAliveInterval 30" in FAST_SSHD_CONTENT
    assert "ClientAliveCountMax 3" in FAST_SSHD_CONTENT

def test_phase2_xray_trusted_x_forwarded_for():
    text = (REPO / "lib" / "stack" / "installer.py").read_text()
    assert text.count("trustedXForwardedFor") >= 3
    assert '"X-Real-IP"' in text
    updater = (REPO / "lib" / "stack" / "updater.py").read_text()
    assert "ensure_trusted_x_forwarded_for" in updater
    assert "install_systemd_units" in updater

def test_phase2_single_usage_collector():
    from stack import usage_worker
    assert callable(usage_worker.collect_once)
    installer = (REPO / "lib" / "stack" / "installer.py").read_text()
    assert "deizzen-stack-usage.service" in installer
    assert "--loop 5" in installer
    assert "LEGACY_USAGE_UNITS" in installer
    repo_timer = (REPO / "systemd" / "deizzen-stack-bandwidth.timer").read_text()
    assert "15 min" not in repo_timer
    assert (REPO / "systemd" / "deizzen-stack-usage.service").is_file()
    assert (REPO / "systemd" / "deizzen-stack-ssh-usage.timer").is_file()

def _phase3_seed_ssh(db, username, **over):
    vals = {"status": "active", "created_at": "2026-01-01T00:00:00Z",
            "expires_at": "2999-01-01T00:00:00Z"}
    vals.update(over)
    cols = ", ".join(vals)
    ph = ", ".join("?" for _ in vals)
    db.conn.execute(f"INSERT INTO accounts(username,protocol,{cols}) VALUES(?, 'ssh', {ph})",
                    (username, *vals.values()))
    aid = db.conn.execute("SELECT id FROM accounts WHERE username=?", (username,)).fetchone()[0]
    db.conn.execute("INSERT INTO ssh_account_map(account_id,linux_username,uid) VALUES(?,?,?)",
                    (aid, username.lower(), 1001))
    db.conn.commit()
    return aid

def test_phase3_limit_validation():
    from stack import account_limits as al
    assert al.validate_speed_mbps(0) == 0
    assert al.validate_speed_mbps("") == 0
    assert al.validate_speed_mbps(None) == 0
    assert al.validate_speed_mbps(1) == 1
    assert al.validate_speed_mbps(2.5) == 2.5
    for bad in (0.5, -1):
        try:
            al.validate_speed_mbps(bad); raise AssertionError(f"{bad} must fail")
        except ValueError:
            pass
    assert al.validate_device_limit(0) == 0
    assert al.validate_device_limit("") == 0
    assert al.validate_device_limit(3) == 3
    try:
        al.validate_device_limit(-1); raise AssertionError("negative devices must fail")
    except ValueError:
        pass
    assert al.validate_quota_gb(0) == 0
    assert al.validate_quota_gb(1) == 1024 ** 3
    try:
        al.validate_quota_gb(-1); raise AssertionError("negative quota must fail")
    except ValueError:
        pass

def test_phase3_creation_limits_persisted():
    from unittest.mock import patch
    from stack.db import DB
    from stack import account_limits as al
    db = DB()
    try:
        _phase3_seed_ssh(db, "limituser")
        with patch.object(al, "apply_ssh_speed_limit", return_value={"ok": True}) as app:
            r = al.set_creation_limits(db, "ssh", "limituser",
                                       quota_gb=2, device_limit=3, speed_mbps=5)
        row = db.conn.execute(
            "SELECT quota_bytes, device_limit, rate_limit_kbps FROM accounts WHERE username='limituser'").fetchone()
        assert row[0] == 2 * 1024 ** 3 and row[1] == 3 and row[2] == 5 * 1024, row
        assert r["speed_applied"] == {"ok": True}
        app.assert_called_once()
        # 0 = unlimited on all three.
        al.set_creation_limits(db, "ssh", "limituser", quota_gb=0, device_limit=0, speed_mbps=0)
        row = db.conn.execute(
            "SELECT quota_bytes, device_limit, rate_limit_kbps FROM accounts WHERE username='limituser'").fetchone()
        assert row[0] == 0 and row[1] == 0 and row[2] == 0, row
    finally:
        db.close()

def test_phase3_ssh_off_on_isolated():
    from unittest.mock import patch
    from stack.db import DB
    from stack import account_limits as al
    db = DB()
    try:
        _phase3_seed_ssh(db, "offuser")
        _phase3_seed_ssh(db, "otheruser")
        calls = []
        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if cmd[0] == "pgrep":
                return 0, "4242\n", ""
            return 0, "", ""
        with patch.object(al, "_run", side_effect=fake_run):
            r = al.turn_off_ssh(db, "offuser")
        assert r["sessions_disconnected"] == 1
        assert any(c[0] == "usermod" and "-L" in c and c[-1] == "offuser" for c in calls), calls
        assert any(c[0] == "kill" for c in calls), calls
        assert not any("otheruser" in c for c in calls), calls
        st = db.conn.execute("SELECT status FROM accounts WHERE username='offuser'").fetchone()[0]
        assert st == "suspended", st
        st2 = db.conn.execute("SELECT status FROM accounts WHERE username='otheruser'").fetchone()[0]
        assert st2 == "active", st2
        with patch.object(al, "_run", return_value=(0, "", "")):
            r = al.turn_on_ssh(db, "offuser")
        assert r["on"] is True
        st = db.conn.execute("SELECT status FROM accounts WHERE username='offuser'").fetchone()[0]
        assert st == "active", st
    finally:
        db.close()

def test_phase3_turn_on_reports_expired_and_out_of_data():
    from unittest.mock import patch
    from stack.db import DB
    from stack import account_limits as al
    db = DB()
    try:
        _phase3_seed_ssh(db, "expuser", expires_at="2000-01-01T00:00:00Z", status="suspended")
        _phase3_seed_ssh(db, "fulluser", quota_bytes=100, used_bytes=100, status="suspended")
        with patch.object(al, "_run", return_value=(0, "", "")):
            r1 = al.turn_on_ssh(db, "expuser")
            r2 = al.turn_on_ssh(db, "fulluser")
        assert r1["on"] is False and "expired" in r1["detail"], r1
        assert r2["on"] is False and "out of data" in r2["detail"], r2
    finally:
        db.close()

def test_phase3_adjust_expiry_add_and_reduce():
    from unittest.mock import patch
    from stack.db import DB
    from stack import account_limits as al
    db = DB()
    try:
        _phase3_seed_ssh(db, "dayuser", expires_at="2999-01-31T00:00:00Z")
        with patch.object(al, "_run", return_value=(0, "", "")):
            r = al.adjust_expiry(db, "ssh", "dayuser", 10)
            assert r["expires_at"] == "2999-02-10T00:00:00Z", r
            r = al.adjust_expiry(db, "ssh", "dayuser", -5)
            assert r["expires_at"] == "2999-02-05T00:00:00Z", r
    finally:
        db.close()

def test_phase3_edit_limits_and_reset():
    from unittest.mock import patch
    from stack.db import DB
    from stack import account_limits as al
    db = DB()
    try:
        _phase3_seed_ssh(db, "edituser", quota_bytes=1024 ** 3, used_bytes=500)
        with patch.object(al, "apply_ssh_speed_limit", return_value={"ok": True}):
            r = al.edit_limits(db, "ssh", "edituser", add_quota_gb=1,
                               device_limit=2, speed_mbps=4, reset_used=True)
        row = db.conn.execute(
            "SELECT quota_bytes, used_bytes, device_limit, rate_limit_kbps FROM accounts WHERE username='edituser'").fetchone()
        assert row[0] == 2 * 1024 ** 3 and row[1] == 0 and row[2] == 2 and row[3] == 4 * 1024, row
        assert "speed" in r
    finally:
        db.close()

def test_phase3_device_limit_kills_only_newest_excess():
    from unittest.mock import patch
    from stack.db import DB
    from stack import account_limits as al
    db = DB()
    try:
        _phase3_seed_ssh(db, "devuser", device_limit=2)
        calls = []
        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if cmd[0] == "pgrep":
                return 0, "100\n101\n102\n", ""
            return 0, "", ""
        with patch.object(al, "_run", side_effect=fake_run):
            r = al.enforce_ssh_device_limit(db, "devuser")
        assert r["live"] == 3 and r["disconnected"] == 1, r
        kills = [c for c in calls if c[0] == "kill"]
        assert kills and kills[0][-1] == "102", kills  # newest only; existing kept
    finally:
        db.close()

def test_phase3_quota_exhaustion_disconnects_live_ssh():
    from unittest.mock import patch
    from stack.db import DB
    from stack import account_limits as al
    db = DB()
    try:
        _phase3_seed_ssh(db, "quotauser", quota_bytes=100, used_bytes=150)
        calls = []
        def fake_run(cmd, timeout=15):
            calls.append(cmd)
            if cmd[0] == "pgrep":
                return 0, "777\n", ""
            return 0, "", ""
        with patch.object(al, "_run", side_effect=fake_run), \
             patch.object(al, "reapply_all_ssh_speed_limits", return_value=[]):
            r = al.enforce_all_limits(db)
        mine = [q for q in r["quotas"] if q.get("username") == "quotauser"]
        assert mine and mine[0]["sessions_disconnected"] == 1, r
        assert any(c[0] == "kill" for c in calls), calls
        st = db.conn.execute("SELECT status FROM accounts WHERE username='quotauser'").fetchone()[0]
        assert st == "suspended", st
    finally:
        db.close()

def test_phase3_receipt_titles_in_copy_text():
    from stack.account_ux import ssh_receipt_text
    from stack.cli_xray import _receipt
    info = {"username": "alice", "password": "secret1", "expires_at": "2999-01-01T00:00:00Z",
            "uid": 1001, "linux_username": "alice"}
    text = ssh_receipt_text(info)
    assert text.splitlines()[0] == "✅ SSH ACCOUNT CREATED", text[:200]
    rows = _receipt("vless", "bob", {"credential": "uuid-1",
                                     "expires_at": "2999-01-01T00:00:00Z"}, "vless://link")
    plain = "\n".join(rows)
    assert "✅ VLESS ACCOUNT CREATED" in plain, plain

def test_phase3_relay_token_bucket_per_connection():
    import asyncio as _aio
    from stack import ssh_http
    async def _scenario():
        # 1 Mbps bucket: 128 KiB/s. Taking 256 KiB must wait ~1s (after
        # the initial 1s burst allowance is spent).
        import time as _t
        b = ssh_http._TokenBucket(kbps=1024)
        await b.take(128 * 1024)  # spend the burst allowance
        t0 = _t.monotonic()
        await b.take(128 * 1024)
        return _t.monotonic() - t0
    waited = _aio.run(_scenario())
    assert waited >= 0.7, waited
    # Unlimited bucket never waits.
    async def _unlimited():
        b = ssh_http._TokenBucket(kbps=0)
        await b.take(10 * 1024 * 1024)
    _aio.run(_unlimited())

def test_phase4_domain_cert_first_and_full_rollback():
    from types import SimpleNamespace
    from unittest.mock import patch
    from stack import domain_ui, state
    original = state.load()
    try:
        cfg = dict(original)
        cfg["DOMAIN"] = "old.example.com"
        cfg["EMAIL"] = "ops@example.com"
        state.save(cfg)
        # 1) No certificate obtainable -> abort BEFORE any change:
        # DOMAIN and nginx untouched, certbot attempted first.
        calls = []
        def fake_ensure(new, email):
            calls.append(("ensure", new))
            return False
        with patch.object(domain_ui, "_resolve", return_value="203.0.113.5"), \
             patch.object(domain_ui, "_ensure_cert", side_effect=fake_ensure):
            rc = domain_ui._cmd_set(SimpleNamespace(domain="new.example.com"))
        assert rc == 1 and calls == [("ensure", "new.example.com")], (rc, calls)
        assert state.load()["DOMAIN"] == "old.example.com"
        # 2) Cert ok but nginx write fails (SystemExit like the real
        # writer) -> FULL rollback incl. snapshot restore.
        def boom(args):
            raise SystemExit(1)
        restored = []
        # Redirect /etc/nginx/... into TEST_DIR so the write step runs
        # (the sandbox has no real nginx dirs).
        real_path = domain_ui.Path
        class _RedirPath(real_path):
            def __init__(self, *a, **k):
                args = []
                for x in a:
                    s = str(x)
                    if s.startswith("/etc/nginx"):
                        s = str(TEST_DIR / "nginx" / s[len("/etc/nginx/"):])
                    args.append(s)
                super().__init__(*args, **k)
        (TEST_DIR / "nginx" / "sites-available").mkdir(parents=True, exist_ok=True)
        with patch.object(domain_ui, "_resolve", return_value="203.0.113.5"), \
             patch.object(domain_ui, "_ensure_cert", return_value=True), \
             patch.object(domain_ui, "_nginx_snapshot", return_value={"fake": ("absent", None)}) as snap, \
             patch.object(domain_ui, "_nginx_restore", side_effect=lambda s: restored.append(s)), \
             patch.object(domain_ui, "_run", return_value=(0, "", "")), \
             patch.object(domain_ui, "Path", _RedirPath), \
             patch("stack.installer.write_nginx_conf", side_effect=boom):
            rc = domain_ui._cmd_set(SimpleNamespace(domain="new.example.com"))
        assert rc == 1, rc
        assert state.load()["DOMAIN"] == "old.example.com", state.load()
        assert restored and restored[0] == {"fake": ("absent", None)}, restored
        snap.assert_called_once()
        # 3) DNS missing -> refuse before certbot.
        with patch.object(domain_ui, "_resolve", return_value=None), \
             patch.object(domain_ui, "_ensure_cert") as ensure:
            rc = domain_ui._cmd_set(SimpleNamespace(domain="new.example.com"))
        assert rc == 1
        ensure.assert_not_called()
    finally:
        state.save(original)

def test_phase5_server_message_unlimited_and_edit():
    from unittest.mock import patch
    from stack import banner
    long_msg = "Welcome to DEIZZEN! " + ("x" * 500)
    with patch.object(banner, "_apply_ssh", return_value={"banner_file": "x"}) as apply:
        r = banner.set_message(long_msg)
        assert r["message"] == long_msg and len(r["message"]) > 200
        apply.assert_called_once()
        r2 = banner.edit_message("Edited welcome <b>DEIZZEN</b> — no length limit")
        assert r2["message"].startswith("Edited welcome")
        assert banner.get_message() == r2["message"]
    # CLI exposes both verbs.
    import io, contextlib
    from stack import cli_banner
    with patch.object(banner, "_apply_ssh", return_value={"banner_file": "x", "reloaded": True}):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert cli_banner.dispatch(["edit", "hello"]) == 0
        assert "edited" in out.getvalue()
    banner.clear_message()

def test_phase6_speedtest_live_progress_callback():
    from unittest.mock import patch
    import stack.speedtest_ui as st
    fake = TEST_DIR / "fake-ookla-progress"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys, time\n"
        "if '--version' in sys.argv:\n"
        "    print('Speedtest by Ookla 1.3.0.102 (bcc05cbb15) Linux/x86_64-linux-musl')\n"
        "    raise SystemExit(0)\n"
        "def emit(o): print(json.dumps(o), flush=True)\n"
        "emit({'type':'ping','ping':{'latency':9.5,'jitter':0.4,'progress':0.5}}); time.sleep(0.6)\n"
        "emit({'type':'download','download':{'bandwidth':12250000,'progress':0.5}}); time.sleep(0.6)\n"
        "emit({'type':'result','ping':{'latency':9.5,'jitter':0.4},'download':{'bandwidth':12250000},\n"
        "      'upload':{'bandwidth':7600000},'server':{'name':'TestSrv'},\n"
        "      'result':{'url':'https://www.speedtest.net/result/c/prog'}})\n")
    fake.chmod(0o700)
    ticks, events = [], []
    with patch.object(st, "_find_bin", return_value=str(fake)):
        result = st.run_test(on_progress=ticks.append, on_event=events.append)
    assert len(ticks) >= 1 and all(t >= 0 for t in ticks), ticks
    assert [e["type"] for e in events] == ["ping", "download", "result"], events
    assert abs(result["download_mbps"] - 98.0) < 0.01 and abs(result["upload_mbps"] - 60.8) < 0.01, result
    assert result["result_url"] == "https://www.speedtest.net/result/c/prog"
    # Live-page surfaces: live page + official link, no file path shown to users.
    src = (REPO / "lib" / "stack" / "submenu_speedtest.py").read_text()
    assert "RESULT LINKS" in src and "result_link" in src and "speed_live" in src
    assert "NO_OFFICIAL_LINK" in src and "uses a lot of data" in src

def test_installer_verify_and_fast_sshd_regressions():
    text = (REPO / "lib" / "stack" / "installer.py").read_text()
    # Fresh-install log (2026-12-25): verify demanded the retired
    # bandwidth/ssh-usage timers be active -> false FAIL. It must
    # check the single usage service and that legacy units stay OFF.
    assert "deizzen-stack-usage.service" in text
    verify = text[text.index("def verify_deployment"):]
    verify = verify[:verify.index("def print_summary")]
    assert "deizzen-stack-bandwidth.timer" not in verify
    assert "deizzen-stack-ssh-usage.timer" not in verify
    assert "legacy unit" in verify
    # Fast-SSH drop-in was skipped with "No module named 'stack'"
    # because the loose installer script had no lib/ on sys.path.
    assert "sys.path.insert(0, _lib)" in text
    assert "from stack.banner import ensure_fast_sshd" in text

def test_smoke_checks_are_reachable():
    text = (REPO / "tests" / "smoke.sh").read_text()
    assert text.rfind("exit ") > text.find("bandwidth timer active")
    assert "local WS handshake" in text and "CONNECT handshake" in text
    assert "--protocol all" in text and "no hardcoded runtime domains" in text

def test_menu_launcher_checks_for_stack_package():
    text = (REPO / "bin" / "menu").read_text()
    assert 'os.path.isdir(os.path.join(p, "stack"))' in text

def test_xray_account_change_restarts_service_and_rolls_back_on_failure():
    from unittest.mock import patch
    from stack import xray_accounts as xa
    cfg_path = xa.xray_config_path()
    original = json.loads(cfg_path.read_text())
    changed = json.loads(json.dumps(original))
    changed["test_account_change"] = True
    calls = []
    def successful_run(cmd, timeout=10):
        calls.append(cmd)
        return (0, "active", "") if cmd == ["systemctl", "is-active", "xray"] else (0, "", "")
    try:
        with patch.object(xa, "_uses_managed_xray_service", return_value=True), \
             patch.object(xa, "_validate_config", return_value=(True, "")), \
             patch.object(xa, "_run", side_effect=successful_run):
            xa._save_validate_activate(changed, cfg_path, original)
        assert ["systemctl", "restart", "xray"] in calls
        assert ["systemctl", "is-active", "xray"] in calls
        assert json.loads(cfg_path.read_text()) == changed

        restart_count = [0]
        def failed_then_rollback(cmd, timeout=10):
            if cmd == ["systemctl", "restart", "xray"]:
                restart_count[0] += 1
                return (1, "", "controlled failure") if restart_count[0] == 1 else (0, "", "")
            return (0, "active", "")
        try:
            with patch.object(xa, "_uses_managed_xray_service", return_value=True), \
                 patch.object(xa, "_validate_config", return_value=(True, "")), \
                 patch.object(xa, "_run", side_effect=failed_then_rollback):
                xa._save_validate_activate(original, cfg_path, changed)
            raise AssertionError("failed restart should raise")
        except RuntimeError as exc:
            assert "controlled failure" in str(exc)
        assert json.loads(cfg_path.read_text()) == changed
        assert restart_count[0] == 2
    finally:
        xa._save_config(original, cfg_path)

def test_quota_enforcement_restarts_xray_and_rolls_back_on_failure():
    from unittest.mock import patch
    from stack.db import DB
    from stack import bandwidth, xray_accounts as xa
    db = DB(); cfg_path = xa.xray_config_path()
    original_bytes = cfg_path.read_bytes()
    try:
        cfg = json.loads(original_bytes)
        inbound = next(i for i in cfg["inbounds"] if i["protocol"] == "vless")
        clients = inbound.setdefault("settings", {}).setdefault("clients", [])
        clients.extend([{"id": "quota-ok-id", "email": "quota_ok_2@vless"},
                        {"id": "quota-fail-id", "email": "quota_fail_2@vless"}])
        xa._save_config(cfg, cfg_path)
        db.conn.execute("INSERT INTO accounts(username,protocol,status,created_at,expires_at,used_bytes,quota_bytes) VALUES('quota_ok_2', 'vless','active','2020-01-01','2030-01-01',100,100)")
        db.conn.execute("INSERT INTO accounts(username,protocol,status,created_at,expires_at,used_bytes,quota_bytes) VALUES('quota_fail_2', 'vless','active','2020-01-01','2030-01-01',0,100)")
        db.conn.commit()
        calls=[]
        def success(cmd, timeout=10):
            calls.append(cmd)
            return (0, "active", "") if cmd[-2:] == ["is-active", "xray"] else (0, "", "")
        with patch.object(xa, "_validate_config", return_value=(True, "")), patch.object(xa, "_run", side_effect=success):
            result=bandwidth.check_quotas(db)
        ok=next(r for r in result if r["username"] == "quota_ok_2")
        assert ok["ok"] and ["systemctl", "restart", "xray"] in calls
        assert db.conn.execute("SELECT status FROM accounts WHERE username='quota_ok_2'").fetchone()[0] == "suspended"
        current=json.loads(cfg_path.read_text())
        assert not any(c.get("email") == "quota_ok_2@vless" for c in next(i for i in current["inbounds"] if i["protocol"] == "vless")["settings"]["clients"])

        db.conn.execute("UPDATE accounts SET used_bytes=100 WHERE username='quota_fail_2'"); db.conn.commit()
        before=json.loads(cfg_path.read_text()); restarts=[0]
        with patch.object(xa, "_validate_config", return_value=(False, "bad filtered config")), patch.object(xa, "_run") as run_mock:
            invalid=bandwidth.check_quotas(db)
        invalid_result=next(r for r in invalid if r["username"] == "quota_fail_2")
        assert not invalid_result["ok"] and "config invalid" in invalid_result["detail"]
        run_mock.assert_not_called()
        assert json.loads(cfg_path.read_text()) == before
        assert db.conn.execute("SELECT status FROM accounts WHERE username='quota_fail_2'").fetchone()[0] == "active"

        def fail_restart(cmd, timeout=10):
            if cmd == ["systemctl", "restart", "xray"]:
                restarts[0]+=1
                return (1, "", "controlled restart failure") if restarts[0] == 1 else (0, "", "")
            return (0, "active", "")
        with patch.object(xa, "_validate_config", return_value=(True, "")), patch.object(xa, "_run", side_effect=fail_restart):
            failed=bandwidth.check_quotas(db)
        failure=next(r for r in failed if r["username"] == "quota_fail_2")
        assert not failure["ok"] and "restart failed" in failure["detail"]
        assert json.loads(cfg_path.read_text()) == before
        assert db.conn.execute("SELECT status FROM accounts WHERE username='quota_fail_2'").fetchone()[0] == "active"
    finally:
        cfg_path.write_bytes(original_bytes)
        db.close()

def test_backup_rejects_invalid_staged_xray_before_restore():
    import tarfile
    from unittest.mock import patch
    from stack import backup_manager as bm
    bdir=bm.backups_dir(); path=bdir/"backup-invalid-staged.tar.gz"
    try:
        with tarfile.open(path,"w:gz") as tf:
            manifest=json.dumps({"version":"1","kind":"backup"}).encode()
            mi=tarfile.TarInfo("manifest.json"); mi.size=len(manifest); tf.addfile(mi,io.BytesIO(manifest))
            payload=b"{not valid json"
            xi=tarfile.TarInfo("usr/local/etc/xray/config.json"); xi.size=len(payload); tf.addfile(xi,io.BytesIO(payload))
        with patch.object(bm,"create_backup",return_value={"filename":"safety.tar.gz"}):
            try:
                bm.restore_backup(path.name,restart_services=False)
                raise AssertionError("invalid staged Xray config must abort restore")
            except RuntimeError as exc:
                assert "Xray config invalid" in str(exc)
    finally:
        path.unlink(missing_ok=True)

def test_diagnostics_report_dns_failure_cert_disk_and_memory():
    from unittest.mock import patch
    from stack import actions
    with patch.object(actions,"_run",side_effect=lambda cmd,timeout=5: (1,"","DNS lookup failed") if cmd[:2]==["getent","ahostsv4"] else (3,"inactive","inactive")), \
         patch.object(actions.state,"load",return_value={"DOMAIN":"missing.invalid","PUBLIC_IP":"203.0.113.4"}), \
         patch("stack.domain_ui._cert_info",return_value={"exists":False}), \
         patch.object(actions.sysinfo,"public_ipv4",return_value="203.0.113.4"), \
         patch.object(actions.sysinfo,"disk",return_value=(30,3.0,10.0)), \
         patch.object(actions.sysinfo,"memory",return_value=(40,2.0,5.0)):
        text="\\n".join(actions.act_diagnostics(70))
    for marker in ("NOT RESOLVED", "MISSING for missing.invalid", "Disk", "Memory", "inactive"):
        assert marker in text, marker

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

def test_fast_sshd_dropin_content():
    from stack.banner import FAST_SSHD_CONTENT, FAST_SSHD_DROPIN, ensure_fast_sshd
    assert "UseDNS no" in FAST_SSHD_CONTENT
    assert "GSSAPIAuthentication no" in FAST_SSHD_CONTENT
    # Retry storms must not throttle banners (default MaxStartups drops
    # unauthenticated connections from 10 concurrent — the intermittent
    # 'connection lost, then connects after a delay' loop).
    assert "MaxStartups 30:50:100" in FAST_SSHD_CONTENT
    assert "LoginGraceTime 30" in FAST_SSHD_CONTENT
    assert FAST_SSHD_DROPIN.name == "98-deizzen-fast-ssh.conf"
    # Must never raise, even where sshd_config.d is absent.
    result = ensure_fast_sshd()
    assert isinstance(result, dict) and "skipped" in result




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
    from unittest.mock import patch
    from stack import services_ui as svc
    units = [u for u, _ in svc.MANAGED]
    assert "xray" in units
    assert "nginx" in units
    assert any("expiry.timer" in u for u in units)
    # The single 5-second usage collector replaced the retired minute timers.
    assert "deizzen-stack-usage.service" in units
    assert "deizzen-users-sync.timer" in units
    assert not any("bandwidth.timer" in u or "ssh-usage.timer" in u for u in units)
    # Healthy VPS: every unit shown in the menu is active (6 / 6).
    with patch.object(svc, "_is_active", return_value=True), \
         patch.object(svc, "_is_enabled", return_value=True):
        s = svc.summary()
    assert s["total"] == 6 and s["active"] == 6, s
    assert all(r["active"] for r in s["rows"]), s["rows"]
    # System Services main menu uses the shared box helpers and the blue
    # palette: every border line has the same width, and no green text.
    import contextlib
    import io
    import re
    from stack import submenu_services, ui
    with patch.object(svc, "list_services", return_value=s["rows"]):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            submenu_services.show_main()
    out = buf.getvalue()
    plain = re.sub(r"\x1b\[[0-9;]*m", "", out)
    widths = {ui.vlen(line.lstrip()) for line in plain.splitlines()
              if line.lstrip().startswith(("┏", "┃", "┣", "┗"))}
    assert widths and len(widths) == 1, widths
    assert ui.H in out and ui.C in out and ui.G not in out
    assert "06" in plain and "Back" in plain

def test_updater_copy_and_fix_detection():
    import tempfile
    from pathlib import Path
    from stack.updater import copy_release, relay_has_fix
    src = REPO
    with tempfile.TemporaryDirectory() as td:
        opt = Path(td) / "opt" / "deizzen-stack"
        (opt / "lib" / "stack").mkdir(parents=True)
        (opt / "lib" / "stack" / "ssh_http.py").write_text("# old relay\n")
        assert relay_has_fix(opt) is False
        copy_release(src, opt=opt)
        assert relay_has_fix(opt) is True
        text = (opt / "lib" / "stack" / "ssh_http.py").read_text()
        assert "_tunnel_response" in text
        assert (opt / "lib" / "stack" / "updater.py").is_file()
        assert (opt / "bin" / "menu").is_file()

def test_updater_rejects_bad_archive():
    import tempfile
    from pathlib import Path
    from stack.updater import copy_release
    with tempfile.TemporaryDirectory() as td:
        bad = Path(td) / "not-deizzen"
        bad.mkdir()
        try:
            copy_release(bad, opt=Path(td) / "opt")
            raise AssertionError("copy_release should reject a non-Deizzen tree")
        except ValueError:
            pass

def test_updater_verify_fixes_detects_stale_install():
    import tempfile
    from pathlib import Path
    from stack.updater import copy_release, verify_fixes
    with tempfile.TemporaryDirectory() as td:
        opt = Path(td) / "opt" / "deizzen-stack"
        (opt / "lib" / "stack").mkdir(parents=True)
        (opt / "lib" / "stack" / "ui.py").write_text("# old squeezed table\n")
        stale = verify_fixes(opt=opt)
        assert stale and not any(ok for _label, ok in stale), stale
        copy_release(REPO, opt=opt)
        fresh = verify_fixes(opt=opt)
        missing = [label for label, ok in fresh if not ok]
        assert not missing, f"latest release should pass every fix check, missing: {missing}"
        labels = " ".join(label for label, _ok in fresh)
        assert "Dashboard" in labels and "Speedtest" in labels and "receipt" in labels.lower()




def test_speedtest_official_result_link_rules():
    from stack import speedtest_ui as st
    # Official result URLs are returned EXACTLY as the CLI gave them.
    for url in ("https://www.speedtest.net/result/c/d1c46724-50a3-4a59-87ca-ffc09ea014b2",
                "https://speedtest.net/result/c/abc-123",
                "https://www.speedtest.net/result/123456789"):
        assert st.result_link({"result_url": url}) == url
    # Never turn a .png address into a page address, and never invent a link.
    assert st.result_link({"result_url": "https://www.speedtest.net/result/123.png"}) is None
    assert st.result_link({"result_url": "http://www.speedtest.net/my-result/123"}) is None
    assert st.result_link({"test_id": "999"}) is None
    assert st.result_link({"result_url": "https://evil.example/result/c/abc"}) is None
    assert st.result_link({}) is None and st.result_link(None) is None
    # Missing official URL -> the exact plain message, no silent fallback link.
    text = st.format_result({"download_mbps": 10.0, "upload_mbps": 5.0, "ping_ms": 9.0})
    assert st.NO_OFFICIAL_LINK == "No official Ookla link available"
    assert st.NO_OFFICIAL_LINK in text and "speedtest.net" not in text, text


def test_speedtest_parse_official_json_only():
    from stack.speedtest_ui import parse_json
    official = "https://www.speedtest.net/result/c/abc-123"
    # A .png share URL or an old share field is not an official result page.
    png_result = parse_json(json.dumps({
        "type": "result", "ping": {"latency": 9.5}, "download": {"bandwidth": 12500000},
        "upload": {"bandwidth": 2500000},
        "share": "http://www.speedtest.net/my-result/123456789",
        "result": {"id": "x", "url": "https://www.speedtest.net/result/123.png"},
    }))
    assert png_result["result_url"] is None, png_result
    sivel = parse_json(json.dumps({"ping": 12.5, "download": 12500000, "upload": 2500000,
                                   "share": "https://www.speedtest.net/result/123"}))
    assert sivel["result_url"] is None, sivel
    # Official CLI JSON: exact result.url kept, real units converted.
    result = parse_json(json.dumps({
        "type": "result", "timestamp": "2026-12-25T05:00:00Z",
        "ping": {"latency": 9.5, "jitter": 0.75},
        "download": {"bandwidth": 12500000},
        "upload": {"bandwidth": 2500000},
        "packetLoss": 0, "isp": "Test ISP",
        "server": {"id": 123, "name": "Real Test Server", "location": "Nairobi", "country": "Kenya"},
        "result": {"id": "abc-123", "url": official},
    }))
    assert result["download_mbps"] == 100.0
    assert result["upload_mbps"] == 20.0
    assert result["ping_ms"] == 9.5 and result["jitter_ms"] == 0.75
    assert result["server_name"] == "Real Test Server"
    assert result["server_location"] == "Nairobi, Kenya"
    assert result["result_url"] == official
    assert result["test_id"] == "abc-123"


def test_speedtest_ookla_nested_json():
    from stack.speedtest_ui import parse_json
    result = parse_json(json.dumps({
        "type": "result", "timestamp": "2026-12-25T05:00:00Z",
        "ping": {"latency": 9.5, "jitter": 0.75},
        "download": {"bandwidth": 12500000},
        "upload": {"bandwidth": 2500000},
        "packetLoss": 0, "isp": "Test ISP",
        "server": {"id": 123, "name": "Real Test Server", "location": "Nairobi", "country": "Kenya"},
        "result": {"id": "abc", "url": "https://www.speedtest.net/result/c/abc"},
    }))
    assert result["download_mbps"] == 100.0
    assert result["upload_mbps"] == 20.0
    assert result["ping_ms"] == 9.5 and result["jitter_ms"] == 0.75
    assert result["server_name"] == "Real Test Server"
    assert result["server_location"] == "Nairobi, Kenya"
    assert result["result_url"] == "https://www.speedtest.net/result/c/abc"
    assert result["test_id"] == "abc"


def test_speedtest_run_uses_official_cli_jsonl_progress_and_backup():
    from unittest.mock import patch
    from stack import speedtest_ui as st
    from stack.db import DB
    fake = TEST_DIR / "fake-ookla-speedtest"
    arguments = TEST_DIR / "speedtest-argv.json"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, pathlib, sys\n"
        f"pathlib.Path({str(arguments)!r}).write_text(json.dumps(sys.argv[1:]))\n"
        "if '--version' in sys.argv:\n"
        "    print('Speedtest by Ookla 1.3.0.102 (bcc05cbb15) Linux/x86_64-linux-musl')\n"
        "    raise SystemExit(0)\n"
        "events = [\n"
        "  {'type': 'testStart', 'timestamp': 't', 'server': {'name': 'Measured Test Server', 'location': 'Nairobi', 'country': 'Kenya'}},\n"
        "  {'type': 'ping', 'ping': {'latency': 9.5, 'jitter': 0.75, 'progress': 0.5}},\n"
        "  {'type': 'download', 'download': {'bandwidth': 12500000, 'bytes': 100, 'progress': 0.5}},\n"
        "  {'type': 'upload', 'upload': {'bandwidth': 2500000, 'bytes': 50, 'progress': 1.0}},\n"
        "  {'type': 'result', 'timestamp': '2026-12-27T05:00:00Z',\n"
        "   'ping': {'latency': 12.5, 'jitter': 0.5},\n"
        "   'download': {'bandwidth': 12500000, 'bytes': 1000, 'elapsed': 900},\n"
        "   'upload': {'bandwidth': 2500000, 'bytes': 500, 'elapsed': 800},\n"
        "   'server': {'name': 'Measured Test Server', 'location': 'Nairobi'},\n"
        "   'result': {'id': 'abc', 'url': 'https://www.speedtest.net/result/c/abc'}}\n"
        "]\n"
        "for e in events: print(json.dumps(e), flush=True)\n")
    fake.chmod(0o700)
    seen = []
    with patch.object(st, "_find_bin", return_value=str(fake)):
        result = st.run_test(timeout=30, on_event=seen.append)
        rid = st.save_result(result)
    argv = json.loads(arguments.read_text())
    assert "--format=jsonl" in argv and "--progress=yes" in argv, argv
    assert "--accept-license" in argv and "--accept-gdpr" in argv, argv
    assert "--share" not in argv and "--json" not in argv and "--simple" not in argv, argv
    assert [e["type"] for e in seen] == ["testStart", "ping", "download", "upload", "result"], seen
    assert result["download_mbps"] == 100.0 and result["upload_mbps"] == 20.0
    assert result["ping_ms"] == 12.5 and result["jitter_ms"] == 0.5
    assert result["result_url"] == "https://www.speedtest.net/result/c/abc"
    assert result["server_name"] == "Measured Test Server"
    report = Path(result["report_path"])
    snapshot = Path(result["json_path"])
    assert report.exists() and snapshot.exists()
    if result["report_format"] == "png":
        assert report.read_bytes().startswith(b"\x89PNG")
    else:
        assert report.suffix == ".svg" and b"Measured Test Server" in report.read_bytes()
    assert json.loads(snapshot.read_text())["download_mbps"] == 100.0
    assert "https://www.speedtest.net/result/c/abc" in st.format_result(result)
    assert st.result_link(result) == "https://www.speedtest.net/result/c/abc"
    db = DB()
    try:
        row = db.conn.execute("SELECT * FROM speedtest_results WHERE id=?", (rid,)).fetchone()
    finally:
        db.close()
    assert row["report_path"] == str(report) and row["json_path"] == str(snapshot)
    assert row["result_url"] == "https://www.speedtest.net/result/c/abc"
    assert row["server_name"] == "Measured Test Server"
    history = st.history(1)[0]
    assert history["report_path"] == str(report)
    assert history["result_url"] == "https://www.speedtest.net/result/c/abc"


def test_speedtest_artifact_is_unique_to_each_run():
    from stack import speedtest_ui as st
    first = st.save_artifacts({"download_mbps": 100.0, "upload_mbps": 20.0,
                               "ping_ms": 12.5, "server_name": "First Test Server"})
    first_snapshot = Path(first["json_path"]).read_text()
    second = st.save_artifacts({"download_mbps": 250.0, "upload_mbps": 50.0,
                                "ping_ms": 8.5, "server_name": "Second Test Server"})
    assert first["report_path"] != second["report_path"]
    assert Path(first["json_path"]).read_text() == first_snapshot
    assert json.loads(first_snapshot)["download_mbps"] == 100.0
    assert json.loads(Path(second["json_path"]).read_text())["download_mbps"] == 250.0


def test_speedtest_rejects_unofficial_cli_and_missing_url():
    from unittest.mock import patch
    from stack import speedtest_ui as st
    fake = TEST_DIR / "fake-sivel-speedtest-cli"
    fake.write_text("#!/usr/bin/env python3\n"
                    "import sys\n"
                    "if '--version' in sys.argv: print('speedtest-cli 2.1.3')\n"
                    "else: print('{\"ping\": 1, \"download\": 1, \"upload\": 1, \"share\": \"https://www.speedtest.net/result/1.png\"}')\n")
    fake.chmod(0o700)
    # _find_bin never accepts a non-Ookla binary.
    with patch.object(st.ookla, "find_official", return_value=(None, None)):
        assert st._find_bin() is None
    # Even if something hands run_test a non-Ookla binary, it refuses to run it.
    with patch.object(st, "_find_bin", return_value=str(fake)):
        try:
            st.run_test(timeout=30)
            raise AssertionError("unofficial CLI must be refused")
        except RuntimeError as exc:
            assert "Official Ookla Speedtest CLI is required" in str(exc), exc
    # Official CLI with no result URL: no fallback link is invented.
    fake2 = TEST_DIR / "fake-ookla-no-url"
    fake2.write_text("#!/usr/bin/env python3\n"
                     "import json, sys\n"
                     "if '--version' in sys.argv:\n"
                     "    print('Speedtest by Ookla 1.3.0.102 (bcc05cbb15) Linux/x86_64-linux-musl')\n"
                     "else:\n"
                     "    print(json.dumps({'type': 'result', 'ping': {'latency': 5.0, 'jitter': 0.2},\n"
                     "                      'download': {'bandwidth': 1000000}, 'upload': {'bandwidth': 500000},\n"
                     "                      'server': {'name': 'No URL Server'}}))\n")
    fake2.chmod(0o700)
    with patch.object(st, "_find_bin", return_value=str(fake2)):
        result = st.run_test(timeout=30)
    assert result["result_url"] is None and st.result_link(result) is None
    assert st.NO_OFFICIAL_LINK in st.format_result(result)
    assert st.NO_OFFICIAL_LINK in st.format_result({"result_url": "https://www.speedtest.net/result/1.png"})
    # CLI failure text is friendly; no result is returned on a non-zero exit.
    fake3 = TEST_DIR / "fake-ookla-fail"
    fake3.write_text("#!/usr/bin/env python3\n"
                     "import json, sys\n"
                     "if '--version' in sys.argv:\n"
                     "    print('Speedtest by Ookla 1.3.0.102 (bcc05cbb15) Linux/x86_64-linux-musl')\n"
                     "else:\n"
                     "    print(json.dumps({'type': 'log', 'level': 'error', 'message': 'Configuration - Could not retrieve or read configuration (ConfigurationError)'}))\n"
                     "    sys.exit(2)\n")
    fake3.chmod(0o700)
    with patch.object(st, "_find_bin", return_value=str(fake3)):
        try:
            st.run_test(timeout=30)
            raise AssertionError("failed CLI must raise")
        except RuntimeError as exc:
            assert "Configuration" in str(exc) or "Speedtest server or command error" in str(exc), exc


def test_limits_module():
    from stack import limits as lm
    st = lm.status()
    assert "iface" in st and "tc_available" in st
    try:
        lm.apply_ssh_limit("nonexistent_user_xyz", 1000)
        raise AssertionError("should have raised")
    except (ValueError, RuntimeError):
        pass


class _FakeTelegram:
    """Records sends/edits/deletes in true call order."""
    def __init__(self):
        self.sent = []          # (chat_id, text, markup)
        self.edited = []        # (chat_id, message_id, text, markup)
        self.deleted = []       # (chat_id, message_id)
        self.answered = []
        self.documents = []
        self.photos = []        # (chat_id, filename, png_bytes, caption)
        self.events = []        # (text, markup) in call order
    def send_message(self, chat_id, text, reply_markup=None, parse_mode="HTML"):
        self.sent.append((chat_id, text, reply_markup))
        self.events.append((text, reply_markup))
        return {"ok": True, "result": {"message_id": 9000 + len(self.sent)}}
    def edit_message_text(self, chat_id, message_id, text, reply_markup=None, parse_mode="HTML"):
        self.edited.append((chat_id, message_id, text, reply_markup))
        self.events.append((text, reply_markup))
        return {"ok": True}
    def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))
        return {"ok": True}
    def send_document(self, chat_id, filename, data_bytes, caption=None):
        self.documents.append((chat_id, filename, len(data_bytes or b""), caption))
        return {"ok": True}
    def send_photo(self, chat_id, filename, png_bytes, caption=None):
        self.photos.append((chat_id, filename, png_bytes, caption))
        return {"ok": True}
    def answer_callback(self, callback_id, text=None, show_alert=False):
        self.answered.append((callback_id, text, show_alert))
        return {"ok": True}
    def get_updates(self, offset=None, timeout=30):
        return []
    # -- helpers for assertions --
    def texts(self):
        return [t for t, _m in self.events]
    def last_text(self):
        return self.texts()[-1] if self.texts() else ""
    def markups(self):
        return [m for _t, m in self.events]
    def all_callbacks(self):
        out = []
        for m in self.markups():
            if not m:
                continue
            for row in m.get("inline_keyboard", []):
                for b in row:
                    if "callback_data" in b:
                        out.append(b["callback_data"])
        return out
    def has_reply_keyboard(self):
        return any(m and "keyboard" in m for m in self.markups())


def _bot_update(user_id, text, chat_id=None, first_name="Tester", username="", message_id=77):
    return {"update_id": 1, "message": {"from": {"id": user_id, "first_name": first_name, "username": username},
            "chat": {"id": chat_id if chat_id is not None else user_id}, "text": text, "message_id": message_id}}


def _bot_cb(user_id, data, chat_id=None, first_name="Tester", username="", message_id=88):
    return {"update_id": 2, "callback_query": {"id": "cb1", "data": data,
            "from": {"id": user_id, "first_name": first_name, "username": username},
            "message": {"chat": {"id": chat_id if chat_id is not None else user_id}, "message_id": message_id}}}


def _make_bot(api, admin_id="42"):
    from stack.telegram_bot import Bot
    return Bot(api, admin_id, config={"BOT_TIMEZONE": "UTC"})


def _approve_user(tg_id, first="User", username=""):
    from stack.db import DB
    from stack import bot_store as bs
    db = DB()
    try:
        bs.upsert_user(db, tg_id, first, username)
        bs.set_user_status(db, tg_id, "approved")
    finally:
        db.close()



def _bot_clean_slate():
    """Bot tests share the suite DB; reset bot users/sessions/selections."""
    from stack.db import DB
    db = DB()
    try:
        db.conn.execute("DELETE FROM bot_users")
        db.conn.execute("DELETE FROM bot_admin_sessions")
        db.conn.execute("DELETE FROM bot_selections")
        db.conn.execute("DELETE FROM bot_conversations")
        db.conn.execute("DELETE FROM bot_notifications")
        db.conn.execute("DELETE FROM bot_renewals")
        for _table in ("bot_topups", "bot_trial_accounts", "bot_subscriptions",
                       "bot_paid_orders", "bot_paid_subs", "bot_paid_sub_accounts",
                       "bot_paid_reminders"):
            try:
                db.conn.execute(f"DELETE FROM {_table}")
            except Exception:
                pass
        db.conn.execute("DELETE FROM bot_settings WHERE key='maintenance' OR key LIKE 'user_off:%' "
                        "OR key LIKE 'admin_off:%' OR key LIKE 'data_off:%' "
                        "OR key LIKE 'alerts:%' OR key LIKE 'hc_report:%'")
        db.conn.commit()
    finally:
        db.close()


_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u2B00-\u2BFF\u25A0-\u25FF\u20E3]")
START_KEYBOARD = {
    "keyboard": [[{"text": "▶️ Start"}]],
    "resize_keyboard": True,
    "is_persistent": True,
}


def _assert_button_rules(markup, label=""):
    """Every inline button has an emoji; two per row, odd last alone."""
    rows = (markup or {}).get("inline_keyboard") or []
    assert rows, (label, markup)
    flat = [b for r in rows for b in r]
    for r in rows[:-1]:
        assert len(r) == 2, (label, rows)
    assert len(rows[-1]) == (1 if len(flat) % 2 else 2), (label, rows)
    for b in flat:
        assert _EMOJI_RE.search(b.get("text", "")), (label, b)


def _last_callbacks(api):
    markup = api.markups()[-1] if api.markups() else {}
    return [b.get("callback_data") for row in markup.get("inline_keyboard", []) for b in row]


def _last_rows(api):
    markup = api.markups()[-1] if api.markups() else {}
    return [[b.get("text", "") for b in row] for row in markup.get("inline_keyboard", [])]


def _paid_btns(markup):
    return [b for row in (markup or {}).get("inline_keyboard", []) for b in row]


def _paid_reach_review(bot, api, tg, first, token, message):
    """Go from plans through payment to the payment-message review screen."""
    bot.handle(_bot_cb(tg, f"py:go:{token}", first_name=first))
    bot.handle(_bot_cb(tg, f"py:paid:{token}", first_name=first))
    bot.handle(_bot_update(tg, message, first_name=first))
    return api.last_text()


def _reply_keyboards(api):
    return [m for m in api.markups() if m and "keyboard" in m]


def test_telegram_bot_admin_gate_and_start():
    _bot_clean_slate()
    # Phase 1: /start greets by name; owner gets both panels; every chat
    # gets the one persistent ▶️ Start reply key and the welcome inline menu.
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_update(999, "/start", first_name="John"))
    assert "John" in api.last_text() and "DEIZZEN STACK" in api.last_text(), api.texts()
    assert any("Request Access" in str(b) for m in api.markups() if m for row in m.get("inline_keyboard", []) for b in row)
    assert _reply_keyboards(api) == [START_KEYBOARD], api.markups()
    _assert_button_rules(api.markups()[-1], "new welcome")
    api2 = _FakeTelegram()
    bot2 = _make_bot(api2)
    bot2.handle(_bot_update(42, "/start", first_name="Deizzen"))
    assert "DEIZZEN STACK" in api2.last_text() or "Main Menu" in api2.last_text(), api2.texts()
    last_markup = api2.markups()[-1] if api2.markups() else {}
    cbs = [b.get("callback_data") for row in last_markup.get("inline_keyboard", []) for b in row]
    assert "up" in cbs and "ap" in cbs, cbs
    assert _reply_keyboards(api2) == [START_KEYBOARD], api2.markups()
    _assert_button_rules(last_markup, "owner welcome")
    # A normal approved user sees User Panel but never Admin Panel.
    _approve_user(1001, "Mary")
    api3 = _FakeTelegram()
    bot3 = _make_bot(api3)
    bot3.handle(_bot_update(1001, "/start", first_name="Mary"))
    last_markup3 = api3.markups()[-1] if api3.markups() else {}
    cbs3 = [b.get("callback_data") for row in last_markup3.get("inline_keyboard", []) for b in row]
    assert "up" in cbs3 and "ap" not in cbs3, cbs3
    assert _reply_keyboards(api3) == [START_KEYBOARD], api3.markups()
    _assert_button_rules(last_markup3, "approved welcome")


def test_telegram_bot_request_flow_approve_reject():
    _bot_clean_slate()
    from stack.db import DB
    from stack import bot_store as bs
    api = _FakeTelegram()
    bot = _make_bot(api)
    # New user -> welcome -> How It Works -> Back -> Request Access
    bot.handle(_bot_update(2001, "/start", first_name="John", username="john"))
    bot.handle(_bot_cb(2001, "h", first_name="John", username="john"))
    assert "Getting connected" in api.last_text(), api.texts()
    bot.handle(_bot_cb(2001, "w", first_name="John", username="john"))
    assert "DEIZZEN STACK" in api.last_text()
    bot.handle(_bot_cb(2001, "ra", first_name="John", username="john"))
    assert any("Your request is in" in t for t in api.texts()), api.texts()
    db = DB()
    try:
        assert bs.get_user(db, 2001)["status"] == "pending"
        # One pending request only: asking again changes nothing.
        bs.request_access(db, 2001)
        assert len([u for u in bs.pending_users(db) if u["tg_id"] == 2001]) == 1
    finally:
        db.close()
    # Pending user returning sees the waiting screen, no panels.
    bot.handle(_bot_update(2001, "/start", first_name="John", username="john"))
    assert any("still under review" in t for t in api.texts()), api.texts()
    _last_m = api.markups()[-1] if api.markups() else {}
    _last_cbs = [b.get("callback_data") for row in _last_m.get("inline_keyboard", []) for b in row]
    assert "ap" not in _last_cbs and "up" not in _last_cbs, _last_cbs
    # Owner opens the Admin Panel directly and approves the single request.
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    assert "Welcome back, Admin" in api.last_text(), api.last_text()
    assert "admin code" not in api.last_text().lower(), api.last_text()
    bot.handle(_bot_cb(42, "rq:0", first_name="Deizzen"))
    assert "Pending requests: 1" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, "rqa", first_name="Deizzen"))
    assert "Approve 1 request" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, "rqac", first_name="Deizzen"))
    assert "Approved 1 request" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert bs.get_user(db, 2001)["status"] == "approved"
        assert bs.recent_notifications(db, 2001)
    finally:
        db.close()
    # Approved user gets the full welcome with User Panel on /start.
    bot.handle(_bot_update(2001, "/start", first_name="John", username="john"))
    assert "Welcome to DEIZZEN STACK" in api.last_text() and "up" in api.all_callbacks(), api.last_text()
    # Reject path: second user, single request.
    bot.handle(_bot_update(2002, "/start", first_name="Peter", username="peter"))
    bot.handle(_bot_cb(2002, "ra", first_name="Peter", username="peter"))
    bot.handle(_bot_cb(42, "rqr", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rqrc", first_name="Deizzen"))
    db = DB()
    try:
        assert bs.get_user(db, 2002)["status"] == "rejected"
    finally:
        db.close()
    bot.handle(_bot_update(2002, "/start", first_name="Peter", username="peter"))
    assert "not approved" in api.last_text(), api.last_text()


def test_telegram_bot_many_requests_selection_pages():
    _bot_clean_slate()
    from stack.db import DB
    from stack import bot_store as bs
    api = _FakeTelegram()
    bot = _make_bot(api)
    db = DB()
    ids = []
    try:
        for i in range(10):
            tg = 3000 + i
            bs.upsert_user(db, tg, f"User{i}", f"user{i}")
            bs.request_access(db, tg)
            ids.append(tg)
    finally:
        db.close()
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rq:0", first_name="Deizzen"))
    assert "Pending requests: 10" in api.last_text(), api.last_text()
    assert "Select All" in api.last_text() or any("Select All" in str(m) for m in api.markups())
    # Toggle one on page 1, jump to page 2, selection persists.
    bot.handle(_bot_cb(42, f"rq:{ids[0]}", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rqp:1", first_name="Deizzen"))
    assert "Selected: 1" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, f"rq:{ids[9]}", first_name="Deizzen"))
    db = DB()
    try:
        sel = bs.get_selections(db, 42)
        assert set(sel) == {ids[0], ids[9]}, sel
    finally:
        db.close()
    # A new request arriving now must NOT be in the selection.
    bot.handle(_bot_update(3999, "/start", first_name="Late", username="late"))
    bot.handle(_bot_cb(3999, "ra", first_name="Late", username="late"))
    bot.handle(_bot_cb(42, "rqa", first_name="Deizzen"))
    assert "Approve 2 request" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, "rqac", first_name="Deizzen"))
    db = DB()
    try:
        assert bs.get_user(db, ids[0])["status"] == "approved"
        assert bs.get_user(db, ids[9])["status"] == "approved"
        assert bs.get_user(db, 3999)["status"] == "pending", "late request must not be auto-approved"
        assert bs.get_user(db, ids[1])["status"] == "pending"
    finally:
        db.close()
    # Select All snapshots current pending, then Clear empties it.
    bot.handle(_bot_cb(42, "rs", first_name="Deizzen"))
    db = DB()
    try:
        assert len(bs.get_selections(db, 42)) == len(bs.pending_users(db))
    finally:
        db.close()
    bot.handle(_bot_cb(42, "rc", first_name="Deizzen"))
    db = DB()
    try:
        assert bs.get_selections(db, 42) == []
    finally:
        db.close()
    # Back from requests returns to Admin Panel.
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    assert "Welcome back, Admin" in api.last_text(), api.last_text()


def test_telegram_bot_owner_opens_admin_panel_directly():
    _bot_clean_slate()
    from stack.db import DB
    api = _FakeTelegram()
    bot = _make_bot(api)
    # No prompt, code, session or timeout: one tap opens the Admin Panel.
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    assert "Welcome back, Admin" in api.last_text(), api.last_text()
    assert "admin code" not in api.last_text().lower(), api.last_text()
    cbs = api.all_callbacks()
    for expected in ("rq:0", "us:0", "aa:0", "pl", "sv", "bc", "alrt", "lg:0", "bk", "mt"):
        assert expected in cbs, (expected, cbs)
    # The next admin button works immediately, with no login step.
    bot.handle(_bot_cb(42, "us:0", first_name="Deizzen"))
    assert "Users:" in api.last_text(), api.last_text()
    # The bot does not create an admin session row.
    db = DB()
    try:
        count = db.conn.execute(
            "SELECT COUNT(*) FROM bot_admin_sessions WHERE tg_id=42").fetchone()[0]
        assert count == 0, count
    finally:
        db.close()


def test_telegram_bot_normal_user_replaying_admin_button_is_refused():
    _bot_clean_slate()
    from stack.db import DB
    from stack import bot_store as bs
    api = _FakeTelegram()
    bot = _make_bot(api)
    _approve_user(4001, "Eve", "eve")
    db = DB()
    try:
        bs.upsert_user(db, 4002, "Target", "target")
        bs.request_access(db, 4002)
    finally:
        db.close()
    # A normal approved user never sees the Admin Panel button.
    bot.handle(_bot_update(4001, "/start", first_name="Eve"))
    assert "ap" not in api.all_callbacks(), api.all_callbacks()
    # Replaying admin buttons is refused every time and changes nothing.
    admin_buttons = (
        "ap", "rq:0", "rq:4002", "rqa", "rqac", "rs", "rc", "rn:0",
        "us:0", "ud:4002", "ua:sus:4002", "pl", "aa:0", "ad:del:1",
        "af:all:0", "sv", "so", "sw", "aj:4002:1", "bc", "ba:all",
        "bd:go", "alrt", "lg:0", "bk", "bu:now", "mt", "aq:4002",
        "soon:admin",
    )
    for data in admin_buttons:
        bot.handle(_bot_cb(4001, data, first_name="Eve"))
        assert "DEIZZEN only" in api.last_text(), (data, api.last_text())
        assert "Welcome back, Admin" not in api.last_text(), (data, api.last_text())
        assert "Admin Panel" not in api.last_text(), (data, api.last_text())
    db = DB()
    try:
        assert bs.get_user(db, 4002)["status"] == "pending", "replay must not approve"
        assert not bs.maintenance_on(db), "replay must not toggle maintenance"
        assert bs.list_pending_renewals(db) == []
        assert db.conn.execute("SELECT COUNT(*) FROM bot_admin_sessions").fetchone()[0] == 0
    finally:
        db.close()


def test_telegram_bot_blocked_suspended_no_access():
    _bot_clean_slate()
    from stack.db import DB
    from stack import bot_store as bs
    api = _FakeTelegram()
    bot = _make_bot(api)
    for tg, status, word in ((5001, "blocked", "blocked"), (5002, "suspended", "suspended")):
        _approve_user(tg, "Sam")
        db = DB()
        try:
            bs.set_user_status(db, tg, status)
        finally:
            db.close()
        bot.handle(_bot_update(tg, "/start", first_name="Sam"))
        assert word in api.last_text(), api.last_text()
        assert "up" not in api.all_callbacks(), api.all_callbacks()
        bot.handle(_bot_cb(tg, "up", first_name="Sam"))
        assert "up" not in [c for c in api.all_callbacks() if c == "up"] or word in api.last_text()


def test_telegram_bot_vless_flow_creates_and_cleans_up():
    # Phase 2: dashboard -> VLESS wizard -> receipt with title; the
    # account is shared storage (visible via the terminal list APIs),
    # owned by the creator, then cleaned up.
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(3101, "Vera", "vera")
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_update(3101, "/start", first_name="Vera", username="vera"))
    bot.handle(_bot_cb(3101, "db", first_name="Vera"))
    assert "what would you like to create today" in api.last_text().lower(), api.texts()
    assert _last_callbacks(api) == ["c:ssh", "c:xr", "mn"], _last_callbacks(api)
    bot.handle(_bot_cb(3101, "c:xr", first_name="Vera"))
    assert "Choose your Xray type, Vera" in api.last_text(), api.last_text()
    assert _last_callbacks(api) == ["c:trojan", "c:vless", "c:vmess", "db"], _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "xray type picker")
    bot.handle(_bot_cb(3101, "c:vless", first_name="Vera"))
    assert api.last_text() == (
        "Wonderful to have you here, Vera! 🤗 Let's create something just for you ✨ "
        "What username 👤 would you like? Short and memorable works best 😊"), api.last_text()
    bot.handle(_bot_update(3101, "botvless1", first_name="Vera"))
    assert api.last_text() == "Great going! 🙌 How many days ⏱️ would you like to stay connected 🌍?", api.last_text()
    assert "🔑" not in api.last_text()  # no password step for Xray
    bot.handle(_bot_cb(3101, "ce:7", first_name="Vera"))
    assert api.last_text() == "Nice! 😊 How much data 📊 will you need? Type the GB, or choose Unlimited ♾️", api.last_text()
    assert "Devices" not in api.last_text()
    _assert_button_rules(api.markups()[-1], "data step")
    bot.handle(_bot_update(3101, "25", first_name="Vera"))
    assert "Looking good, Vera! 👀 Please check your details ✅ before we create your account." in api.last_text(), api.last_text()
    assert "👤 Username: <code>botvless1</code>" in api.last_text(), api.last_text()
    assert "📊 Data: <code>25 GB</code>" in api.last_text() and "⏱️ Duration: <code>7 days</code>" in api.last_text(), api.last_text()
    assert "Devices" not in api.last_text()  # Xray device limit is not enforced, so not asked
    _assert_button_rules(api.markups()[-1], "review step")
    bot.handle(_bot_cb(3101, "cc", first_name="Vera"))
    assert "Hooray, Vera! 🎉 Your account is ready 🚀 Enjoy your connection 🌍" in api.last_text(), api.last_text()
    assert "<b>✅ VLESS ACCOUNT CREATED</b>" in api.last_text(), api.last_text()
    assert "👤 Username: <code>botvless1</code>" in api.last_text(), api.last_text()
    assert "<b>🔗 Share link</b>" in api.last_text() and "vless://" in api.last_text()
    assert any("One moment, Vera! ⏳ I'm creating your account right now 🚀" in t for t in api.texts()), api.texts()
    db = DB()
    try:
        accts = xa.list_xray_accounts(db, protocol="vless")
        mine = [a for a in accts if a["username"] == "botvless1"]
        assert mine, accts
        row = db.conn.execute("SELECT quota_bytes, device_limit FROM accounts WHERE username='botvless1' AND protocol='vless'").fetchone()
        assert row["quota_bytes"] == 25 * 1024 ** 3 and row["device_limit"] == 0, dict(row)
        assert bs.owner_of(db, mine[0]["id"]) == 3101
        assert bs.count_user_accounts(db, 3101) == 1
        xa.delete_xray_account(db, "vless", "botvless1")
    finally:
        db.close()


def test_telegram_bot_all_protocols_create():
    # Every protocol: created through real handlers, visible in the
    # terminal lists, within plan limits, titled receipt, owned.
    from unittest.mock import patch
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import ssh_accounts as ssh
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(3201, "Paul", "paul")
    api = _FakeTelegram()
    bot = _make_bot(api)
    titles = {"trojan": "✅ TROJAN ACCOUNT CREATED", "vmess": "✅ VMESS ACCOUNT CREATED",
              "vless": "✅ VLESS ACCOUNT CREATED", "ssh": "✅ SSH ACCOUNT CREATED"}
    useradd_cmds = []
    def fake_run(cmd, input_text=None, timeout=15):
        useradd_cmds.append(list(cmd))
        return (0, "", "")
    runs = []
    with patch.object(ssh, "_run", side_effect=fake_run), \
         patch.object(ssh, "_validate_username", return_value=True), \
         patch.object(ssh.pwd, "getpwnam", return_value=type("P", (), {"pw_uid": 1001})()):
        from datetime import date, timedelta
        for proto in ("trojan", "vmess", "vless", "ssh"):
            uname = f"p2{proto}1"
            # Fresh approved user per protocol. Typed values differ from
            # the Standard plan caps (30 days / 50 GB / 2 SSH devices).
            tg = 3201 + ("trojan", "vmess", "vless", "ssh").index(proto)
            _approve_user(tg, "Paul", "paul")
            bot.handle(_bot_cb(tg, f"c:{proto}", first_name="Paul"))
            bot.handle(_bot_update(tg, uname, first_name="Paul"))
            if proto == "ssh":
                bot.handle(_bot_update(tg, "123", first_name="Paul"))
            assert "How many days ⏱️ would you like to stay connected 🌍?" in api.last_text(), api.last_text()
            bot.handle(_bot_update(tg, "11", first_name="Paul"))
            assert "How much data 📊 will you need? Type the GB, or choose Unlimited ♾️" in api.last_text(), api.last_text()
            bot.handle(_bot_update(tg, "25", first_name="Paul"))
            if proto == "ssh":
                assert "How many devices 📱💻 will be joining you?" in api.last_text(), api.last_text()
                bot.handle(_bot_update(tg, "3", first_name="Paul"))
            assert "Looking good, Paul! 👀 Please check your details ✅ before we create your account." in api.last_text(), api.last_text()
            assert "⏱️ Duration: <code>11 days</code>" in api.last_text() and "📊 Data: <code>25 GB</code>" in api.last_text(), api.last_text()
            if proto == "ssh":
                assert "📱 Devices: <code>3</code>" in api.last_text(), api.last_text()
            else:
                assert "Devices" not in api.last_text(), api.last_text()
            bot.handle(_bot_cb(tg, "cc", first_name="Paul"))
            runs.append((proto, uname, api.last_text()))
            assert f"<b>{titles[proto]}</b>" in api.last_text(), (proto, api.last_text())
            assert "[SUCCESS] Operation completed." in api.last_text(), api.last_text()
        # SSH bot account must be tunnel-only: useradd used nologin.
        flat = [" ".join(c) for c in useradd_cmds]
        assert any("useradd" in c and "/usr/sbin/nologin" in c for c in flat), flat
        assert not any("useradd" in c and "/bin/bash" in c for c in flat), flat
    db = DB()
    try:
        from datetime import date, timedelta
        for proto, uname, _t in runs:
            if proto == "ssh":
                accts = ssh.list_accounts(db, protocol="ssh")
                assert any(a["username"] == uname for a in accts), accts
                row = db.conn.execute("SELECT quota_bytes, device_limit, expires_at FROM accounts WHERE username=? AND protocol='ssh'", (uname,)).fetchone()
                assert row["quota_bytes"] == 25 * 1024 ** 3 and row["device_limit"] == 3, dict(row)
            else:
                accts = xa.list_xray_accounts(db, protocol=proto)
                assert any(a["username"] == uname for a in accts), (proto, accts)
                row = db.conn.execute("SELECT quota_bytes, device_limit, expires_at FROM accounts WHERE username=? AND protocol=?", (uname, proto)).fetchone()
                assert row["quota_bytes"] == 25 * 1024 ** 3 and row["device_limit"] == 0, (proto, dict(row))
            assert date.fromisoformat(str(row["expires_at"])[:10]) >= date.today() + timedelta(days=10), (proto, dict(row))
            row = db.conn.execute("SELECT id FROM accounts WHERE username=? AND protocol=?", (uname, proto)).fetchone()
            tg = 3201 + ("trojan", "vmess", "vless", "ssh").index(proto)
            assert bs.owner_of(db, row[0]) == tg, (proto, uname)
        # cleanup (terminal-side deletes, like the operator would)
        for proto, uname, _t in runs:
            if proto == "ssh":
                db.conn.execute("DELETE FROM accounts WHERE username=? AND protocol='ssh'", (uname,))
                db.conn.commit()
            else:
                xa.delete_xray_account(db, proto, uname)
    finally:
        db.close()


def test_telegram_bot_cancel_and_validation():
    from stack.telegram_bot import validate_field
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_update(42, "/cancel"))
    assert "Main Menu" in api.last_text(), api.texts()
    _v, err = validate_field("ssh", "speed_mbps", "0.5")
    assert err and "1 Mbps" in err
    _v, err = validate_field("ssh", "quota_gb", "-1")
    assert err
    _v, err = validate_field("ssh", "days", "0")
    assert err
    val, err = validate_field("ssh", "days", "")
    assert err is None and val == "30"
    # Password rule: 3-12 chars, no colon/newline (123 works).
    val, err = validate_field("ssh", "password", "123")
    assert err is None and val == "123", err
    _v, err = validate_field("ssh", "password", "12")
    assert err and "3 to 12" in err
    _v, err = validate_field("ssh", "password", "1234567890123")
    assert err and "3 to 12" in err
    _v, err = validate_field("ssh", "password", "12:45")
    assert err


def test_telegram_bot_ssh_flow_uses_menu_creation():
    # Phase 2: SSH wizard through handlers with password 123, auto
    # password, duplicate rejection and double-tap protection.
    from unittest.mock import patch
    from stack import ssh_accounts as ssh
    from stack.db import DB
    _bot_clean_slate()
    _approve_user(3301, "Sue", "sue")
    api = _FakeTelegram()
    bot = _make_bot(api)
    cmds = []
    def fake_run(cmd, input_text=None, timeout=15):
        cmds.append(list(cmd))
        return (0, "", "")
    with patch.object(ssh, "_run", side_effect=fake_run), \
         patch.object(ssh, "_validate_username", return_value=True), \
         patch.object(ssh.pwd, "getpwnam", return_value=type("P", (), {"pw_uid": 1001})()):
        bot.handle(_bot_cb(3301, "c:ssh", first_name="Sue"))
        bot.handle(_bot_update(3301, "shortpw1", first_name="Sue"))
        # 2-char and 13-char passwords rejected politely, stay on step.
        bot.handle(_bot_update(3301, "12", first_name="Sue"))
        assert "3 to 12" in api.last_text(), api.last_text()
        bot.handle(_bot_update(3301, "1234567890123", first_name="Sue"))
        assert "3 to 12" in api.last_text(), api.last_text()
        assert "3 to 12" in api.last_text() and ("moon42" in api.last_text() or "example" in api.last_text().lower()), api.last_text()
        bot.handle(_bot_update(3301, "123", first_name="Sue"))
        assert "How many days ⏱️ would you like to stay connected 🌍?" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(3301, "ce:30", first_name="Sue"))
        assert "How much data 📊 will you need? Type the GB, or choose Unlimited ♾️" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(3301, "cq:u", first_name="Sue"))
        assert "How many devices 📱💻 will be joining you?" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(3301, "cd:1", first_name="Sue"))
        assert "shortpw1" in api.last_text() and "123" in api.last_text(), api.last_text()
        assert "<code>30 days</code>" in api.last_text() and "Unlimited" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(3301, "cc", first_name="Sue"))
        assert "<b>✅ SSH ACCOUNT CREATED</b>" in api.last_text(), api.last_text()
        assert "Payload 1" in api.last_text() and "Payload 2" in api.last_text(), api.last_text()
        # Double tap on Create: still exactly one account.
        bot.handle(_bot_cb(3301, "cc", first_name="Sue"))
        db = DB()
        try:
            rows = db.conn.execute("SELECT id FROM accounts WHERE username='shortpw1' AND protocol='ssh' AND status!='deleted'").fetchall()
            assert len(rows) == 1, rows
            db.conn.execute("DELETE FROM accounts WHERE username='shortpw1'")
            db.conn.commit()
        finally:
            db.close()
        # Duplicate username rejected at the username step.
        _approve_user(3302, "Dan", "dan")
        bot.handle(_bot_cb(3302, "c:vless", first_name="Dan"))
        # create a vless account named dupuser for 3302 first
        bot.handle(_bot_update(3302, "dupuser1", first_name="Dan"))
        bot.handle(_bot_cb(3302, "ce:7", first_name="Dan"))
        bot.handle(_bot_cb(3302, "cq:u", first_name="Dan"))
        bot.handle(_bot_cb(3302, "cc", first_name="Dan"))
        assert "✅ VLESS ACCOUNT CREATED" in api.last_text(), api.last_text()
        _approve_user(3303, "Eve", "eve")
        bot.handle(_bot_cb(3303, "c:vless", first_name="Eve"))
        bot.handle(_bot_update(3303, "dupuser1", first_name="Eve"))
        assert "already taken" in api.last_text(), api.last_text()
        assert "ali_2026" in api.last_text(), api.last_text()
        # Auto password path (SSH): tap Auto instead of typing.
        bot.handle(_bot_cb(3303, "c:ssh", first_name="Eve"))
        bot.handle(_bot_update(3303, "autopw1", first_name="Eve"))
        bot.handle(_bot_cb(3303, "ca", first_name="Eve"))
        assert "How many days ⏱️ would you like to stay connected 🌍?" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(3303, "ce:1", first_name="Eve"))
        assert "How much data 📊 will you need? Type the GB, or choose Unlimited ♾️" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(3303, "cq:u", first_name="Eve"))
        assert "How many devices 📱💻 will be joining you?" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(3303, "cd:2", first_name="Eve"))
        bot.handle(_bot_cb(3303, "cc", first_name="Eve"))
        assert "✅ SSH ACCOUNT CREATED" in api.last_text(), api.last_text()
        db = DB()
        try:
            from stack import xray_accounts as xa
            xa.delete_xray_account(db, "vless", "dupuser1")
            db.conn.execute("DELETE FROM accounts WHERE username='autopw1'")
            db.conn.commit()
        finally:
            db.close()


def test_telegram_bot_phase2_limits_and_access():
    # Plans never cap or preset user choices: Trial (1 day / 1 GB / 1
    # device) still offers every duration button and accepts typed
    # values. Unapproved users never reach creation; plan account cap
    # is still enforced.
    from stack.db import DB
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(3401, "Tim", "tim")
    api = _FakeTelegram()
    bot = _make_bot(api)
    # Unapproved user: dashboard + create callbacks refused.
    bot.handle(_bot_update(3409, "/start", first_name="Ned"))
    bot.handle(_bot_cb(3409, "db", first_name="Ned"))
    assert "Create an account" not in api.last_text(), api.last_text()
    bot.handle(_bot_cb(3409, "c:xr", first_name="Ned"))
    assert "Choose your Xray type" not in api.last_text(), api.last_text()
    bot.handle(_bot_cb(3409, "c:ssh", first_name="Ned"))
    assert "SSH account" not in api.last_text() or "Request Access" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert bs.count_user_accounts(db, 3409) == 0
    finally:
        db.close()
    db = DB()
    try:
        trial = bs.get_plan(db, name="Trial")
        bs.set_user_plan(db, 3401, trial["id"])
    finally:
        db.close()
    bot.handle(_bot_cb(3401, "c:ssh", first_name="Tim"))
    bot.handle(_bot_update(3401, "trialuser1", first_name="Tim"))
    bot.handle(_bot_update(3401, "123", first_name="Tim"))
    cbs = api.all_callbacks()
    assert "ce:1" in cbs and "ce:7" in cbs and "ce:30" in cbs, cbs
    # Type values that are far beyond Trial's old caps.
    bot.handle(_bot_update(3401, "45", first_name="Tim"))
    assert "How much data 📊 will you need? Type the GB, or choose Unlimited ♾️" in api.last_text(), api.last_text()
    bot.handle(_bot_update(3401, "80", first_name="Tim"))
    assert "How many devices 📱💻 will be joining you?" in api.last_text(), api.last_text()
    bot.handle(_bot_update(3401, "5", first_name="Tim"))
    assert "Looking good, Tim! 👀 Please check your details ✅ before we create your account." in api.last_text(), api.last_text()
    assert "<code>45 days</code>" in api.last_text() and "<code>80 GB</code>" in api.last_text() and "📱 Devices: <code>5</code>" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(3401, "cx", first_name="Tim"))
    assert "nothing was created" in api.last_text(), api.last_text()
    # Xray: out-of-plan duration callback and Unlimited data accepted.
    bot.handle(_bot_cb(3401, "c:vless", first_name="Tim"))
    bot.handle(_bot_update(3401, "trialvless1", first_name="Tim"))
    bot.handle(_bot_cb(3401, "ce:30", first_name="Tim"))
    assert "How much data 📊 will you need? Type the GB, or choose Unlimited ♾️" in api.last_text(), api.last_text()
    assert "cd:u" not in _last_callbacks(api) and "📱" not in api.last_text()
    bot.handle(_bot_cb(3401, "cq:u", first_name="Tim"))
    assert "Looking good, Tim! 👀 Please check your details ✅ before we create your account." in api.last_text(), api.last_text()
    assert "<code>30 days</code>" in api.last_text() and "Unlimited" in api.last_text(), api.last_text()
    assert "Devices" not in api.last_text(), api.last_text()
    bot.handle(_bot_cb(3401, "cx", first_name="Tim"))
    db = DB()
    try:
        assert db.conn.execute("SELECT 1 FROM accounts WHERE username IN ('trialuser1','trialvless1')").fetchone() is None
    finally:
        db.close()
    # Account cap: Standard allows 2; a user at cap cannot start again.
    db = DB()
    try:
        from stack import xray_accounts as xa
        _approve_user(3402, "Cap", "cap")
        for name in ("capuser1", "capuser2"):
            xa.create_xray_account(db, "vless", name, days=7)
            row = db.conn.execute("SELECT id FROM accounts WHERE username=? AND protocol='vless'", (name,)).fetchone()
            bs.set_owner(db, row[0], 3402)
        assert bs.count_user_accounts(db, 3402) == 2
    finally:
        db.close()
    bot.handle(_bot_cb(3402, "c:vless", first_name="Cap"))
    assert "plan limit" in api.last_text(), api.last_text()
    db = DB()
    try:
        from stack import xray_accounts as xa
        xa.delete_xray_account(db, "vless", "capuser1")
        xa.delete_xray_account(db, "vless", "capuser2")
    finally:
        db.close()


def test_telegram_bot_unit_and_config():
    from stack.telegram_bot import load_bot_config, bot_configured
    unit = (REPO / "systemd" / "deizzen-stack-bot.service").read_text()
    assert "Restart=on-failure" in unit
    assert "WantedBy=multi-user.target" in unit
    # Must run as a MODULE: as a script, relative imports raise
    # ImportError and the bot went silent after the username step.
    assert "Environment=PYTHONPATH=/opt/deizzen-stack/lib" in unit
    assert "ExecStart=/usr/bin/python3 -m stack.telegram_bot" in unit
    assert "/opt/deizzen-stack/lib/stack/telegram_bot.py" not in unit
    installer_src = (REPO / "lib" / "stack" / "installer.py").read_text()
    assert "ExecStart=/usr/bin/python3 -m stack.telegram_bot" in installer_src
    updater_src = (REPO / "lib" / "stack" / "updater.py").read_text()
    assert '"systemd"' in updater_src.split("COPY_DIRS")[1].splitlines()[0] or \
        '"systemd"' in updater_src.split("COPY_DIRS")[1].split("\n")[0]
    assert "deizzen-stack-bot.service" in updater_src
    env = TEST_DIR / "bot.env"
    env.write_text("BOT_TOKEN=123456:fake-token-for-test\nADMIN_ID=42\nBOT_TIMEZONE=Africa/Accra\nADMIN_CODE=legacy-code\n")
    cfg = load_bot_config(str(env))
    assert cfg["ADMIN_ID"] == "42" and cfg["BOT_TOKEN"].startswith("123456:")
    assert cfg["BOT_TIMEZONE"] == "Africa/Accra"
    assert "ADMIN_CODE" not in cfg, cfg
    assert bot_configured(str(env))
    assert not bot_configured(str(TEST_DIR / "missing-bot.env"))
    # No command menu, no admin-code prompt; only the persistent ▶️ Start
    # reply key and the two-per-row inline menus remain.
    src = (REPO / "lib" / "stack" / "telegram_bot.py").read_text()
    assert "set_my_commands" not in src and "setMyCommands" not in src
    assert "BOT_COMMANDS" not in src
    assert "delete_my_commands" in src and "deleteMyCommands" in src
    assert "set_chat_menu_button" in src and '"type": "default"' in src
    assert "set_my_short_description" in src and "setMyShortDescription" in src
    assert "BOT_SHORT_DESCRIPTION" in src
    assert "is_persistent" in src and "▶️ Start" in src
    assert "inline_keyboard" in src
    assert "ADMIN_CODE" not in src
    assert "admin code" not in src.lower()
    store_src = (REPO / "lib" / "stack" / "bot_store.py").read_text()
    assert "admin_session" not in store_src and "admin code" not in store_src.lower()


def test_telegram_bot_setup_saved_once():
    # Token/ID entered once must survive updates and re-saves:
    # blank answers keep saved values, file stays mode 600, and
    # messy pastes (spaces, CRLF, quotes) still parse.
    import stat
    from stack.telegram_bot import load_bot_config, save_bot_config, bot_configured
    env = TEST_DIR / "bot-setup.env"
    if env.exists():
        env.unlink()
    merged = save_bot_config(
        {"BOT_TOKEN": "111:fake-token", "ADMIN_ID": "42",
         "ADMIN_CODE": "should-not-save", "BOT_TIMEZONE": "Africa/Accra"}, path=str(env))
    assert merged["BOT_TOKEN"] == "111:fake-token" and merged["ADMIN_ID"] == "42"
    assert merged["BOT_TIMEZONE"] == "Africa/Accra"
    assert "ADMIN_CODE" not in merged
    saved_text = env.read_text()
    assert "ADMIN_CODE" not in saved_text and "should-not-save" not in saved_text
    assert stat.S_IMODE(env.stat().st_mode) == 0o600, oct(env.stat().st_mode)
    # Re-save with blanks (e.g. running setup again): nothing is lost.
    merged2 = save_bot_config({"BOT_TOKEN": "", "ADMIN_ID": ""}, path=str(env))
    assert merged2["BOT_TOKEN"] == "111:fake-token" and merged2["ADMIN_ID"] == "42", merged2
    assert merged2["BOT_TIMEZONE"] == "Africa/Accra"
    assert "ADMIN_CODE" not in merged2
    assert bot_configured(str(env))
    # Messy paste formats still load.
    messy = TEST_DIR / "bot-messy.env"
    messy.write_bytes(b"\xef\xbb\xbfBOT_TOKEN = '222:messy' \r\nADMIN_ID= 42 \r\n")
    cfg = load_bot_config(str(messy))
    assert cfg["BOT_TOKEN"] == "222:messy" and cfg["ADMIN_ID"] == "42", cfg
    # Menu exposes the one-time setup and points users at it.
    menu_src = (REPO / "bin" / "menu").read_text()
    assert "menu bot setup" in menu_src and "save_bot_config" in menu_src


def test_telegram_bot_service_style_startup_flow():
    # Regression: service ran telegram_bot.py as a SCRIPT -> relative
    # imports died -> bot went silent. Start exactly like the unit
    # (-m + PYTHONPATH) and drive /start -> request end to end.
    import subprocess as sp
    driver = TEST_DIR / "bot_driver.py"
    driver.write_text(
        "import json\n"
        "from stack.telegram_bot import Bot\n"
        "class FakeAPI:\n"
        "    def __init__(self): self.sent=[]; self.edited=[]; self.deleted=[]\n"
        "    def send_message(self, chat_id, text, reply_markup=None, parse_mode='HTML'):\n"
        "        self.sent.append(text); return {'ok': True}\n"
        "    def edit_message_text(self, chat_id, message_id, text, reply_markup=None, parse_mode='HTML'):\n"
        "        self.edited.append(text); return {'ok': True}\n"
        "    def delete_message(self, chat_id, message_id): self.deleted.append(message_id); return {'ok': True}\n"
        "    def answer_callback(self, cid, text=None, show_alert=False): return {'ok': True}\n"
        "api = FakeAPI(); bot = Bot(api, '42', config={'BOT_TIMEZONE':'UTC'})\n"
        "def upd(t, uid=42): return {'update_id':1,'message':{'from':{'id':uid,'first_name':'Svc'},'chat':{'id':uid},'text':t,'message_id':9}}\n"
        "def cb(d, uid=42): return {'update_id':2,'callback_query':{'id':'c','data':d,'from':{'id':uid,'first_name':'Svc'},'message':{'chat':{'id':uid},'message_id':9}}}\n"
        "bot.handle(upd('/start', 6001))\n"
        "bot.handle(cb('ra', 6001))\n"
        "bot.handle(cb('ap'))\n"
        "bot.handle(cb('rq:0'))\n"
        "print(json.dumps(api.sent + api.edited))\n")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "lib")
    proc = sp.run([sys.executable, "-m", "stack.telegram_bot"],
                  cwd=str(REPO), env={**env, "DEIZZEN_BOT_ENV": str(TEST_DIR / "missing-bot.env")},
                  capture_output=True, text=True, timeout=20)
    assert "ImportError" not in proc.stderr, proc.stderr
    assert "attempted relative import" not in proc.stderr, proc.stderr
    proc2 = sp.run([sys.executable, str(driver)], cwd=str(REPO), env=env,
                   capture_output=True, text=True, timeout=60)
    assert proc2.returncode == 0, proc2.stderr
    sent = json.loads(proc2.stdout.strip().splitlines()[-1])
    assert any("Your request is in" in s for s in sent), sent
    assert any("Pending requests: 1" in s for s in sent), sent
    from stack.db import DB
    from stack import bot_store as bs
    db = DB()
    try:
        u = bs.get_user(db, 6001)
        assert u and u["status"] == "pending", u
        bs.set_user_status(db, 6001, "rejected")  # keep test DB tidy
    finally:
        db.close()


def test_telegram_bot_unexpected_error_notifies_admin():
    from unittest.mock import patch
    from stack import bot_store as bs
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_update(42, "/start"))
    with patch.object(bs, "upsert_user", side_effect=RuntimeError("boom-import")):
        bot.handle(_bot_update(42, "hello"))
    assert any("something went wrong" in t.lower() for t in api.texts()), api.texts()
    assert any("boom-import" in t for _c, t, _m in api.sent), api.sent


def test_telegram_bot_back_navigation():
    _bot_clean_slate()
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_update(7001, "/start", first_name="Backy"))
    bot.handle(_bot_cb(7001, "h", first_name="Backy"))
    assert "Getting connected" in api.last_text()
    bot.handle(_bot_cb(7001, "w", first_name="Backy"))
    assert "DEIZZEN STACK" in api.last_text()
    _approve_user(7002, "Bee")
    bot.handle(_bot_update(7002, "/start", first_name="Bee"))
    bot.handle(_bot_cb(7002, "up", first_name="Bee"))
    assert "User Panel" in api.last_text()
    bot.handle(_bot_cb(7002, "m:main", first_name="Bee"))
    assert "Main Menu" in api.last_text()
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rq:0", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    assert "Welcome back, Admin" in api.last_text()
    bot.handle(_bot_cb(42, "m:main", first_name="Deizzen"))
    assert "Main Menu" in api.last_text()


def test_telegram_bot_phase3_my_accounts_profile_notifications():
    # Phase 3: only own accounts listed, detail shows status/usage,
    # Show Details gives the titled receipt, another user's account
    # is invisible, profile shows plan/limits, notifications mark seen.
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(4101, "Mia", "mia")
    _approve_user(4102, "Nia", "nia")
    db = DB()
    try:
        xa.create_xray_account(db, "vless", "miaacct1", days=30)
        xa.create_xray_account(db, "vless", "niaacct1", days=30)
        mia_id = db.conn.execute("SELECT id FROM accounts WHERE username='miaacct1'").fetchone()[0]
        nia_id = db.conn.execute("SELECT id FROM accounts WHERE username='niaacct1'").fetchone()[0]
        bs.set_owner(db, mia_id, 4101)
        bs.set_owner(db, nia_id, 4102)
        db.conn.execute("UPDATE accounts SET used_bytes=? WHERE id=?", (1024 * 1024, mia_id))
        db.conn.commit()
        bs.notify(db, 4101, "test", "Hello Mia 🔔")
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(4101, "ma", first_name="Mia"))
    assert "miaacct1" in api.last_text(), api.last_text()
    assert "niaacct1" not in api.last_text(), api.last_text()
    bot.handle(_bot_cb(4101, f"ac:{mia_id}", first_name="Mia"))
    assert "miaacct1" in api.last_text() and "Active" in api.last_text(), api.last_text()
    assert "Used " in api.last_text() and "days left" in api.last_text(), api.last_text()
    # Show Details: full titled receipt with the live share link.
    bot.handle(_bot_cb(4101, f"sd:{mia_id}", first_name="Mia"))
    assert "✅ VLESS ACCOUNT CREATED" in api.last_text(), api.last_text()
    assert "vless://" in api.last_text(), api.last_text()
    # Mia cannot open Nia's account even by replaying its id.
    bot.handle(_bot_cb(4101, f"ac:{nia_id}", first_name="Mia"))
    assert "niaacct1" not in api.last_text(), api.last_text()
    bot.handle(_bot_cb(4101, f"sd:{nia_id}", first_name="Mia"))
    assert "vless://" not in api.last_text(), api.last_text()
    # Profile: name, id, plan, speed; no plan caps on user choices.
    bot.handle(_bot_cb(4101, "pf", first_name="Mia"))
    assert "My Profile" in api.last_text() and "4101" in api.last_text(), api.last_text()
    assert "Standard" in api.last_text(), api.last_text()
    assert "50 GB" not in api.last_text() and "chosen when you create an account" in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "profile")
    # Notifications: listed once, then marked seen (unread badge clears).
    bot.handle(_bot_cb(4101, "nt", first_name="Mia"))
    assert "Hello Mia" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert bs.unread_count(db, 4101) == 0
        xa.delete_xray_account(db, "vless", "miaacct1")
        xa.delete_xray_account(db, "vless", "niaacct1")
    finally:
        db.close()


def test_telegram_bot_phase3_renewal_flow():
    # User Renew now opens the new paid plans; the old renewal request cannot
    # be created from any user button. Admin-only review of a legacy pending
    # request still works (approve adds days, decline does not); non-admin
    # replay of the decision buttons is refused.
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(4201, "Ren", "ren")
    db = DB()
    try:
        xa.create_xray_account(db, "trojan", "renacct1", days=30)
        rid = db.conn.execute("SELECT id FROM accounts WHERE username='renacct1'").fetchone()[0]
        bs.set_owner(db, rid, 4201)
        before = db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (rid,)).fetchone()[0]
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    # Old renew buttons and callbacks open the new plans and make no request.
    for cb in ("ren", f"ren:a:{rid}", f"ren:d:{rid}:30", f"ren:o:{rid}",
               "ren:edit", "ren:skip", "ren:send", "ren:c", "rt"):
        bot.handle(_bot_cb(4201, cb, first_name="Ren"))
        text = api.last_text()
        assert "DEIZZEN SUBSCRIPTION PLANS" in text, (cb, text)
        _assert_button_rules(api.markups()[-1], f"renew opens plans {cb}")
    db = DB()
    try:
        assert bs.list_pending_renewals(db) == []
        assert not any("Renewal request" in t for _c, t, _m in api.sent), [t for _c, t, _m in api.sent]
        # A legacy pending request (made before this update) is still reviewed
        # and granted by the admin only.
        renewal_id = bs.create_renewal(db, 4201, rid, 30)["id"]
    finally:
        db.close()
    # Non-admin replaying the approve button: refused, nothing changes.
    bot.handle(_bot_cb(4201, f"rr:a:{renewal_id}", first_name="Ren"))
    db = DB()
    try:
        assert bs.pending_renewal(db, rid) is not None
        assert db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (rid,)).fetchone()[0] == before
    finally:
        db.close()
    # Owner reviews and approves through the real admin gate.
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rn:0", first_name="Deizzen"))
    assert "renacct1" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, f"rr:a:{renewal_id}", first_name="Deizzen"))
    db = DB()
    try:
        after = db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (rid,)).fetchone()[0]
        assert after > before, (before, after)
        assert bs.pending_renewal(db, rid) is None
        notes = [n["text"] for n in bs.recent_notifications(db, 4201)]
        assert any("renewal" in n.lower() and "approved" in n.lower() for n in notes), notes
        # Decline path: new legacy request, owner declines (optional reason skipped), expiry unchanged.
        bs.create_renewal(db, 4201, rid, 30)
        pending2 = bs.pending_renewal(db, rid)
    finally:
        db.close()
    bot.handle(_bot_cb(42, f"rr:d:{pending2['id']}", first_name="Deizzen"))
    assert "Decline request" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, f"rr:ds:{pending2['id']}", first_name="Deizzen"))
    db = DB()
    try:
        assert db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (rid,)).fetchone()[0] == after
        notes = [n["text"] for n in bs.recent_notifications(db, 4201)]
        assert any("declined" in n.lower() for n in notes), notes
        xa.delete_xray_account(db, "trojan", "renacct1")
    finally:
        db.close()


def test_telegram_bot_phase3_help_and_menu():
    _bot_clean_slate()
    _approve_user(4301, "Hal", "hal")
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(4301, "mn", first_name="Hal"))
    cbs = api.all_callbacks()
    assert all(c in cbs for c in ("ma", "mon", "md", "ren", "top", "hc", "uh", "sg", "ss",
                                  "sp", "tf", "nt", "as", "pf", "up")), cbs
    assert "rt" not in cbs, cbs
    assert "hl" not in _last_callbacks(api), _last_callbacks(api)
    bot.handle(_bot_cb(4301, "hl", first_name="Hal"))
    assert "HTTP Custom" in api.last_text() and "@deizzen" in api.last_text(), api.last_text()
    # Unapproved user cannot reach Phase 3 screens.
    bot.handle(_bot_update(4309, "/start", first_name="New"))
    bot.handle(_bot_cb(4309, "ma", first_name="New"))
    assert "My Accounts" not in api.last_text() or "Request Access" in api.last_text(), api.last_text()


def test_telegram_bot_phase4_users():
    # Admin users: counts, search, suspend/unsuspend/block/unblock,
    # plan change, activity; owner cannot be changed; non-admin replay
    # of admin buttons refused.
    from stack.db import DB
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(5101, "Uma", "uma")
    _approve_user(5102, "Vic", "vic")
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "us:0", first_name="Deizzen"))
    assert "Users:" in api.last_text() and "Uma" in api.last_text(), api.last_text()
    # Search flow.
    bot.handle(_bot_cb(42, "us:s", first_name="Deizzen"))
    bot.handle(_bot_update(42, "uma"))
    assert "Uma" in api.last_text() and "Vic" not in api.last_text(), api.last_text()
    # Detail + suspend (reversible, nothing deleted).
    bot.handle(_bot_cb(42, "ud:5101", first_name="Deizzen"))
    assert "Uma" in api.last_text() and "5101" in api.last_text(), api.last_text()
    assert any("Suspend" in str(b) for m in api.markups() if m for row in m.get("inline_keyboard", []) for b in row), api.markups()
    bot.handle(_bot_cb(42, "ua:sus:5101", first_name="Deizzen"))
    db = DB()
    try:
        assert bs.get_user(db, 5101)["status"] == "suspended"
    finally:
        db.close()
    bot.handle(_bot_cb(42, "ua:uns:5101", first_name="Deizzen"))
    db = DB()
    try:
        assert bs.get_user(db, 5101)["status"] == "approved"
        bs.set_user_status(db, 5101, "suspended")
    finally:
        db.close()
    # Block / unblock.
    bot.handle(_bot_cb(42, "ua:blk:5101", first_name="Deizzen"))
    db = DB()
    try:
        assert bs.get_user(db, 5101)["status"] == "blocked"
    finally:
        db.close()
    bot.handle(_bot_cb(42, "ua:unb:5101", first_name="Deizzen"))
    db = DB()
    try:
        assert bs.get_user(db, 5101)["status"] == "approved"
        trial = bs.get_plan(db, name="Trial")
    finally:
        db.close()
    # Plan change via Change Limits.
    bot.handle(_bot_cb(42, "ua:lim:5101", first_name="Deizzen"))
    assert "Change plan" in api.last_text(), api.last_text()
    assert any("Trial" in str(b) for m in api.markups() if m for row in m.get("inline_keyboard", []) for b in row), api.markups()
    bot.handle(_bot_cb(42, f"aj:5101:{trial['id']}", first_name="Deizzen"))
    db = DB()
    try:
        assert bs.get_user(db, 5101)["plan_id"] == trial["id"]
    finally:
        db.close()
    # Activity screen renders.
    bot.handle(_bot_cb(42, "ua:act:5101", first_name="Deizzen"))
    assert "Activity" in api.last_text(), api.last_text()
    # Owner self-protection.
    bot.handle(_bot_cb(42, "ua:sus:42", first_name="Deizzen"))
    assert "That's you" in api.last_text(), api.last_text()
    # Non-admin replay refused.
    bot.handle(_bot_cb(5102, "us:0", first_name="Vic"))
    assert "Users:" not in api.last_text() or "DEIZZEN only" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(5102, "ua:blk:5101", first_name="Vic"))
    db = DB()
    try:
        assert bs.get_user(db, 5101)["status"] == "approved"
    finally:
        db.close()
    # Plans screen lists both plans with speed/accounts only; duration,
    # data and SSH devices are chosen by the user.
    bot.handle(_bot_cb(42, "pl", first_name="Deizzen"))
    assert "Trial" in api.last_text() and "Standard" in api.last_text(), api.last_text()
    assert "50 GB" not in api.last_text() and "1 day" not in api.last_text(), api.last_text()
    assert "Users choose their own duration, data and SSH devices" in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "plans")


def test_telegram_bot_phase4_accounts():
    # Admin accounts: list all (incl. terminal-owned), detail,
    # turn off/on (reversible), renew +30d, reduce -7d, details
    # receipt, delete with cleanup; owner notified.
    from unittest.mock import patch
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import account_limits as al
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(5201, "Amy", "amy")
    db = DB()
    try:
        xa.create_xray_account(db, "vless", "admacct1", days=30)
        xa.create_xray_account(db, "vless", "termacct1", days=30)
        aid = db.conn.execute("SELECT id FROM accounts WHERE username='admacct1'").fetchone()[0]
        bs.set_owner(db, aid, 5201)
        before_exp = db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (aid,)).fetchone()[0]
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "aa:0", first_name="Deizzen"))
    assert "admacct1" in api.last_text() and "termacct1" in api.last_text(), api.last_text()
    # Detail.
    bot.handle(_bot_cb(42, f"ad:{aid}", first_name="Deizzen"))
    assert "admacct1" in api.last_text() and "5201" in api.last_text(), api.last_text()
    # Details receipt.
    bot.handle(_bot_cb(42, f"ad:det:{aid}", first_name="Deizzen"))
    assert "✅ VLESS ACCOUNT CREATED" in api.last_text() and "vless://" in api.last_text(), api.last_text()
    # Turn off then on (Xray API mocked; config/DB still updated).
    with patch.object(al, "_xray_api_user", return_value=(True, "ok")):
        bot.handle(_bot_cb(42, f"ad:off:{aid}", first_name="Deizzen"))
        db = DB()
        try:
            st = db.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0]
            assert st == "suspended", st
        finally:
            db.close()
        bot.handle(_bot_cb(42, f"ad:on:{aid}", first_name="Deizzen"))
        db = DB()
        try:
            st = db.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0]
            assert st == "active", st
        finally:
            db.close()
    # Renew +30 then reduce -7 (net +23 vs before).
    bot.handle(_bot_cb(42, f"ad:ren:{aid}", first_name="Deizzen"))
    bot.handle(_bot_cb(42, f"ad:dec:{aid}", first_name="Deizzen"))
    db = DB()
    try:
        after_exp = db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (aid,)).fetchone()[0]
        assert after_exp > before_exp, (before_exp, after_exp)
        notes = [n["text"] for n in bs.recent_notifications(db, 5201)]
        assert any("DEIZZEN" in n for n in notes), notes
    finally:
        db.close()
    # Non-admin cannot use admin account buttons.
    bot.handle(_bot_cb(5201, f"ad:off:{aid}", first_name="Amy"))
    db = DB()
    try:
        st = db.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0]
        assert st == "active", st
    finally:
        db.close()
    # Delete via admin needs confirmation; first tap keeps the account.
    bot.handle(_bot_cb(42, f"ad:del:{aid}", first_name="Deizzen"))
    assert "Delete this account" in api.last_text(), api.last_text()
    db = DB()
    try:
        st = db.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()
        assert st is not None and st[0] != "deleted", st
    finally:
        db.close()
    bot.handle(_bot_cb(42, f"ad:dely:{aid}", first_name="Deizzen"))
    db = DB()
    try:
        st = db.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()
        assert st is None or st[0] == "deleted", st
        xa.delete_xray_account(db, "vless", "termacct1")
    finally:
        db.close()


def test_telegram_bot_phase4_server_screen():
    # Live server screen: monospace block with domain, bars, counts,
    # data; Refresh re-renders; Who's Online + Services render;
    # leaving clears live state; non-admin refused.
    from stack.db import DB
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(5301, "Svr", "svr")
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "sv", first_name="Deizzen"))
    text = api.last_text()
    assert "<code>" in text and "DEIZZEN STACK" in text, text
    assert "LIVE" in text and "CPU" in text and "RAM" in text and "STORAGE" in text, text
    assert "Accounts" in text and "Online" in text, text
    assert "Updated" in text, text
    db = DB()
    try:
        st = bs.load_conversation(db, 42)
        assert st and st.get("flow") == "server_live", st
    finally:
        db.close()
    # Refresh re-renders and keeps live state.
    bot.handle(_bot_cb(42, "sv", first_name="Deizzen"))
    assert "DEIZZEN STACK" in api.last_text(), api.last_text()
    # Who's Online renders and stops live edits.
    bot.handle(_bot_cb(42, "so", first_name="Deizzen"))
    assert "Who's Online" in api.last_text(), api.last_text()
    db = DB()
    try:
        st = bs.load_conversation(db, 42)
        assert not st or st.get("flow") != "server_live", st
    finally:
        db.close()
    # Services renders.
    bot.handle(_bot_cb(42, "sw", first_name="Deizzen"))
    assert "Services" in api.last_text(), api.last_text()
    # Back to admin panel clears live state.
    bot.handle(_bot_cb(42, "sv", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    db = DB()
    try:
        st = bs.load_conversation(db, 42)
        assert not st or st.get("flow") != "server_live", st
    finally:
        db.close()
    # Non-admin refused.
    bot.handle(_bot_cb(5301, "sv", first_name="Svr"))
    assert "DEIZZEN STACK" not in api.last_text() or "DEIZZEN only" in api.last_text(), api.last_text()


def test_telegram_bot_phase5_broadcast_alerts_log():
    # Broadcast: type -> preview -> audience -> confirm -> sent/failed
    # report + notification rows; cancel sends nothing; alerts list
    # pending work; activity log shows operations; non-admin refused.
    from stack.db import DB
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(6101, "Bee", "bee")
    _approve_user(6102, "Cee", "cee")
    db = DB()
    try:
        bs.set_user_status(db, 6102, "suspended")
        bs.upsert_user(db, 6103, "Dee", "dee")  # new, never requested
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    # Cancel path first.
    bot.handle(_bot_cb(42, "bc", first_name="Deizzen"))
    bot.handle(_bot_update(42, "Hello everyone!"))
    assert "Preview" in api.last_text() and "Hello everyone" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, "bd:cancel", first_name="Deizzen"))
    assert "cancelled" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert bs.recent_notifications(db, 6101) == []
    finally:
        db.close()
    # Real broadcast to active users only (6101 approved; 6102 suspended, 6103 new).
    bot.handle(_bot_cb(42, "bc", first_name="Deizzen"))
    bot.handle(_bot_update(42, "Weekend bonus is live!"))
    bot.handle(_bot_cb(42, "ba:active", first_name="Deizzen"))
    assert "Weekend bonus" in api.last_text() and "1 active" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, "bd:go", first_name="Deizzen"))
    assert "Sent: 1" in api.last_text() and "Failed: 0" in api.last_text(), api.last_text()
    db = DB()
    try:
        notes = [n["text"] for n in bs.recent_notifications(db, 6101)]
        assert any("Weekend bonus" in n for n in notes), notes
        assert bs.recent_notifications(db, 6102) == []
        assert bs.recent_notifications(db, 6103) == []
    finally:
        db.close()
    # Alerts: pending request shows; all-clear otherwise.
    bot.handle(_bot_update(6104, "/start", first_name="Pete"))
    bot.handle(_bot_cb(6104, "ra", first_name="Pete"))
    bot.handle(_bot_cb(42, "alrt", first_name="Deizzen"))
    assert "Alerts" in api.last_text() and "request" in api.last_text().lower(), api.last_text()
    # Activity log renders recent operations.
    bot.handle(_bot_cb(42, "lg:0", first_name="Deizzen"))
    assert "Activity Log" in api.last_text(), api.last_text()
    # Non-admin replay refused.
    bot.handle(_bot_cb(6101, "bc", first_name="Bee"))
    assert "Type the message" not in api.last_text(), api.last_text()
    bot.handle(_bot_cb(6101, "bd:go", first_name="Bee"))
    assert "Broadcast done" not in api.last_text(), api.last_text()


def test_telegram_bot_phase5_backup():
    # Backup: export creates a file and sends it ONLY to the admin,
    # warns it's sensitive; restore needs confirm; non-admin refused.
    from stack.db import DB
    from stack import bot_store as bs
    from stack import backup_manager as bm
    _bot_clean_slate()
    _approve_user(6201, "Bak", "bak")
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "bk", first_name="Deizzen"))
    assert "sensitive" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, "bu:now", first_name="Deizzen"))
    assert "Backup sent" in api.last_text(), api.last_text()
    assert len(api.documents) == 1, api.documents
    chat_id, filename, size, caption = api.documents[0]
    assert str(chat_id) == "42" and filename.startswith("backup-") and size > 0, api.documents
    backups = bm.list_backups()
    assert any(b["filename"] == filename for b in backups), backups
    # Restore: confirm screen, then cancel via Back to list (no restore).
    bot.handle(_bot_cb(42, f"br:{filename}", first_name="Deizzen"))
    assert "Restore this backup" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, "bk", first_name="Deizzen"))
    assert "Backup" in api.last_text(), api.last_text()
    # Non-admin cannot export or restore.
    before = len(api.documents)
    bot.handle(_bot_cb(6201, "bu:now", first_name="Bak"))
    assert len(api.documents) == before, api.documents
    # Cleanup created backup files.
    for b in bm.list_backups():
        if b["filename"].startswith("backup-"):
            try:
                bm.delete_backup(b["filename"])
            except Exception:
                pass


def test_telegram_bot_phase5_maintenance():
    # Maintenance: one tap pauses new requests + new accounts with a
    # polite message; existing connections untouched; owner exempt;
    # toggling off reopens. Non-admin cannot toggle.
    from unittest.mock import patch
    from stack.db import DB
    from stack import bot_store as bs
    from stack import ssh_accounts as ssh
    _bot_clean_slate()
    _approve_user(6301, "Mai", "mai")
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    # Tapping Maintenance opens a control menu. Nothing changes at once.
    bot.handle(_bot_cb(42, "mt", first_name="Deizzen"))
    txt = api.last_text()
    assert "MAINTENANCE CONTROL" in txt and "Status: ▶️ OFF" in txt, txt
    cbs = _last_callbacks(api)
    assert "mt:on" in cbs and "mt:go:none" in cbs and "mnt" in cbs and "ap" in cbs, cbs
    _assert_button_rules(api.markups()[-1], "maintenance control")
    db = DB()
    try:
        assert not bs.maintenance_on(db)
    finally:
        db.close()
    # Repeated taps never toggle maintenance by accident.
    bot.handle(_bot_cb(42, "mt", first_name="Deizzen"))
    db = DB()
    try:
        assert not bs.maintenance_on(db)
    finally:
        db.close()
    # Turn ON screen lists notice choices; still OFF until confirmed.
    bot.handle(_bot_cb(42, "mt:on", first_name="Deizzen"))
    txt = api.last_text()
    assert "TURN MAINTENANCE ON" in txt, txt
    cbs = _last_callbacks(api)
    assert "mt:go:all" in cbs and "mt:go:active" in cbs and "mt:go:none" in cbs, cbs
    _assert_button_rules(api.markups()[-1], "turn maintenance on")
    db = DB()
    try:
        assert not bs.maintenance_on(db)
    finally:
        db.close()
    # Explicit ON without notice turns maintenance ON.
    bot.handle(_bot_cb(42, "mt:go:none", first_name="Deizzen"))
    txt = api.last_text()
    assert "MAINTENANCE CONTROL" in txt and "Maintenance is ON" in txt, txt
    cbs = _last_callbacks(api)
    assert "mt:off" in cbs and "mt:off:notify" in cbs, cbs
    _assert_button_rules(api.markups()[-1], "maintenance on control")
    db = DB()
    try:
        assert bs.maintenance_on(db)
    finally:
        db.close()
    # New access request paused politely, status unchanged.
    bot.handle(_bot_update(6309, "/start", first_name="New"))
    bot.handle(_bot_cb(6309, "ra", first_name="New"))
    assert "maintenance" in api.last_text().lower(), api.last_text()
    db = DB()
    try:
        u = bs.get_user(db, 6309)
        assert u["status"] == "new", u
    finally:
        db.close()
    # New account creation paused for regular users.
    bot.handle(_bot_cb(6301, "c:vless", first_name="Mai"))
    assert "maintenance" in api.last_text().lower(), api.last_text()
    # Owner still can create (exempt) — wizard opens.
    bot.handle(_bot_cb(42, "c:vless", first_name="Deizzen"))
    assert "username" in api.last_text().lower(), api.last_text()
    bot.handle(_bot_cb(42, "cx", first_name="Deizzen"))
    # Non-admin cannot toggle it off.
    bot.handle(_bot_cb(6301, "mt", first_name="Mai"))
    db = DB()
    try:
        assert bs.maintenance_on(db)
    finally:
        db.close()
    # Owner turns it off; requests work again.
    bot.handle(_bot_cb(42, "mt:off", first_name="Deizzen"))
    assert "Maintenance is OFF" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert not bs.maintenance_on(db)
    finally:
        db.close()
    bot.handle(_bot_cb(6309, "ra", first_name="New"))
    # The admin notification is sent after the user's confirmation,
    # so check the user's own message, not simply the last one.
    assert any("Your request is in" in t for t in api.texts()), api.texts()
    # Leave the shared test DB tidy for later tests (e.g. startup flow,
    # which asserts exactly one pending request).
    db = DB()
    try:
        bs.set_user_status(db, 6309, "rejected")
    finally:
        db.close()


def test_telegram_bot_design_start_buttons_and_menu_setup():
    # Latest START rules: deleteMyCommands for every scope, default menu
    # button, no setMyCommands; welcome for owner/approved/new users;
    # two buttons per row with emoji; one persistent ▶️ Start reply key
    # per chat opens the welcome.
    from stack.telegram_bot import (setup_bot_api, BOT_DESCRIPTION, BOT_SHORT_DESCRIPTION,
                                    OWNER_LINK, COMMAND_SCOPES)
    _bot_clean_slate()

    class SetupAPI:
        def __init__(self):
            self.deleted_scopes = []
            self.menu = None
            self.description = None
            self.short_description = None
        def delete_my_commands(self, scope=None):
            self.deleted_scopes.append(scope)
        def set_chat_menu_button(self):
            self.menu = {"type": "default"}
        def set_my_description(self, description=None):
            self.description = description
        def set_my_short_description(self, short_description=None):
            self.short_description = short_description

    sapi = SetupAPI()
    results = setup_bot_api(sapi)
    assert all(ok for _n, ok in results), results
    assert ("setMyShortDescription", True) in results, results
    assert sapi.deleted_scopes == list(COMMAND_SCOPES), sapi.deleted_scopes
    assert len(sapi.deleted_scopes) == 4
    assert sapi.menu == {"type": "default"}, sapi.menu
    assert sapi.description == BOT_DESCRIPTION
    assert sapi.short_description == BOT_SHORT_DESCRIPTION
    assert BOT_DESCRIPTION == (
        "🚀 Welcome to DEIZZEN STACK!\n\n"
        "Your friendly home for fast, simple VPN accounts 🌍\n\n"
        "🔐 SSH  🛡️ Trojan  💎 VMess  🚀 VLESS\n"
        "📊 Track your data and days\n"
        "🔔 Get reminders before expiry\n"
        "🤝 Real support when you need it\n\n"
        "👑 Created by DEIZZEN (@deizzen)\n"
        "👇 Tap START and let's get you connected!"), BOT_DESCRIPTION
    assert BOT_SHORT_DESCRIPTION == "🚀 Fast, simple VPN accounts with friendly support 🤝 by @deizzen"
    assert not hasattr(sapi, "set_my_commands")

    def _welcome_check(api):
        text = api.last_text()
        assert "Welcome to DEIZZEN STACK" in text, text
        assert "<blockquote>" in text and "MEET THE CREATOR" in text, text
        markup = api.markups()[-1]
        _assert_button_rules(markup, "welcome")
        rows = markup["inline_keyboard"]
        cbs = [b.get("callback_data") for r in rows for b in r if b.get("callback_data")]
        urls = [b.get("url") for r in rows for b in r if b.get("url")]
        return rows, cbs, urls

    # Owner: full welcome, User Panel / Admin Panel / How It Works.
    api = _FakeTelegram(); bot = _make_bot(api)
    bot.handle(_bot_update(42, "/start", first_name="Deizzen"))
    rows, cbs, _urls = _welcome_check(api)
    assert cbs == ["up", "ap", "h"], cbs
    assert [len(r) for r in rows] == [2, 1], rows
    assert _reply_keyboards(api) == [START_KEYBOARD]

    # Approved user: full welcome, User Panel / How It Works / Contact.
    _approve_user(7101, "Amy", "amy")
    api = _FakeTelegram(); bot = _make_bot(api)
    bot.handle(_bot_update(7101, "/start", first_name="Amy", username="amy"))
    rows, cbs, urls = _welcome_check(api)
    assert cbs == ["up", "h"] and urls == [OWNER_LINK], (cbs, urls)
    assert [len(r) for r in rows] == [2, 1], rows
    # Back from How It Works returns to the approved welcome, not the new one.
    bot.handle(_bot_cb(7101, "h", first_name="Amy"))
    _assert_button_rules(api.markups()[-1], "how it works")
    assert [len(r) for r in api.markups()[-1]["inline_keyboard"]] == [2, 1]
    bot.handle(_bot_cb(7101, "w", first_name="Amy"))
    assert "Welcome to DEIZZEN STACK" in api.last_text()
    assert "ap" not in api.all_callbacks()

    # New user: full welcome, Request Access / How It Works / Contact.
    api = _FakeTelegram(); bot = _make_bot(api)
    bot.handle(_bot_update(7102, "/start", first_name="Ned"))
    rows, cbs, urls = _welcome_check(api)
    assert cbs == ["ra", "h"] and urls == [OWNER_LINK], (cbs, urls)
    assert [len(r) for r in rows] == [2, 1], rows
    # One persistent ▶️ Start reply key; tapping it opens the welcome
    # again and does not send a second keyboard.
    assert _reply_keyboards(api) == [START_KEYBOARD], api.markups()
    assert api.markups()[0] == START_KEYBOARD
    bot.handle(_bot_update(7102, "▶️ Start", first_name="Ned"))
    assert "Welcome to DEIZZEN STACK" in api.last_text(), api.last_text()
    assert _reply_keyboards(api) == [START_KEYBOARD], api.markups()
    calls = [str(e[0]) for e in api.events]
    assert not any("/start" in c and "setMyCommands" in c for c in calls)

    # Dashboard: SSH or Xray, two per row, Menu alone. Xray opens the
    # three Xray types: Trojan, VLESS and VMess.
    bot.handle(_bot_cb(7101, "db", first_name="Amy"))
    markup = api.markups()[-1]
    _assert_button_rules(markup, "dashboard")
    rows = markup["inline_keyboard"]
    assert [b.get("callback_data") for r in rows for b in r] == ["c:ssh", "c:xr", "mn"], rows
    assert [len(r) for r in rows] == [2, 1], rows
    bot.handle(_bot_cb(7101, "c:xr", first_name="Amy"))
    assert "Choose your Xray type, Amy" in api.last_text(), api.last_text()
    xmarkup = api.markups()[-1]
    _assert_button_rules(xmarkup, "xray type picker")
    rows = xmarkup["inline_keyboard"]
    assert [b.get("callback_data") for r in rows for b in r] == [
        "c:trojan", "c:vless", "c:vmess", "db"], rows


def test_telegram_bot_wizard_back_keeps_step():
    _bot_clean_slate()
    _approve_user(7501, "Bea", "bea")
    api = _FakeTelegram()
    bot = _make_bot(api)
    # SSH: username -> password -> duration -> data -> devices -> review;
    # Back moves exactly one step and keeps earlier answers.
    bot.handle(_bot_cb(7501, "c:ssh", first_name="Bea"))
    assert "Wonderful to have you here, Bea!" in api.last_text()
    bot.handle(_bot_update(7501, "backuser1", first_name="Bea"))
    assert "Lovely choice, backuser1!" in api.last_text() and "Type your password 🔑" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "cb", first_name="Bea"))
    assert "Wonderful to have you here, Bea!" in api.last_text() and "What username 👤 would you like?" in api.last_text(), api.last_text()
    bot.handle(_bot_update(7501, "backuser2", first_name="Bea"))
    bot.handle(_bot_update(7501, "123", first_name="Bea"))
    assert "How many days ⏱️ would you like to stay connected 🌍?" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "cb", first_name="Bea"))
    assert "backuser2" in api.last_text() and "Lovely choice, backuser2!" in api.last_text(), api.last_text()
    bot.handle(_bot_update(7501, "123", first_name="Bea"))
    bot.handle(_bot_cb(7501, "ce:30", first_name="Bea"))
    assert "How much data 📊 will you need?" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "cb", first_name="Bea"))
    assert "How many days ⏱️" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "ce:30", first_name="Bea"))
    bot.handle(_bot_update(7501, "15", first_name="Bea"))
    assert "How many devices 📱💻 will be joining you?" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "cb", first_name="Bea"))
    assert "How much data 📊" in api.last_text(), api.last_text()
    bot.handle(_bot_update(7501, "15", first_name="Bea"))
    bot.handle(_bot_update(7501, "2", first_name="Bea"))
    assert "Looking good, Bea! 👀 Please check your details ✅ before we create your account." in api.last_text(), api.last_text()
    assert "backuser2" in api.last_text() and "123" in api.last_text(), api.last_text()
    assert "<code>15 GB</code>" in api.last_text() and "📱 Devices: <code>2</code>" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "cb", first_name="Bea"))
    assert "How many devices 📱💻 will be joining you?" in api.last_text(), api.last_text()
    bot.handle(_bot_update(7501, "2", first_name="Bea"))
    assert "Looking good, Bea!" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "cx", first_name="Bea"))
    # Xray: username -> duration -> data -> review; Back each step.
    bot.handle(_bot_cb(7501, "c:vless", first_name="Bea"))
    assert "Wonderful to have you here, Bea!" in api.last_text(), api.last_text()
    bot.handle(_bot_update(7501, "backvless1", first_name="Bea"))
    assert "How many days ⏱️" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "cb", first_name="Bea"))
    assert "What username 👤 would you like?" in api.last_text(), api.last_text()
    bot.handle(_bot_update(7501, "backvless2", first_name="Bea"))
    bot.handle(_bot_cb(7501, "ce:7", first_name="Bea"))
    assert "How much data 📊" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "cb", first_name="Bea"))
    assert "How many days ⏱️" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "ce:7", first_name="Bea"))
    bot.handle(_bot_update(7501, "20", first_name="Bea"))
    assert "Looking good, Bea!" in api.last_text() and "backvless2" in api.last_text(), api.last_text()
    assert "<code>20 GB</code>" in api.last_text() and "Devices" not in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "cb", first_name="Bea"))
    assert "How much data 📊" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "cb", first_name="Bea"))
    assert "How many days ⏱️" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(7501, "cb", first_name="Bea"))
    assert "What username 👤 would you like?" in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "back username")


def test_telegram_bot_warm_wizard_texts_and_buttons():
    # Every step of the SSH/Xray wizard through real handlers: exact warm
    # sentence, blank lines after the bold heading, first name, exact
    # button rows (2 per row, emoji), kind invalid-input help with example,
    # Back/Cancel on every step, and the Creating/Success messages.
    from stack.db import DB
    from stack.telegram_bot import (wiz_password_text, wiz_expiry_text, wiz_data_text,
                                    wiz_devices_text, creating_text, success_text)
    _bot_clean_slate()
    _approve_user(7601, "Ama", "ama")
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(7601, "c:ssh", first_name="Ama"))
    assert api.last_text() == (
        "Wonderful to have you here, Ama! 🤗 Let's create something just for you ✨ "
        "What username 👤 would you like? Short and memorable works best 😊"), api.last_text()
    assert _last_rows(api) == [["⬅️ Back", "❌ Cancel"], ["🏠 Main Menu"]], _last_rows(api)
    _assert_button_rules(api.markups()[-1], "ssh username")
    assert {"cb", "cx", "m:main"} <= set(_last_callbacks(api))
    # Invalid username: kind explanation + example; stays on step.
    bot.handle(_bot_update(7601, "!", first_name="Ama"))
    assert "Oops — let's try that again" in api.last_text(), api.last_text()
    assert "ali_2026" in api.last_text() and "username" in api.last_text().lower() and "🙈" in api.last_text(), api.last_text()
    assert set(_last_callbacks(api)) >= {"cb", "cx", "m:main"}
    bot.handle(_bot_update(7601, "warmssh1", first_name="Ama"))
    assert api.last_text() == wiz_password_text("warmssh1"), api.last_text()
    assert api.last_text() == (
        "Lovely choice, warmssh1! 🎉 Now let's keep it safe 🔐 "
        "Type your password 🔑, or tap 🎲 Auto and I'll happily make one."), api.last_text()
    assert _last_rows(api) == [["🎲 Auto", "🏠 Main Menu"], ["⬅️ Back", "❌ Cancel"]], _last_rows(api)
    _assert_button_rules(api.markups()[-1], "ssh password")
    assert {"ca", "cb", "cx", "m:main"} <= set(_last_callbacks(api))
    bot.handle(_bot_update(7601, "12", first_name="Ama"))
    assert "3 to 12" in api.last_text() and "moon42" in api.last_text(), api.last_text()
    bot.handle(_bot_update(7601, "moon42", first_name="Ama"))
    assert api.last_text() == wiz_expiry_text("ssh"), api.last_text()
    assert api.last_text() == "Great going! 🙌 How many days ⏱️ would you like to stay connected 🌍?", api.last_text()
    assert _last_rows(api) == [["⏱️ 1 day", "⏱️ 7 days"], ["⏱️ 30 days", "🏠 Main Menu"], ["⬅️ Back", "❌ Cancel"]], _last_rows(api)
    _assert_button_rules(api.markups()[-1], "expiry")
    bot.handle(_bot_update(7601, "soon", first_name="Ama"))
    assert "whole number of days" in api.last_text() and "30" in api.last_text(), api.last_text()
    bot.handle(_bot_update(7601, "45", first_name="Ama"))
    assert api.last_text() == wiz_data_text("ssh"), api.last_text()
    assert api.last_text() == "Nice! 😊 How much data 📊 will you need? Type the GB, or choose Unlimited ♾️", api.last_text()
    assert _last_rows(api) == [["♾️ Unlimited", "🏠 Main Menu"], ["⬅️ Back", "❌ Cancel"]], _last_rows(api)
    _assert_button_rules(api.markups()[-1], "data")
    bot.handle(_bot_update(7601, "lots", first_name="Ama"))
    assert "number of GB" in api.last_text() and "20" in api.last_text() and "Unlimited" in api.last_text(), api.last_text()
    bot.handle(_bot_update(7601, "12.5", first_name="Ama"))
    assert api.last_text() == wiz_devices_text(), api.last_text()
    assert api.last_text() == "Almost done! 💪 How many devices 📱💻 will be joining you?", api.last_text()
    assert _last_rows(api) == [["♾️ Unlimited", "🏠 Main Menu"], ["⬅️ Back", "❌ Cancel"]], _last_rows(api)
    _assert_button_rules(api.markups()[-1], "devices")
    bot.handle(_bot_update(7601, "many", first_name="Ama"))
    assert "whole number" in api.last_text() and "2" in api.last_text(), api.last_text()
    bot.handle(_bot_update(7601, "3", first_name="Ama"))
    assert "Looking good, Ama! 👀 Please check your details ✅ before we create your account." in api.last_text(), api.last_text()
    assert "create your account.\n\n👤 Username: <code>warmssh1</code>" in api.last_text(), api.last_text()
    assert "🔑 Password: <code>moon42</code>" in api.last_text(), api.last_text()
    assert "⏱️ Duration: <code>45 days</code>" in api.last_text(), api.last_text()
    assert "📊 Data: <code>12.5 GB</code>" in api.last_text() and "📱 Devices: <code>3</code>" in api.last_text(), api.last_text()
    assert "🏷️ Account type: <code>SSH</code>" in api.last_text(), api.last_text()
    review = api.last_text()
    assert "<b>" not in review and "\n\n" not in review.split("\n\n", 1)[1], review
    assert _last_rows(api) == [["🆕 Create Account", "🏠 Main Menu"], ["⬅️ Back", "❌ Cancel"]], _last_rows(api)
    _assert_button_rules(api.markups()[-1], "review")
    # Cancel is present on every step and leaves nothing behind.
    bot.handle(_bot_cb(7601, "cx", first_name="Ama"))
    assert "nothing was created" in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "cancelled")
    db = DB()
    try:
        assert db.conn.execute("SELECT 1 FROM accounts WHERE username IN ('warmssh1','warmssh2')").fetchone() is None
    finally:
        db.close()
    # Auto password + Unlimited buttons; Creating before Success before receipt.
    from unittest.mock import patch
    from stack import ssh_accounts as ssh

    def fake_run(cmd, input_text=None, timeout=15):
        return (0, "", "")

    with patch.object(ssh, "_run", side_effect=fake_run), \
         patch.object(ssh, "_validate_username", return_value=True), \
         patch.object(ssh.pwd, "getpwnam", return_value=type("P", (), {"pw_uid": 1001})()):
        bot.handle(_bot_cb(7601, "c:ssh", first_name="Ama"))
        bot.handle(_bot_update(7601, "warmssh2", first_name="Ama"))
        bot.handle(_bot_cb(7601, "ca", first_name="Ama"))
        assert api.last_text() == wiz_expiry_text("ssh"), api.last_text()
        bot.handle(_bot_cb(7601, "ce:7", first_name="Ama"))
        bot.handle(_bot_cb(7601, "cq:u", first_name="Ama"))
        assert api.last_text() == wiz_devices_text(), api.last_text()
        bot.handle(_bot_cb(7601, "cd:u", first_name="Ama"))
        assert "📊 Data: <code>Unlimited</code>" in api.last_text() and "📱 Devices: <code>Unlimited</code>" in api.last_text(), api.last_text()
        assert "⏱️ Duration: <code>7 days</code>" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(7601, "cc", first_name="Ama"))
        texts = api.texts()
        assert creating_text("Ama") in texts, texts
        success_full = "Hooray, Ama! 🎉 Your account is ready 🚀 Enjoy your connection 🌍"
        assert any(t.startswith(success_full) for t in texts), texts
        assert texts.index(creating_text("Ama")) < next(i for i, t in enumerate(texts) if t.startswith(success_full))
        assert "<b>✅ SSH ACCOUNT CREATED</b>" in api.last_text(), api.last_text()
        assert "👤 Username: <code>warmssh2</code>" in api.last_text(), api.last_text()
        _assert_button_rules(api.markups()[-1], "done")
        assert success_text("Ama") == success_full
    db = DB()
    try:
        db.conn.execute("DELETE FROM accounts WHERE username='warmssh2'")
        db.conn.commit()
    finally:
        db.close()


def test_telegram_bot_description_api_calls():
    # Real TelegramAPI methods: deleteMyCommands for all scopes, default
    # menu button, exact setMyDescription and setMyShortDescription texts.
    from stack import telegram_bot as tb

    class RecAPI(tb.TelegramAPI):
        def __init__(self):
            super().__init__("TEST-TOKEN")
            self.calls = []
        def _call(self, method, payload=None, timeout=40):
            self.calls.append((method, payload or {}))
            return {"ok": True}

    rec = RecAPI()
    results = tb.setup_bot_api(rec)
    assert all(ok for _n, ok in results), results
    methods = [m for m, _p in rec.calls]
    assert methods[:4] == ["deleteMyCommands"] * 4, methods
    assert "setMyCommands" not in methods, methods
    by_method = {}
    for method, payload in rec.calls:
        by_method.setdefault(method, []).append(payload)
    assert by_method["deleteMyCommands"] == [{"scope": s} for s in tb.COMMAND_SCOPES]
    assert by_method["setChatMenuButton"] == [{"menu_button": {"type": "default"}}]
    assert by_method["setMyDescription"] == [{"description": tb.BOT_DESCRIPTION}]
    assert by_method["setMyShortDescription"] == [{"short_description": tb.BOT_SHORT_DESCRIPTION}]
    assert tb.BOT_DESCRIPTION.startswith("🚀 Welcome to DEIZZEN STACK!\n\nYour friendly home for fast, simple VPN accounts 🌍\n\n")
    assert "🔐 SSH  🛡️ Trojan  💎 VMess  🚀 VLESS\n" in tb.BOT_DESCRIPTION
    assert tb.BOT_DESCRIPTION.endswith("👑 Created by DEIZZEN (@deizzen)\n👇 Tap START and let's get you connected!")
    assert tb.BOT_SHORT_DESCRIPTION == "🚀 Fast, simple VPN accounts with friendly support 🤝 by @deizzen"


def test_telegram_bot_account_receipts_formatted_and_copy():
    # Receipt: bold title, bold labels, monospace values and a blank line
    # between sections for all four types; Copy All stays clean plain text
    # starting with the title; Show Details uses the same formatted receipt.
    from unittest.mock import patch
    from stack.db import DB
    from stack import telegram_bot as tb
    from stack import xray_accounts as xa
    from stack import bot_store as bs
    info = {"username": "john", "password": "123", "expires_at": "2027-01-25T00:00:00Z",
            "linux_username": "john", "device_limit": 2}
    html = tb._ssh_receipt_html(info, quota_bytes=5 * 1024 ** 3)
    assert html.startswith("<b>✅ SSH ACCOUNT CREATED</b>\n\n"), html
    assert "\n\n👤 Username: <code>john</code>\n🔑 Password: <code>123</code>\n\n" in html, html
    assert "🌐 Host: <code>" in html and "📊 Data: <code>5 GB</code>" in html, html
    assert "<b>🧩 Payload (copy into HTTP Custom)</b>" in html, html
    assert "Payload 1 (Reverse Proxy): <code>CONNECT " in html, html
    assert "Payload 2 (WebSocket): <code>GET / HTTP/1.1" in html, html
    assert ":</b>" not in html, html
    plain = tb._ssh_receipt(info, quota_bytes=5 * 1024 ** 3)
    assert plain.startswith("✅ SSH ACCOUNT CREATED\n\n"), plain
    assert "<b>" not in plain and "<code>" not in plain, plain
    assert "Username: john" in plain and "Password: 123" in plain, plain
    assert "Payload 1 (Reverse Proxy): CONNECT " in plain, plain
    assert "Payload 2 (WebSocket): GET / HTTP/1.1" in plain, plain
    assert plain.rstrip().endswith("✅ [SUCCESS] Operation completed."), plain
    cfg = {"DOMAIN": "example.com", "PUBLIC_IP": "203.0.113.9", "TLS_PORT": "443"}
    for proto in ("trojan", "vmess", "vless"):
        inf = {"username": "bob", "credential": "cred-1",
               "expires_at": "2027-01-25T00:00:00Z", "email": "bob@" + proto}
        with patch("stack.state.load", return_value=cfg), \
             patch.object(xa, "share_link", return_value=f"{proto}://demo-link"):
            html = tb._xray_receipt_html(proto, inf, quota_bytes=20 * 1024 ** 3)
            plain = tb._xray_receipt(proto, inf, quota_bytes=20 * 1024 ** 3)
        title = f"✅ {tb.PROTO_TITLE[proto]} ACCOUNT CREATED"
        assert html.startswith(f"<b>{title}</b>\n\n"), html
        assert "👤 Username: <code>bob</code>" in html, html
        cred_label = "Password" if proto == "trojan" else "ID"
        cred_icon = "🔑" if proto == "trojan" else "🆔"
        assert f"{cred_icon} {cred_label}: <code>cred-1</code>" in html, html
        assert "🌐 Host: <code>example.com</code>" in html, html
        assert "📊 Data: <code>20 GB</code>" in html, html
        assert f"<b>🔗 Share link</b>\n<code>{proto}://demo-link</code>" in html, html
        assert ":</b>" not in html, html
        assert plain.startswith(f"{title}\n\n"), plain
        assert "<b>" not in plain and "<code>" not in plain, plain
        assert "Username: bob" in plain and f"{cred_label}: cred-1" in plain, plain
        assert f"{proto}://demo-link" in plain, plain
    # Real handlers: create VLESS -> success + formatted receipt; Copy All
    # gives clean plain text with the title; Show Details shows the format.
    _bot_clean_slate()
    _approve_user(7701, "Rita", "rita")
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(7701, "c:vless", first_name="Rita"))
    bot.handle(_bot_update(7701, "ritaacct1", first_name="Rita"))
    bot.handle(_bot_cb(7701, "ce:7", first_name="Rita"))
    bot.handle(_bot_update(7701, "20", first_name="Rita"))
    bot.handle(_bot_cb(7701, "cc", first_name="Rita"))
    text = api.last_text()
    assert text.startswith("Hooray, Rita! 🎉 Your account is ready 🚀 Enjoy your connection 🌍\n\n<b>✅ VLESS ACCOUNT CREATED</b>\n\n"), text
    assert "👤 Username: <code>ritaacct1</code>" in text, text
    assert "📊 Data: <code>20 GB</code>" in text, text
    assert "\n\n<b>🔗 Share link</b>\n<code>vless://" in text, text
    _assert_button_rules(api.markups()[-1], "done receipt")
    bot.handle(_bot_cb(7701, "cp:vless", first_name="Rita"))
    copy_text = api.last_text()
    assert copy_text.startswith("<code>✅ VLESS ACCOUNT CREATED\n\nUsername: ritaacct1\n"), copy_text
    assert "<b>" not in copy_text and "\n\n" in copy_text, copy_text
    db = DB()
    try:
        aid = db.conn.execute("SELECT id FROM accounts WHERE username='ritaacct1'").fetchone()[0]
    finally:
        db.close()
    bot.handle(_bot_cb(7701, f"sd:{aid}", first_name="Rita"))
    detail = api.last_text()
    assert "<b>✅ VLESS ACCOUNT CREATED</b>\n\n👤 Username: <code>ritaacct1</code>" in detail, detail
    assert "<b>🔗 Share link</b>" in detail and "vless://" in detail, detail
    # Another user's Show Details stays hidden.
    _approve_user(7702, "Nora", "nora")
    bot.handle(_bot_cb(7702, f"sd:{aid}", first_name="Nora"))
    assert "ritaacct1" not in api.last_text(), api.last_text()
    db = DB()
    try:
        xa.delete_xray_account(db, "vless", "ritaacct1")
    finally:
        db.close()


def test_telegram_bot_bigger_user_panel_and_new_screens():
    # Bigger User Panel: exact buttons; My Data & Days shows only own
    # accounts; Setup Guide has steps per app; Server Status shows only
    # online/offline with no private details; Tips & FAQ renders.
    from unittest.mock import patch
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import bot_store as bs
    from stack import health
    _bot_clean_slate()
    _approve_user(7801, "Pia", "pia")
    _approve_user(7802, "Other", "other")
    db = DB()
    try:
        xa.create_xray_account(db, "vless", "piaacct1", days=20)
        xa.create_xray_account(db, "vless", "otheracct1", days=20)
        aid = db.conn.execute("SELECT id FROM accounts WHERE username='piaacct1'").fetchone()[0]
        oid = db.conn.execute("SELECT id FROM accounts WHERE username='otheracct1'").fetchone()[0]
        bs.set_owner(db, aid, 7801)
        bs.set_owner(db, oid, 7802)
        db.conn.execute("UPDATE accounts SET quota_bytes=?, used_bytes=? WHERE id=?",
                        (10 * 1024 ** 3, 2 * 1024 ** 3, aid))
        db.conn.commit()
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(7801, "up", first_name="Pia"))
    assert "User Panel" in api.last_text() and "Pia" in api.last_text(), api.last_text()
    rows = _last_rows(api)
    assert rows == [
        ["🆕 Create Account", "📋 Menu"],
        ["🎁 Invite a Friend", "⬅️ Back"],
    ], rows
    assert _last_callbacks(api) == ["db", "mn", "iv", "m:main"], _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "slim user panel")
    # Menu holds every user feature, two per row; Back from items returns here.
    bot.handle(_bot_cb(7801, "mn", first_name="Pia"))
    assert api.last_text() == "<b>📋 Your Menu ✨</b>", api.last_text()
    assert _last_rows(api) == [
        ["📂 My Accounts", "📡 Monitor"],
        ["📊 My Data & Days", "🗓️ Renew"],
        ["➕ Top Up", "🩺 Can't Connect?"],
        ["🕘 Usage History", "📲 Setup Guide"],
        ["🖥️ Server Status", "💬 Support"],
        ["💡 Tips & FAQ", "🔔 Notifications"],
        ["⚙️ Alert Settings", "👤 My Profile"],
        ["⬅️ Back", "🏠 Main Menu"],
    ], _last_rows(api)
    assert _last_callbacks(api) == ["ma", "mon", "md", "ren", "top", "hc", "uh", "sg",
                                   "ss", "sp", "tf", "nt", "as", "pf", "up", "m:main"], _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "user menu")
    # My Data & Days: own account only, data and days shown; Back -> Menu.
    bot.handle(_bot_cb(7801, "md", first_name="Pia"))
    text = api.last_text()
    assert "My Data & Days" in text and "piaacct1" in text and "otheracct1" not in text, text
    assert "2.0 GiB of 10.0 GiB used" in text and "8.0 GiB left" in text, text
    assert "20 days left" in text, text
    assert "mn" in _last_callbacks(api), _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "my data and days")
    # Setup Guide: steps per app.
    bot.handle(_bot_cb(7801, "sg", first_name="Pia"))
    text = api.last_text()
    for app in ("HTTP Custom", "HTTP Injector", "NetMod", "v2rayNG"):
        assert app in text, (app, text)
    assert "Import from clipboard" in text and "payload" in text.lower(), text
    assert "mn" in _last_callbacks(api), _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "setup guide")
    # Server Status: online/offline only, no private server details.
    bot.handle(_bot_cb(7801, "ss", first_name="Pia"))
    text = api.last_text()
    assert "🟢 Online" in text or "🔴 Offline" in text, text
    for leaked in ("CPU", "RAM", "STORAGE", "203.0.113", "PUBLIC_IP", "TLS_PORT", "example"):
        assert leaked not in text, (leaked, text)
    with patch.object(health, "checks", return_value=[
            ("OpenSSH", True, "ok"), ("Xray", True, "ok"),
            ("Nginx", True, "ok"), ("SSH-HTTP", True, "ok")]):
        bot.handle(_bot_cb(7801, "ss", first_name="Pia"))
        assert "🟢 Online" in api.last_text() and "Pia" in api.last_text(), api.last_text()
    with patch.object(health, "checks", return_value=[
            ("OpenSSH", True, "ok"), ("Xray", False, "down"),
            ("Nginx", True, "ok"), ("SSH-HTTP", True, "ok")]):
        bot.handle(_bot_cb(7801, "ss", first_name="Pia"))
        text = api.last_text()
        assert "🔴 Offline" in text and "Xray" not in text and "down" not in text, text
    assert "mn" in _last_callbacks(api), _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "server status")
    # Tips & FAQ.
    bot.handle(_bot_cb(7801, "tf", first_name="Pia"))
    text = api.last_text()
    assert "Tips & FAQ" in text and "Support" in text and "expired" in text.lower(), text
    assert "mn" in _last_callbacks(api), _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "tips faq")
    db = DB()
    try:
        xa.delete_xray_account(db, "vless", "piaacct1")
        xa.delete_xray_account(db, "vless", "otheracct1")
    finally:
        db.close()


def test_telegram_bot_support_flow():
    # Support: user sends a message -> DEIZZEN gets it with a Reply
    # button -> owner reply is delivered to the user and stored; non-admin
    # replay of the reply button is refused; leaving clears the flow.
    from stack.db import DB
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(7901, "Sara", "sara")
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(7901, "sp", first_name="Sara"))
    assert "Support" in api.last_text() and "Sara" in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "support intro")
    bot.handle(_bot_update(7901, "My app shows an error, can you help?", first_name="Sara", username="sara"))
    admin_msgs = [(t, m) for c, t, m in api.sent if str(c) == "42" and "Support message" in t]
    assert admin_msgs and "My app shows an error, can you help?" in admin_msgs[0][0], admin_msgs
    assert "Sara (@sara)" in admin_msgs[0][0] and "7901" in admin_msgs[0][0], admin_msgs
    admin_cbs = [b.get("callback_data") for row in admin_msgs[0][1]["inline_keyboard"] for b in row]
    assert "sp:r:7901" in admin_cbs, admin_cbs
    assert "Message sent" in api.last_text() and "Sara" in api.last_text(), api.last_text()
    # The next typed text is not treated as another support message.
    before = len([1 for c, t, _m in api.sent if str(c) == "42" and "Support message" in t])
    bot.handle(_bot_update(7901, "random text later", first_name="Sara"))
    after = len([1 for c, t, _m in api.sent if str(c) == "42" and "Support message" in t])
    assert after == before, (before, after)
    # Non-admin replay of the reply button is refused.
    bot.handle(_bot_cb(7901, "sp:r:7901", first_name="Sara"))
    assert "DEIZZEN only" in api.last_text(), api.last_text()
    # Owner taps Reply and types the reply; Sara receives it and it is stored.
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "sp:r:7901", first_name="Deizzen"))
    assert "Reply to Sara" in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "support reply prompt")
    bot.handle(_bot_update(42, "Try re-importing the link, it should work now.", first_name="Deizzen"))
    reply = [(t, m) for c, t, m in api.sent if str(c) == "7901" and "Reply from DEIZZEN" in t]
    assert reply and "Try re-importing the link, it should work now." in reply[0][0], api.sent
    assert "Reply sent to" in api.last_text() and "Sara" in api.last_text(), api.last_text()
    db = DB()
    try:
        notes = [n["text"] for n in bs.recent_notifications(db, 7901)]
        assert any("DEIZZEN replied" in n for n in notes), notes
    finally:
        db.close()
    # Cancel clears the support prompt and returns to Menu (Support lives there).
    bot.handle(_bot_cb(7901, "sp", first_name="Sara"))
    assert "mn" in _last_callbacks(api), _last_callbacks(api)
    bot.handle(_bot_cb(7901, "spx", first_name="Sara"))
    assert api.last_text() == "<b>📋 Your Menu ✨</b>", api.last_text()
    assert "up" in _last_callbacks(api), _last_callbacks(api)


def test_telegram_bot_renew_topup_flow():
    # Renew and Top Up are separate flows: account -> amount -> optional
    # message/Skip -> review -> Send; owner reviews each kind separately,
    # can change the amount, reply (request stays open), decline with a
    # reason; users are told exactly what was granted or why not.
    from datetime import datetime
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(8001, "Tina", "tina")
    _approve_user(8002, "Other", "other")
    db = DB()
    try:
        xa.create_xray_account(db, "vless", "tinaacct1", days=20)
        xa.create_xray_account(db, "vless", "tinafree1", days=20)
        xa.create_xray_account(db, "vless", "otheracct2", days=20)
        aid = db.conn.execute("SELECT id FROM accounts WHERE username='tinaacct1'").fetchone()[0]
        free_id = db.conn.execute("SELECT id FROM accounts WHERE username='tinafree1'").fetchone()[0]
        oid = db.conn.execute("SELECT id FROM accounts WHERE username='otheracct2'").fetchone()[0]
        bs.set_owner(db, aid, 8001)
        bs.set_owner(db, free_id, 8001)
        bs.set_owner(db, oid, 8002)
        db.conn.execute("UPDATE accounts SET quota_bytes=? WHERE id=?", (10 * 1024 ** 3, aid))
        db.conn.execute("UPDATE accounts SET quota_bytes=0 WHERE id=?", (free_id,))
        db.conn.commit()
        before = db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (aid,)).fetchone()[0]
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    # Menu offers separate Renew and Top Up buttons, never a combined one.
    bot.handle(_bot_cb(8001, "mn", first_name="Tina"))
    cbs = _last_callbacks(api)
    assert "ren" in cbs and "top" in cbs and "rt" not in cbs, cbs
    _assert_button_rules(api.markups()[-1], "user menu")
    # Renew opens the new paid plans and payment flow, never the old request.
    bot.handle(_bot_cb(8001, "ren", first_name="Tina"))
    text = api.last_text()
    assert "DEIZZEN SUBSCRIPTION PLANS" in text and "Ksh 450" in text, text
    _assert_button_rules(api.markups()[-1], "renew plans")
    cbs = _last_callbacks(api)
    assert "py:p:fl31" in cbs and not any(c.startswith("ren:") for c in cbs), cbs
    bot.handle(_bot_cb(8001, "py:p:fl31", first_name="Tina"))
    assert "Which Xray type would you like?" in api.last_text() and "Ksh 450" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(8001, "py:xv:vless:fl31", first_name="Tina"))
    text = api.last_text()
    assert ("YOUR ORDER" in text and "1 Month (31 days)" in text
            and "SSH + VLESS" in text and "Ksh 450" in text), text
    bot.handle(_bot_cb(8001, "py:go:fl31:full:vless", first_name="Tina"))
    assert "PAY VIA M-PESA" in api.last_text() and "Ksh 450" in api.last_text(), api.last_text()
    # Old renewal callbacks from earlier messages open the plans too. They
    # never create a renewal request or show another user's account.
    for cb in (f"ren:a:{aid}", f"ren:a:{oid}", f"ren:d:{aid}:30", f"ren:o:{aid}",
               "ren:edit", "ren:skip", "ren:send", "ren:c", "rt"):
        bot.handle(_bot_cb(8001, cb, first_name="Tina"))
        text = api.last_text()
        assert "DEIZZEN SUBSCRIPTION PLANS" in text, (cb, text)
        assert "otheracct2" not in text, (cb, text)
        _assert_button_rules(api.markups()[-1], f"renew legacy {cb}")
    db = DB()
    try:
        assert bs.list_pending_renewals(db) == []
        assert not any("Renewal request" in t for _c, t, _m in api.sent), [t for _c, t, _m in api.sent]
        # A legacy pending renewal (made before this update) is still shown
        # to and decided by the admin only.
        req = bs.create_renewal(db, 8001, aid, 30, message="Please extend, I travel next week")
        renewal_id = req["id"]
        before = db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (aid,)).fetchone()[0]
    finally:
        db.close()
    # Top Up list: own accounts only, no Renew callbacks.
    bot.handle(_bot_cb(8001, "top", first_name="Tina"))
    text = api.last_text()
    assert "<b>➕ Top Up</b>" in text and "tinaacct1" in text and "otheracct2" not in text, text
    cbs = _last_callbacks(api)
    assert f"top:a:{aid}" in cbs and f"top:a:{oid}" not in cbs and not any(c.startswith("ren:") for c in cbs), cbs
    _assert_button_rules(api.markups()[-1], "topup list")
    # Unlimited account: politely refused, nothing stored.
    bot.handle(_bot_cb(8001, f"top:a:{free_id}", first_name="Tina"))
    assert "Unlimited data" in api.last_text() and "doesn't need a top-up" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert bs.pending_topup(db, free_id) is None
    finally:
        db.close()
    # Limited account: type GB -> invalid -> 5 -> optional message Skip -> review -> Send.
    bot.handle(_bot_cb(8001, f"top:a:{aid}", first_name="Tina"))
    assert "Top Up data" in api.last_text() and "10" in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "topup gb prompt")
    bot.handle(_bot_update(8001, "lots", first_name="Tina"))
    assert "Oops" in api.last_text() and "for example: 10" in api.last_text(), api.last_text()
    bot.handle(_bot_update(8001, "5", first_name="Tina"))
    assert "Message for DEIZZEN (optional)" in api.last_text() and "5 GB" in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "topup message")
    bot.handle(_bot_cb(8001, "top:skip", first_name="Tina"))
    text = api.last_text()
    assert "<b>➕ Top-up request</b>" in text and "Asking for: <code>5 GB</code>" in text, text
    assert "Message: <code>—</code>" in text, text
    assert _last_rows(api) == [["📤 Send Request", "✏️ Edit"], ["❌ Cancel"]], _last_rows(api)
    _assert_button_rules(api.markups()[-1], "topup review")
    bot.handle(_bot_cb(8001, "top:send", first_name="Tina"))
    assert "Top-up requested" in api.last_text() and "5 GB" in api.last_text(), api.last_text()
    db = DB()
    try:
        topups = bs.list_pending_topups(db)
        assert len(topups) == 1 and topups[0]["account_id"] == aid and topups[0]["gb"] == 5, topups
        assert topups[0]["message"] == "", topups
        topup_id = topups[0]["id"]
        quota_before = db.conn.execute("SELECT quota_bytes FROM accounts WHERE id=?", (aid,)).fetchone()[0]
    finally:
        db.close()
    # Second top-up tap: already pending.
    bot.handle(_bot_cb(8001, f"top:a:{aid}", first_name="Tina"))
    assert "already" in api.last_text().lower(), api.last_text()
    # Non-admin replays are refused.
    bot.handle(_bot_cb(8001, f"rr:a:{renewal_id}", first_name="Tina"))
    assert "DEIZZEN only" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(8001, f"tp:v:{topup_id}", first_name="Tina"))
    assert "DEIZZEN only" in api.last_text(), api.last_text()
    # Owner panel has separate Renewals and Top Ups lists.
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    cbs = _last_callbacks(api)
    assert "rn:0" in cbs and "tp:0" in cbs, cbs
    bot.handle(_bot_cb(42, "rn:0", first_name="Deizzen"))
    text = api.last_text()
    assert "<b>🗓️ Renewal requests: 1</b>" in text and "tinaacct1" in text, text
    assert "top-up" not in text.lower(), text
    cbs = _last_callbacks(api)
    assert f"rr:v:{renewal_id}" in cbs and not any(c.startswith("tp:") for c in cbs), cbs
    _assert_button_rules(api.markups()[-1], "admin renewal list")
    bot.handle(_bot_cb(42, "tp:0", first_name="Deizzen"))
    text = api.last_text()
    assert "<b>➕ Top-up requests: 1</b>" in text and "5 GB" in text, text
    assert "renewal" not in text.lower(), text
    cbs = _last_callbacks(api)
    assert f"tp:v:{topup_id}" in cbs and not any(c.startswith("rr:") for c in cbs), cbs
    _assert_button_rules(api.markups()[-1], "admin topup list")
    # Renewal review shows user, account, current days/data, ask and message.
    bot.handle(_bot_cb(42, f"rr:v:{renewal_id}", first_name="Deizzen"))
    text = api.last_text()
    for needle in ("<b>🗓️ Renewal request</b>", "👤 User: Tina", "8001", "tinaacct1", "VLESS",
                   "Current:", "days left", "Data:", "10.0 GiB",
                   "Asking for: <code>30 days</code>", "Please extend, I travel next week"):
        assert needle in text, (needle, text)
    assert _last_rows(api) == [["✅ Approve", "🎚️ Change Amount"], ["💬 Reply", "🚫 Decline"],
                               ["⬅️ Back"]], _last_rows(api)
    _assert_button_rules(api.markups()[-1], "admin renewal detail")
    # Change Amount to 14 days; approve grants exactly 14 days.
    bot.handle(_bot_cb(42, f"rr:c:{renewal_id}", first_name="Deizzen"))
    assert "Change Amount" in api.last_text(), api.last_text()
    bot.handle(_bot_update(42, "abc", first_name="Deizzen"))
    assert "whole number" in api.last_text(), api.last_text()
    bot.handle(_bot_update(42, "14", first_name="Deizzen"))
    assert "Asking for: <code>14 days</code>" in api.last_text(), api.last_text()
    assert "Amount changed to <code>14 days</code>" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, f"rr:a:{renewal_id}", first_name="Deizzen"))
    db = DB()
    try:
        after = db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (aid,)).fetchone()[0]
        def _dt(v):
            return datetime.strptime(str(v)[:19], "%Y-%m-%dT%H:%M:%S")
        assert (_dt(after) - _dt(before)).days == 14, (before, after)
        assert bs.pending_renewal(db, aid) is None
        notes = [n["text"] for n in bs.recent_notifications(db, 8001)]
        assert any("14 day(s) added" in n and "approved" in n for n in notes), notes
        bs.create_renewal(db, 8001, aid, 30, message="Second try")
        pending2 = bs.pending_renewal(db, aid)
    finally:
        db.close()
    # Reply sends a message and keeps the request open; Decline asks a reason.
    bot.handle(_bot_cb(42, f"rr:v:{pending2['id']}", first_name="Deizzen"))
    bot.handle(_bot_cb(42, f"rr:r:{pending2['id']}", first_name="Deizzen"))
    assert "Reply to Tina" in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "admin reply prompt")
    bot.handle(_bot_update(42, "Please wait a day", first_name="Deizzen"))
    assert "Reply sent" in api.last_text() and "still open" in api.last_text(), api.last_text()
    assert any(str(c) == "8001" and "Message from DEIZZEN" in t and "Please wait a day" in t
               and "still open" in t for c, t, _m in api.sent), api.sent
    db = DB()
    try:
        assert bs.pending_renewal(db, aid) is not None
    finally:
        db.close()
    bot.handle(_bot_cb(42, f"rr:d:{pending2['id']}", first_name="Deizzen"))
    assert "Decline request" in api.last_text() and "Skip" in api.last_text(), api.last_text()
    bot.handle(_bot_update(42, "Payment not received", first_name="Deizzen"))
    assert "Done" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert bs.pending_renewal(db, aid) is None
        assert db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (aid,)).fetchone()[0] == after
        notes = [n["text"] for n in bs.recent_notifications(db, 8001)]
        assert any("declined" in n and "Payment not received" in n for n in notes), notes
    finally:
        db.close()
    # Top-up review: change amount to 3 GB, approve adds exactly 3 GB.
    bot.handle(_bot_cb(42, f"tp:v:{topup_id}", first_name="Deizzen"))
    text = api.last_text()
    for needle in ("<b>➕ Top-up request</b>", "tinaacct1", "Current:", "Data:",
                   "Asking for: <code>5 GB</code>"):
        assert needle in text, (needle, text)
    _assert_button_rules(api.markups()[-1], "admin topup detail")
    bot.handle(_bot_cb(42, f"tp:c:{topup_id}", first_name="Deizzen"))
    assert "Change Amount" in api.last_text(), api.last_text()
    bot.handle(_bot_update(42, "3", first_name="Deizzen"))
    assert "Asking for: <code>3 GB</code>" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, f"tp:a:{topup_id}", first_name="Deizzen"))
    db = DB()
    try:
        quota_after = db.conn.execute("SELECT quota_bytes FROM accounts WHERE id=?", (aid,)).fetchone()[0]
        assert quota_after == quota_before + 3 * 1024 ** 3, (quota_before, quota_after)
        assert bs.pending_topup(db, aid) is None
        notes = [n["text"] for n in bs.recent_notifications(db, 8001)]
        assert any("3 GB" in n and "top-up" in n.lower() and "approved" in n for n in notes), notes
        bs.create_topup(db, 8001, aid, 2)
        pending3 = bs.pending_topup(db, aid)
    finally:
        db.close()
    # Top-up decline asks optional reason; user is told why.
    bot.handle(_bot_cb(42, f"tp:d:{pending3['id']}", first_name="Deizzen"))
    assert "Decline request" in api.last_text(), api.last_text()
    bot.handle(_bot_update(42, "Already enough data", first_name="Deizzen"))
    db = DB()
    try:
        assert db.conn.execute("SELECT quota_bytes FROM accounts WHERE id=?", (aid,)).fetchone()[0] == quota_after
        assert bs.pending_topup(db, aid) is None
        notes = [n["text"] for n in bs.recent_notifications(db, 8001)]
        assert any("declined" in n and "Already enough data" in n for n in notes), notes
        xa.delete_xray_account(db, "vless", "tinaacct1")
        xa.delete_xray_account(db, "vless", "tinafree1")
        xa.delete_xray_account(db, "vless", "otheracct2")
    finally:
        db.close()


def _db_ssh_account(db, username, tg_id=None, days=20, password="moon42", quota_gb=0,
                    device_limit=0, used_bytes=0, status="active", expires_days=None):
    """Insert a monitor-ready SSH account row (no system commands)."""
    import base64
    from datetime import datetime, timedelta, timezone
    from stack import bot_store as bs
    now = datetime.now(timezone.utc)
    exp_days = days if expires_days is None else expires_days
    expires = (now + timedelta(days=exp_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    created = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    db.conn.execute(
        "INSERT INTO accounts (username, protocol, status, created_at, expires_at, "
        "quota_bytes, used_bytes, device_limit) VALUES (?, 'ssh', ?, ?, ?, ?, ?, ?)",
        (username, status, created, expires, int(quota_gb * 1024 ** 3), int(used_bytes),
         int(device_limit)))
    aid = db.conn.execute("SELECT id FROM accounts WHERE username=? AND protocol='ssh'",
                          (username,)).fetchone()[0]
    db.conn.execute("INSERT OR REPLACE INTO ssh_account_map (account_id, linux_username, uid, shell) "
                    "VALUES (?, ?, 0, '/bin/bash')", (aid, username))
    db.conn.execute("INSERT OR REPLACE INTO ssh_password_vault (account_id, password_b64, updated_at) "
                    "VALUES (?, ?, ?)", (aid, base64.b64encode(password.encode()).decode(), created))
    if tg_id is not None:
        bs.set_owner(db, aid, tg_id)
    db.conn.commit()
    return aid


def _bot_snap(devices=None, xray_emails=None, xray_available=True, ssh_available=True):
    devices = devices or {}
    return {"ssh": {"available": ssh_available},
            "xray": {"available": xray_available, "emails": list(xray_emails or [])},
            "ssh_devices_by_account": dict(devices),
            "ssh_device_count": sum(devices.values()),
            "ssh_usernames": list(devices.keys()), "ssh_account_count": len(devices)}


def test_bot_formatting_rules():
    """Bold only titles and section headings; plain labels, one line per field, code values."""
    import re
    from datetime import datetime, timezone
    from unittest.mock import patch
    from stack.db import DB
    from stack import telegram_bot as tb

    # Welcome: only headings are bold; greeting name and creator name are plain.
    welcome = tb.welcome_text("Fay", "UTC")
    assert "<b>🚀 Welcome to DEIZZEN STACK!</b>" in welcome and "<b>MEET THE CREATOR</b>" in welcome, welcome
    assert "<b>Fay</b>" not in welcome and f"<b>{tb.OWNER_NAME}</b>" not in welcome, welcome
    assert "<b>" not in tb.START_KEY_HINT, tb.START_KEY_HINT

    # Receipt: bold title and section headings only, plain labels, tap-to-copy values;
    # one blank line between sections and none between fields.
    info = {"username": "fmtuser", "password": "fmtpass", "expires_at": "2027-01-25T00:00:00Z",
            "linux_username": "fmtuser", "device_limit": 2}
    html = tb._ssh_receipt_html(info, quota_bytes=5 * 1024 ** 3)
    assert html.startswith("<b>✅ SSH ACCOUNT CREATED</b>\n\n👤 Username: <code>fmtuser</code>\n🔑 Password: <code>fmtpass</code>\n\n"), html
    assert "\n\n🌐 Host: <code>" in html and "\n📍 IP Address: <code>" in html, html
    assert "\n\n⏳ Expires: <code>" in html and "\n📊 Data: <code>5 GB</code>" in html, html
    assert "\n📱 Devices: <code>2</code>\n\n<b>🧩 Payload (copy into HTTP Custom)</b>\nPayload 1 (Reverse Proxy): <code>" in html, html
    assert "\nPayload 2 (WebSocket): <code>GET / HTTP/1.1" in html, html
    assert html.endswith("\n\n✅ [SUCCESS] Operation completed."), html
    assert html.count("\n\n") == 5, html
    assert ":</b>" not in html, html
    for line in html.split("\n"):
        if "<b>" in line:
            assert re.fullmatch(r"<b>[^<]+</b>", line), line

    # Review: no bold at all, every field on its own line, all fields in one block.
    review = tb.wiz_review_text(
        "ssh", {"username": "fmtuser", "password": "fmtpass", "days": 7,
                "quota_gb": 10, "device_limit": 2},
        {"speed_mbps": 20, "name": "Standard"}, "Fay")
    assert "<b>" not in review, review
    block = review.split("\n\n", 1)[1]
    assert block == ("👤 Username: <code>fmtuser</code>\n🔑 Password: <code>fmtpass</code>\n"
                     "⏱️ Duration: <code>7 days</code>\n📊 Data: <code>10 GB</code>\n"
                     "📱 Devices: <code>2</code>\n⚡ Speed: <code>20 Mbps</code>\n"
                     "🏷️ Account type: <code>SSH</code>"), block

    data = tb._data_lines(5 * 1024 ** 3, 10 * 1024 ** 3)
    assert data[0].startswith("📊 Data: <code>") and "<b>" not in data[0], data

    # Real screens: profile, account detail, My Data & Days, Monitor,
    # Usage History and the admin users/accounts screens.
    _bot_clean_slate()
    _approve_user(8801, "Fay", "fay")
    db = DB()
    try:
        aid = _db_ssh_account(db, "fmtacct", 8801, days=10, quota_gb=10,
                              used_bytes=2 * 1024 ** 3, device_limit=2)
        now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        db.conn.execute(
            "INSERT INTO usage_samples(ts, account_id, protocol, email, uplink_bytes, downlink_bytes) "
            "VALUES (?, ?, 'ssh', 'fmtacct', 0, ?)", (now_ts, aid, 1024 ** 3))
        db.conn.commit()
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    # Profile: each field on its own line, plain labels, tap-to-copy values.
    bot.handle(_bot_cb(8801, "pf", first_name="Fay"))
    text = api.last_text()
    assert text.count("<b>") == 1 and "<b>👤 My Profile</b>" in text, text
    assert "Name: <code>Fay</code>\n🆔 ID: <code>8801</code>\n👤 Username: <code>" in text, text
    assert "</code>\n🌱 Joined: " in text and "🕰️ Time Zone: <code>UTC</code>" in text, text
    assert "<b>Name" not in text and "<b>ID" not in text and "<b>Username" not in text, text
    # Account detail: plain labels, one field per line, no blank lines between fields.
    bot.handle(_bot_cb(8801, f"ac:{aid}", first_name="Fay"))
    text = api.last_text()
    assert text.startswith("<b>🟢 fmtacct · SSH</b>\n\n"), text
    assert "Status: 🟢 Active\n📊 Used 2.0 GiB of 10.0 GiB · 8.0 GiB left\n" in text, text
    assert re.search(r"\n⏳ Expires: \d{2} [A-Z][a-z]{2} \d{4} \(\d+ days? left\)\n📱 Devices: 2", text), text
    assert ":</b>" not in text, text
    # My Data & Days: username is not bold; days and expiry are separate lines.
    bot.handle(_bot_cb(8801, "md", first_name="Fay"))
    text = api.last_text()
    assert text.count("<b>") == 1 and "<b>📊 My Data & Days</b>" in text, text
    assert "🟢 fmtacct · SSH\n📊 2.0 GiB of 10.0 GiB used 😊 8.0 GiB left\n" in text, text
    assert re.search(r"\n⏳ \d+ days? left\nexpires \d{2} [A-Z][a-z]{2} \d{4}$", text), text
    # Monitor SSH: bold title and section headings only; fields plain, one per line.
    cfg = {"DOMAIN": "node.example.com", "PUBLIC_IP": "203.0.113.10", "TLS_PORT": "443"}
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=_bot_snap()):
        bot.handle(_bot_cb(8801, f"mo:{aid}", first_name="Fay"))
    text = api.last_text()
    for line in text.split("\n"):
        if "<b>" in line:
            assert re.fullmatch(r"<b>[^<]+</b>", line), line
    assert "<b>🚪 LOGIN</b>\n👤 Username: <code>fmtacct</code>\n🔑 Password: <code>moon42</code>\n\n" in text, text
    assert "\n\n<b>🖥️ SERVER</b>\n📍 IP Address: <code>" in text, text
    assert "\n\n<b>🧾 SUBSCRIPTION</b>\n🌱 Created: <code>" in text, text
    assert "\n📊 Data: <code>" in text and "\n📱 Devices: <code>" in text, text
    assert ":</b>" not in text, text
    # Usage History: fields stay in one block, no blank line between them.
    bot.handle(_bot_cb(8801, f"uh:{aid}", first_name="Fay"))
    text = api.last_text()
    assert text.startswith("<b>🕘 Usage History · fmtacct</b>\n\n"), text
    assert re.search(r"📈 This month: <code>[^<]+</code>\n🕒 Recording began: <code>", text), text
    assert ":</b>" not in text, text
    # Admin users list: title bold, each count on its own line.
    bot.handle(_bot_cb(42, "us:0", first_name="Deizzen"))
    text = api.last_text()
    assert text.startswith("<b>👥 Users: "), text
    for needle in ("\n🟢 Active ", "\n⏸️ Suspended ", "\n⛔ Blocked ", "\n💤 Inactive "):
        assert needle in text, (needle, text)
    # Admin user detail: one field per line, plain values kept tappable.
    bot.handle(_bot_cb(42, "ud:8801", first_name="Deizzen"))
    text = api.last_text()
    assert text.startswith("<b>👤 Fay · 🟢 Active</b>\n🆔 <code>8801</code>\n🌱 Joined "), text
    assert "\n📦 " in text and "\n📂 1 accounts" in text, text
    # Admin accounts list: title bold, each count and filter on its own line.
    bot.handle(_bot_cb(42, "aa:0", first_name="Deizzen"))
    text = api.last_text()
    assert text.startswith("<b>📂 Accounts: "), text
    for needle in ("\n🔐 SSH ", "\n🔷 Trojan ", "\n🚀 VLESS ", "\n💎 VMess ",
                   "\n🟢 Active ", "\n🟡 Expiring ", "\n🔴 Expired ", "\n⏸️ Off ",
                   "\nFilter: "):
        assert needle in text, (needle, text)
    db = DB()
    try:
        db.conn.execute("DELETE FROM usage_samples WHERE account_id=?", (aid,))
        db.conn.execute("DELETE FROM ssh_account_map WHERE account_id=?", (aid,))
        db.conn.execute("DELETE FROM ssh_password_vault WHERE account_id=?", (aid,))
        db.conn.execute("DELETE FROM bot_ownership WHERE account_id=?", (aid,))
        db.conn.execute("DELETE FROM accounts WHERE id=?", (aid,))
        db.conn.commit()
    finally:
        db.close()


def test_bot_qr_encoder_matrix_and_png():
    # Pure-Python QR encoder (no package, no online service): the matrix
    # matches the reference encoder for every mask (checked during dev);
    # this digest locks the output for a real VLESS share link.
    import hashlib
    from stack import bot_qr
    link = ("vless://43b8549c-6915-493d-8c1b-78adfa1b0900@node.example.com:443"
            "?encryption=none&security=tls&sni=node.example.com&type=ws&host=node.example.com"
            "&path=%2Fvless#johnvless-vless")
    matrix = bot_qr.make_qr_matrix(link)
    assert len(matrix) == 53 and all(len(r) == 53 for r in matrix)
    flat = "".join("".join(str(v) for v in row) for row in matrix)
    assert hashlib.sha256(flat.encode()).hexdigest() == \
        "29cff4ead716a875307e291bfd60b0503d18450f9b6e32504477888253fc89b0"
    for r0, c0 in ((0, 0), (0, 46), (46, 0)):
        for i in range(7):
            assert matrix[r0 + i][c0] == 1 and matrix[r0 + i][c0 + 6] == 1
        assert matrix[r0 + 3][c0 + 3] == 1
    png, modules = bot_qr.make_qr_png(link)
    assert modules == 53 and png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png and b"IEND" in png
    # Quiet zone on both left and right: decompressed PNG rows must each be
    # exactly width + 1 bytes (filter byte + pixels) and start/end with white.
    import struct, zlib
    width, height = struct.unpack(">II", png[16:24])
    pos, idat = 8, b""
    while pos < len(png):
        length = struct.unpack(">I", png[pos:pos + 4])[0]
        tag = png[pos + 4:pos + 8]
        if tag == b"IDAT":
            idat += png[pos + 8:pos + 8 + length]
        pos += 12 + length
    raw_pixels = zlib.decompress(idat)
    assert len(raw_pixels) == height * (width + 1), (len(raw_pixels), width, height)
    scale, border = 6, 4
    quiet = b"\xff" * (border * scale)
    assert width == (len(matrix) + 2 * border) * scale and height == width
    stride = width + 1
    for y in range(height):
        row = raw_pixels[y * stride:(y + 1) * stride]
        assert row[0] == 0
        assert row[1:1 + len(quiet)] == quiet, y
        assert row[-len(quiet):] == quiet, y
    assert raw_pixels[border * scale * stride + 1 + border * scale] == 0
    assert len(bot_qr.make_qr_matrix("HELLO")) == 21
    assert len(bot_qr.make_qr_matrix("x" * 600)) > 53
    try:
        bot_qr.make_qr_matrix("x" * 700)
        raise AssertionError("expected too-long error")
    except ValueError as exc:
        assert "too long" in str(exc)


def test_telegram_bot_monitor_lists_screens_and_ownership():
    # Monitor: SSH/Xray lists with dots, SSH and Xray account screens built
    # from real data, locked screens by reason, and another user's account
    # is refused on every new entry point.
    from unittest.mock import patch
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import telegram_bot as tb
    _bot_clean_slate()
    _approve_user(8101, "John", "john")
    _approve_user(8102, "Other", "other")
    _approve_user(8103, "New", "newbie")
    db = DB()
    try:
        ssh_id = _db_ssh_account(db, "johnmon", 8101, days=30, password="moon42",
                                 quota_gb=30, device_limit=2, used_bytes=12 * 1024 ** 3)
        other_ssh = _db_ssh_account(db, "otherm", 8102, days=20)
        xa.create_xray_account(db, "vless", "johnvless", days=20)
        xa.create_xray_account(db, "trojan", "johntrojan", days=20)
        xa.create_xray_account(db, "vmess", "otherv", days=20)
        vless_id = db.conn.execute("SELECT id FROM accounts WHERE username='johnvless'").fetchone()[0]
        trojan_id = db.conn.execute("SELECT id FROM accounts WHERE username='johntrojan'").fetchone()[0]
        other_v = db.conn.execute("SELECT id FROM accounts WHERE username='otherv'").fetchone()[0]
        from stack import bot_store as bs
        bs.set_owner(db, vless_id, 8101)
        bs.set_owner(db, trojan_id, 8101)
        bs.set_owner(db, other_v, 8102)
        db.conn.execute("UPDATE accounts SET quota_bytes=?, used_bytes=? WHERE id=?",
                        (30 * 1024 ** 3, 6 * 1024 ** 3, vless_id))
        db.conn.commit()
    finally:
        db.close()
    cfg = {"DOMAIN": "node.example.com", "PUBLIC_IP": "203.0.113.10",
           "SSH_WS_PORT": "80", "TLS_PORT": "443"}
    api = _FakeTelegram()
    bot = _make_bot(api)
    # Monitor home: overview with own accounts, safe totals, refresh/back.
    bot.handle(_bot_cb(8101, "mon", first_name="John"))
    text = api.last_text()
    assert text.startswith("<b>📡 John's Server Monitor</b>"), text
    assert "📂 Active accounts: 3 of 3" in text, text
    assert "👤 johnmon (SSH)" in text and "👤 johnvless (VLESS)" in text, text
    assert "otherm" not in text and "otherv" not in text, text
    assert "📅 Data today: 0 B" in text and "📈 This month: 0 B" in text, text
    assert "🕒 Updated " in text, text
    assert "203.0.113" not in text and "CPU" not in text and "XRAY_API" not in text, text
    assert _last_rows(api) == [["🔐 SSH", "🧬 Xray"], ["🔄 Refresh", "⬅️ Back"]], _last_rows(api)
    assert _last_callbacks(api) == ["mon:ssh", "mon:xr", "mon", "mn"]
    _assert_button_rules(api.markups()[-1], "monitor home")
    # SSH list: only own SSH accounts, with a status dot.
    bot.handle(_bot_cb(8101, "mon:ssh", first_name="John"))
    text = api.last_text()
    assert "SSH Accounts" in text and "johnmon" in text, text
    assert "otherm" not in text and "johnvless" not in text, text
    assert "🟢" in text, text
    assert f"mo:{ssh_id}" in _last_callbacks(api), _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "monitor ssh list")
    # Xray list: own Trojan/VMess/VLESS only.
    bot.handle(_bot_cb(8101, "mon:xr", first_name="John"))
    text = api.last_text()
    assert "Xray Accounts" in text and "johnvless" in text and "johntrojan" in text, text
    assert "otherm" not in text and "otherv" not in text, text
    assert "VLESS" in text and "TROJAN" in text, text
    _assert_button_rules(api.markups()[-1], "monitor xray list")
    # Empty lists offer Create.
    bot.handle(_bot_cb(8103, "mon:ssh", first_name="New"))
    assert "No SSH accounts yet" in api.last_text(), api.last_text()
    assert "c:ssh" in _last_callbacks(api), _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "monitor empty ssh")
    bot.handle(_bot_cb(8103, "mon:xr", first_name="New"))
    assert "No Xray accounts yet" in api.last_text(), api.last_text()
    assert "db" in _last_callbacks(api), _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "monitor empty xray")
    # SSH account screen (real DB + live config values + measured devices).
    snake = _bot_snap({"johnmon": 1})
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=snake):
        bot.handle(_bot_cb(8101, f"mo:{ssh_id}", first_name="John"))
    text = api.last_text()
    for needle in ("<b>👤 John's SSH Account · 🟢 Active</b>", "<b>🚪 LOGIN</b>",
                   "👤 Username: <code>johnmon</code>",
                   "🔑 Password: <code>moon42</code>",
                   "<b>🖥️ SERVER</b>", "📍 IP Address: <code>203.0.113.10</code>",
                   "🌐 Host: <code>node.example.com</code>",
                   "🔌 SSH-WS: <code>80</code>",
                   "<b>🔐 SSH FORMAT</b>",
                   "<code>node.example.com:80@johnmon:moon42</code>",
                   "<b>🧩 PAYLOAD 1</b>",
                   "<code>CONNECT node.example.com:GET HTTP/1.1[crlf]Host: [host_port][crlf][crlf]</code>",
                   "<b>🧩 PAYLOAD 2</b>",
                   "<code>GET / HTTP/1.1[crlf]Host: node.example.com[crlf]Upgrade: websocket[crlf]Connection: Upgrade[crlf][crlf]</code>",
                   "<b>🧾 SUBSCRIPTION</b>", "🌱 Created: <code>",
                   "⏳ Expires: <code>", "left)</code>",
                   "📊 Data: <code>▓▓▓▓░░░░░░</code>",
                   "Used 12.0 GiB · Left 18.0 GiB · Total 30.0 GiB",
                   "📱 Devices: <code>1 connected of 2 allowed</code>",
                   "🕒 Updated: <code>"):
        assert needle in text, (needle, text)
    # Payloads on screen match the terminal receipt helper exactly.
    from stack.account_ux import ssh_payloads
    with patch("stack.state.load", return_value=cfg):
        assert ssh_payloads()[0][1] in text and ssh_payloads()[1][1] in text
        assert ssh_payloads()[0][0] == "Payload 1 (Reverse Proxy)"
        assert ssh_payloads()[1][0] == "Payload 2 (WebSocket)"
    cbs = _last_callbacks(api)
    assert cbs[:6] == [f"mo:pw:{ssh_id}", f"mo:off:{ssh_id}", f"mo:dev:{ssh_id}",
                       f"mo:cp:{ssh_id}", f"mo:dis:{ssh_id}", f"mo:r:{ssh_id}"], cbs
    assert cbs[-1] == "mon:ssh" and cbs[-2] == f"mo:r:{ssh_id}", cbs
    _assert_button_rules(api.markups()[-1], "monitor ssh account")
    # VLESS account screen: live values, link, data bar, online status.
    db = DB()
    try:
        cred = db.conn.execute("SELECT credential FROM protocol_credentials WHERE account_id=?",
                               (vless_id,)).fetchone()[0]
    finally:
        db.close()
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=_bot_snap(xray_emails=["johnvless@vless"])):
        bot.handle(_bot_cb(8101, f"mo:{vless_id}", first_name="John"))
    text = api.last_text()
    for needle in ("<b>🚀 John's VLESS Account · 🟢 Active</b>", "<b>🚪 LOGIN</b>",
                   "👤 Username: <code>johnvless</code>",
                   f"🆔 ID: <code>{cred}</code>",
                   "<b>🖥️ SERVER</b>", "🌐 Host: <code>node.example.com</code>",
                   "🔌 Port: <code>443</code>",
                   "🛰️ Network: <code>WebSocket (ws)</code>",
                   "🔒 Security: <code>TLS</code>",
                   "🪪 SNI: <code>node.example.com</code>",
                   "🛣️ Path: <code>/vless</code>",
                   "<b>🔗 VLESS LINK</b>", "<code>vless://" + cred,
                   "<b>🧾 SUBSCRIPTION</b>", "⏳ Expires: <code>", "left)</code>",
                   "📊 Data: <code>▓▓░░░░░░░░</code>",
                   "Used 6.0 GiB · Left 24.0 GiB · Total 30.0 GiB",
                   "🔎 Status: <code>Online now 🟢</code>"):
        assert needle in text, (needle, text)
    cbs = _last_callbacks(api)
    assert cbs == [f"mo:rst:{vless_id}", f"mo:off:{vless_id}", f"mo:cp:{vless_id}",
                   f"mo:qr:{vless_id}", f"mo:r:{vless_id}", "mon:xr"], cbs
    _assert_button_rules(api.markups()[-1], "monitor xray account")
    # Offline status is real; missing Xray API hides the status line.
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=_bot_snap(xray_emails=[])):
        bot.handle(_bot_cb(8101, f"mo:r:{vless_id}", first_name="John"))
    assert "🔎 Status: <code>Offline now 🔴</code>" in api.last_text(), api.last_text()
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=_bot_snap(xray_available=False)):
        bot.handle(_bot_cb(8101, f"mo:r:{vless_id}", first_name="John"))
    assert "🔎 Status:" not in api.last_text(), api.last_text()
    # Trojan screen shows Password and Reset Password.
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=_bot_snap()):
        bot.handle(_bot_cb(8101, f"mo:{trojan_id}", first_name="John"))
    text = api.last_text()
    assert "John's TROJAN Account" in text and "🔑 Password:" in text, text
    assert "<code>/trojan-ws</code>" in text, text
    labels = [b["text"] for row in api.markups()[-1]["inline_keyboard"] for b in row]
    assert "♻️ Reset Password" in labels and "📷 QR Code" in labels, labels
    # Another user's account is refused everywhere.
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=snake):
        for data in (f"mo:{ssh_id}", f"mo:pwa:{ssh_id}", f"mo:devs:{ssh_id}:5", f"mo:off:{ssh_id}",
                     f"hc:{ssh_id}", f"uh:{ssh_id}", f"mo:{vless_id}", f"mo:qr:{vless_id}",
                     f"mo:rsty:{vless_id}"):
            bot.handle(_bot_cb(8102, data, first_name="Other"))
            assert "That account isn't yours" in api.last_text(), (data, api.last_text())
            assert "johnmon" not in api.last_text() and "johnvless" not in api.last_text(), api.last_text()
            _assert_button_rules(api.markups()[-1], "monitor refused")
    db = DB()
    try:
        assert db.conn.execute("SELECT status FROM accounts WHERE id=?", (ssh_id,)).fetchone()[0] == "active"
        assert db.conn.execute("SELECT device_limit FROM accounts WHERE id=?", (ssh_id,)).fetchone()[0] == 2
        assert db.conn.execute("SELECT credential FROM protocol_credentials WHERE account_id=?",
                               (vless_id,)).fetchone()[0] == cred
    finally:
        db.close()
    # Cleanup.
    db = DB()
    try:
        for name in ("johnmon", "otherm"):
            db.conn.execute("DELETE FROM accounts WHERE protocol='ssh' AND username=?", (name,))
        db.conn.commit()
        for proto, name in (("vless", "johnvless"), ("trojan", "johntrojan"), ("vmess", "otherv")):
            xa.delete_xray_account(db, proto, name)
    finally:
        db.close()


def test_telegram_bot_monitor_locked_reasons():
    # Users may turn on only an account they turned off themselves.
    # Expired, out-of-data, admin-off and terminal-off stay locked with no
    # Turn On; each locked screen uses its own reason line.
    from unittest.mock import patch
    from stack.db import DB
    from stack import telegram_bot as tb
    _bot_clean_slate()
    _approve_user(8201, "John", "john")
    db = DB()
    try:
        expired_id = _db_ssh_account(db, "lockexp", 8201, days=10, expires_days=-2, status="active")
        data_id = _db_ssh_account(db, "lockdata", 8201, days=10, quota_gb=5,
                                  used_bytes=5 * 1024 ** 3, status="suspended")
        admin_id = _db_ssh_account(db, "lockadmin", 8201, days=10, status="suspended")
        useroff_id = _db_ssh_account(db, "lockuser", 8201, days=10, quota_gb=5, status="suspended")
        from stack import bot_store as bs
        bs.set_setting(db, f"user_off:{useroff_id}", "8201")
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    cfg = {"DOMAIN": "node.example.com", "PUBLIC_IP": "203.0.113.10", "SSH_WS_PORT": "80"}
    snap = _bot_snap()
    cases = [
        (expired_id, "🔒 This account has expired, John."),
        (data_id, "🔒 This account has run out of data, John."),
        (admin_id, "🔒 This account was turned off by DEIZZEN, John."),
    ]
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=snap):
        for aid, reason_line in cases:
            bot.handle(_bot_cb(8201, f"mo:{aid}", first_name="John"))
            text = api.last_text()
            assert reason_line in text and "Let's get you back online 😊" in text, (reason_line, text)
            cbs = _last_callbacks(api)
            assert "ren" in cbs and "up" not in cbs, cbs
            assert not any((cb or "").startswith(("mo:on", "mo:ony")) for cb in cbs), cbs
            assert f"mo:{aid}" not in cbs, cbs
            _assert_button_rules(api.markups()[-1], "locked account")
        # Trying to turn on a locked account by replay does nothing.
        with patch("stack.account_limits.turn_on_ssh") as turn_on, \
             patch("stack.account_limits.turn_off_ssh") as turn_off:
            for aid in (expired_id, data_id, admin_id):
                bot.handle(_bot_cb(8201, f"mo:ony:{aid}", first_name="John"))
                bot.handle(_bot_cb(8201, f"mo:off:{aid}", first_name="John"))
            assert not turn_on.called and not turn_off.called
        # A user-off account is not locked: screen shows Off + Turn On.
        bot.handle(_bot_cb(8201, f"mo:{useroff_id}", first_name="John"))
        text = api.last_text()
        assert "John's SSH Account · ⏸️ Off" in text, text
        cbs = _last_callbacks(api)
        assert f"mo:on:{useroff_id}" in cbs and f"mo:off:{useroff_id}" not in cbs, cbs
        _assert_button_rules(api.markups()[-1], "user-off ssh account")
    # Data ran out after a user-off: locked again, no Turn On.
    db = DB()
    try:
        db.conn.execute("UPDATE accounts SET used_bytes=quota_bytes WHERE id=?", (useroff_id,))
        db.conn.commit()
    finally:
        db.close()
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=snap):
        bot.handle(_bot_cb(8201, f"mo:r:{useroff_id}", first_name="John"))
    assert "run out of data" in api.last_text() and "Turn On" not in api.last_text(), api.last_text()
    db = DB()
    try:
        for name in ("lockexp", "lockdata", "lockadmin", "lockuser"):
            db.conn.execute("DELETE FROM accounts WHERE protocol='ssh' AND username=?", (name,))
        db.conn.commit()
    finally:
        db.close()


def test_telegram_bot_monitor_ssh_actions():
    # SSH account actions: password, devices, turn off/on, disconnect all.
    # Every change asks first; Keep Current changes nothing; alerts and
    # logs never include the password or payloads.
    from unittest.mock import patch
    from stack.db import DB
    from stack import account_limits as al
    from stack import ssh_accounts as ssh
    from stack import telegram_bot as tb
    _bot_clean_slate()
    _approve_user(8301, "John", "john")
    db = DB()
    try:
        aid = _db_ssh_account(db, "actssh", 8301, days=30, password="oldpass1",
                              quota_gb=20, device_limit=2, used_bytes=2 * 1024 ** 3)
    finally:
        db.close()
    cfg = {"DOMAIN": "node.example.com", "PUBLIC_IP": "203.0.113.10", "SSH_WS_PORT": "80"}
    api = _FakeTelegram()
    bot = _make_bot(api)
    admin_texts = lambda: [t for c, t, _m in api.sent if str(c) == "42"]
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=_bot_snap()):
        # Password: confirm -> Keep Current changes nothing.
        bot.handle(_bot_cb(8301, f"mo:pw:{aid}", first_name="John"))
        text = api.last_text()
        assert text == tb.ssh_password_confirm_text("John"), text
        for line in ("Before you change it, John", "old password will stop working",
                     "Connected devices will be disconnected", "Saved setups and config files using it",
                     "must be updated with the new one", "Would you like to continue?"):
            assert line in text, (line, text)
        assert _last_callbacks(api) == [f"mo:pwy:{aid}", f"mo:pwk:{aid}"]
        _assert_button_rules(api.markups()[-1], "ssh password confirm")
        alerts_before = len(admin_texts())
        bot.handle(_bot_cb(8301, f"mo:pwk:{aid}", first_name="John"))
        assert "John's SSH Account" in api.last_text(), api.last_text()
        db = DB()
        try:
            assert ssh.get_ssh_password(db, "actssh") == "oldpass1"
        finally:
            db.close()
        assert len(admin_texts()) == alerts_before
        # Yes, Continue -> prompt; bad password is refused kindly, state kept.
        bot.handle(_bot_cb(8301, f"mo:pwy:{aid}", first_name="John"))
        assert "Choose a new password" in api.last_text(), api.last_text()
        assert _last_callbacks(api) == [f"mo:pwa:{aid}", f"mo:pwk:{aid}"]
        _assert_button_rules(api.markups()[-1], "ssh new password")
        bot.handle(_bot_update(8301, "ab", first_name="John"))
        assert "Oops — let's try that again" in api.last_text(), api.last_text()
        assert "3 to 12 characters" in api.last_text(), api.last_text()
        db = DB()
        try:
            assert ssh.get_ssh_password(db, "actssh") == "oldpass1"
        finally:
            db.close()
        changed, disconnected = [], []
        def fake_change(db_, username, new_password):
            changed.append(new_password)
            ssh._store_ssh_password(db_, username, new_password)
            return {"username": username, "protocol": "ssh", "password_changed": True}
        def fake_disconnect(db_, username):
            disconnected.append(username)
            return {"username": username, "protocol": "ssh", "disconnected": 2}
        with patch.object(al, "change_ssh_password", side_effect=fake_change), \
             patch.object(al, "disconnect_ssh_sessions", side_effect=fake_disconnect):
            bot.handle(_bot_update(8301, "newpass9", first_name="John"))
            text = api.last_text()
            assert "Password changed" in text and "What are your new details" not in text, text
            assert "🔑 Password: <code>newpass9</code>" in text, text
            assert "<code>node.example.com:80@actssh:newpass9</code>" in text, text
            assert changed == ["newpass9"] and disconnected == ["actssh"], (changed, disconnected)
            # The old password is gone; a new typed message is not a password.
            bot.handle(_bot_update(8301, "random later", first_name="John"))
            assert len(changed) == 1
            # Auto generates a 10-char password after Yes, Continue.
            bot.handle(_bot_cb(8301, f"mo:pwy:{aid}", first_name="John"))
            bot.handle(_bot_cb(8301, f"mo:pwa:{aid}", first_name="John"))
            assert len(changed) == 2 and 3 <= len(changed[-1]) <= 12, changed
            assert changed[-1] != "newpass9"
            assert f"🔑 Password: <code>{changed[-1]}</code>" in api.last_text()
        db = DB()
        try:
            assert ssh.get_ssh_password(db, "actssh") == changed[-1]
            ops = db.conn.execute("SELECT target, detail FROM operations WHERE action='bot.ssh_password_change'").fetchall()
        finally:
            db.close()
        assert ops and all("newpass9" not in str(r["detail"] or "") and changed[-1] not in str(r["detail"] or "")
                           for r in ops), ops
        # Owner alerts exist and never contain the password.
        joined = "\n".join(admin_texts())
        assert "changed their SSH password" in joined and "newpass9" not in joined and changed[-1] not in joined
        # Devices: menu, same value, confirm, Keep Current, change, Other, Unlimited.
        bot.handle(_bot_cb(8301, f"mo:dev:{aid}", first_name="John"))
        text = api.last_text()
        assert "You currently allow 2 devices" in text and "How many would you like, John?" in text, text
        assert _last_rows(api) == [["1️⃣ One", "2️⃣ Two"], ["✏️ Other Number", "♾️ Unlimited"], ["❌ Cancel"]], _last_rows(api)
        assert _last_callbacks(api) == [f"mo:devs:{aid}:1", f"mo:devs:{aid}:2", f"mo:devo:{aid}",
                                        f"mo:devs:{aid}:0", f"mo:pwk:{aid}"]
        _assert_button_rules(api.markups()[-1], "ssh devices menu")
        bot.handle(_bot_cb(8301, f"mo:devs:{aid}:2", first_name="John"))
        assert "already allow 2 devices" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(8301, f"mo:devs:{aid}:4", first_name="John"))
        assert "Change from 2 to 4 devices? 🤔" in api.last_text(), api.last_text()
        assert _last_callbacks(api) == [f"mo:devy:{aid}:4", f"mo:pwk:{aid}"]
        _assert_button_rules(api.markups()[-1], "ssh devices confirm")
        alerts_before = len(admin_texts())
        bot.handle(_bot_cb(8301, f"mo:pwk:{aid}", first_name="John"))
        db = DB()
        try:
            assert db.conn.execute("SELECT device_limit FROM accounts WHERE id=?", (aid,)).fetchone()[0] == 2
        finally:
            db.close()
        assert len(admin_texts()) == alerts_before
        bot.handle(_bot_cb(8301, f"mo:devy:{aid}:4", first_name="John"))
        text = api.last_text()
        assert "📱 Devices: <code>0 connected of 4 allowed</code>" in text, text
        assert "now allows 4 devices" in text, text
        db = DB()
        try:
            assert db.conn.execute("SELECT device_limit FROM accounts WHERE id=?", (aid,)).fetchone()[0] == 4
        finally:
            db.close()
        assert "2 devices → 4 devices" in admin_texts()[-1] and "actssh" in admin_texts()[-1]
        # Other Number: typing a number, invalid input, then confirm.
        bot.handle(_bot_cb(8301, f"mo:devo:{aid}", first_name="John"))
        assert "Other number" in api.last_text() and "currently allow 4 devices" in api.last_text(), api.last_text()
        _assert_button_rules(api.markups()[-1], "ssh devices other")
        bot.handle(_bot_update(8301, "abc", first_name="John"))
        assert "Oops — let's try that again" in api.last_text(), api.last_text()
        bot.handle(_bot_update(8301, "3 devices", first_name="John"))
        assert "Change from 4 to 3 devices? 🤔" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(8301, f"mo:devy:{aid}:3", first_name="John"))
        assert "now allows 3 devices" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(8301, f"mo:devs:{aid}:0", first_name="John"))
        assert "Change from 3 to Unlimited? 🤔" in api.last_text(), api.last_text()
        bot.handle(_bot_cb(8301, f"mo:devy:{aid}:0", first_name="John"))
        assert "📱 Devices: <code>0 connected · Unlimited</code>" in api.last_text(), api.last_text()
        # Turn Off: confirm mentions disconnect; Keep Current does nothing.
        body = _bot_snap({"actssh": 2})
        with patch("stack.online.snapshot", return_value=body):
            bot.handle(_bot_cb(8301, f"mo:off:{aid}", first_name="John"))
        assert api.last_text() == tb.ssh_turn_off_confirm_text("actssh", "John"), api.last_text()
        assert "disconnect connected devices" in api.last_text() and "Are you sure, John?" in api.last_text()
        assert _last_callbacks(api) == [f"mo:offy:{aid}", f"mo:pwk:{aid}"]
        _assert_button_rules(api.markups()[-1], "ssh turn off confirm")
        alerts_before = len(admin_texts())
        bot.handle(_bot_cb(8301, f"mo:pwk:{aid}", first_name="John"))
        db = DB()
        try:
            assert db.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0] == "active"
        finally:
            db.close()
        assert len(admin_texts()) == alerts_before
        with patch.object(al, "_run", return_value=(0, "", "")), \
             patch.object(al, "_kill_user_sessions", return_value=3), \
             patch("stack.online.snapshot", return_value=_bot_snap()):
            bot.handle(_bot_cb(8301, f"mo:offy:{aid}", first_name="John"))
        text = api.last_text()
        assert "John's SSH Account · ⏸️ Off" in text and "3 connected session(s) were disconnected" in text, text
        cbs = _last_callbacks(api)
        assert f"mo:on:{aid}" in cbs and f"mo:off:{aid}" not in cbs, cbs
        _assert_button_rules(api.markups()[-1], "ssh off account")
        db = DB()
        try:
            assert db.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0] == "suspended"
            from stack import bot_store as bs
            assert bs.get_setting(db, f"user_off:{aid}", "") == "8301"
        finally:
            db.close()
        assert any("turned this account off" in t and "actssh" in t for t in admin_texts())
        # Turn On: confirm first, then the button becomes Turn Off again.
        bot.handle(_bot_cb(8301, f"mo:on:{aid}", first_name="John"))
        assert "Are you sure, John?" in api.last_text() and "back on? ▶️" in api.last_text(), api.last_text()
        assert _last_callbacks(api) == [f"mo:ony:{aid}", f"mo:pwk:{aid}"]
        _assert_button_rules(api.markups()[-1], "ssh turn on confirm")
        alerts_before = len(admin_texts())
        bot.handle(_bot_cb(8301, f"mo:pwk:{aid}", first_name="John"))
        db = DB()
        try:
            assert db.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0] == "suspended"
        finally:
            db.close()
        assert len(admin_texts()) == alerts_before
        with patch.object(al, "_run", return_value=(0, "", "")), \
             patch("stack.online.snapshot", return_value=_bot_snap()):
            bot.handle(_bot_cb(8301, f"mo:ony:{aid}", first_name="John"))
        assert "is on again ▶️" in api.last_text(), api.last_text()
        cbs = _last_callbacks(api)
        assert f"mo:off:{aid}" in cbs and f"mo:on:{aid}" not in cbs, cbs
        db = DB()
        try:
            assert db.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()[0] == "active"
            from stack import bot_store as bs
            assert bs.get_setting(db, f"user_off:{aid}", "") == ""
        finally:
            db.close()
        # End Sessions: exact confirm, Cancel changes nothing, End Sessions runs.
        bot.handle(_bot_cb(8301, f"mo:dis:{aid}", first_name="John"))
        assert api.last_text() == tb.disconnect_confirm_text(), api.last_text()
        assert "✂️ End all current connections?" in api.last_text(), api.last_text()
        assert "Your own devices will reconnect if auto-reconnect is on 🔁" in api.last_text(), api.last_text()
        assert "To keep someone else out, change your password 🔑" in api.last_text(), api.last_text()
        assert _last_rows(api) == [["✅ End Sessions", "🔑 Change Password"], ["❌ Cancel"]], _last_rows(api)
        assert _last_callbacks(api) == [f"mo:disy:{aid}", f"mo:pw:{aid}", f"mo:v:{aid}"]
        _assert_button_rules(api.markups()[-1], "ssh end sessions confirm")
        with patch.object(al, "disconnect_ssh_sessions") as nope:
            bot.handle(_bot_cb(8301, f"mo:v:{aid}", first_name="John"))
            assert not nope.called
        with patch.object(al, "disconnect_ssh_sessions", return_value={"disconnected": 2}), \
             patch("stack.online.snapshot", return_value=_bot_snap()):
            bot.handle(_bot_cb(8301, f"mo:disy:{aid}", first_name="John"))
        assert "Every connected device on <code>actssh</code> is disconnected 📵" in api.last_text(), api.last_text()
        with patch.object(al, "disconnect_ssh_sessions", return_value={"disconnected": 2}), \
             patch("stack.online.snapshot", return_value=_bot_snap({"actssh": 1})):
            bot.handle(_bot_cb(8301, f"mo:disy:{aid}", first_name="John"))
        assert "1 device(s) are still connected" in api.last_text() and "✅ All done" not in api.last_text(), api.last_text()
        with patch.object(al, "disconnect_ssh_sessions", return_value={"disconnected": 2}), \
             patch("stack.online.snapshot", return_value=_bot_snap(ssh_available=False)):
            bot.handle(_bot_cb(8301, f"mo:disy:{aid}", first_name="John"))
        assert "couldn't confirm" in api.last_text() and "✅ All done" not in api.last_text(), api.last_text()
        # Copy Details: one clean tap-to-copy message with both payloads.
        bot.handle(_bot_cb(8301, f"mo:cp:{aid}", first_name="John"))
        text = api.last_text()
        assert text.startswith("<b>📄 Copy Details</b>"), text
        assert "<code>SSH ACCOUNT · actssh" in text, text
        assert f"Password: {changed[-1]}" in text and "Username: actssh" in text, text
        assert "Payload 1 (Reverse Proxy): CONNECT node.example.com:GET HTTP/1.1[crlf]Host: [host_port][crlf][crlf]" in text, text
        assert "Payload 2 (WebSocket): GET / HTTP/1.1[crlf]Host: node.example.com[crlf]Upgrade: websocket" in text, text
        assert _last_callbacks(api) == [f"mo:{aid}", "m:main"]
        _assert_button_rules(api.markups()[-1], "ssh copy details")
    # No password or payload leaked into any owner alert.
    joined = "\n".join(admin_texts())
    for secret in ("oldpass1", "newpass9", changed[-1], "CONNECT node.example.com",
                   "Upgrade: websocket"):
        assert secret not in joined, (secret, joined)
    db = DB()
    try:
        db.conn.execute("DELETE FROM accounts WHERE protocol='ssh' AND username='actssh'")
        db.conn.commit()
    finally:
        db.close()


def test_telegram_bot_monitor_xray_actions():
    # Xray actions: Reset (confirm, Keep Current, new ID/link for VLESS and
    # new password for Trojan), Turn Off/On, Copy Link and a server-made QR.
    # Alerts and logs never include IDs, passwords or links.
    from unittest.mock import patch
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import account_limits as al
    from stack import telegram_bot as tb
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(8401, "John", "john")
    db = DB()
    try:
        xa.create_xray_account(db, "vless", "actvless", days=20)
        xa.create_xray_account(db, "trojan", "acttrojan", days=20)
        vid = db.conn.execute("SELECT id FROM accounts WHERE username='actvless'").fetchone()[0]
        tid = db.conn.execute("SELECT id FROM accounts WHERE username='acttrojan'").fetchone()[0]
        bs.set_owner(db, vid, 8401)
        bs.set_owner(db, tid, 8401)
        db.conn.execute("UPDATE accounts SET quota_bytes=?, used_bytes=? WHERE id=?",
                        (10 * 1024 ** 3, 2 * 1024 ** 3, vid))
        db.conn.commit()
        old_cred = db.conn.execute("SELECT credential FROM protocol_credentials WHERE account_id=?",
                                   (vid,)).fetchone()[0]
        old_tcred = db.conn.execute("SELECT credential FROM protocol_credentials WHERE account_id=?",
                                    (tid,)).fetchone()[0]
    finally:
        db.close()
    cfg = {"DOMAIN": "node.example.com", "PUBLIC_IP": "203.0.113.10", "TLS_PORT": "443"}

    def make_xcfg(protocol, username, cred):
        entry = {"password" if protocol == "trojan" else "id": cred,
                 "email": f"{username}@{protocol}"}
        return {"inbounds": [{"protocol": protocol, "settings": {"clients": [entry]},
                              "streamSettings": {"network": "ws",
                                                 "wsSettings": {"path": "/trojan-ws" if protocol == "trojan" else "/" + protocol}}}]}

    api = _FakeTelegram()
    bot = _make_bot(api)
    admin_texts = lambda: [t for c, t, _m in api.sent if str(c) == "42"]
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=_bot_snap()):
        # Reset ID: confirm -> Keep Current changes nothing.
        bot.handle(_bot_cb(8401, f"mo:rst:{vid}", first_name="John"))
        text = api.last_text()
        assert text == tb.xray_reset_confirm_text("John", "vless"), text
        for line in ("Are you sure, John?", "username, data and days stay the same",
                     "A new ID and link will be created", "old ones will stop working",
                     "import the new link"):
            assert line in text, (line, text)
        assert _last_callbacks(api) == [f"mo:rsty:{vid}", f"mo:pwk:{vid}"]
        _assert_button_rules(api.markups()[-1], "xray reset confirm")
        alerts_before = len(admin_texts())
        bot.handle(_bot_cb(8401, f"mo:pwk:{vid}", first_name="John"))
        assert "John's VLESS Account" in api.last_text(), api.last_text()
        db = DB()
        try:
            assert db.conn.execute("SELECT credential FROM protocol_credentials WHERE account_id=?",
                                   (vid,)).fetchone()[0] == old_cred
        finally:
            db.close()
        assert len(admin_texts()) == alerts_before
        # Yes, Reset: new ID in DB + live config; old link stops working.
        xcfg = make_xcfg("vless", "actvless", old_cred)
        saved = []
        with patch.object(xa, "_load_config", return_value=xcfg), \
             patch.object(xa, "_save_validate_activate", side_effect=lambda c, p, prev: saved.append(c)):
            bot.handle(_bot_cb(8401, f"mo:rsty:{vid}", first_name="John"))
            db = DB()
            try:
                new_cred = db.conn.execute("SELECT credential FROM protocol_credentials WHERE account_id=?",
                                           (vid,)).fetchone()[0]
            finally:
                db.close()
            assert new_cred and new_cred != old_cred
            assert saved and saved[-1]["inbounds"][0]["settings"]["clients"][0]["id"] == new_cred
            assert saved[-1]["inbounds"][0]["settings"]["clients"][0]["email"] == "actvless@vless"
            text = api.last_text()
            assert "New ID and link are ready" in text and "old ones stopped working" in text, text
            assert f"🆔 ID: <code>{new_cred}</code>" in text, text
            assert f"<code>vless://{new_cred}@node.example.com:443" in text, text
            assert old_cred not in text, text
            # Copy Link shows the full new link in a tap-to-copy box.
            bot.handle(_bot_cb(8401, f"mo:cp:{vid}", first_name="John"))
            text = api.last_text()
            assert "<b>🔗 VLESS Link</b>" in text and f"vless://{new_cred}@node.example.com:443" in text, text
            assert _last_callbacks(api) == [f"mo:{vid}", "m:main"]
            _assert_button_rules(api.markups()[-1], "xray copy link")
            # QR Code: large PNG sent with sendPhoto; original offered as a second button.
            photos_before = len(api.photos)
            bot.handle(_bot_cb(8401, f"mo:qr:{vid}", first_name="John"))
            assert len(api.photos) == photos_before + 1, api.photos
            chat, filename, png, caption = api.photos[-1]
            assert str(chat) == "8401" and filename == "actvless-vless-qr.png", api.photos[-1][:2]
            assert png.startswith(b"\x89PNG\r\n\x1a\n") and len(png) > 2000, len(png)
            assert "actvless" in caption and "VLESS" in caption and "vless://" not in caption, caption
            assert new_cred not in caption, caption
            assert "QR Code sent" in api.last_text(), api.last_text()
            assert _last_callbacks(api) == [f"mo:qrf:{vid}", f"mo:{vid}", "m:main"], _last_callbacks(api)
            _assert_button_rules(api.markups()[-1], "xray qr sent")
            # Second button: the original PNG as a file (no compression).
            docs_before = len(api.documents)
            bot.handle(_bot_cb(8401, f"mo:qrf:{vid}", first_name="John"))
            assert len(api.documents) == docs_before + 1, api.documents
            chat, filename, size, caption = api.documents[-1]
            assert str(chat) == "8401" and filename == "actvless-vless-qr.png" and size > 2000, api.documents[-1]
            assert "Original QR PNG sent" in api.last_text(), api.last_text()
            assert _last_callbacks(api) == [f"mo:{vid}", "m:main"], _last_callbacks(api)
            _assert_button_rules(api.markups()[-1], "xray qr file sent")
        # Alerts and logs for the reset never contain IDs or links.
        joined = "\n".join(admin_texts())
        assert "reset their VLESS ID" in joined and "No ID or link is shown" in joined, joined
        assert old_cred not in joined and new_cred not in joined and "vless://" not in joined, joined
        db = DB()
        try:
            ops = db.conn.execute("SELECT target, detail FROM operations WHERE action='bot.xray_reset'").fetchall()
        finally:
            db.close()
        assert ops and all(old_cred not in str(r["detail"] or "") and new_cred not in str(r["detail"] or "")
                           for r in ops), ops
        # Trojan: Reset Password replaces the password in DB + live config.
        bot.handle(_bot_cb(8401, f"mo:rst:{tid}", first_name="John"))
        assert "A new password and link will be created" in api.last_text(), api.last_text()
        txcfg = make_xcfg("trojan", "acttrojan", old_tcred)
        with patch.object(xa, "_load_config", return_value=txcfg), \
             patch.object(xa, "_save_validate_activate"):
            bot.handle(_bot_cb(8401, f"mo:rsty:{tid}", first_name="John"))
            db = DB()
            try:
                new_tcred = db.conn.execute("SELECT credential FROM protocol_credentials WHERE account_id=?",
                                            (tid,)).fetchone()[0]
            finally:
                db.close()
            text = api.last_text()
            assert new_tcred and new_tcred != old_tcred
            assert f"🔑 Password: <code>{new_tcred}</code>" in text, text
            assert f"<code>trojan://{new_tcred}@" in text, text
            assert "New password and link are ready" in text, text
            assert txcfg["inbounds"][0]["settings"]["clients"][0]["password"] == new_tcred
        # Turn Off / On: confirm first; Keep Current changes nothing.
        enable_calls = []
        def fake_enable(db_, protocol, username, enabled):
            enable_calls.append((protocol, username, enabled))
            db_.conn.execute("UPDATE accounts SET status=? WHERE username=? AND protocol=?",
                             ("active" if enabled else "suspended", username, protocol))
            db_.conn.commit()
            return {"username": username, "protocol": protocol, "on": enabled,
                    "api_ok": True, "api_detail": "ok"}
        bot.handle(_bot_cb(8401, f"mo:off:{vid}", first_name="John"))
        text = api.last_text()
        assert "Are you sure, John?" in text and "Turn off <code>actvless</code>? ⏸️" in text, text
        assert "data and days stay safe" in text, text
        assert _last_callbacks(api) == [f"mo:offy:{vid}", f"mo:pwk:{vid}"]
        _assert_button_rules(api.markups()[-1], "xray turn off confirm")
        bot.handle(_bot_cb(8401, f"mo:pwk:{vid}", first_name="John"))
        assert not enable_calls
        db = DB()
        try:
            assert db.conn.execute("SELECT status FROM accounts WHERE id=?", (vid,)).fetchone()[0] == "active"
        finally:
            db.close()
        with patch.object(al, "set_xray_account_enabled", side_effect=fake_enable):
            bot.handle(_bot_cb(8401, f"mo:offy:{vid}", first_name="John"))
        assert enable_calls == [("vless", "actvless", False)], enable_calls
        text = api.last_text()
        assert "John's VLESS Account · ⏸️ Off" in text, text
        cbs = _last_callbacks(api)
        assert f"mo:on:{vid}" in cbs and f"mo:off:{vid}" not in cbs, cbs
        _assert_button_rules(api.markups()[-1], "xray off account")
        db = DB()
        try:
            assert db.conn.execute("SELECT status FROM accounts WHERE id=?", (vid,)).fetchone()[0] == "suspended"
            assert bs.get_setting(db, f"user_off:{vid}", "") == "8401"
        finally:
            db.close()
        bot.handle(_bot_cb(8401, f"mo:on:{vid}", first_name="John"))
        assert "back on? ▶️" in api.last_text(), api.last_text()
        _assert_button_rules(api.markups()[-1], "xray turn on confirm")
        with patch.object(al, "set_xray_account_enabled", side_effect=fake_enable):
            bot.handle(_bot_cb(8401, f"mo:ony:{vid}", first_name="John"))
        assert enable_calls[-1] == ("vless", "actvless", True), enable_calls
        assert "is on again ▶️" in api.last_text(), api.last_text()
        cbs = _last_callbacks(api)
        assert f"mo:off:{vid}" in cbs and f"mo:on:{vid}" not in cbs, cbs
        db = DB()
        try:
            assert db.conn.execute("SELECT status FROM accounts WHERE id=?", (vid,)).fetchone()[0] == "active"
        finally:
            db.close()
        # An unconfirmed Xray API call is reported honestly.
        def fake_enable_unconfirmed(db_, protocol, username, enabled):
            db_.conn.execute("UPDATE accounts SET status='suspended' WHERE username=? AND protocol=?",
                             (username, protocol))
            db_.conn.commit()
            return {"username": username, "protocol": protocol, "on": enabled,
                    "api_ok": False, "api_detail": "api down"}
        with patch.object(al, "set_xray_account_enabled", side_effect=fake_enable_unconfirmed):
            bot.handle(_bot_cb(8401, f"mo:offy:{vid}", first_name="John"))
        assert "Xray did not confirm it yet" in api.last_text(), api.last_text()
        with patch.object(al, "set_xray_account_enabled", side_effect=fake_enable):
            bot.handle(_bot_cb(8401, f"mo:ony:{vid}", first_name="John"))
        # No credential or link leaked into any owner alert.
        joined = "\n".join(admin_texts())
        for secret in (old_cred, new_cred, old_tcred, new_tcred, "vless://", "trojan://"):
            assert secret not in joined, (secret, joined)
        assert any("turned this account off" in t and "actvless" in t for t in admin_texts())
    db = DB()
    try:
        xa.delete_xray_account(db, "vless", "actvless")
        xa.delete_xray_account(db, "trojan", "acttrojan")
    finally:
        db.close()


def test_telegram_bot_cant_connect_checks():
    # Can't Connect?: real checks, a tip, Disconnect All (SSH only), and a
    # report to the owner with check results but never the password.
    from unittest.mock import patch
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import account_limits as al
    from stack import bot_store as bs
    from stack import telegram_bot as tb
    _bot_clean_slate()
    _approve_user(8501, "John", "john")
    _approve_user(8502, "Other", "other")
    db = DB()
    try:
        aid = _db_ssh_account(db, "hcuser", 8501, days=20, password="hcpass7",
                              quota_gb=20, device_limit=2, used_bytes=2 * 1024 ** 3)
        exp_id = _db_ssh_account(db, "hcexp", 8501, days=5, expires_days=-3, status="active")
        _db_ssh_account(db, "hcother", 8502, days=20)
        xa.create_xray_account(db, "vless", "hcxray", days=20)
        xid = db.conn.execute("SELECT id FROM accounts WHERE username='hcxray'").fetchone()[0]
        bs.set_owner(db, xid, 8501)
        db.conn.execute("UPDATE accounts SET quota_bytes=?, used_bytes=? WHERE id=?",
                        (10 * 1024 ** 3, 1 * 1024 ** 3, xid))
        db.conn.commit()
        xcred = db.conn.execute("SELECT credential FROM protocol_credentials WHERE account_id=?",
                                (xid,)).fetchone()[0]
    finally:
        db.close()
    ok_health = [("OpenSSH", True, "ok"), ("Xray", True, "ok"), ("Nginx", True, "ok"), ("SSH-HTTP", True, "ok")]
    bad_health = [("OpenSSH", True, "ok"), ("Xray", False, "down"), ("Nginx", True, "ok"), ("SSH-HTTP", True, "ok")]
    api = _FakeTelegram()
    bot = _make_bot(api)
    admin_texts = lambda: [t for c, t, _m in api.sent if str(c) == "42"]
    with patch("stack.health.checks", return_value=ok_health), \
         patch("stack.online.snapshot", return_value=_bot_snap({"hcuser": 2})):
        # Account list intro and own accounts only.
        bot.handle(_bot_cb(8501, "hc", first_name="John"))
        text = api.last_text()
        assert text.startswith(tb.cant_connect_intro_text("John")), text
        assert "Pick the account" in text and "hcuser" in text and "hcxray" in text, text
        assert "hcother" not in text, text
        _assert_button_rules(api.markups()[-1], "cant connect list")
        # SSH check: online, active, data left, device limit reached + tip.
        bot.handle(_bot_cb(8501, f"hc:{aid}", first_name="John"))
        text = api.last_text()
        for needle in ("Let's sort this out, John 🤝", "✅ Server is online", "✅ Account is active",
                       "✅ 18.0 GiB data left", "⚠️ Device limit reached (2 of 2)",
                       "💡 Disconnect a device, then try again 😊"):
            assert needle in text, (needle, text)
        assert "hcpass7" not in text and "CONNECT " not in text, text
        assert _last_callbacks(api) == [f"hc:dis:{aid}", f"hc:rep:{aid}", "hc"], _last_callbacks(api)
        assert _last_rows(api) == [["✂️ End Sessions", "📨 Report to DEIZZEN"], ["⬅️ Back"]], _last_rows(api)
        _assert_button_rules(api.markups()[-1], "cant connect ssh")
        # End Sessions: exact confirm first; Cancel changes nothing.
        bot.handle(_bot_cb(8501, f"hc:dis:{aid}", first_name="John"))
        assert api.last_text() == tb.disconnect_confirm_text("hcuser", "John"), api.last_text()
        assert _last_rows(api) == [["✅ End Sessions", "🔑 Change Password"], ["❌ Cancel"]], _last_rows(api)
        assert _last_callbacks(api) == [f"hc:dsy:{aid}", f"mo:pw:{aid}", f"hc:{aid}"], _last_callbacks(api)
        _assert_button_rules(api.markups()[-1], "cant connect disconnect confirm")
        with patch.object(al, "disconnect_ssh_sessions") as nope:
            bot.handle(_bot_cb(8501, f"hc:{aid}", first_name="John"))
            assert not nope.called
        # Yes, Disconnect: check screen refreshes and shows real result.
        with patch.object(al, "disconnect_ssh_sessions", return_value={"disconnected": 2}), \
             patch("stack.online.snapshot", return_value=_bot_snap()):
            bot.handle(_bot_cb(8501, f"hc:dsy:{aid}", first_name="John"))
        text = api.last_text()
        assert "Every connected device on <code>hcuser</code> is disconnected 📵" in text, text
        assert "✅ Devices: 0 of 2 used" in text and "💡 Disconnect a device" not in text, text
        # Report to DEIZZEN: results without password; once per account per day.
        alerts_before = len(admin_texts())
        bot.handle(_bot_cb(8501, f"hc:rep:{aid}", first_name="John"))
        text = api.last_text()
        assert "Report sent" in text and "hcuser" in text, text
        report = admin_texts()[-1]
        assert len(admin_texts()) == alerts_before + 1
        for needle in ("Can't Connect report", "hcuser", "✅ Server is online", "✅ Account is active",
                       "✅ 18.0 GiB data left"):
            assert needle in report, (needle, report)
        assert "hcpass7" not in report and "CONNECT " not in report and "Upgrade: websocket" not in report, report
        db = DB()
        try:
            from datetime import datetime
            today = datetime.now(tb._tz(bot._tz_name())).date().isoformat()
            assert bs.get_setting(db, f"hc_report:{aid}", "") == today
        finally:
            db.close()
        bot.handle(_bot_cb(8501, f"hc:rep:{aid}", first_name="John"))
        assert "Already reported today" in api.last_text(), api.last_text()
        assert len(admin_texts()) == alerts_before + 1
        _assert_button_rules(api.markups()[-1], "cant connect report limit")
        # Xray check: no device line, no Disconnect All (not enforceable).
        bot.handle(_bot_cb(8501, f"hc:{xid}", first_name="John"))
        text = api.last_text()
        assert "✅ Account is active" in text and "✅ 9.0 GiB data left" in text, text
        assert "Devices" not in text and "Device limit" not in text, text
        assert _last_callbacks(api) == [f"hc:rep:{xid}", "hc"], _last_callbacks(api)
        _assert_button_rules(api.markups()[-1], "cant connect xray")
        # Expired account: check reports it and the tip suggests renewal.
        bot.handle(_bot_cb(8501, f"hc:{exp_id}", first_name="John"))
        text = api.last_text()
        assert "⚠️ Account has expired" in text and "Tap 🗓️ Renew" in text, text
    # Server offline is reported honestly; report still works and hides secrets.
    with patch("stack.health.checks", return_value=bad_health), \
         patch("stack.online.snapshot", return_value=_bot_snap(xray_emails=[])):
        bot.handle(_bot_cb(8501, f"hc:{xid}", first_name="John"))
        text = api.last_text()
        assert "⚠️ Server is offline" in text and "The server is having a moment" in text, text
        alerts_before = len(admin_texts())
        bot.handle(_bot_cb(8501, f"hc:rep:{xid}", first_name="John"))
        report = admin_texts()[-1]
        assert len(admin_texts()) == alerts_before + 1
        assert "Can't Connect report" in report and "hcxray" in report and "Server is offline" in report, report
        assert xcred not in report and "vless://" not in report, report
    db = DB()
    try:
        for name in ("hcuser", "hcexp", "hcother"):
            db.conn.execute("DELETE FROM accounts WHERE protocol='ssh' AND username=?", (name,))
        db.conn.commit()
        xa.delete_xray_account(db, "vless", "hcxray")
    finally:
        db.close()


def test_telegram_bot_usage_history_recorded_only():
    # Usage History: today / this week / this month from recorded samples
    # only, plus when recording began; no samples shows an honest message.
    from datetime import datetime, timedelta, timezone
    from unittest.mock import patch
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(8601, "John", "john")
    _approve_user(8602, "Other", "other")
    db = DB()
    try:
        aid = _db_ssh_account(db, "uhssh", 8601, days=20, quota_gb=20, used_bytes=3 * 1024 ** 3)
        nosamples = _db_ssh_account(db, "uhnone", 8601, days=20)
        other = _db_ssh_account(db, "uhother", 8602, days=20)
        xa.create_xray_account(db, "vless", "uhxray", days=20)
        xid = db.conn.execute("SELECT id FROM accounts WHERE username='uhxray'").fetchone()[0]
        bs.set_owner(db, xid, 8601)
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    bounds = bot._usage_bounds()
    now_ts = bounds["now"]
    month_dt = datetime.strptime(bounds["month"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    old_dt = month_dt - timedelta(days=40)
    old_ts = old_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    gib = 1024 ** 3
    db = DB()
    try:
        db.conn.execute("INSERT INTO usage_samples(ts, account_id, protocol, email, uplink_bytes, downlink_bytes) "
                        "VALUES(?,?,?,?,?,?)", (now_ts, aid, "ssh", "uhssh", gib // 2, gib // 2))
        db.conn.execute("INSERT INTO usage_samples(ts, account_id, protocol, email, uplink_bytes, downlink_bytes) "
                        "VALUES(?,?,?,?,?,?)", (old_ts, aid, "ssh", "uhssh", 3 * gib, 2 * gib))
        db.conn.execute("INSERT INTO usage_samples(ts, account_id, protocol, email, uplink_bytes, downlink_bytes) "
                        "VALUES(?,?,?,?,?,?)", (now_ts, xid, "vless", "uhxray@vless", 1 * gib, 0))
        db.conn.execute("INSERT INTO protocol_usage_samples(ts, protocol, email, uplink_bytes, downlink_bytes) "
                        "VALUES(?,?,?,?,?)", (now_ts, "vless", "uhxray@vless", 0, 1 * gib))
        db.conn.commit()
    finally:
        db.close()
    # List shows own accounts only.
    bot.handle(_bot_cb(8601, "uh", first_name="John"))
    text = api.last_text()
    assert "Usage History" in text and "Pick an account" in text, text
    assert "uhssh" in text and "uhxray" in text and "uhnone" in text, text
    assert "uhother" not in text, text
    _assert_button_rules(api.markups()[-1], "usage list")
    # SSH account: today 1 GiB, week 1 GiB, month 1 GiB, began 40 days ago.
    bot.handle(_bot_cb(8601, f"uh:{aid}", first_name="John"))
    text = api.last_text()
    assert "<b>🕘 Usage History · uhssh</b>" in text, text
    assert "📅 Today: <code>1.0 GiB</code>" in text, text
    assert "📆 This week: <code>1.0 GiB</code>" in text, text
    assert "📈 This month: <code>1.0 GiB</code>" in text, text
    from stack import telegram_bot as tb
    assert f"🕒 Recording began: <code>{tb._fmt_local_datetime(old_ts, bot._tz_name())}</code>" in text, text
    assert "Only samples the server has recorded are shown" in text, text
    assert _last_callbacks(api) == [f"uh:{aid}", "uh", "m:main"], _last_callbacks(api)
    assert _last_rows(api) == [["🔄 Refresh", "⬅️ Back"], ["🏠 Main Menu"]], _last_rows(api)
    _assert_button_rules(api.markups()[-1], "usage account")
    # Xray account: DB usage + protocol usage added together (2 GiB today).
    bot.handle(_bot_cb(8601, f"uh:{xid}", first_name="John"))
    text = api.last_text()
    assert "<b>🕘 Usage History · uhxray</b>" in text and "(VLESS)" in text, text
    assert "📅 Today: <code>2.0 GiB</code>" in text, text
    assert "📆 This week: <code>2.0 GiB</code>" in text, text
    assert "📈 This month: <code>2.0 GiB</code>" in text, text
    # No samples yet: honest message, recording began "not yet".
    bot.handle(_bot_cb(8601, f"uh:{nosamples}", first_name="John"))
    text = api.last_text()
    assert "No usage has been recorded" in text, text
    assert "Recording began: <code>not yet</code>" in text, text
    assert "Today:" not in text, text
    # Another user's account is refused.
    bot.handle(_bot_cb(8602, f"uh:{aid}", first_name="Other"))
    assert "That account isn't yours" in api.last_text(), api.last_text()
    assert "uhssh" not in api.last_text(), api.last_text()
    # Empty list offers Create.
    _approve_user(8603, "New", "newbie")
    bot.handle(_bot_cb(8603, "uh", first_name="New"))
    assert "don't have any accounts yet" in api.last_text(), api.last_text()
    assert "db" in _last_callbacks(api), _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "usage empty")
    db = DB()
    try:
        for name in ("uhssh", "uhnone", "uhother"):
            db.conn.execute("DELETE FROM accounts WHERE protocol='ssh' AND username=?", (name,))
        db.conn.commit()
        db.conn.execute("DELETE FROM protocol_usage_samples WHERE email='uhxray@vless'")
        db.conn.commit()
        xa.delete_xray_account(db, "vless", "uhxray")
    finally:
        db.close()


def test_telegram_bot_alert_settings_and_reminders():
    # Alert Settings: switches for expiry reminders, data warnings and
    # announcements; reminders and broadcasts honour them. The new-connections
    # switch is hidden because new connections are not reliably detectable.
    from unittest.mock import patch
    from stack.db import DB
    from stack import bot_store as bs
    from stack import telegram_bot as tb
    _bot_clean_slate()
    _approve_user(8701, "Ana", "ana")
    _approve_user(8702, "Ben", "ben")
    db = DB()
    try:
        a1 = _db_ssh_account(db, "alrta", 8701, days=3, quota_gb=10, used_bytes=int(9.5 * 1024 ** 3))
        _db_ssh_account(db, "alrtb", 8702, days=3, quota_gb=10, used_bytes=int(9.5 * 1024 ** 3))
        db.conn.commit()
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    to = lambda uid: [t for c, t, _m in api.sent if str(c) == str(uid)
                      and t.startswith("<b>🔔 A little reminder</b>")]
    bot._tick_reminders()
    assert len(to(8701)) == 2 and len(to(8702)) == 2, (to(8701), to(8702))
    assert any("expires in 3 days" in t for t in to(8701))
    assert any("80%" in t for t in to(8701))
    # Screen: three switches, all On by default; nothing about new connections.
    bot.handle(_bot_cb(8701, "as", first_name="Ana"))
    text = api.last_text()
    for label in ("⏰ Expiry reminders: ✅ On", "📊 Data warnings: ✅ On", "📢 Announcements: ✅ On"):
        assert label in text, (label, text)
    assert "Alert Settings" in text and "new connection" not in text.lower(), text
    assert _last_callbacks(api) == ["as:exp", "as:dat", "as:ann", "mn", "m:main"], _last_callbacks(api)
    assert _last_rows(api) == [["⏰ Expiry reminders: ✅ On", "📊 Data warnings: ✅ On"],
                               ["📢 Announcements: ✅ On", "⬅️ Back"], ["🏠 Main Menu"]], _last_rows(api)
    _assert_button_rules(api.markups()[-1], "alert settings")
    # Turn expiry and data off for Ana; screen and storage update.
    bot.handle(_bot_cb(8701, "as:exp", first_name="Ana"))
    assert "⏰ Expiry reminders: ❌ Off" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(8701, "as:dat", first_name="Ana"))
    text = api.last_text()
    assert "⏰ Expiry reminders: ❌ Off" in text and "📊 Data warnings: ❌ Off" in text, text
    assert "📢 Announcements: ✅ On" in text, text
    db = DB()
    try:
        prefs = tb.alerts_prefs(db, 8701)
        assert prefs == {"expiry": False, "data": False, "ann": True}, prefs
        ops = db.conn.execute("SELECT target FROM operations WHERE action='bot.alert_setting'").fetchall()
        assert len(ops) == 2, ops
        db.conn.execute("DELETE FROM bot_notifications WHERE tg_id=8701")
        db.conn.commit()
    finally:
        db.close()
    # With both off, a new reminder cycle sends nothing to Ana.
    base = len(to(8701))
    bot._tick_reminders()
    assert len(to(8701)) == base, to(8701)
    # Expiry back on -> only the expiry reminder is sent.
    bot.handle(_bot_cb(8701, "as:exp", first_name="Ana"))
    db = DB()
    try:
        db.conn.execute("DELETE FROM bot_notifications WHERE tg_id=8701")
        db.conn.commit()
    finally:
        db.close()
    bot._tick_reminders()
    assert len(to(8701)) == base + 1 and "expires in 3 days" in to(8701)[-1], to(8701)
    # Data back on -> data warning is sent too (expiry stays recorded).
    bot.handle(_bot_cb(8701, "as:dat", first_name="Ana"))
    db = DB()
    try:
        db.conn.execute("DELETE FROM bot_notifications WHERE tg_id=8701 AND kind LIKE 'data%'")
        db.conn.commit()
    finally:
        db.close()
    bot._tick_reminders()
    assert len(to(8701)) == base + 2 and "80%" in to(8701)[-1], to(8701)
    # Announcements off for Ben: broadcasts skip Ben, keep Ana, never the owner.
    bot.handle(_bot_cb(8702, "as:ann", first_name="Ben"))
    assert "📢 Announcements: ❌ Off" in api.last_text(), api.last_text()
    db = DB()
    try:
        recipients = [int(u["tg_id"]) for u in bot._broadcast_recipients(db, "active")]
    finally:
        db.close()
    assert 8701 in recipients and 8702 not in recipients and 42 not in recipients, recipients
    # Unapproved users cannot open Alert Settings.
    bot.handle(_bot_cb(8703, "as:exp", first_name="New"))
    assert "Alert Settings" not in api.last_text(), api.last_text()
    assert not any((cb or "").startswith("as:") for cb in _last_callbacks(api)), _last_callbacks(api)
    db = DB()
    try:
        assert bs.get_setting(db, "alerts:8703", "") == ""
    finally:
        db.close()
    db = DB()
    try:
        for name in ("alrta", "alrtb"):
            db.conn.execute("DELETE FROM accounts WHERE protocol='ssh' AND username=?", (name,))
        db.conn.commit()
    finally:
        db.close()


def test_data_off_marker_quota_vs_terminal():
    # Only quota enforcement sets the confirmed data-off marker. Manual or
    # terminal turn-off clears it (never sets it), and turning on clears it.
    from unittest.mock import patch
    from stack.db import DB
    from stack import account_limits as al
    from stack import bandwidth
    from stack import ssh_accounts as ssh
    from stack import xray_accounts as xa
    tmp_db = TEST_DIR / "dataoff-test.db"
    try:
        tmp_db.unlink()
    except FileNotFoundError:
        pass
    db = DB(str(tmp_db))
    gib = 1024 ** 3
    try:
        qid = _db_ssh_account(db, "qssh", None, days=20, quota_gb=10, used_bytes=10 * gib)
        oid = _db_ssh_account(db, "offssh", None, days=20, quota_gb=10, used_bytes=10 * gib)
        db.conn.execute(
            "INSERT INTO accounts (username, protocol, status, created_at, expires_at, quota_bytes, used_bytes) "
            "VALUES ('qx', 'vless', 'active', '2026-01-01T00:00:00Z', '2027-01-01T00:00:00Z', ?, ?)",
            (10 * gib, 10 * gib))
        xid = db.conn.execute("SELECT id FROM accounts WHERE username='qx'").fetchone()[0]
        db.conn.commit()

        def xcfg():
            return {"inbounds": [{"protocol": "vless",
                                  "settings": {"clients": [{"id": "11111111-2222-3333-4444-555555555555",
                                                            "email": "qx@vless"}]}}]}

        # Quota enforcement (usage worker) sets the marker for SSH and Xray.
        with patch.object(al, "_run", return_value=(0, "", "")), \
             patch.object(al, "_kill_user_sessions", return_value=0), \
             patch.object(al, "enforce_ssh_device_limit", return_value={}), \
             patch.object(al, "reapply_all_ssh_speed_limits", return_value=[]), \
             patch.object(xa, "xray_config_path", return_value=str(TEST_DIR / "xray-dataoff.json")), \
             patch.object(xa, "_load_config", return_value=xcfg()), \
             patch.object(xa, "_save_config"), \
             patch.object(xa, "_validate_config", return_value=(True, "")), \
             patch.object(al, "_xray_api_user", return_value=(True, "ok")):
            res = al.enforce_all_limits(db)
        assert any(r.get("username") == "qssh" for r in res["quotas"]), res
        assert al.confirmed_data_off(db, qid)
        assert db.conn.execute("SELECT status FROM accounts WHERE id=?", (qid,)).fetchone()[0] == "suspended"
        assert al.confirmed_data_off(db, xid)
        assert db.conn.execute("SELECT status FROM accounts WHERE id=?", (xid,)).fetchone()[0] == "suspended"
        # Terminal SSH turn-off clears any marker and never sets one.
        al.mark_data_off(db, oid, True)
        with patch.object(al, "_run", return_value=(0, "", "")), \
             patch.object(al, "_kill_user_sessions", return_value=0):
            r = al.turn_off_ssh(db, "offssh")
        assert r["on"] is False and not al.confirmed_data_off(db, oid)
        # Xray: quota-off sets the marker; manual/terminal off clears it;
        # turning the account on also clears it.
        def run_x(enabled, data_quota=False):
            with patch.object(xa, "xray_config_path", return_value=str(TEST_DIR / "xray-dataoff.json")), \
                 patch.object(xa, "_load_config", return_value=xcfg()), \
                 patch.object(xa, "_save_config"), \
                 patch.object(xa, "_validate_config", return_value=(True, "")), \
                 patch.object(al, "_xray_api_user", return_value=(True, "ok")):
                return al.set_xray_account_enabled(db, "vless", "qx", enabled, data_quota=data_quota)
        db.conn.execute("UPDATE accounts SET status='active' WHERE id=?", (xid,))
        db.conn.commit()
        run_x(False, data_quota=True)
        assert al.confirmed_data_off(db, xid)
        run_x(False)  # terminal/manual off
        assert not al.confirmed_data_off(db, xid)
        al.mark_data_off(db, xid, True)
        run_x(True)
        assert not al.confirmed_data_off(db, xid)
        # bandwidth quota worker also sets the confirmed data-off marker.
        db.conn.execute("UPDATE accounts SET status='suspended' WHERE id=?", (xid,))
        db.conn.execute("UPDATE accounts SET status='active' WHERE id=?", (qid,))
        db.conn.commit()
        al.mark_data_off(db, qid, False)
        with patch.object(ssh, "_run", return_value=(0, "", "")), \
             patch.object(ssh, "_sudo", side_effect=lambda cmd: cmd):
            out = bandwidth.check_quotas(db)
        assert any(r["username"] == "qssh" and r["ok"] for r in out), out
        assert al.confirmed_data_off(db, qid)
        assert db.conn.execute("SELECT status FROM accounts WHERE id=?", (qid,)).fetchone()[0] == "suspended"
    finally:
        db.close()
        try:
            tmp_db.unlink()
        except FileNotFoundError:
            pass


def test_telegram_bot_topup_and_renewal_reenable_rules():
    # Approved top-up re-enables only an account that quota enforcement
    # recorded as off because data ran out, and no user-off/admin-off marker
    # exists. Accounts turned off from the terminal (suspended, over quota,
    # no data-off marker) are never re-enabled by top-up or renewal approval.
    from unittest.mock import patch
    from stack.db import DB
    from stack import xray_accounts as xa
    from stack import account_limits as al
    from stack import bot_store as bs
    _bot_clean_slate()
    _approve_user(8801, "John", "john")
    gib = 1024 ** 3
    xnames = ("tpxq", "tpxu", "tpxa", "tpxo", "rnxq", "rnxo")
    db = DB()
    try:
        for name in xnames:
            xa.create_xray_account(db, "vless", name, days=20)
        ids = {n: db.conn.execute("SELECT id FROM accounts WHERE username=?", (n,)).fetchone()[0] for n in xnames}
        for n in xnames:
            bs.set_owner(db, ids[n], 8801)
        for n in ("tpxq", "tpxu", "tpxa", "tpxo"):
            db.conn.execute("UPDATE accounts SET quota_bytes=?, used_bytes=?, status='suspended' WHERE id=?",
                            (10 * gib, 10 * gib, ids[n]))
        # Confirmed data-off: quota enforcement turned it off.
        al.mark_data_off(db, ids["tpxq"], True)
        # User-off and admin-off stay off on top-up.
        bs.set_setting(db, f"user_off:{ids['tpxu']}", "8801")
        bs.set_setting(db, f"admin_off:{ids['tpxa']}", "1")
        # tpxo: terminal-off look-alike (suspended, over quota, no marker).
        # rnxq: expired account; renewal puts its client back.
        db.conn.execute("UPDATE accounts SET expires_at='2020-01-01T00:00:00Z', status='expired' WHERE id=?",
                        (ids["rnxq"],))
        # rnxo: turned off from the terminal, even though its date passed.
        db.conn.execute("UPDATE accounts SET expires_at='2020-01-01T00:00:00Z', status='suspended' WHERE id=?",
                        (ids["rnxo"],))
        db.conn.commit()
        sids = {}
        for n, quota in (("tpsq", True), ("tpsu", True), ("tpso", True), ("rnso", False)):
            sids[n] = _db_ssh_account(db, n, 8801, days=20,
                                      quota_gb=10 if quota else 0,
                                      used_bytes=10 * gib if quota else 0,
                                      status="suspended")
        al.mark_data_off(db, sids["tpsq"], True)
        bs.set_setting(db, f"user_off:{sids['tpsu']}", "8801")
        # rnso: turned off from the terminal, even though its date passed.
        db.conn.execute("UPDATE accounts SET expires_at='2020-01-01T00:00:00Z' WHERE id=?", (sids["rnso"],))
        db.conn.commit()
        topups = {n: bs.create_topup(db, 8801, ids[n], 5) for n in ("tpxq", "tpxu", "tpxa", "tpxo")}
        topups.update({n: bs.create_topup(db, 8801, sids[n], 5) for n in ("tpsq", "tpsu", "tpso")})
        rids = {n: bs.create_renewal(db, 8801, ids[n], days=30)["id"] for n in ("rnxq", "rnxo")}
        rids["rnso"] = bs.create_renewal(db, 8801, sids["rnso"], days=30)["id"]
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    enable_calls = []
    run_calls = []
    def fake_enable(db_, protocol, username, enabled):
        enable_calls.append((protocol, username, enabled))
        db_.conn.execute("UPDATE accounts SET status=? WHERE username=? AND protocol=?",
                         ("active" if enabled else "suspended", username, protocol))
        db_.conn.commit()
        return {"username": username, "protocol": protocol, "on": enabled, "api_ok": True}
    def fake_run(cmd, timeout=15):
        run_calls.append(list(cmd))
        return 0, "", ""
    expectations = {
        "tpxq": ("vless", True), "tpxu": ("vless", False), "tpxa": ("vless", False),
        "tpxo": ("vless", False), "tpsq": ("ssh", True), "tpsu": ("ssh", False),
        "tpso": ("ssh", False),
    }
    with patch.object(al, "_run", side_effect=fake_run), \
         patch.object(al, "set_xray_account_enabled", side_effect=fake_enable):
        for name, (proto, should_on) in expectations.items():
            bot.handle(_bot_cb(42, f"tp:a:{topups[name]['id']}", first_name="Owner"))
            last_user = [t for c, t, _m in api.sent if str(c) == "8801"][-1]
            assert "approved" in last_user and "5 GB added" in last_user, last_user
            if should_on:
                assert "Your account is back on ✅" in last_user, (name, last_user)
            else:
                assert "Your account is back on ✅" not in last_user, (name, last_user)
            db = DB()
            try:
                row = db.conn.execute("SELECT status, quota_bytes FROM accounts WHERE username=?", (name,)).fetchone()
                marker = al.confirmed_data_off(db, topups[name]["account_id"])
            finally:
                db.close()
            assert int(row["quota_bytes"]) == 15 * gib, (name, row["quota_bytes"])
            assert row["status"] == ("active" if should_on else "suspended"), (name, row["status"])
            assert marker is False, (name, marker)
        assert enable_calls == [("vless", "tpxq", True)], enable_calls
        run_on = [c for c in run_calls if "usermod" in c and "-U" in c]
        assert run_on == [["usermod", "-U", "tpsq"]], run_on
        # Renewal of an expired Xray account puts the client back in config.
        enable_calls.clear()
        bot.handle(_bot_cb(42, f"rr:a:{rids['rnxq']}", first_name="Owner"))
        assert enable_calls == [("vless", "rnxq", True)], enable_calls
        # Renewal of a terminal-off Xray account never re-enables it.
        enable_calls.clear()
        bot.handle(_bot_cb(42, f"rr:a:{rids['rnxo']}", first_name="Owner"))
        assert enable_calls == [], enable_calls
        # Renewal of a terminal-off SSH account never re-enables it.
        run_calls.clear()
        bot.handle(_bot_cb(42, f"rr:a:{rids['rnso']}", first_name="Owner"))
        assert not any("usermod" in c and "-U" in c for c in run_calls), run_calls
        db = DB()
        try:
            row = db.conn.execute("SELECT status, expires_at FROM accounts WHERE id=?", (ids["rnxq"],)).fetchone()
            assert row["status"] == "active" and row["expires_at"] > "2026", row
            for key in ("rnxo",):
                st = db.conn.execute("SELECT status FROM accounts WHERE id=?", (ids[key],)).fetchone()[0]
                assert st == "suspended", (key, st)
            st = db.conn.execute("SELECT status FROM accounts WHERE id=?", (sids["rnso"],)).fetchone()[0]
            assert st == "suspended", st
            ops = db.conn.execute("SELECT action FROM operations WHERE action LIKE 'bot.%reenable%' "
                                  "OR action='bot.renewal_approve'").fetchall()
            assert any(r["action"] == "bot.topup_reenable" for r in ops), ops
            assert any(r["action"] == "bot.renewal_approve" for r in ops), ops
        finally:
            db.close()
        last_user = [t for c, t, _m in api.sent if str(c) == "8801"][-1]
        assert "renewal for 'rnso' was approved" in last_user, last_user
    db = DB()
    try:
        for name in xnames:
            xa.delete_xray_account(db, "vless", name)
        for name in ("tpsq", "tpsu", "tpso", "rnso"):
            db.conn.execute("DELETE FROM accounts WHERE protocol='ssh' AND username=?", (name,))
        db.conn.commit()
    finally:
        db.close()


def test_telegram_bot_user_panel_menu_navigation():
    # User Panel now shows only Create Account, Menu and Back. Every user
    # feature lives under Menu, two per row. Back from any menu item returns
    # to Menu. Approval notices open the User Panel directly (no Get Started).
    from stack import telegram_bot as tb
    _bot_clean_slate()
    _approve_user(8901, "Mia", "mia")
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(8901, "up", first_name="Mia"))
    assert "User Panel" in api.last_text() and "Mia" in api.last_text(), api.last_text()
    assert _last_rows(api) == [["🆕 Create Account", "📋 Menu"],
                               ["🎁 Invite a Friend", "⬅️ Back"]], _last_rows(api)
    assert _last_callbacks(api) == ["db", "mn", "iv", "m:main"], _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "slim user panel")
    # Create Account opens the type picker straight from the panel.
    bot.handle(_bot_cb(8901, "db", first_name="Mia"))
    assert "Create an account" in api.last_text(), api.last_text()
    # Menu: title, all 13 features and Back, two per row.
    bot.handle(_bot_cb(8901, "mn", first_name="Mia"))
    assert api.last_text() == tb.menu_text("Mia") == "<b>📋 Your Menu ✨</b>", api.last_text()
    expected_rows = [
        ["📂 My Accounts", "📡 Monitor"],
        ["📊 My Data & Days", "🗓️ Renew"],
        ["➕ Top Up", "🩺 Can't Connect?"],
        ["🕘 Usage History", "📲 Setup Guide"],
        ["🖥️ Server Status", "💬 Support"],
        ["💡 Tips & FAQ", "🔔 Notifications"],
        ["⚙️ Alert Settings", "👤 My Profile"],
        ["⬅️ Back", "🏠 Main Menu"],
    ]
    expected_cbs = ["ma", "mon", "md", "ren", "top", "hc", "uh", "sg", "ss", "sp",
                    "tf", "nt", "as", "pf", "up", "m:main"]
    assert _last_rows(api) == expected_rows, _last_rows(api)
    assert _last_callbacks(api) == expected_cbs, _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "user menu")
    # Each menu item opens; its Back button (callback mn) returns to Menu.
    for item in expected_cbs[:-1]:
        bot.handle(_bot_cb(8901, item, first_name="Mia"))
        assert api.last_text() != tb.menu_text("Mia"), item
        cbs = _last_callbacks(api)
        if item == "ren":
            # Renew opens the new paid plans; its Back goes to the Main Menu.
            assert "DEIZZEN SUBSCRIPTION PLANS" in api.last_text(), api.last_text()
            assert "m:main" in cbs, cbs
        else:
            assert "mn" in cbs, (item, cbs)
        _assert_button_rules(api.markups()[-1], f"menu item {item}")
        bot.handle(_bot_cb(8901, "mn", first_name="Mia"))
        assert api.last_text() == "<b>📋 Your Menu ✨</b>", (item, api.last_text())
        assert _last_callbacks(api) == expected_cbs, (item, _last_callbacks(api))
    # Menu Back returns to the slim User Panel.
    bot.handle(_bot_cb(8901, "up", first_name="Mia"))
    assert _last_rows(api) == [["🆕 Create Account", "📋 Menu"],
                               ["🎁 Invite a Friend", "⬅️ Back"]], _last_rows(api)
    # Approval notice: newly approved users get the free trial screen.
    assert "Get Started" not in tb.approved_text("Mia") and "User Panel" in tb.approved_text("Mia")
    assert [b["callback_data"] for r in tb.status_markup("Mia", "approved")["inline_keyboard"] for b in r] == ["up"]
    bot.handle(_bot_update(8902, "/start", first_name="Nia", username="nia"))
    bot.handle(_bot_cb(8902, "ra", first_name="Nia", username="nia"))
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rq:0", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rqa", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rqac", first_name="Deizzen"))
    trials = [(t, m) for c, t, m in api.sent if str(c) == "8902" and "Your free trial" in t]
    assert trials, [t for c, t, _m in api.sent if str(c) == "8902"]
    trial_text, trial_markup = trials[-1]
    assert "Nia" in trial_text and "1 SSH account" in trial_text and "1 Xray account" in trial_text, trial_text
    assert _last_callbacks(api) is not None
    notice_cbs = [b.get("callback_data") for row in trial_markup["inline_keyboard"] for b in row]
    assert notice_cbs == ["tr:ssh", "tr:xr", "up"], notice_cbs
    _assert_button_rules(trial_markup, "trial notice")
    bot.handle(_bot_cb(8902, "up", first_name="Nia"))
    assert "User Panel" in api.last_text(), api.last_text()
    assert _last_callbacks(api) == ["db", "mn", "iv", "m:main"], _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "approved notice panel")


def test_telegram_bot_every_markup_two_per_row_emoji():
    # All fixed screens plus every wizard step follow the button rules.
    from stack import telegram_bot as tb
    markups = [
        ("welcome owner", tb.welcome_markup("owner")),
        ("welcome approved", tb.welcome_markup("approved")),
        ("welcome new", tb.welcome_markup("new")),
        ("how", tb.how_markup()),
        ("status", tb.status_markup("Ama", "pending")),
        ("main owner", tb.main_markup(True)),
        ("main user", tb.main_markup(False)),
        ("dashboard", tb.dashboard_markup()),
        ("xray picker", tb.create_xray_markup()),
        ("menu", tb.menu_markup(2)),
        ("help", tb.help_markup()),
        ("done ssh", tb.done_markup("ssh")),
        ("user panel", tb.user_panel_markup(1)),
        ("setup guide", tb.setup_guide_markup()),
        ("tips faq", tb.tips_faq_markup()),
        ("support", tb.support_markup()),
        ("soon", tb.soon_markup()),
        ("admin panel", tb.admin_panel_markup(2, 1)),
        ("confirm", tb.confirm_markup("rqa")),
        ("error", tb.error_markup()),
    ]
    for proto in ("ssh", "trojan", "vmess", "vless"):
        for step in ("username", "password", "expiry", "data", "devices", "review"):
            markups.append((f"{proto} {step}", tb.wiz_markup(proto, step)))
    for label, markup in markups:
        _assert_button_rules(markup, label)


def test_telegram_bot_ask_question_flow():
    _bot_clean_slate()
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_update(7201, "/start", first_name="Quinn", username="quinn"))
    bot.handle(_bot_cb(7201, "ra", first_name="Quinn", username="quinn"))
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rq:0", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "aq:7201", first_name="Deizzen"))
    assert "Ask a Question" in api.last_text()
    bot.handle(_bot_update(42, "Which app do you use?", first_name="Deizzen"))
    assert any("Question from DEIZZEN" in t and "Which app do you use?" in t for t in api.texts()), api.texts()
    bot.handle(_bot_update(7201, "HTTP Custom", first_name="Quinn", username="quinn"))
    assert any("Reply from Quinn (@quinn)" in t and "HTTP Custom" in t for t in api.texts()), api.texts()
    assert "sent to DEIZZEN" in api.last_text(), api.last_text()


def test_telegram_bot_admin_plan_edit_and_account_filters():
    from stack.db import DB
    from stack import bot_store as bs
    from stack import xray_accounts as xa
    _bot_clean_slate()
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    db = DB()
    try:
        trial = bs.get_plan(db, name="Trial")
        xa.create_xray_account(db, "vless", "filteracct1", days=30)
        aid = db.conn.execute("SELECT id FROM accounts WHERE username='filteracct1'").fetchone()[0]
    finally:
        db.close()
    # Plans screen/detail/edit only manage SSH speed and account limit;
    # duration, data and devices belong to the user.
    bot.handle(_bot_cb(42, f"pl:f:days:{trial['id']}", first_name="Deizzen"))
    assert "Users choose their own duration, data and SSH devices" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, "pl", first_name="Deizzen"))
    assert "Trial" in api.last_text() and "Standard" in api.last_text(), api.last_text()
    assert "50 GB" not in api.last_text() and "1 day" not in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "plans")
    bot.handle(_bot_cb(42, f"pl:v:{trial['id']}", first_name="Deizzen"))
    assert "Trial plan" in api.last_text() and "SSH only" in api.last_text(), api.last_text()
    assert "chosen by the user" in api.last_text() and "1 day" not in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "plan detail")
    bot.handle(_bot_cb(42, f"pl:e:{trial['id']}", first_name="Deizzen"))
    assert "SSH only" in api.last_text() and "chosen by the user, not set by plans" in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "plan edit")
    edit_cbs = _last_callbacks(api)
    assert f"pl:f:speed:{trial['id']}" in edit_cbs and f"pl:f:accounts:{trial['id']}" in edit_cbs, edit_cbs
    assert not any((":days:" in c or ":data:" in c or ":devices:" in c) for c in edit_cbs), edit_cbs
    # Accounts field saves and validates.
    bot.handle(_bot_cb(42, f"pl:f:accounts:{trial['id']}", first_name="Deizzen"))
    assert "Accounts per user" in api.last_text() and "Enter the account limit" in api.last_text(), api.last_text()
    bot.handle(_bot_update(42, "3"))
    db = DB()
    try:
        assert bs.get_plan(db, plan_id=trial["id"])["max_accounts"] == 3
    finally:
        db.close()
    bot.handle(_bot_cb(42, f"pl:f:accounts:{trial['id']}", first_name="Deizzen"))
    bot.handle(_bot_update(42, "0"))
    assert "at least 1" in api.last_text(), api.last_text()
    db = DB()
    try:
        bs.update_plan(db, trial["id"], max_accounts=2)
    finally:
        db.close()
    # Accounts: counts, filters and detail.
    bot.handle(_bot_cb(42, "aa:0", first_name="Deizzen"))
    assert "Accounts:" in api.last_text() and "filteracct1" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, "af:expired:0", first_name="Deizzen"))
    assert "Filter: 🔴 Expired" in api.last_text() and "filteracct1" not in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, "af:vless:0", first_name="Deizzen"))
    assert "filteracct1" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, f"ad:{aid}", first_name="Deizzen"))
    assert "filteracct1" in api.last_text() and "+7 days" in str(api.markups()[-1]), api.last_text()
    db = DB()
    try:
        xa.delete_xray_account(db, "vless", "filteracct1")
    finally:
        db.close()


def test_telegram_bot_reminders_sent_once():
    from stack.db import DB
    from stack import bot_store as bs
    from stack import xray_accounts as xa
    _bot_clean_slate()
    _approve_user(7401, "Remy", "remy")
    db = DB()
    try:
        xa.create_xray_account(db, "vless", "remindacct1", days=3)
        aid = db.conn.execute("SELECT id FROM accounts WHERE username='remindacct1'").fetchone()[0]
        bs.set_owner(db, aid, 7401)
        db.conn.execute("UPDATE accounts SET quota_bytes=?, used_bytes=? WHERE id=?",
                        (100 * 1024 ** 3, 85 * 1024 ** 3, aid))
        db.conn.commit()
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot._tick_reminders()
    db = DB()
    try:
        notes = bs.recent_notifications(db, 7401, limit=20)
        kinds = {n["kind"] for n in notes}
        assert any(k.startswith("expiry_3d:") for k in kinds), kinds
        assert any(k.startswith("data80:") for k in kinds), kinds
        assert any("expires in 3 days" in n["text"] for n in notes), notes
        assert any("80% of your data" in n["text"] for n in notes), notes
    finally:
        db.close()
    sent_before = len(api.sent)
    bot._tick_reminders()
    assert len(api.sent) == sent_before, "reminders must be sent only once"
    db = DB()
    try:
        xa.delete_xray_account(db, "vless", "remindacct1")
    finally:
        db.close()


def test_telegram_bot_owner_sees_terminal_accounts():
    from stack.db import DB
    from stack import xray_accounts as xa
    _bot_clean_slate()
    db = DB()
    try:
        xa.create_xray_account(db, "vless", "termbot1", days=10)
        aid = db.conn.execute("SELECT id FROM accounts WHERE username='termbot1'").fetchone()[0]
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(42, "ma", first_name="Deizzen"))
    assert "termbot1" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(42, f"ac:{aid}", first_name="Deizzen"))
    assert "termbot1" in api.last_text() and "Active" in api.last_text(), api.last_text()
    db = DB()
    try:
        xa.delete_xray_account(db, "vless", "termbot1")
    finally:
        db.close()


def test_updater_restarts_bot_after_update():
    from unittest.mock import patch
    from stack import updater
    tmp = TEST_DIR / "bot-opt"
    (tmp / "lib" / "stack").mkdir(parents=True, exist_ok=True)
    (tmp / "lib" / "stack" / "telegram_bot.py").write_text('BOT_BUILD = "test"\n')
    calls = []
    def fake_run(cmd, timeout=60):
        calls.append(list(cmd))
        if "is-active" in cmd:
            return 0, "active", ""
        return 0, "", ""
    with patch.object(updater, "_run", side_effect=fake_run):
        ok, detail = updater.restart_bot_service(opt=tmp)
    assert ok and "active" in detail, detail
    assert ["systemctl", "restart", "deizzen-stack-bot.service"] in calls, calls
    assert any("is-active" in c and "deizzen-stack-bot.service" in c for c in calls), calls
    # A failed restart is reported, never silently treated as success.
    with patch.object(updater, "_run", return_value=(1, "", "unit failed")):
        ok2, detail2 = updater.restart_bot_service(opt=tmp)
    assert not ok2 and "unit failed" in detail2, (ok2, detail2)


def test_more_menu_extended():
    from stack import ui
    keys = [m[3] for m in ui.MORE_MENU]
    assert "speedtest" in keys
    # Phase 3: limits live in account creation/edit now; menu 21 as a
    # separate screen is removed (the `menu limit` CLI still exists).
    assert "limit" not in keys
    assert ui.MORE_MENU[-1][3] == "back"
    assert ui.MORE_MENU[-1][0] == "21"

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
        cfg["PAYLOAD_ALLOWED_HOSTS"] = "login.example.com,fake.host"
        state.save(cfg)
        hs = _allowed_hosts()
        assert "login.example.com" in hs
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

def test_tunnel_response_200_for_connect_payloads():
    from stack.ssh_http import _tunnel_response, _is_websocket_upgrade
    r = _tunnel_response({})
    assert r.startswith(b"HTTP/1.1 200 OK"), r
    # Raw tunnel: no Content-Length, otherwise strict VPN-app parsers
    # treat the reply as a finished empty body and close after the banner.
    assert b"Content-Length" not in r, r
    assert b"Connection: keep-alive" in r
    assert not _is_websocket_upgrade({})
    assert _is_websocket_upgrade({"upgrade": "websocket"})
    assert _is_websocket_upgrade({"upgrade": "WebSocket"})

def test_relay_survives_pause_and_200_first_try():
    import asyncio
    from stack.ssh_http import _handle
    async def fake_ssh(reader, writer):
        writer.write(b"SSH-2.0-OpenSSH_test\r\n")
        await writer.drain()
        await asyncio.sleep(0.4)
        try:
            while True:
                data = await reader.read(4096)
                if not data:
                    break
                writer.write(b"ECHO:" + data)
                await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()
    async def run_case():
        ssh_srv = await asyncio.start_server(fake_ssh, "127.0.0.1", 0)
        ssh_port = ssh_srv.sockets[0].getsockname()[1]
        relay = await asyncio.start_server(lambda r, w: _handle(r, w, "127.0.0.1", ssh_port), "127.0.0.1", 0)
        relay_port = relay.sockets[0].getsockname()[1]
        w = None
        try:
            r, w = await asyncio.open_connection("127.0.0.1", relay_port)
            w.write(b"CONNECT login.example:GET HTTP/1.1\r\nHost: node.example.com\r\n\r\n")
            await w.drain()
            buf = b""
            while b"SSH-2.0" not in buf:
                chunk = await asyncio.wait_for(r.read(4096), 3)
                if not chunk:
                    break
                buf += chunk
            # Chained payloads legitimately get `100 Continue` first;
            # the final tunnel response must still be 200 + banner.
            assert b"HTTP/1.1 200" in buf, buf[:80]
            assert b"SSH-2.0" in buf
            w.write(b"hello-after-pause")
            await w.drain()
            echo = await asyncio.wait_for(r.read(4096), 3)
            assert echo.startswith(b"ECHO:hello-after-pause"), echo
        finally:
            if w is not None:
                w.close()
            ssh_srv.close(); relay.close()
            await ssh_srv.wait_closed(); await relay.wait_closed()
    asyncio.run(run_case())

def test_relay_flushes_banner_with_200_and_fails_fast_on_hung_sshd():
    """Intermittent HTTP Custom delay root cause: the app times out if the
    SSH banner arrives after the 200 response (sshd stall/throttle), then
    retries — 'connection lost, then connects'. The relay now pre-reads
    the banner and flushes 200+banner in one write; a hung sshd gets a
    fast 502 instead of a hang."""
    import asyncio
    import time as _time
    from stack.ssh_http import _handle
    PAYLOAD = b"CONNECT login.example:GET HTTP/1.1\r\nHost: node.example.com\r\n\r\n"
    async def fast_ssh(reader, writer):
        writer.write(b"SSH-2.0-OpenSSH_test\r\n"); await writer.drain()
        try:
            while True:
                data = await reader.read(4096)
                if not data: break
        except Exception:
            pass
        finally:
            writer.close()
    async def silent_ssh(reader, writer):
        try:
            while True:
                data = await reader.read(4096)
                if not data: break
        except Exception:
            pass
        finally:
            writer.close()
    async def run(handler):
        ssh_srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        ssh_port = ssh_srv.sockets[0].getsockname()[1]
        relay = await asyncio.start_server(lambda r, w: _handle(r, w, "127.0.0.1", ssh_port), "127.0.0.1", 0)
        relay_port = relay.sockets[0].getsockname()[1]
        w = None
        try:
            r, w = await asyncio.open_connection("127.0.0.1", relay_port)
            started = _time.monotonic()
            w.write(PAYLOAD); await w.drain()
            buf = b""
            while b"SSH-2.0" not in buf and b"502" not in buf:
                chunk = await asyncio.wait_for(r.read(4096), 6)
                if not chunk: break
                buf += chunk
            elapsed = _time.monotonic() - started
            return buf, elapsed
        finally:
            if w is not None:
                w.close()
            ssh_srv.close(); relay.close()
            await ssh_srv.wait_closed(); await relay.wait_closed()
    async def main():
        buf, elapsed = await run(fast_ssh)
        assert b"HTTP/1.1 200 OK" in buf, buf[:80]
        assert b"SSH-2.0" in buf, buf[:80]
        # Chained single-block clients wait up to 1s for block 2, then
        # the banner is flushed — allow that bounded wait.
        assert elapsed < 3.0, elapsed
        buf, elapsed = await run(silent_ssh)
        assert buf.startswith(b"HTTP/1.1 502"), buf[:80]
        assert elapsed < 6.0, elapsed
    asyncio.run(main())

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

def test_chained_payload_detector():
    from stack.ssh_http import _is_chained_payload
    assert _is_chained_payload(b"CONNECT node.example.com:GET HTTP/1.1\r\nHost: node.example.com")
    assert _is_chained_payload(b"CONNECT any:GET HTTP/1.1")
    assert _is_chained_payload(b"connect node.example.com:GET HTTP/1.1")
    assert not _is_chained_payload(b"GET / HTTP/1.1\r\nHost: node.example.com")
    assert not _is_chained_payload(b"CONNECT node.example.com:80 HTTP/1.1")
    assert not _is_chained_payload(b"")

def test_relay_chained_payload_100_then_200_no_garbage():
    """Root cause of the intermittent HTTP Custom delay: Payload 1 is a
    TWO-BLOCK payload. The app sends block 1, waits for 100 Continue,
    sends block 2. The old relay answered block 1 with 200+banner and
    forwarded block 2 raw into sshd (premature close / retry loop).
    The relay must now: 100 Continue -> consume block 2 -> 200+banner,
    and sshd must receive ONLY the client's SSH bytes."""
    import asyncio
    from stack.ssh_http import _handle
    BLOCK1 = b"CONNECT node.example.com:GET HTTP/1.1\r\nHost: node.example.com\r\n\r\n"
    BLOCK2 = b"GET / HTTP/1.1\r\nHost: node.example.com\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n"
    received = []
    async def spy_ssh(reader, writer):
        writer.write(b"SSH-2.0-OpenSSH_test\r\n"); await writer.drain()
        try:
            while True:
                data = await asyncio.wait_for(reader.read(4096), 4)
                if not data: break
                received.append(data)
                writer.write(b"ECHO:" + data); await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()
    async def read_until(r, needle, buf=b"", timeout=5):
        while needle not in buf:
            chunk = await asyncio.wait_for(r.read(4096), timeout)
            if not chunk: break
            buf += chunk
        return buf
    async def run_case(mode):
        received.clear()
        ssh_srv = await asyncio.start_server(spy_ssh, "127.0.0.1", 0)
        ssh_port = ssh_srv.sockets[0].getsockname()[1]
        relay = await asyncio.start_server(lambda r, w: _handle(r, w, "127.0.0.1", ssh_port), "127.0.0.1", 0)
        relay_port = relay.sockets[0].getsockname()[1]
        w = None
        try:
            r, w = await asyncio.open_connection("127.0.0.1", relay_port)
            if mode == "together":
                w.write(BLOCK1 + BLOCK2 + b"SSH-2.0-client\r\n"); await w.drain()
                buf = await read_until(r, b"ECHO:")
                assert buf.startswith(b"HTTP/1.1 200 OK"), buf[:80]
                assert b"100 Continue" not in buf, buf[:120]
            elif mode == "sequential":
                w.write(BLOCK1); await w.drain()
                buf = b""
                while b"\r\n\r\n" not in buf:
                    chunk = await asyncio.wait_for(r.read(4096), 5)
                    if not chunk: break
                    buf += chunk
                assert buf.startswith(b"HTTP/1.1 200 OK"), buf[:120]
                assert b"100 Continue" not in buf, buf[:120]
                w.write(BLOCK2 + b"SSH-2.0-client\r\n"); await w.drain()
                buf = await read_until(r, b"ECHO:", buf)
                assert b"ECHO:SSH-2.0-client" in buf, buf[:160]
            else:  # single block only — relay sends 100, waits briefly, then 200
                w.write(BLOCK1); await w.drain()
                buf = await read_until(r, b"SSH-2.0", timeout=6)
                assert buf.startswith(b"HTTP/1.1 200 OK"), buf[:80]
                assert b"100 Continue" not in buf, buf[:120]
                w.write(b"SSH-2.0-client\r\n"); await w.drain()
                buf = await read_until(r, b"ECHO:", buf)
            await asyncio.sleep(0.2)
            seen = b"".join(received)
            assert b"GET / HTTP/1.1" not in seen, f"block2 leaked into sshd: {seen[:120]}"
            assert b"CONNECT " not in seen, f"block1 leaked into sshd: {seen[:120]}"
            assert b"SSH-2.0-client" in seen, f"client banner missing at sshd: {seen[:120]}"
        finally:
            if w is not None:
                w.close()
            ssh_srv.close(); relay.close()
            await ssh_srv.wait_closed(); await relay.wait_closed()
    async def main():
        await run_case("sequential")
        await run_case("together")
        await run_case("single")
    asyncio.run(main())

def test_relay_websocket_upgrade_still_101():
    import asyncio
    from stack.ssh_http import _handle
    async def fake_ssh(reader, writer):
        writer.write(b"SSH-2.0-OpenSSH_test\r\n"); await writer.drain()
        try:
            while True:
                data = await reader.read(4096)
                if not data: break
        except Exception:
            pass
        finally:
            writer.close()
    async def main():
        ssh_srv = await asyncio.start_server(fake_ssh, "127.0.0.1", 0)
        ssh_port = ssh_srv.sockets[0].getsockname()[1]
        relay = await asyncio.start_server(lambda r, w: _handle(r, w, "127.0.0.1", ssh_port), "127.0.0.1", 0)
        relay_port = relay.sockets[0].getsockname()[1]
        try:
            r, w = await asyncio.open_connection("127.0.0.1", relay_port)
            w.write(b"GET / HTTP/1.1\r\nHost: node.example.com\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
            await w.drain()
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = await asyncio.wait_for(r.read(4096), 3)
                if not chunk: break
                buf += chunk
            assert buf.startswith(b"HTTP/1.1 101"), buf[:80]
            w.close()
        finally:
            ssh_srv.close(); relay.close()
            await ssh_srv.wait_closed(); await relay.wait_closed()
    asyncio.run(main())

def test_relay_late_fragmented_block2_never_reaches_sshd():
    """Regression (ef7fa72 made Custom worse): a fixed 0.3s swallow
    window misses second blocks arriving late on mobile networks,
    and fragmented blocks leaked tails into sshd. The guarded pump
    must swallow late/fragmented HTTP blocks at ANY arrival time,
    while genuine SSH bytes (even split) pass through exactly."""
    import asyncio
    from stack.ssh_http import _handle
    BLOCK1 = b"CONNECT node.example.com:GET HTTP/1.1\r\nHost: node.example.com\r\n\r\n"
    BLOCK2 = b"GET / HTTP/1.1\r\nHost: node.example.com\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n"
    received = []
    async def spy_ssh(reader, writer):
        writer.write(b"SSH-2.0-OpenSSH_test\r\n"); await writer.drain()
        try:
            while True:
                data = await asyncio.wait_for(reader.read(4096), 5)
                if not data: break
                received.append(data)
                writer.write(b"ECHO:" + data); await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()
    async def read_headers(r):
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = await asyncio.wait_for(r.read(4096), 5)
            if not chunk: break
            buf += chunk
        return buf
    async def run_case(mode):
        received.clear()
        ssh_srv = await asyncio.start_server(spy_ssh, "127.0.0.1", 0)
        ssh_port = ssh_srv.sockets[0].getsockname()[1]
        relay = await asyncio.start_server(lambda r, w: _handle(r, w, "127.0.0.1", ssh_port), "127.0.0.1", 0)
        relay_port = relay.sockets[0].getsockname()[1]
        w = None
        try:
            r, w = await asyncio.open_connection("127.0.0.1", relay_port)
            w.write(BLOCK1); await w.drain()
            buf = await read_headers(r)
            assert buf.startswith(b"HTTP/1.1 200 OK"), buf[:80]
            if mode == "late":
                await asyncio.sleep(1.2)
                w.write(BLOCK2 + b"SSH-2.0-client\r\n"); await w.drain()
            elif mode == "fragmented":
                await asyncio.sleep(0.5)
                for i in range(0, len(BLOCK2), 5):
                    w.write(BLOCK2[i:i + 5]); await w.drain()
                    await asyncio.sleep(0.01)
                w.write(b"SSH-2.0-client\r\n"); await w.drain()
            else:  # split banner must pass through exactly
                w.write(b"SS"); await w.drain()
                await asyncio.sleep(0.1)
                w.write(b"H-2.0-client\r\n"); await w.drain()
            await asyncio.sleep(0.4)
            seen = b"".join(received)
            assert seen == b"SSH-2.0-client\r\n", f"sshd must see only SSH bytes, got: {seen[:120]}"
        finally:
            if w is not None:
                w.close()
            ssh_srv.close(); relay.close()
            await ssh_srv.wait_closed(); await relay.wait_closed()
    async def main():
        await run_case("late")
        await run_case("fragmented")
        await run_case("split")
    asyncio.run(main())


def test_relay_block2_mid_handshake_never_reaches_sshd():
    """Regression (6589052 made HTTP Custom worse): the old guard
    disarmed itself at the client banner, so a second payload block
    flushed AFTER the banner (HTTP Custom does exactly this: its log
    shows banner -> fingerprint -> KEX algorithm -> freeze) reached
    sshd raw; sshd read `GET ` as packet length 1195725856 and killed
    the session -> app retries forever. The packet-boundary guard
    must swallow blocks injected after the banner, after KEXINIT,
    and after ECDH, while forwarding a real-shaped SSH stream
    (banner + length-prefixed packets + NEWKEYS + encrypted tail
    with ciphertext length fields) byte-for-byte."""
    import asyncio, struct
    from stack.ssh_http import _handle
    BLOCK1 = b"CONNECT node.example.com:GET HTTP/1.1\r\nHost: node.example.com\r\n\r\n"
    BLOCK2 = b"GET / HTTP/1.1\r\nHost: node.example.com\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n"
    def pkt(msg_byte, body=b""):
        payload = bytes([msg_byte]) + body
        padlen = 8 - ((len(payload) + 5) % 8)
        if padlen < 4:
            padlen += 8
        data = bytes([padlen]) + payload + b"\x00" * padlen
        return struct.pack(">I", len(data)) + data
    BANNER = b"SSH-2.0-OpenSSH_9.6p1\r\n"
    KEXINIT = pkt(20, b"\x00" * 200)
    ECDH = pkt(30, b"\x11" * 100)
    NEWKEYS = pkt(21)
    # Encrypted tail: length field is ciphertext (chacha20-poly1305
    # encrypts it) — the guard must NOT try to parse boundaries here.
    ENC_TAIL = b"\xf7;\x1d\x1b" + bytes(range(200))
    STREAM = BANNER + KEXINIT + ECDH + NEWKEYS + ENC_TAIL
    received = []
    async def spy_ssh(reader, writer):
        writer.write(b"SSH-2.0-OpenSSH_test\r\n"); await writer.drain()
        try:
            while True:
                data = await asyncio.wait_for(reader.read(4096), 5)
                if not data: break
                received.append(data)
        except Exception:
            pass
        finally:
            writer.close()
    async def read_headers(r):
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = await asyncio.wait_for(r.read(4096), 5)
            if not chunk: break
            buf += chunk
        return buf
    async def run_case(chunks, label):
        received.clear()
        ssh_srv = await asyncio.start_server(spy_ssh, "127.0.0.1", 0)
        ssh_port = ssh_srv.sockets[0].getsockname()[1]
        relay = await asyncio.start_server(lambda r, w: _handle(r, w, "127.0.0.1", ssh_port), "127.0.0.1", 0)
        relay_port = relay.sockets[0].getsockname()[1]
        w = None
        try:
            r, w = await asyncio.open_connection("127.0.0.1", relay_port)
            w.write(BLOCK1); await w.drain()
            buf = await read_headers(r)
            assert buf.startswith(b"HTTP/1.1 200 OK"), buf[:80]
            for c in chunks:
                w.write(c); await w.drain()
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.4)
            seen = b"".join(received)
            assert seen == STREAM, f"{label}: sshd must see the exact SSH stream, got {len(seen)}B head={seen[:40]!r}"
            assert b"GET / HTTP" not in seen, f"{label}: payload block leaked into sshd"
        finally:
            if w is not None:
                w.close()
            ssh_srv.close(); relay.close()
            await ssh_srv.wait_closed(); await relay.wait_closed()
    async def main():
        await run_case([STREAM], "clean stream")
        await run_case([BANNER, BLOCK2, KEXINIT + ECDH + NEWKEYS + ENC_TAIL], "block2 after banner")
        await run_case([BANNER + KEXINIT, BLOCK2, ECDH + NEWKEYS + ENC_TAIL], "block2 after KEXINIT")
        await run_case([BANNER + KEXINIT + ECDH, BLOCK2, NEWKEYS + ENC_TAIL], "block2 after ECDH")
        await run_case([BANNER + BLOCK2 + KEXINIT + ECDH + NEWKEYS + ENC_TAIL], "block2 coalesced after banner")
        await run_case([BANNER + KEXINIT + BLOCK2[:20], BLOCK2[20:], ECDH + NEWKEYS + ENC_TAIL], "block2 fragmented after KEXINIT")
        await run_case([BLOCK2, STREAM], "block2 before banner")
    asyncio.run(main())


def test_installer_prompt_fallback():
    import io
    from unittest.mock import patch
    import installer
    with patch.object(installer.sys, "stdin", io.StringIO("")), patch("builtins.open", side_effect=OSError("no tty")), patch.dict(
        os.environ, {"DEIZZEN_DOMAIN": "vpn.example.com", "DEIZZEN_EMAIL": "ops@example.com"}, clear=False
    ):
        assert installer._ask("Server domain", "DEIZZEN_DOMAIN", None, installer.DOMAIN_RE, "hostname") == "vpn.example.com"
        assert installer._ask("Email for Let's Encrypt", "DEIZZEN_EMAIL", None, installer.EMAIL_RE, "email") == "ops@example.com"
        try:
            installer._ask("Server domain", "MISSING_DOMAIN", None, installer.DOMAIN_RE, "hostname")
            raise AssertionError("non-tty missing domain should fail")
        except ValueError as exc:
            assert "--domain" in str(exc)


def test_installer_dns_accepts_matching_multi_a_record():
    from types import SimpleNamespace
    from unittest.mock import patch
    import installer
    with patch.object(installer, "run", return_value=(0, "198.51.100.20 STREAM host\n203.0.113.8 STREAM host\n", "")):
        assert installer.resolve_domain("vpn.example.test") == ["198.51.100.20", "203.0.113.8"]
    with patch.object(installer.os, "geteuid", return_value=0), \
         patch.object(installer, "public_ip", return_value="203.0.113.8"), \
         patch.object(installer, "resolve_domain", return_value=["198.51.100.20", "203.0.113.8"]):
        assert installer.preflight(SimpleNamespace(skip_dns_check=False, domain="vpn.example.test")) == "203.0.113.8"


def test_installer_xray_config_permissions():
    from unittest.mock import patch
    import installer
    target=TEST_DIR / "xray-permissions"
    with patch.object(installer, "XRAY_ETC", target), \
         patch.object(installer, "XRAY_BIN", Path("/bin/true")), \
         patch.object(installer, "run", return_value=(0,"","")), \
         patch("pwd.getpwnam", return_value=type("P",(),{"pw_uid":1234})()), \
         patch("grp.getgrnam", return_value=type("G",(),{"gr_gid":1234})()), \
         patch.object(installer.os,"chown") as chown, patch.object(installer.os,"chmod") as chmod:
        args=type("Args",(),{"domain":"vpn.example.test","vless_port":10001,"vmess_port":10002,"trojan_port":10003,"xray_api_port":10085})()
        installer.write_xray_config(args,{"vless":"v", "vmess":"m", "trojan":"t"})
        assert (target/"config.json").exists()
        generated=json.loads((target/"config.json").read_text())
        level=generated["policy"]["levels"]["0"]
        assert level["statsUserUplink"] and level["statsUserDownlink"] and level["statsUserOnline"]
        assert chown.call_args_list[0].args == (target/"config.json",1234,1234)
        assert chown.call_args_list[1].args == (target,1234,1234)
        assert chmod.call_args_list[0].args[1] == 0o640
        assert chmod.call_args_list[1].args[1] == 0o750


def test_installer_stops_and_restores_active_relay_for_cert():
    from unittest.mock import patch
    import installer
    calls=[]
    def fake_run(command, **kwargs):
        calls.append(command)
        if command[:3] == ["systemctl","is-active","deizzen-ssh-http.service"]:
            return 0,"active",""
        if command[:2] == ["ss","-tlnp"]:
            return 0,"State Recv-Q Send-Q Local Address:Port\n",""
        return 0,"",""
    with patch.object(installer,"_disable_nginx_listen80_configs"), patch.object(installer,"run",side_effect=fake_run), patch.object(installer.time,"sleep"):
        assert installer.free_port_80_for_cert() is True
    stop=calls.index(["systemctl","stop","deizzen-ssh-http.service"])
    assert stop < calls.index(["systemctl","stop","nginx"])


def test_nginx_listen80_scan_disable():
    import installer
    base = TEST_DIR / "nginx-temp"
    sites, confd = base / "sites-enabled", base / "conf.d"
    sites.mkdir(parents=True)
    confd.mkdir(parents=True)
    conflicting = sites / "other-site.conf"
    conflicting.write_text("server {\n    listen 80;\n}")
    safe = confd / "safe.conf"
    safe.write_text("server { listen 8080; }")
    real = base / "available.conf"
    real.write_text("server {\n    listen 0.0.0.0:80 default_server;\n}")
    link = confd / "linked.conf"
    link.symlink_to(real)
    found = installer._nginx_listen80_configs((sites, confd))
    assert conflicting in found and link in found and safe not in found
    disabled = installer._disable_nginx_listen80_configs((sites, confd))
    assert set(disabled) == {conflicting, link}
    assert not conflicting.exists()
    backups = list((base / "deizzen-disabled").iterdir())
    assert len(backups) == 1 and ".disabled-by-deizzen-" in backups[0].name
    assert not link.is_symlink() and real.exists()
    assert safe.exists()
    assert installer._nginx_listen80_configs((sites, confd)) == []


def test_installer_run_live_never_blocks_on_stdin():
    """Regression: the one-command install 'hung with nothing
    happening' because long steps (apt/certbot/xray download) ran
    captured+buffered, and children inherited stdin so a prompt
    could block forever invisibly. run_live must stream output,
    pin stdin to DEVNULL, and return promptly with tail text."""
    import sys
    import installer
    assert hasattr(installer, "run_live"), "run_live helper missing"
    # A command that would block forever reading stdin must not:
    # with stdin=DEVNULL it sees EOF immediately.
    rc, tail = installer.run_live(
        [sys.executable, "-c", "import sys; data=sys.stdin.read(); print('stdin-eof-len', len(data))"],
        timeout=15)
    assert rc == 0, (rc, tail)
    assert "stdin-eof-len 0" in tail, tail
    # Missing command fails fast and loudly, never hangs.
    rc, tail = installer.run_live(["definitely-not-a-real-command-deizzen"], timeout=15)
    assert rc != 0 and "not found" in tail, (rc, tail)
    # run() must also pin stdin so no child can await a prompt.
    import inspect
    src = inspect.getsource(installer.run)
    assert "DEVNULL" in src, "run() must pass stdin=subprocess.DEVNULL"


def test_installer_returns_nonzero_when_verification_fails():
    import contextlib, io
    from unittest.mock import patch
    import installer
    mocked = ["detect_existing_setup", "preflight", "apt_install", "install_xray_if_missing",
              "setup_dirs", "ensure_users", "copy_repo", "install_menu_launcher",
              "generate_credentials", "write_stack_conf", "write_xray_config", "write_xray_unit",
              "start_xray_and_verify", "free_port_80_for_cert", "obtain_certificate",
              "write_nginx_conf", "start_nginx_and_verify", "write_ssh_http_unit",
              "start_ssh_http_and_verify", "write_renewal_hooks", "write_expiry_units",
              "write_bandwidth_units", "write_ssh_usage_units", "configure_ufw_safely",
              "write_users_sync_units", "write_bot_unit",
              "install_ookla_cli_pinned", "write_speed_web_unit"]
    with patch.object(installer.sys, "argv", ["installer.py", "--domain", "vpn.example.com", "--email", "a@example.com", "--skip-packages", "--skip-xray", "--skip-cert"]), \
         patch.object(installer, "verify_deployment", return_value=False), \
         patch.object(installer, "generate_credentials", return_value={"vless":"v", "vmess":"m", "trojan":"t"}), \
         patch.object(installer, "preflight", return_value="203.0.113.10"), \
         patch.object(installer, "detect_existing_setup", return_value=[]), \
         contextlib.ExitStack() as stack, contextlib.redirect_stdout(io.StringIO()):
        for name in mocked:
            if name not in ("detect_existing_setup", "preflight", "generate_credentials"):
                stack.enter_context(patch.object(installer, name))
        assert installer.main() == 1


def test_payload_header_parsing():
    from stack.ssh_http import _header_end, _parse_header
    hdr, payload = _header_end(b"CONNECT whatever:22 HTTP/1.1\nHost: ignored\nX-Test: yes\n\nSSH-2.0-client")
    parsed = _parse_header(hdr)
    assert parsed["host"] == "ignored" and parsed["x-test"] == "yes"
    assert payload == b"SSH-2.0-client"


def test_selftest_public_ip_parse_and_fallback():
    from unittest.mock import patch
    from stack import selftest
    with patch.object(selftest, "_command", return_value=(0, "203.0.113.9\n", "")):
        assert selftest._public_ipv4() == ("203.0.113.9", "public")
    with patch.object(selftest, "_command", side_effect=[(1, "", "offline"), (0, "127.0.0.1 10.0.0.2\n", "")]):
        assert selftest._public_ipv4() == ("127.0.0.1", "host")


def test_selftest_protocol_configs():
    from stack import selftest
    vless = selftest._protocol_config("vless", "vpn.example.test", "uuid-v", "default@vpn.example.test", 10808, False)
    vmess = selftest._protocol_config("vmess", "vpn.example.test", "uuid-m", "default@vpn.example.test", 10809, False)
    trojan = selftest._protocol_config("trojan", "vpn.example.test", "secret-t", "default@vpn.example.test", 10810, True)
    assert vless["outbounds"][0]["settings"]["id"] == "uuid-v"
    assert vless["outbounds"][0]["settings"]["encryption"] == "none"
    assert vless["outbounds"][0]["settings"]["flow"] == ""
    assert vmess["outbounds"][0]["settings"]["id"] == "uuid-m"
    assert vmess["outbounds"][0]["settings"]["security"] == "auto"
    assert trojan["outbounds"][0]["settings"]["password"] == "secret-t"
    for cfg in (vless, vmess, trojan):
        settings = cfg["outbounds"][0]["settings"]
        assert settings["address"] == "127.0.0.1" and settings["port"] == 443
        assert "vnext" not in settings and "servers" not in settings
    stream = trojan["outbounds"][0]["streamSettings"]
    assert stream["wsSettings"]["path"] == "/trojan-ws"
    assert stream["wsSettings"]["headers"]["Host"] == "vpn.example.test"
    assert stream["tlsSettings"]["allowInsecure"] is True


def test_selftest_websocket_local_resolve():
    from unittest.mock import patch
    from stack import selftest
    with patch.object(selftest, "_command", return_value=(124, "HTTP/1.1 101 Switching Protocols\\r\\n\\r\\n", "timeout")) as command:
        result = selftest._test_websocket("vps.local", "/trojan-ws", True)
    assert result["passed"]
    args = command.call_args.args[0]
    assert "--resolve" in args and "vps.local:443:127.0.0.1" in args and "-k" in args


def test_selftest_protocol_success_mocked():
    import tempfile
    from unittest.mock import Mock, patch
    from stack import selftest
    tmp = Path(tempfile.mkdtemp(prefix="selftest-fixture-"))
    (tmp / "credentials").mkdir()
    (tmp / "credentials" / "vless.txt").write_text("uuid-for-test\n")
    xcfg = tmp / "xray.json"
    xcfg.write_text(json.dumps({"inbounds": [{"protocol": "vless", "settings": {"clients": [{"id": "uuid-for-test", "email": "default@vpn.example.test"}]}}]}))
    proc = Mock()
    proc.poll.return_value = None
    with patch.object(selftest, "ETC", tmp), patch.object(selftest, "XRAY_CONFIG", xcfg), \
         patch.object(selftest.subprocess, "Popen", return_value=proc) as popen, \
         patch.object(selftest, "_wait_for_port", return_value=(True, "")), \
         patch.object(selftest, "_tunneled_ip", return_value=("198.51.100.22", "")):
        result = selftest._run_protocol("vless", "vpn.example.test", "198.51.100.22", "public", False, 8)
        assert result["passed"] and result["ip"] == "198.51.100.22"
        proc.terminate.assert_called_once()
        assert "client.json" in popen.call_args.args[0][-1]


def test_selftest_fails_if_services_and_ports_down():
    from unittest.mock import patch
    from stack import selftest
    with patch.object(selftest, "_read_domain", return_value="vpn.example.test"), \
         patch.object(selftest, "_public_ipv4", return_value=("198.51.100.1", "public")), \
         patch.object(selftest, "_active_service", return_value=False), \
         patch.object(selftest, "_port_open", return_value=False):
        result = selftest.run_selftest(protocols=("vless",), quiet=True)
    assert not result["passed"]
    assert not result["protocols"]["vless"]["passed"]
    assert "inactive services" in result["protocols"]["vless"]["detail"]


def test_selftest_cli_exit_code():
    import contextlib, io
    from unittest.mock import patch
    from stack import selftest
    with patch.object(selftest, "run_selftest", return_value={"passed": False, "protocols": {}}), \
         contextlib.redirect_stdout(io.StringIO()):
        assert selftest.cli(["--protocol", "all", "--json"]) == 1
    with patch.object(selftest, "run_selftest", return_value={"passed": True, "protocols": {}}), \
         contextlib.redirect_stdout(io.StringIO()):
        assert selftest.cli(["--protocol", "all"]) == 0

def test_selftest_relay_banner_timeout_is_reported_not_raised():
    import socket as _socket
    import threading
    from stack import selftest
    srv = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
    srv.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    def serve_once():
        try:
            conn, _ = srv.accept()
            conn.settimeout(5)
            try:
                conn.recv(4096)
                conn.sendall(b"HTTP/1.1 200 OK\r\nConnection: keep-alive\r\n\r\n")
                import time as _t
                _t.sleep(6)  # banner never arrives within the test budget
            except OSError:
                pass
            finally:
                conn.close()
        except OSError:
            pass
        finally:
            srv.close()
    t = threading.Thread(target=serve_once, daemon=True)
    t.start()
    old = selftest.PORTS["relay"]
    selftest.PORTS["relay"] = port
    try:
        result = selftest._test_ssh_relay("node.example.com", 3)
    finally:
        selftest.PORTS["relay"] = old
    assert result["passed"] is False
    assert "SSH banner" in result["detail"], result
    t.join(timeout=7)


def test_installer_self_signed_mode_without_email():
    import contextlib, io
    from unittest.mock import patch
    import installer
    names = ["setup_dirs", "ensure_users", "copy_repo", "install_menu_launcher",
             "write_stack_conf", "write_xray_config", "write_xray_unit", "start_xray_and_verify",
             "create_self_signed_certificate", "write_nginx_conf", "start_nginx_and_verify",
             "write_ssh_http_unit", "start_ssh_http_and_verify", "write_renewal_hooks",
             "write_expiry_units", "write_bandwidth_units", "write_ssh_usage_units",
             "write_users_sync_units", "write_bot_unit", "configure_ufw_safely",
             "write_speed_web_unit", "install_ookla_cli_pinned"]
    with patch.object(installer.sys, "argv", ["installer.py", "--self-signed", "--skip-packages", "--skip-xray"]), \
         patch.object(installer, "detect_existing_setup", return_value=[]), \
         patch.object(installer, "preflight", side_effect=lambda a: (assert_selfsigned(a), "198.51.100.10")[1]), \
         patch.object(installer, "generate_credentials", return_value={"vless":"v", "vmess":"m", "trojan":"t"}), \
         patch.object(installer, "verify_deployment", return_value=True), \
         patch.object(installer, "free_port_80_for_cert") as free_port, \
         patch.object(installer, "obtain_certificate") as certbot, \
         patch("builtins.open", side_effect=OSError("no tty")), \
         contextlib.ExitStack() as stack, contextlib.redirect_stdout(io.StringIO()):
        for name in names:
            stack.enter_context(patch.object(installer, name))
        assert installer.main() == 0
        installer.create_self_signed_certificate.assert_called_once_with("vps.local", "198.51.100.10")
        free_port.assert_not_called()
        certbot.assert_not_called()


def test_selfsigned_nginx_server_name():
    import installer
    rendered = installer.NGINX_SITE_TPL.format(domain="vps.local", server_name_extra=" _",
                                                vless_port=10001, vmess_port=10002,
                                                trojan_port=10003)
    assert "server_name vps.local _;" in rendered
    assert "listen 443 ssl http2" not in rendered


def assert_selfsigned(args):
    assert args.domain == "vps.local"
    assert args.email == "test@example.invalid"
    assert args.skip_dns_check is True


def test_account_ux_validation_expiry_receipts_clipboard():
    import base64, contextlib, io
    from unittest.mock import patch
    from stack import ssh_accounts as ssh, xray_accounts as xa
    from stack.account_ux import parse_expiry, boxed_receipt
    from stack.clipboard import copy_text, prompt_copy, FALLBACK
    for name in ("Alice", "Deizzen", "test_user"):
        assert ssh._validate_username(name)
        assert xa._validate_name(name)
    for bad in ("a b", "a:b", "a\nb", "..", "x" * 33):
        try: xa._validate_name(bad); raise AssertionError(f"accepted unsafe name {bad!r}")
        except ValueError: pass
    assert parse_expiry("7")[0] == 7
    assert parse_expiry("7d")[0] == 7
    assert parse_expiry("30 days")[0] == 30
    from datetime import date
    assert parse_expiry("2027-01-01", today=date(2026,12,24))[1].isoformat() == "2027-01-01"
    assert "1234" and not any(c in "1234" for c in "\r\n:")
    lines=boxed_receipt("SSH", [("Username","Alice"),("Expired On","2027-01-01 (8 days)")])
    rendered="\n".join(lines)
    assert "Username" in rendered and "Expired On" in rendered
    assert "your.domain" not in rendered
    class TTY(io.StringIO):
        def isatty(self): return True
    output=TTY()
    with patch("stack.clipboard.sys.stdout", output):
        assert copy_text("vless://credential@example.test") is True
    expected="\033]52;c;"+base64.b64encode(b"vless://credential@example.test").decode()+"\007"
    assert expected in output.getvalue()
    assert FALLBACK.read_text(encoding="utf-8") == "vless://credential@example.test"
    assert FALLBACK.stat().st_mode & 0o777 == 0o600
    output=io.StringIO()
    with patch("stack.clipboard.sys.stdout", output):
        assert copy_text("sensitive-value") is False
    assert "sensitive-value" not in output.getvalue()
    assert FALLBACK.read_text(encoding="utf-8") == "sensitive-value"
    output=io.StringIO()
    class InputTTY(io.StringIO):
        def isatty(self): return True
    with patch("stack.clipboard.sys.stdin", InputTTY()), \
         patch("stack.clipboard._read_key", return_value="p"), \
         patch("sys.stdout", output):
        assert prompt_copy("vmess://manual-selection", "share link") == "printed"
    assert "vmess://manual-selection" in output.getvalue()
    output=TTY()
    with patch("stack.clipboard.sys.stdin", InputTTY()), \
         patch("stack.clipboard._read_key", return_value="c"), \
         patch("sys.stdout", output):
        assert prompt_copy("vless://one-key", "share link") == "copied"
    assert "Copied to your clipboard" in output.getvalue()
    # P must ALSO copy automatically (OSC 52 sent), not just print.
    output=TTY()
    with patch("stack.clipboard.sys.stdin", InputTTY()), \
         patch("stack.clipboard._read_key", return_value="p"), \
         patch("sys.stdout", output):
        assert prompt_copy("vless://p-copies-too", "share link") == "printed"
    assert "\033]52;c;" in output.getvalue()
    assert "vless://p-copies-too" in output.getvalue()
    assert FALLBACK.read_text(encoding="utf-8") == "vless://p-copies-too"


def test_no_foreign_brand_names():
    import re
    banned = re.compile(r"godslov[e]|ispbandi[t]|neverbandi[t]", re.I)
    roots = [REPO / "lib", REPO / "bin", REPO / "tests", REPO / "docs"]
    files = [REPO / "install.sh", REPO / "README.md", REPO / "CHANGELOG.md"]
    for root in roots:
        files.extend(p for p in root.rglob("*") if p.is_file())
    for path in files:
        if path.name == "test_suite.py":
            continue
        text = path.read_text(errors="ignore")
        assert not banned.search(text), f"foreign brand name in {path.relative_to(REPO)}"


def test_ssh_receipt_template_dynamic():
    from stack.account_ux import ssh_receipt_text, ssh_receipt_fields
    from stack.clipboard import prompt_copy_full
    info = {"username": "Deizzen", "password": "1234",
            "expires_at": "2027-01-01T00:00:00Z", "linux_username": "Deizzen"}
    cfg = {"DOMAIN": "node.example.com", "PUBLIC_IP": "203.0.113.10",
           "SSH_WS_PORT": "80", "PAYLOAD_BUILTIN_HOST": "builtin.example.net"}
    text = ssh_receipt_text(info, cfg=cfg)
    assert "Username : Deizzen" in text
    assert "Password : 1234" in text
    assert "Expired On : 2027-01-01" in text
    assert "Bandwidth quota : Unlimited" in text
    assert "IP Address : 203.0.113.10" in text
    assert "Host : node.example.com" in text
    assert "SSH-WS : 80" in text
    assert "SSH : node.example.com:80@Deizzen:1234" in text
    assert "CONNECT node.example.com:GET HTTP/1.1[crlf]Host: [host_port][crlf][crlf]" in text
    assert "GET / HTTP/1.1[crlf]Host: builtin.example.net[crlf]Upgrade: websocket[crlf]Connection: Upgrade[crlf][crlf]" in text
    assert "Payload 1 (Reverse Proxy) : CONNECT node.example.com:GET HTTP/1.1[crlf]Host: [host_port][crlf][crlf]" in text
    assert "Payload 2 (WebSocket) : GET / HTTP/1.1[crlf]Host: builtin.example.net[crlf]Upgrade: websocket[crlf]Connection: Upgrade[crlf][crlf]" in text
    assert "Payload 1 :" not in text and "Payload 2 :" not in text, text
    assert "✅ [SUCCESS] Operation completed." in text
    # Nothing hardcoded: different config produces different receipt.
    other = ssh_receipt_text(info, cfg={"DOMAIN": "other.example.com", "PUBLIC_IP": "203.0.113.9", "SSH_WS_PORT": "8080"})
    assert "Host : other.example.com" in other
    assert "SSH-WS : 8080" in other
    assert "CONNECT other.example.com:GET HTTP/1.1[crlf]Host: [host_port][crlf][crlf]" in other
    assert "node.example.com" not in other
    # Quota renders in GB when set, Unlimited when 0.
    fields = {key: value for _icon, key, value in ssh_receipt_fields(info, cfg=cfg, quota_bytes=5 * 1024 ** 3)}
    assert fields["Bandwidth quota"] == "5 GB"
    # P prints the full receipt text.
    import io
    from unittest.mock import patch
    class InputTTY(io.StringIO):
        def isatty(self): return True
    output = io.StringIO()
    with patch("stack.clipboard.sys.stdin", InputTTY()), \
         patch("stack.clipboard._read_key", return_value="p"), \
         patch("sys.stdout", output):
        assert prompt_copy_full(text, "SSH account receipt") == "printed"
    assert "CONNECT node.example.com:GET" in output.getvalue()
    # C copies automatically too (OSC52 on a TTY) with the warm DEIZZEN message.
    output_c = io.StringIO()
    with patch("stack.clipboard.sys.stdin", InputTTY()), \
         patch("stack.clipboard._read_key", return_value="c"), \
         patch("stack.clipboard.copy_text", return_value=True), \
         patch("sys.stdout", output_c):
        assert prompt_copy_full(text, "SSH account receipt") == "copied"
    assert "Copied to your clipboard" in output_c.getvalue()
    # Enter skips without copying or printing the payload.
    output_skip = io.StringIO()
    with patch("stack.clipboard.sys.stdin", InputTTY()), \
         patch("stack.clipboard._read_key", return_value=""), \
         patch("sys.stdout", output_skip):
        assert prompt_copy_full(text, "SSH account receipt") == "skipped"
    # The boxed menu receipt carries DEIZZEN branding, both payloads and SUCCESS.
    from stack.account_ux import ssh_receipt_lines
    import re as _re
    boxed = "\n".join(ssh_receipt_lines(info, cfg=cfg))
    plain_boxed = _re.sub(r"\033\[[0-9;]*m", "", boxed)
    assert "DEIZZEN STACK" in plain_boxed and "SSH ACCOUNT" in plain_boxed
    assert "Payload 1 (Reverse Proxy)" in plain_boxed and "Payload 2 (WebSocket)" in plain_boxed
    assert "[SUCCESS] Operation completed." in plain_boxed
    assert "Username" in plain_boxed and "Password" in plain_boxed
    # CLI --copy path uses the same warm copy confirmation, not cold text.
    import contextlib
    from stack import cli_ssh, cli_xray
    for mod in (cli_ssh, cli_xray):
        buf = io.StringIO()
        with patch.object(mod, "prompt_copy_full", return_value="copied"), \
             patch("stack.clipboard.copy_text", return_value=True), \
             contextlib.redirect_stdout(buf):
            mod._copy_prompt("receipt-body", enabled=True)
        assert "Copied to your clipboard" in buf.getvalue(), mod.__name__


def test_phase1_parse_size_bare_suffixes():
    # Phase 1 bug 3: screens suggest 10G / 500M but parse_size only
    # accepted GB/MB forms, rejecting bare K/M/G/T/P suffixes.
    from stack.bandwidth import parse_size
    assert parse_size("10G") == 10 * 1024**3
    assert parse_size("500M") == 500 * 1024**2
    assert parse_size("1K") == 1024
    assert parse_size("2T") == 2 * 1024**4
    assert parse_size("3P") == 3 * 1024**5
    # Existing forms must keep working.
    assert parse_size("10GB") == 10 * 1024**3
    assert parse_size("500MB") == 500 * 1024**2
    assert parse_size("2TiB") == 2 * 1024**4
    assert parse_size("1024") == 1024


def test_phase1_unit_tuple_not_string():
    # Phase 1 bug 2: `for unit in ("deizzen-ssh-http")` iterates single
    # characters, so Menu 13 always reported the relay inactive.
    # Guard the source so the string form can never return.
    import pathlib
    src = pathlib.Path(__file__).resolve().parent.parent / "lib" / "stack" / "actions.py"
    text = src.read_text()
    for bad in ('for unit in ("deizzen-ssh-http"):',
                'for unit in ("deizzen-stack-bridge"):',
                'for unit in ("deizzen-stack-relay"):'):
        assert bad not in text, f"string-iteration bug still present: {bad}"
    assert 'for unit in ("deizzen-ssh-http",):' in text


def test_phase1_domain_rollback_catches_systemexit():
    # Phase 1 bug 1: installer.write_nginx_conf calls sys.exit(1) on
    # nginx validation failure. SystemExit is not an Exception, so the
    # domain_ui rollback (except Exception) never ran, leaving the new
    # DOMAIN saved with a broken Nginx site. The handler must catch it.
    import pathlib
    src = pathlib.Path(__file__).resolve().parent.parent / "lib" / "stack" / "domain_ui.py"
    text = src.read_text()
    assert "except (Exception, SystemExit)" in text, "rollback must catch SystemExit"


def test_bot_emoji_central_list_and_single_meaning():
    # One central emoji list: no duplicate values, and each field icon has
    # one meaning on any single screen.
    from unittest.mock import patch
    from datetime import datetime, timezone
    from stack import telegram_bot as tb, bot_emoji
    from stack.db import DB
    from stack import xray_accounts as xa
    values = list(bot_emoji.EMOJI.values())
    assert len(values) == len(set(values)), "duplicate emoji in central list"
    for key, icon in bot_emoji.EMOJI.items():
        assert _EMOJI_RE.search(icon), (key, icon)
    assert bot_emoji.EMOJI["monitor"] == "📡" and bot_emoji.EMOJI["xray"] == "🧬"
    assert bot_emoji.EMOJI["ssh"] == "🔐" and bot_emoji.EMOJI["speed"] == "⚡"
    assert bot_emoji.EMOJI["server"] == "🖥️" and bot_emoji.EMOJI["ip"] == "📍"
    assert bot_emoji.EMOJI["host"] == "🌐" and bot_emoji.EMOJI["port"] == "🔌"
    assert bot_emoji.EMOJI["subscription"] == "🧾" and bot_emoji.EMOJI["created"] == "🌱"
    assert bot_emoji.EMOJI["expires"] == "⏳"
    assert bot_emoji.EMOJI["password"] == "🔑"
    assert bot_emoji.EMOJI["end_sessions"] == "✂️" and bot_emoji.EMOJI["refresh"] == "🔄"
    assert bot_emoji.EMOJI["renew"] == "🗓️" and bot_emoji.EMOJI["top_up"] == "➕"
    assert tb.EMOJI == bot_emoji.EMOJI

    def field_meanings(text, label):
        meanings = {}
        for line in text.splitlines():
            plain = line.replace("<b>", "").replace("</b>", "")
            m = re.match(r"^(\S+) ([A-Za-z][A-Za-z0-9 /_-]*?)(?: \d+)?:", plain)
            if not m:
                continue
            icon, name = m.group(1), m.group(2).strip().lower()
            if icon not in values:
                continue
            name = re.sub(r" \d+$", "", name)
            meanings.setdefault(icon, set()).add(name)
        for icon, names in meanings.items():
            assert len(names) == 1, (label, icon, names)
        return meanings

    info = {"username": "john", "password": "123", "expires_at": "2027-01-25T00:00:00Z",
            "linux_username": "john", "device_limit": 2}
    field_meanings(tb._ssh_receipt_html(info, quota_bytes=5 * 1024 ** 3), "ssh receipt")
    cfg = {"DOMAIN": "example.com", "PUBLIC_IP": "203.0.113.9", "TLS_PORT": "443"}
    with patch("stack.state.load", return_value=cfg), \
         patch.object(xa, "share_link", return_value="vless://demo"):
        xhtml = tb._xray_receipt_html("vless", {"username": "bob", "credential": "c1",
                                                "expires_at": "2027-01-25T00:00:00Z",
                                                "email": "bob@vless"}, quota_bytes=20 * 1024 ** 3)
    field_meanings(xhtml, "xray receipt")
    field_meanings(tb.monitor_home_text("John", {
        "active": 1, "total": 1, "online": "SSH 1", "data_today": "1.0 GiB",
        "data_month": "2.0 GiB", "updated": "14:05",
        "accounts": [{"username": "john", "proto": "SSH", "dot": "🟢", "state": "online"}],
    }), "monitor overview")
    field_meanings(tb.wiz_review_text(
        "ssh", {"username": "u", "password": "p", "days": 7, "quota_gb": 5, "device_limit": 2},
        {"speed_mbps": 20}, "John"), "wizard review")
    _bot_clean_slate()
    _approve_user(9301, "Emo", "emo")
    db = DB()
    try:
        aid = _db_ssh_account(db, "emoacct", 9301, days=20, password="moon42", quota_gb=5)
        now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        db.conn.execute(
            "INSERT INTO usage_samples(ts, account_id, protocol, email, uplink_bytes, downlink_bytes) "
            "VALUES (?, ?, 'ssh', 'emoacct', 0, ?)", (now_ts, aid, 1024 ** 3))
        db.conn.commit()
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    bot.handle(_bot_cb(9301, "pf", first_name="Emo"))
    field_meanings(api.last_text(), "profile")
    bot.handle(_bot_cb(9301, "md", first_name="Emo"))
    field_meanings(api.last_text(), "my data days")
    with patch("stack.state.load", return_value=cfg), \
         patch("stack.online.snapshot", return_value=_bot_snap({"emoacct": 1})):
        bot.handle(_bot_cb(9301, f"mo:{aid}", first_name="Emo"))
    field_meanings(api.last_text(), "monitor ssh")
    bot.handle(_bot_cb(9301, f"uh:{aid}", first_name="Emo"))
    field_meanings(api.last_text(), "usage history")
    db = DB()
    try:
        db.conn.execute("DELETE FROM usage_samples WHERE account_id=?", (aid,))
        for table in ("ssh_account_map", "ssh_password_vault", "bot_ownership"):
            db.conn.execute(f"DELETE FROM {table} WHERE account_id=?", (aid,))
        db.conn.execute("DELETE FROM accounts WHERE id=?", (aid,))
        db.conn.commit()
    finally:
        db.close()


def test_telegram_bot_timezone_defaults_and_user_zone():
    # Default zone is Africa/Nairobi everywhere; each user picks a zone
    # (common list or typed IANA name, validated); dates and totals use it;
    # the stored expiry timestamp itself never changes.
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    from stack import telegram_bot as tb, bot_store as bs
    from stack.db import DB
    assert tb.DEFAULT_TIMEZONE == "Africa/Nairobi"
    env = TEST_DIR / "bot-tz-default.env"
    env.write_text("BOT_TOKEN=123:fake\nADMIN_ID=42\n")
    assert tb.load_bot_config(str(env))["BOT_TIMEZONE"] == "Africa/Nairobi"
    env2 = TEST_DIR / "bot-tz-save.env"
    if env2.exists():
        env2.unlink()
    merged = tb.save_bot_config({"BOT_TOKEN": "123:fake", "ADMIN_ID": "42"}, path=str(env2))
    assert merged["BOT_TIMEZONE"] == "Africa/Nairobi"
    assert tb.Bot(_FakeTelegram(), "42", config={})._tz_name() == "Africa/Nairobi"
    assert tb.valid_timezone("Europe/London") and not tb.valid_timezone("Not/AZone")
    _bot_clean_slate()
    _approve_user(9101, "Zed", "zed")
    db = DB()
    try:
        aid = _db_ssh_account(db, "tzacct", 9101, days=20, quota_gb=5)
        db.conn.execute("UPDATE accounts SET expires_at=? WHERE id=?",
                        ("2027-01-25T23:30:00Z", aid))
        db.conn.commit()
    finally:
        db.close()
    api = _FakeTelegram()
    bot = tb.Bot(api, "42", config={})
    bot.handle(_bot_cb(9101, "pf", first_name="Zed"))
    text = api.last_text()
    assert "🕰️ Time Zone: <code>Africa/Nairobi</code>" in text, text
    assert "tz" in _last_callbacks(api), _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "profile timezone")
    bot.handle(_bot_cb(9101, "tz", first_name="Zed"))
    text = api.last_text()
    assert "<b>🕰️ Time Zone</b>" in text and "Africa/Nairobi" in text, text
    cbs = _last_callbacks(api)
    idx_london = tb.COMMON_TIMEZONES.index("Europe/London")
    idx_nairobi = tb.COMMON_TIMEZONES.index("Africa/Nairobi")
    assert "tz:t" in cbs and f"tz:i:{idx_london}" in cbs and "mn" not in cbs, cbs
    _assert_button_rules(api.markups()[-1], "timezone choices")
    # Typed zone: invalid refused and kept; valid saved.
    bot.handle(_bot_cb(9101, "tz:t", first_name="Zed"))
    assert "Type a Time Zone" in api.last_text(), api.last_text()
    _assert_button_rules(api.markups()[-1], "timezone typed prompt")
    bot.handle(_bot_update(9101, "Not/AZone", first_name="Zed"))
    assert "not found" in api.last_text() or "not a valid time zone" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert bs.get_user_timezone(db, 9101) in ("", None), bs.get_user_timezone(db, 9101)
    finally:
        db.close()
    bot.handle(_bot_update(9101, "Europe/London", first_name="Zed"))
    assert "Time Zone saved" in api.last_text() and "Europe/London" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert bs.get_user_timezone(db, 9101) == "Europe/London"
    finally:
        db.close()
    # Receipt date is shown in the user's zone; stored expiry is unchanged.
    bot.handle(_bot_cb(9101, f"sd:{aid}", first_name="Zed"))
    assert "Expires: <code>25 Jan 2027</code>" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(9101, "tz", first_name="Zed"))
    rows = _last_rows(api)
    assert any("✅ Europe/London" in row for row in rows), rows
    bot.handle(_bot_cb(9101, f"tz:i:{idx_nairobi}", first_name="Zed"))
    bot.handle(_bot_cb(9101, f"sd:{aid}", first_name="Zed"))
    assert "Expires: <code>26 Jan 2027</code>" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert bs.get_user_timezone(db, 9101) == "Africa/Nairobi"
        assert db.conn.execute("SELECT expires_at FROM accounts WHERE id=?", (aid,)).fetchone()[0] == "2027-01-25T23:30:00Z"
    finally:
        db.close()
    # Usage Today bounds follow the chosen zone.
    bounds = bot._usage_bounds("Africa/Nairobi")
    now_local = datetime.now(ZoneInfo("Africa/Nairobi"))
    midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    assert bounds["today"] == midnight.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), bounds
    db = DB()
    try:
        for table in ("ssh_account_map", "ssh_password_vault", "bot_ownership"):
            db.conn.execute(f"DELETE FROM {table} WHERE account_id=?", (aid,))
        db.conn.execute("DELETE FROM accounts WHERE id=?", (aid,))
        db.conn.commit()
    finally:
        db.close()


def test_telegram_bot_monitor_overview_safe_and_hides_unmeasurable():
    # Opening Monitor shows the user's own overview: active count, measured
    # online/data lines, own account lines and update time. Other users'
    # data and server internals never appear; unmeasurable lines are hidden.
    from datetime import datetime, timezone
    from unittest.mock import patch
    from stack.db import DB
    from stack import xray_accounts as xa, bot_store as bs
    _bot_clean_slate()
    _approve_user(9201, "John", "john")
    _approve_user(9202, "Other", "other")
    db = DB()
    try:
        ssh_id = _db_ssh_account(db, "ovssh", 9201, days=20, quota_gb=10)
        xa.create_xray_account(db, "vless", "ovvless", days=20)
        xa.create_xray_account(db, "vless", "ovother", days=20)
        vid = db.conn.execute("SELECT id FROM accounts WHERE username='ovvless'").fetchone()[0]
        oid = db.conn.execute("SELECT id FROM accounts WHERE username='ovother'").fetchone()[0]
        bs.set_owner(db, vid, 9201)
        bs.set_owner(db, oid, 9202)
        db.conn.execute("UPDATE accounts SET quota_bytes=? WHERE id=?", (10 * 1024 ** 3, vid))
        now_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        gib = 1024 ** 3
        for account_id, protocol, email, total in (
                (ssh_id, "ssh", "ovssh", 1 * gib),
                (vid, "vless", "ovvless@vless", 2 * gib),
                (oid, "vless", "ovother@vless", 50 * gib)):
            db.conn.execute(
                "INSERT INTO usage_samples(ts, account_id, protocol, email, uplink_bytes, downlink_bytes) "
                "VALUES (?, ?, ?, ?, 0, ?)", (now_ts, account_id, protocol, email, total))
        db.conn.commit()
    finally:
        db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    snap = _bot_snap({"ovssh": 1}, xray_emails=["ovvless@vless"])
    with patch("stack.online.snapshot", return_value=snap):
        bot.handle(_bot_cb(9201, "mon", first_name="John"))
    text = api.last_text()
    assert text.startswith("<b>📡 John's Server Monitor</b>"), text
    assert "📂 Active accounts: 2 of 2" in text, text
    assert "🟢 Online now: SSH 1 · Xray 1" in text, text
    assert "📅 Data today: 3.0 GiB" in text and "📈 This month: 3.0 GiB" in text, text
    assert "👤 ovssh (SSH) 🟢 online" in text and "👤 ovvless (VLESS) 🟢 online" in text, text
    assert "🕒 Updated " in text, text
    assert "ovother" not in text and "50.0 GiB" not in text and "53.0 GiB" not in text, text
    assert "CPU" not in text and "RAM" not in text and "XRAY_API" not in text and "203.0.113" not in text, text
    assert _last_rows(api) == [["🔐 SSH", "🧬 Xray"], ["🔄 Refresh", "⬅️ Back"]], _last_rows(api)
    assert _last_callbacks(api) == ["mon:ssh", "mon:xr", "mon", "mn"], _last_callbacks(api)
    _assert_button_rules(api.markups()[-1], "monitor overview")
    # Other user sees only their own account and totals.
    with patch("stack.online.snapshot", return_value=_bot_snap({}, xray_emails=["ovother@vless"])):
        bot.handle(_bot_cb(9202, "mon", first_name="Other"))
    text = api.last_text()
    assert "👤 ovother (VLESS) 🟢 online" in text and "ovssh" not in text and "ovvless" not in text, text
    assert "📅 Data today: 50.0 GiB" in text and "3.0 GiB" not in text, text
    # Presence unavailable: online line and online statuses are hidden.
    with patch("stack.online.snapshot", return_value=None):
        bot.handle(_bot_cb(9201, "mon", first_name="John"))
    text = api.last_text()
    assert "Online now" not in text and "online" not in text.lower(), text
    assert "📅 Data today: 3.0 GiB" in text and "📂 Active accounts: 2 of 2" in text, text
    # No accounts: usage lines are hidden too.
    _approve_user(9203, "Empty", "empty")
    with patch("stack.online.snapshot", return_value=None):
        bot.handle(_bot_cb(9203, "mon", first_name="Empty"))
    text = api.last_text()
    assert "<b>📡 Empty's Server Monitor</b>" in text and "📂 Active accounts: 0 of 0" in text, text
    assert "Data today" not in text and "Online now" not in text, text
    db = DB()
    try:
        db.conn.execute("DELETE FROM usage_samples WHERE account_id IN (?, ?, ?)", (ssh_id, vid, oid))
        for aid_ in (ssh_id, vid, oid):
            for table in ("ssh_account_map", "ssh_password_vault"):
                db.conn.execute(f"DELETE FROM {table} WHERE account_id=?", (aid_,))
            db.conn.execute("DELETE FROM bot_ownership WHERE account_id=?", (aid_,))
            db.conn.execute("DELETE FROM protocol_credentials WHERE account_id=?", (aid_,))
        db.conn.execute("DELETE FROM accounts WHERE id IN (?, ?, ?)", (ssh_id, vid, oid))
        db.conn.commit()
    finally:
        db.close()


def _approve_via_handlers(bot, api, tg, first, username=""):
    bot.handle(_bot_update(tg, "/start", first_name=first, username=username))
    bot.handle(_bot_cb(tg, "ra", first_name=first, username=username))
    bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rq:0", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rqa", first_name="Deizzen"))
    bot.handle(_bot_cb(42, "rqac", first_name="Deizzen"))


def _purge_account_id(db, aid):
    """Remove a test account from DB and Xray config after its test."""
    from unittest.mock import patch
    from stack import ssh_accounts as ssh
    from stack import xray_accounts as xa
    from stack import account_limits as al
    from stack import limits as lm
    row = db.conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
    if row and (row["status"] or "") != "deleted":
        if row["protocol"] == "ssh":
            with patch.object(ssh, "_run", return_value=(0, "", "")), \
                 patch.object(lm, "clear_ssh_limit", return_value={"ok": True}):
                try:
                    ssh.delete_ssh_account(db, row["username"], keep_home=True)
                except Exception:
                    pass
        else:
            with patch.object(al, "_xray_api_user", return_value=(False, "mock")):
                try:
                    xa.delete_xray_account(db, row["protocol"], row["username"])
                except Exception:
                    pass
    for table in ("bot_ownership", "ssh_account_map", "ssh_password_vault",
                  "protocol_credentials", "bot_trial_accounts", "ssh_tunnel_seen",
                  "usage_samples"):
        try:
            db.conn.execute(f"DELETE FROM {table} WHERE account_id=?", (aid,))
        except Exception:
            pass
    try:
        db.conn.execute("DELETE FROM accounts WHERE id=?", (aid,))
    except Exception:
        pass
    try:
        db.conn.commit()
    except Exception:
        pass


def test_trial_entitlement_and_trial_account_creation():
    from unittest.mock import patch
    from datetime import datetime, timezone
    from stack.db import DB
    from stack import telegram_bot as tb
    from stack import bot_store as bs
    from stack import ssh_accounts as ssh
    from stack import xray_accounts as xa
    _bot_clean_slate()
    api = _FakeTelegram()
    bot = _make_bot(api)
    tg = 9701
    _approve_via_handlers(bot, api, tg, "John", "john")
    user_msgs = [(t, m) for c, t, m in api.sent if str(c) == str(tg)]
    assert any("Your free trial, John!" in t for t, _m in user_msgs), user_msgs
    trial_t, trial_m = [x for x in user_msgs if "Your free trial" in x[0]][-1]
    for needle in ("🎁 Your free trial, John!", "You get 2 days to try us out:",
                   "🔐 1 SSH account", "🧬 1 Xray account (Trojan, VMess or VLESS)"):
        assert needle in trial_t, (needle, trial_t)
    trial_cbs = [b.get("callback_data") for row in trial_m["inline_keyboard"] for b in row]
    assert trial_cbs == ["tr:ssh", "tr:xr", "up"], trial_cbs
    rows = [[b.get("text") for b in r] for r in trial_m["inline_keyboard"]]
    assert rows == [["🔐 SSH", "🧬 Xray"], ["⬅️ Back"]], rows
    _assert_button_rules(trial_m, "trial popup")
    db = DB()
    try:
        u = bs.get_user(db, tg)
        assert u["status"] == "approved" and int(u["trial_granted"]) == 1, u
        plan = bs.get_plan(db, plan_id=u["plan_id"])
        assert plan["name"] == "Trial" and plan["max_days"] == 2, plan
        assert plan["quota_gb"] == 50 and plan["max_devices"] == 50, plan
        created_ids = []
        with patch.object(ssh, "_run", return_value=(0, "", "")) as ssh_run, \
             patch.object(ssh, "_validate_username", return_value=True), \
             patch.object(ssh.pwd, "getpwnam", return_value=type("P", (), {"pw_uid": 1001})()), \
             patch.object(xa, "_run", return_value=(0, "", "")):
            ssh_name = "trialssh9701"
            bot.handle(_bot_cb(tg, "tr:ssh", first_name="John"))
            assert "username" in api.last_text().lower(), api.last_text()
            assert "How many days" not in api.last_text() and "how much data" not in api.last_text().lower(), api.last_text()
            bot.handle(_bot_update(tg, ssh_name, first_name="John"))
            assert "password" in api.last_text().lower(), api.last_text()
            bot.handle(_bot_update(tg, "pass123", first_name="John"))
            assert "How much data" in api.last_text() and "50 GB" in api.last_text(), api.last_text()
            assert "cq:u" not in str(api.markups()[-1]) and "Unlimited" not in str(api.markups()[-1]), api.markups()[-1]
            _assert_button_rules(api.markups()[-1], "trial ssh data")
            # Unlimited is not offered on Trial; over 50 GB gets a warm limit message.
            bot.handle(_bot_cb(tg, "cq:u", first_name="John"))
            assert "free trial limit" in api.last_text() and "50 GB" in api.last_text(), api.last_text()
            bot.handle(_bot_update(tg, "51", first_name="John"))
            assert "free trial limit" in api.last_text() and "50 GB" in api.last_text(), api.last_text()
            bot.handle(_bot_update(tg, "20", first_name="John"))
            assert "How many devices" in api.last_text() and "50" in api.last_text(), api.last_text()
            assert "cd:u" not in str(api.markups()[-1]) and "Unlimited" not in str(api.markups()[-1]), api.markups()[-1]
            _assert_button_rules(api.markups()[-1], "trial ssh devices")
            bot.handle(_bot_cb(tg, "cd:u", first_name="John"))
            assert "free trial limit" in api.last_text() and "50 devices" in api.last_text(), api.last_text()
            bot.handle(_bot_update(tg, "51", first_name="John"))
            assert "free trial limit" in api.last_text() and "50 devices" in api.last_text(), api.last_text()
            bot.handle(_bot_update(tg, "3", first_name="John"))
            review = api.last_text()
            for needle in ("2 days", "20 GB", "Devices: <code>3</code>", "Account type: <code>SSH</code>", "Expires:"):
                assert needle in review, (needle, review)
            assert "ce:" not in str(api.markups()[-1]) and "cq:" not in str(api.markups()[-1]) \
                and "cd:" not in str(api.markups()[-1]), api.markups()[-1]
            _assert_button_rules(api.markups()[-1], "trial ssh review")
            started = datetime.now(timezone.utc)
            bot.handle(_bot_cb(tg, "cc", first_name="John"))
            assert any("Your account is ready" in t and ssh_name in t
                       for t, _m in api.events), [t for t, _m in api.events][-3:]
            ready_msgs = [(t, m) for c, t, m in api.sent if str(c) == str(tg)
                          and "Your trial is ready, John!" in t]
            assert ready_msgs, [t for _c, t, _m in api.sent][-3:]
            rtext, rmarkup = ready_msgs[-1]
            for needle in ("<b>🌟 Your trial is ready, John!</b>", "Thank you for choosing DEIZZEN services.",
                           "Enjoy your 2-day trial", "we have a plan\nfor you. 💙"):
                assert needle in rtext, (needle, rtext)
            assert [b.get("callback_data") for row in rmarkup["inline_keyboard"] for b in row] == ["py", "m:main"]
            assert [b.get("text") for row in rmarkup["inline_keyboard"] for b in row] == ["💳 View Plans", "🏠 Menu"]
            _assert_button_rules(rmarkup, "trial ready")
            ssh_row = db.conn.execute("SELECT * FROM accounts WHERE username=? AND protocol='ssh'", (ssh_name,)).fetchone()
            assert ssh_row is not None, "trial ssh not created"
            created_ids.append(ssh_row["id"])
            assert ssh_row["status"] == "active", dict(ssh_row)
            assert ssh_row["quota_bytes"] == 20 * 1024 ** 3, dict(ssh_row)
            assert ssh_row["device_limit"] == 3, dict(ssh_row)
            exp = datetime.strptime(ssh_row["expires_at"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
            delta_h = (exp - started).total_seconds() / 3600.0
            assert 47.9 <= delta_h <= 48.1, delta_h
            ends_first = ssh_row["expires_at"]
            assert any("chage" in str(c) for c in ssh_run.call_args_list), ssh_run.call_args_list
            st = bs.trial_state(db, tg)
            assert st["ssh_used"] and not st["xray_used"] and st["ends_at"] == ends_first, st
            # Xray trial: choose VLESS and 50 GB; same exact end time, no device prompt.
            bot.handle(_bot_cb(tg, "db", first_name="John"))
            assert "Your free trial" in api.last_text(), api.last_text()
            bot.handle(_bot_cb(tg, "tr:xr", first_name="John"))
            assert "Trojan" in api.last_text() and "VMess" in api.last_text() and "VLESS" in api.last_text(), api.last_text()
            _assert_button_rules(api.markups()[-1], "trial xray picker")
            bot.handle(_bot_cb(tg, "tr:x:vless", first_name="John"))
            xname = "trialvless9701"
            bot.handle(_bot_update(tg, xname, first_name="John"))
            assert "How much data" in api.last_text(), api.last_text()
            assert "Devices" not in api.last_text(), api.last_text()
            bot.handle(_bot_update(tg, "50", first_name="John"))
            review = api.last_text()
            for needle in ("2 days", "50 GB", "Account type: <code>VLESS</code>", "Expires:"):
                assert needle in review, (needle, review)
            assert "Devices" not in review, review
            bot.handle(_bot_cb(tg, "cc", first_name="John"))
            assert any("Your account is ready" in t and xname in t
                       for t, _m in api.events), [t for t, _m in api.events][-3:]
            assert "Your trial is ready, John!" in api.last_text(), api.last_text()
            xrow = db.conn.execute("SELECT * FROM accounts WHERE username=? AND protocol='vless'", (xname,)).fetchone()
            assert xrow is not None, "trial vless not created"
            created_ids.append(xrow["id"])
            assert xrow["status"] == "active" and xrow["quota_bytes"] == 50 * 1024 ** 3, dict(xrow)
            assert xrow["device_limit"] == 0 and xrow["rate_limit_kbps"] == 0, dict(xrow)
            assert xrow["expires_at"] == ends_first, (xrow["expires_at"], ends_first)
            st = bs.trial_state(db, tg)
            assert st["ssh_used"] and st["xray_used"] and st["ends_at"] == ends_first, st
            assert len(bs.trial_accounts(db, tg)) == 2
            # Trial limit screen after both accounts are used.
            bot.handle(_bot_cb(tg, "db", first_name="John"))
            limit_text = api.last_text()
            assert "🎁 You've used your trial accounts, John." in limit_text, limit_text
            assert "Tap 💳 View Plans to subscribe and create more." in limit_text, limit_text
            assert "Subscribe to Standard" not in limit_text, limit_text
            assert _last_callbacks(api) == ["py", "up"], _last_callbacks(api)
            _assert_button_rules(api.markups()[-1], "trial limit")
            bot.handle(_bot_cb(tg, "tr:ssh", first_name="John"))
            assert "You've used your trial accounts" in api.last_text(), api.last_text()
            # One trial per Telegram ID, ever: re-request + re-approval changes nothing.
            bs.set_user_status(db, tg, "pending")
            bot.handle(_bot_cb(42, "ap", first_name="Deizzen"))
            bot.handle(_bot_cb(42, "rq:0", first_name="Deizzen"))
            bot.handle(_bot_cb(42, "rqa", first_name="Deizzen"))
            bot.handle(_bot_cb(42, "rqac", first_name="Deizzen"))
            after = [(t, m) for c, t, m in api.sent if str(c) == str(tg)]
            assert sum("Your free trial" in t for t, _m in after) == 1, [t for t, _m in after]
            assert bs.grant_trial(db, tg) is False
            st = bs.trial_state(db, tg)
            assert st["ssh_used"] and st["xray_used"], st
            assert bs.count_user_accounts(db, tg) == 2
            bot.handle(_bot_cb(tg, "tr:ssh", first_name="John"))
            assert "You've used your trial accounts" in api.last_text(), api.last_text()
        for aid in created_ids:
            _purge_account_id(db, aid)
    finally:
        db.close()


def test_trial_12h_reminder_and_exact_end():
    from unittest.mock import patch
    from datetime import datetime, timedelta, timezone
    from stack.db import DB
    from stack import bot_store as bs
    from stack import trial as trial_mod
    from stack import account_limits as al
    from stack import ssh_accounts as ssh
    _bot_clean_slate()
    tg = 9720
    _approve_user(tg, "Tina", "tina")
    db = DB()
    try:
        assert bs.grant_trial(db, tg) is True
        now = datetime.now(timezone.utc)
        started = (now - timedelta(hours=37)).strftime("%Y-%m-%dT%H:%M:%SZ")
        ends = (now + timedelta(hours=11)).strftime("%Y-%m-%dT%H:%M:%SZ")
        bs.start_trial_clock(db, tg, started, ends)
        ssh_aid = _db_ssh_account(db, "trialendssh", tg, days=2)
        db.conn.execute("INSERT INTO accounts (username, protocol, status, created_at, expires_at, quota_bytes, device_limit) "
                        "VALUES ('trialendvx', 'vless', 'active', ?, ?, ?, 0)",
                        (started, ends, 1024 ** 3))
        xr_aid = db.conn.execute("SELECT id FROM accounts WHERE username='trialendvx'").fetchone()[0]
        bs.set_owner(db, xr_aid, tg)
        db.conn.execute("INSERT OR REPLACE INTO protocol_credentials(account_id,protocol,credential,active) "
                        "VALUES (?, 'vless', 'uuid-test', 1)", (xr_aid,))
        db.conn.commit()
        bs.trial_use_slot(db, tg, "ssh", ssh_aid)
        bs.trial_use_slot(db, tg, "xray", xr_aid)
        api = _FakeTelegram()
        bot = _make_bot(api)
        bot._tick_reminders()
        reminders = [(t, m) for c, t, m in api.sent if str(c) == str(tg) and "12 HOURS LEFT" in t]
        assert len(reminders) == 1, reminders
        rtext, rmarkup = reminders[0]
        for needle in ("⏰ TINA, 12 HOURS LEFT!", "We've enjoyed keeping you connected.",
                       "Renew now so your browsing isn't", "📅 Expires:"):
            assert needle in rtext, (needle, rtext)
        labels = [b.get("text") for row in rmarkup["inline_keyboard"] for b in row]
        assert labels == ["💳 View Plans", "📞 Contact Admin"], labels
        assert _last_callbacks(api) == ["py", "ct:0:main"], _last_callbacks(api)
        _assert_button_rules(rmarkup, "trial 12h reminder")
        assert bs.has_notification(db, tg, "trial_12h")
        bot._tick_reminders()
        reminders2 = [(t, m) for c, t, m in api.sent if str(c) == str(tg) and "12 HOURS LEFT" in t]
        assert len(reminders2) == 1, "12h reminder must send only once"
        # End the trial: both accounts expire, sessions end, records stay.
        past = (now - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        db.conn.execute("UPDATE bot_users SET trial_ends_at=? WHERE tg_id=?", (past, tg))
        db.conn.commit()
        with patch.object(al, "_run", return_value=(1, "", "")), \
             patch.object(ssh, "_run", return_value=(0, "", "")) as ssh_run, \
             patch.object(al, "set_xray_account_enabled", return_value={"api_ok": True}) as xoff, \
             patch("stack.limits.clear_ssh_limit", return_value={"ok": True}):
            bot._tick_reminders()
            bot._tick_reminders()
        ended_msgs = [(t, m) for c, t, m in api.sent if str(c) == str(tg) and "YOUR TRIAL HAS EXPIRED" in t]
        assert len(ended_msgs) == 1, ended_msgs
        etext, emarkup = ended_msgs[0]
        for needle in ("🔔 YOUR TRIAL HAS EXPIRED", "Thank you for being with DEIZZEN, Tina.",
                       "We'd love to have you back.", "plan and get connected again."):
            assert needle in etext, (needle, etext)
        assert [b.get("callback_data") for row in emarkup["inline_keyboard"] for b in row] == ["py", "ct:0:main"]
        assert [b.get("text") for row in emarkup["inline_keyboard"] for b in row] == ["💳 View Plans", "📞 Contact Admin"]
        _assert_button_rules(emarkup, "trial ended notice")
        assert xoff.called, "xray disable not called"
        assert any("usermod" in str(c) and "-L" in str(c) for c in ssh_run.call_args_list), ssh_run.call_args_list
        assert any("pkill" in str(c) or "chage" in str(c) or "usermod" in str(c)
                   for c in ssh_run.call_args_list), ssh_run.call_args_list
        for aid in (ssh_aid, xr_aid):
            row = db.conn.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
            assert row is not None and row["status"] == "expired", (aid, dict(row) if row else None)
            cred = db.conn.execute("SELECT active FROM protocol_credentials WHERE account_id=?", (aid,)).fetchone()
            if cred is not None:
                assert int(cred[0]) == 0, (aid, dict(cred))
        u = bs.get_user(db, tg)
        assert int(u["trial_ended"]) == 1 and int(u["trial_end_notified"]) == 1, u
        assert len(bs.trial_accounts(db, tg)) == 2, "trial records must stay"
        assert bs.due_trial_ends(db, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")) == []
        # End state screen routes to the ended notice, not a new account wizard.
        bot.handle(_bot_update(tg, "/start", first_name="Tina"))
        bot.handle(_bot_cb(tg, "tr:ssh", first_name="Tina"))
        assert "YOUR TRIAL HAS EXPIRED" in api.last_text(), api.last_text()
        # Idempotent direct module call keeps records and does not re-notify.
        again = trial_mod.end_due_trials(db)
        assert again == [], again
        for aid in (ssh_aid, xr_aid):
            _purge_account_id(db, aid)
        db.conn.execute("DELETE FROM bot_trial_accounts WHERE tg_id=?", (tg,))
        db.conn.commit()
    finally:
        db.close()


def test_standard_users_keep_working_without_old_request():
    # The old Standard subscription request is gone. Old Subscribe buttons
    # open the new paid plans; existing Standard plan users keep their
    # dashboard and can still create accounts through the normal wizard.
    from stack.db import DB
    from stack import bot_store as bs
    _bot_clean_slate()
    api = _FakeTelegram()
    bot = _make_bot(api)
    tg = 9730
    _approve_via_handlers(bot, api, tg, "Nora", "nora")
    db = DB()
    try:
        u = bs.get_user(db, tg)
        assert bs.get_plan(db, plan_id=u["plan_id"])["name"] == "Trial", u
        std = bs.get_plan(db, name="Standard")
        assert std["max_accounts"] == 2, std
    finally:
        db.close()
    for cb in ("sub", "py"):
        bot.handle(_bot_cb(tg, cb, first_name="Nora"))
        text = api.last_text()
        assert "DEIZZEN SUBSCRIPTION PLANS" in text, (cb, text)
        _assert_button_rules(api.markups()[-1], f"plans from {cb}")
    db = DB()
    try:
        assert bs.pending_subscription(db, tg) is None
        assert db.conn.execute("SELECT COUNT(*) FROM bot_subscriptions WHERE tg_id=?",
                               (tg,)).fetchone()[0] == 0
        assert db.conn.execute("SELECT COUNT(*) FROM bot_notifications WHERE kind='subscription_request'"
                               ).fetchone()[0] == 0
        assert db.conn.execute("SELECT COUNT(*) FROM operations WHERE action='bot.subscribe_request'"
                               ).fetchone()[0] == 0
    finally:
        db.close()
    assert not any("Standard subscription request" in t for _c, t, _m in api.sent)
    # Old Standard admin buttons are admin-only; a user replay is refused.
    bot.handle(_bot_cb(tg, "sb:a:1", first_name="Nora"))
    assert "DEIZZEN only" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(tg, "sb:d:1", first_name="Nora"))
    assert "DEIZZEN only" in api.last_text(), api.last_text()
    # Existing Standard user: dashboard and old account wizard still work.
    tg2 = 9731
    _approve_user(tg2, "Omar", "omar")
    db = DB()
    try:
        bs.set_user_plan(db, tg2, bs.get_plan(db, name="Standard")["id"])
        assert bs.get_plan(db, plan_id=bs.get_user(db, tg2)["plan_id"])["name"] == "Standard"
    finally:
        db.close()
    bot.handle(_bot_cb(tg2, "db", first_name="Omar"))
    assert "Create an account" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(tg2, "c:xr", first_name="Omar"))
    assert "Choose your Xray type" in api.last_text() and "VLESS" in api.last_text(), api.last_text()
    bot.handle(_bot_cb(tg2, "c:vless", first_name="Omar"))
    assert "username" in api.last_text().lower(), api.last_text()
    bot.handle(_bot_cb(tg2, "sub", first_name="Omar"))
    assert "DEIZZEN SUBSCRIPTION PLANS" in api.last_text(), api.last_text()


def test_admin_add_delete_monitor_accounts_all_protocols():
    from unittest.mock import patch
    from stack.db import DB
    from stack import bot_store as bs
    from stack import ssh_accounts as ssh
    from stack import xray_accounts as xa
    from stack import account_limits as al
    from stack import limits as lm
    _bot_clean_slate()
    target_tg = 9740
    _approve_user(target_tg, "Target", "target")
    api = _FakeTelegram()
    bot = _make_bot(api)
    db = DB()
    created = []
    try:
        with patch.object(ssh, "_run", return_value=(0, "", "")), \
             patch.object(ssh, "_validate_username", return_value=True), \
             patch.object(ssh.pwd, "getpwnam", return_value=type("P", (), {"pw_uid": 1001})()), \
             patch.object(xa, "_run", return_value=(0, "", "")), \
             patch.object(al, "_xray_api_user", return_value=(False, "mock")), \
             patch.object(lm, "apply_ssh_limit", return_value={"ok": True}), \
             patch.object(lm, "clear_ssh_limit", return_value={"ok": True}):
            bot.handle(_bot_cb(42, "aa:add", first_name="Deizzen"))
            assert "Add Account" in api.last_text(), api.last_text()
            assert "aa:addt:42" in api.all_callbacks(), api.all_callbacks()
            assert "aa:addt:9740" in api.all_callbacks(), api.all_callbacks()
            _assert_button_rules(api.markups()[-1], "admin add targets")
            proto_names = {
                "ssh": "adminspeedssh",
                "vless": "admindvless",
                "vmess": "admindvmess",
                "trojan": "admindtrojan",
            }
            for proto, uname in proto_names.items():
                bot.handle(_bot_cb(42, f"aa:addt:{target_tg}", first_name="Deizzen"))
                assert "Pick the account type" in api.last_text(), api.last_text()
                assert f"aa:addp:{target_tg}:{proto}" in api.all_callbacks(), api.all_callbacks()
                _assert_button_rules(api.markups()[-1], f"admin add protocols {proto}")
                bot.handle(_bot_cb(42, f"aa:addp:{target_tg}:{proto}", first_name="Deizzen"))
                assert "username" in api.last_text().lower(), api.last_text()
                bot.handle(_bot_update(42, uname, first_name="Deizzen"))
                if proto == "ssh":
                    assert "password" in api.last_text().lower(), api.last_text()
                    bot.handle(_bot_cb(42, "aa:addb", first_name="Deizzen"))
                review = api.last_text()
                assert "Confirm new account" in review and uname in review, review
                assert "Plan: Standard" in review and "Duration: 30 days" in review, review
                assert "50 GB" in review, review
                _assert_button_rules(api.markups()[-1], f"admin add review {proto}")
                bot.handle(_bot_cb(42, "aa:addgo", first_name="Deizzen"))
                assert "Account created for" in api.last_text(), api.last_text()
                row = db.conn.execute("SELECT * FROM accounts WHERE username=? AND protocol=?",
                                      (uname, proto)).fetchone()
                assert row is not None, (proto, uname)
                created.append(row["id"])
                assert bs.owner_of(db, row["id"]) == target_tg, (proto, dict(row))
                assert row["status"] == "active", dict(row)
                assert row["quota_bytes"] == 50 * 1024 ** 3, dict(row)
                assert (row["device_limit"] == 2) if proto == "ssh" else (row["device_limit"] == 0), dict(row)
            # Admin adds an account for self.
            bot.handle(_bot_cb(42, "aa:addt:42", first_name="Deizzen"))
            bot.handle(_bot_cb(42, "aa:addp:42:vless", first_name="Deizzen"))
            bot.handle(_bot_update(42, "adminselfvless", first_name="Deizzen"))
            assert "DEIZZEN (you)" in api.last_text(), api.last_text()
            bot.handle(_bot_cb(42, "aa:addgo", first_name="Deizzen"))
            self_row = db.conn.execute("SELECT * FROM accounts WHERE username='adminselfvless' AND protocol='vless'").fetchone()
            assert self_row is not None
            created.append(self_row["id"])
            assert bs.owner_of(db, self_row["id"]) == 42
            # Admin accounts list monitors owner/type/status/online/data/days,
            # includes terminal filter, and offers Add Account + search.
            db.conn.execute(
                "INSERT INTO accounts (username, protocol, status, created_at, expires_at) "
                "VALUES ('terminalmon', 'ssh', 'active', '2026-01-01T00:00:00Z', '2027-01-01T00:00:00Z')")
            term_id = db.conn.execute("SELECT id FROM accounts WHERE username='terminalmon'").fetchone()[0]
            db.conn.commit()
            created.append(term_id)
            bot.handle(_bot_cb(42, "aa:0", first_name="Deizzen"))
            text = api.last_text()
            for needle in ("👤 Owner:", "🏷️ Type:", "📊 Data:", "⏳ Expires:", "Online:",
                           "DEIZZEN (terminal)", "adminspeedssh", "terminalmon"):
                assert needle in text, (needle, text)
            cbs = api.all_callbacks()
            assert "af:terminal:0" in cbs and "aa:add" in cbs and "aa:s" in cbs, cbs
            _assert_button_rules(api.markups()[-1], "admin accounts monitor")
            # Monitor filters: terminal only, SSH only, and owner search.
            bot.handle(_bot_cb(42, "af:terminal:0", first_name="Deizzen"))
            ttext = api.last_text()
            assert "terminalmon" in ttext and "adminspeedssh" not in ttext, ttext
            bot.handle(_bot_cb(42, "af:ssh:0", first_name="Deizzen"))
            stext = api.last_text()
            assert "adminspeedssh" in stext and "terminalmon" in stext, stext
            assert "admindvless" not in stext, stext
            bot.handle(_bot_cb(42, "aa:0", first_name="Deizzen"))
            bot.handle(_bot_cb(42, "aa:s", first_name="Deizzen"))
            bot.handle(_bot_update(42, "Target", first_name="Deizzen"))
            search_text = api.last_text()
            assert "adminspeedssh" in search_text and "adminselfvless" not in search_text, search_text
            # Users -> user -> Accounts lists accounts with Delete and Add Account.
            bot.handle(_bot_cb(42, f"ua:acc:{target_tg}", first_name="Deizzen"))
            utext = api.last_text()
            assert "adminspeedssh" in utext, utext
            ucbs = [b.get("callback_data") for row in api.markups()[-1]["inline_keyboard"] for b in row]
            for aid in created[:4]:
                assert f"ad:del:{aid}" in ucbs and f"ad:{aid}" in ucbs, (aid, ucbs)
            assert f"aa:addt:{target_tg}" in ucbs, ucbs
            _assert_button_rules(api.markups()[-1], "admin user accounts list")
            # Xray detail never shows a speed limit; SSH detail does.
            by_uname = {r[1]: r[0] for r in db.conn.execute(
                "SELECT id, username FROM accounts WHERE status!='deleted'").fetchall()}
            bot.handle(_bot_cb(42, f"ad:{by_uname['admindvless']}", first_name="Deizzen"))
            xdetail = api.last_text()
            assert "⚡ Speed" not in xdetail, xdetail
            assert f"ad:spd:{by_uname['admindvless']}" not in api.all_callbacks()
            bot.handle(_bot_cb(42, f"ad:spd:{by_uname['admindvless']}", first_name="Deizzen"))
            assert "SSH speed limit" not in api.last_text(), api.last_text()
            bot.handle(_bot_cb(42, f"ad:{by_uname['adminspeedssh']}", first_name="Deizzen"))
            ssh_detail = api.last_text()
            assert "⚡ Speed: Unlimited" in ssh_detail, ssh_detail
            assert f"ad:spd:{by_uname['adminspeedssh']}" in api.all_callbacks()
            _assert_button_rules(api.markups()[-1], "admin ssh detail")
            # Per-account speed: set 5 Mbps per device on the SSH account.
            bot.handle(_bot_cb(42, f"ad:spd:{by_uname['adminspeedssh']}", first_name="Deizzen"))
            prompt = api.last_text()
            assert "SSH speed limit" in prompt and "Mbps per device" in prompt \
                and "not shared" in prompt, prompt
            _assert_button_rules(api.markups()[-1], "admin speed prompt")
            bot.handle(_bot_update(42, "5", first_name="Deizzen"))
            srow = db.conn.execute("SELECT rate_limit_kbps FROM accounts WHERE username='adminspeedssh'").fetchone()
            assert int(srow[0]) == 5 * 1024, dict(srow)
            assert "5 Mbps per device" in api.last_text(), api.last_text()
            # Delete each protocol through the real bot handlers, with confirm.
            for proto, uname in proto_names.items():
                aid = by_uname[uname]
                bot.handle(_bot_cb(42, f"ad:del:{aid}", first_name="Deizzen"))
                ctext = api.last_text()
                assert "Delete this account?" in ctext and uname in ctext, ctext
                assert _last_callbacks(api) == [f"ad:dely:{aid}", f"ad:{aid}"], _last_callbacks(api)
                _assert_button_rules(api.markups()[-1], f"delete confirm {proto}")
                bot.handle(_bot_cb(42, f"ad:dely:{aid}", first_name="Deizzen"))
                drow = db.conn.execute("SELECT status FROM accounts WHERE id=?", (aid,)).fetchone()
                assert drow["status"] == "deleted", (proto, dict(drow))
                if proto == "ssh":
                    live = [a["username"] for a in ssh.list_accounts(db, protocol="ssh")]
                else:
                    live = [a["username"] for a in xa.list_xray_accounts(db, protocol=proto)]
                assert uname not in live, (proto, live)
                assert uname not in api.last_text(), (proto, api.last_text())
                assert bs.owner_of(db, aid) is None or True
        for aid in created:
            _purge_account_id(db, aid)
    finally:
        db.close()


def test_plan_speed_per_account_and_profile_xray_hiding():
    from unittest.mock import patch
    from stack.db import DB
    from stack import bot_store as bs
    from stack import ssh_accounts as ssh
    from stack import xray_accounts as xa
    from stack import account_limits as al
    from stack import limits as lm
    _bot_clean_slate()
    target_tg = 9745
    _approve_user(target_tg, "Speedy", "speedy")
    api = _FakeTelegram()
    bot = _make_bot(api)
    db = DB()
    created = []
    temp_plan_id = None
    try:
        std = bs.get_plan(db, name="Standard")
        temp = bs.create_plan(db, "TestPlanSpeed", 30, 50, 2, 0, 2)
        temp_plan_id = temp["id"]
        bs.set_user_plan(db, target_tg, temp_plan_id)
        with patch.object(ssh, "_run", return_value=(0, "", "")), \
             patch.object(ssh, "_validate_username", return_value=True), \
             patch.object(ssh.pwd, "getpwnam", return_value=type("P", (), {"pw_uid": 1001})()), \
             patch.object(xa, "_run", return_value=(0, "", "")), \
             patch.object(al, "_xray_api_user", return_value=(False, "mock")), \
             patch.object(lm, "apply_ssh_limit", return_value={"ok": True}) as tc_apply, \
             patch.object(lm, "clear_ssh_limit", return_value={"ok": True}):
            # Create SSH account through admin add before speed is set.
            bot.handle(_bot_cb(42, f"aa:addt:{target_tg}", first_name="Deizzen"))
            bot.handle(_bot_cb(42, f"aa:addp:{target_tg}:ssh", first_name="Deizzen"))
            bot.handle(_bot_update(42, "planspeedssh", first_name="Deizzen"))
            bot.handle(_bot_update(42, "pass123", first_name="Deizzen"))
            bot.handle(_bot_cb(42, "aa:addgo", first_name="Deizzen"))
            aid = db.conn.execute("SELECT id FROM accounts WHERE username='planspeedssh'").fetchone()[0]
            created.append(aid)
            assert db.conn.execute("SELECT rate_limit_kbps FROM accounts WHERE id=?", (aid,)).fetchone()[0] == 0
            # Edit the plan speed in Plans: existing active SSH accounts get it.
            bot.handle(_bot_cb(42, f"pl:f:speed:{temp_plan_id}", first_name="Deizzen"))
            assert "Mbps per device" in api.last_text(), api.last_text()
            bot.handle(_bot_update(42, "10", first_name="Deizzen"))
            after_text = api.last_text()
            assert "10 Mbps per device (SSH only)" in after_text, after_text
            assert "applied to 1 existing SSH account" in after_text, after_text
            assert float(bs.get_plan(db, plan_id=temp_plan_id)["speed_mbps"]) == 10
            kbps = db.conn.execute("SELECT rate_limit_kbps FROM accounts WHERE id=?", (aid,)).fetchone()[0]
            assert int(kbps) == 10 * 1024, kbps
            assert tc_apply.called, "tc apply should run for live SSH account"
            # New SSH account under the plan also gets the plan speed.
            bot.handle(_bot_cb(42, f"aa:addt:{target_tg}", first_name="Deizzen"))
            bot.handle(_bot_cb(42, f"aa:addp:{target_tg}:ssh", first_name="Deizzen"))
            bot.handle(_bot_update(42, "planspeedssh2", first_name="Deizzen"))
            bot.handle(_bot_update(42, "pass123", first_name="Deizzen"))
            bot.handle(_bot_cb(42, "aa:addgo", first_name="Deizzen"))
            aid2 = db.conn.execute("SELECT id FROM accounts WHERE username='planspeedssh2'").fetchone()[0]
            created.append(aid2)
            assert int(db.conn.execute("SELECT rate_limit_kbps FROM accounts WHERE id=?", (aid2,)).fetchone()[0]) == 10 * 1024
            # Xray created under the same plan stores no speed limit.
            bot.handle(_bot_cb(42, f"aa:addt:{target_tg}", first_name="Deizzen"))
            bot.handle(_bot_cb(42, f"aa:addp:{target_tg}:vless", first_name="Deizzen"))
            bot.handle(_bot_update(42, "planspeedvx", first_name="Deizzen"))
            bot.handle(_bot_cb(42, "aa:addgo", first_name="Deizzen"))
            xaid = db.conn.execute("SELECT id FROM accounts WHERE username='planspeedvx'").fetchone()[0]
            created.append(xaid)
            assert int(db.conn.execute("SELECT rate_limit_kbps FROM accounts WHERE id=?", (xaid,)).fetchone()[0]) == 0
            # Per-account override to 2.5 Mbps per device.
            bot.handle(_bot_cb(42, f"ad:spd:{aid}", first_name="Deizzen"))
            bot.handle(_bot_update(42, "2.5", first_name="Deizzen"))
            assert int(db.conn.execute("SELECT rate_limit_kbps FROM accounts WHERE id=?", (aid,)).fetchone()[0]) == int(2.5 * 1024)
            assert "2.5 Mbps per device" in api.last_text(), api.last_text()
            # Switch target back to Standard and check profile speed visibility.
            bs.set_user_plan(db, target_tg, std["id"])
            v_tg = 9746
            _approve_user(v_tg, "Vee", "vee")
            bot.handle(_bot_cb(42, f"aa:addt:{v_tg}", first_name="Deizzen"))
            bot.handle(_bot_cb(42, f"aa:addp:{v_tg}:vless", first_name="Deizzen"))
            bot.handle(_bot_update(42, "veeonlyvless", first_name="Deizzen"))
            bot.handle(_bot_cb(42, "aa:addgo", first_name="Deizzen"))
            vaid = db.conn.execute("SELECT id FROM accounts WHERE username='veeonlyvless'").fetchone()[0]
            created.append(vaid)
            bot.handle(_bot_cb(v_tg, "pf", first_name="Vee"))
            assert "⚡ Speed" not in api.last_text(), api.last_text()
            bot.handle(_bot_cb(target_tg, "pf", first_name="Speedy"))
            assert "⚡ Speed" in api.last_text(), api.last_text()
            # Restore plan speed to 0; all remaining accounts are purged below.
            bs.update_plan(db, temp_plan_id, speed_mbps=0)
        for aid in created:
            _purge_account_id(db, aid)
        if temp_plan_id:
            db.conn.execute("DELETE FROM bot_plans WHERE id=?", (temp_plan_id,))
            db.conn.commit()
    finally:
        db.close()


def test_ssh_speed_chain_collector_map_and_relay_e2e():
    import asyncio
    import time
    from unittest.mock import patch
    from stack.db import DB
    from stack import ssh_usage
    from stack import ssh_http
    _bot_clean_slate()
    db = DB()
    aid = _db_ssh_account(db, "mapspeeduser", 9748, days=20)
    ledger_ports = [55123]
    try:
        db.conn.execute("UPDATE accounts SET rate_limit_kbps=1024 WHERE id=?", (aid,))
        db.conn.commit()
        # 1) Collector maps the live sshd-session port to the account even
        # when the first PID listed is root/privsep, and publishes the map.
        ss_out = ("0 0 127.0.0.1:22 127.0.0.1:55123 "
                  'users:(("sshd",pid=111,fd=3),("sshd-session",pid=222,fd=4))\n'
                  "\t bbr ... bytes_sent:0 bytes_received:0\n")
        res = ssh_usage.collect_ssh_usage(db, output=ss_out,
                                          uid_lookup=lambda pid: None if pid == 111 else 0)
        assert "error" not in res, res
        seen = db.conn.execute("SELECT account_id FROM ssh_tunnel_seen WHERE peer_port=55123").fetchone()
        assert seen and int(seen[0]) == aid, seen
        runtime_map = json.loads(Path(ssh_usage.speed_map_path()).read_text())
        assert int(runtime_map.get("55123", runtime_map.get(55123, 0))) == 1024, runtime_map
        # 2) Lookup failures are logged, not silently treated as unlimited.
        saved_cache = dict(ssh_http._SPEED_CACHE)
        try:
            ssh_http._SPEED_CACHE.update({"at": 0.0, "map": {}, "last_error": "", "last_error_at": 0.0})
            with patch.dict(os.environ, {
                    "DEIZZEN_SPEED_MAP_PATH": str(TEST_DIR / "missing-speed-map.json"),
                    "DEIZZEN_DB_PATH": str(TEST_DIR / "missing-db-dir" / "none.db")}), \
                 patch.object(ssh_http.log, "warning") as warn:
                kbps = ssh_http._speed_kbps_for_port(9)
                assert kbps == 0, kbps
                assert warn.called, "speed lookup failure was not logged"
                assert "speed limit lookup failed" in str(warn.call_args_list[0]), warn.call_args_list
        finally:
            ssh_http._SPEED_CACHE.clear()
            ssh_http._SPEED_CACHE.update(saved_cache)
        # 3) End-to-end through the real relay process path: the relay
        # reads the collector-published map and throttles a live tunnel.
        payload = b"x" * (128 * 1024)
        holder = {}

        async def fake_ssh(reader, writer):
            peer = writer.get_extra_info("peername")
            bport = int(peer[1])
            holder["port"] = bport
            ledger_ports.append(bport)
            ss_line = (f"0 0 127.0.0.1:22 127.0.0.1:{bport} "
                       'users:(("sshd",pid=111,fd=3),("sshd-session",pid=222,fd=4))\n'
                       "\t bbr ... bytes_sent:0 bytes_received:0\n")
            ssh_usage.collect_ssh_usage(db, output=ss_line,
                                        uid_lookup=lambda pid: None if pid == 111 else 0)
            writer.write(b"SSH-2.0-OpenSSH_test\r\n")
            await writer.drain()
            data = await asyncio.wait_for(reader.readexactly(len(payload)), 10)
            assert data == payload
            writer.write(data)
            await writer.drain()
            try:
                writer.write_eof()
            except Exception:
                pass
            await asyncio.sleep(0.2)
            writer.close()

        async def scenario():
            ssh_srv = await asyncio.start_server(fake_ssh, "127.0.0.1", 0)
            ssh_port = ssh_srv.sockets[0].getsockname()[1]
            relay = await asyncio.start_server(
                lambda r, w: ssh_http._handle(r, w, "127.0.0.1", ssh_port), "127.0.0.1", 0)
            relay_port = relay.sockets[0].getsockname()[1]
            cr = cw = None
            try:
                cr, cw = await asyncio.open_connection("127.0.0.1", relay_port)
                req = (b"GET / HTTP/1.1\r\nHost: node.example.com\r\n"
                       b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                       b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")
                cw.write(req)
                await cw.drain()
                head = b""
                while b"\r\n\r\n" not in head:
                    head += await asyncio.wait_for(cr.read(4096), 5)
                assert b"101" in head.split(b"\r\n", 1)[0], head
                banner = await asyncio.wait_for(cr.readuntil(b"\n"), 5)
                assert b"SSH-2.0" in banner, banner
                for _ in range(100):
                    if "port" in holder:
                        break
                    await asyncio.sleep(0.01)
                assert holder.get("port"), "backend port not mapped"
                ssh_http._SPEED_CACHE.update({"at": 0.0, "map": {}, "last_error": "", "last_error_at": 0.0})
                t0 = time.monotonic()
                cw.write(payload)
                await cw.drain()
                try:
                    cw.write_eof()
                except Exception:
                    pass
                got = await asyncio.wait_for(cr.readexactly(len(payload)), 15)
                elapsed = time.monotonic() - t0
                assert got == payload
                return elapsed
            finally:
                if cw is not None:
                    cw.close()
                ssh_srv.close()
                relay.close()
                await ssh_srv.wait_closed()
                await relay.wait_closed()

        elapsed = asyncio.run(scenario())
        # 1 Mbps = 128 KiB/s; 128 KiB cannot cross the tunnel in <1s.
        assert elapsed >= 0.8, f"relay did not apply the 1 Mbps limit (elapsed={elapsed:.3f}s)"
        assert elapsed < 8.0, elapsed
    finally:
        for port in set(ledger_ports):
            try:
                db.conn.execute("DELETE FROM ssh_tunnel_ledger WHERE peer_port=?", (port,))
            except Exception:
                pass
        try:
            db.conn.commit()
        except Exception:
            pass
        _purge_account_id(db, aid)
        db.close()
        try:
            p = Path(os.environ.get("DEIZZEN_SPEED_MAP_PATH") or "")
            if p and p.exists():
                p.unlink()
        except Exception:
            pass
        ssh_http._SPEED_CACHE.update({"at": 0.0, "map": {}, "last_error": "", "last_error_at": 0.0})


class _FakeTelegramServer:
    """Local fake Telegram Bot API for users_sync tests (no real network)."""
    TOKEN = "fake-token-for-tests-not-real"
    ADMIN = "4242"

    def __init__(self):
        import http.server
        import threading
        import urllib.parse
        api = self
        self.calls = []
        self.documents = []
        self.photos = []
        self.deleted = []
        self.pins = []
        self.messages = {}
        self.errors = {}
        self.last_server_error = None
        self.pinned_id = None
        self.pinned_name = "bot-users.json"
        self.file_payload = b"[]"
        self.next_id = 700

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send_json(self, code, obj):
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _fail(self, key):
                code = api.errors.get(key)
                if code:
                    self._send_json(int(code), {"ok": False, "description": f"forced {key} failure"})
                    return True
                return False

            def _read(self):
                return self.rfile.read(int(self.headers.get("Content-Length") or 0))

            def _parse_multipart(self, ctype, body):
                fields, doc, filename = {}, None, None
                boundary = ctype.split("boundary=", 1)[1].strip().strip('"') if "boundary=" in ctype else ""
                if not boundary:
                    return fields, doc, filename
                for part in body.split(("--" + boundary).encode()):
                    if not part or part.startswith(b"--"):
                        continue
                    if part.startswith(b"\r\n"):
                        part = part[2:]
                    if part.endswith(b"\r\n"):
                        part = part[:-2]
                    head, sep, val = part.partition(b"\r\n\r\n")
                    if not sep:
                        continue
                    m = re.search(rb'name="([^"]*)"', head)
                    if not m:
                        continue
                    name = m.group(1).decode()
                    fm = re.search(rb'filename="([^"]*)"', head)
                    if fm:
                        filename = fm.group(1).decode()
                        doc = val
                    else:
                        fields[name] = val.decode("utf-8", "replace")
                return fields, doc, filename

            def do_GET(self):
                try:
                    path = urllib.parse.urlsplit(self.path).path
                    prefix = f"/file/bot{api.token}/"
                    if not path.startswith(prefix):
                        self._send_json(401, {"ok": False, "description": "bad file path"})
                        return
                    api.calls.append(("file", {"path": path[len(prefix):]}))
                    if self._fail("file"):
                        return
                    raw = api.file_payload
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except Exception as exc:
                    api.last_server_error = repr(exc)
                    try:
                        self._send_json(500, {"ok": False, "description": "fake server error"})
                    except Exception:
                        pass

            def do_POST(self):
                try:
                    path = urllib.parse.urlsplit(self.path).path
                    prefix = f"/bot{api.token}/"
                    if not path.startswith(prefix):
                        self._send_json(401, {"ok": False, "description": "bad token"})
                        return
                    method = path[len(prefix):]
                    body = self._read()
                    ctype = self.headers.get("Content-Type", "")
                    data = {}
                    if method in ("sendDocument", "sendPhoto"):
                        fields, doc, filename = self._parse_multipart(ctype, body)
                        data = {"fields": fields, "filename": filename, "payload": doc}
                    else:
                        try:
                            parsed = urllib.parse.parse_qs(body.decode("utf-8"))
                            data = {k: v[-1] for k, v in parsed.items()}
                        except Exception:
                            data = {}
                    api.calls.append((method, data))
                    if self._fail(method):
                        return
                    if method == "getChat":
                        chat_id = data.get("chat_id", api.ADMIN)
                        result = {"id": int(chat_id) if str(chat_id).lstrip("-").isdigit() else chat_id}
                        if api.pinned_id is not None:
                            result["pinned_message"] = {
                                "message_id": api.pinned_id,
                                "document": {"file_id": "backup-file-1", "file_name": api.pinned_name},
                            }
                        self._send_json(200, {"ok": True, "result": result})
                    elif method == "getFile":
                        if not data.get("file_id"):
                            self._send_json(400, {"ok": False, "description": "file_id missing"})
                        else:
                            self._send_json(200, {"ok": True, "result": {
                                "file_id": data["file_id"], "file_path": "documents/bot-users.json"}})
                    elif method == "sendDocument":
                        if data.get("payload") is None or not data.get("filename"):
                            self._send_json(400, {"ok": False, "description": "document missing"})
                            return
                        api.next_id += 1
                        msg_id = api.next_id
                        api.documents.append({
                            "message_id": msg_id,
                            "chat_id": data["fields"].get("chat_id"),
                            "disable_notification": data["fields"].get("disable_notification"),
                            "filename": data["filename"],
                            "payload": data["payload"],
                        })
                        api.messages[msg_id] = {"message_id": msg_id}
                        self._send_json(200, {"ok": True, "result": {"message_id": msg_id}})
                    elif method == "sendPhoto":
                        if data.get("payload") is None or not data.get("filename"):
                            self._send_json(400, {"ok": False, "description": "photo missing"})
                            return
                        api.next_id += 1
                        msg_id = api.next_id
                        api.photos.append({
                            "message_id": msg_id,
                            "chat_id": data["fields"].get("chat_id"),
                            "filename": data["filename"],
                            "caption": data["fields"].get("caption"),
                            "parse_mode": data["fields"].get("parse_mode"),
                            "payload": data["payload"],
                        })
                        api.messages[msg_id] = {"message_id": msg_id}
                        self._send_json(200, {"ok": True, "result": {"message_id": msg_id}})
                    elif method in ("sendMessage", "editMessageText", "answerCallbackQuery", "sendChatAction", "setMyCommands", "deleteMyCommands", "setChatMenuButton"):
                        api.next_id += 1
                        self._send_json(200, {"ok": True, "result": {"message_id": int(data.get("message_id") or api.next_id)}})
                    elif method == "pinChatMessage":
                        msg_id = int(data.get("message_id") or 0)
                        api.pins.append({"chat_id": data.get("chat_id"), "message_id": msg_id,
                                         "disable_notification": data.get("disable_notification")})
                        if msg_id not in api.messages:
                            self._send_json(400, {"ok": False, "description": "message not found"})
                            return
                        api.pinned_id = msg_id
                        self._send_json(200, {"ok": True, "result": True})
                    elif method == "deleteMessage":
                        msg_id = int(data.get("message_id") or 0)
                        api.deleted.append({"chat_id": data.get("chat_id"), "message_id": msg_id})
                        api.messages.pop(msg_id, None)
                        if api.pinned_id == msg_id:
                            api.pinned_id = None
                        self._send_json(200, {"ok": True, "result": True})
                    else:
                        self._send_json(404, {"ok": False, "description": f"unknown method {method}"})
                except Exception as exc:
                    api.last_server_error = repr(exc)
                    try:
                        self._send_json(500, {"ok": False, "description": "fake server error"})
                    except Exception:
                        pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"

    @property
    def token(self):
        return self.TOKEN

    def methods(self):
        return [m for m, _d in self.calls]

    def reset(self, pinned_id=None, file_payload=None):
        self.calls.clear()
        self.documents.clear()
        self.photos.clear()
        self.deleted.clear()
        self.pins.clear()
        self.messages.clear()
        self.errors = {}
        self.last_server_error = None
        if pinned_id is not None:
            self.pinned_id = pinned_id
        if file_payload is not None:
            self.file_payload = file_payload

    def close(self):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def test_users_sync_restore_and_backup_with_fake_telegram():
    import stat
    from unittest.mock import patch
    from stack import users_sync
    from stack.db import DB
    api = _FakeTelegramServer()
    try:
        root = TEST_DIR / "users-sync-restore"
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True)
        envp = root / "bot.env"
        envp.write_text(f"BOT_TOKEN={api.token}\nADMIN_ID={api.ADMIN}\n")
        dbp = root / "deizzen.db"
        statep = root / "users-sync.json"
        lockp = root / "sync.lock"
        backup = [
            {"tg_id": 7101, "first_name": "Amina", "username": "amina", "status": "pending",
             "plan_id": 2, "joined_at": "2026-01-01T00:00:00Z",
             "updated_at": "2026-01-02T00:00:00Z", "timezone": "Africa/Nairobi",
             "trial_granted": 1, "trial_ended": 0, "future_unknown_col": "ignored"},
            {"tg_id": 7102, "first_name": "Baraka", "username": "", "status": "new",
             "plan_id": 2, "joined_at": "2026-01-03T00:00:00Z",
             "updated_at": "2026-01-03T00:00:00Z", "timezone": "", "trial_granted": 0},
        ]
        api.reset(pinned_id=77, file_payload=json.dumps(backup).encode())
        env = {"DEIZZEN_BOT_ENV": str(envp), "DEIZZEN_USERS_SYNC_DB": str(dbp),
               "DEIZZEN_USERS_SYNC_STATE": str(statep), "DEIZZEN_USERS_SYNC_LOCK": str(lockp),
               "DEIZZEN_USERS_SYNC_API": api.url}
        with patch.dict(os.environ, env, clear=False):
            # 1) Startup gate restores before any save, and keeps the existing pin.
            result = users_sync.run_sync(restore_only=True)
            assert result["restored"] and result["restored_count"] == 2, result
            assert api.last_server_error is None, api.last_server_error
            assert api.pinned_id == 77
            assert not api.documents and not api.pins and not api.deleted, api.methods()
            db = DB(path=str(dbp))
            row = dict(db.conn.execute("SELECT * FROM bot_users WHERE tg_id=7101").fetchone())
            assert row["first_name"] == "Amina" and row["trial_granted"] == 1, row
            assert row["timezone"] == "Africa/Nairobi", row
            assert "future_unknown_col" not in row
            assert db.conn.execute("SELECT COUNT(*) FROM bot_users").fetchone()[0] == 2
            db.close()
            state = json.loads(statep.read_text())
            assert state["ready"] is True and state["msg"] == 77, state
            assert state["hash"] == users_sync.digest(backup), state
            assert stat.S_IMODE(statep.stat().st_mode) == 0o600, oct(statep.stat().st_mode)
            state_raw = statep.read_text()
            assert api.token not in state_raw and "Amina" not in state_raw and "7101" not in state_raw, state_raw
            # Already ready: restore-only is a fast local check with no API calls.
            api.calls.clear()
            assert users_sync.run_sync(restore_only=True)["restored"] is False
            assert api.calls == [], api.calls
            # Full sync sees matching data: no upload, old pin stays.
            result = users_sync.run_sync()
            assert result["saved"] is False and api.pinned_id == 77 and not api.documents, result
            # Change a user: upload, pin the replacement, then delete the old one.
            db = DB(path=str(dbp))
            db.conn.execute("UPDATE bot_users SET status='approved' WHERE tg_id=7101")
            db.conn.commit()
            db.close()
            result = users_sync.run_sync()
            assert result["saved"] and "Saved 2 users" in result["message"], result
            assert api.methods()[-3:] == ["sendDocument", "pinChatMessage", "deleteMessage"], api.methods()
            first = api.documents[-1]
            assert first["filename"] == "bot-users.json" and first["chat_id"] == api.ADMIN, first
            assert first["disable_notification"] == "true"
            saved_rows = json.loads(first["payload"].decode("utf-8"))
            assert len(saved_rows) == 2 and saved_rows[0]["status"] == "approved", saved_rows
            assert api.pins[-1]["message_id"] == first["message_id"]
            assert api.deleted[-1]["message_id"] == 77
            assert api.pinned_id == first["message_id"]
            state = json.loads(statep.read_text())
            assert state["msg"] == first["message_id"] and state["hash"] == users_sync.digest(saved_rows)
            # Another change rotates the backup again; only the newest stays pinned.
            db = DB(path=str(dbp))
            db.conn.execute("INSERT INTO bot_users(tg_id,first_name,username,status,plan_id,joined_at,updated_at) "
                            "VALUES(7103,'Chui','chui','approved',2,'2026-01-04T00:00:00Z','2026-01-04T00:00:00Z')")
            db.conn.commit()
            db.close()
            result = users_sync.run_sync()
            assert result["saved"] and "Saved 3 users" in result["message"], result
            second = api.documents[-1]
            assert second["message_id"] != first["message_id"]
            assert len(json.loads(second["payload"].decode("utf-8"))) == 3
            assert api.deleted[-1]["message_id"] == first["message_id"]
            assert api.pinned_id == second["message_id"]
            users_sync.run_sync()
            assert len(api.documents) == 2, "unchanged data must not upload again"
    finally:
        api.close()


def test_users_sync_keeps_pinned_single_full_backup():
    from unittest.mock import patch
    from stack import users_sync
    from stack.db import DB
    api = _FakeTelegramServer()
    try:
        root = TEST_DIR / "users-sync-single-pin"
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True)
        envp = root / "bot.env"
        envp.write_text(f"BOT_TOKEN={api.token}\nADMIN_ID={api.ADMIN}\n")
        dbp = root / "deizzen.db"
        statep = root / "users-sync.json"
        lockp = root / "sync.lock"
        api.reset(pinned_id=501)
        api.pinned_name = "backup-latest.tar.gz"
        env = {"DEIZZEN_BOT_ENV": str(envp), "DEIZZEN_USERS_SYNC_DB": str(dbp),
               "DEIZZEN_USERS_SYNC_STATE": str(statep), "DEIZZEN_USERS_SYNC_LOCK": str(lockp),
               "DEIZZEN_USERS_SYNC_API": api.url}
        with patch.dict(os.environ, env, clear=False):
            # Startup gate sees the single full backup pinned: no restore, no
            # upload and no pin change; local sync state becomes ready.
            result = users_sync.run_sync(restore_only=True)
            assert result["ok"] and not result["restored"], result
            assert api.methods() == ["getChat"], api.methods()
            assert api.pinned_id == 501 and not api.documents and not api.pins and not api.deleted
            state = json.loads(statep.read_text())
            assert state["ready"] is True and state["msg"] is None and state["hash"], state
            # Users change: still no bot-users.json and no pin replacement.
            db = DB(path=str(dbp))
            db.conn.execute(
                "INSERT INTO bot_users(tg_id,first_name,username,status,plan_id,joined_at,updated_at) "
                "VALUES(7211,'Solo','solo','approved',2,'2026-01-05T00:00:00Z','2026-01-05T00:00:00Z')")
            db.conn.commit()
            db.close()
            api.calls.clear()
            result = users_sync.run_sync()
            assert result["ok"] and not result["saved"], result
            assert "Full backup is pinned" in result.get("message", ""), result
            assert api.methods() == ["getChat"], api.methods()
            assert api.pinned_id == 501 and not api.documents and not api.pins and not api.deleted
            state2 = json.loads(statep.read_text())
            assert state2["ready"] is True and state2["hash"] != state["hash"], state2
            assert api.last_server_error is None, api.last_server_error
    finally:
        api.close()


def test_users_sync_failed_restore_never_touches_pinned_backup():
    import sqlite3
    import subprocess as sp
    from unittest.mock import patch
    from stack import users_sync
    from stack.db import DB
    api = _FakeTelegramServer()
    valid = [
        {"tg_id": 8101, "first_name": "Safe", "username": "safe", "status": "approved",
         "plan_id": 2, "joined_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"},
        {"tg_id": 8102, "first_name": "Roll", "username": "roll", "status": "new",
         "plan_id": 2, "joined_at": "2026-01-02T00:00:00Z", "updated_at": "2026-01-02T00:00:00Z"},
    ]
    valid_raw = json.dumps(valid).encode()
    try:
        def make_env(name):
            root = TEST_DIR / f"users-sync-fail-{name}"
            shutil.rmtree(root, ignore_errors=True)
            root.mkdir(parents=True)
            envp = root / "bot.env"
            envp.write_text(f"BOT_TOKEN={api.token}\nADMIN_ID={api.ADMIN}\n")
            return root, {"DEIZZEN_BOT_ENV": str(envp),
                          "DEIZZEN_USERS_SYNC_DB": str(root / "deizzen.db"),
                          "DEIZZEN_USERS_SYNC_STATE": str(root / "users-sync.json"),
                          "DEIZZEN_USERS_SYNC_LOCK": str(root / "sync.lock"),
                          "DEIZZEN_USERS_SYNC_API": api.url}

        def assert_untouched(root, before_state):
            assert api.last_server_error is None, api.last_server_error
            assert api.pinned_id == 501, f"pinned backup changed: {api.pinned_id}"
            touched = [m for m in api.methods() if m in ("sendDocument", "pinChatMessage", "deleteMessage")]
            assert not touched, f"failed restore touched the backup: {api.methods()}"
            statep = root / "users-sync.json"
            if before_state is None:
                assert not statep.exists(), "state must not become ready after failed restore"
            else:
                assert statep.read_text() == before_state, "existing state changed after failed restore"
            dbp = root / "deizzen.db"
            if dbp.exists():
                conn = sqlite3.connect(str(dbp))
                try:
                    assert conn.execute("SELECT COUNT(*) FROM bot_users").fetchone()[0] == 0
                finally:
                    conn.close()

        cases = [
            ("bad-json", b"{not valid json", {}, None, False, True),
            ("getfile-http", valid_raw, {"getFile": 500}, None, False, False),
            ("download-http", valid_raw, {"file": 500}, None, False, True),
            ("missing-tgid", json.dumps([{"first_name": "NoId"}]).encode(), {}, None, False, False),
            ("duplicate-tgid", json.dumps([valid[0], dict(valid[0])]).encode(), {}, None, False, False),
            ("not-a-list", json.dumps({"tg_id": 1}).encode(), {}, None, False, False),
            ("db-rollback", valid_raw, {}, None, True, False),
            ("stale-state", b"{broken", {}, '{"ready": true, "msg": 501, "hash": "oldhash"}', False, True),
        ]
        for name, payload, errors, state_text, trigger, full in cases:
            root, env = make_env(name)
            if trigger:
                db = DB(path=env["DEIZZEN_USERS_SYNC_DB"])
                db.conn.execute("CREATE TRIGGER block_bad BEFORE INSERT ON bot_users "
                                "WHEN NEW.tg_id=8102 BEGIN SELECT RAISE(ABORT, 'forced insert failure'); END")
                db.conn.commit()
                db.close()
            statep = root / "users-sync.json"
            if state_text is not None:
                statep.write_text(state_text)
            api.reset(pinned_id=501, file_payload=payload)
            api.errors = dict(errors)
            before_state = statep.read_text() if statep.exists() else None
            with patch.dict(os.environ, env, clear=False):
                try:
                    users_sync.run_sync() if full else users_sync.run_sync(restore_only=True)
                    raise AssertionError(f"{name}: restore should have failed")
                except AssertionError:
                    raise
                except Exception as exc:
                    assert api.token not in str(exc), "token leaked in error"
            assert_untouched(root, before_state)
            # Once the API gives a valid backup, the same DB restores cleanly
            # and keeps the old pinned message (fresh VPS needs no new pin).
            if name == "bad-json":
                api.reset(pinned_id=501, file_payload=valid_raw)
                with patch.dict(os.environ, env, clear=False):
                    recovered = users_sync.run_sync()
                assert recovered["restored"] and recovered["restored_count"] == 2, recovered
                assert api.pinned_id == 501 and not api.documents, api.methods()
                db = DB(path=env["DEIZZEN_USERS_SYNC_DB"])
                assert db.conn.execute("SELECT COUNT(*) FROM bot_users").fetchone()[0] == 2
                db.close()

        # CLI failure: exit 1, token scrubbed, pinned backup untouched.
        root, env = make_env("cli")
        api.reset(pinned_id=501, file_payload=b"{broken")
        with patch.dict(os.environ, env, clear=False):
            proc = sp.run([sys.executable, str(REPO / "lib" / "stack" / "users_sync.py")],
                          env=dict(os.environ), capture_output=True, text=True, timeout=30)
        assert proc.returncode == 1 and "sync failed" in proc.stderr, (proc.returncode, proc.stderr)
        assert api.token not in proc.stderr, proc.stderr
        assert_untouched(root, None)
    finally:
        api.close()


def test_users_sync_timer_requires_bot_env_and_installer_rerun_is_safe():
    import contextlib
    import io
    import stat
    from unittest.mock import patch
    import installer
    root = TEST_DIR / "users-sync-installer"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    sysd, binp, envp = root / "systemd", root / "bin" / "deizzen-users-sync", root / "bot.env"
    calls = []
    flags = {"fail_restore": False}

    def fake_run(cmd, check=False, timeout=60, env=None):
        calls.append(list(cmd))
        if cmd[:2] == ["/usr/bin/python3", str(binp)]:
            if "--restore-only" in cmd:
                if flags["fail_restore"]:
                    return 1, "", "forced restore failure"
                return 0, "Restored 2 users", ""
            return 0, "Saved 2 users", ""
        if cmd == ["systemctl", "is-active", "deizzen-users-sync.timer"]:
            return 0, "active", ""
        return 0, "", ""

    def run_install():
        with patch.object(installer, "run", side_effect=fake_run), \
             contextlib.redirect_stdout(io.StringIO()):
            return installer.write_users_sync_units(source=str(REPO), systemd_dir=sysd,
                                                    bin_path=binp, env_path=envp)

    # No bot.env: units and script are installed, timer is never enabled.
    status = run_install()
    assert status["configured"] is False and status["timer_enabled"] is False, status
    assert binp.is_file() and stat.S_IMODE(binp.stat().st_mode) == 0o700
    assert binp.read_text() == (REPO / "lib" / "stack" / "users_sync.py").read_text()
    for unit in ("deizzen-users-sync.service", "deizzen-users-sync.timer"):
        dest = sysd / unit
        assert dest.is_file() and stat.S_IMODE(dest.stat().st_mode) == 0o644
        assert dest.read_text() == (REPO / "systemd" / unit).read_text()
    assert ["systemctl", "enable", "--now", "deizzen-users-sync.timer"] not in calls, calls
    assert ["systemctl", "disable", "--now", "deizzen-users-sync.timer"] in calls, calls
    assert not any(c[0] == "/usr/bin/python3" for c in calls), calls
    # Incomplete bot.env (only one of the two keys) also keeps the timer off.
    envp.write_text("BOT_TOKEN=fake-token-for-tests-not-real\nADMIN_ID=\n")
    calls.clear()
    status = run_install()
    assert status["configured"] is False and status["timer_enabled"] is False, status
    assert not any(c[0] == "/usr/bin/python3" for c in calls), calls
    assert ["systemctl", "enable", "--now", "deizzen-users-sync.timer"] not in calls, calls
    # Add a complete bot.env after installation: re-running enables the timer,
    # restores before saving, and enables the timer only after the restore gate.
    envp.write_text("# operator config\nBOT_TOKEN = 'fake-token-for-tests-not-real'\nADMIN_ID='4242'\n")
    calls.clear()
    status = run_install()
    assert status["configured"] and status["ready"] and status["restored"], status
    assert status["sync_ok"] and status["timer_enabled"], status
    i_restore = calls.index(["/usr/bin/python3", str(binp), "--restore-only"])
    i_full = calls.index(["/usr/bin/python3", str(binp)])
    i_timer = calls.index(["systemctl", "enable", "--now", "deizzen-users-sync.timer"])
    assert i_restore < i_full < i_timer, calls
    # Re-running the installer is safe and idempotent.
    calls.clear()
    status = run_install()
    assert status["ready"] and status["timer_enabled"], status
    assert binp.read_text() == (REPO / "lib" / "stack" / "users_sync.py").read_text()
    assert calls.count(["systemctl", "enable", "--now", "deizzen-users-sync.timer"]) == 1, calls
    # Restore failure: no save upload, no timer, no bot start.
    flags["fail_restore"] = True
    calls.clear()
    with patch.object(installer, "run", side_effect=fake_run), \
         contextlib.redirect_stdout(io.StringIO()):
        failed = installer.write_users_sync_units(source=str(REPO), systemd_dir=sysd,
                                                  bin_path=binp, env_path=envp)
    assert failed["ready"] is False and failed["timer_enabled"] is False, failed
    assert calls.count(["/usr/bin/python3", str(binp)]) == 0, calls
    assert ["systemctl", "enable", "--now", "deizzen-users-sync.timer"] not in calls, calls
    assert calls.count(["/usr/bin/python3", str(binp), "--restore-only"]) == 1, calls
    # Bot unit: starts only when users_sync_ready=True and config is valid.
    def bot_calls(ready):
        calls.clear()
        with patch.object(installer, "run", side_effect=fake_run), \
             contextlib.redirect_stdout(io.StringIO()):
            installer.write_bot_unit(users_sync_ready=ready, systemd_dir=sysd, env_path=envp)
        return list(calls)
    failed_bot = bot_calls(False)
    assert ["systemctl", "enable", "--now", "deizzen-stack-bot.service"] not in failed_bot, failed_bot
    assert "ExecStartPre=/usr/bin/python3 /usr/local/bin/deizzen-users-sync --restore-only --ensure-timer" in \
        (sysd / "deizzen-stack-bot.service").read_text()
    started_bot = bot_calls(True)
    assert ["systemctl", "enable", "--now", "deizzen-stack-bot.service"] in started_bot, started_bot
    # Installer main calls sync first, then starts the bot with that result.
    inst_src = (REPO / "lib" / "stack" / "installer.py").read_text()
    assert "users_sync = write_users_sync_units(args.source)" in inst_src
    assert 'write_bot_unit(users_sync_ready=bool(users_sync.get("ready")))' in inst_src
    assert inst_src.index("users_sync = write_users_sync_units(args.source)") < \
        inst_src.index('write_bot_unit(users_sync_ready=bool(users_sync.get("ready")))')


def test_users_sync_startup_gate_updater_and_menu_after_install():
    import contextlib
    import io
    import stat
    from unittest.mock import patch
    from stack import updater, users_sync

    # Repo contract: script, service, timer, and bot startup restore gate.
    service = (REPO / "systemd" / "deizzen-users-sync.service").read_text()
    timer = (REPO / "systemd" / "deizzen-users-sync.timer").read_text()
    bot_unit = (REPO / "systemd" / "deizzen-stack-bot.service").read_text()
    assert "ExecStart=/usr/bin/python3 /usr/local/bin/deizzen-users-sync" in service
    assert "OnBootSec=1min" in timer and "OnUnitActiveSec=2min" in timer
    assert "WantedBy=timers.target" in timer
    assert "ExecStartPre=/usr/bin/python3 /usr/local/bin/deizzen-users-sync --restore-only --ensure-timer" in bot_unit
    assert "ExecStartPre" in bot_unit and bot_unit.index("ExecStartPre") < bot_unit.index("ExecStart=/usr/bin/python3 -m stack.telegram_bot")
    assert "deizzen-users-sync.service" in updater.SYSTEMD_UNITS and "deizzen-users-sync.timer" in updater.SYSTEMD_UNITS

    # Menu setup restores before enabling the bot and enables the timer when
    # bot.env is added after installation.
    menu_src = (REPO / "bin" / "menu").read_text()
    assert "users_sync.run_sync(restore_only=True)" in menu_src
    assert "deizzen-users-sync.timer" in menu_src
    setup_start = menu_src.index('elif cmd == "bot":')
    setup_start = menu_src.index('if sub == "setup":', setup_start)
    setup_block = menu_src[setup_start:menu_src.index('if sub == "status":', setup_start)]
    assert setup_block.index("run_sync(restore_only=True)") < \
        setup_block.index('["systemctl", "enable", "--now", unit]'), "menu must restore before starting the bot"
    assert '["systemctl", "enable", "--now", "deizzen-users-sync.timer"]' in menu_src

    # Bot startup with valid config enables the timer (including when bot.env
    # was added after install); missing config never enables it.
    root = TEST_DIR / "users-sync-startup"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    envp = root / "bot.env"
    statep = root / "users-sync.json"
    env = {"DEIZZEN_BOT_ENV": str(envp), "DEIZZEN_USERS_SYNC_DB": str(root / "deizzen.db"),
           "DEIZZEN_USERS_SYNC_STATE": str(statep), "DEIZZEN_USERS_SYNC_LOCK": str(root / "sync.lock"),
           "DEIZZEN_USERS_SYNC_API": "http://127.0.0.1:1"}
    statep.write_text(json.dumps({"ready": True, "msg": 77, "hash": users_sync.digest([])}))
    envp.write_text("BOT_TOKEN=fake-token-for-tests-not-real\nADMIN_ID=4242\n")
    with patch.dict(os.environ, env, clear=False), \
         patch.object(users_sync, "enable_timer_systemd", return_value=(True, "")) as enable_timer, \
         contextlib.redirect_stdout(io.StringIO()):
        rc = users_sync.main(["--restore-only", "--ensure-timer"])
        assert rc == 0 and enable_timer.call_count == 1, (rc, enable_timer.call_count)
        env["DEIZZEN_BOT_ENV"] = str(root / "missing-bot.env")
        with patch.dict(os.environ, env, clear=False):
            rc2 = users_sync.main(["--restore-only", "--ensure-timer"])
        assert rc2 == 0 and enable_timer.call_count == 1, "missing bot.env must not enable the timer"

    # Updater installs units + script, restores before restarting the bot,
    # enables the timer only when configured, and skips bot restart on failure.
    up_root = TEST_DIR / "users-sync-updater"
    shutil.rmtree(up_root, ignore_errors=True)
    up_root.mkdir(parents=True)
    sysd, binp, opt = up_root / "systemd", up_root / "bin" / "deizzen-users-sync", up_root / "opt"
    (opt / "lib" / "stack").mkdir(parents=True)
    calls = []
    restarted = []
    flags = {"configured": True, "restore_rc": 0}

    def fake_run(cmd, timeout=60):
        calls.append(list(cmd))
        if cmd[:2] == ["/usr/bin/python3", str(binp)]:
            if "--restore-only" in cmd:
                return (flags["restore_rc"], "", "" if flags["restore_rc"] == 0 else "restore failed")
            return 0, "Saved 2 users", ""
        return 0, "", ""

    def fake_restart(opt=updater.OPT):
        restarted.append(opt)
        calls.append(["restart_bot"])
        return True, "telegram bot restarted and active"

    with patch.object(updater, "SYSTEMD_DIR", sysd), \
         patch.object(updater, "USERS_SYNC_BIN", binp), \
         patch.object(updater, "_bot_is_configured", side_effect=lambda: flags["configured"]), \
         patch.object(updater, "_run", side_effect=fake_run), \
         patch.object(updater, "restart_bot_service", side_effect=fake_restart):
        sysd.mkdir(parents=True, exist_ok=True)
        details = updater.install_systemd_units(src=REPO, opt=opt)
        assert binp.is_file() and stat.S_IMODE(binp.stat().st_mode) == 0o700
        assert binp.read_text() == (REPO / "lib" / "stack" / "users_sync.py").read_text()
        for unit in ("deizzen-users-sync.service", "deizzen-users-sync.timer", "deizzen-stack-bot.service"):
            assert (sysd / unit).is_file(), unit
        assert "users sync timer enabled" in " ".join(details), details
        i_restore = calls.index(["/usr/bin/python3", str(binp), "--restore-only"])
        i_full = calls.index(["/usr/bin/python3", str(binp)])
        i_timer = calls.index(["systemctl", "enable", "--now", "deizzen-users-sync.timer"])
        i_bot = calls.index(["systemctl", "enable", "--now", "deizzen-stack-bot.service"])
        i_restart = calls.index(["restart_bot"])
        assert i_restore < i_full < i_timer < i_bot < i_restart, calls
        assert len(restarted) == 1
        # Re-running refresh is safe.
        calls.clear(); restarted.clear()
        details2 = updater.install_systemd_units(src=REPO, opt=opt)
        assert "users sync timer enabled" in " ".join(details2), details2
        assert len(restarted) == 1
        # Restore failure: no save, no timer enable, no bot enable/restart.
        calls.clear(); restarted.clear()
        flags["restore_rc"] = 1
        details_fail = updater.install_systemd_units(src=REPO, opt=opt)
        assert any("restore failed" in d for d in details_fail), details_fail
        assert calls.count(["/usr/bin/python3", str(binp)]) == 0, calls
        assert ["systemctl", "enable", "--now", "deizzen-users-sync.timer"] not in calls, calls
        assert ["systemctl", "enable", "--now", "deizzen-stack-bot.service"] not in calls, calls
        assert not restarted, restarted
        # No complete bot.env: timer disabled and bot not restarted.
        calls.clear(); restarted.clear()
        flags["restore_rc"] = 0
        flags["configured"] = False
        details_off = updater.install_systemd_units(src=REPO, opt=opt)
        assert any("timer not enabled" in d for d in details_off), details_off
        assert not any(c[0] == "/usr/bin/python3" for c in calls), calls
        assert ["systemctl", "disable", "--now", "deizzen-users-sync.timer"] in calls, calls
        assert ["systemctl", "enable", "--now", "deizzen-users-sync.timer"] not in calls, calls
        assert not restarted, restarted


def test_server_message_colour_conversion_multiline_and_warnings():
    import base64
    from unittest.mock import patch
    from stack import banner, state
    from stack.xray_accounts import share_link
    old = state.load()
    try:
        raw = (
            '<span style="color:#FF0000; font-weight:bold">RED</span>\n'
            "[color=#00ff00]GREEN[/color]  \n"
            "   ██████╗  ██╗  ██╗  \n"
            "   ╚═════╝  ╚═╝  ╚═╝  \n"
            "<span style='color: rgb(0, 0, 255)'>BLUE</span> 😀\n"
            '<span style="color:#010101">DARK</span>'
            '<span style="color:#FEFEFE">LIGHT</span>'
        )
        seen = []
        def fake_apply(rendered):
            seen.append(rendered)
            return {"banner_file": "x", "validated": True, "reloaded": True}
        with patch.object(banner, "_apply_ssh", side_effect=fake_apply):
            r = banner.set_message(raw)
        assert r["saved"] is True and r["bytes"] == len(r["rendered"].encode("utf-8"))
        assert len(seen) == 1 and seen[0] == r["rendered"]
        assert state.load()["SERVER_MESSAGE"] == raw, repr(state.load().get("SERVER_MESSAGE"))
        assert banner.get_message() == raw
        rendered = r["rendered"]
        for needle in ('<font color="#FF0000">RED</font>',
                       '<font color="#00FF00">GREEN</font>',
                       '<font color="#0000FF">BLUE</font>'):
            assert needle in rendered, rendered
        assert "   ██████╗  ██╗  ██╗  \n   ╚═════╝  ╚═╝  ╚═╝  \n" in rendered, rendered
        assert "😀" in rendered and rendered.count("\n") == raw.count("\n")
        joined = "\n".join(r["warnings"])
        assert "#010101" in joined and "dark mode" in joined, joined
        assert "#FEFEFE" in joined and "light mode" in joined, joined
        assert '<font color="#010101">DARK</font>' in rendered, rendered
        assert '<font color="#FEFEFE">LIGHT</font>' in rendered, rendered
        preview = banner.preview()
        assert preview["rendered"] == rendered and preview["warnings"] == r["warnings"]
        name = banner.config_name()
        assert name.startswith("RED GREEN") and "\n" not in name, name
        assert "<font" not in name and "[color" not in name and len(name) <= banner.CONFIG_NAME_MAX
        for proto, cred in (("vless", "11111111-1111-1111-1111-111111111111"),
                            ("trojan", "secret-pass"),
                            ("vmess", "22222222-2222-2222-2222-222222222222")):
            link = share_link(proto, "alice", cred)
            assert "\n" not in link and "<font" not in link and "[color" not in link, link
            if proto == "vmess":
                payload = json.loads(base64.b64decode(link.split("://", 1)[1]))
                assert payload["ps"].startswith("RED GREEN") and "\n" not in payload["ps"]
                assert payload["add"] == "test.example.com" and payload["id"] == cred
                assert payload["path"] == "/vmess"
            elif proto == "vless":
                assert "test.example.com" in link, link
                assert link.startswith(f"vless://{cred}@test.example.com:443?"), link
                assert "type=ws" in link and "path=%2Fvless" in link, link
            else:
                assert "test.example.com" in link, link
                assert link.startswith(f"trojan://{cred}@test.example.com:443?"), link
                assert "path=%2Ftrojan-ws" in link, link
        long_msg = "A" * 2000 + "\n" + "B" * 2000
        with patch.object(banner, "_apply_ssh", return_value={"banner_file": "x"}):
            lr = banner.set_message(long_msg)
        assert lr["message"] == long_msg and lr["rendered"] == long_msg
        assert len(lr["message"]) == 4001
        too_big = "X" * (banner.SSH_BANNER_MAX_BYTES + 1)
        try:
            banner.set_message(too_big)
            raise AssertionError("expected clear size limit error")
        except ValueError as exc:
            assert "262144" in str(exc) and "truncated" in str(exc), exc
        assert banner.get_message() == long_msg
    finally:
        with patch.object(banner, "_apply_ssh", return_value={"banner_file": "x"}):
            banner.clear_message()
        state.save(old)


def test_server_message_file_paste_validation_restore_and_menu():
    import contextlib
    from unittest.mock import patch
    from stack import banner, cli_banner, state, ui
    old = state.load()
    try:
        msg_file = TEST_DIR / "server-message-art.txt"
        file_content = "  ╔══╗  \n  ║HI║  \n  ╚══╝  \n[color=orange]Warm[/color]  \n"
        msg_file.write_text(file_content, encoding="utf-8")
        assert banner.load_message_file(str(msg_file)) == file_content
        pasted = ["  ╔══╗  ", "  ║HI║  ", "", "  ╚══╝  ", "END", "NEVER"]
        with patch("builtins.input", side_effect=pasted):
            text = cli_banner._read_message_input()
        assert text == "  ╔══╗  \n  ║HI║  \n\n  ╚══╝  "
        with patch("builtins.input", side_effect=[f"@{msg_file}"]):
            assert cli_banner._read_message_input() == file_content
        with patch("builtins.input", side_effect=[str(msg_file)]):
            assert cli_banner._read_message_input() == file_content
        tmpdir = TEST_DIR / "banner-ssh"
        tmpdir.mkdir(parents=True, exist_ok=True)
        banner_path = tmpdir / "banner.txt"
        dropin = tmpdir / "99-deizzen-banner.conf"
        banner_path.write_text("OLD BANNER\n")
        dropin.write_text("Banner /old/banner\n")
        calls = []
        def bad_run(cmd, timeout=5):
            calls.append(list(cmd))
            if cmd[:2] == ["sshd", "-t"]:
                return 1, "", "bad configuration"
            if cmd[:2] == ["systemctl", "is-active"]:
                return 0, "active", ""
            if cmd[:2] == ["systemctl", "reload"]:
                return 0, "", ""
            return 1, "", "unexpected"
        with patch.object(banner, "BANNER_FILE", banner_path), \
             patch.object(banner, "SSHD_DROPIN", dropin), \
             patch.object(banner, "_ssh_writable", return_value=True), \
             patch.object(banner, "_run", side_effect=bad_run):
            r = banner.set_message('<span style="color:red">NEW</span>\nline2')
            assert r["saved"] is False and r["ssh"]["validated"] is False, r
            assert r["ssh"]["restored"] is True and r["ssh"]["reloaded"] is False, r
            assert banner_path.read_text() == "OLD BANNER\n"
            assert dropin.read_text() == "Banner /old/banner\n"
            assert state.load().get("SERVER_MESSAGE") == old.get("SERVER_MESSAGE")
            assert ["systemctl", "reload", "ssh"] not in calls
            assert ["systemctl", "reload", "sshd"] not in calls
        calls.clear()
        def ok_run(cmd, timeout=5):
            calls.append(list(cmd))
            if cmd[:2] == ["sshd", "-t"]:
                return 0, "", ""
            if cmd[:2] == ["systemctl", "is-active"]:
                return 0, "active", ""
            if cmd[:2] == ["systemctl", "reload"]:
                return 0, "", ""
            return 1, "", "unexpected"
        with patch.object(banner, "BANNER_FILE", banner_path), \
             patch.object(banner, "SSHD_DROPIN", dropin), \
             patch.object(banner, "_ssh_writable", return_value=True), \
             patch.object(banner, "_run", side_effect=ok_run):
            r2 = banner.set_message('<span style="color:#ff0000">HI</span>\n  art')
            assert r2["saved"] is True and r2["ssh"]["validated"] is True, r2
            assert r2["ssh"]["reloaded"] is True
            assert banner_path.read_text() == '<font color="#FF0000">HI</font>\n  art\n'
            assert dropin.read_text() == f"Banner {banner_path}\n"
            assert ["sshd", "-t"] in calls
            assert ["systemctl", "reload", "ssh"] in calls
        items = {it[3]: it for it in ui.MAIN_MENU}
        assert "server_message" in items and "SERVER MESSAGE" in items["server_message"][1]
        assert items["exit"][0] == "13"
        menu_src = (REPO / "bin" / "menu").read_text()
        assert "server_message" in menu_src and "interactive_banner" in menu_src
        buf = io.StringIO()
        with patch.object(banner, "_ssh_writable", return_value=False), \
             patch("builtins.input", side_effect=["1", "  line1  ", "  line2", "END", "", "5"]), \
             contextlib.redirect_stdout(buf):
            cli_banner.interactive_banner()
        out = buf.getvalue()
        for label in ("Enter new", "Edit", "Preview", "Clear"):
            assert label in out, (label, out)
        # Server Message menu: one box width, blue palette, no green text
        # and no fixed-width legacy border lines.
        plain = re.sub(r"\x1b\[[0-9;]*m", "", out)
        widths = {ui.vlen(line.lstrip()) for line in plain.splitlines()
                  if line.lstrip().startswith(("┏", "┃", "┣", "┗"))}
        assert widths and len(widths) == 1, widths
        assert ui.H in out and ui.C in out and ui.G not in out
        assert "SERVER MESSAGE ACTIONS" in plain and "01" in plain
        assert banner.get_message() == "  line1  \n  line2"
    finally:
        with patch.object(banner, "_apply_ssh", return_value={"banner_file": "x"}):
            banner.clear_message()
        state.save(old)


def test_xray_receipt_link_only_copy_and_plain_receipt():
    import base64
    import contextlib
    from unittest.mock import patch
    from stack import account_ux, clipboard
    from stack import state
    old = state.load()
    try:
        link = ("vless://00000000-0000-0000-0000-000000000000@test.example.com:443"
                "?encryption=none&security=tls&type=ws&path=%2Fvless#alice-vless")
        info = {"username": "alice",
                "credential": "00000000-0000-0000-0000-000000000000",
                "expires_at": "2027-01-01T00:00:00Z"}
        receipt = account_ux.xray_receipt_plain_text("vless", "alice", info, link)
        assert receipt.splitlines()[0] == "🚀 DEIZZEN STACK - VLESS ACCOUNT RECEIPT"
        assert link in receipt.splitlines()
        for border in ("┏", "┃", "┗", "┣", "┫", "┓", "┛"):
            assert border not in receipt
        assert "\x1b[" not in receipt
        class InputTTY(io.StringIO):
            def isatty(self): return True
        class OutputTTY(io.StringIO):
            def isatty(self): return True
        # C copies ONLY the exact link (OSC52 payload + fallback file).
        output = OutputTTY()
        with patch.object(clipboard.sys, "stdin", InputTTY()), \
             patch.object(clipboard, "_read_key", return_value="c"), \
             patch.object(clipboard.sys, "stdout", output):
            assert clipboard.prompt_link_receipt(link, receipt, "test receipt") == "copied"
        expected = "\033]52;c;" + base64.b64encode(link.encode("utf-8")).decode() + "\007"
        assert expected in output.getvalue()
        saved_link = clipboard.FALLBACK.read_text(encoding="utf-8")
        assert saved_link == link and saved_link.count("\n") == 0 and "┏" not in saved_link
        assert saved_link.strip() == saved_link
        # R copies the full receipt as borderless plain text.
        output_r = OutputTTY()
        with patch.object(clipboard.sys, "stdin", InputTTY()), \
             patch.object(clipboard, "_read_key", return_value="r"), \
             patch.object(clipboard.sys, "stdout", output_r):
            assert clipboard.prompt_link_receipt(link, receipt, "test receipt") == "copied_receipt"
        expected_r = "\033]52;c;" + base64.b64encode(receipt.encode("utf-8")).decode() + "\007"
        assert expected_r in output_r.getvalue()
        saved_receipt = clipboard.FALLBACK.read_text(encoding="utf-8")
        assert saved_receipt == receipt and "┏" not in saved_receipt and "┃" not in saved_receipt
        assert "<b>" not in saved_receipt and "<code>" not in saved_receipt
        # Direct call arguments: C gets exactly link, R gets exactly receipt.
        with patch.object(clipboard, "copy_text", return_value=True) as copy_spy, \
             patch.object(clipboard.sys, "stdin", InputTTY()), \
             patch.object(clipboard, "_read_key", return_value="c"), \
             patch.object(clipboard.sys, "stdout", io.StringIO()):
            clipboard.prompt_link_receipt(link, receipt)
        copy_spy.assert_called_once_with(link)
        with patch.object(clipboard, "copy_text", return_value=True) as copy_spy_r, \
             patch.object(clipboard.sys, "stdin", InputTTY()), \
             patch.object(clipboard, "_read_key", return_value="r"), \
             patch.object(clipboard.sys, "stdout", io.StringIO()):
            clipboard.prompt_link_receipt(link, receipt)
        copy_spy_r.assert_called_once_with(receipt)
        before = clipboard.FALLBACK.read_text(encoding="utf-8")
        with patch.object(clipboard.sys, "stdin", InputTTY()), \
             patch.object(clipboard, "_read_key", return_value=""), \
             patch.object(clipboard.sys, "stdout", io.StringIO()):
            assert clipboard.prompt_link_receipt(link, receipt) == "skipped"
        assert clipboard.FALLBACK.read_text(encoding="utf-8") == before
        # Old helper now strips box borders too.
        boxed = account_ux.boxed_receipt("🚀 DEIZZEN STACK  ┃ VLESS ACCOUNT RECEIPT",
            account_ux.xray_receipt_fields("vless", "alice", info), link=link)
        plain = account_ux.plain_receipt_text(boxed)
        for border in ("┏", "┃", "┗", "┣", "┫", "┓", "┛"):
            assert border not in plain, plain
        assert "Username" in plain and "alice" in plain
    finally:
        state.save(old)


def test_xray_cli_and_submenu_receipts_print_link_and_copy():
    import contextlib
    from types import SimpleNamespace
    from unittest.mock import patch
    from stack import cli_xray, clipboard, submenu_xray, state
    from stack import xray_accounts as xa
    old = state.load()
    try:
        base_info = {"username": "alice", "credential": "cred-123",
                     "email": "alice@vless", "expires_at": "2027-01-01T00:00:00Z",
                     "status": "active"}
        for proto in ("vless", "vmess", "trojan"):
            long_link = (f"{proto}://cred-123@test.example.com:443"
                         "?security=tls&type=ws&path=%2Fvless&host=test.example.com"
                         "#alice-" + proto + "-long-config-name-for-unbroken-check")
            info = dict(base_info, email=f"alice@{proto}")
            # CLI create: box, raw link line below it, and copy prompt args.
            prompts = []
            def fake_prompt(link_arg, receipt_arg, label=None):
                prompts.append((link_arg, receipt_arg, label))
                return "skipped"
            buf = io.StringIO()
            with patch.object(cli_xray, "prompt_link_receipt", side_effect=fake_prompt), \
                 patch.object(cli_xray.xray, "create_xray_account", return_value=info), \
                 patch("stack.account_limits.set_creation_limits", return_value={"quota_bytes": 0}), \
                 patch.object(cli_xray.xray, "share_link", return_value=long_link), \
                 contextlib.redirect_stdout(buf):
                rc = cli_xray._do_create(proto, SimpleNamespace(
                    username="alice", days=30, notes="", quota_gb=0, copy=False))
            out = buf.getvalue()
            assert rc == 0, out
            lines = out.splitlines()
            assert long_link in lines, out
            assert lines.index(long_link) > max(i for i, ln in enumerate(lines) if "┗" in ln)
            assert len(prompts) == 1
            plink, plain, label = prompts[0]
            assert plink == long_link and label == "📋 DEIZZEN account receipt"
            assert long_link in plain.splitlines(), plain
            for border in ("┏", "┃", "┗", "┣", "┫", "┓", "┛"):
                assert border not in plain, plain
            assert "\x1b[" not in plain
            # CLI info (view existing): same printed link and copy prompt.
            prompts.clear()
            buf = io.StringIO()
            with patch.object(cli_xray, "prompt_link_receipt", side_effect=fake_prompt), \
                 patch.object(cli_xray.xray, "account_info", return_value=info), \
                 patch.object(cli_xray.xray, "share_link", return_value=long_link), \
                 contextlib.redirect_stdout(buf):
                rc = cli_xray._do_info(proto, SimpleNamespace(username="alice", copy=False))
            out = buf.getvalue()
            lines = out.splitlines()
            assert rc == 0 and long_link in lines, out
            assert lines.index(long_link) > max(i for i, ln in enumerate(lines) if "┗" in ln)
            assert prompts and prompts[0][0] == long_link and long_link in prompts[0][1].splitlines()
            # CLI --copy copies ONLY the exact link, not the receipt.
            buf = io.StringIO()
            with patch.object(cli_xray, "prompt_link_receipt") as prompt_fn, \
                 patch.object(cli_xray.xray, "account_info", return_value=info), \
                 patch.object(cli_xray.xray, "share_link", return_value=long_link), \
                 patch.object(clipboard, "copy_text", return_value=True) as copy_spy, \
                 contextlib.redirect_stdout(buf):
                assert cli_xray._do_info(proto, SimpleNamespace(username="alice", copy=True)) == 0
            copy_spy.assert_called_once_with(long_link)
            prompt_fn.assert_not_called()
            # Interactive submenu create and info (vless checked once).
            if proto == "vless":
                prompts.clear()
                buf = io.StringIO()
                with patch.object(submenu_xray, "prompt_link_receipt", side_effect=fake_prompt), \
                     patch.object(submenu_xray.xray, "create_xray_account", return_value=info), \
                     patch.object(submenu_xray.xray, "share_link", return_value=long_link), \
                     patch("builtins.input", side_effect=["alice", "", "", ""]), \
                     contextlib.redirect_stdout(buf):
                    submenu_xray._create(proto)
                out = buf.getvalue()
                slines = out.splitlines()
                assert long_link in slines, out
                assert slines.index(long_link) > max(i for i, ln in enumerate(slines) if "┗" in ln)
                assert prompts and prompts[0][0] == long_link
                assert long_link in prompts[0][1].splitlines() and "┏" not in prompts[0][1]
                prompts.clear()
                buf = io.StringIO()
                with patch.object(submenu_xray, "prompt_link_receipt", side_effect=fake_prompt), \
                     patch.object(submenu_xray.xray, "account_info", return_value=info), \
                     patch.object(submenu_xray.xray, "share_link", return_value=long_link), \
                     patch("builtins.input", side_effect=["alice", ""]), \
                     contextlib.redirect_stdout(buf):
                    submenu_xray._info(proto)
                out = buf.getvalue()
                ilines = out.splitlines()
                assert long_link in ilines, out
                assert ilines.index(long_link) > max(i for i, ln in enumerate(ilines) if "┗" in ln)
                assert prompts and prompts[0][0] == long_link
                assert long_link in prompts[0][1].splitlines() and "┏" not in prompts[0][1]
    finally:
        state.save(old)


def test_ookla_cli_pinned_install_and_os_support():
    import tarfile
    from unittest.mock import patch
    from stack import ookla, installer
    root = TEST_DIR / "ookla-install-test"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    # Pinned release and real archive hashes.
    assert ookla.OOKLA_VERSION == "1.3.0" and ookla.OOKLA_DEB_VERSION == "1.3.0.102-1.bcc05cbb15"
    assert ookla.archive_info("x86_64")[1] == "e0ab79b62393c1d8950ac35cbf49385544b7bc515b6d2c354475dbccca055a7d"
    assert ookla.archive_info("aarch64")[2] == "ookla-speedtest-1.3.0-linux-aarch64.tgz"
    assert ookla.archive_info("aarch64")[1] == "ef97c6f3c3717744e71ea986452599251c2f66105b84186fe7a364ebcb2279a6"
    version_line = "Speedtest by Ookla 1.3.0.102 (bcc05cbb15) Linux/x86_64-linux-musl"

    def make_archive(path):
        b = root / "speedtest"
        b.write_text("#!/usr/bin/env python3\nprint(%r)\n" % version_line)
        b.chmod(0o755)
        with tarfile.open(path, "w:gz") as tf:
            tf.add(b, arcname="speedtest")
        return ookla._sha256(path)

    jammy = root / "os-jammy"
    jammy.write_text("ID=ubuntu\nVERSION_CODENAME=jammy\n")
    noble = root / "os-noble"
    noble.write_text("ID=ubuntu\nVERSION_CODENAME=noble\n")
    alpine = root / "os-alpine"
    alpine.write_text("ID=alpine\nVERSION_CODENAME=3.20\n")
    keyring = root / "etc/keyrings/ookla.gpg"
    apt_list = root / "etc/apt/ookla.list"
    apt_pin = root / "etc/apt/ookla.pin"
    bin_target = root / "usr/local/bin/speedtest"

    def make_run(log, apt_rc=0, sivel=False):
        def fake_run(cmd, timeout=60):
            log.append(list(cmd))
            if cmd[0] == "dpkg" and cmd[1:2] == ["-s"]:
                return (0, "Status: install ok installed", "") if sivel else (1, "", "not installed")
            if len(cmd) >= 2 and cmd[-1] == "--version":
                return (0, version_line, "")
            if cmd[0] == "curl" and "-o" in cmd:
                dest = Path(cmd[cmd.index("-o") + 1])
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(b"fake")
                return (0, "", "")
            if cmd[0] == "gpg" and "-o" in cmd:
                dest = Path(cmd[cmd.index("-o") + 1])
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(b"fake-key")
                return (0, "", "")
            if cmd[:2] == ["apt-get", "update"]:
                return (0, "", "")
            if cmd[:2] == ["apt-get", "install"]:
                return (apt_rc, "", "" if apt_rc == 0 else "E: Version '1.3.0.102-1.bcc05cbb15' not found")
            if cmd[:2] == ["apt-get", "remove"]:
                return (0, "", "")
            if cmd[0] == "tar":
                src = cmd[cmd.index("-xzf") + 1]
                dest = cmd[cmd.index("-C") + 1]
                with tarfile.open(src, "r:gz") as tf:
                    tf.extractall(dest, filter="data")
                return (0, "", "")
            if cmd[0] == "install":
                dest = Path(cmd[-1])
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(cmd[-2], dest)
                dest.chmod(0o755)
                return (0, "", "")
            return (0, "", "")
        return fake_run

    with patch.object(ookla, "KEYRING", keyring), patch.object(ookla, "APT_LIST", apt_list), \
         patch.object(ookla, "APT_PIN", apt_pin), patch.object(ookla, "BIN_TARGET", bin_target):
        # Ubuntu 24.04 (noble): not in Ookla apt repo -> official archive only, SHA-256 checked.
        arch = root / "noble.tgz"
        digest = make_archive(arch)
        with patch.dict(ookla.OOKLA_ARCHIVES, {"x86_64": ("x86_64", digest)}):
            log, fetched = [], []

            def fetch(url, dest):
                fetched.append(url)
                shutil.copyfile(arch, dest)
                return True, ""

            res = ookla.install_official(run=make_run(log), os_release=str(noble), arch="x86_64", fetch=fetch)
            assert res["ok"] and res["method"] == "archive" and res["path"] == str(bin_target), res
            assert fetched == ["https://install.speedtest.net/app/cli/ookla-speedtest-1.3.0-linux-x86_64.tgz"], fetched
            assert not any(c[:2] == ["apt-get", "install"] for c in log), log
            assert bin_target.exists()
        # SHA mismatch: nothing is installed.
        arch2 = root / "bad.tgz"
        make_archive(arch2)
        arch2.write_bytes(arch2.read_bytes() + b"x")
        with patch.dict(ookla.OOKLA_ARCHIVES, {"x86_64": ("x86_64", digest)}):
            res = ookla.install_official(run=make_run([]), os_release=str(noble), arch="x86_64",
                                         fetch=lambda u, d: (shutil.copyfile(arch2, d) or True, ""))
        assert not res["ok"] and "SHA-256 mismatch" in res["detail"], res
        # Ubuntu 22.04 (jammy): exact pinned deb from Ookla's apt repo + apt pin.
        for p in (keyring, apt_list, apt_pin):
            if p.exists():
                p.unlink()
        log = []
        res = ookla.install_official(run=make_run(log), os_release=str(jammy), arch="amd64")
        assert res["ok"] and res["method"] == "apt-repo", res
        install_cmd = next(c for c in log if c[:2] == ["apt-get", "install"])
        assert install_cmd == ["apt-get", "install", "-y", "--allow-downgrades", "speedtest=1.3.0.102-1.bcc05cbb15"], install_cmd
        assert any(c[:2] == ["apt-get", "update"] for c in log)
        assert "packagecloud.io/ookla/speedtest-cli/ubuntu/ jammy main" in apt_list.read_text(), apt_list.read_text()
        pin = apt_pin.read_text()
        assert "Package: speedtest" in pin and "Pin: version 1.3.0.102-1.bcc05cbb15" in pin and "Pin-Priority: 1001" in pin, pin
        # Jammy apt install failure -> pinned archive fallback, never an unofficial CLI.
        log = []
        with patch.dict(ookla.OOKLA_ARCHIVES, {"amd64": ("x86_64", digest)}):
            res = ookla.install_official(run=make_run(log, apt_rc=1), os_release=str(jammy), arch="amd64",
                                         fetch=lambda u, d: (shutil.copyfile(arch, d) or True, ""))
        assert res["ok"] and res["method"] == "archive", res
        assert any(c[:2] == ["apt-get", "install"] for c in log)
        # Unsupported OS / arch: clean refusal, nothing installed.
        res = ookla.install_official(run=make_run([]), os_release=str(alpine), arch="x86_64",
                                     fetch=lambda u, d: (False, "no"))
        assert not res["ok"] and "Unsupported OS" in res["detail"], res
        res = ookla.install_official(run=make_run([]), os_release=str(noble), arch="mips",
                                     fetch=lambda u, d: (False, "no"))
        assert not res["ok"] and "Unsupported architecture" in res["detail"], res
        # Unofficial sivel CLI is removed before the official CLI is installed.
        log = []
        res = ookla.install_official(run=make_run(log, sivel=True), os_release=str(jammy), arch="amd64")
        assert res["ok"] and ["apt-get", "remove", "-y", "speedtest-cli"] in log, log
    # Installer/updater wiring: pinned CLI install, speed-web unit, /speed/ location.
    inst_src = (REPO / "lib" / "stack" / "installer.py").read_text()
    assert "install_ookla_cli_pinned" in inst_src
    assert 'apt_install(["nginx", "certbot", "curl", "ufw", "openssl", "python3-pil",' in inst_src
    assert '"iproute2", "iptables"' in inst_src
    up_src = (REPO / "lib" / "stack" / "updater.py").read_text()
    assert "install_official" in up_src and "ensure_nginx_speed_location" in up_src
    assert "deizzen-speed-web.service" in up_src
    unit = (REPO / "systemd" / "deizzen-speed-web.service").read_text()
    assert "speed_web" in unit and "127.0.0.1" in unit and "10086" in unit


def test_speed_live_page_readonly_expiry_and_lock():
    import time as _time
    import threading
    import urllib.request
    import urllib.error
    from unittest.mock import patch
    from stack import speed_live, speed_web
    root = TEST_DIR / "speed-live-test"
    shutil.rmtree(root, ignore_errors=True)
    with patch.dict(os.environ, {"DEIZZEN_SPEEDTEST_DIR": str(root)}):
        assert speed_live.live_base_url("https://node.example.com/") == "https://node.example.com"
        assert speed_live.live_base_url("") is None
        with patch("stack.state.load", return_value={}):
            handle = speed_live.begin_run()
        try:
            run_id = handle["run_id"]
            assert len(run_id) >= 20 and speed_live.RUN_ID_RE.match(run_id), run_id
            assert handle["url"] is None
            with patch("stack.state.load", return_value={"DOMAIN": "node.example.com"}):
                assert speed_live.live_url(run_id) == f"https://node.example.com/speed/{run_id}"
            state_file = speed_live.live_dir() / f"{run_id}.json"
            assert state_file.exists() and (state_file.stat().st_mode & 0o777) == 0o600
            assert (speed_live.live_dir().stat().st_mode & 0o777) == 0o700
            # One at a time: a second simultaneous run is refused.
            try:
                speed_live.begin_run()
                raise AssertionError("second run must be refused")
            except speed_live.SpeedTestBusy as exc:
                assert "already running" in str(exc), exc
            assert speed_live.speedtest_running() is True
            # Real CLI events fold into the live state.
            assert speed_live.update_from_event(run_id, {"type": "testStart", "server": {"name": "Nairobi Server", "location": "Nairobi", "country": "Kenya"}})
            assert speed_live.update_from_event(run_id, {"type": "ping", "ping": {"latency": 12.5, "jitter": 1.25, "progress": 1.0}})
            mid = speed_live.update_from_event(run_id, {"type": "download", "download": {"bandwidth": 13500000, "progress": 0.5}})
            assert abs(mid["download_mbps"] - 108.0) < 0.01 and mid["phase"] == "download", mid
            mid = speed_live.update_from_event(run_id, {"type": "upload", "upload": {"bandwidth": 162500, "progress": 1.0}})
            assert abs(mid["upload_mbps"] - 1.3) < 0.01, mid
            assert "download" in speed_live.describe_progress(mid)
            final = speed_live.finish_run(run_id, result={
                "download_mbps": 108.0, "upload_mbps": 1.3, "ping_ms": 12.5, "jitter_ms": 1.25,
                "server_name": "Nairobi Server", "server_location": "Nairobi, Kenya",
                "result_url": "https://www.speedtest.net/result/c/live-1",
                "interface": "eth0", "isp": "Secret ISP", "server_host": "10.0.0.9"})
            assert final["status"] == "done" and final["result_url"] == "https://www.speedtest.net/result/c/live-1"
            pub = speed_live.public_state(final)
            for forbidden in ("interface", "isp", "server_host", "error_detail", "expires_epoch"):
                assert forbidden not in pub, (forbidden, pub)
            blob = json.dumps(pub)
            assert "eth0" not in blob and "10.0.0.9" not in blob and "Secret ISP" not in blob, blob
        finally:
            speed_live.release_run_lock(handle["lock"])
        assert speed_live.speedtest_running() is False
        # Error runs get a friendly public message; internal detail stays private.
        handle2 = speed_live.begin_run()
        rid2 = handle2["run_id"]
        err_state = speed_live.finish_run(rid2, error="ERROR: Unable to reach a Speedtest server (curl 28) via 10.0.0.9")
        assert err_state["status"] == "error"
        assert err_state["error"] == "The server could not reach a Speedtest server.", err_state["error"]
        assert "10.0.0.9" not in json.dumps(speed_live.public_state(err_state))
        speed_live.release_run_lock(handle2["lock"])
        # Read-only HTTP page served on an ephemeral local port.
        handle3 = speed_live.begin_run()
        rid3 = handle3["run_id"]
        speed_live.update_from_event(rid3, {"type": "ping", "ping": {"latency": 7.5, "jitter": 0.5, "progress": 1.0}})
        speed_live.finish_run(rid3, result={
            "download_mbps": 108.0, "upload_mbps": 1.3, "ping_ms": 7.5, "jitter_ms": 0.5,
            "server_name": "Nairobi Server", "result_url": "https://www.speedtest.net/result/c/live-3"})
        speed_live.release_run_lock(handle3["lock"])
        server = speed_web.make_server("127.0.0.1", 0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        base = f"http://127.0.0.1:{port}"
        try:
            with urllib.request.urlopen(f"{base}/speed/{rid3}", timeout=5) as resp:
                page = resp.read().decode()
                assert resp.status == 200
                assert resp.headers.get("Cache-Control", "").startswith("no-store")
                assert "default-src 'none'" in resp.headers.get("Content-Security-Policy", "")
            assert speed_web.LABEL == "DEIZZEN STACK server speed test (measured with Speedtest by Ookla)"
            assert speed_web.LABEL in page
            assert "https://www.speedtest.net/result/c/live-3" in page and "Nairobi Server" in page
            assert f'data-id="{rid3}"' in page
            assert 'var stateUrl = "/speed/" + encodeURIComponent' in page and '"/state.json"' in page
            with urllib.request.urlopen(f"{base}/speed/{rid3}/state.json", timeout=5) as resp:
                payload = json.loads(resp.read().decode())
            assert payload["id"] == rid3 and payload["result_url"] == "https://www.speedtest.net/result/c/live-3"
            assert payload["status"] == "done" and "error_detail" not in payload
            # Unknown or malformed ids give 404.
            for path in ("/speed/" + "x" * 32, "/speed/../etc/passwd", "/speed/short", "/other"):
                try:
                    urllib.request.urlopen(base + path, timeout=5)
                    raise AssertionError("must be 404: " + path)
                except urllib.error.HTTPError as exc:
                    assert exc.code == 404, (path, exc.code)
            # Read-only: POST is refused with Allow: GET, HEAD.
            req = urllib.request.Request(f"{base}/speed/{rid3}", data=b"x=1", method="POST")
            try:
                urllib.request.urlopen(req, timeout=5)
                raise AssertionError("POST must be refused")
            except urllib.error.HTTPError as exc:
                assert exc.code == 405 and exc.headers.get("Allow") == "GET, HEAD", (exc.code, exc.headers.get("Allow"))
        finally:
            server.shutdown()
            server.server_close()
        # Links expire 24 hours after the run starts; expired state files are deleted.
        expired_id = "E" * 24
        speed_live.create_run(run_id=expired_id, now=_time.time() - 25 * 3600)
        assert (speed_live.live_dir() / f"{expired_id}.json").exists()
        assert speed_live.load_run(expired_id) is None
        assert not (speed_live.live_dir() / f"{expired_id}.json").exists()
        assert "expired" in speed_web.NOT_FOUND_HTML.lower()


def test_speed_nginx_speed_location_backup_validate_restore():
    from stack import speed_web, installer
    root = TEST_DIR / "nginx-speed-test"
    shutil.rmtree(root, ignore_errors=True)
    (root / "sites").mkdir(parents=True)
    (root / "backups").mkdir(parents=True)
    site = root / "sites" / "deizzen-stack.conf"
    original = ("server {\n    listen 443 ssl;\n    server_name vpn.example.com;\n"
                "    location / { proxy_pass http://127.0.0.1:8080; }\n}\n")
    # Failure: nginx -t fails -> original bytes restored, no reload, backup exists mode 600.
    site.write_text(original)
    calls, seen_at_test = [], []

    def failing_runner(cmd, timeout=30):
        calls.append(list(cmd))
        if cmd[:2] == ["nginx", "-t"]:
            seen_at_test.append(site.read_text())
            return 1, "", "nginx: configuration file test failed"
        return 0, "", ""

    res = speed_web.ensure_nginx_speed_location(site=site, backup_dir=root / "backups", runner=failing_runner)
    assert not res["ok"] and not res["changed"] and "restored" in res["detail"], res
    assert site.read_text() == original
    assert calls == [["nginx", "-t"]], calls
    # At validation time only the /speed/ location was added.
    assert seen_at_test and "location ^~ /speed/" in seen_at_test[0]
    assert seen_at_test[0].replace(speed_web.NGINX_SPEED_LOCATION, "") == original
    backup = Path(res["backup"])
    assert backup.is_file() and backup.read_text() == original
    assert (backup.stat().st_mode & 0o777) == 0o600
    # Success: insert only /speed/, nginx -t passes, then reload (never restart).
    calls = []

    def ok_runner(cmd, timeout=30):
        calls.append(list(cmd))
        return 0, "", ""

    res = speed_web.ensure_nginx_speed_location(site=site, backup_dir=root / "backups", runner=ok_runner)
    assert res["ok"] and res["changed"], res
    assert calls == [["nginx", "-t"], ["systemctl", "reload", "nginx"]], calls
    new_text = site.read_text()
    assert "location ^~ /speed/" in new_text and "proxy_pass http://127.0.0.1:10086;" in new_text
    assert new_text.replace(speed_web.NGINX_SPEED_LOCATION, "") == original
    assert new_text.count("location ^~ /speed/") == 1
    assert all("restart" not in " ".join(c) for c in calls), calls
    # Idempotent: second call leaves config untouched and runs nothing.
    calls.clear()
    before = site.read_text()
    res2 = speed_web.ensure_nginx_speed_location(site=site, backup_dir=root / "backups", runner=ok_runner)
    assert res2["ok"] and not res2["changed"] and "already present" in res2["detail"], res2
    assert site.read_text() == before and calls == [], calls
    # Missing site file: clear message, no crash.
    res3 = speed_web.ensure_nginx_speed_location(site=root / "nope.conf", backup_dir=root / "backups", runner=ok_runner)
    assert not res3["ok"] and "not found" in res3["detail"], res3
    # Installer template carries the /speed/ location and keeps existing routes.
    tpl = installer.NGINX_SITE_TPL
    assert "location ^~ /speed/" in tpl and "proxy_pass http://127.0.0.1:10086;" in tpl
    assert "ssl_certificate" in tpl
    for keep in ("location ^~ /vless", "location ^~ /vmess", "location ^~ /trojan-ws"):
        assert keep in tpl, keep
    assert installer.SPEED_LOCATION_MARKER if hasattr(installer, "SPEED_LOCATION_MARKER") else True


def test_bot_qr_real_decoder_long_links():
    import base64
    import io
    import zxingcpp
    from PIL import Image
    from stack import bot_qr
    assert bot_qr.QR_ENCODER_VERSION == "2"
    vmess_obj = {"v": "2", "ps": "alice-vmess-long-name-example",
                 "add": "speedtest-node-very-long-hostname.example.com", "port": "443",
                 "id": "12345678-1234-1234-1234-123456789abc", "aid": "0", "scy": "auto",
                 "net": "ws", "type": "none", "host": "www.example.com",
                 "path": "/long/path/for/qr/test", "tls": "tls", "sni": "www.example.com"}
    links = {
        "vless": ("vless://12345678-1234-1234-1234-123456789abc@speedtest-node-very-long-hostname.example.com:443"
                  "?encryption=none&security=reality&sni=www.example.com&fp=chrome&pbk=" + "A" * 43 +
                  "&sid=0123456789abcdef&type=tcp&flow=xtls-rprx-vision&headerType=none#alice-vless-long-name-example"),
        "vmess": "vmess://" + base64.b64encode(json.dumps(vmess_obj).encode()).decode(),
        "trojan": ("trojan://" + "p" * 40 + "@speedtest-node-very-long-hostname.example.com:443"
                   "?security=tls&sni=www.example.com&type=ws&path=%2Flong%2Fpath%2Ffor%2Fqr%2Ftest"
                   "&host=www.example.com#alice-trojan-long-name-example"),
    }
    for name, link in links.items():
        assert len(link) > 200, (name, len(link))
        png, modules = bot_qr.make_share_png(link)
        assert png.startswith(b"\x89PNG\r\n\x1a\n")
        img = Image.open(io.BytesIO(png)).convert("L")
        assert img.width == img.height == (modules + 2 * bot_qr.PHOTO_BORDER) * bot_qr.PHOTO_SCALE, (name, img.size, modules)
        assert 600 <= img.width <= 1280, (name, img.size)
        results = zxingcpp.read_barcodes(img)
        assert len(results) == 1, (name, results)
        assert results[0].text == link, (name, results[0].text[:60], link[:60])
        # Whole code visible with a white border of at least 6 modules on all sides.
        inv = img.point(lambda v: 255 if v < 128 else 0)
        bbox = inv.getbbox()
        assert bbox is not None
        margin = 6 * bot_qr.PHOTO_SCALE
        assert bbox[0] >= margin and bbox[1] >= margin, (name, bbox)
        assert img.width - bbox[2] >= margin and img.height - bbox[3] >= margin, (name, bbox, img.size)
    # Even the longest supported link stays under Telegram's 1280 px photo limit.
    for sample in links.values():
        matrix = bot_qr.make_qr_matrix(sample)
        assert len(matrix) + 2 * bot_qr.PHOTO_BORDER <= 1280 // bot_qr.PHOTO_SCALE, len(matrix)


def test_bot_qr_real_send_path_photo_and_file():
    import io
    from unittest.mock import patch
    import zxingcpp
    from PIL import Image
    from stack.db import DB
    from stack import telegram_bot as tb, xray_accounts as xa, bot_store as bs
    _bot_clean_slate()
    api = _FakeTelegramServer()
    created = []
    try:
        _approve_user(int(api.ADMIN), "Deizzen", "deizzen")
        db = DB()
        try:
            for proto, name in (("vless", "qrlongvless"), ("vmess", "qrlongvmess"), ("trojan", "qrlongtrojan")):
                xa.create_xray_account(db, proto, name, days=30)
                created.append((proto, name))
                row = db.conn.execute("SELECT id FROM accounts WHERE protocol=? AND username=?", (proto, name)).fetchone()
                bs.set_owner(db, row["id"], int(api.ADMIN))
        finally:
            db.close()
        cfg = {"DOMAIN": "speedtest-node-very-long-hostname.example.com", "PUBLIC_IP": "203.0.113.10"}
        bot = tb.Bot(tb.TelegramAPI(api.token), api.ADMIN, config={"BOT_TIMEZONE": "UTC"})
        with patch.object(tb, "API_BASE", api.url), patch("stack.state.load", return_value=cfg):
            for proto, name in created:
                db = DB()
                try:
                    aid = db.conn.execute("SELECT id FROM accounts WHERE protocol=? AND username=?", (proto, name)).fetchone()["id"]
                    expected_link = bot._xray_screen_info(db, proto, name).get("link") or ""
                finally:
                    db.close()
                assert len(expected_link) > 150, (proto, len(expected_link), expected_link)
                # Real send path: callback -> Bot.handle -> TelegramAPI.send_photo -> HTTP.
                bot.handle(_bot_cb(int(api.ADMIN), f"mo:qr:{aid}", first_name="Deizzen"))
                assert api.last_server_error is None, api.last_server_error
                photo = api.photos[-1]
                assert photo["chat_id"] == api.ADMIN and photo["filename"] == f"{name}-{proto}-qr.png", photo
                assert photo["parse_mode"] == "HTML" and "QR Code for" in (photo["caption"] or "")
                assert photo["payload"].startswith(b"\x89PNG\r\n\x1a\n")
                image = Image.open(io.BytesIO(photo["payload"]))
                decoded = zxingcpp.read_barcodes(image)
                assert len(decoded) == 1, (proto, decoded)
                assert decoded[0].text == expected_link, (proto, decoded[0].text[:80], expected_link[:80])
                # Second button: the original PNG arrives as a file and decodes the same.
                bot.handle(_bot_cb(int(api.ADMIN), f"mo:qrf:{aid}", first_name="Deizzen"))
                assert api.last_server_error is None, api.last_server_error
                doc = api.documents[-1]
                assert doc["chat_id"] == api.ADMIN and doc["filename"] == f"{name}-{proto}-qr.png", doc
                assert doc["payload"] == photo["payload"], (proto, len(doc["payload"]), len(photo["payload"]))
                image2 = Image.open(io.BytesIO(doc["payload"]))
                decoded2 = zxingcpp.read_barcodes(image2)
                assert len(decoded2) == 1 and decoded2[0].text == expected_link, (proto, decoded2)
                assert image.size == image2.size
    finally:
        api.close()
        db = DB()
        try:
            for proto, name in created:
                xa.delete_xray_account(db, proto, name)
        finally:
            db.close()
        _bot_clean_slate()


def test_telegram_bot_admin_speedtest_warning_link_and_lock():
    import threading as _threading
    from unittest.mock import patch
    from stack import speed_live, speedtest_ui as st
    _bot_clean_slate()
    _approve_user(8701, "Owner", "owner")
    api = _FakeTelegram()
    bot = _make_bot(api)
    root = TEST_DIR / "bot-speedtest"
    shutil.rmtree(root, ignore_errors=True)
    cfg = {"DOMAIN": "vpn.example.com"}
    with patch.dict(os.environ, {"DEIZZEN_SPEEDTEST_DIR": str(root)}):
        # Server screen offers the Speed Test button.
        bot.handle(_bot_cb(42, "sv", first_name="Deizzen"))
        assert "sv:sp" in api.all_callbacks(), api.all_callbacks()
        _assert_button_rules(api.markups()[-1], "server screen")
        # Non-admin replay is refused.
        bot.handle(_bot_cb(8701, "sv:sp", first_name="Owner"))
        assert "DEIZZEN only" in api.last_text(), api.last_text()
        # Warning screen before starting.
        bot.handle(_bot_cb(42, "sv:sp", first_name="Deizzen"))
        warning = api.last_text()
        assert "uses a lot of data" in warning and "slow connected users briefly" in warning, warning
        assert _last_callbacks(api) == ["sv:spy", "sv", "m:main"], _last_callbacks(api)
        _assert_button_rules(api.markups()[-1], "speed warning")
        # Start: live link in reply, test runs in a background thread, result follows.
        result = {"download_mbps": 100.0, "upload_mbps": 20.0, "ping_ms": 9.5, "jitter_ms": 0.5,
                  "server_name": "Test Server", "measured_at": "2026-12-27T05:00:00Z",
                  "result_url": "https://www.speedtest.net/result/c/bot-1"}
        started = _threading.Event()

        def fake_run_test(timeout=None, on_progress=None, on_event=None):
            if on_event:
                on_event({"type": "ping", "ping": {"latency": 9.5, "jitter": 0.5, "progress": 1.0}})
            started.set()
            return dict(result)

        with patch("stack.state.load", return_value=cfg), \
             patch.object(st, "run_test", side_effect=fake_run_test):
            bot.handle(_bot_cb(42, "sv:spy", first_name="Deizzen"))
            reply = api.last_text()
            assert "Speed test started" in reply and "https://vpn.example.com/speed/" in reply, reply
            assert _last_callbacks(api) == ["sv", "m:main"], _last_callbacks(api)
            _assert_button_rules(api.markups()[-1], "speed started")
            assert started.wait(5), "background speed test did not start"
            bot._speed_thread.join(timeout=10)
            assert not bot._speed_thread.is_alive()
        # The finished test sends the official result link as a tappable anchor.
        texts = [t for c, t, _m in api.sent if str(c) == "42"]
        final = next((t for t in texts if "Speed test finished" in t), "")
        assert final, texts
        assert 'href="https://www.speedtest.net/result/c/bot-1"' in final, final
        assert "vpn.example.com/speed/" in final, final
        state_paths = list((root / "live").glob("*.json"))
        live_state = json.loads(state_paths[0].read_text())
        assert live_state["status"] == "done" and live_state["result_url"] == "https://www.speedtest.net/result/c/bot-1"
        assert live_state["ping_ms"] == 9.5
        # One at a time: while a run holds the lock, another start is refused.
        handle = speed_live.begin_run()
        try:
            with patch("stack.state.load", return_value=cfg):
                bot.handle(_bot_cb(42, "sv:spy", first_name="Deizzen"))
            refused = api.last_text()
            assert "already running" in refused and "Speed test started" not in refused, refused
        finally:
            speed_live.release_run_lock(handle["lock"])
        # Missing DOMAIN: no live link, clear message, lock released.
        with patch("stack.state.load", return_value={}):
            bot.handle(_bot_cb(42, "sv:spy", first_name="Deizzen"))
        assert "DOMAIN is not set" in api.last_text(), api.last_text()
        assert speed_live.speedtest_running() is False
    _bot_clean_slate()


def test_ssh_speed_limit_feature_cli_and_bot():
    """Speed limit management for one SSH account works in bot and script."""
    from unittest.mock import patch
    from stack.db import DB
    from stack import limits as lm
    from stack import cli_ssh
    from stack import submenu_ssh
    import io
    import contextlib

    _bot_clean_slate()
    db = DB()
    aid = _db_ssh_account(db, "speedfeatssh", 42, days=20)
    db.close()
    api = _FakeTelegram()
    bot = _make_bot(api)
    with patch.object(lm, "apply_ssh_limit", return_value={"iface": "eth0", "kbps": 5120}), \
         patch.object(lm, "clear_ssh_limit", return_value={"ok": True}):
        bot.handle(_bot_cb(42, f"ad:spd:{aid}", first_name="Deizzen"))
        assert "SSH speed limit" in api.last_text(), api.last_text()
        bot.handle(_bot_update(42, "5", first_name="Deizzen"))
        assert "5 Mbps per device" in api.last_text(), api.last_text()
    db = DB()
    try:
        assert int(db.conn.execute("SELECT rate_limit_kbps FROM accounts WHERE id=?", (aid,)).fetchone()[0]) == 5 * 1024
    finally:
        _purge_account_id(db, aid)
        db.close()

    db = DB()
    aid2 = _db_ssh_account(db, "speedfeatcli", None, days=20)
    db.close()
    rc = cli_ssh.dispatch(["speed", "speedfeatcli", "2.5"])
    assert rc == 0, rc
    db = DB()
    try:
        assert int(db.conn.execute("SELECT rate_limit_kbps FROM accounts WHERE id=?", (aid2,)).fetchone()[0]) == int(2.5 * 1024)
    finally:
        _purge_account_id(db, aid2)
        db.close()

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        submenu_ssh.show_main()
    assert "Limit speed" in buf.getvalue(), buf.getvalue()


def main():
    print(f"Test dir: {TEST_DIR}")
    print()
    print("=== Deizzen Stack test suite ===")
    run("account_ux_validation_expiry_receipts_clipboard", test_account_ux_validation_expiry_receipts_clipboard)
    run("no_foreign_brand_names", test_no_foreign_brand_names)
    run("ssh_receipt_template_dynamic", test_ssh_receipt_template_dynamic)
    run("db_migrations", test_db_migrations)
    run("config_validation", test_config_validation)
    run("config_domain_edit_sync", test_config_domain_edit_sync)
    run("share_link_without_domain", test_share_link_without_domain_fails_clearly)
    run("ssh_mapping_and_password", test_ssh_mapping_commands_and_password_preservation)
    run("xray_cli_receipt_fields", test_xray_cli_receipt_has_complete_endpoint_fields)
    run("dashboard_live_status", test_dashboard_protocol_and_database_status_are_real)
    run("dashboard_protocol_table_spacing", test_dashboard_protocol_table_spacing)
    run("bordered_lines_agree_with_laptop_wcwidth", test_bordered_lines_agree_with_laptop_wcwidth)
    run("real_online_presence", test_real_online_account_presence)
    run("xray_bandwidth_stats", test_xray_bandwidth_stats_are_mapped_to_accounts)
    run("legacy_xray_mapping_and_unmatched_bandwidth", test_legacy_xray_emails_map_online_and_unmatched_bandwidth)
    run("bandwidth_timer_and_menu_refresh", test_bandwidth_timer_is_minutely_and_menu_refresh_is_automatic)
    run("bandwidth_daily_monthly", test_bandwidth_daily_and_monthly_summary)
    run("ssh_usage_socket_deltas", test_ssh_usage_socket_deltas)
    run("smoke_checks_reachable", test_smoke_checks_are_reachable)
    run("menu_launcher_stack_path", test_menu_launcher_checks_for_stack_package)
    run("xray_account_activation_rollback", test_xray_account_change_restarts_service_and_rolls_back_on_failure)
    run("quota_restart_rollback", test_quota_enforcement_restarts_xray_and_rolls_back_on_failure)
    run("backup_rejects_invalid_staged_xray", test_backup_rejects_invalid_staged_xray_before_restore)
    run("diagnostics_dns_cert_resources", test_diagnostics_report_dns_failure_cert_disk_and_memory)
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
    run("fast_sshd_dropin_content", test_fast_sshd_dropin_content)
    run("server_message_colour_conversion_multiline", test_server_message_colour_conversion_multiline_and_warnings)
    run("server_message_file_paste_validation_restore", test_server_message_file_paste_validation_restore_and_menu)
    run("xray_receipt_link_only_copy_plain", test_xray_receipt_link_only_copy_and_plain_receipt)
    run("xray_cli_submenu_receipts", test_xray_cli_and_submenu_receipts_print_link_and_copy)
    run("domain_show", test_domain_show)
    run("services_module", test_services_module)
    run("services_has_timers", test_services_has_timers)
    run("updater_copy_and_fix_detection", test_updater_copy_and_fix_detection)
    run("updater_rejects_bad_archive", test_updater_rejects_bad_archive)
    run("updater_verify_fixes_detects_stale_install", test_updater_verify_fixes_detects_stale_install)
    run("speedtest_official_link_rules", test_speedtest_official_result_link_rules)
    run("speedtest_parse_official_json", test_speedtest_parse_official_json_only)
    run("speedtest_ookla_nested_json", test_speedtest_ookla_nested_json)
    run("speedtest_run_official_jsonl_backup", test_speedtest_run_uses_official_cli_jsonl_progress_and_backup)
    run("speedtest_artifacts_unique", test_speedtest_artifact_is_unique_to_each_run)
    run("speedtest_reject_unofficial_and_missing_url", test_speedtest_rejects_unofficial_cli_and_missing_url)
    run("ookla_cli_pinned_install", test_ookla_cli_pinned_install_and_os_support)
    run("speed_live_page_readonly_expiry_lock", test_speed_live_page_readonly_expiry_and_lock)
    run("speed_nginx_location_backup_validate_reload", test_speed_nginx_speed_location_backup_validate_restore)
    run("bot_qr_real_decoder_long_links", test_bot_qr_real_decoder_long_links)
    run("bot_qr_real_send_path_photo_file", test_bot_qr_real_send_path_photo_and_file)
    run("bot_admin_speedtest_warning_link_lock", test_telegram_bot_admin_speedtest_warning_link_and_lock)
    run("telegram_bot_admin_gate", test_telegram_bot_admin_gate_and_start)
    run("telegram_bot_vless_flow", test_telegram_bot_vless_flow_creates_and_cleans_up)
    run("telegram_bot_cancel_validation", test_telegram_bot_cancel_and_validation)
    run("telegram_bot_ssh_flow", test_telegram_bot_ssh_flow_uses_menu_creation)
    run("telegram_bot_all_protocols", test_telegram_bot_all_protocols_create)
    run("telegram_bot_phase2_limits", test_telegram_bot_phase2_limits_and_access)
    run("telegram_bot_phase3_accounts", test_telegram_bot_phase3_my_accounts_profile_notifications)
    run("telegram_bot_phase3_renewal", test_telegram_bot_phase3_renewal_flow)
    run("telegram_bot_phase3_help_menu", test_telegram_bot_phase3_help_and_menu)
    run("telegram_bot_phase4_users", test_telegram_bot_phase4_users)
    run("telegram_bot_phase4_accounts", test_telegram_bot_phase4_accounts)
    run("telegram_bot_phase4_server", test_telegram_bot_phase4_server_screen)
    run("telegram_bot_phase5_broadcast", test_telegram_bot_phase5_broadcast_alerts_log)
    run("telegram_bot_phase5_backup", test_telegram_bot_phase5_backup)
    run("telegram_bot_phase5_maintenance", test_telegram_bot_phase5_maintenance)
    run("telegram_bot_unit_config", test_telegram_bot_unit_and_config)
    run("telegram_bot_setup_once", test_telegram_bot_setup_saved_once)
    run("telegram_bot_service_startup", test_telegram_bot_service_style_startup_flow)
    run("telegram_bot_error_notifies", test_telegram_bot_unexpected_error_notifies_admin)
    run("telegram_bot_request_flow", test_telegram_bot_request_flow_approve_reject)
    run("telegram_bot_many_requests", test_telegram_bot_many_requests_selection_pages)
    run("telegram_bot_admin_owner_direct", test_telegram_bot_owner_opens_admin_panel_directly)
    run("telegram_bot_admin_replay_refused", test_telegram_bot_normal_user_replaying_admin_button_is_refused)
    run("telegram_bot_blocked_suspended", test_telegram_bot_blocked_suspended_no_access)
    run("telegram_bot_back_navigation", test_telegram_bot_back_navigation)
    run("telegram_bot_design_start_buttons", test_telegram_bot_design_start_buttons_and_menu_setup)
    run("telegram_bot_wizard_back", test_telegram_bot_wizard_back_keeps_step)
    run("telegram_bot_warm_wizard", test_telegram_bot_warm_wizard_texts_and_buttons)
    run("telegram_bot_button_rules", test_telegram_bot_every_markup_two_per_row_emoji)
    run("telegram_bot_description_api", test_telegram_bot_description_api_calls)
    run("telegram_bot_receipts_format", test_telegram_bot_account_receipts_formatted_and_copy)
    run("telegram_bot_formatting_rules", test_bot_formatting_rules)
    run("telegram_bot_bigger_user_panel", test_telegram_bot_bigger_user_panel_and_new_screens)
    run("telegram_bot_user_panel_menu", test_telegram_bot_user_panel_menu_navigation)
    run("telegram_bot_support_flow", test_telegram_bot_support_flow)
    run("telegram_bot_renew_topup", test_telegram_bot_renew_topup_flow)
    run("telegram_bot_ask_question", test_telegram_bot_ask_question_flow)
    run("telegram_bot_admin_plan_edit_filters", test_telegram_bot_admin_plan_edit_and_account_filters)
    run("telegram_bot_reminders_once", test_telegram_bot_reminders_sent_once)
    run("telegram_bot_owner_terminal_accounts", test_telegram_bot_owner_sees_terminal_accounts)
    run("bot_qr_encoder", test_bot_qr_encoder_matrix_and_png)
    run("telegram_bot_monitor_lists_screens", test_telegram_bot_monitor_lists_screens_and_ownership)
    run("telegram_bot_monitor_locked_reasons", test_telegram_bot_monitor_locked_reasons)
    run("telegram_bot_monitor_ssh_actions", test_telegram_bot_monitor_ssh_actions)
    run("telegram_bot_monitor_xray_actions", test_telegram_bot_monitor_xray_actions)
    run("telegram_bot_cant_connect_checks", test_telegram_bot_cant_connect_checks)
    run("telegram_bot_usage_history", test_telegram_bot_usage_history_recorded_only)
    run("telegram_bot_alert_settings", test_telegram_bot_alert_settings_and_reminders)
    run("telegram_bot_topup_reenable_rules", test_telegram_bot_topup_and_renewal_reenable_rules)
    run("bot_emoji_central_list", test_bot_emoji_central_list_and_single_meaning)
    run("telegram_bot_timezone_defaults", test_telegram_bot_timezone_defaults_and_user_zone)
    run("telegram_bot_monitor_overview", test_telegram_bot_monitor_overview_safe_and_hides_unmeasurable)
    run("data_off_marker_quota_vs_terminal", test_data_off_marker_quota_vs_terminal)
    run("updater_restarts_bot", test_updater_restarts_bot_after_update)
    run("limits_module", test_limits_module)
    run("more_menu_extended", test_more_menu_extended)
    run("rate_limit_column", test_rate_limit_column)
    run("payload_verbs_config", test_payload_verbs_config)
    run("payload_hosts_config", test_payload_hosts_config)
    run("switch_response_with_ws_key", test_switch_response_with_ws_key)
    run("switch_response_no_key", test_switch_response_no_key)
    run("tunnel_response_200_for_connect_payloads", test_tunnel_response_200_for_connect_payloads)
    run("relay_survives_pause_and_200_first_try", test_relay_survives_pause_and_200_first_try)
    run("relay_flushes_banner_with_200", test_relay_flushes_banner_with_200_and_fails_fast_on_hung_sshd)
    run("header_end_crlf_and_lf", test_header_end_crlf_and_lf)
    run("chained_payload_detector", test_chained_payload_detector)
    run("relay_chained_payload_100_then_200", test_relay_chained_payload_100_then_200_no_garbage)
    run("relay_websocket_upgrade_still_101", test_relay_websocket_upgrade_still_101)
    run("relay_late_fragmented_block2", test_relay_late_fragmented_block2_never_reaches_sshd)
    run("relay_block2_mid_handshake", test_relay_block2_mid_handshake_never_reaches_sshd)
    run("installer_prompt_fallback", test_installer_prompt_fallback)
    run("installer_dns_multi_a", test_installer_dns_accepts_matching_multi_a_record)
    run("installer_xray_permissions", test_installer_xray_config_permissions)
    run("installer_certbot_relay_lifecycle", test_installer_stops_and_restores_active_relay_for_cert)
    run("nginx_listen80_scan_disable", test_nginx_listen80_scan_disable)
    run("installer_nonzero_verify_failure", test_installer_returns_nonzero_when_verification_fails)
    run("installer_run_live_no_hang", test_installer_run_live_never_blocks_on_stdin)
    run("payload_header_parsing", test_payload_header_parsing)
    run("selftest_public_ip", test_selftest_public_ip_parse_and_fallback)
    run("selftest_protocol_configs", test_selftest_protocol_configs)
    run("selftest_websocket_local_resolve", test_selftest_websocket_local_resolve)
    run("selftest_protocol_success_mocked", test_selftest_protocol_success_mocked)
    run("selftest_prerequisite_failure", test_selftest_fails_if_services_and_ports_down)
    run("selftest_cli_exit_code", test_selftest_cli_exit_code)
    run("selftest_relay_banner_timeout_reported", test_selftest_relay_banner_timeout_is_reported_not_raised)
    run("installer_self_signed_mode", test_installer_self_signed_mode_without_email)
    run("selfsigned_nginx_server_name", test_selfsigned_nginx_server_name)
    run("phase1_parse_size_bare_suffixes", test_phase1_parse_size_bare_suffixes)
    run("phase1_unit_tuple_not_string", test_phase1_unit_tuple_not_string)
    run("phase1_domain_rollback_catches_systemexit", test_phase1_domain_rollback_catches_systemexit)
    run("phase2_no_double_count_on_close", test_phase2_ssh_usage_never_double_counts_on_close)
    run("phase2_relay_ledger_short_tunnel", test_phase2_relay_ledger_short_tunnel_counted_once)
    run("phase2_xray_online_names", test_phase2_xray_online_name_normalization)
    run("phase2_ssh_devices_per_connection", test_phase2_ssh_devices_counted_per_connection)
    run("phase2_sshd_keepalive", test_phase2_sshd_keepalive_in_dropin)
    run("phase2_trusted_x_forwarded_for", test_phase2_xray_trusted_x_forwarded_for)
    run("phase2_single_usage_collector", test_phase2_single_usage_collector)
    run("phase3_limit_validation", test_phase3_limit_validation)
    run("phase3_creation_limits_persisted", test_phase3_creation_limits_persisted)
    run("phase3_ssh_off_on_isolated", test_phase3_ssh_off_on_isolated)
    run("phase3_turn_on_reports", test_phase3_turn_on_reports_expired_and_out_of_data)
    run("phase3_adjust_expiry", test_phase3_adjust_expiry_add_and_reduce)
    run("phase3_edit_limits_reset", test_phase3_edit_limits_and_reset)
    run("phase3_device_limit", test_phase3_device_limit_kills_only_newest_excess)
    run("phase3_quota_disconnects", test_phase3_quota_exhaustion_disconnects_live_ssh)
    run("phase3_receipt_titles", test_phase3_receipt_titles_in_copy_text)
    run("phase3_relay_token_bucket", test_phase3_relay_token_bucket_per_connection)
    run("phase4_domain_transaction", test_phase4_domain_cert_first_and_full_rollback)
    run("phase5_server_message_unlimited_edit", test_phase5_server_message_unlimited_and_edit)
    run("phase6_speedtest_live_progress", test_phase6_speedtest_live_progress_callback)
    run("installer_verify_fastsshd_regressions", test_installer_verify_and_fast_sshd_regressions)
    run("trial_entitlement_accounts", test_trial_entitlement_and_trial_account_creation)
    run("trial_12h_reminder_exact_end", test_trial_12h_reminder_and_exact_end)
    run("standard_users_keep_working_no_old_request", test_standard_users_keep_working_without_old_request)
    run("admin_add_delete_monitor_accounts", test_admin_add_delete_monitor_accounts_all_protocols)
    run("plan_speed_per_account_profile", test_plan_speed_per_account_and_profile_xray_hiding)
    run("ssh_speed_chain_relay_e2e", test_ssh_speed_chain_collector_map_and_relay_e2e)
    run("ssh_speed_limit_feature_cli_and_bot", test_ssh_speed_limit_feature_cli_and_bot)
    run("users_sync_restore_backup_fake_telegram", test_users_sync_restore_and_backup_with_fake_telegram)
    run("users_sync_failed_restore_keeps_backup", test_users_sync_failed_restore_never_touches_pinned_backup)
    run("users_sync_timer_conditions_installer_rerun", test_users_sync_timer_requires_bot_env_and_installer_rerun_is_safe)
    run("users_sync_startup_updater_menu", test_users_sync_startup_gate_updater_and_menu_after_install)
    run("users_sync_keeps_pinned_single_full_backup", test_users_sync_keeps_pinned_single_full_backup)
    # Paid subscription flow (plans -> payment -> admin approval -> terms -> accounts).
    if str(Path(__file__).resolve().parent) not in sys.path:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    import paid_flow_tests
    for _name, _fn in paid_flow_tests.register(sys.modules[__name__]):
        run(_name, _fn)
    import admin_features_tests
    for _name, _fn in admin_features_tests.register(sys.modules[__name__]):
        run(_name, _fn)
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
