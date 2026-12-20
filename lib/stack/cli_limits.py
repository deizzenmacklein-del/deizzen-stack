import argparse
from .db import DB
from . import limits as lm

def _set(a):
    try:
        kbps = int(a.kbps)
        if kbps <= 0: raise ValueError("kbps must be > 0")
    except Exception as e: print(f"❌ {e}"); return 1
    db = DB()
    try:
        rows = db.conn.execute(
            "SELECT protocol FROM accounts WHERE username=? AND status != 'deleted'",
            (a.username,)).fetchall()
        if not rows: print(f"  no accounts for {a.username}"); return 1
        db.conn.execute("UPDATE accounts SET rate_limit_kbps=? WHERE username=? AND status != 'deleted'",
                        (kbps, a.username)); db.conn.commit()
        print(f"  ✅ DB: rate_limit_kbps={kbps} for {a.username} ({len(rows)} protocol(s))")
        ssh_present = any(r["protocol"] == "ssh" for r in rows)
        if ssh_present:
            try:
                res = lm.apply_ssh_limit(a.username, kbps)
                print(f"  ✅ SSH tc applied: {kbps}kbit iface={res['iface']} mark={res['mark']}")
            except Exception as e:
                print(f"  ⚠ SSH tc apply failed: {e}")
        xp = [r["protocol"] for r in rows if r["protocol"] != "ssh"]
        if xp:
            print(f"  ⚠ Not throttled for {', '.join(xp)} — Xray has no per-user rate limit")
        return 0
    finally: db.close()

def _clear(a):
    db = DB()
    try:
        db.conn.execute("UPDATE accounts SET rate_limit_kbps=0 WHERE username=?", (a.username,))
        db.conn.commit()
        print(f"  ✅ DB: rate_limit_kbps=0 for {a.username}")
        try: print(f"  ✅ SSH tc cleared: {lm.clear_ssh_limit(a.username)}")
        except Exception as e: print(f"  ⚠ SSH clear failed: {e}")
        return 0
    finally: db.close()

def _list(a):
    db = DB()
    try:
        rows = db.conn.execute(
            "SELECT username, protocol, rate_limit_kbps FROM accounts "
            "WHERE rate_limit_kbps > 0 AND status != 'deleted' ORDER BY username, protocol").fetchall()
        if not rows: print("  (no limits set)"); return 0
        print(f"  {'USERNAME':<20} {'PROTO':<8} {'KBPS':<10} MBPS")
        print(f"  {'-'*20} {'-'*8} {'-'*10} {'-'*10}")
        for r in rows:
            mbps = r["rate_limit_kbps"] / 1024
            note = "" if r["protocol"] == "ssh" else " (DB only — Xray N/A)"
            print(f"  {r['username']:<20} {r['protocol']:<8} {r['rate_limit_kbps']:<10} {mbps:.1f}{note}")
        return 0
    finally: db.close()

def _apply_all(a):
    db = DB()
    try:
        rows = db.conn.execute(
            "SELECT username, rate_limit_kbps FROM accounts "
            "WHERE rate_limit_kbps > 0 AND protocol='ssh' AND status != 'deleted'").fetchall()
        if not rows: print("  (nothing to apply)"); return 0
        for r in rows:
            try:
                lm.apply_ssh_limit(r["username"], r["rate_limit_kbps"])
                print(f"  ✅ {r['username']}: {r['rate_limit_kbps']}kbit")
            except Exception as e:
                print(f"  ❌ {r['username']}: {e}")
        return 0
    finally: db.close()

def _status(a):
    st = lm.status()
    for k, v in st.items(): print(f"  {k:<20}: {v}")
    return 0

def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu limit")
    sub = p.add_subparsers(dest="subcommand", required=True)
    ps = sub.add_parser("set"); ps.add_argument("username"); ps.add_argument("kbps", type=int); ps.set_defaults(func=_set)
    pc = sub.add_parser("clear"); pc.add_argument("username"); pc.set_defaults(func=_clear)
    sub.add_parser("list").set_defaults(func=_list)
    sub.add_parser("apply-all").set_defaults(func=_apply_all)
    sub.add_parser("status").set_defaults(func=_status)
    args = p.parse_args(argv)
    return args.func(args) or 0
