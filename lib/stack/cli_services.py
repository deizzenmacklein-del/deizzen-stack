import argparse
from . import services_ui as svc

def _cmd_list(a):
    rows = svc.list_services()
    print(f"  {'UNIT':<30} {'STATE':<10} {'ENABLED':<8} DESC")
    print(f"  {'-'*30} {'-'*10} {'-'*8} {'-'*30}")
    for r in rows:
        state = "🟢 active" if r["active"] else "🔴 inactive"
        en = "yes" if r["enabled"] else "no"
        print(f"  {r['unit']:<30} {state:<10} {en:<8} {r['desc']}")
    active = sum(1 for r in rows if r["active"])
    print(f"  {active}/{len(rows)} active")
    return 0

def _cmd_status(a):
    rows = svc.list_services()
    r = next((x for x in rows if x["unit"] == a.unit or x["unit"].startswith(a.unit)), None)
    if not r:
        print(f"  unknown unit: {a.unit}"); return 1
    print(f"  unit    : {r['unit']}")
    print(f"  desc    : {r['desc']}")
    print(f"  active  : {r['active']}")
    print(f"  enabled : {r['enabled']}")
    rc, out, _ = svc._run(["systemctl", "show", r["unit"], "--property=ActiveEnterTimestamp,ActiveExitTimestamp,NRestarts"])
    for line in out.splitlines():
        print(f"  {line}")
    return 0

def _cmd_do(action):
    def fn(a):
        target = a.unit or "all"
        if target == "all":
            rows = svc.list_services()
            for r in rows:
                try:
                    res = svc.control(r["unit"], action)
                    mark = "✅" if res["ok"] else "❌"
                    print(f"  {mark} {r['unit']} {action}")
                except Exception as e:
                    print(f"  ❌ {r['unit']}: {e}")
        else:
            try:
                res = svc.control(target, action)
                mark = "✅" if res["ok"] else "❌"
                print(f"  {mark} {target} {action}" + (f" — {res['detail']}" if res.get("detail") and not res["ok"] else ""))
                return 0 if res["ok"] else 1
            except Exception as e:
                print(f"  ❌ {e}"); return 1
        return 0
    return fn

def _cmd_pause(a):
    r = svc.pause_all()
    for x in r["results"]:
        print(f"  {'✅' if x['ok'] else '❌'} {x['unit']} stopped")
    print()
    print("  ⚠ All Deizzen-managed services are paused. SSH still works.")
    print("  Run `menu services resume-all` to bring them back.")
    return 0

def _cmd_resume(a):
    r = svc.resume_all()
    for x in r["results"]:
        print(f"  {'✅' if x['ok'] else '❌'} {x['unit']} started")
    return 0

def _cmd_logs(a):
    unit = a.unit
    n = a.lines
    rc, out, _ = svc._run(["journalctl", "-u", unit, "-n", str(n), "--no-pager"])
    print(out or "(no output)")
    return 0

def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu services")
    sub = p.add_subparsers(dest="subcommand", required=True)

    sub.add_parser("list").set_defaults(func=_cmd_list)
    ps = sub.add_parser("status"); ps.add_argument("unit"); ps.set_defaults(func=_cmd_status)

    for verb in ("start", "stop", "restart"):
        pv = sub.add_parser(verb)
        pv.add_argument("unit", nargs="?")
        pv.set_defaults(func=_cmd_do(verb))

    sub.add_parser("pause-all").set_defaults(func=_cmd_pause)
    sub.add_parser("resume-all").set_defaults(func=_cmd_resume)

    pl = sub.add_parser("logs")
    pl.add_argument("unit")
    pl.add_argument("-n", "--lines", type=int, default=30)
    pl.set_defaults(func=_cmd_logs)

    args = p.parse_args(argv)
    return args.func(args) or 0
