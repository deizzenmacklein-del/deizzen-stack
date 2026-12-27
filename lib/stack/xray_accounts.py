"""Deizzen Stack Xray account manager — VLESS, VMess, Trojan."""
import copy
import json
import os
import secrets
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_XRAY_CONFIG = Path("/usr/local/etc/xray/config.json")
XRAY_BIN = Path("/usr/local/bin/xray")
PROTOCOLS = ("vless", "vmess", "trojan")
CRED_KIND = {"vless": "uuid", "vmess": "uuid", "trojan": "password"}

def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def xray_config_path():
    env = os.environ.get("DEIZZEN_XRAY_CONFIG")
    if env:
        return Path(env)
    return DEFAULT_XRAY_CONFIG

def _run(cmd, timeout=10):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except Exception as e:
        return 1, "", str(e)

def _load_config(path=None):
    p = path or xray_config_path()
    if not p.exists():
        raise RuntimeError(f"xray config not found: {p}")
    return json.loads(p.read_text())

def _save_config(cfg, path=None):
    p = path or xray_config_path()
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n")
    os.replace(tmp, p)

def _validate_config(path=None):
    p = path or xray_config_path()
    if not XRAY_BIN.exists():
        return True, "xray binary not present — validation skipped"
    rc, out, err = _run([str(XRAY_BIN), "-test", "-config", str(p)])
    lines = (err or out or "").splitlines()
    msg = lines[-1] if lines else ""
    return rc == 0, msg

def _uses_managed_xray_service(path):
    """True when mutations affect the Xray systemd service installed by this app."""
    return (Path(path) == DEFAULT_XRAY_CONFIG
            and not os.environ.get("DEIZZEN_XRAY_CONFIG")
            and Path("/etc/systemd/system/xray.service").is_file())

def _save_validate_activate(cfg, path, previous_cfg):
    """Persist a config mutation, validate it, and activate it with rollback on failure."""
    _save_config(cfg, path)
    valid, message = _validate_config(path)
    if not valid:
        _save_config(previous_cfg, path)
        raise RuntimeError(f"xray config validation failed: {message}")
    if not _uses_managed_xray_service(path):
        return

    rc, out, err = _run(["systemctl", "restart", "xray"], timeout=30)
    detail = err or out
    if rc == 0:
        active_rc, active_out, active_err = _run(["systemctl", "is-active", "xray"], timeout=10)
        if active_rc == 0 and active_out.strip() == "active":
            return
        detail = active_err or active_out or "xray did not become active after restart"

    _save_config(previous_cfg, path)
    rollback_rc, rollback_out, rollback_err = _run(["systemctl", "restart", "xray"], timeout=30)
    rollback = "previous config restored"
    if rollback_rc != 0:
        rollback += f", but rollback restart failed: {rollback_err or rollback_out or rollback_rc}"
    raise RuntimeError(f"Xray could not apply account change: {detail or rc}; {rollback}")

def _find_inbound(cfg, protocol):
    for inb in cfg.get("inbounds", []):
        if inb.get("protocol") == protocol:
            return inb
    return None

def _make_email(name, protocol):
    return f"{name}@{protocol}"

def _make_credential(protocol):
    if CRED_KIND[protocol] == "uuid":
        return str(uuid.uuid4())
    return secrets.token_hex(16)

def _validate_name(name):
    import re
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}", name) or name in (".", ".."):
        raise ValueError("name must be 1-32 characters using letters, digits, dot, underscore, or hyphen; spaces, colon, and newline are not allowed")
    return True

def _client_entry(protocol, name, credential):
    email = _make_email(name, protocol)
    if protocol == "trojan":
        return {"password": credential, "email": email}
    return {"id": credential, "email": email}

