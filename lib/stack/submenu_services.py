"""Interactive System Services submenu using the shared Deizzen UI."""
import sys
from . import services_ui as svc
from . import ui

CLEAR = "\033[2J\033[H"


def _clear():
    sys.stdout.write(CLEAR)
    sys.stdout.flush()


def _print(lines):
    for line in lines:
        print(line)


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


def _box(w, title, body_rows):
    lines = [ui.box_top(w), ui.row(f"{ui.H}{title}{ui.R}", w), ui.divider(w)]
    lines.extend(body_rows)
    lines.append(ui.box_bot(w))
    return lines


def _status_col(active):
    # System palette: blue/cyan for values, not green text.
    return ui.C if active else ui.L


def _service_picker(w, title, prompt):
    rows = svc.list_services()
    body = []
    for i, r in enumerate(rows, 1):
        col = _status_col(r["active"])
        state = "active" if r["active"] else "inactive"
        boot = "🟢" if r["active"] else "🔴"
        body.append(ui.row(
            f"  {ui.K}{i}.{ui.R} {boot} {ui.V}{r['unit']:<28}{ui.R} "
            f"{col}{state:<8}{ui.R} {ui.L}{r['desc']}{ui.R}", w))
    _print(_box(w, title, body))
    try:
        return input(f"\n  {ui.C}{prompt} (1-{len(rows)}): {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print()
        return ""


def show_main():
    _clear()
    w = ui.box_w()
    lines = _header(w, "🔧 SYSTEM SERVICES")
    lines.extend(ui.section("🔧 SERVICE CONTROL", w))
    rows = svc.list_services()
    active = sum(1 for r in rows if r["active"])
    lines.append(ui.row(
        f"{ui.L}Active {ui.C}{active}{ui.L} / {len(rows)} total{ui.R}", w))
    lines.append(ui.divider(w))
    for r in rows:
        dot = "🟢" if r["active"] else "🔴"
        col = _status_col(r["active"])
        lines.append(ui.row(
            f"  {dot} {ui.V}{r['unit']:<28}{ui.R} "
            f"{col}{'active' if r['active'] else 'inactive'}{ui.R}", w))
    lines.append(ui.divider(w))
    for num, label in [
        ("01", "🔄 Restart all services"),
        ("02", "⏸️ Pause all (stop all Deizzen services)"),
        ("03", "▶️ Resume all (start them back)"),
        ("04", "🔍 Show detailed status (pick one)"),
        ("05", "📜 View logs (pick one)"),
        ("06", "⬅️ Back to dashboard"),
    ]:
        lines.append(ui.row(f"{ui.K}{num}{ui.R} {ui.V}{label}{ui.R}", w))
    lines.append(ui.box_bot(w))
    _print(lines)


def _restart_all():
    _clear()
    w = ui.box_w()
    _print(_header(w, "🔄 RESTART ALL SERVICES"))
    print()
    rows = svc.list_services()
    body = [ui.row(f"{ui.L}Restarting {len(rows)} services...{ui.R}", w)]
    for r in rows:
        res = svc.control(r["unit"], "restart")
        mark = "✅" if res["ok"] else "❌"
        col = ui.C if res["ok"] else ui.L
        body.append(ui.row(f"  {mark} {ui.V}{r['unit']:<28}{ui.R} {col}{'restarted' if res['ok'] else 'failed'}{ui.R}", w))
    _clear()
    _print(_box(w, "🔄 RESTART RESULTS", body))
    _wait()


def _pause_all():
    _clear()
    w = ui.box_w()
    _print(_header(w, "⏸️ PAUSE ALL SERVICES"))
    print()
    warn = [
        ui.row(f"{ui.L}This stops xray, nginx, ssh-http, the usage collector, and the timers.{ui.R}", w),
        ui.row(f"{ui.L}SSH stays running — you will not lose access.{ui.R}", w),
        ui.row(f"{ui.L}Users will lose VPN access until you resume the services.{ui.R}", w),
    ]
    _print(_box(w, "⚠️ PAUSE WARNING", warn))
    print()
    try:
        c = input(f"  {ui.C}Continue? [y/N]: {ui.R}").strip().lower()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if c not in ("y", "yes"):
        print(f"  {ui.L}Cancelled. Nothing was stopped.{ui.R}")
        _wait()
        return
    r = svc.pause_all()
    body = []
    for x in r["results"]:
        mark = "✅" if x["ok"] else "❌"
        col = ui.C if x["ok"] else ui.L
        body.append(ui.row(f"  {mark} {ui.V}{x['unit']:<28}{ui.R} {col}stopped{ui.R}", w))
    body.append(ui.divider(w))
    body.append(ui.row(f"{ui.C}All paused. Resume with option 03.{ui.R}", w))
    _clear()
    _print(_box(w, "⏸️ PAUSE RESULTS", body))
    _wait()


def _resume_all():
    _clear()
    w = ui.box_w()
    r = svc.resume_all()
    body = []
    for x in r["results"]:
        mark = "✅" if x["ok"] else "❌"
        col = ui.C if x["ok"] else ui.L
        body.append(ui.row(f"  {mark} {ui.V}{x['unit']:<28}{ui.R} {col}started{ui.R}", w))
    _print(_box(w, "▶️ RESUME RESULTS", body))
    _wait()


def _detail_status():
    _clear()
    w = ui.box_w()
    ch = _service_picker(w, "🔍 SERVICE DETAILED STATUS", "Pick a service")
    if not ch:
        return
    try:
        unit = svc.list_services()[int(ch) - 1]["unit"]
    except Exception:
        print(f"  {ui.L}Invalid choice.{ui.R}")
        _wait(); return
    rc, out, _ = svc._run(["systemctl", "status", unit, "--no-pager", "-n", "10"])
    _clear()
    w = ui.box_w()
    _print(_header(w, "🔍 SERVICE DETAILED STATUS"))
    print()
    print(out or f"  {ui.L}(no output){ui.R}")
    _wait()


def _view_logs():
    _clear()
    w = ui.box_w()
    ch = _service_picker(w, "📜 SERVICE LOGS", "Pick a service")
    if not ch:
        return
    try:
        unit = svc.list_services()[int(ch) - 1]["unit"]
    except Exception:
        print(f"  {ui.L}Invalid choice.{ui.R}")
        _wait(); return
    rc, out, _ = svc._run(["journalctl", "-u", unit, "-n", "30", "--no-pager"])
    _clear()
    w = ui.box_w()
    _print(_header(w, f"📜 LOGS — {unit}"))
    print()
    print(out or f"  {ui.L}(no logs){ui.R}")
    _wait()


def interactive_services():
    while True:
        show_main()
        try:
            choice = input(f"\n  {ui.C}Select option (06 = back): {ui.R}").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print(); break
        if not choice:
            continue
        if choice in ("6", "06", "b", "back", "q"):
            break
        if choice in ("1", "01"):
            _restart_all()
        elif choice in ("2", "02"):
            _pause_all()
        elif choice in ("3", "03"):
            _resume_all()
        elif choice in ("4", "04"):
            _detail_status()
        elif choice in ("5", "05"):
            _view_logs()
        else:
            print(f"  {ui.L}Unknown option.{ui.R}")
            _wait()
