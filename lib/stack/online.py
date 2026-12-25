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
    """Return managed usernames, per-account live connection counts, and
    informational unmanaged admin sessions.

    Phase 2 item 8: presence is a COUNT of live connections per account,
    not a set of usernames — two devices on one account must show as 2.
    """
    online, admin = set(), []
    devices = {}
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
                devices[user] = devices.get(user, 0) + 1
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
            "devices_by_user": _devices_by_user(devices, managed, out if rc == 0 else ""),
            "available": who_ok}


def _devices_by_user(who_counts, managed, ps_out):
    """Live SSH connections per Linux username.

    `who -u` gives one line per login (per tty/device). The ps pass gives
    one sshd-session pid per live connection. Prefer the per-user pid
    count when ps data is present; fall back to the who counts.
    """
    per_user_pids = {}
    for line in (ps_out or "").splitlines():
        parts = line.split(None, 3)
        if len(parts) < 4 or not parts[3].startswith(("sshd-session:", "sshd:")):
            continue
        user, pid = parts[0], parts[1]
        if user in managed:
            try:
                per_user_pids.setdefault(user, set()).add(int(pid))
            except (TypeError, ValueError):
                continue
    out = {}
    for user in set(who_counts) | set(per_user_pids):
        if user in per_user_pids:
            out[user] = max(len(per_user_pids[user]), who_counts.get(user, 0))
        else:
            out[user] = who_counts.get(user, 0)
    return {u: n for u, n in out.items() if n > 0}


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
            # Phase 2 item 6: current Xray returns names like
            # "user>>>alice@vless>>>online"; strip prefix/suffix so the
            # email matches the configured account email.
            from .ssh_usage import normalize_xray_online_name
            return {"emails": sorted({normalize_xray_online_name(u) for u in users
                                       if normalize_xray_online_name(u)}),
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
    devices_by_account = {}
    for linux_user, count in (ssh.get("devices_by_user") or {}).items():
        account = managed.get(linux_user)
        if account:
            devices_by_account[account] = devices_by_account.get(account, 0) + int(count)
    return {"ssh": ssh, "xray": xray,
            "ssh_devices_by_account": devices_by_account,
            "ssh_device_count": sum(devices_by_account.values()),
            "ssh_usernames": [managed[u] for u in ssh["accounts"]],
            "ssh_account_count": len(managed)}
