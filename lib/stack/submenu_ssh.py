"""Interactive SSH account submenu for Deizzen Stack."""
import sys
from .db import DB
from . import ssh_accounts as ssh
from . import ui
from .account_ux import boxed_receipt, expiry_details
from .clipboard import copy_text

CLEAR = "\033[2J\033[H"

def _clear():
    sys.stdout.write(CLEAR); sys.stdout.flush()

def _print(lines):
    for line in lines:
        print(line)

def _read_password(prompt=None):
    prompt = prompt or f"  {ui.C}Password (blank = auto): {ui.R}"
    raw = input(prompt)
    return None if raw == "" else raw

def _wait(msg="Press Enter to return..."):
    try:
        input(f"  {ui.C}{msg}{ui.R}")
    except (KeyboardInterrupt, EOFError):
        print()

def _header(w, title):
    return [
        ui.box_top(w),
        ui.row(f"{ui.H}🚀 DEIZZEN STACK  ┃ {title}{ui.R}", w),
        ui.box_bot(w),
    ]

def _stats(db):
    accts = ssh.list_accounts(db, protocol="ssh")
    active = sum(1 for a in accts if a["status"] == "active")
    expired = sum(1 for a in accts if a["status"] == "expired")
    deleted = sum(1 for a in accts if a["status"] == "deleted")
    return len(accts), active, expired, deleted

def show_main():
    _clear()
    w = ui.box_w()
    lines = _header(w, "SSH ACCOUNT MANAGEMENT")
    lines.extend(ui.section("🔐 SSH ACTIONS", w))
    db = DB()
    try:
        total, active, expired, deleted = _stats(db)
    finally:
        db.close()
    lines.append(ui.row(
        f"{ui.L}Active {ui.G}{active}{ui.L}   Expired {ui.R}{expired}"
        f"{ui.L}   Deleted {ui.R}{deleted}{ui.L}   Total {ui.C}{total}{ui.R}", w))
    lines.append(ui.divider(w))
    items = [
        ("01", "➕ Create account"),
        ("02", "📋 List accounts"),
        ("03", "🔍 Info / search"),
        ("04", "🔄 Renew"),
        ("05", "⏰ Run expiry now"),
        ("06", "🗑️ Delete"),
        ("07", "🔙 Back to dashboard"),
    ]
    for num, label in items:
        lines.append(ui.row(f"{ui.K}{num}{ui.R} {ui.V}{label}{ui.R}", w))
    lines.append(ui.box_bot(w))
    _print(lines)

