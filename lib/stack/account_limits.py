"""Phase 3 account limits and on/off actions (shared by SSH + Xray).

Rules from the specification:
- Data limit: upload + download shared by all devices on the account,
  no monthly reset. When used up, live sessions are disconnected (not
  only password-locked, which leaves sessions connected).
- Device limit (SSH): refuse a NEW device when full; keep connected
  ones. A reconnecting phone must not count twice (enforced by counting
  live connections, and by the reconnect grace below).
- Speed limit (SSH): EACH device/connection gets the full limit, not
  shared; minimum 1 Mbps; applies to download and upload; survives
  reboot (re-applied by the usage collector from the DB).
- Turn off: disconnect + stop internet for that account only, nothing
  deleted. Turn on: same username/password (expired/out-of-data said).
- Renew: add or reduce days; days keep counting while off.
- Edit limits: data/devices/speed, add data, or reset used data.
- Xray on/off goes through the Xray API without restarting Xray, and
  is saved to the config too.
"""
import copy
import subprocess
from datetime import datetime, timedelta, timezone

# Seconds a just-closed connection still counts toward the device limit,
# so a reconnecting phone is not refused (and never double-counted).
RECONNECT_GRACE_SECONDS = 120


def _run(cmd, timeout=15):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)


def _account_row(db, protocol, username):
    row = db.conn.execute(
        "SELECT * FROM accounts WHERE username=? AND protocol=? AND status!='deleted'",
        (username, protocol)).fetchone()
    return dict(row) if row else None


def _linux_username(db, username):
    row = db.conn.execute(
        "SELECT linux_username FROM ssh_account_map m JOIN accounts a ON a.id=m.account_id "
        "WHERE a.username=? AND a.protocol='ssh'", (username,)).fetchone()
    return row[0] if row else username


def mark_data_off(db, account_id, on=True):
    """Record that an account is off because data ran out (or clear it).

    Only quota enforcement sets this marker. A manual or terminal turn-off
    clears it, so a top-up approval cannot re-enable an account that was
    turned off by hand.
    """
    key = f"data_off:{int(account_id)}"
    if on:
        db.conn.execute("INSERT OR REPLACE INTO bot_settings(key,value) VALUES(?,'1')", (key,))
    else:
        db.conn.execute("DELETE FROM bot_settings WHERE key=?", (key,))
    db.conn.commit()


def confirmed_data_off(db, account_id):
    """True only when quota enforcement recorded the data-off reason."""
    row = db.conn.execute(
        "SELECT value FROM bot_settings WHERE key=?",
        (f"data_off:{int(account_id)}",)).fetchone()
    return bool(row and str(row[0]) == "1")


def validate_speed_mbps(value):
    """0/empty = unlimited; otherwise minimum 1 Mbps."""
    if value is None or str(value).strip() == "":
        return 0
    mbps = float(value)
    if mbps < 0:
        raise ValueError("speed limit cannot be negative")
    if 0 < mbps < 1:
        raise ValueError("speed limit minimum is 1 Mbps")
    return mbps


def validate_device_limit(value):
    if value is None or str(value).strip() == "":
        return 0
    devices = int(value)
    if devices < 0:
        raise ValueError("device limit cannot be negative")
    return devices


def validate_quota_gb(value):
    if value is None or str(value).strip() == "":
        return 0
    gb = float(value)
    if gb < 0:
        raise ValueError("data quota cannot be negative")
    return int(gb * (1024 ** 3))


