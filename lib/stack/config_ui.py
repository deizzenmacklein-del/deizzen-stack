"""CLI + interactive for stack.conf editing."""
import argparse
import re
import sys
from . import state, ui

VALID_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
DOMAIN_RE = re.compile(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
IPV4_RE = re.compile(r"^(\d{1,3}\.){3}\d{1,3}$")

READONLY_KEYS = {"INSTALLED_AT", "INSTALLER_VERSION"}

KEY_DOCS = {
    "DOMAIN":         "Primary domain name (needs DNS → PUBLIC_IP)",
    "EMAIL":          "Let's Encrypt contact email",
    "SSH_WS_PORT":    "Port for the Deizzen SSH-HTTP service (usually 80)",
    "VLESS_PORT":     "Internal Xray VLESS WS port (loopback)",
    "VMESS_PORT":     "Internal Xray VMess WS port (loopback)",
    "TROJAN_PORT":    "Internal Xray Trojan WS port (loopback)",
    "XRAY_API_PORT":  "Internal Xray stats API port (loopback)",
    "PUBLIC_IP":      "Public IPv4 of this server",
    "PAYLOAD_BUILTIN_HOST": "Builtin Host used in SSH-WS payloads (blank = DOMAIN)",
}

def validate(key, value):
    if not VALID_KEY_RE.match(key):
        raise ValueError(f"invalid key name: {key}")
    if key in READONLY_KEYS:
        raise ValueError(f"{key} is read-only (managed by installer)")
    v = str(value).strip()
    if v == "":
        raise ValueError("value cannot be empty")
    if key == "DOMAIN":
        if not DOMAIN_RE.match(v):
            raise ValueError(f"not a valid domain: {v}")
    elif key == "EMAIL":
        if not EMAIL_RE.match(v):
            raise ValueError(f"not a valid email: {v}")
    elif key == "PUBLIC_IP":
        if not IPV4_RE.match(v):
            raise ValueError(f"not a valid IPv4: {v}")
        for octet in v.split("."):
            if not 0 <= int(octet) <= 255:
                raise ValueError(f"octet out of range: {octet}")
    elif key.endswith("_PORT"):
        try:
            n = int(v)
        except ValueError:
            raise ValueError(f"{key} must be an integer")
        if not 1 <= n <= 65535:
            raise ValueError(f"port must be 1..65535, got {n}")
    return v

def _save_config(data, original_domain):
    new_domain = data.get("DOMAIN", "")
    if new_domain != original_domain:
        from types import SimpleNamespace
        from . import domain_ui
        if domain_ui._cmd_set(SimpleNamespace(domain=new_domain)):
            return False
    state.save(data)
    return True

def _cmd_show(a):
    data = state.load()
    if not data:
        print("  (no stack.conf — nothing configured yet)")
        print(f"  path: {state.conf_path()}")
        return 0
    print(f"  file: {state.conf_path()}")
    print(f"  {'KEY':<18} {'VALUE':<40} NOTE")
    print(f"  {'-'*18} {'-'*40} {'-'*40}")
    for k in sorted(data.keys()):
        note = KEY_DOCS.get(k, "")
        mark = " (ro)" if k in READONLY_KEYS else ""
        print(f"  {k:<18} {str(data[k]):<40} {note}{mark}")
    return 0

def _cmd_get(a):
    data = state.load()
    if a.key not in data:
        print(f"  (unset) {a.key}"); return 1
    print(f"  {a.key}={data[a.key]}")
    return 0

def _cmd_set(a):
    try:
        v = validate(a.key, a.value)
    except ValueError as e:
        print(f"❌ {e}"); return 1
    if a.key == "DOMAIN":
        from types import SimpleNamespace
        from . import domain_ui
        return domain_ui._cmd_set(SimpleNamespace(domain=v))
    data = state.load()
    old = data.get(a.key)
    data[a.key] = v
    state.save(data)
    if old is None:
        print(f"✅ {a.key} set to {v}")
    elif old == v:
        print(f"  {a.key} already = {v} (no change)")
    else:
        print(f"✅ {a.key}: {old} → {v}")
        print(f"  ⚠  Some changes need services restarted:")
        if a.key == "DOMAIN":
            print(f"     • nginx reload, certbot re-issue for {v}")
            print(f"     • update DNS A record: {v} → {data.get('PUBLIC_IP', '?')}")
        elif a.key.endswith("_PORT"):
            print(f"     • restart the relevant systemd service")
    return 0

def _cmd_edit(a):
    data = state.load()
    original_domain = data.get("DOMAIN", "")
    print("  Interactive edit — press Enter to keep current value")
    print()
    for key in sorted(KEY_DOCS.keys()):
        cur = data.get(key, "")
        try:
            raw = input(f"  {key:<16} [{cur}]: ").strip()
        except (KeyboardInterrupt, EOFError):
            print(); return 0
        if not raw or raw == cur:
            continue
        try:
            v = validate(key, raw)
            data[key] = v
            print(f"    ✓ set to {v}")
        except ValueError as e:
            print(f"    ❌ {e} — skipped")
    if not _save_config(data, original_domain):
        return 1
    print()
    print(f"✅ saved {state.conf_path()}")
    return 0

def dispatch_cli(argv):
    p = argparse.ArgumentParser(prog="menu config",
                                description="Edit stack.conf settings")
    sub = p.add_subparsers(dest="subcommand", required=True)

    sub.add_parser("show", help="show all settings").set_defaults(func=_cmd_show)

    pg = sub.add_parser("get", help="read one setting")
    pg.add_argument("key"); pg.set_defaults(func=_cmd_get)

    ps = sub.add_parser("set", help="change one setting")
    ps.add_argument("key"); ps.add_argument("value"); ps.set_defaults(func=_cmd_set)

    pe = sub.add_parser("edit", help="walk through every key")
    pe.set_defaults(func=_cmd_edit)

    args = p.parse_args(argv)
    return args.func(args) or 0

CLEAR = "\033[2J\033[H"

def _clear():
    sys.stdout.write(CLEAR); sys.stdout.flush()

def _print(lines):
    for l in lines: print(l)

def _wait(msg="Press Enter to return..."):
    try: input(f"  {ui.C}{msg}{ui.R}")
    except (KeyboardInterrupt, EOFError): print()

def _header(w, title):
    return [
        ui.box_top(w),
        ui.row(f"{ui.H}🚀 DEIZZEN STACK  ┃ {title}{ui.R}", w),
        ui.box_bot(w),
    ]

def show_main():
    _clear()
    w = ui.box_w()
    data = state.load()
    lines = _header(w, "🔒 SETTINGS")
    lines.extend(ui.section("🔒 SETTINGS ACTIONS", w))
    lines.append(ui.row(
        f"{ui.L}Config file: {ui.C}{state.conf_path()}{ui.R}", w))
    lines.append(ui.row(
        f"{ui.L}Keys set: {ui.C}{len(data)}{ui.R}", w))
    lines.append(ui.divider(w))
    for num, label in [("01", "📖 Show all settings"),
                       ("02", "✏️ Edit one setting"),
                       ("03", "📝 Edit all interactively"),
                       ("04", "🔙 Back to dashboard")]:
        lines.append(ui.row(f"{ui.K}{num}{ui.R} {ui.V}{label}{ui.R}", w))
    lines.append(ui.box_bot(w))
    _print(lines)

def _show():
    _clear(); w = ui.box_w()
    data = state.load()
    lines = [ui.box_top(w),
             ui.row(f"{ui.H}📖 SETTINGS{ui.R}", w), ui.divider(w)]
    if not data:
        lines.append(ui.row(f"{ui.L}(no settings — install not run yet){ui.R}", w))
    else:
        for k in sorted(data.keys()):
            note = KEY_DOCS.get(k, "")
            mark = " (ro)" if k in READONLY_KEYS else ""
            lines.append(ui.kv("•", k, str(data[k]) + mark, w, 16, ui.V))
    lines.append(ui.box_bot(w))
    _print(lines)
    _wait()

def _set_one():
    _clear(); w = ui.box_w()
    _print(_header(w, "✏️ EDIT ONE SETTING")); print()
    print(f"  {ui.L}Available keys: {', '.join(sorted(KEY_DOCS.keys()))}{ui.R}")
    print()
    try:
        key = input(f"  {ui.C}Key: {ui.R}").strip().upper()
        if not key: return
        data = state.load()
        original_domain = data.get("DOMAIN", "")
        cur = data.get(key, "")
        raw = input(f"  {ui.C}Value [{cur}]: {ui.R}").strip()
        if not raw:
            print(f"  {ui.L}unchanged{ui.R}"); _wait(); return
        v = validate(key, raw)
        data[key] = v
        if not _save_config(data, original_domain):
            _wait(); return
        print(f"  {ui.G}✅ {key} = {v}{ui.R}")
    except ValueError as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    except (KeyboardInterrupt, EOFError):
        print()
    _wait()

def _edit_all():
    _clear(); w = ui.box_w()
    _print(_header(w, "📝 EDIT ALL SETTINGS")); print()
    print(f"  {ui.L}Press Enter to keep the current value{ui.R}")
    print()
    data = state.load()
    original_domain = data.get("DOMAIN", "")
    changed = 0
    for key in sorted(KEY_DOCS.keys()):
        cur = data.get(key, "")
        try:
            raw = input(f"  {ui.C}{key:<16} [{cur}]: {ui.R}").strip()
        except (KeyboardInterrupt, EOFError):
            print(); break
        if not raw or raw == cur:
            continue
        try:
            v = validate(key, raw)
            data[key] = v
            changed += 1
            print(f"    {ui.G}✓ set to {v}{ui.R}")
        except ValueError as e:
            print(f"    {ui.L}❌ {e} — skipped{ui.R}")
    if not _save_config(data, original_domain):
        _wait(); return
    print()
    print(f"  {ui.G}✅ saved ({changed} change{'s' if changed != 1 else ''}) → {state.conf_path()}{ui.R}")
    _wait()

def interactive_config():
    while True:
        show_main()
        try:
            choice = input(f"\n  {ui.C}Select option (04 = back): {ui.R}").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print(); break
        if not choice: continue
        if choice in ("4", "04", "b", "back", "q"): break
        if choice in ("1", "01"): _show()
        elif choice in ("2", "02"): _set_one()
        elif choice in ("3", "03"): _edit_all()
        else:
            print(f"  {ui.L}Unknown option{ui.R}"); _wait()
