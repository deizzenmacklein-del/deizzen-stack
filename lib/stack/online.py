"""Authenticated account presence, not raw proxy TCP connection counts."""
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor


def _run(cmd, timeout=4):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)


def _ssh_accounts(db):
    rows = db.conn.execute(
        "SELECT a.username, m.linux_username FROM accounts a "
        "JOIN ssh_account_map m ON m.account_id=a.id WHERE a.status='active'"
    ).fetchall()
    return {r["linux_username"]: r["username"] for r in rows}


def _ssh_sessions(managed):
    """Return managed usernames and informational unmanaged admin sessions."""
    online, admin = set(), []
    who_ok = False
    rc, out, _ = _run(["who", "-u"], timeout=2)
    if rc == 0:
        who_ok = True
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 2:
                continue
            user, tty = parts[0], parts[1]
            source = parts[-1].strip("()") if parts[-1].startswith("(") else "local"
            if user in managed:
                online.add(user)
            else:
                admin.append({"user": user, "tty": tty, "source": source})
    rc, out, _ = _run(["ps", "-eo", "user:32=,pid=,tty=,args="], timeout=2)
    if rc == 0:
        who_ok = True
        for line in out.splitlines():
            parts = line.split(None, 3)
            if len(parts) < 4 or not parts[3].startswith(("sshd-session:", "sshd:")):
                continue
            user, pid, tty = parts[:3]
            if user in managed:
                online.add(user)
            elif tty != "?":
                admin.append({"user": user, "tty": tty, "source": "ssh"})
    return {"accounts": sorted(online), "admin_sessions": admin,
            "available": who_ok}


def _api_address():
    try:
        from .state import load
        return f"127.0.0.1:{load().get('XRAY_API_PORT', '10085')}"
    except Exception:
        return "127.0.0.1:10085"


def _stat_value(output):
    try:
        data = json.loads(output)
    except (ValueError, TypeError):
        return 0
    stat = data.get("stat", {}) if isinstance(data, dict) else {}
    if not isinstance(stat, dict):
        return 0
    try:
        return max(0, int(stat.get("value", 0) or 0))
    except (ValueError, TypeError):
        return 0


def _xray_online(emails):
    """Use the installed Xray API; fall back to older per-email online calls."""
    if _run(["systemctl", "is-active", "xray"], timeout=2)[1] != "active":
        return {"emails": [], "available": False}
    xray = "/usr/local/bin/xray" if os.path.exists("/usr/local/bin/xray") else "xray"
    server = _api_address()
    rc, out, err = _run([xray, "api", "statsgetallonlineusers", f"-server={server}"], timeout=4)
    if rc == 0:
        try:
            response = json.loads(out)
            users = response.get("users") if isinstance(response, dict) else None
        except (ValueError, TypeError):
            users = None
        if isinstance(users, list):
            return {"emails": sorted({str(u).strip() for u in users if str(u).strip()}),
                    "available": True, "source": "getallonlineusers"}

    def query(email):
        rc, out, _ = _run([xray, "api", "statsonline", f"-server={server}",
                           f"-email={email}"], timeout=3)
        return rc, email, _stat_value(out)

    with ThreadPoolExecutor(max_workers=6) as pool:
        result = list(pool.map(query, emails))
    found = [email for rc, email, value in result if rc == 0 and value > 0]
    # An API outage/policy error is not proof that all accounts are offline.
    available = any(rc == 0 for rc, _, _ in result)
    return {"emails": sorted(found), "available": available,
            "source": "statsonline-fallback" if available else "unavailable"}


def snapshot(db):
    """Collect one live snapshot; admin SSH sessions are not VPN presence."""
    managed = _ssh_accounts(db)
    ssh = _ssh_sessions(managed)
    xray_accounts = db.conn.execute(
        "SELECT username, protocol FROM accounts WHERE status='active' "
        "AND protocol IN ('trojan','vless','vmess')").fetchall()
    from . import xray_stats
    configured = xray_stats.client_protocols()
    # Include legacy/manual clients as well as accounts in the Deizzen DB.
    emails = sorted(set(configured) | {f"{r['username']}@{r['protocol']}" for r in xray_accounts})
    xray = _xray_online(emails)
    xray["protocol_by_email"] = configured
    return {"ssh": ssh, "xray": xray,
            "ssh_usernames": [managed[u] for u in ssh["accounts"]],
            "ssh_account_count": len(managed)}
