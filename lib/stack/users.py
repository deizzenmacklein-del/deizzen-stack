"""Customer-centric view — group all protocols by username."""
from .db import DB

def list_customers(db, include_deleted=False):
    rows = list(db.conn.execute(
        "SELECT username, protocol, status, expires_at "
        "FROM accounts ORDER BY username, protocol"))
    by_name = {}
    for r in rows:
        if not include_deleted and r["status"] == "deleted":
            continue
        by_name.setdefault(r["username"], []).append({
            "protocol": r["protocol"],
            "status": r["status"],
            "expires_at": r["expires_at"],
        })
    return [{"username": n, "accounts": sorted(a, key=lambda x: x["protocol"])}
            for n, a in sorted(by_name.items())]

def stats(db):
    rows = list(db.conn.execute(
        "SELECT username, COUNT(*) n FROM accounts "
        "WHERE status != 'deleted' GROUP BY username"))
    counts = {}
    for r in rows:
        counts[r["n"]] = counts.get(r["n"], 0) + 1
    return {
        "customers": len(rows),
        "single_protocol": counts.get(1, 0),
        "dual_protocol": counts.get(2, 0),
        "triple_protocol": counts.get(3, 0),
        "all_four": counts.get(4, 0),
    }

def customer_info(db, username):
    info = {"username": username, "accounts": []}
    rows = list(db.conn.execute(
        "SELECT a.*, pc.credential FROM accounts a "
        "LEFT JOIN protocol_credentials pc ON a.id = pc.account_id "
        "WHERE a.username=? ORDER BY a.protocol", (username,)))
    for r in rows:
        acct = dict(r)
        if acct["protocol"] in ("vless", "vmess", "trojan") and acct.get("credential"):
            try:
                from . import xray_accounts as xa
                acct["share_link"] = xa.share_link(
                    acct["protocol"], username, acct["credential"])
            except Exception:
                acct["share_link"] = None
        info["accounts"].append(acct)
    return info if info["accounts"] else None

def renew_all(db, username, days=30):
    from . import ssh_accounts as ss, xray_accounts as xa
    rows = list(db.conn.execute(
        "SELECT protocol, status FROM accounts WHERE username=?", (username,)))
    if not rows:
        raise ValueError(f"no accounts for {username}")
    results = []
    for r in rows:
        p, st = r["protocol"], r["status"]
        if st == "deleted":
            results.append({"protocol": p, "ok": False, "detail": "deleted"})
            continue
        try:
            if p == "ssh":
                ss.renew_ssh_account(db, username, days=days)
            else:
                xa.renew_xray_account(db, p, username, days=days)
            results.append({"protocol": p, "ok": True})
        except Exception as e:
            results.append({"protocol": p, "ok": False, "detail": str(e)})
    return results

def delete_all(db, username):
    from . import ssh_accounts as ss, xray_accounts as xa
    rows = list(db.conn.execute(
        "SELECT protocol, status FROM accounts WHERE username=?", (username,)))
    if not rows:
        raise ValueError(f"no accounts for {username}")
    results = []
    for r in rows:
        p, st = r["protocol"], r["status"]
        if st == "deleted":
            results.append({"protocol": p, "ok": False, "detail": "already deleted"})
            continue
        try:
            if p == "ssh":
                ss.delete_ssh_account(db, username)
            else:
                xa.delete_xray_account(db, p, username)
            results.append({"protocol": p, "ok": True})
        except Exception as e:
            results.append({"protocol": p, "ok": False, "detail": str(e)})
    return results
