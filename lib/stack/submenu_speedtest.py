"""Interactive speed-test submenu with live page link and official result."""
import sys

from . import speed_live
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


def _copy_prompt(link):
    if not link:
        print("  🔗 No live page link or official Ookla link available to copy.")
        return
    try:
        from .clipboard import prompt_copy
        prompt_copy(link, label="🔗 DEIZZEN speed-test link")
    except Exception:
        print(f"🔗 Link: {link}")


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


def _warning_screen():
    width = ui.box_w()
    lines = [ui.box_top(width),
             ui.row(f"{ui.YL}⚠️ SPEED TEST WARNING{ui.R}" if hasattr(ui, "YL") else f"{ui.H}⚠️ SPEED TEST WARNING{ui.R}", width),
             ui.divider(width),
             ui.row(f"{ui.V}This test uses a lot of data and may slow connected users briefly.{ui.R}", width),
             ui.row(f"{ui.V}It measures this server with Speedtest by Ookla (about 30–60 seconds).{ui.R}", width),
             ui.row(f"{ui.L}Only one test can run at a time. The live page link lasts 24 hours.{ui.R}", width),
             ui.box_bot(width)]
    _p(lines)


def _links(live_url, official_link):
    if live_url:
        print(f"  🌐 Live page       : {live_url}")
    else:
        print("  🌐 Live page       : unavailable (set DOMAIN in stack.conf)")
    if official_link:
        print(f"  🏁 Official result : {official_link}")
    else:
        print(f"  🏁 Official result : {st.NO_OFFICIAL_LINK}")


def _run():
    _c()
    _warning_screen()
    try:
        answer = input(f"\n  {ui.C}Start the speed test? [y/N]: {ui.R}").strip().lower()
    except (KeyboardInterrupt, EOFError):
        print()
        return
    if answer not in ("y", "yes"):
        return
    try:
        handle = speed_live.begin_run()
    except speed_live.SpeedTestBusy as exc:
        print(f"  {ui.L}⏳ {exc}{ui.R}")
        _w()
        return
    except Exception as exc:
        print(f"  {ui.L}❌ {exc}{ui.R}")
        _w()
        return
    run_id = handle["run_id"]
    print(f"  {ui.L}Running official Ookla Speedtest CLI (hard limit {st.DEFAULT_TIMEOUT}s)...{ui.R}", flush=True)

    def _live(_elapsed):
        state = speed_live.load_run(run_id)
        line = f"  ⏳ {speed_live.describe_progress(state)}"
        print("\r" + line[:110].ljust(110), end="", flush=True)

    try:
        out = speed_live.execute_run(handle, on_progress=_live)
        print("\r" + " " * 110 + "\r", end="", flush=True)
    except Exception as exc:
        print("\r" + " " * 110 + "\r", end="", flush=True)
        print(f"  {ui.L}❌ {exc}{ui.R}")
        _w()
        return
    result = out["result"]
    rid = out.get("record_id")
    _c()
    width = ui.box_w()
    lines = [ui.box_top(width), ui.row(f"{ui.G}✅ SPEED TEST COMPLETE{ui.R}", width), ui.divider(width),
             ui.kv("🔽", "Download", _metric(result["download_mbps"], " Mbps"), width, 16, ui.C),
             ui.kv("🔼", "Upload", _metric(result["upload_mbps"], " Mbps"), width, 16, ui.C),
             ui.kv("📡", "Ping", _metric(result["ping_ms"], " ms"), width, 16, ui.C)]
    if result.get("jitter_ms") is not None:
        lines.append(ui.kv("🎯", "Jitter", _metric(result["jitter_ms"], " ms"), width, 16, ui.C))
    if result.get("packet_loss_pct") is not None:
        lines.append(ui.kv("🧭", "Packet loss", _metric(result["packet_loss_pct"], "%"), width, 16, ui.C))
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
    _p(lines)
    _links(out.get("url"), out.get("link"))
    if out.get("save_error"):
        print(f"  ⚠️ Result could not be saved to history: {out['save_error']}")
    if result.get("render_warning"):
        print(f"  {result['render_warning']}")
    _copy_prompt(out.get("url") or out.get("link"))
    _w()


def _hist():
    _c()
    width = ui.box_w()
    rows = st.history(20)
    lines = [ui.box_top(width), ui.row(f"{ui.H}📋 SPEEDTEST HISTORY{ui.R}", width), ui.divider(width)]
    for row in rows:
        lines.append(ui.kv("🕒", "Tested (UTC)", row["ts"], width, 16, ui.V))
        lines.append(ui.kv("🔽", "Download", _metric(row["download_mbps"], " Mbps"), width, 16, ui.C))
        lines.append(ui.kv("🔼", "Upload", _metric(row["upload_mbps"], " Mbps"), width, 16, ui.C))
        lines.append(ui.kv("📡", "Ping", _metric(row["ping_ms"], " ms"), width, 16, ui.C))
        lines.append(ui.kv("💻", "Test server", row.get("server_name") or "Not reported", width, 16, ui.V))
        link = st.result_link(row)
        lines.append(ui.kv("🏁", "Official result",
                           link or st.NO_OFFICIAL_LINK, width, 16, ui.C if link else ui.V))
        lines.append(ui.divider(width))
    if not rows:
        lines.append(ui.row(f"{ui.L}No history{ui.R}", width))
    lines.append(ui.box_bot(width))
    _p(lines)
    if rows:
        _copy_prompt(next((st.result_link(row) for row in rows if st.result_link(row)), None))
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