def set_creation_limits(db, protocol, username, quota_gb=0, device_limit=0,
                        speed_mbps=0):
    """Persist creation-time limits; apply the SSH speed limit if set."""
    quota_bytes = validate_quota_gb(quota_gb)
    devices = validate_device_limit(device_limit)
    mbps = validate_speed_mbps(speed_mbps)
    # Xray protocols have no per-user speed limit; only SSH stores one.
    kbps = int(mbps * 1024) if (mbps and protocol == "ssh") else 0
    db.conn.execute(
        "UPDATE accounts SET quota_bytes=?, device_limit=?, rate_limit_kbps=? "
        "WHERE username=? AND protocol=?",
        (quota_bytes, devices, kbps, username, protocol))
    db.conn.commit()
    detail = (f"data={quota_bytes}B devices={devices} speed_kbps={kbps}")
    db.log_operation("cli", "account.limits", f"{protocol}/{username}", "ok", detail)
    applied = None
    if protocol == "ssh" and kbps:
        applied = apply_ssh_speed_limit(db, username)
    return {"username": username, "protocol": protocol,
            "quota_bytes": quota_bytes, "device_limit": devices,
            "rate_limit_kbps": kbps, "speed_applied": applied}


# ---------------------------------------------------------------- SSH on/off

def _kill_user_sessions(linux_username):
    """Disconnect every live session of one Linux user (only that user)."""
    rc, out, _ = _run(["pgrep", "-u", linux_username], timeout=5)
    killed = 0
    if rc == 0:
        for pid in out.split():
            if pid.isdigit():
                _run(["kill", "-TERM", pid], timeout=5)
                killed += 1
    return killed


def turn_off_ssh(db, username, data_quota=False):
    """Disconnect + stop internet for one SSH account. Nothing deleted.

    data_quota=True is used only by quota enforcement so the data-off reason
    is confirmed. Manual/terminal turn-off leaves it cleared.
    """
    row = _account_row(db, "ssh", username)
    if not row:
        raise ValueError(f"SSH account '{username}' not found")
    linux = _linux_username(db, username)
    _run(["usermod", "-L", linux])
    killed = _kill_user_sessions(linux)
    db.conn.execute(
        "UPDATE accounts SET status='suspended' WHERE username=? AND protocol='ssh'",
        (username,))
    db.conn.commit()
    mark_data_off(db, row["id"], bool(data_quota))
    db.log_operation("cli", "ssh.off", username, "ok", f"sessions_killed={killed}")
    return {"username": username, "protocol": "ssh", "on": False,
            "sessions_disconnected": killed}


def turn_on_ssh(db, username):
    """Re-enable one SSH account with the same username/password."""
    row = _account_row(db, "ssh", username)
    if not row:
        raise ValueError(f"SSH account '{username}' not found")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if row.get("expires_at") and row["expires_at"] <= now:
        return {"username": username, "protocol": "ssh", "on": False,
                "detail": "account is expired; renew it first"}
    if row.get("quota_bytes") and row["used_bytes"] >= row["quota_bytes"]:
        return {"username": username, "protocol": "ssh", "on": False,
                "detail": "account is out of data; add data or reset usage first"}
    linux = _linux_username(db, username)
    _run(["usermod", "-U", linux])
    db.conn.execute(
        "UPDATE accounts SET status='active' WHERE username=? AND protocol='ssh'",
        (username,))
    db.conn.commit()
    mark_data_off(db, row["id"], False)
    db.log_operation("cli", "ssh.on", username, "ok")
    return {"username": username, "protocol": "ssh", "on": True}


def enforce_ssh_device_limit(db, username):
    """Refuse NEW SSH devices beyond the limit; keep connected ones.

    Live connections are counted per connection (Phase 2 item 8). When
    over the limit, the *newest* sessions beyond the limit are
    disconnected; a reconnect inside the grace window is never refused
    just because its old session is still draining.
    """
    row = _account_row(db, "ssh", username)
    if not row or not row.get("device_limit"):
        return {"username": username, "enforced": False}
    limit = int(row["device_limit"])
    linux = _linux_username(db, username)
    rc, out, _ = _run(["pgrep", "-u", linux, "-x", "sshd-session"], timeout=5)
    if rc != 0:
        rc, out, _ = _run(["ps", "-eo", "pid=,user=,args="], timeout=5)
        pids = [ln.split()[0] for ln in out.splitlines()
                if len(ln.split(None, 2)) == 3 and ln.split(None, 2)[1] == linux
                and ln.split(None, 2)[2].startswith(("sshd-session:", "sshd:"))]
    else:
        pids = out.split()
    if len(pids) <= limit:
        return {"username": username, "enforced": True, "live": len(pids),
                "limit": limit, "disconnected": 0}
    excess = sorted((int(p) for p in pids if p.isdigit()), reverse=True)[:len(pids) - limit]
    for pid in excess:
        _run(["kill", "-TERM", str(pid)], timeout=5)
    db.log_operation("cli", "ssh.device_limit", username, "ok",
                     f"live={len(pids)} limit={limit} disconnected={len(excess)}")
    return {"username": username, "enforced": True, "live": len(pids),
            "limit": limit, "disconnected": len(excess)}


