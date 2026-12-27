"""CLI for real speed-test measurements with official result links."""
import argparse
import json
import sys

from . import ookla
from . import speed_live
from . import speedtest_ui as st
from . import ui


def _copy_link(link):
    if not link:
        print("🔗 No live page link or official Ookla link available to copy.")
        return
    try:
        from .clipboard import prompt_copy
        prompt_copy(link, label="🔗 DEIZZEN speed-test link")
    except Exception:
        print(f"🔗 Link: {link}")


def _warn_data_use():
    print("  ⚠️  Speed test warning: this test uses a lot of data and may slow connected users briefly.")
    print("  It measures this server with Speedtest by Ookla and takes about 30–60 seconds.")
    print("  Only one speed test can run at a time.")


def _confirm_start(yes):
    _warn_data_use()
    if yes:
        return True
    if not sys.stdin.isatty():
        print("  Not started. Re-run with --yes to confirm "
              "(it uses a lot of data and may slow connected users briefly).")
        return False
    try:
        answer = input("  Start the speed test? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in ("y", "yes")


def _result_lines(result, rid, width):
    lines = [ui.box_top(width), ui.row(f"{ui.G}SPEED TEST COMPLETE{ui.R}", width),
             ui.divider(width),
             ui.kv("🔽", "Download", f"{result['download_mbps']:.2f} Mbps", width, 16, ui.C),
             ui.kv("🔼", "Upload", f"{result['upload_mbps']:.2f} Mbps", width, 16, ui.C),
             ui.kv("📡", "Ping", f"{result['ping_ms']:.2f} ms", width, 16, ui.C)]
    if result.get("jitter_ms") is not None:
        lines.append(ui.kv("🎯", "Jitter", f"{result['jitter_ms']:.2f} ms", width, 16, ui.C))
    if result.get("packet_loss_pct") is not None:
        lines.append(ui.kv("🧭", "Packet loss", f"{result['packet_loss_pct']:.2f}%", width, 16, ui.C))
    if result.get("duration_sec") is not None:
        lines.append(ui.kv("🕒", "Duration", f"{result['duration_sec']:.1f} seconds", width, 16, ui.C))
    lines.extend([
        ui.kv("💻", "Test server", result.get("server_name") or "Not reported", width, 16, ui.V),
        ui.kv("🕒", "Tested (UTC)", result.get("measured_at") or "—", width, 16, ui.V),
        ui.divider(width),
        ui.row(f"{ui.H}🔗 RESULT LINKS{ui.R}", width),
        ui.row(f"{ui.L}Printed below the box, unbroken, so you can tap or copy them.{ui.R}", width),
        ui.divider(width),
    ])
    if rid is not None:
        lines.append(ui.row(f"{ui.L}📋 Record #{rid} saved in Deizzen history.{ui.R}", width))
    else:
        lines.append(ui.row(f"{ui.L}⚠️ Record could not be saved in Deizzen history.{ui.R}", width))
    lines.append(ui.box_bot(width))
    return lines


def _print_links(live_url, official_link):
    """Print both links whole, one per line, outside the box."""
    if live_url:
        print(f"  🌐 Live page       : {live_url}")
    else:
        print("  🌐 Live page       : unavailable (set DOMAIN in stack.conf)")
    if official_link:
        print(f"  🏁 Official result : {official_link}")
    else:
        print(f"  🏁 Official result : {st.NO_OFFICIAL_LINK}")


def _cmd_run(args):
    if not _confirm_start(args.yes):
        return 1
    print(f"  Running download/upload/ping with official Ookla Speedtest CLI "
          f"(hard limit {st.DEFAULT_TIMEOUT}s)...", flush=True)
    try:
        handle = speed_live.begin_run()
    except speed_live.SpeedTestBusy as exc:
        print(f"  ⏳ {exc}")
        return 1
    except Exception as exc:
        print(f"  ❌ {exc}")
        return 1
    run_id = handle["run_id"]

    def _live(_elapsed):
        state = speed_live.load_run(run_id)
        line = "  ⏳ " + speed_live.describe_progress(state)
        print("\r" + line[:110].ljust(110), end="", flush=True)

    try:
        out = speed_live.execute_run(handle, on_progress=_live)
        print("\r" + " " * 110 + "\r", end="", flush=True)
    except Exception as exc:
        print("\r" + " " * 110 + "\r", end="", flush=True)
        print(f"  ❌ {exc}")
        return 1
    result = out["result"]
    if args.json:
        print(json.dumps({"id": out.get("record_id"), "live_url": out.get("url"), **result},
                         indent=2, sort_keys=True))
    else:
        for line in _result_lines(result, out.get("record_id"), ui.box_w()):
            print(line)
        _print_links(out.get("url"), out.get("link"))
        if out.get("save_error"):
            print(f"  ⚠️ Result could not be saved to history: {out['save_error']}")
        if result.get("render_warning"):
            print(f"  {result['render_warning']}")
    if args.copy:
        _copy_link(out.get("url") or out.get("link"))
    return 0


def _cmd_history(args):
    rows = st.history(args.limit)
    if not rows:
        print("  (no results yet)")
        return 0
    width = ui.box_w()
    lines = [ui.box_top(width), ui.row(f"{ui.H}SPEEDTEST HISTORY{ui.R}", width), ui.divider(width)]
    for row in rows:
        lines.append(ui.kv("🕒", "Tested (UTC)", row["ts"], width, 16, ui.V))
        lines.append(ui.kv("🔽", "Download", f"{row['download_mbps']:.2f} Mbps" if row['download_mbps'] is not None else "—", width, 16, ui.C))
        lines.append(ui.kv("🔼", "Upload", f"{row['upload_mbps']:.2f} Mbps" if row['upload_mbps'] is not None else "—", width, 16, ui.C))
        lines.append(ui.kv("📡", "Ping", f"{row['ping_ms']:.2f} ms" if row['ping_ms'] is not None else "—", width, 16, ui.C))
        lines.append(ui.kv("💻", "Test server", row.get("server_name") or "Not reported", width, 16, ui.V))
        link = st.result_link(row)
        lines.append(ui.kv("🏁", "Official result",
                           link or st.NO_OFFICIAL_LINK, width, 16, ui.C if link else ui.V))
        lines.append(ui.divider(width))
    lines.append(ui.box_bot(width))
    for line in lines:
        print(line)
    if args.copy:
        _copy_link(next((st.result_link(row) for row in rows if st.result_link(row)), None))
    return 0


def _cmd_install_cli(_args):
    result = ookla.install_official()
    if result.get("ok"):
        print(f"✅ {result.get('detail')}")
        return 0
    print(f"❌ {result.get('detail')}")
    return 1


def _cmd_status(_args):
    info = ookla.status()
    print(f"  Official Ookla CLI pinned : {info['pinned']} (package {info['pinned_deb']})")
    print(f"  Installed binary          : {info['path'] or 'not found'}")
    print(f"  Installed version         : {info['version'] or '—'}")
    print("  Licence note             : Ookla's free CLI EULA allows personal, non-commercial")
    print("                             use on a single personal computer only. A paid or")
    print("                             multi-user service needs a licence from Ookla.")
    print(f"                             {ookla.EULA_URL}")
    return 0 if info.get("installed") else 1


def dispatch(argv):
    parser = argparse.ArgumentParser(prog="menu speedtest")
    sub = parser.add_subparsers(dest="subcommand", required=True)
    run = sub.add_parser("run")
    run.add_argument("--copy", action="store_true", help="offer one-key C/P copy of the live page link")
    run.add_argument("--json", action="store_true", help="print machine-readable result including the official link")
    run.add_argument("--yes", action="store_true", help="confirm the data-use warning without prompting")
    run.set_defaults(func=_cmd_run)
    history = sub.add_parser("history")
    history.add_argument("--limit", type=int, default=10)
    history.add_argument("--copy", action="store_true", help="offer one-key C/P copy of the newest official link")
    history.set_defaults(func=_cmd_history)
    install_cli = sub.add_parser("install-cli", help="install/refresh the pinned official Ookla Speedtest CLI")
    install_cli.set_defaults(func=_cmd_install_cli)
    status = sub.add_parser("status", help="show official Ookla CLI status and licence note")
    status.set_defaults(func=_cmd_status)
    args = parser.parse_args(argv)
    return args.func(args) or 0
