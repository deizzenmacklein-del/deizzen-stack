import sys
from . import services_ui as svc
from . import ui

CLEAR = "\033[2J\033[H"

def _clear(): sys.stdout.write(CLEAR); sys.stdout.flush()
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
    lines = _header(w, "🔧  SYSTEM SERVICES")
    lines.extend(ui.section("🔧  SERVICE CONTROL", w))
    rows = svc.list_services()
    active = sum(1 for r in rows if r["active"])
    lines.append(ui.row(
        f"{ui.L}Active {ui.G}{active}{ui.L} / {len(rows)} total{ui.R}", w))
    lines.append(ui.divider(w))
    for r in rows:
        dot = "🟢" if r["active"] else "🔴"
        col = ui.G if r["active"] else ui.L
        lines.append(ui.row(
            f"  {dot} {ui.V}{r['unit']:<28}{ui.R} {col}{'active' if r['active'] else 'inactive'}{ui.R}", w))
    lines.append(ui.divider(w))
    for num, label in [
        ("01", "🔄 Restart all services"),
        ("02", "⏸  Pause all (stop all Deizzen services)"),
        ("03", "▶  Resume all (start them back)"),
        ("04", "🔍 Show detailed status (pick one)"),
        ("05", "📜 View logs (pick one)"),
        ("06", "🔙 Back to dashboard"),
    ]:
        lines.append(ui.row(f"{ui.K}{num}{ui.R} {ui.V}{label}{ui.R}", w))
    lines.append(ui.box_bot(w))
    _print(lines)

def _restart_all():
    _clear(); w = ui.box_w()
    rows = svc.list_services()
    print(f"  {ui.C}Restarting {len(rows)} services...{ui.R}")
    for r in rows:
        res = svc.control(r["unit"], "restart")
        mark = "✅" if res["ok"] else "❌"
        print(f"  {mark} {r['unit']}")
    _wait()

def _pause_all():
    _clear(); w = ui.box_w()
    print(f"  {ui.L}⚠ This will STOP xray, nginx, ssh-http, the usage collector, and the timers.{ui.R}")
    print(f"  {ui.L}SSH stays running — you won't lose access.{ui.R}")
    try:
        c = input(f"  {ui.C}Continue? [y/N]: {ui.R}").strip().lower()
    except (KeyboardInterrupt, EOFError): print(); return
    if c not in ("y", "yes"): print(f"  {ui.L}cancelled{ui.R}"); return
    r = svc.pause_all()
    for x in r["results"]:
        print(f"  {'✅' if x['ok'] else '❌'} {x['unit']} stopped")
    print(f"\n  {ui.G}All paused. Resume with option 03.{ui.R}")
    _wait()

def _resume_all():
    _clear(); w = ui.box_w()
    r = svc.resume_all()
    for x in r["results"]:
        print(f"  {'✅' if x['ok'] else '❌'} {x['unit']} started")
    _wait()

def _detail_status():
    _clear(); w = ui.box_w()
    print(f"  {ui.L}Pick a service (1-{len(svc.MANAGED)}):{ui.R}")
    for i, (u, d) in enumerate(svc.MANAGED, 1):
        print(f"    {i}. {u} — {d}")
    try:
        ch = input(f"  {ui.C}> {ui.R}").strip()
    except (KeyboardInterrupt, EOFError): print(); return
    try:
        unit = svc.MANAGED[int(ch) - 1][0]
    except Exception:
        print(f"  {ui.L}invalid choice{ui.R}"); _wait(); return
    rc, out, _ = svc._run(["systemctl", "status", unit, "--no-pager", "-n", "10"])
    _clear()
    print(out or "(no output)")
    _wait()

def _view_logs():
    _clear(); w = ui.box_w()
    print(f"  {ui.L}Pick a service (1-{len(svc.MANAGED)}):{ui.R}")
    for i, (u, d) in enumerate(svc.MANAGED, 1):
        print(f"    {i}. {u} — {d}")
    try:
        ch = input(f"  {ui.C}> {ui.R}").strip()
    except (KeyboardInterrupt, EOFError): print(); return
    try:
        unit = svc.MANAGED[int(ch) - 1][0]
    except Exception:
        print(f"  {ui.L}invalid choice{ui.R}"); _wait(); return
    rc, out, _ = svc._run(["journalctl", "-u", unit, "-n", "30", "--no-pager"])
    _clear()
    print(out or "(no logs)")
    _wait()

def interactive_services():
    while True:
        show_main()
        try: choice = input(f"\n  {ui.C}Select option (06 = back): {ui.R}").strip().lower()
        except (KeyboardInterrupt, EOFError): print(); break
        if not choice: continue
        if choice in ("6", "06", "b", "back", "q"): break
        if choice in ("1", "01"): _restart_all()
        elif choice in ("2", "02"): _pause_all()
        elif choice in ("3", "03"): _resume_all()
        elif choice in ("4", "04"): _detail_status()
        elif choice in ("5", "05"): _view_logs()
        else: print(f"  {ui.L}Unknown option{ui.R}"); _wait()
