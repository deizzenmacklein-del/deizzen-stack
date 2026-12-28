"""Torrent blocking: Xray routing + sniffing block, partial SSH detection.

Xray: a routing rule sends sniffed BitTorrent traffic to a blackhole outbound.
SSH: encrypted tunnels cannot be inspected safely; only established sshd
forwarded connections to common BitTorrent ports are detected (best effort)
through ``ss -tunp``. No browsing history is stored: only per-account attempt
counts and the last attempt time.
"""
import copy
import re
import subprocess
from datetime import datetime, timezone

from . import bot_store as bs
from . import vps_expiry as vx

TORRENT_PORTS = frozenset(
    list(range(6881, 6890)) + [6969, 51413, 16881]
)
SEEN_TTL_SECONDS = 600
_SEEN = {}

SSH_LIMIT_NOTE = (
    "ℹ️ SSH is only partly protected: common BitTorrent ports opened through "
    "sshd are detected after they start. Encrypted BitTorrent inside a tunnel "
    "cannot be blocked. No browsing history is logged."
)
XRAY_NOTE = "✅ Xray: BitTorrent is blocked with routing and sniffing."


def _iso(now_dt):
    return now_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value):
    return vx.parse_ts(value)


def is_on(db):
    return bs.get_setting(db, "torrent_on", "1") != "0"


def set_on_setting(db, on):
    bs.set_setting(db, "torrent_on", "1" if on else "0")


# ------------------------------------------------------------------ Xray rules

def _is_bt_rule(rule):
    if not isinstance(rule, dict):
        return False
    protos = rule.get("protocol")
    if isinstance(protos, str):
        protos = [protos]
    if not isinstance(protos, list):
        return False
    return any(str(p).lower() == "bittorrent" for p in protos)


def apply_xray_block(cfg, enabled):
    """Return (new_cfg, changed). Adds/removes the BitTorrent rule safely."""
    cfg = copy.deepcopy(cfg or {})
    changed = False
    if enabled:
        for inb in cfg.get("inbounds") or []:
            if not isinstance(inb, dict):
                continue
            sniff = inb.get("sniffing")
            if not isinstance(sniff, dict):
                sniff = {}
                inb["sniffing"] = sniff
                changed = True
            if not sniff.get("enabled"):
                sniff["enabled"] = True
                changed = True
            dest = sniff.get("destOverride")
            if not isinstance(dest, list):
                dest = []
                sniff["destOverride"] = dest
            for item in ("http", "tls", "quic"):
                if item not in dest:
                    dest.append(item)
                    changed = True
        outbounds = cfg.get("outbounds")
        if not isinstance(outbounds, list):
            outbounds = []
            cfg["outbounds"] = outbounds
            changed = True
        if not any(isinstance(o, dict) and o.get("tag") == "block" for o in outbounds):
            outbounds.append({"protocol": "blackhole", "tag": "block"})
            changed = True
        routing = cfg.get("routing")
        if not isinstance(routing, dict):
            routing = {}
            cfg["routing"] = routing
            changed = True
        rules = routing.get("rules")
        if not isinstance(rules, list):
            rules = []
            routing["rules"] = rules
            changed = True
        if not any(_is_bt_rule(r) for r in rules):
            rules.insert(0, {"type": "field", "protocol": ["bittorrent"],
                             "outboundTag": "block"})
            changed = True
    else:
        routing = cfg.get("routing")
        if isinstance(routing, dict) and isinstance(routing.get("rules"), list):
            rules = routing["rules"]
            kept = [r for r in rules if not _is_bt_rule(r)]
            if len(kept) != len(rules):
                routing["rules"] = kept
                changed = True
    return cfg, changed


def set_blocking(db, enabled, activate=True):
    """Apply the Xray block state and save the setting (rollback on failure)."""
    from . import xray_accounts as xa
    cfg_path = xa.xray_config_path()
    cfg = xa._load_config(cfg_path)
    previous = copy.deepcopy(cfg)
    new_cfg, changed = apply_xray_block(cfg, enabled)
    if changed and activate:
        xa._save_validate_activate(new_cfg, cfg_path, previous)
    set_on_setting(db, enabled)
    bs.set_setting(db, "torrent_xray_applied", "1" if enabled else "0")
    return {"ok": True, "enabled": bool(enabled), "changed": bool(changed)}