def create_xray_account(db, protocol, name, days=30, notes=""):
    if protocol not in PROTOCOLS:
        raise ValueError(f"unsupported protocol: {protocol}")
    _validate_name(name)
    from .account_ux import parse_expiry
    days, expiry_date = parse_expiry(days)

    existing = db.conn.execute(
        "SELECT id FROM accounts WHERE username=?", (name,)).fetchone()
    if existing:
        raise ValueError(f"username '{name}' already exists in DB")

    cfg_path = xray_config_path()
    cfg = _load_config(cfg_path)
    inbound = _find_inbound(cfg, protocol)
    if not inbound:
        raise RuntimeError(f"no {protocol} inbound in xray config at {cfg_path}")

    clients = inbound.setdefault("settings", {}).setdefault("clients", [])
    email = _make_email(name, protocol)
    for c in clients:
        if c.get("email") == email:
            raise ValueError(f"xray client '{email}' already exists in config")

    credential = _make_credential(protocol)
    clients.append(_client_entry(protocol, name, credential))
    _save_config(cfg, cfg_path)

    ok, msg = _validate_config(cfg_path)
    if not ok:
        clients.pop()
        _save_config(cfg, cfg_path)
        raise RuntimeError(f"xray config validation failed: {msg}")

    expires_dt = datetime.combine(expiry_date, datetime.min.time(), timezone.utc)
    expires_at = expires_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    db.conn.execute(
        "INSERT INTO accounts (username, protocol, status, created_at, expires_at, notes) "
        "VALUES (?, ?, 'active', ?, ?, ?)",
        (name, protocol, _now(), expires_at, notes or None))
    aid = db.conn.execute("SELECT id FROM accounts WHERE username=?", (name,)).fetchone()[0]
    db.conn.execute(
        "INSERT INTO protocol_credentials (account_id, protocol, credential, active) "
        "VALUES (?, ?, ?, 1)", (aid, protocol, credential))
    db.conn.commit()
    db.log_operation("cli", f"{protocol}.create", name, "ok",
                     f"days={days} expires_at={expires_at}")

    return {
        "username": name, "protocol": protocol,
        "credential": credential, "email": email,
        "expires_at": expires_at,
    }

def list_xray_accounts(db, protocol=None, status=None):
    base = ("SELECT a.id, a.username, a.protocol, a.status, a.created_at, "
            "a.expires_at, a.notes, pc.credential "
            "FROM accounts a LEFT JOIN protocol_credentials pc ON a.id = pc.account_id "
            "WHERE a.protocol IN ('vless','vmess','trojan')")
    params = []
    if protocol:
        base = base.replace("IN ('vless','vmess','trojan')", "= ?")
        params.append(protocol)
    if status:
        base += " AND a.status = ?"
        params.append(status)
    else:
        base += " AND a.status != 'deleted'"
    base += " ORDER BY a.created_at DESC"
    return [dict(r) for r in db.conn.execute(base, params).fetchall()]

def account_info(db, protocol, name):
    row = db.conn.execute(
        "SELECT a.*, pc.credential FROM accounts a "
        "LEFT JOIN protocol_credentials pc ON a.id = pc.account_id "
        "WHERE a.username=? AND a.protocol=?",
        (name, protocol)).fetchone()
    if not row:
        return None
    info = dict(row)
    try:
        cfg = _load_config()
        inb = _find_inbound(cfg, protocol)
        email = _make_email(name, protocol)
        if inb:
            clients = inb.get("settings", {}).get("clients", [])
            info["in_xray_config"] = any(c.get("email") == email for c in clients)
    except Exception:
        info["in_xray_config"] = None
    return info

def renew_xray_account(db, protocol, name, days=30):
    from .account_ux import parse_expiry
    days, expiry_date = parse_expiry(days)
    row = db.conn.execute(
        "SELECT a.*, pc.credential FROM accounts a "
        "LEFT JOIN protocol_credentials pc ON a.id = pc.account_id "
        "WHERE a.username=? AND a.protocol=?",
        (name, protocol)).fetchone()
    if not row:
        raise ValueError(f"account '{name}' not found for {protocol}")
    if row["status"] == "deleted":
        raise ValueError(f"cannot renew deleted account '{name}'")
    credential = row["credential"]
    if not credential:
        raise ValueError(f"account '{name}' has no stored credential")

    cfg_path = xray_config_path()
    cfg = _load_config(cfg_path)
    inbound = _find_inbound(cfg, protocol)
    if inbound:
        previous_cfg = copy.deepcopy(cfg)
        email = _make_email(name, protocol)
        clients = inbound.setdefault("settings", {}).setdefault("clients", [])
        if not any(c.get("email") == email for c in clients):
            clients.append(_client_entry(protocol, name, credential))
            _save_validate_activate(cfg, cfg_path, previous_cfg)

    expires_dt = datetime.combine(expiry_date, datetime.min.time(), timezone.utc)
    expires_at = expires_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    db.conn.execute(
        "UPDATE accounts SET expires_at=?, status='active' WHERE id=?",
        (expires_at, row["id"]))
    db.conn.execute(
        "UPDATE protocol_credentials SET active=1 WHERE account_id=?",
        (row["id"],))
    db.conn.commit()
    db.log_operation("cli", f"{protocol}.renew", name, "ok",
                     f"days={days} expires_at={expires_at}")
    return {"username": name, "protocol": protocol, "expires_at": expires_at}

