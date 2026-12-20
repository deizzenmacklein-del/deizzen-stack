"""CLI: menu bandwidth collect|show|info|reset|set-quota|quota-check."""
import argparse
from .db import DB
from . import bandwidth

def _cmd_collect(a):
    db = DB()
    try:
        r = bandwidth.collect_and_update(db)
        if "error" in r:
            print(f"❌ {r['error']}"); return 1
        if not r["updated"]:
            print("  no traffic to collect (or all zero)")
        else:
            print(f"✅ collected {len(r['updated'])} account(s)")
            for u in r["updated"]:
                print(f"  {u['protocol']}/{u['username']}: "
                      f"↑{bandwidth.format_bytes(u['uplink'])} "
                      f"↓{bandwidth.format_bytes(u['downlink'])}")
            print(f"  total: ↑{bandwidth.format_bytes(r['total_uplink'])} "
                  f"↓{bandwidth.format_bytes(r['total_downlink'])}")
        if r["unmatched"]:
            print(f"  ⚠ {len(r['unmatched'])} unmatched email(s): {r['unmatched'][:5]}")
        return 0
    finally:
        db.close()

def _cmd_show(a):
    db = DB()
    try:
        rows = bandwidth.top_consumers(db, limit=a.limit)
        if not rows:
            print("  (no usage recorded yet)"); return 0
        print(f"  {'USERNAME':<18} {'PROTO':<8} {'USED':>12} {'QUOTA':>12} STATUS")
        print(f"  {'-'*18} {'-'*8} {'-'*12} {'-'*12} {'-'*10}")
        for r in rows:
            used = bandwidth.format_bytes(r["used_bytes"])
            quota = "Unlimited" if r["quota_bytes"] == 0 else bandwidth.format_bytes(r["quota_bytes"])
            print(f"  {r['username']:<18} {r['protocol']:<8} "
                  f"{used:>12} {quota:>12} {r['status']}")
        return 0
    finally:
        db.close()

def _cmd_info(a):
    db = DB()
    try:
        info = bandwidth.account_usage(db, a.protocol, a.username)
        if not info:
            print(f"❌ account not found"); return 1
        print(f"  username : {info['username']}")
        print(f"  protocol : {info['protocol']}")
        print(f"  used     : {bandwidth.format_bytes(info['used_bytes'])}")
        q = "Unlimited" if info['quota_bytes'] == 0 else bandwidth.format_bytes(info['quota_bytes'])
        print(f"  quota    : {q}")
        print(f"  lifetime : ↑{bandwidth.format_bytes(info['lifetime_uplink'])} "
              f"↓{bandwidth.format_bytes(info['lifetime_downlink'])}")
        print(f"  last 24h : ↑{bandwidth.format_bytes(info['last_24h_uplink'])} "
              f"↓{bandwidth.format_bytes(info['last_24h_downlink'])}")
        if not info["tracked"]:
            print(f"  note     : SSH per-user bandwidth is not tracked (no per-user source)")
        return 0
    finally:
        db.close()

def _cmd_reset(a):
    db = DB()
    try:
        bandwidth.reset_usage(db, a.protocol, a.username)
        print(f"✅ reset usage for {a.protocol}/{a.username}")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def _cmd_set_quota(a):
    db = DB()
    try:
        try:
            qbytes = bandwidth.parse_size(a.quota)
        except ValueError as e:
            print(f"❌ {e}"); return 1
        r = bandwidth.set_quota(db, a.protocol, a.username, qbytes)
        print(f"✅ quota for {a.protocol}/{a.username} = "
              f"{'Unlimited' if r['quota_bytes'] == 0 else bandwidth.format_bytes(r['quota_bytes'])}")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def _cmd_quota_check(a):
    db = DB()
    try:
        results = bandwidth.check_quotas(db)
        if not results:
            print("  no accounts over quota"); return 0
        for r in results:
            mark = "✅ SUSPENDED" if r["ok"] else "❌ FAIL"
            print(f"  {mark} {r['protocol']}/{r['username']}: "
                  f"used={bandwidth.format_bytes(r['used'])} "
                  f"quota={bandwidth.format_bytes(r['quota'])}")
        return 0
    finally:
        db.close()

def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu bandwidth",
                                description="Bandwidth collection and quotas")
    sub = p.add_subparsers(dest="subcommand", required=True)
    sub.add_parser("collect", help="query xray stats API and update usage").set_defaults(func=_cmd_collect)
    ps = sub.add_parser("show", help="top consumers by used_bytes")
    ps.add_argument("--limit", type=int, default=10)
    ps.set_defaults(func=_cmd_show)
    pi = sub.add_parser("info", help="usage detail for one account")
    pi.add_argument("protocol", choices=["ssh", "vless", "vmess", "trojan"])
    pi.add_argument("username"); pi.set_defaults(func=_cmd_info)
    pr = sub.add_parser("reset", help="reset used_bytes to 0")
    pr.add_argument("protocol", choices=["ssh", "vless", "vmess", "trojan"])
    pr.add_argument("username"); pr.set_defaults(func=_cmd_reset)
    pq = sub.add_parser("set-quota", help="set quota (e.g. 10G, 500M, 0=unlimited)")
    pq.add_argument("protocol", choices=["ssh", "vless", "vmess", "trojan"])
    pq.add_argument("username")
    pq.add_argument("quota"); pq.set_defaults(func=_cmd_set_quota)
    sub.add_parser("quota-check", help="suspend accounts over quota").set_defaults(func=_cmd_quota_check)
    args = p.parse_args(argv)
    return args.func(args) or 0
