import argparse
from . import banner as bn

def _cmd_show(a):
    msg = bn.get_message()
    print(f"  message: {msg or '(not set)'}")
    print(f"  banner_file: {bn.BANNER_FILE} ({'present' if bn.BANNER_FILE.exists() else 'absent'})")
    print(f"  sshd_dropin: {bn.SSHD_DROPIN} ({'present' if bn.SSHD_DROPIN.exists() else 'absent'})")
    print(f"  fast_sshd_dropin: {bn.FAST_SSHD_DROPIN} ({'present' if bn.FAST_SSHD_DROPIN.exists() else 'absent'})")
    return 0

def _cmd_set(a):
    try:
        r = bn.set_message(a.message)
    except ValueError as e:
        print(f"❌ {e}"); return 1
    print(f"  ✅ SERVER_MESSAGE set: {r['message']}")
    print(f"  ssh_banner: {r['ssh'].get('banner_file') or 'skipped'}")
    print(f"  ssh_reload: {r['ssh'].get('reloaded')}")
    return 0

def _cmd_clear(a):
    r = bn.clear_message()
    print(f"  ✅ message cleared")
    print(f"  ssh_banner: {r['ssh'].get('banner_file') or 'removed'}")
    return 0

def _cmd_edit(a):
    current = bn.get_message()
    print(f"  current: {current or '(not set)'}")
    try:
        r = bn.edit_message(a.message)
    except ValueError as e:
        print(f"❌ {e}"); return 1
    print(f"  ✅ SERVER_MESSAGE edited: {r['message']}")
    print(f"  ssh_banner: {r['ssh'].get('banner_file') or 'skipped'}")
    print(f"  ssh_reload: {r['ssh'].get('reloaded')}")
    return 0

def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu banner")
    sub = p.add_subparsers(dest="subcommand", required=True)
    sub.add_parser("show").set_defaults(func=_cmd_show)
    ps = sub.add_parser("set"); ps.add_argument("message"); ps.set_defaults(func=_cmd_set)
    pe = sub.add_parser("edit"); pe.add_argument("message"); pe.set_defaults(func=_cmd_edit)
    sub.add_parser("clear").set_defaults(func=_cmd_clear)
    args = p.parse_args(argv)
    return args.func(args) or 0