def delete_xray_account(db, protocol, name):
    row = db.conn.execute(
        "SELECT * FROM accounts WHERE username=? AND protocol=?",
        (name, protocol)).fetchone()
    if not row:
        raise ValueError(f"account '{name}' not found for {protocol}")
    if (row["status"] or "").lower() == "deleted":
        return {"username": name, "protocol": protocol, "deleted": True,
                "already": True}

    email = _make_email(name, protocol)
    warning = ""
    # End live Xray sessions first through the API (best effort).
    try:
        from . import account_limits as al
        al._xray_api_user(protocol, "deluser", email)
    except Exception as exc:
        warning = str(exc)
        print(f"xray delete API warning for {protocol}/{name}: {exc}", flush=True)
    # Remove the client from the stored config. A missing/invalid config or
    # a failed restart must not leave the account undeletable in the bot.
    try:
        cfg_path = xray_config_path()
        if cfg_path.exists():
            cfg = _load_config(cfg_path)
            inbound = _find_inbound(cfg, protocol)
            if inbound:
                previous_cfg = copy.deepcopy(cfg)
                clients = inbound.get("settings", {}).get("clients", [])
                before = len(clients)
                inbound["settings"]["clients"] = [c for c in clients
                                                  if c.get("email") != email]
                if len(inbound["settings"]["clients"]) != before:
                    try:
                        _save_validate_activate(cfg, cfg_path, previous_cfg)
                    except Exception as exc:
                        # Keep the client removed in the stored config even if
                        # validation/activation failed; DB delete still wins.
                        warning = str(exc)
                        print(f"xray delete activate warning for {protocol}/{name}: {exc}",
                              flush=True)
                        try:
                            _save_config(cfg, cfg_path)
                        except Exception:
                            _save_config(previous_cfg, cfg_path)
    except Exception as exc:
        warning = warning or str(exc)
        print(f"xray delete config warning for {protocol}/{name}: {exc}", flush=True)

    db.conn.execute("UPDATE accounts SET status='deleted' WHERE id=?", (row["id"],))
    db.conn.execute(
        "UPDATE protocol_credentials SET active=0 WHERE account_id=?",
        (row["id"],))
    db.conn.commit()
    db.log_operation("cli", f"{protocol}.delete", name, "ok",
                     f"warning={warning}" if warning else "ok")
    return {"username": name, "protocol": protocol, "deleted": True,
            "warning": warning}

def expire_due_accounts_xray(db):
    now = _now()
    due = db.conn.execute(
        "SELECT id, username, protocol FROM accounts "
        "WHERE protocol IN ('vless','vmess','trojan') AND status='active' "
        "AND expires_at IS NOT NULL AND expires_at <= ?", (now,)).fetchall()
    results = []
    for row in due:
        name = row["username"]; protocol = row["protocol"]
        try:
            cfg_path = xray_config_path()
            cfg = _load_config(cfg_path)
            inbound = _find_inbound(cfg, protocol)
            if inbound:
                previous_cfg = copy.deepcopy(cfg)
                email = _make_email(name, protocol)
                clients = inbound.get("settings", {}).get("clients", [])
                filtered = [c for c in clients if c.get("email") != email]
                if len(filtered) != len(clients):
                    inbound["settings"]["clients"] = filtered
                    _save_validate_activate(cfg, cfg_path, previous_cfg)
            db.conn.execute("UPDATE accounts SET status='expired' WHERE id=?", (row["id"],))
            db.conn.execute(
                "UPDATE protocol_credentials SET active=0 WHERE account_id=?",
                (row["id"],))
            db.conn.commit()
            db.log_operation("worker", f"{protocol}.expire", name, "ok")
            results.append({"username": name, "protocol": protocol, "ok": True})
        except Exception as e:
            results.append({"username": name, "protocol": protocol,
                            "ok": False, "detail": str(e)})
    return results

# --- Phase 2c.1: protocol-aware create with reuse of deleted rows ---

