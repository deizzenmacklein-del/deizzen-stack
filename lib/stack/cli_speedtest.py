"""CLI for real speed-test measurements with official result links."""
import argparse
import json

from . import speedtest_ui as st
from . import ui


def _copy_link(link):
    if not link:
        print("🔗 This result has no share link. Run a new test to get one.")
        return
    try:
        from .clipboard import prompt_copy
        prompt_copy(link, label="🔗 DEIZZEN speed-test result link")
    except Exception:
        print(f"🔗 Result link: {link}")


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
    link = st.result_link(result)
    lines.extend([
        ui.kv("💻", "Test server", result.get("server_name") or "Not reported", width, 16, ui.V),
        ui.kv("🕒", "Tested (UTC)", result.get("measured_at") or "—", width, 16, ui.V),
        ui.divider(width),
        ui.row(f"{ui.H}🔗 RESULT LINK{ui.R}", width),
    ])
    if link:
        for chunk in st.wrap_link(link, max(20, width - 16)):
            lines.append(ui.row(f"{ui.C}{chunk}{ui.R}", width))
    else:
        lines.append(ui.row(f"{ui.L}Share link unavailable this run (CLI gave none).{ui.R}", width))
    lines.extend([
        ui.divider(width),
        ui.row(f"{ui.L}📋 Record #{rid} saved in Deizzen history.{ui.R}", width),
        ui.row(f"{ui.L}A local backup copy is kept silently on this VPS.{ui.R}", width),
        ui.box_bot(width),
    ])
    return lines


def _cmd_run(args):
    print(f"  Running download/upload/ping speed test (hard limit {st.DEFAULT_TIMEOUT}s)...", flush=True)
    def _live(elapsed):
        # Live view: one updating line while the test runs.
        print(f"\r  ⏳ testing… {elapsed:.0f}s elapsed", end="", flush=True)
    try:
        result = st.run_test(on_progress=_live)
        print("\r" + " " * 48 + "\r", end="", flush=True)
        rid = st.save_result(result)
    except Exception as exc:
        print("\r" + " " * 48 + "\r", end="", flush=True)
        print(f"❌ {exc}")
        return 1
    if args.json:
        print(json.dumps({"id": rid, **result}, indent=2, sort_keys=True))
    else:
        for line in _result_lines(result, rid, ui.box_w()):
            print(line)
        if result.get("render_warning"):
            print(f"  {result['render_warning']}")
    if args.copy:
        _copy_link(st.result_link(result))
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
        link = st.result_link(row)  # normalizes old .png share URLs to the page
        if link:
            lines.append(ui.kv("🔗", "Result link", link, width, 16, ui.C))
        else:
            lines.append(ui.kv("🔗", "Result link", "No share link for this run", width, 16, ui.V))
        lines.append(ui.divider(width))
    lines.append(ui.box_bot(width))
    for line in lines:
        print(line)
    if args.copy:
        _copy_link(next((st.result_link(row) for row in rows if st.result_link(row)), None))
    return 0


def dispatch(argv):
    parser = argparse.ArgumentParser(prog="menu speedtest")
    sub = parser.add_subparsers(dest="subcommand", required=True)
    run = sub.add_parser("run")
    run.add_argument("--copy", action="store_true", help="offer one-key C/P copy of the result link")
    run.add_argument("--json", action="store_true", help="print machine-readable result including the result link")
    run.set_defaults(func=_cmd_run)
    history = sub.add_parser("history")
    history.add_argument("--limit", type=int, default=10)
    history.add_argument("--copy", action="store_true", help="offer one-key C/P copy of the newest result link")
    history.set_defaults(func=_cmd_history)
    args = parser.parse_args(argv)
    return args.func(args) or 0
