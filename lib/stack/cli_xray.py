"""CLI for Xray account management: `menu vless|vmess|trojan ...`."""
import argparse
from .db import DB
from . import xray_accounts as xray
from .account_ux import (boxed_receipt, expiry_details, plain_receipt_text,
                         xray_receipt_plain_text)
from .clipboard import prompt_copy_full, prompt_link_receipt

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
        info = xray.account_info(db, proto, a.username) or {}
        info.update(r)
        try:
            link = xray.share_link(proto, a.username, info["credential"]) if info.get("credential") else ""
        except Exception:
            link = ""
        lines = _receipt(proto, a.username, info, link)
        for line in lines: print(line)
        _print_link_below_box(link)
        plain = xray_receipt_plain_text(proto, a.username, info, link)
        _copy_prompt(plain, getattr(a, "copy", False), link=link)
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
        p.add_argument("--days", default="30")
        p.add_argument("--quota-gb", type=float, default=0, help="lifetime bandwidth quota in GB (0 = unlimited)")
        p.add_argument("--notes", default="")
        p.add_argument("--copy", action="store_true")
        return _do_create(proto, p.parse_args(rest))
    if subcmd == "list":
        p = argparse.ArgumentParser(prog=f"menu {proto} list")
        p.add_argument("--status", choices=["active","expired","suspended","deleted"])
        return _do_list(proto, p.parse_args(rest))
    if subcmd == "info":
        p = argparse.ArgumentParser(prog=f"menu {proto} info")
        p.add_argument("username")
        p.add_argument("--copy", action="store_true")
        return _do_info(proto, p.parse_args(rest))
    if subcmd == "renew":
        p = argparse.ArgumentParser(prog=f"menu {proto} renew")
        p.add_argument("username")
        p.add_argument("--days", default="30")
        p.add_argument("--copy", action="store_true")
        return _do_renew(proto, p.parse_args(rest))
    if subcmd == "delete":
        p = argparse.ArgumentParser(prog=f"menu {proto} delete")
        p.add_argument("username")
        return _do_delete(proto, p.parse_args(rest))
    if subcmd == "expire":
        return _do_expire()
    if subcmd in ("off", "on"):
        p = argparse.ArgumentParser(prog=f"menu {proto} {subcmd}")
        p.add_argument("username")
        return _do_onoff(proto, p.parse_args(rest), enabled=(subcmd == "on"))
    if subcmd == "limits":
        p = argparse.ArgumentParser(prog=f"menu {proto} limits")
        p.add_argument("username")
        p.add_argument("--quota-gb", type=float, default=None)
        p.add_argument("--add-quota-gb", type=float, default=None)
        p.add_argument("--reset-used", action="store_true")
        return _do_limits(proto, p.parse_args(rest))
    if subcmd == "adjust-days":
        p = argparse.ArgumentParser(prog=f"menu {proto} adjust-days")
        p.add_argument("username")
        p.add_argument("--add-days", type=int, required=True,
                       help="positive adds days, negative reduces days")
        return _do_adjust_days(proto, p.parse_args(rest))
    print(f"❌ unknown subcommand: {subcmd}")
    return 1

# --- Phase 2d.1: share-link-aware overrides ---

def _do_onoff(proto, a, enabled):
    db = DB()
    try:
        from . import account_limits as al
        r = al.set_xray_account_enabled(db, proto, a.username, enabled)
        state = "ON" if enabled else "OFF"
        print(f"✅ {a.username} ({proto}) turned {state} (Xray API, no restart).")
        if not r.get("api_ok"):
            print(f"  ⚠ API note: {r.get('api_detail')}")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def _do_limits(proto, a):
    db = DB()
    try:
        from . import account_limits as al
        r = al.edit_limits(db, proto, a.username, quota_gb=a.quota_gb,
                           add_quota_gb=a.add_quota_gb,
                           reset_used=bool(a.reset_used))
        print(f"✅ limits updated for {a.username} ({proto}): {r['updates']}")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def _do_adjust_days(proto, a):
    db = DB()
    try:
        from . import account_limits as al
        r = al.adjust_expiry(db, proto, a.username, a.add_days)
        print(f"✅ {a.username} ({proto}) now expires {r['expires_at']} (status {r['status']}).")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def _receipt(proto, name, info, link):
    from .account_ux import xray_receipt_fields
    fields = xray_receipt_fields(proto, name, info)
    return boxed_receipt(f"🚀 DEIZZEN STACK  ┃ {proto.upper()} ACCOUNT RECEIPT",
                         fields, link=link,
                         title_line=f"✅ {proto.upper()} ACCOUNT CREATED")

def _print_link_below_box(link):
    if link:
        print()
        print(link)
        print()

def _copy_prompt(text, enabled=False, link=None):
    if enabled:
        from .clipboard import copy_text, FALLBACK
        value = link if link else text
        if copy_text(value):
            print(f"🎉 Copied to your clipboard! Just paste it wherever you need it. 📋✨")
            label = "share link" if link else "receipt"
            print(f"💡 Tip: if your terminal blocked the copy, your {label} is safely saved at {FALLBACK}.")
        else:
            print(f"💾 Saved safely on this VPS at {FALLBACK} — your terminal doesn't allow direct clipboard access here.")
            print("📋 Please select the text above and copy it on your device:")
        return
    if link:
        prompt_link_receipt(link, text, "📋 DEIZZEN account receipt")
    else:
        prompt_copy_full(text, "📋 DEIZZEN account receipt")

def _do_create(proto,a):
    db=DB()
    try:
        info=xray.create_xray_account(db,proto,a.username,days=a.days,notes=a.notes or "")
        try:
            from . import account_limits as al
            al.set_creation_limits(db, proto, a.username,
                                   quota_gb=getattr(a, "quota_gb", 0) or 0)
        except Exception as e:
            print(f"  ⚠ limits not applied: {e}")
        link=xray.share_link(proto,a.username,info["credential"])
        lines=_receipt(proto,a.username,info,link)
        for line in lines: print(line)
        _print_link_below_box(link)
        plain=xray_receipt_plain_text(proto,a.username,info,link)
        _copy_prompt(plain,getattr(a,"copy",False),link=link)
        return 0
    except Exception as e: print(f"❌ {e}"); return 1
    finally: db.close()

def _do_info(proto,a):
    db=DB()
    try:
        info=xray.account_info(db,proto,a.username)
        if not info: print(f"❌ account '{a.username}' not found for {proto}"); return 1
        link=xray.share_link(proto,a.username,info["credential"]) if info.get("credential") else ""
        lines=_receipt(proto,a.username,info,link)
        for line in lines: print(line)
        _print_link_below_box(link)
        plain=xray_receipt_plain_text(proto,a.username,info,link)
        _copy_prompt(plain,getattr(a,"copy",False),link=link)
        return 0
    finally: db.close()
