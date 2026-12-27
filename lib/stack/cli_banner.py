import argparse
import os
import sys
from . import banner as bn

CLEAR = "\033[2J\033[H"


def _clear():
    sys.stdout.write(CLEAR)
    sys.stdout.flush()


def _wait(msg="Press Enter to continue..."):
    try:
        input(f"  {msg}")
    except (KeyboardInterrupt, EOFError):
        print()


def _print_warnings(warnings):
    for warning in warnings or []:
        print(f"  ⚠️ {warning}")


def _print_ssh_result(ssh):
    ssh = ssh or {}
    if ssh.get("banner_file"):
        print(f"  ssh_banner: {ssh['banner_file']}")
    elif ssh.get("skipped"):
        print("  ssh_banner: skipped")
    if ssh.get("reloaded"):
        print(f"  ssh_reload: yes ({ssh.get('service') or 'sshd'})")
    elif not ssh.get("skipped") and not ssh.get("error"):
        print("  ssh_reload: no")


def _cmd_show(a):
    msg = bn.get_message()
    info = bn.preview(msg if msg else "")
    print(f"  message: {msg or '(not set)'}")
    print(f"  banner_file: {bn.BANNER_FILE} ({'present' if bn.BANNER_FILE.exists() else 'absent'})")
    print(f"  sshd_dropin: {bn.SSHD_DROPIN} ({'present' if bn.SSHD_DROPIN.exists() else 'absent'})")
    print(f"  fast_sshd_dropin: {bn.FAST_SSHD_DROPIN} ({'present' if bn.FAST_SSHD_DROPIN.exists() else 'absent'})")
    print(f"  size: {info['bytes']} bytes / {info['limit_bytes']} bytes limit, {info['lines']} lines")
    _print_warnings(info["warnings"])
    return 0


def _cmd_preview(a):
    info = bn.preview()
    if not info["message"]:
        print("  Server message is not set.")
        return 0
    print("  --- SSH banner preview (rendered) ---")
    print(info["rendered"])
    print("  --- end preview ---")
    print(f"  {info['bytes']} bytes / {info['limit_bytes']} bytes limit, {info['lines']} lines")
    _print_warnings(info["warnings"])
    return 0


def _emit_saved(result, verb):
    ssh = result.get("ssh") or {}
    if ssh.get("error"):
        print(f"❌ {ssh['error']}")
    else:
        print(f"  ✅ SERVER_MESSAGE {verb}: {result.get('message', '')}")
        print(f"  size: {result.get('bytes', 0)} bytes")
    _print_warnings(result.get("warnings"))
    _print_ssh_result(ssh)
    return 1 if ssh.get("error") else 0


def _save_text(message, edit=False):
    try:
        result = bn.edit_message(message) if edit else bn.set_message(message)
    except ValueError as exc:
        print(f"❌ {exc}")
        return 1
    return _emit_saved(result, "edited" if edit else "set")


def _cmd_set(a):
    return _save_text(a.message, edit=False)


def _cmd_edit(a):
    return _save_text(a.message, edit=True)


def _cmd_clear(a):
    result = bn.clear_message()
    ssh = result.get("ssh") or {}
    if ssh.get("error"):
        print(f"❌ {ssh['error']}")
        return 1
    print("  ✅ message cleared")
    print(f"  ssh_banner: {ssh.get('banner_file') or 'removed'}")
    return 0


def _cmd_set_file(a):
    try:
        message = bn.load_message_file(a.path)
    except ValueError as exc:
        print(f"❌ {exc}")
        return 1
    return _save_text(message, edit=False)


def _cmd_edit_file(a):
    try:
        message = bn.load_message_file(a.path)
    except ValueError as exc:
        print(f"❌ {exc}")
        return 1
    return _save_text(message, edit=True)


def _read_message_input(current=None):
    """Read a pasted message (END line) or load from a file."""
    print("  Paste your message now, then type END on its own line.")
    print("  Or type @/path/to/file to load the message from a file.")
    if current:
        print("  Current message:")
        print(current)
        print("  --- end current ---")
    try:
        first = input()
    except (EOFError, KeyboardInterrupt):
        return None
    path = None
    if first.startswith("@"):
        path = first[1:].strip()
        if not path:
            raise ValueError("file path is empty")
    else:
        candidate = os.path.expanduser(first.strip())
        if first.strip() and os.path.isfile(candidate):
            path = candidate
    if path:
        return bn.load_message_file(path)
    lines = [first]
    while True:
        try:
            line = input()
        except EOFError:
            break
        except KeyboardInterrupt:
            return None
        if line == "END":
            break
        lines.append(line)
    return "\n".join(lines)