def create_xray_account(db, protocol, name, days=30, notes=""):
    if protocol not in PROTOCOLS:
        raise ValueError(f"unsupported protocol: {protocol}")
    _validate_name(name)
    from .account_ux import parse_expiry
    days, expiry_date = parse_expiry(days)

    existing = db.conn.execute(
        "SELECT id, status FROM accounts WHERE username=? AND protocol=?",
        (name, protocol)).fetchone()
    if existing and existing["status"] != "deleted":
        raise ValueError(f"account '{name}' already exists for {protocol}")

    cfg_path = xray_config_path()
    cfg = _load_config(cfg_path)
    inbound = _find_inbound(cfg, protocol)
    if not inbound:
        raise RuntimeError(f"no {protocol} inbound in xray config at {cfg_path}")

    previous_cfg = copy.deepcopy(cfg)
    settings = inbound.setdefault("settings", {})
    clients = settings.setdefault("clients", [])
    email = _make_email(name, protocol)
    # remove any stale entry with the same email (from a previous partial cleanup)
    settings["clients"] = [c for c in clients if c.get("email") != email]
    clients = settings["clients"]

    credential = _make_credential(protocol)
    clients.append(_client_entry(protocol, name, credential))
    _save_validate_activate(cfg, cfg_path, previous_cfg)

    expires_dt = datetime.combine(expiry_date, datetime.min.time(), timezone.utc)
    expires_at = expires_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    if existing:
        account_id = existing["id"]
        db.conn.execute(
            "UPDATE accounts SET status='active', created_at=?, expires_at=?, notes=? WHERE id=?",
            (_now(), expires_at, notes or None, account_id))
        db.conn.execute(
            "UPDATE protocol_credentials SET credential=?, active=1 WHERE account_id=? AND protocol=?",
            (credential, account_id, protocol))
    else:
        db.conn.execute(
            "INSERT INTO accounts (username, protocol, status, created_at, expires_at, notes) "
            "VALUES (?, ?, 'active', ?, ?, ?)",
            (name, protocol, _now(), expires_at, notes or None))
        account_id = db.conn.execute(
            "SELECT id FROM accounts WHERE username=? AND protocol=?",
            (name, protocol)).fetchone()[0]
        db.conn.execute(
            "INSERT INTO protocol_credentials (account_id, protocol, credential, active) "
            "VALUES (?, ?, ?, 1)", (account_id, protocol, credential))
    db.conn.commit()
    db.log_operation("cli", f"{protocol}.create", name, "ok",
                     f"days={days} expires_at={expires_at}")
    return {"username": name, "protocol": protocol,
            "credential": credential, "email": email, "expires_at": expires_at}

# --- Phase 2d.1: share link generator ---

def share_link(protocol, username, credential, host=None, port=443):
    """Build a client share link (vless:// | vmess:// | trojan://)."""
    import base64
    from urllib.parse import quote
    if protocol not in PROTOCOLS:
        raise ValueError(f"unsupported protocol: {protocol}")
    if host is None:
        from .state import load
        host = (load().get("DOMAIN") or "").strip()
        if not host:
            raise ValueError("DOMAIN is not configured in stack.conf; set it with 'menu config set DOMAIN <hostname>'")
    try:
        cfg = _load_config()
        inb = _find_inbound(cfg, protocol)
        ws = (inb or {}).get("streamSettings", {}).get("wsSettings", {}) or {}
        path = ws.get("path", f"/{protocol}")
    except Exception:
        path = f"/{protocol}"
    tag_base = f"{username}-{protocol}"
    try:
        from .banner import config_name
        msg = config_name()
    except Exception:
        try:
            from .state import load
            msg = " ".join(str(load().get("SERVER_MESSAGE", "") or "").split())[:32]
        except Exception:
            msg = ""
    # Plain single-line config name only; connection fields stay unchanged.
    tag = f"{msg} | {tag_base}" if msg else tag_base
    if protocol == "vless":
        return (f"vless://{credential}@{host}:{port}"
                f"?encryption=none&security=tls&sni={host}"
                f"&type=ws&host={host}&path={quote(path, safe='')}#{tag}")
    if protocol == "trojan":
        return (f"trojan://{credential}@{host}:{port}"
                f"?security=tls&sni={host}&type=ws&host={host}"
                f"&path={quote(path, safe='')}#{tag}")
    payload = {"v": "2", "ps": tag, "add": host, "port": str(port),
               "id": credential, "aid": "0", "scy": "auto", "net": "ws",
               "type": "none", "host": host, "path": path, "tls": "tls",
               "sni": host}
    b64 = base64.b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
    return f"vmess://{b64}"
