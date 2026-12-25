"""CLI for real speed-test measurements and locally saved reports."""
import argparse
import json

from . import speedtest_ui as st
from . import ui


def _copy_report(path):
    if not path:
        print("This older result has no local report. Run a new test to create one.")
        return
    try:
        from .clipboard import prompt_copy
        prompt_copy(path, label="report path")
    except Exception:
        print(f"Report path: {path}")


def _result_lines(result, rid, width):
    lines = [ui.box_top(width), ui.row(f"{ui.G}SPEED TEST COMPLETE{ui.R}", width),
             ui.divider(width),
             ui.kv("⬇️", "Download", f"{result['download_mbps']:.2f} Mbps", width, 16, ui.C),
             ui.kv("⬆️", "Upload", f"{result['upload_mbps']:.2f} Mbps", width, 16, ui.C),
             ui.kv("📡", "Ping", f"{result['ping_ms']:.2f} ms", width, 16, ui.C)]
    if result.get("jitter_ms") is not None:
        lines.append(ui.kv("🎯", "Jitter", f"{result['jitter_ms']:.2f} ms", width, 16, ui.C))
    if result.get("packet_loss_pct") is not None:
        lines.append(ui.kv("🧭", "Packet loss", f"{result['packet_loss_pct']:.2f}%", width, 16, ui.C))
    if result.get("duration_sec") is not None:
        lines.append(ui.kv("⏱️", "Duration", f"{result['duration_sec']:.1f} seconds", width, 16, ui.C))
    report_folder, report_name = st.report_parts(result.get("report_path"))
    json_folder, json_name = st.report_parts(result.get("json_path"))
    lines.extend([
        ui.kv("🖥️", "Test server", result.get("server_name") or "Not reported", width, 16, ui.V),
        ui.kv("🕒", "Tested (UTC)", result.get("measured_at") or "—", width, 16, ui.V),
        ui.divider(width),
        ui.kv("📁", "Report folder", report_folder, width, 16, ui.V),
        ui.kv("🖼️", "Report file", report_name, width, 16, ui.V),
        ui.kv("🗂️", "JSON file", json_name if json_folder == report_folder else json_folder, width, 16, ui.V),
        ui.kv("📋", "Database ID", str(rid), width, 16, ui.V),
        ui.divider(width),
        ui.row(f"{ui.L}PNG/SVG + JSON generated locally from this run. No share URL.{ui.R}", width),
        ui.box_bot(width),
    ])
    return lines


def _cmd_run(args):
    print(f"  Running download/upload/ping speed test (hard limit {st.DEFAULT_TIMEOUT}s)...", flush=True)
    try:
        result = st.run_test()
        rid = st.save_result(result)
    except Exception as exc:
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
        _copy_report(result.get("report_path"))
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
        lines.append(ui.kv("⬇️", "Download", f"{row['download_mbps']:.2f} Mbps" if row['download_mbps'] is not None else "—", width, 16, ui.C))
        lines.append(ui.kv("⬆️", "Upload", f"{row['upload_mbps']:.2f} Mbps" if row['upload_mbps'] is not None else "—", width, 16, ui.C))
        lines.append(ui.kv("📡", "Ping", f"{row['ping_ms']:.2f} ms" if row['ping_ms'] is not None else "—", width, 16, ui.C))
        lines.append(ui.kv("🖥️", "Test server", row.get("server_name") or "Not reported", width, 16, ui.V))
        if row.get("report_path"):
            folder, filename = st.report_parts(row["report_path"])
            lines.append(ui.kv("📁", "Report folder", folder, width, 16, ui.V))
            lines.append(ui.kv("🖼️", "Report file", filename, width, 16, ui.V))
        else:
            lines.append(ui.kv("🖼️", "Saved report", "Not saved (older result)", width, 16, ui.V))
        lines.append(ui.divider(width))
    lines.append(ui.box_bot(width))
    for line in lines:
        print(line)
    if args.copy:
        _copy_report(next((row.get("report_path") for row in rows if row.get("report_path")), None))
    return 0


def dispatch(argv):
    parser = argparse.ArgumentParser(prog="menu speedtest")
    sub = parser.add_subparsers(dest="subcommand", required=True)
    run = sub.add_parser("run")
    run.add_argument("--copy", action="store_true", help="offer one-key copy of the saved report path")
    run.add_argument("--json", action="store_true", help="print machine-readable result including local report paths")
    run.set_defaults(func=_cmd_run)
    history = sub.add_parser("history")
    history.add_argument("--limit", type=int, default=10)
    history.add_argument("--copy", action="store_true", help="offer one-key copy of the newest local report path")
    history.set_defaults(func=_cmd_history)
    args = parser.parse_args(argv)
    return args.func(args) or 0
