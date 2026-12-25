"""CLI for SSH account management: `menu ssh ...`."""
import argparse
import sys
from .db import DB
from . import ssh_accounts as ssh
from . import ui
from .account_ux import ssh_receipt_lines, ssh_receipt_text
from .clipboard import prompt_copy_full


def _fmt_table(accounts):
    if not accounts:
        print("  (no accounts)")
        return
    print(f"  {'USERNAME':<20} {'STATUS':<10} {'EXPIRES':<22} {'UID':<6} NOTES")
    print(f"  {'-'*20} {'-'*10} {'-'*22} {'-'*6} {'-'*30}")
    for a in accounts:
        exp = (a.get("expires_at") or "-")[:22]
        uid = a.get("uid") if a.get("uid") is not None else "-"
        notes = (a.get("notes") or "")[:40]
        print(f"  {a['username']:<20} {a['status']:<10} {exp:<22} {str(uid):<6} {notes}")


def _ssh_receipt(info, quota_bytes=None):
    return ssh_receipt_lines(info, quota_bytes=quota_bytes)

def _copy_prompt(text, enabled=False):
    if enabled:
        from .clipboard import copy_text, FALLBACK
        if copy_text(text):
            print(f"🎉 Copied to your clipboard! Just paste it wherever you need it. 📋✨")
            print(f"💡 Tip: if your terminal blocked the copy, your receipt is safely saved at {FALLBACK}.")
        else:
            print(f"💾 Saved safely on this VPS at {FALLBACK} — your terminal doesn't allow direct clipboard access here.")
            print("🖱️ Please select the text above and copy it on your device:")
        return
    prompt_copy_full(text, "🔐 DEIZZEN SSH account receipt")

def cmd_create(args):
    db=DB()
    try:
        info=ssh.create_ssh_account(db,args.username,days=args.days,password=args.password,notes=args.notes or "")
        quota_bytes = 0
        quota_gb = getattr(args, "quota_gb", 0) or 0
        try:
            quota_gb = float(quota_gb)
        except (TypeError, ValueError):
            quota_gb = 0
        if quota_gb and quota_gb > 0:
            quota_bytes = int(quota_gb * (1024 ** 3))
            try:
                from .bandwidth import set_quota
                set_quota(db, "ssh", args.username, quota_bytes)
            except Exception:
                quota_bytes = 0
        info["quota_bytes"] = quota_bytes
        for line in _ssh_receipt(info, quota_bytes=quota_bytes): print(line)
        _copy_prompt(ssh_receipt_text(info, quota_bytes=quota_bytes), getattr(args, "copy", False)); return 0
    except Exception as e: print(f"❌ {e}"); return 1
    finally: db.close()

def cmd_list(args):
    db = DB()
    try:
        accts = ssh.list_accounts(db, protocol="ssh", status=args.status)
        _fmt_table(accts)
        print(f"  total: {len(accts)}")
        return 0
    finally:
        db.close()

def cmd_info(args):
    db=DB()
    try:
        info=ssh.account_info(db,args.username)
        if not info: print(f"❌ account '{args.username}' not found"); return 1
        info["password"]=ssh.get_ssh_password(db,args.username)
        try:
            quota_bytes = int(info.get("quota_bytes") or 0)
        except (TypeError, ValueError):
            quota_bytes = 0
        info["quota_bytes"] = quota_bytes
        for line in _ssh_receipt(info, quota_bytes=quota_bytes): print(line)
        _copy_prompt(ssh_receipt_text(info, quota_bytes=quota_bytes), getattr(args, "copy", False)); return 0
    finally: db.close()

def cmd_delete(args):
    db = DB()
    try:
        ssh.delete_ssh_account(db, args.username, keep_home=args.keep_home)
        print(f"✅ deleted {args.username}")
        return 0
    except ValueError as e:
        print(f"❌ {e}"); return 1
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()


def cmd_renew(args):
    db = DB()
    try:
        r = ssh.renew_ssh_account(db, args.username, days=args.days)
        info = ssh.account_info(db, args.username) or {}
        info.update(r)
        info["password"] = ssh.get_ssh_password(db, args.username)
        try:
            quota_bytes = int(info.get("quota_bytes") or 0)
        except (TypeError, ValueError):
            quota_bytes = 0
        info["quota_bytes"] = quota_bytes
        for line in _ssh_receipt(info, quota_bytes=quota_bytes): print(line)
        _copy_prompt(ssh_receipt_text(info, quota_bytes=quota_bytes), getattr(args, "copy", False))
        return 0
    except ValueError as e:
        print(f"❌ {e}"); return 1
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()


def cmd_expire(args):
    db = DB()
    try:
        results = ssh.expire_due_accounts(db)
        if not results:
            print("  no expired accounts"); return 0
        for r in results:
            if r["ok"]:
                print(f"  ✅ {r['username']} (locked)")
            else:
                print(f"  ❌ {r['username']} — {r.get('detail','')}")
        return 0
    finally:
        db.close()


def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu ssh", description="SSH account management")
    sub = p.add_subparsers(dest="subcommand", required=True)

    pc = sub.add_parser("create", help="create a new SSH account")
    pc.add_argument("username")
    pc.add_argument("--days", default="30")
    pc.add_argument("--password", default=None, help="auto-generated if omitted")
    pc.add_argument("--notes", default="")
    pc.add_argument("--quota-gb", type=float, default=0, help="lifetime bandwidth quota in GB (0 = unlimited)")
    pc.add_argument("--copy", action="store_true")
    pc.set_defaults(func=cmd_create)

    pl = sub.add_parser("list", help="list SSH accounts")
    pl.add_argument("--status", choices=["active", "expired", "suspended", "deleted"])
    pl.set_defaults(func=cmd_list)

    pi = sub.add_parser("info", help="full info for one account")
    pi.add_argument("username")
    pi.add_argument("--copy", action="store_true")
    pi.set_defaults(func=cmd_info)

    pd = sub.add_parser("delete", help="delete an SSH account")
    pd.add_argument("username")
    pd.add_argument("--keep-home", action="store_true")
    pd.set_defaults(func=cmd_delete)

    pr = sub.add_parser("renew", help="extend expiry")
    pr.add_argument("username")
    pr.add_argument("--days", default="30")
    pr.add_argument("--copy", action="store_true")
    pr.set_defaults(func=cmd_renew)

    pe = sub.add_parser("expire", help="run expiry worker now")
    pe.set_defaults(func=cmd_expire)

    args = p.parse_args(argv)
    return args.func(args) or 0
