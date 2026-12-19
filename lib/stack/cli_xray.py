"""CLI for Xray account management: `menu vless|vmess|trojan ...`."""
import argparse
from .db import DB
from . import xray_accounts as xray

PROTOS = ("vless", "vmess", "trojan")

def _fmt_table(accounts):
    if not accounts:
        print("  (no accounts)")
        return
    print(f"  {'USERNAME':<20} {'PROTO':<8} {'STATUS':<10} {'EXPIRES':<22} CREDENTIAL")
    print(f"  {'-'*20} {'-'*8} {'-'*10} {'-'*22} {'-'*36}")
    for a in accounts:
        cred = (a.get("credential") or "—")[:36]
        exp = (a.get("expires_at") or "—")[:22]
        print(f"  {a['username']:<20} {a['protocol']:<8} {a['status']:<10} {exp:<22} {cred}")

def _do_create(proto, a):
    db = DB()
    try:
        info = xray.create_xray_account(
            db, proto, a.username, days=a.days, notes=a.notes or "")
        print(f"✅ {proto.upper()} account created")
        print(f"  username   : {info['username']}")
        print(f"  credential : {info['credential']}")
        print(f"  email      : {info['email']}")
        print(f"  expires    : {info['expires_at']}")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def _do_list(proto, a):
    db = DB()
    try:
        accts = xray.list_xray_accounts(db, protocol=proto, status=a.status)
        _fmt_table(accts)
        print(f"  total: {len(accts)}")
        return 0
    finally:
        db.close()

def _do_info(proto, a):
    db = DB()
    try:
        info = xray.account_info(db, proto, a.username)
        if not info:
            print(f"❌ account '{a.username}' not found for {proto}"); return 1
        for k in ("username", "protocol", "status", "created_at", "expires_at",
                  "notes", "credential", "in_xray_config"):
            if k in info and info[k] is not None:
                print(f"  {k:<16}: {info[k]}")
        return 0
    finally:
        db.close()

def _do_renew(proto, a):
    db = DB()
    try:
        r = xray.renew_xray_account(db, proto, a.username, days=a.days)
        print(f"✅ renewed {a.username} ({proto})")
        print(f"  new expires: {r['expires_at']}")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def _do_delete(proto, a):
    db = DB()
    try:
        xray.delete_xray_account(db, proto, a.username)
        print(f"✅ deleted {a.username} ({proto})")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def _do_expire():
    db = DB()
    try:
        results = xray.expire_due_accounts_xray(db)
        if not results:
            print("  no expired accounts"); return 0
        for r in results:
            if r["ok"]:
                print(f"  ✅ {r['username']} ({r['protocol']}) expired")
            else:
                print(f"  ❌ {r['username']} ({r['protocol']}): {r.get('detail','')}")
        return 0
    finally:
        db.close()

def dispatch(argv):
    if len(argv) < 2:
        print("usage: menu {vless|vmess|trojan} {create|list|info|renew|delete|expire} ...")
        return 1
    proto = argv[0]
    if proto not in PROTOS:
        print(f"❌ unknown protocol: {proto}"); return 1
    subcmd = argv[1]
    rest = argv[2:]

    if subcmd == "create":
        p = argparse.ArgumentParser(prog=f"menu {proto} create")
        p.add_argument("username")
        p.add_argument("--days", type=int, default=30)
        p.add_argument("--notes", default="")
        return _do_create(proto, p.parse_args(rest))
    if subcmd == "list":
        p = argparse.ArgumentParser(prog=f"menu {proto} list")
        p.add_argument("--status", choices=["active","expired","suspended","deleted"])
        return _do_list(proto, p.parse_args(rest))
    if subcmd == "info":
        p = argparse.ArgumentParser(prog=f"menu {proto} info")
        p.add_argument("username")
        return _do_info(proto, p.parse_args(rest))
    if subcmd == "renew":
        p = argparse.ArgumentParser(prog=f"menu {proto} renew")
        p.add_argument("username")
        p.add_argument("--days", type=int, default=30)
        return _do_renew(proto, p.parse_args(rest))
    if subcmd == "delete":
        p = argparse.ArgumentParser(prog=f"menu {proto} delete")
        p.add_argument("username")
        return _do_delete(proto, p.parse_args(rest))
    if subcmd == "expire":
        return _do_expire()
    print(f"❌ unknown subcommand: {subcmd}")
    return 1

# --- Phase 2d.1: share-link-aware overrides ---

def _do_create(proto, a):
    db = DB()
    try:
        info = xray.create_xray_account(
            db, proto, a.username, days=a.days, notes=a.notes or "")
        link = xray.share_link(proto, a.username, info["credential"])
        print(f"✅ {proto.upper()} account created")
        print(f"  username   : {info['username']}")
        print(f"  credential : {info['credential']}")
        print(f"  xray_id    : {a.username}@{proto}")
        print(f"  expires    : {info['expires_at']}")
        print()
        print("  share_link :")
        print(f"  {link}")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def _do_info(proto, a):
    db = DB()
    try:
        info = xray.account_info(db, proto, a.username)
        if not info:
            print(f"❌ account '{a.username}' not found for {proto}"); return 1
        for k in ("username", "protocol", "status", "created_at",
                  "expires_at", "notes", "credential", "in_xray_config"):
            if k in info and info[k] is not None:
                print(f"  {k:<16}: {info[k]}")
        print(f"  {'xray_id':<16}: {a.username}@{proto}")
        if info.get("credential"):
            try:
                link = xray.share_link(proto, a.username, info["credential"])
                print(f"  {'share_link':<16}:")
                print(f"    {link}")
            except Exception as e:
                print(f"  {'share_link':<16}: (error: {e})")
        return 0
    finally:
        db.close()
