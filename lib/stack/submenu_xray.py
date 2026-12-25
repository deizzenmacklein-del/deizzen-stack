"""Interactive submenu for VLESS / VMess / Trojan accounts."""
import sys
from .db import DB
from . import xray_accounts as xray
from . import ui
from .account_ux import boxed_receipt, expiry_details
from .clipboard import copy_text

CLEAR = "\033[2J\033[H"

PROTO_META = {
    "vless":  {"emoji": "🚀", "label": "VLESS"},
    "vmess":  {"emoji": "💎", "label": "VMESS"},
    "trojan": {"emoji": "🔷", "label": "TROJAN"},
}

def _clear():
    sys.stdout.write(CLEAR); sys.stdout.flush()

def _print(lines):
    for line in lines:
        print(line)

def _wait(msg="Press Enter to return..."):
    try:
        input(f"  {ui.C}{msg}{ui.R}")
    except (KeyboardInterrupt, EOFError):
        print()

def _meta(protocol):
    return PROTO_META[protocol]

def _title(protocol):
    m = _meta(protocol)
    return f"{m['emoji']} {m['label']} MANAGEMENT"

def _header(w, title):
    return [
        ui.box_top(w),
        ui.row(f"{ui.H}🚀 DEIZZEN STACK  ┃ {title}{ui.R}", w),
        ui.box_bot(w),
    ]

def _stats(db, protocol):
    accts = xray.list_xray_accounts(db, protocol=protocol)
    active = sum(1 for a in accts if a["status"] == "active")
    expired = sum(1 for a in accts if a["status"] == "expired")
    deleted = sum(1 for a in accts if a["status"] == "deleted")
    return len(accts), active, expired, deleted

