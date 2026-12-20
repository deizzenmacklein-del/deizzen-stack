import argparse, base64
from .db import DB
from . import xray_accounts as xa
from . import users as usr

def _get_ssh_password(db, username):
    row = db.conn.execute(
        "SELECT v.password_b64 FROM accounts a "
        "JOIN ssh_password_vault v ON a.id = v.account_id "
        "WHERE a.username=? AND a.protocol='ssh'", (username,)).fetchone()
    if not row: return None
    try: return base64.b64decode(row["password_b64"]).decode()
    except Exception: return None

def _cmd_review(a):
    db = DB()
    try:
        rows = db.conn.execute(
            "SELECT id, username, protocol, status, expires_at, auto_renew "
            "FROM accounts WHERE status != 'deleted' ORDER BY username, protocol").fetchall()
        if not rows:
            print("  (no accounts yet)"); return 0
        cur = None; n = 0
        for r in rows:
            if r["username"] != cur:
                cur = r["username"]; n += 1
                print(f"\n👤 {cur}")
            ar = "on" if r["auto_renew"] else "off"
            print(f"  [{r['protocol'].upper():<6}] {r['status']:<10} expires={r['expires_at']} auto_renew={ar}")
            if r["protocol"] == "ssh":
                pwd = _get_ssh_password(db, cur)
                print(f"    password: {pwd if pwd else '(not stored)'}")
            else:
                cr = db.conn.execute("SELECT credential FROM protocol_credentials WHERE account_id=? AND protocol=?",
                                     (r["id"], r["protocol"])).fetchone()
                cv = cr["credential"] if cr else "(none)"
                print(f"    credential: {cv}")
                if cv:
                    try: print(f"    link: {xa.share_link(r['protocol'], cur, cv)}")
                    except Exception: pass
        print(f"\n  total: {len(rows)} accounts, {n} customers")
        return 0
    finally: db.close()

def _fmt(rows):
    print(f"  {'USERNAME':<20} {'PROTO':<8} {'EXPIRES':<22} {'AUTO':<5} CREDENTIAL")
    print(f"  {'-'*20} {'-'*8} {'-'*22} {'-'*5} {'-'*36}")
    for r in rows:
        cr = (r.get("credential") or "—")[:36]; exp = (r.get("expires_at") or "—")[:22]
        ar = "on" if r.get("auto_renew") else "off"
        print(f"  {r['username']:<20} {r['protocol']:<8} {exp:<22} {ar:<5} {cr}")

def _cmd_live(a):
    db = DB()
    try:
        rows = db.conn.execute(
            "SELECT a.id, a.username, a.protocol, a.expires_at, a.auto_renew, pc.credential "
            "FROM accounts a LEFT JOIN protocol_credentials pc ON a.id=pc.account_id "
            "WHERE a.status='active' ORDER BY a.username, a.protocol").fetchall()
        if not rows: print("  (no live accounts)"); return 0
        _fmt([dict(r) for r in rows]); print(f"  total: {len(rows)}"); return 0
    finally: db.close()

def _cmd_expired(a):
    db = DB()
    try:
        rows = db.conn.execute(
            "SELECT a.id, a.username, a.protocol, a.expires_at, a.auto_renew, pc.credential "
            "FROM accounts a LEFT JOIN protocol_credentials pc ON a.id=pc.account_id "
            "WHERE a.status='expired' ORDER BY a.username, a.protocol").fetchall()
        if not rows: print("  (no expired accounts)"); return 0
        _fmt([dict(r) for r in rows]); print(f"  total: {len(rows)}"); return 0
    finally: db.close()

def _cmd_renew(a):
    db = DB()
    try:
        results = usr.renew_all(db, a.username, days=a.days)
        for r in results:
            print(f"  {'✅' if r['ok'] else '❌'} {r['protocol']}" + (f" — {r['detail']}" if r.get('detail') else ""))
        return 0 if all(r["ok"] for r in results) else 1
    except Exception as e: print(f"❌ {e}"); return 1
    finally: db.close()

def _cmd_auto_renew(a):
    db = DB()
    try:
        val = 1 if a.state.lower() == "on" else 0
        rows = db.conn.execute("SELECT protocol FROM accounts WHERE username=? AND status != 'deleted'",
                               (a.username,)).fetchall()
        if not rows: print(f"  no accounts for {a.username}"); return 1
        db.conn.execute("UPDATE accounts SET auto_renew=? WHERE username=? AND status != 'deleted'",
                        (val, a.username)); db.conn.commit()
        print(f"  ✅ auto_renew={'on' if val else 'off'} for {len(rows)} protocol(s) of {a.username}")
        return 0
    finally: db.close()

def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu accounts")
    sub = p.add_subparsers(dest="subcommand", required=True)
    sub.add_parser("review").set_defaults(func=_cmd_review)
    sub.add_parser("live").set_defaults(func=_cmd_live)
    sub.add_parser("expired").set_defaults(func=_cmd_expired)
    pr = sub.add_parser("renew"); pr.add_argument("username"); pr.add_argument("--days", type=int, default=30); pr.set_defaults(func=_cmd_renew)
    par = sub.add_parser("auto-renew"); par.add_argument("username"); par.add_argument("state", choices=["on","off"]); par.set_defaults(func=_cmd_auto_renew)
    args = p.parse_args(argv); return args.func(args) or 0