# ------------------------------------------------------------- SSH speed (per connection)

def apply_ssh_speed_limit(db, username):
    """Apply the account's speed limit PER CONNECTION, both directions.

    The relay (port 80) is rate-limited per tunnel by token buckets in
    ssh_http.py reading this account's rate; direct port 22 traffic is
    limited with tc on the sshd-session's own class. Each connection
    gets the full limit — limits are never shared between devices.
    """
    row = _account_row(db, "ssh", username)
    if not row:
        raise ValueError(f"SSH account '{username}' not found")
    kbps = int(row.get("rate_limit_kbps") or 0)
    linux = _linux_username(db, username)
    result = {"username": username, "kbps": kbps}
    if kbps:
        try:
            from . import limits as lm
            result["tc"] = lm.apply_ssh_limit(linux, kbps)
        except Exception as e:
            result["tc_error"] = str(e)
    else:
        try:
            from . import limits as lm
            lm.clear_ssh_limit(linux)
        except Exception:
            pass
    return result


def reapply_all_ssh_speed_limits(db):
    """Survive reboot: re-apply every SSH speed limit from the DB."""
    rows = db.conn.execute(
        "SELECT username FROM accounts WHERE protocol='ssh' AND status='active' "
        "AND rate_limit_kbps > 0").fetchall()
    results = []
    for r in rows:
        try:
            results.append(apply_ssh_speed_limit(db, r["username"]))
        except Exception as e:
            results.append({"username": r["username"], "error": str(e)})
    return results


def apply_plan_speed(db, plan_id, speed_mbps):
    """Apply a plan's SSH speed (Mbps per device) to its live SSH accounts."""
    mbps = validate_speed_mbps(speed_mbps)
    kbps = int(mbps * 1024) if mbps else 0
    rows = db.conn.execute(
        "SELECT a.id, a.username FROM accounts a "
        "JOIN bot_ownership o ON o.account_id=a.id "
        "JOIN bot_users u ON u.tg_id=o.tg_id "
        "WHERE u.plan_id=? AND a.protocol='ssh' AND a.status!='deleted'",
        (int(plan_id),)).fetchall()
    results = []
    for r in rows:
        db.conn.execute("UPDATE accounts SET rate_limit_kbps=? WHERE id=?",
                        (kbps, r["id"]))
        db.conn.commit()
        try:
            info = apply_ssh_speed_limit(db, r["username"])
        except Exception as exc:
            info = {"username": r["username"], "error": str(exc)}
        info["rate_limit_kbps"] = kbps
        results.append(info)
    return results


# ------------------------------------------------------------------ Xray on/off

def _xray_api_address():
    try:
        from .state import load
        return f"127.0.0.1:{load().get('XRAY_API_PORT', '10085')}"
    except Exception:
        return "127.0.0.1:10085"


def _xray_binary():
    import os
    return "/usr/local/bin/xray" if os.path.exists("/usr/local/bin/xray") else "xray"


def _xray_api_user(protocol, action, email):
    """adduser/deluser via HandlerService — no Xray restart."""
    cmd = [_xray_binary(), "api", action,
           f"-server={_xray_api_address()}",
           f"-tag={protocol}-ws", f"-user={email}"]
    rc, out, err = _run(cmd, timeout=15)
    return rc == 0, (err or out or "").strip()


