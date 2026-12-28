"""Interactive SSH account submenu for Deizzen Stack."""
import sys
from .db import DB
from . import ssh_accounts as ssh
from . import ui
from .account_ux import expiry_details, ssh_receipt_lines, ssh_receipt_text
from .clipboard import prompt_copy_full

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
        f"{ui.L}Active {ui.C}{active}{ui.L}   Expired {ui.R}{expired}"
        f"{ui.L}   Deleted {ui.R}{deleted}{ui.L}   Total {ui.C}{total}{ui.R}", w))
    lines.append(ui.divider(w))
    items = [
        ("01", "➕ Create account"),
        ("02", "📋 List accounts"),
        ("03", "🔍 Info / search"),
        ("04", "🔄 Renew"),
        ("05", "⏰ Run expiry now"),
        ("06", "❌ Delete"),
        ("07", "⚡ Limit speed"),
        ("08", "🔙 Back to dashboard"),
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
        quota_s = input(f"  {ui.C}Bandwidth quota (GB, lifetime; 0 = unlimited) [0]: {ui.R}").strip()
        devices_s = input(f"  {ui.C}Device limit (0 = unlimited) [0]: {ui.R}").strip()
        speed_s = input(f"  {ui.C}Speed per device (Mbps, 0 = unlimited, min 1) [0]: {ui.R}").strip()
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
        # Phase 3: quota/devices/speed at creation (0/Enter = unlimited).
        quota_bytes = 0
        try:
            from . import account_limits as al
            lim = al.set_creation_limits(
                db, "ssh", username,
                quota_gb=float(quota_s) if quota_s else 0,
                device_limit=int(devices_s) if devices_s else 0,
                speed_mbps=float(speed_s) if speed_s else 0)
            quota_bytes = lim["quota_bytes"]
        except Exception as e:
            print(f"  {ui.L}⚠ limits not applied: {e}{ui.R}")
        _clear()
        w = ui.box_w()
        info["quota_bytes"] = quota_bytes
        receipt_lines = ssh_receipt_lines(info)
        for receipt_line in receipt_lines:
            print(receipt_line)
        try:
            prompt_copy_full(ssh_receipt_text(info, quota_bytes=quota_bytes), "🔐 DEIZZEN SSH account receipt")
        except (EOFError, KeyboardInterrupt):
            pass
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
            info["password"] = ssh.get_ssh_password(db, username)
            try:
                quota_bytes = int(info.get("quota_bytes") or 0)
            except (TypeError, ValueError):
                quota_bytes = 0
            info["quota_bytes"] = quota_bytes
            for receipt_line in ssh_receipt_lines(info, quota_bytes=quota_bytes):
                print(receipt_line)
            prompt_copy_full(ssh_receipt_text(info, quota_bytes=quota_bytes), "🔐 DEIZZEN SSH account receipt")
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
        info = ssh.account_info(db, username) or {}
        info.update(r)
        info["password"] = ssh.get_ssh_password(db, username)
        try:
            quota_bytes = int(info.get("quota_bytes") or 0)
        except (TypeError, ValueError):
            quota_bytes = 0
        info["quota_bytes"] = quota_bytes
        for receipt_line in ssh_receipt_lines(info, quota_bytes=quota_bytes):
            print(receipt_line)
        prompt_copy_full(ssh_receipt_text(info, quota_bytes=quota_bytes), "🔐 DEIZZEN SSH account receipt")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _delete():
    _clear()
    w = ui.box_w()
    _print(_header(w, "❌ DELETE SSH ACCOUNT"))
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

def _limit_speed():
    _clear()
    w = ui.box_w()
    _print(_header(w, "⚡ LIMIT SSH SPEED"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
        if not username:
            return
        speed_s = input(f"  {ui.C}Speed per device (Mbps, 0 = unlimited, min 1): {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    db = DB()
    try:
        from . import account_limits as al
        mbps = float(speed_s) if speed_s else 0
        r = al.edit_limits(db, "ssh", username, speed_mbps=mbps)
        speed_message = (f"{mbps:g} Mbps per device" if mbps else "Unlimited")
        _clear()
        w = ui.box_w()
        _print(_header(w, "⚡ LIMIT SSH SPEED"))
        print()
        print(f"  {ui.G}✅ SSH speed limit set to {speed_message} for {username}. 😊{ui.R}")
        speed_info = (r or {}).get("speed") if isinstance(r, dict) else None
        if isinstance(speed_info, dict):
            detail = speed_info.get("error") or speed_info.get("tc_error")
            if detail:
                print(f"  {ui.L}⚠ {detail}{ui.R}")
            elif speed_info.get("kbps"):
                tc_info = speed_info.get("tc") if isinstance(speed_info.get("tc"), dict) else speed_info
                print(f"  {ui.G}✅ tc applied on {tc_info.get('iface', 'ssh')}{ui.R}")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

# Aliases for callers that use other names.
_speed = _limit_speed
_limit = _limit_speed
_throttle = _limit_speed


def interactive_ssh():
    while True:
        show_main()
        try:
            choice = input(f"\n  {ui.C}Select option (08 = back): {ui.R}").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print(); break
        if not choice:
            continue
        if choice in ("8", "08", "b", "back", "q"): break
        if choice in ("1", "01"): _create()
        elif choice in ("2", "02"): _list()
        elif choice in ("3", "03"): _info()
        elif choice in ("4", "04"): _renew()
        elif choice in ("5", "05"): _expire()
        elif choice in ("6", "06"): _delete()
        elif choice in ("7", "07", "speed", "limit"): _limit_speed()
        else:
            print(f"  {ui.L}Unknown option{ui.R}")
            _wait()