def _create():
    _clear()
    w = ui.box_w()
    _print(_header(w, "➕ CREATE SSH ACCOUNT"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
        if not username:
            return
        days_s = input(f"  {ui.C}Expiry (days or YYYY-MM-DD) [30]: {ui.R}").strip()
        days = days_s or "30"
        pw = _read_password()
        notes = input(f"  {ui.C}Notes (optional): {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    except ValueError:
        print(f"  {ui.L}Invalid number of days{ui.R}")
        _wait()
        return
    db = DB()
    try:
        info = ssh.create_ssh_account(db, username, days=days, password=pw, notes=notes)
        _clear()
        w = ui.box_w()
        lines = [ui.box_top(w), ui.row(f"{ui.G}✅ SSH ACCOUNT CREATED{ui.R}", w),
                 ui.divider(w)]
        lines.append(ui.kv("👤", "Username", info["username"], w, 12, ui.V))
        lines.append(ui.kv("🔑", "Password", info["password"], w, 12, ui.V))
        lines.append(ui.kv("📅", "Expires", info["expires_at"], w, 12, ui.C))
        lines.append(ui.kv("🆔", "UID", str(info["uid"]), w, 12, ui.V))
        # Rich receipt below replaces the abbreviated legacy display.
        _ssh_details = info
        try:
            snap = __import__("stack.state", fromlist=["load"]).load()
            host = snap.get("DOMAIN") or snap.get("PUBLIC_IP") or "—"
            exp, rem = expiry_details(info["expires_at"])
            login = f"ssh {info.get('linux_username', info['username'])}@{host}"
            for receipt_line in boxed_receipt("SSH ACCOUNT RECEIPT", [("Username",info["username"]),("Password",info["password"]),("Expired On",f"{exp} ({rem} days)"),("Bandwidth quota","Unlimited"),("Status","Active"),("IP Address",snap.get("PUBLIC_IP") or "—"),("Host",host),("SSH Port",snap.get("SSH_PORT","22")),("SSH-WS Port",snap.get("SSH_WS_PORT","80")),("Payload","CONNECT [host]:GET HTTP/1.1[crlf][Host]: [host_port][crlf][crlf]"),("Share/login command",login)]): print(receipt_line)
            _copy_choice=input("Press C + Enter to copy link (OSC52), Enter to skip").strip()
            if _copy_choice.lower()=="c":
                copy_text(login); print("Copied to clipboard (if terminal supports OSC52). Fallback: cat /tmp/deizzen-last-copy.txt")
        except (EOFError, KeyboardInterrupt): pass
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _list():
    _clear()
    w = ui.box_w()
    db = DB()
    try:
        accts = ssh.list_accounts(db, protocol="ssh")
        lines = [ui.box_top(w),
                 ui.row(f"{ui.H}📋 SSH ACCOUNTS ({len(accts)}){ui.R}", w),
                 ui.divider(w)]
        if not accts:
            lines.append(ui.row(f"{ui.L}No accounts yet — press 01 to create one.{ui.R}", w))
        else:
            for a in accts:
                dot = ("🟢" if a["status"] == "active"
                       else ("🔴" if a["status"] == "expired" else "⚪"))
                exp = (a.get("expires_at") or "—")[:10]
                lines.append(ui.row(
                    f"  {dot} {ui.V}{a['username']:<18}{ui.R} "
                    f"{ui.L}{a['status']:<8}{ui.R} {ui.C}{exp}{ui.R}", w))
        lines.append(ui.box_bot(w))
        _print(lines)
    finally:
        db.close()
    _wait()

def _info():
    _clear()
    w = ui.box_w()
    _print(_header(w, "🔍 ACCOUNT INFO"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if not username:
        return
    db = DB()
    try:
        info = ssh.account_info(db, username)
        _clear()
        if not info:
            print(f"  {ui.L}❌ account '{username}' not found{ui.R}")
        else:
            lines = [ui.box_top(w),
                     ui.row(f"{ui.H}🔍 ACCOUNT INFO — {username}{ui.R}", w),
                     ui.divider(w)]
            for k in ("status", "protocol", "created_at", "expires_at",
                      "notes", "os_exists", "os_uid", "os_shell", "chage_expires"):
                if k in info and info[k] is not None:
                    lines.append(ui.kv("•", k, str(info[k]), w, 15, ui.V))
            lines.append(ui.box_bot(w))
            _print(lines)
            from . import state
            snap = state.load()
            host = snap.get("DOMAIN") or snap.get("PUBLIC_IP") or "—"
            link = f"ssh {info.get('linux_username') or username}@{host}"
            info["password"] = ssh.get_ssh_password(db, username)
            expires, remaining = expiry_details(info.get("expires_at"))
            receipt = [
                ("Username", username), ("Password", info.get("password") or "—"),
                ("Expired On", f"{expires} ({remaining} days)"),
                ("Bandwidth quota", "Unlimited"), ("Status", info.get("status", "—")),
                ("IP Address", snap.get("PUBLIC_IP") or "—"), ("Host", host),
                ("SSH Port", snap.get("SSH_PORT", "22")),
                ("SSH-WS Port", snap.get("SSH_WS_PORT", "80")),
                ("Payload", "CONNECT [host]:GET HTTP/1.1[crlf][Host]: [host_port][crlf][crlf]"),
                ("Share/login command", link),
            ]
            for receipt_line in boxed_receipt("SSH ACCOUNT RECEIPT", receipt):
                print(receipt_line)
            choice = input("Press C + Enter to copy link (OSC52), Enter to skip").strip()
            if choice.lower() == "c":
                copy_text(link); print("Copied to clipboard (if terminal supports OSC52). Fallback: cat /tmp/deizzen-last-copy.txt")
    finally:
        db.close()
    _wait()

def _renew():
    _clear()
    w = ui.box_w()
    _print(_header(w, "🔄 RENEW SSH ACCOUNT"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
        if not username: return
        days_s = input(f"  {ui.C}Expiry (days or YYYY-MM-DD) [30]: {ui.R}").strip()
        days = days_s or "30"
    except (KeyboardInterrupt, EOFError):
        print(); return
    except ValueError:
        print(f"  {ui.L}Invalid number{ui.R}"); _wait(); return
    db = DB()
    try:
        r = ssh.renew_ssh_account(db, username, days=days)
        _clear()
        print(f"  {ui.G}✅ renewed {username}{ui.R}")
        print(f"  {ui.L}new expires: {ui.C}{r['expires_at']}{ui.R}")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _delete():
    _clear()
    w = ui.box_w()
    _print(_header(w, "🗑️ DELETE SSH ACCOUNT"))
    print()
    try:
        username = input(f"  {ui.C}Username to delete: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if not username:
        return
    try:
        confirm = input(f"  {ui.L}Really delete '{username}'? [y/N]: {ui.R}").strip().lower()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if confirm not in ("y", "yes"):
        print(f"  {ui.L}cancelled{ui.R}")
        return
    db = DB()
    try:
        ssh.delete_ssh_account(db, username)
        print(f"  {ui.G}✅ deleted {username}{ui.R}")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _expire():
    db = DB()
    try:
        results = ssh.expire_due_accounts(db)
        _clear()
        if not results:
            print(f"  {ui.G}✓ no expired accounts{ui.R}")
        else:
            print(f"  {ui.G}✅ expired {len(results)} account(s){ui.R}")
            for r in results:
                mark = "✅" if r["ok"] else "❌"
                print(f"    {mark} {r['username']}")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def preview():
    """Print the submenu once (non-interactive test helper)."""
    show_main()

def interactive_ssh():
    while True:
        show_main()
        try:
            choice = input(f"\n  {ui.C}Select option (07 = back): {ui.R}").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print(); break
        if not choice:
            continue
        if choice in ("7", "07", "b", "back", "q"):
            break
        if choice in ("1", "01"): _create()
        elif choice in ("2", "02"): _list()
        elif choice in ("3", "03"): _info()
        elif choice in ("4", "04"): _renew()
        elif choice in ("5", "05"): _expire()
        elif choice in ("6", "06"): _delete()
        else:
            print(f"  {ui.L}Unknown option{ui.R}")
            _wait()