def ensure_applied(db):
    """Apply the saved ON state once at bot start (never twice)."""
    if not is_on(db):
        if bs.get_setting(db, "torrent_xray_applied", "") == "1":
            try:
                return set_blocking(db, False)
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        return {"ok": True, "changed": False}
    if bs.get_setting(db, "torrent_xray_applied", "") == "1":
        return {"ok": True, "changed": False}
    try:
        return set_blocking(db, True)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# ------------------------------------------------------------------ attempts

def _day(tz_name, now_dt):
    return now_dt.astimezone(vx._zone(tz_name)).date().isoformat()


def record_attempt(db, account_id, username, protocol, count=1, now=None,
                   tz_name="Africa/Nairobi"):
    now_dt = vx._now(now)
    stamp = _iso(now_dt)
    day = _day(tz_name, now_dt)
    aid = int(account_id)
    count = max(1, int(count))
    row = db.conn.execute(
        "SELECT attempts FROM bot_torrent_attempts WHERE account_id=?", (aid,)).fetchone()
    if row:
        db.conn.execute(
            "UPDATE bot_torrent_attempts SET attempts=attempts+?, last_at=?, "
            "username=?, protocol=? WHERE account_id=?",
            (count, stamp, username, protocol, aid))
    else:
        db.conn.execute(
            "INSERT INTO bot_torrent_attempts (account_id, username, protocol, attempts, last_at) "
            "VALUES (?,?,?,?,?)", (aid, username, protocol, count, stamp))
    db.conn.execute(
        "INSERT INTO bot_torrent_daily (day, account_id, count) VALUES (?,?,?) "
        "ON CONFLICT(day, account_id) DO UPDATE SET count=count+excluded.count",
        (day, aid, count))
    db.conn.commit()
    return aid


def blocked_today(db, tz_name="Africa/Nairobi", now=None):
    day = _day(tz_name, vx._now(now))
    try:
        return int(db.conn.execute(
            "SELECT COALESCE(SUM(count),0) FROM bot_torrent_daily WHERE day=?",
            (day,)).fetchone()[0])
    except Exception:
        return 0


def top_today(db, tz_name="Africa/Nairobi", now=None):
    day = _day(tz_name, vx._now(now))
    try:
        row = db.conn.execute(
            "SELECT d.account_id, d.count, COALESCE(a.username, t.username) AS username, "
            "COALESCE(a.protocol, t.protocol) AS protocol, a.status AS status "
            "FROM bot_torrent_daily d "
            "LEFT JOIN bot_torrent_attempts t ON t.account_id=d.account_id "
            "LEFT JOIN accounts a ON a.id=d.account_id "
            "WHERE d.day=? AND d.count > 0 ORDER BY d.count DESC, d.account_id ASC LIMIT 1",
            (day,)).fetchone()
        return dict(row) if row else None
    except Exception:
        return None


def attempt_info(db, account_id, tz_name="Africa/Nairobi", now=None):
    day = _day(tz_name, vx._now(now))
    row = db.conn.execute(
        "SELECT account_id, username, protocol, attempts, last_at, warned_at "
        "FROM bot_torrent_attempts WHERE account_id=?", (int(account_id),)).fetchone()
    info = dict(row) if row else {
        "account_id": int(account_id), "username": "", "protocol": "",
        "attempts": 0, "last_at": None, "warned_at": None}
    try:
        info["today"] = int(db.conn.execute(
            "SELECT COALESCE(SUM(count),0) FROM bot_torrent_daily WHERE day=? AND account_id=?",
            (day, int(account_id))).fetchone()[0])
    except Exception:
        info["today"] = 0
    return info