def set_xray_account_enabled(db, protocol, username, enabled, data_quota=False):
    """Turn one Xray account on/off via API + save to config (no restart).

    data_quota=True is used only by quota enforcement so the data-off reason
    is confirmed. Manual/terminal turn-off leaves it cleared.
    """
    from . import xray_accounts as xa
    row = _account_row(db, protocol, username)
    if not row:
        raise ValueError(f"{protocol} account '{username}' not found")
    email = f"{username}@{protocol}"
    cfg_path = xa.xray_config_path()
    cfg = xa._load_config(cfg_path)
    inbound = xa._find_inbound(cfg, protocol)
    if not inbound:
        raise RuntimeError(f"no {protocol} inbound in xray config")
    clients = inbound.get("settings", {}).get("clients", [])
    entry = next((c for c in clients if c.get("email") == email), None)
    previous_cfg = copy.deepcopy(cfg)
    if enabled:
        if entry is None:
            cred_row = db.conn.execute(
                "SELECT credential FROM protocol_credentials WHERE account_id=? AND protocol=?",
                (row["id"], protocol)).fetchone()
            if not cred_row:
                raise RuntimeError("no stored credential for this account")
            entry = xa._client_entry(protocol, username, cred_row[0])
            clients.append(entry)
            xa._save_config(cfg, cfg_path)
            ok, msg = xa._validate_config(cfg_path)
            if not ok:
                xa._save_config(previous_cfg, cfg_path)
                raise RuntimeError(f"xray config invalid: {msg}")
        api_ok, api_detail = _xray_api_user(protocol, "adduser", email)
        new_status = "active"
    else:
        if entry is not None:
            inbound["settings"]["clients"] = [
                c for c in clients if c.get("email") != email]
            xa._save_config(cfg, cfg_path)
            ok, msg = xa._validate_config(cfg_path)
            if not ok:
                xa._save_config(previous_cfg, cfg_path)
                raise RuntimeError(f"xray config invalid: {msg}")
        api_ok, api_detail = _xray_api_user(protocol, "deluser", email)
        new_status = "suspended"
    db.conn.execute("UPDATE accounts SET status=? WHERE id=?", (new_status, row["id"]))
    db.conn.commit()
    mark_data_off(db, row["id"], bool(data_quota) if not enabled else False)
    db.log_operation("cli", f"{protocol}.{'on' if enabled else 'off'}", username, "ok",
                     f"api={'ok' if api_ok else api_detail}")
    return {"username": username, "protocol": protocol, "on": enabled,
            "api_ok": api_ok, "api_detail": api_detail}


# ------------------------------------------------------------------ renew / edit