def show_main(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    lines = _header(w, _title(protocol))
    lines.extend(ui.section(f"{m['emoji']} {m['label']} ACTIONS", w))
    db = DB()
    try:
        total, active, expired, deleted = _stats(db, protocol)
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

def _create(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    _print(_header(w, f"➕ CREATE {m['label']} ACCOUNT"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
        if not username:
            return
        days_s = input(f"  {ui.C}Expiry (days or YYYY-MM-DD) [30]: {ui.R}").strip()
        days = days_s or "30"
        notes = input(f"  {ui.C}Notes (optional): {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    except ValueError:
        print(f"  {ui.L}Invalid number of days{ui.R}")
        _wait(); return
    db = DB()
    try:
        info = xray.create_xray_account(db, protocol, username, days=days, notes=notes)
        _clear()
        w = ui.box_w()
        lines = [ui.box_top(w),
                 ui.row(f"{ui.G}✅ {m['label']} ACCOUNT CREATED{ui.R}", w),
                 ui.divider(w)]
        lines.append(ui.kv("👤", "Username", info["username"], w, 12, ui.V))
        lines.append(ui.kv("🔑", "Credential", info["credential"], w, 12, ui.V))
        lines.append(ui.kv("📧", "Email", info["email"], w, 12, ui.V))
        lines.append(ui.kv("📅", "Expires", info["expires_at"], w, 12, ui.C))
        lines.append(ui.box_bot(w))
        _print(lines)
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _list(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    db = DB()
    try:
        accts = xray.list_xray_accounts(db, protocol=protocol)
        lines = [ui.box_top(w),
                 ui.row(f"{ui.H}📋 {m['label']} ACCOUNTS ({len(accts)}){ui.R}", w),
                 ui.divider(w)]
        if not accts:
            lines.append(ui.row(
                f"{ui.L}No accounts yet — press 01 to create one.{ui.R}", w))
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

def _info(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    _print(_header(w, f"🔍 {m['label']} ACCOUNT INFO"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if not username:
        return
    db = DB()
    try:
        info = xray.account_info(db, protocol, username)
        _clear()
        if not info:
            print(f"  {ui.L}❌ account '{username}' not found for {protocol}{ui.R}")
        else:
            lines = [ui.box_top(w),
                     ui.row(f"{ui.H}🔍 {m['label']} INFO — {username}{ui.R}", w),
                     ui.divider(w)]
            for k in ("status", "created_at", "expires_at", "notes",
                      "credential", "in_xray_config"):
                if k in info and info[k] is not None:
                    lines.append(ui.kv("•", k, str(info[k]), w, 15, ui.V))
            lines.append(ui.box_bot(w))
            _print(lines)
    finally:
        db.close()
    _wait()

def _renew(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    _print(_header(w, f"🔄 RENEW {m['label']} ACCOUNT"))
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
        r = xray.renew_xray_account(db, protocol, username, days=days)
        _clear()
        print(f"  {ui.G}✅ renewed {username} ({protocol}){ui.R}")
        print(f"  {ui.L}new expires: {ui.C}{r['expires_at']}{ui.R}")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _delete(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    _print(_header(w, f"🗑️ DELETE {m['label']} ACCOUNT"))
    print()
    try:
        username = input(f"  {ui.C}Username to delete: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if not username:
        return
    try:
        confirm = input(f"  {ui.L}Really delete '{username}' ({protocol})? [y/N]: {ui.R}").strip().lower()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if confirm not in ("y", "yes"):
        print(f"  {ui.L}cancelled{ui.R}")
        return
    db = DB()
    try:
        xray.delete_xray_account(db, protocol, username)
        print(f"  {ui.G}✅ deleted {username} ({protocol}){ui.R}")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _expire():
    db = DB()
    try:
        results = xray.expire_due_accounts_xray(db)
        _clear()
        if not results:
            print(f"  {ui.G}✓ no expired xray accounts{ui.R}")
        else:
            print(f"  {ui.G}✅ expired {len(results)} account(s){ui.R}")
            for r in results:
                mark = "✅" if r["ok"] else "❌"
                print(f"    {mark} {r['username']} ({r['protocol']})")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def interactive_xray(protocol):
    while True:
        show_main(protocol)
        try:
            choice = input(f"\n  {ui.C}Select option (07 = back): {ui.R}").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print(); break
        if not choice:
            continue
        if choice in ("7", "07", "b", "back", "q"):
            break
        if choice in ("1", "01"): _create(protocol)
        elif choice in ("2", "02"): _list(protocol)
        elif choice in ("3", "03"): _info(protocol)
        elif choice in ("4", "04"): _renew(protocol)
        elif choice in ("5", "05"): _expire()
        elif choice in ("6", "06"): _delete(protocol)
        else:
            print(f"  {ui.L}Unknown option{ui.R}")
            _wait()

def preview(protocol):
    show_main(protocol)

# --- Phase 2d.1: share-link-aware interactive overrides ---

def _create(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    _print(_header(w, f"➕ CREATE {m['label']} ACCOUNT"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
        if not username:
            return
        days_s = input(f"  {ui.C}Expiry (days or YYYY-MM-DD) [30]: {ui.R}").strip()
        days = days_s or "30"
        notes = input(f"  {ui.C}Notes (optional): {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    except ValueError:
        print(f"  {ui.L}Invalid number of days{ui.R}"); _wait(); return
    db = DB()
    try:
        info = xray.create_xray_account(db, protocol, username, days=days, notes=notes)
        link = xray.share_link(protocol, username, info["credential"])
        _clear()
        w = ui.box_w()
        lines = [ui.box_top(w),
                 ui.row(f"{ui.G}✅ {m['label']} ACCOUNT CREATED{ui.R}", w),
                 ui.divider(w)]
        lines.append(ui.kv("👤", "Username", info["username"], w, 12, ui.V))
        lines.append(ui.kv("🔑", "Credential", info["credential"], w, 12, ui.V))
        lines.append(ui.kv("🔖", "Xray ID", f"{username}@{protocol}", w, 12, ui.C))
        lines.append(ui.kv("📅", "Expires", info["expires_at"], w, 12, ui.C))
        lines.append(ui.row("", w))
        lines.append(ui.row(f"{ui.H}📋 SHARE LINK — copy the line below{ui.R}", w))
        lines.append(ui.box_bot(w))
        _print(lines)
        print()
        print(f"  {ui.C}{link}{ui.R}")
        print()
        print(f"  {ui.L}↑ full link (triple-click or terminal-copy to grab it){ui.R}")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _info(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    _print(_header(w, f"🔍 {m['label']} ACCOUNT INFO"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if not username:
        return
    db = DB()
    try:
        info = xray.account_info(db, protocol, username)
        _clear()
        if not info:
            print(f"  {ui.L}❌ account '{username}' not found for {protocol}{ui.R}")
        else:
            link = None
            if info.get("credential"):
                try:
                    link = xray.share_link(protocol, username, info["credential"])
                except Exception:
                    link = None
            lines = [ui.box_top(w),
                     ui.row(f"{ui.H}🔍 {m['label']} INFO — {username}{ui.R}", w),
                     ui.divider(w)]
            for k in ("status", "created_at", "expires_at", "notes",
                      "credential", "in_xray_config"):
                if k in info and info[k] is not None:
                    lines.append(ui.kv("•", k, str(info[k]), w, 15, ui.V))
            lines.append(ui.kv("🔖", "xray_id", f"{username}@{protocol}", w, 15, ui.C))
            if link:
                lines.append(ui.row("", w))
                lines.append(ui.row(f"{ui.H}📋 SHARE LINK — copy the line below{ui.R}", w))
            lines.append(ui.box_bot(w))
            _print(lines)
            if link:
                print()
                print(f"  {ui.C}{link}{ui.R}")
                print()
                print(f"  {ui.L}↑ full link{ui.R}")
    finally:
        db.close()
    _wait()

# --- Phase 2d.2: share link inside the box (wrapped) ---

def _wrap_link(s, width):
    """Split a long link into lines that fit `width` visual columns."""
    out = []
    cur = ""
    for ch in s:
        if ui.vlen(cur + ch) > width:
            out.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        out.append(cur)
    return out or [""]

def _create(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    _print(_header(w, f"➕ CREATE {m['label']} ACCOUNT"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
        if not username:
            return
        days_s = input(f"  {ui.C}Expiry (days or YYYY-MM-DD) [30]: {ui.R}").strip()
        days = days_s or "30"
        notes = input(f"  {ui.C}Notes (optional): {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    except ValueError:
        print(f"  {ui.L}Invalid number of days{ui.R}"); _wait(); return
    db = DB()
    try:
        info = xray.create_xray_account(db, protocol, username, days=days, notes=notes)
        link = xray.share_link(protocol, username, info["credential"])
        _clear()
        w = ui.box_w()
        inner = max(20, w - 4)
        lines = [ui.box_top(w),
                 ui.row(f"{ui.G}✅ {m['label']} ACCOUNT CREATED{ui.R}", w),
                 ui.divider(w)]
        lines.append(ui.kv("👤", "Username", info["username"], w, 12, ui.V))
        lines.append(ui.kv("🔑", "Credential", info["credential"], w, 12, ui.V))
        lines.append(ui.kv("🔖", "Xray ID", f"{username}@{protocol}", w, 12, ui.C))
        lines.append(ui.kv("📅", "Expires", info["expires_at"], w, 12, ui.C))
        lines.append(ui.divider(w))
        lines.append(ui.row(f"{ui.H}📋 SHARE LINK{ui.R}", w))
        lines.append(ui.divider(w))
        for chunk in _wrap_link(link, inner):
            lines.append(ui.row(f"{ui.C}{chunk}{ui.R}", w))
        lines.append(ui.divider(w))
        lines.append(ui.row(f"{ui.L}💡 one-line copy (outside menu):{ui.R}", w))
        lines.append(ui.row(f"{ui.C}  menu {protocol} info {username}{ui.R}", w))
        lines.append(ui.box_bot(w))
        _print(lines)
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _info(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    _print(_header(w, f"🔍 {m['label']} ACCOUNT INFO"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if not username:
        return
    db = DB()
    try:
        info = xray.account_info(db, protocol, username)
        _clear()
        if not info:
            print(f"  {ui.L}❌ account '{username}' not found for {protocol}{ui.R}")
            _wait(); return
        link = None
        if info.get("credential"):
            try:
                link = xray.share_link(protocol, username, info["credential"])
            except Exception:
                link = None
        w = ui.box_w()
        inner = max(20, w - 4)
        lines = [ui.box_top(w),
                 ui.row(f"{ui.H}🔍 {m['label']} INFO — {username}{ui.R}", w),
                 ui.divider(w)]
        for k in ("status", "created_at", "expires_at", "notes",
                  "credential", "in_xray_config"):
            if k in info and info[k] is not None:
                lines.append(ui.kv("•", k, str(info[k]), w, 15, ui.V))
        lines.append(ui.kv("🔖", "xray_id", f"{username}@{protocol}", w, 15, ui.C))
        if link:
            lines.append(ui.divider(w))
            lines.append(ui.row(f"{ui.H}📋 SHARE LINK{ui.R}", w))
            lines.append(ui.divider(w))
            for chunk in _wrap_link(link, inner):
                lines.append(ui.row(f"{ui.C}{chunk}{ui.R}", w))
            lines.append(ui.divider(w))
            lines.append(ui.row(f"{ui.L}💡 one-line copy (outside menu):{ui.R}", w))
            lines.append(ui.row(f"{ui.C}  menu {protocol} info {username}{ui.R}", w))
        lines.append(ui.box_bot(w))
        _print(lines)
    finally:
        db.close()
    _wait()

# --- Phase 2d.3: strip the "one-line copy" hint from create/info boxes ---

def _create(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    _print(_header(w, f"➕ CREATE {m['label']} ACCOUNT"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
        if not username:
            return
        days_s = input(f"  {ui.C}Expiry (days or YYYY-MM-DD) [30]: {ui.R}").strip()
        days = days_s or "30"
        notes = input(f"  {ui.C}Notes (optional): {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    except ValueError:
        print(f"  {ui.L}Invalid number of days{ui.R}"); _wait(); return
    db = DB()
    try:
        info = xray.create_xray_account(db, protocol, username, days=days, notes=notes)
        link = xray.share_link(protocol, username, info["credential"])
        _clear()
        w = ui.box_w()
        inner = max(20, w - 4)
        lines = [ui.box_top(w),
                 ui.row(f"{ui.G}✅ {m['label']} ACCOUNT CREATED{ui.R}", w),
                 ui.divider(w)]
        lines.append(ui.kv("👤", "Username", info["username"], w, 12, ui.V))
        lines.append(ui.kv("🔑", "Credential", info["credential"], w, 12, ui.V))
        lines.append(ui.kv("🔖", "Xray ID", f"{username}@{protocol}", w, 12, ui.C))
        lines.append(ui.kv("📅", "Expires", info["expires_at"], w, 12, ui.C))
        lines.append(ui.divider(w))
        lines.append(ui.row(f"{ui.H}📋 SHARE LINK{ui.R}", w))
        lines.append(ui.divider(w))
        for chunk in _wrap_link(link, inner):
            lines.append(ui.row(f"{ui.C}{chunk}{ui.R}", w))
        lines.append(ui.box_bot(w))
        _print(lines)
        exp, rem = expiry_details(info["expires_at"])
        path = "/trojan-ws" if protocol == "trojan" else f"/{protocol}"
        receipt=[("Username",username),("Protocol",protocol),("Credential/UUID/password",info["credential"]),("Xray ID",f"{username}@{protocol}"),("Expires",f"{exp} ({rem} days)"),("Server",link.split("@",1)[1].split(":",1)[0]),("Port",link.split(":",2)[2].split("?",1)[0]),("Path",path),("Transport","ws"),("TLS","tls")]
        for receipt_line in boxed_receipt(f"{protocol.upper()} ACCOUNT RECEIPT",receipt,link=link): print(receipt_line)
        _copy_choice=input("Press C + Enter to copy link (OSC52), Enter to skip").strip()
        if _copy_choice.lower()=="c": copy_text(link); print("Copied to clipboard (if terminal supports OSC52). Fallback: cat /tmp/deizzen-last-copy.txt")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _info(protocol):
    _clear()
    w = ui.box_w()
    m = _meta(protocol)
    _print(_header(w, f"🔍 {m['label']} ACCOUNT INFO"))
    print()
    try:
        username = input(f"  {ui.C}Username: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if not username:
        return
    db = DB()
    try:
        info = xray.account_info(db, protocol, username)
        _clear()
        if not info:
            print(f"  {ui.L}❌ account '{username}' not found for {protocol}{ui.R}")
            _wait(); return
        link = None
        if info.get("credential"):
            try:
                link = xray.share_link(protocol, username, info["credential"])
            except Exception:
                link = None
        w = ui.box_w()
        inner = max(20, w - 4)
        lines = [ui.box_top(w),
                 ui.row(f"{ui.H}🔍 {m['label']} INFO — {username}{ui.R}", w),
                 ui.divider(w)]
        for k in ("status", "created_at", "expires_at", "notes",
                  "credential", "in_xray_config"):
            if k in info and info[k] is not None:
                lines.append(ui.kv("•", k, str(info[k]), w, 15, ui.V))
        lines.append(ui.kv("🔖", "xray_id", f"{username}@{protocol}", w, 15, ui.C))
        if link:
            lines.append(ui.divider(w))
            lines.append(ui.row(f"{ui.H}📋 SHARE LINK{ui.R}", w))
            lines.append(ui.divider(w))
            for chunk in _wrap_link(link, inner):
                lines.append(ui.row(f"{ui.C}{chunk}{ui.R}", w))
        lines.append(ui.box_bot(w))
        _print(lines)
        if link:
            expires, remaining = expiry_details(info["expires_at"])
            from . import state
            cfg = state.load()
            host = cfg.get("DOMAIN") or cfg.get("PUBLIC_IP") or "—"
            port = cfg.get("TLS_PORT", "443")
            fields = [("Username", username), ("Protocol", protocol),
                      ("Credential/UUID/password", info.get("credential") or "—"),
                      ("Xray ID", f"{username}@{protocol}"),
                      ("Expires", f"{expires} ({remaining} days)"),
                      ("Server", host), ("Port", port),
                      ("Path", "/trojan-ws" if protocol == "trojan" else f"/{protocol}"),
                      ("Transport", "ws"), ("TLS", "tls")]
            for receipt_line in boxed_receipt(f"{protocol.upper()} ACCOUNT RECEIPT", fields, link=link):
                print(receipt_line)
            choice=input("Press C + Enter to copy link (OSC52), Enter to skip").strip()
            if choice.lower()=="c":
                copy_text(link); print("Copied to clipboard (if terminal supports OSC52). Fallback: cat /tmp/deizzen-last-copy.txt")
    finally:
        db.close()
    _wait()
