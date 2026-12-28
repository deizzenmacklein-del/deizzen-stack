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
            print("📋 Please select the text above and copy it on your device:")
        return
    prompt_copy_full(text, "🔐 DEIZZEN SSH account receipt")

def cmd_create(args):
    db=DB()
    try:
        info=ssh.create_ssh_account(db,args.username,days=args.days,password=args.password,notes=args.notes or "")
        # Phase 3: data quota (GB), device limit and per-device speed are
        # set at creation (0/Enter = unlimited, speed minimum 1 Mbps).
        quota_bytes = 0
        try:
            from . import account_limits as al
            lim = al.set_creation_limits(
                db, "ssh", args.username,
                quota_gb=getattr(args, "quota_gb", 0) or 0,
                device_limit=getattr(args, "devices", 0) or 0,
                speed_mbps=getattr(args, "speed_mbps", 0) or 0)
            quota_bytes = lim["quota_bytes"]
        except Exception as e:
            print(f"  ⚠ limits not applied: {e}")
        info["quota_bytes"] = quota_bytes
        for line in _ssh_receipt(info, quota_bytes=quota_bytes): print(line)
        _copy_prompt(ssh_receipt_text(info, quota_bytes=quota_bytes), getattr(args, "copy", False)); return 0
    except Exception as e: print(f"❌ {e}"); return 1
    finally: db.close()

def cmd_off(args):
    db = DB()
    try:
        from . import account_limits as al
        r = al.turn_off_ssh(db, args.username)
        print(f"✅ {args.username} turned OFF — disconnected {r['sessions_disconnected']} session(s), internet stopped. Nothing deleted.")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def cmd_on(args):
    db = DB()
    try:
        from . import account_limits as al
        r = al.turn_on_ssh(db, args.username)
        if r["on"]:
            print(f"✅ {args.username} turned ON with the same username and password.")
        else:
            print(f"⚠ {args.username} stays OFF: {r.get('detail', '')}")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def cmd_speed(args):
    db = DB()
    try:
        from . import account_limits as al
        mbps = getattr(args, "mbps", None)
        if mbps is None:
            mbps = getattr(args, "mbps_opt", None)
        if mbps is None:
            print(f"  {ui.L}❌ please provide a speed in Mbps (0 = unlimited, min 1){ui.R}")
            return 1
        r = al.edit_limits(db, "ssh", args.username, speed_mbps=mbps)
        speed_message = (f"{mbps:g} Mbps per device" if mbps else "Unlimited")
        print(f"  {ui.G}✅ SSH speed limit set to {speed_message} for {args.username}.{ui.R}")
        speed_info = (r or {}).get("speed") if isinstance(r, dict) else None
        if isinstance(speed_info, dict):
            detail = speed_info.get("error") or speed_info.get("tc_error")
            if detail:
                print(f"  {ui.L}⚠ {detail}{ui.R}")
            elif speed_info.get("kbps"):
                tc_info = speed_info.get("tc") if isinstance(speed_info.get("tc"), dict) else speed_info
                print(f"  {ui.G}✅ tc applied on {tc_info.get('iface', 'ssh')}{ui.R}")
        return 0
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
        return 1
    finally:
        db.close()


def cmd_limits(args):
    db = DB()
    try:
        from . import account_limits as al
        r = al.edit_limits(db, "ssh", args.username,
                           quota_gb=args.quota_gb, device_limit=args.devices,
                           speed_mbps=args.speed_mbps,
                           add_quota_gb=args.add_quota_gb,
                           reset_used=bool(args.reset_used))
        print(f"✅ limits updated for {args.username}: {r['updates']}")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def cmd_password(args):
    db = DB()
    try:
        from . import account_limits as al
        pw = args.password
        if not pw:
            import getpass
            pw = getpass.getpass("New SSH password: ")
            if not pw:
                print("❌ password cannot be empty"); return 1
        al.change_ssh_password(db, args.username, pw)
        print(f"✅ SSH password changed for {args.username}.")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

def cmd_disconnect(args):
    db = DB()
    try:
        from . import account_limits as al
        r = al.disconnect_ssh_sessions(db, args.username)
        print(f"✅ disconnected {r['disconnected']} session(s) of {args.username} (the account itself stays ON).")
        return 0
    except Exception as e:
        print(f"❌ {e}"); return 1
    finally:
        db.close()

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
    pc.add_argument("--devices", type=int, default=0, help="SSH device limit (0 = unlimited)")
    pc.add_argument("--speed-mbps", type=float, default=0, help="SSH speed per device in Mbps (0 = unlimited, min 1)")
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

    poff = sub.add_parser("off", help="turn off (disconnect + stop internet, nothing deleted)")
    poff.add_argument("username")
    poff.set_defaults(func=cmd_off)

    pon = sub.add_parser("on", help="turn on with the same username/password")
    pon.add_argument("username")
    pon.set_defaults(func=cmd_on)

    plim = sub.add_parser("limits", help="edit data/devices/speed limits")
    plim.add_argument("username")
    plim.add_argument("--quota-gb", type=float, default=None)
    plim.add_argument("--add-quota-gb", type=float, default=None)
    plim.add_argument("--devices", type=int, default=None)
    plim.add_argument("--speed-mbps", type=float, default=None)
    plim.add_argument("--reset-used", action="store_true")
    plim.set_defaults(func=cmd_limits)

    psp = sub.add_parser("speed", aliases=["throttle", "rate-limit", "limit-speed"],
                         help="limit SSH speed for one account")
    psp.add_argument("username")
    psp.add_argument("mbps", nargs="?", type=float, default=None,
                     help="speed in Mbps (0 = unlimited, min 1)")
    psp.add_argument("--mbps", "--speed-mbps", dest="mbps_opt", type=float, default=None,
                     help="speed in Mbps (0 = unlimited, min 1)")
    psp.set_defaults(func=cmd_speed)

    ppw = sub.add_parser("password", help="change SSH password")
    ppw.add_argument("username")
    ppw.add_argument("--password", default=None, help="new password (prompted if omitted)")
    ppw.set_defaults(func=cmd_password)

    pdc = sub.add_parser("disconnect", help="disconnect live SSH sessions")
    pdc.add_argument("username")
    pdc.set_defaults(func=cmd_disconnect)

    args = p.parse_args(argv)
    return args.func(args) or 0
