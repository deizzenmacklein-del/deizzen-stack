"""CLI for SSH account management: `menu ssh ...`."""
import argparse
import sys
from .db import DB
from . import ssh_accounts as ssh
from . import ui
from .account_ux import boxed_receipt, expiry_details
from .clipboard import copy_text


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


def _ssh_receipt(info, link=None):
    from . import state
    snap=state.load(); host=snap.get("DOMAIN") or snap.get("PUBLIC_IP") or "—"
    exp, remaining=expiry_details(info["expires_at"])
    payload=f"CONNECT [host]:GET HTTP/1.1[crlf][Host]: [host_port][crlf][crlf]"
    fields=[("Username", info["username"]),("Password",info.get("password") or "—"),("Expired On",f"{exp} ({remaining} days)"),("Bandwidth quota","Unlimited"),("Status","Active"),("IP Address",snap.get("PUBLIC_IP") or "—"),("Host",host),("SSH Port",snap.get("SSH_PORT","22")),("SSH-WS Port",snap.get("SSH_WS_PORT","80")),("Payload",payload),("Share / login command",link or f"ssh {info.get('linux_username') or info['username']}@{host}")]
    return boxed_receipt("SSH ACCOUNT RECEIPT",fields)

def _copy_prompt(link, enabled=False):
    if enabled:
        copy_text(link); print("Copied to clipboard (if terminal supports OSC52). Fallback: cat /tmp/deizzen-last-copy.txt")
        return
    try: choice=input("Press C + Enter to copy link (OSC52), Enter to skip").strip()
    except (EOFError,KeyboardInterrupt): return
    if choice.lower()=="c":
        copy_text(link); print("Copied to clipboard (if terminal supports OSC52). Fallback: cat /tmp/deizzen-last-copy.txt")

def cmd_create(args):
    db=DB()
    try:
        info=ssh.create_ssh_account(db,args.username,days=args.days,password=args.password,notes=args.notes or "")
        host=__import__('stack.state',fromlist=['load']).load().get("DOMAIN") or "—"
        link=f"ssh {info.get('linux_username',info['username'])}@{host}"
        for line in _ssh_receipt(info,link): print(line)
        _copy_prompt(link,args.copy); return 0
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
        host=__import__('stack.state',fromlist=['load']).load().get("DOMAIN") or "—"
        link=f"ssh {info.get('linux_username') or args.username}@{host}"
        for line in _ssh_receipt(info,link): print(line)
        _copy_prompt(link,args.copy); return 0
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
        print(f"✅ renewed {args.username}")
        print(f"  new expires: {r['expires_at']}")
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
    pr.set_defaults(func=cmd_renew)

    pe = sub.add_parser("expire", help="run expiry worker now")
    pe.set_defaults(func=cmd_expire)

    args = p.parse_args(argv)
    return args.func(args) or 0