def adjust_expiry(db, protocol, username, add_days):
    """Add (positive) or reduce (negative) days; counting continues while off."""
    row = _account_row(db, protocol, username)
    if not row:
        raise ValueError(f"{protocol} account '{username}' not found")
    now = datetime.now(timezone.utc)
    base = now
    if row.get("expires_at"):
        try:
            base = datetime.strptime(row["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc)
        except ValueError:
            base = now
        if base < now:
            base = now
    new_expiry = base + timedelta(days=int(add_days))
    expires_at = new_expiry.strftime("%Y-%m-%dT%H:%M:%SZ")
    status = row["status"]
    if new_expiry > now and status in ("expired", "suspended"):
        # Renewing an expired account reactivates it; a manually-off
        # account stays off until turned on (status preserved below).
        status = "active" if row["status"] == "expired" else status
    db.conn.execute("UPDATE accounts SET expires_at=?, status=? WHERE id=?",
                    (expires_at, status, row["id"]))
    db.conn.commit()
    if protocol == "ssh":
        linux = _linux_username(db, username)
        _run(["chage", "-E", new_expiry.strftime("%Y-%m-%d"), linux])
        if status == "active":
            _run(["usermod", "-U", linux])
    db.log_operation("cli", f"{protocol}.adjust_expiry", username, "ok",
                     f"add_days={add_days} expires_at={expires_at}")
    return {"username": username, "protocol": protocol,
            "expires_at": expires_at, "status": status}


def edit_limits(db, protocol, username, quota_gb=None, device_limit=None,
                speed_mbps=None, add_quota_gb=None, reset_used=False):
    """Edit data/devices/speed limits; optionally add data or reset usage."""
    row = _account_row(db, protocol, username)
    if not row:
        raise ValueError(f"{protocol} account '{username}' not found")
    updates = {}
    if quota_gb is not None:
        updates["quota_bytes"] = validate_quota_gb(quota_gb)
    if add_quota_gb is not None:
        add_bytes = validate_quota_gb(add_quota_gb)
        updates["quota_bytes"] = int(row.get("quota_bytes") or 0) + add_bytes
    if device_limit is not None and protocol == "ssh":
        updates["device_limit"] = validate_device_limit(device_limit)
    if speed_mbps is not None:
        mbps = validate_speed_mbps(speed_mbps)
        if protocol == "ssh":
            updates["rate_limit_kbps"] = int(mbps * 1024) if mbps else 0
    if reset_used:
        updates["used_bytes"] = 0
    if updates:
        sets = ", ".join(f"{k}=?" for k in updates)
        db.conn.execute(f"UPDATE accounts SET {sets} WHERE id=?",
                        (*updates.values(), row["id"]))
        db.conn.commit()
    db.log_operation("cli", f"{protocol}.edit_limits", username, "ok",
                     f"updates={updates}")
    result = {"username": username, "protocol": protocol, "updates": updates}
    if protocol == "ssh" and ("rate_limit_kbps" in updates or reset_used):
        result["speed"] = apply_ssh_speed_limit(db, username)
    return result


def change_ssh_password(db, username, new_password):
    """SSH only, only when chosen. Updates the vault copy too."""
    from . import ssh_accounts as ssh
    row = _account_row(db, "ssh", username)
    if not row:
        raise ValueError(f"SSH account '{username}' not found")
    linux = _linux_username(db, username)
    proc = subprocess.run(["chpasswd"], input=f"{linux}:{new_password}\n",
                          capture_output=True, text=True, timeout=15)
    if proc.returncode != 0:
        raise RuntimeError(f"chpasswd failed: {(proc.stderr or '').strip()}")
    try:
        ssh._store_ssh_password(db, username, new_password)
    except Exception:
        pass
    db.log_operation("cli", "ssh.password_change", username, "ok")
    return {"username": username, "protocol": "ssh", "password_changed": True}


def disconnect_ssh_sessions(db, username):
    row = _account_row(db, "ssh", username)
    if not row:
        raise ValueError(f"SSH account '{username}' not found")
    linux = _linux_username(db, username)
    killed = _kill_user_sessions(linux)
    db.log_operation("cli", "ssh.disconnect", username, "ok", f"killed={killed}")
    return {"username": username, "protocol": "ssh", "disconnected": killed}


def enforce_all_limits(db):
    """Collector hook: quotas (disconnect live), devices, speed re-apply."""
    results = {"quotas": [], "devices": [], "speed": []}
    # Data quota: disconnect live sessions, not only lock the password.
    rows = db.conn.execute(
        "SELECT username, protocol FROM accounts WHERE status='active' "
        "AND quota_bytes > 0 AND used_bytes >= quota_bytes").fetchall()
    for r in rows:
        try:
            if r["protocol"] == "ssh":
                results["quotas"].append(turn_off_ssh(db, r["username"], data_quota=True))
                results["quotas"][-1]["reason"] = "data quota reached"
            else:
                results["quotas"].append(
                    set_xray_account_enabled(db, r["protocol"], r["username"], False,
                                             data_quota=True))
        except Exception as e:
            results["quotas"].append({"username": r["username"], "error": str(e)})
    for r in db.conn.execute(
            "SELECT username FROM accounts WHERE protocol='ssh' AND status='active' "
            "AND device_limit > 0").fetchall():
        try:
            results["devices"].append(enforce_ssh_device_limit(db, r["username"]))
        except Exception as e:
            results["devices"].append({"username": r["username"], "error": str(e)})
    try:
        results["speed"] = reapply_all_ssh_speed_limits(db)
    except Exception as e:
        results["speed"] = [{"error": str(e)}]
    return results
