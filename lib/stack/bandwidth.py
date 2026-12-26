"""Bandwidth collection, quota enforcement, and usage queries."""
import os
from datetime import datetime, timezone
from . import xray_stats

def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _api_address():
    env = os.environ.get("DEIZZEN_XRAY_API")
    if env:
        return env
    try:
        from .state import load
        port = load().get("XRAY_API_PORT", "10085")
        return f"127.0.0.1:{port}"
    except Exception:
        return "127.0.0.1:10085"

def _find_account_by_email(db, email):
    """email 'alice@vless' -> lookup account row."""
    if "@" not in email:
        return None
    username, protocol = email.split("@", 1)
    row = db.conn.execute(
        "SELECT id, username, protocol, status FROM accounts "
        "WHERE username=? AND protocol=? AND status IN ('active','suspended')",
        (username, protocol)).fetchone()
    return dict(row) if row else None

def collect_and_update(db):
    """Query xray stats API, add deltas to accounts.used_bytes, log samples.
    
    SSH traffic is not collected here — SSH does not go through xray.
    Only VLESS/VMess/Trojan users appear in the stats API.
    """
    try:
        stats = xray_stats.query_stats(api_address=_api_address(), reset=True)
    except Exception as e:
        return {"error": str(e), "updated": [], "unmatched": [],
                "total_uplink": 0, "total_downlink": 0}
    
    updated, unmatched = [], []
    protocol_map = xray_stats.client_protocols()
    total_up = 0
    total_dn = 0
    ts = _now()
    
    for email, counters in stats.items():
        up = counters.get("uplink", 0)
        dn = counters.get("downlink", 0)
        if up == 0 and dn == 0:
            continue
        total_up += up
        total_dn += dn
        acct = _find_account_by_email(db, email)
        if not acct:
            unmatched.append(email)
            protocol = protocol_map.get(email)
            if protocol:
                db.conn.execute(
                    "INSERT INTO protocol_usage_samples (ts, protocol, email, uplink_bytes, downlink_bytes) "
                    "VALUES (?, ?, ?, ?, ?)", (ts, protocol, email, up, dn))
            continue
        aid = acct["id"]
        db.conn.execute(
            "UPDATE accounts SET used_bytes = used_bytes + ? WHERE id = ?",
            (up + dn, aid))
        db.conn.execute(
            "INSERT INTO usage_samples (ts, account_id, protocol, email, uplink_bytes, downlink_bytes) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (ts, aid, acct["protocol"], email, up, dn))
        updated.append({
            "username": acct["username"], "protocol": acct["protocol"],
            "uplink": up, "downlink": dn,
        })
    
    db.conn.commit()
    if updated:
        db.log_operation("worker", "bandwidth.collect",
                         f"{len(updated)} accounts", "ok",
                         f"uplink={total_up} downlink={total_dn}")
    return {"updated": updated, "unmatched": unmatched,
            "total_uplink": total_up, "total_downlink": total_dn}

def usage_summary(db, day=None, month=None):
    """Aggregate recorded Xray account traffic for a UTC day and month."""
    now = datetime.now(timezone.utc)
    day = day or now.strftime("%Y-%m-%d")
    month = month or now.strftime("%Y-%m")
    today = db.conn.execute(
        "SELECT COALESCE(SUM(uplink_bytes),0), COALESCE(SUM(downlink_bytes),0) FROM ("
        "SELECT ts,uplink_bytes,downlink_bytes FROM usage_samples UNION ALL "
        "SELECT ts,uplink_bytes,downlink_bytes FROM protocol_usage_samples) WHERE substr(ts,1,10)=?", (day,)).fetchone()
    monthly = db.conn.execute(
        "SELECT COALESCE(SUM(uplink_bytes + downlink_bytes),0) FROM ("
        "SELECT ts,uplink_bytes,downlink_bytes FROM usage_samples UNION ALL "
        "SELECT ts,uplink_bytes,downlink_bytes FROM protocol_usage_samples) WHERE substr(ts,1,7)=?", (month,)).fetchone()[0]
    return {"upload_today": int(today[0]), "download_today": int(today[1]),
            "monthly_total": int(monthly), "period_timezone": "UTC"}

def protocol_usage(db, month=None):
    """Month-to-date tracked bytes keyed by account protocol (SSH included)."""
    month = month or datetime.now(timezone.utc).strftime("%Y-%m")
    rows = db.conn.execute(
        "SELECT protocol, COALESCE(SUM(uplink_bytes + downlink_bytes),0) AS total "
        "FROM usage_samples WHERE substr(ts,1,7)=? GROUP BY protocol", (month,)).fetchall()
    totals = {r["protocol"]: int(r["total"]) for r in rows}
    rows = db.conn.execute(
        "SELECT protocol, COALESCE(SUM(uplink_bytes + downlink_bytes),0) AS total "
        "FROM protocol_usage_samples WHERE substr(ts,1,7)=? GROUP BY protocol", (month,)).fetchall()
    for r in rows:
        totals[r["protocol"]] = totals.get(r["protocol"], 0) + int(r["total"])
    return totals

def check_quotas(db):
    """Suspend accounts that have reached their quota.
    
    - SSH: usermod -L (lock password)
    - VLESS/VMess/Trojan: remove client from xray config
    
    Only checks status='active' accounts with quota_bytes > 0.
    """
    rows = db.conn.execute(
        "SELECT id, username, protocol, used_bytes, quota_bytes "
        "FROM accounts WHERE status='active' AND quota_bytes > 0 "
        "AND used_bytes >= quota_bytes").fetchall()
    
    results = []
    for row in rows:
        aid, username, protocol = row["id"], row["username"], row["protocol"]
        used, quota = row["used_bytes"], row["quota_bytes"]
        
        if protocol == "ssh":
            from . import ssh_accounts
            rc, out, err = ssh_accounts._run(
                ssh_accounts._sudo(["usermod", "-L", username]))
            if rc not in (0, 6):
                results.append({"username": username, "protocol": protocol,
                                "used": used, "quota": quota, "ok": False,
                                "detail": err or out})
                continue
        else:
            try:
                from . import xray_accounts as xa
                cfg_path = xa.xray_config_path()
                cfg = xa._load_config(cfg_path)
                inb = xa._find_inbound(cfg, protocol)
                if not inb:
                    raise RuntimeError(f"no {protocol} inbound in xray config")
                email = f"{username}@{protocol}"
                clients = inb.get("settings", {}).get("clients", [])
                prior_cfg = xa._load_config(cfg_path)
                inb["settings"]["clients"] = [
                    c for c in clients if c.get("email") != email]
                xa._save_config(cfg, cfg_path)
                ok, msg = xa._validate_config(cfg_path)
                if not ok:
                    xa._save_config(prior_cfg, cfg_path)
                    results.append({"username": username, "protocol": protocol,
                                    "used": used, "quota": quota, "ok": False,
                                    "detail": f"xray config invalid: {msg}"})
                    continue
                rc, out, err = xa._run(["systemctl", "restart", "xray"], timeout=30)
                if rc != 0:
                    xa._save_config(prior_cfg, cfg_path)
                    rollback_rc, rollback_out, rollback_err = xa._run(
                        ["systemctl", "restart", "xray"], timeout=30)
                    detail = f"xray restart failed: {err or out}"
                    if rollback_rc != 0:
                        detail += f"; rollback restart failed: {rollback_err or rollback_out}"
                    results.append({"username": username, "protocol": protocol,
                                    "used": used, "quota": quota, "ok": False,
                                    "detail": detail})
                    continue
                rc, out, err = xa._run(["systemctl", "is-active", "xray"])
                if rc != 0 or out.strip() != "active":
                    xa._save_config(prior_cfg, cfg_path)
                    rollback_rc, rollback_out, rollback_err = xa._run(
                        ["systemctl", "restart", "xray"], timeout=30)
                    detail = f"xray did not become active: {err or out}"
                    if rollback_rc != 0:
                        detail += f"; rollback restart failed: {rollback_err or rollback_out}"
                    results.append({"username": username, "protocol": protocol,
                                    "used": used, "quota": quota, "ok": False,
                                    "detail": detail})
                    continue
            except Exception as e:
                results.append({"username": username, "protocol": protocol,
                                "used": used, "quota": quota, "ok": False,
                                "detail": str(e)})
                continue
        
        db.conn.execute("UPDATE accounts SET status='suspended' WHERE id=?", (aid,))
        db.conn.commit()
        from . import account_limits
        account_limits.mark_data_off(db, aid, True)
        db.log_operation("worker", "bandwidth.quota_suspend",
                         f"{protocol}/{username}", "ok",
                         f"used={used} quota={quota}")
        results.append({"username": username, "protocol": protocol,
                        "used": used, "quota": quota, "ok": True})
    return results

def reset_usage(db, protocol, username):
    row = db.conn.execute(
        "SELECT id FROM accounts WHERE username=? AND protocol=?",
        (username, protocol)).fetchone()
    if not row:
        raise ValueError(f"account '{username}' ({protocol}) not found")
    db.conn.execute("UPDATE accounts SET used_bytes = 0 WHERE id = ?", (row["id"],))
    db.conn.commit()
    db.log_operation("cli", "bandwidth.reset", f"{protocol}/{username}", "ok")
    return {"username": username, "protocol": protocol, "used_bytes": 0}

def set_quota(db, protocol, username, quota_bytes):
    row = db.conn.execute(
        "SELECT id FROM accounts WHERE username=? AND protocol=?",
        (username, protocol)).fetchone()
    if not row:
        raise ValueError(f"account '{username}' ({protocol}) not found")
    if int(quota_bytes) < 0:
        raise ValueError("quota must be >= 0")
    db.conn.execute(
        "UPDATE accounts SET quota_bytes = ? WHERE id = ?",
        (int(quota_bytes), row["id"]))
    db.conn.commit()
    db.log_operation("cli", "bandwidth.set_quota",
                     f"{protocol}/{username}", "ok",
                     f"quota_bytes={quota_bytes}")
    return {"username": username, "protocol": protocol,
            "quota_bytes": int(quota_bytes)}

def account_usage(db, protocol, username):
    row = db.conn.execute(
        "SELECT id, used_bytes, quota_bytes FROM accounts "
        "WHERE username=? AND protocol=?", (username, protocol)).fetchone()
    if not row:
        return None
    aid = row["id"]
    up = db.conn.execute(
        "SELECT COALESCE(SUM(uplink_bytes), 0) FROM usage_samples WHERE account_id=?",
        (aid,)).fetchone()[0]
    dn = db.conn.execute(
        "SELECT COALESCE(SUM(downlink_bytes), 0) FROM usage_samples WHERE account_id=?",
        (aid,)).fetchone()[0]
    day_up = db.conn.execute(
        "SELECT COALESCE(SUM(uplink_bytes), 0) FROM usage_samples "
        "WHERE account_id=? AND ts >= datetime('now', '-1 day')", (aid,)).fetchone()[0]
    day_dn = db.conn.execute(
        "SELECT COALESCE(SUM(downlink_bytes), 0) FROM usage_samples "
        "WHERE account_id=? AND ts >= datetime('now', '-1 day')", (aid,)).fetchone()[0]
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    month_up, month_dn = db.conn.execute(
        "SELECT COALESCE(SUM(uplink_bytes),0), COALESCE(SUM(downlink_bytes),0) "
        "FROM usage_samples WHERE account_id=? AND substr(ts,1,7)=?",
        (aid, month)).fetchone()
    return {
        "username": username, "protocol": protocol,
        "used_bytes": row["used_bytes"], "quota_bytes": row["quota_bytes"],
        "lifetime_uplink": up, "lifetime_downlink": dn,
        "last_24h_uplink": day_up, "last_24h_downlink": day_dn,
        "month_uplink": month_up, "month_downlink": month_dn,
        "tracked": True,
        "best_effort": protocol == "ssh",
    }

def top_consumers(db, limit=10):
    rows = db.conn.execute(
        "SELECT username, protocol, used_bytes, quota_bytes, status "
        "FROM accounts WHERE used_bytes > 0 "
        "ORDER BY used_bytes DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]

def format_bytes(n):
    n = float(n or 0)
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        n /= 1024.0
        if n < 1024:
            return f"{n:.1f} {unit}"
    return f"{n:.1f} PiB"

def parse_size(s):
    """'10G', '500M', '2TiB' → bytes. Also plain integers."""
    s = (s or "").strip().upper()
    if not s:
        raise ValueError("empty size")
    for suffix, mult in (("PIB", 1024**5), ("TIB", 1024**4), ("GIB", 1024**3),
                         ("MIB", 1024**2), ("KIB", 1024), ("PB", 1024**5),
                         ("TB", 1024**4), ("GB", 1024**3), ("MB", 1024**2),
                         ("KB", 1024), ("P", 1024**5), ("T", 1024**4),
                         ("G", 1024**3), ("M", 1024**2), ("K", 1024), ("B", 1)):
        if s.endswith(suffix):
            num = s[:-len(suffix)].strip()
            try:
                return int(float(num) * mult)
            except ValueError:
                raise ValueError(f"invalid number: {num}")
    try:
        return int(s)
    except ValueError:
        raise ValueError(f"invalid size: {s}")
