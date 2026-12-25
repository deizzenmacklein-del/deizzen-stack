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


def _copy_prompt(link):
    if not link:
        print("  🔗 No share link was returned for this run — see the numbers above.")
        return
    try:
        from .clipboard import prompt_copy
        # One key, no Enter. C copies the result LINK automatically;
        # P prints the link + copies it (for clients that block OSC 52).
        prompt_copy(link, label="🔗 DEIZZEN speed-test result link")
    except Exception:
        print(f"🔗 Result link: {link}")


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
    def _live(elapsed):
        print(f"\r  ⏳ testing… {elapsed:.0f}s elapsed", end="", flush=True)
    try:
        result = st.run_test(on_progress=_live)
        print("\r" + " " * 48 + "\r", end="", flush=True)
        rid = st.save_result(result)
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
        _p(lines)
        if result.get("render_warning"):
            print(f"  {result['render_warning']}")
        _copy_prompt(link)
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
        lines.append(ui.kv("🔽", "Download", _metric(row["download_mbps"], " Mbps"), width, 16, ui.C))
        lines.append(ui.kv("🔼", "Upload", _metric(row["upload_mbps"], " Mbps"), width, 16, ui.C))
        lines.append(ui.kv("📡", "Ping", _metric(row["ping_ms"], " ms"), width, 16, ui.C))
        lines.append(ui.kv("💻", "Test server", row.get("server_name") or "Not reported", width, 16, ui.V))
        link = st.result_link(row)  # normalizes old .png share URLs to the page
        if link:
            lines.append(ui.kv("🔗", "Result link", link, width, 16, ui.C))
        else:
            lines.append(ui.kv("🔗", "Result link", "No share link for this run", width, 16, ui.V))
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