def list_accounts(db, tz_name="Africa/Nairobi", now=None):
    day = _day(tz_name, vx._now(now))
    rows = db.conn.execute(
        "SELECT t.account_id, COALESCE(a.username, t.username) AS username, "
        "COALESCE(a.protocol, t.protocol) AS protocol, a.status AS status, "
        "t.attempts, t.last_at, t.warned_at, "
        "COALESCE((SELECT d.count FROM bot_torrent_daily d "
        "          WHERE d.account_id=t.account_id AND d.day=?), 0) AS today "
        "FROM bot_torrent_attempts t LEFT JOIN accounts a ON a.id=t.account_id "
        "WHERE t.attempts > 0 ORDER BY t.attempts DESC, t.last_at DESC, t.account_id ASC",
        (day,)).fetchall()
    return [dict(r) for r in rows]


def mark_warned(db, account_id, now=None):
    stamp = _iso(vx._now(now))
    db.conn.execute("UPDATE bot_torrent_attempts SET warned_at=? WHERE account_id=?",
                    (stamp, int(account_id)))
    db.conn.commit()
    return stamp


def clear_account(db, account_id):
    aid = int(account_id)
    db.conn.execute("DELETE FROM bot_torrent_attempts WHERE account_id=?", (aid,))
    db.conn.execute("DELETE FROM bot_torrent_daily WHERE account_id=?", (aid,))
    db.conn.commit()


def account_for_username(db, username):
    row = db.conn.execute(
        "SELECT id, username, protocol, status, expires_at FROM accounts "
        "WHERE username=? AND status != 'deleted' ORDER BY id LIMIT 1",
        (str(username or ""),)).fetchone()
    return dict(row) if row else None


# ------------------------------------------------------------------ SSH detection

def _run(cmd, timeout=5):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except Exception as exc:
        return 1, "", str(exc)


def _peer_port(token):
    if ":" not in str(token):
        return None
    try:
        return int(str(token).rsplit(":", 1)[-1])
    except ValueError:
        return None


def read_torrent_sockets():
    """Established sshd connections to common BitTorrent ports (best effort)."""
    rc, out, _err = _run(["ss", "-tunpH", "state", "established"])
    if rc != 0:
        return []
    hits = []
    for line in out.splitlines():
        if "sshd" not in line:
            continue
        parts = line.split()
        if len(parts) < 6:
            continue
        port = _peer_port(parts[5])
        if port not in TORRENT_PORTS:
            continue
        match = re.search(r"pid=(\d+)", line)
        if not match:
            continue
        hits.append((int(match.group(1)), port, parts[5]))
    return hits


def user_for_pid(pid):
    rc, out, _err = _run(["ps", "-o", "user=", "-p", str(int(pid))])
    if rc != 0:
        return ""
    return out.strip().splitlines()[0].strip() if out.strip() else ""


def reset_seen():
    _SEEN.clear()


def scan_ssh_attempts(db, now=None, sockets=None, user_lookup=None,
                      tz_name="Africa/Nairobi"):
    """Record SSH BitTorrent-port attempts per SSH account (never suspends)."""
    now_dt = vx._now(now)
    items = read_torrent_sockets() if sockets is None else sockets
    lookup = user_lookup or user_for_pid
    grouped = {}
    for item in items:
        try:
            pid, port = int(item[0]), int(item[1])
        except (TypeError, ValueError, IndexError):
            continue
        if port not in TORRENT_PORTS:
            continue
        peer = item[2] if len(item) > 2 else ""
        key = (int(pid), int(port), str(peer))
        stamp = now_dt.timestamp()
        if key in _SEEN and stamp - _SEEN[key] < SEEN_TTL_SECONDS:
            continue
        linux_user = lookup(pid) or ""
        if not linux_user:
            continue
        row = db.conn.execute(
            "SELECT a.id, a.username, a.protocol FROM accounts a "
            "JOIN ssh_account_map m ON m.account_id=a.id "
            "WHERE m.linux_username=? AND a.status='active' LIMIT 1",
            (linux_user,)).fetchone()
        if not row:
            continue
        _SEEN[key] = stamp
        gkey = (int(row["id"]), row["username"], row["protocol"])
        grouped[gkey] = grouped.get(gkey, 0) + 1
    out = []
    for (aid, uname, proto), count in grouped.items():
        record_attempt(db, aid, uname, proto, count=count, now=now_dt, tz_name=tz_name)
        out.append({"account_id": aid, "username": uname, "protocol": proto,
                    "count": count})
    return out