def _menu_enter(edit=False):
    current = bn.get_message() if edit else ""
    if edit and not current:
        print("  No message is set yet — starting a new one.")
    try:
        message = _read_message_input(current if edit else None)
    except ValueError as exc:
        print(f"❌ {exc}")
        _wait()
        return
    if message is None:
        return
    if edit and message == current:
        print("  No change.")
        _wait()
        return
    try:
        result = bn.edit_message(message) if edit else bn.set_message(message)
    except ValueError as exc:
        print(f"❌ {exc}")
        _wait()
        return
    ssh = result.get("ssh") or {}
    if ssh.get("error"):
        print(f"❌ {ssh['error']}")
    else:
        print(f"  ✅ Server message {'edited' if edit else 'saved'} "
              f"({result.get('bytes', 0)} bytes).")
    _print_warnings(result.get("warnings"))
    _print_ssh_result(ssh)
    _wait()


def _menu_preview():
    info = bn.preview()
    if not info["message"]:
        print("  No server message is set.")
        _wait()
        return
    print("  --- SSH banner preview (rendered) ---")
    print(info["rendered"])
    print("  --- end preview ---")
    print(f"  {info['bytes']} bytes / {info['limit_bytes']} bytes limit, "
          f"{info['lines']} lines")
    _print_warnings(info["warnings"])
    _wait()


def _menu_clear():
    if not bn.get_message():
        print("  No server message to clear.")
        _wait()
        return
    try:
        answer = input("  Clear the server message? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if answer not in ("y", "yes"):
        print("  Cancelled.")
        _wait()
        return
    result = bn.clear_message()
    ssh = result.get("ssh") or {}
    if ssh.get("error"):
        print(f"❌ {ssh['error']}")
    else:
        print("  ✅ Server message cleared.")
    _wait()


def interactive_banner():
    """Interactive Server message menu: Enter new, Edit, Preview, Clear."""
    while True:
        _clear()
        msg = bn.get_message()
        info = bn.preview(msg if msg else "")
        print("  ┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓")
        print("  ┃  💬 SERVER MESSAGE                                       ┃")
        print("  ┣━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┫")
        if msg:
            print(f"  ┃  Status: set — {info['bytes']} bytes, {info['lines']} lines")
        else:
            print("  ┃  Status: not set")
        print(f"  ┃  Banner file: {'present' if bn.BANNER_FILE.exists() else 'absent'}   "
              f"sshd drop-in: {'present' if bn.SSHD_DROPIN.exists() else 'absent'}")
        print("  ┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛")
        print("  01  Enter new")
        print("  02  Edit")
        print("  03  Preview")
        print("  04  Clear")
        print("  05  Back")
        try:
            choice = input(f"\n  Select option (05 = back): ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print()
            break
        if not choice:
            continue
        if choice in ("5", "05", "b", "back", "q"):
            break
        if choice in ("1", "01"):
            _menu_enter(edit=False)
        elif choice in ("2", "02"):
            _menu_enter(edit=True)
        elif choice in ("3", "03"):
            _menu_preview()
        elif choice in ("4", "04"):
            _menu_clear()
        else:
            print("  Unknown option.")
            _wait()


def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu banner")
    sub = p.add_subparsers(dest="subcommand", required=True)
    sub.add_parser("show").set_defaults(func=_cmd_show)
    sub.add_parser("preview").set_defaults(func=_cmd_preview)
    ps = sub.add_parser("set")
    ps.add_argument("message")
    ps.set_defaults(func=_cmd_set)
    pe = sub.add_parser("edit")
    pe.add_argument("message")
    pe.set_defaults(func=_cmd_edit)
    psf = sub.add_parser("set-file")
    psf.add_argument("path")
    psf.set_defaults(func=_cmd_set_file)
    pef = sub.add_parser("edit-file")
    pef.add_argument("path")
    pef.set_defaults(func=_cmd_edit_file)
    sub.add_parser("clear").set_defaults(func=_cmd_clear)
    args = p.parse_args(argv)
    return args.func(args) or 0
