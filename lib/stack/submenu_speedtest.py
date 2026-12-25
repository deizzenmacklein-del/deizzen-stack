"""Interactive speed-test submenu with locally saved result reports."""
import sys

from . import speedtest_ui as st
from . import ui

CLEAR = "\033[2J\033[H"


def _c():
    sys.stdout.write(CLEAR)
    sys.stdout.flush()


def _p(lines):
    for line in lines:
        print(line)


def _w(message="Press Enter..."):
    try:
        input(f"  {ui.C}{message}{ui.R}")
    except (KeyboardInterrupt, EOFError):
        print()


def _h(width, title):
    return [ui.box_top(width), ui.row(f"{ui.H}🚀 DEIZZEN STACK  ┃ {title}{ui.R}", width), ui.box_bot(width)]


def _copy_prompt(path):
    if not path:
        return
    try:
        from .clipboard import prompt_copy
        # One key, no Enter. C requests OSC52; P prints the path for manual
        # copying when the phone SSH client blocks clipboard escape sequences.
        prompt_copy(path, label="saved report path")
    except Exception:
        print(f"Report path: {path}")


def _metric(value, suffix=""):
    return f"{value:.2f}{suffix}" if value is not None else "—"


def show_main():
    _c()
    width = ui.box_w()
    lines = _h(width, "⚡ SPEED TEST")
    lines.extend(ui.section("⚡ SPEED TEST ACTIONS", width))
    try:
        rows = st.history(3)
    except Exception:
        rows = []
    if rows:
        for row in rows:
            lines.append(ui.row(
                f"  {ui.L}{row['ts'][:16]} {ui.C}↓ {_metric(row['download_mbps'])} "
                f"↑ {_metric(row['upload_mbps'])} Mbps{ui.R}", width))
    else:
        lines.append(ui.row(f"{ui.L}No tests yet{ui.R}", width))
    lines.append(ui.divider(width))
    for number, label in [("01", "🚀 Run speed test now"), ("02", "📋 History"), ("03", "🔙 Back")]:
        lines.append(ui.row(f"{ui.K}{number}{ui.R} {ui.V}{label}{ui.R}", width))
    lines.append(ui.box_bot(width))
    _p(lines)


def _run():
    _c()
    width = ui.box_w()
    _p(_h(width, "🚀 RUNNING SPEED TEST"))
    print(f"  {ui.L}Testing download, upload and ping on this VPS (hard limit {st.DEFAULT_TIMEOUT}s)...{ui.R}", flush=True)
    try:
        result = st.run_test()
        rid = st.save_result(result)
        _c()
        width = ui.box_w()
        lines = [ui.box_top(width), ui.row(f"{ui.G}✅ SPEED TEST COMPLETE{ui.R}", width), ui.divider(width),
                 ui.kv("⬇️", "Download", _metric(result["download_mbps"], " Mbps"), width, 16, ui.C),
                 ui.kv("⬆️", "Upload", _metric(result["upload_mbps"], " Mbps"), width, 16, ui.C),
                 ui.kv("📡", "Ping", _metric(result["ping_ms"], " ms"), width, 16, ui.C)]
        if result.get("jitter_ms") is not None:
            lines.append(ui.kv("🎯", "Jitter", _metric(result["jitter_ms"], " ms"), width, 16, ui.C))
        if result.get("packet_loss_pct") is not None:
            lines.append(ui.kv("🧭", "Packet loss", _metric(result["packet_loss_pct"], "%"), width, 16, ui.C))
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
            ui.row(f"{ui.L}Generated locally from this run. No external screenshot.{ui.R}", width),
            ui.box_bot(width),
        ])
        _p(lines)
        if result.get("render_warning"):
            print(f"  {result['render_warning']}")
        _copy_prompt(result.get("report_path"))
    except Exception as exc:
        print(f"  {ui.L}❌ {exc}{ui.R}")
    _w()


def _hist():
    _c()
    width = ui.box_w()
    rows = st.history(20)
    lines = [ui.box_top(width), ui.row(f"{ui.H}📋 SPEEDTEST HISTORY{ui.R}", width), ui.divider(width)]
    for row in rows:
        lines.append(ui.kv("🕒", "Tested (UTC)", row["ts"], width, 16, ui.V))
        lines.append(ui.kv("⬇️", "Download", _metric(row["download_mbps"], " Mbps"), width, 16, ui.C))
        lines.append(ui.kv("⬆️", "Upload", _metric(row["upload_mbps"], " Mbps"), width, 16, ui.C))
        lines.append(ui.kv("📡", "Ping", _metric(row["ping_ms"], " ms"), width, 16, ui.C))
        lines.append(ui.kv("🖥️", "Test server", row.get("server_name") or "Not reported", width, 16, ui.V))
        if row.get("report_path"):
            folder, filename = st.report_parts(row["report_path"])
            lines.append(ui.kv("📁", "Report folder", folder, width, 16, ui.V))
            lines.append(ui.kv("🖼️", "Report file", filename, width, 16, ui.V))
        else:
            lines.append(ui.kv("🖼️", "Saved report", "Not saved (older result)", width, 16, ui.V))
        lines.append(ui.divider(width))
    if not rows:
        lines.append(ui.row(f"{ui.L}No history{ui.R}", width))
    lines.append(ui.box_bot(width))
    _p(lines)
    if rows:
        _copy_prompt(next((row.get("report_path") for row in rows if row.get("report_path")), None))
    _w()


def interactive_speedtest():
    while True:
        show_main()
        try:
            choice = input(f"\n  {ui.C}Select (03=back): {ui.R}").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print()
            break
        if not choice:
            continue
        if choice in ("3", "03", "b", "back", "q"):
            break
        if choice in ("1", "01"):
            _run()
        elif choice in ("2", "02"):
            _hist()
        else:
            print(f"  {ui.L}Unknown{ui.R}")
            _w()
