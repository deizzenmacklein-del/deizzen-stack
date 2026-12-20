"""CLI: menu users ..."""
import argparse
from .db import DB
from . import users as usr

def _cmd_list(a):
    db = DB()
    try:
        rows = usr.list_customers(db)
        if not rows:
            print("  (no customers)"); return 0
        print(f"  {'USERNAME':<20} {'PROTOCOLS':<35} COUNT")
        print(f"  {'-'*20} {'-'*35} {'-'*5}")
        for c in rows:
            prots = " ".join(f"{a['protocol']}({a['status'][:1]})" for a in c["accounts"])
            print(f"  {c['username']:<20} {prots:<35} {len(c['accounts'])}")
        print(f"  total customers: {len(rows)}")
        return 0
    finally:
        db.close()

def _cmd_info(a):
    db = DB()
    try:
        info = usr.customer_info(db, a.username)
        if not info:
            print(f"  not found: {a.username}"); return 1
        print(f"  customer: {info['username']} ({len(info['accounts'])} protocols)")
        for acct in info["accounts"]:
            print()
            print(f"  [{acct['protocol']}] status={acct['status']} expires={acct['expires_at']}")
            if acct.get("credential"):
                print(f"    credential : {acct['credential']}")
            if acct.get("share_link"):
                print(f"    share_link : {acct['share_link']}")
        return 0
    finally:
        db.close()

def _cmd_stats(a):
    db = DB()
    try:
        st = usr.stats(db)
        print(f"  customers           : {st['customers']}")
        print(f"  single-protocol     : {st['single_protocol']}")
        print(f"  dual-protocol       : {st['dual_protocol']}")
        print(f"  triple-protocol     : {st['triple_protocol']}")
        print(f"  all four protocols  : {st['all_four']}")
        return 0
    finally:
        db.close()

def _cmd_renew(a):
    db = DB()
    try:
        results = usr.renew_all(db, a.username, days=a.days)
        for r in results:
            mark = "✅" if r["ok"] else "❌"
            detail = f" — {r['detail']}" if r.get("detail") else ""
            print(f"  {mark} {r['protocol']}{detail}")
        return 0 if all(r["ok"] for r in results) else 1
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def _cmd_delete(a):
    db = DB()
    try:
        if not a.yes:
            print(f"  refusing to delete all protocols for '{a.username}' without --yes")
            return 1
        results = usr.delete_all(db, a.username)
        for r in results:
            mark = "✅" if r["ok"] else "❌"
            detail = f" — {r['detail']}" if r.get("detail") else ""
            print(f"  {mark} {r['protocol']}{detail}")
        return 0 if all(r["ok"] for r in results) else 1
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu users",
                                description="Customer view across all protocols")
    sub = p.add_subparsers(dest="subcommand", required=True)

    sub.add_parser("list").set_defaults(func=_cmd_list)
    pi = sub.add_parser("info"); pi.add_argument("username"); pi.set_defaults(func=_cmd_info)
    sub.add_parser("stats").set_defaults(func=_cmd_stats)
    pr = sub.add_parser("renew")
    pr.add_argument("username"); pr.add_argument("--days", type=int, default=30)
    pr.set_defaults(func=_cmd_renew)
    pd = sub.add_parser("delete")
    pd.add_argument("username"); pd.add_argument("--yes", action="store_true")
    pd.set_defaults(func=_cmd_delete)

    args = p.parse_args(argv)
    return args.func(args) or 0
