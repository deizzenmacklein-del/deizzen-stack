"""CLI for speedtest execution and history."""
import argparse
from . import speedtest_ui as st
from . import ui


def _copy(url):
    if not url:
        print("No results URL is available to copy.")
        return
    try:
        from .clipboard import copy_text
        copy_text(url)
        print("Copied to clipboard (if terminal supports OSC52). Fallback: cat /tmp/deizzen-last-copy.txt")
    except Exception:
        print(url)


def _cmd_run(args):
    print("  Running speed test (up to 180 seconds)...")
    try:
        result = st.run_test()
        rid = st.save_result(result)
    except Exception as exc:
        print(f"❌ {exc}")
        return 1
    width = ui.box_w()
    fields = [ui.box_top(width), ui.row(f"{ui.G}SPEED TEST RESULT{ui.R}", width), ui.divider(width),
              ui.kv("⬇️", "Download Mbps", f"{result['download_mbps']:.2f}", width, 16, ui.C),
              ui.kv("⬆️", "Upload Mbps", f"{result['upload_mbps']:.2f}", width, 16, ui.C),
              ui.kv("📡", "Ping ms", f"{result['ping_ms']:.2f}", width, 16, ui.C),
              ui.kv("🔗", "Results URL", result.get("result_url") or "—", width, 16, ui.V),
              ui.divider(width), ui.row(f"Saved result id={rid}", width), ui.box_bot(width)]
    for line in fields:
        print(line)
    if args.copy:
        _copy(result.get("result_url"))
    return 0


def _cmd_history(args):
    rows = st.history(args.limit)
    if not rows:
        print("  (no results yet)")
        return 0
    width = ui.box_w()
    lines = [ui.box_top(width), ui.row(f"{ui.H}SPEEDTEST HISTORY{ui.R}", width), ui.divider(width)]
    for row in rows:
        lines.append(ui.kv("⬇️", "Download Mbps", f"{row['download_mbps']:.2f}" if row['download_mbps'] is not None else "—", width, 16, ui.C))
        lines.append(ui.kv("⬆️", "Upload Mbps", f"{row['upload_mbps']:.2f}" if row['upload_mbps'] is not None else "—", width, 16, ui.C))
        lines.append(ui.kv("📡", "Ping ms", f"{row['ping_ms']:.2f}" if row['ping_ms'] is not None else "—", width, 16, ui.C))
        lines.append(ui.kv("🔗", "Results URL", row.get("result_url") or "—", width, 16, ui.V))
        lines.append(ui.divider(width))
    lines.append(ui.box_bot(width))
    for line in lines:
        print(line)
    if args.copy:
        _copy(next((row.get("result_url") for row in rows if row.get("result_url")), None))
    return 0


def dispatch(argv):
    parser = argparse.ArgumentParser(prog="menu speedtest")
    sub = parser.add_subparsers(dest="subcommand", required=True)
    run = sub.add_parser("run")
    run.add_argument("--copy", action="store_true", help="copy results URL using OSC52")
    run.set_defaults(func=_cmd_run)
    history = sub.add_parser("history")
    history.add_argument("--limit", type=int, default=10)
    history.add_argument("--copy", action="store_true", help="copy newest available results URL")
    history.set_defaults(func=_cmd_history)
    args = parser.parse_args(argv)
    return args.func(args) or 0
