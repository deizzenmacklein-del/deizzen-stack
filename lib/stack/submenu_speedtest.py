"""Interactive speedtest submenu."""
import sys
from . import speedtest_ui as st
from . import ui

CLEAR = "\033[2J\033[H"


def _c(): sys.stdout.write(CLEAR); sys.stdout.flush()
def _p(lines):
    for line in lines: print(line)
def _w(message="Press Enter..."):
    try: input(f"  {ui.C}{message}{ui.R}")
    except (KeyboardInterrupt, EOFError): print()
def _h(width, title):
    return [ui.box_top(width), ui.row(f"{ui.H}🚀 DEIZZEN STACK  ┃ {title}{ui.R}", width), ui.box_bot(width)]


def _copy_prompt(url):
    if not url: return
    try: answer=input("Press C + Enter to copy results URL (OSC52), Enter to skip").strip()
    except (KeyboardInterrupt, EOFError): return
    if answer.lower()=="c":
        try:
            from .clipboard import copy_text
            copy_text(url)
            print("Copied to clipboard (if terminal supports OSC52). Fallback: cat /tmp/deizzen-last-copy.txt")
        except Exception: print(url)


def show_main():
    _c(); width=ui.box_w(); lines=_h(width,"⚡ SPEED TEST")
    lines.extend(ui.section("⚡ SPEED TEST ACTIONS",width))
    try: rows=st.history(3)
    except Exception: rows=[]
    if rows:
        for row in rows:
            lines.append(ui.row(f"  {ui.L}{row['ts'][:16]} {ui.C}↓{row['download_mbps'] or 0:.1f} ↑{row['upload_mbps'] or 0:.1f}{ui.R}",width))
    else: lines.append(ui.row(f"{ui.L}No tests yet{ui.R}",width))
    lines.append(ui.divider(width))
    for number,label in [("01","🚀 Run speed test now"),("02","📋 History"),("03","🔙 Back")]:
        lines.append(ui.row(f"{ui.K}{number}{ui.R} {ui.V}{label}{ui.R}",width))
    lines.append(ui.box_bot(width)); _p(lines)


def _run():
    _c(); width=ui.box_w(); _p(_h(width,"🚀 RUNNING SPEED TEST")); print(f"  {ui.L}This can take up to 180 seconds...{ui.R}")
    try:
        result=st.run_test(); rid=st.save_result(result)
        _c(); width=ui.box_w()
        lines=[ui.box_top(width),ui.row(f"{ui.G}✅ SPEED TEST COMPLETE{ui.R}",width),ui.divider(width),
               ui.kv("⬇️","Download Mbps",f"{result['download_mbps']:.2f}",width,16,ui.C),
               ui.kv("⬆️","Upload Mbps",f"{result['upload_mbps']:.2f}",width,16,ui.C),
               ui.kv("📡","Ping ms",f"{result['ping_ms']:.2f}",width,16,ui.C),
               ui.kv("🔗","Results URL",result.get("result_url") or "—",width,16,ui.V),
               ui.divider(width),ui.row(f"Saved result id={rid}",width),ui.box_bot(width)]
        _p(lines); _copy_prompt(result.get("result_url"))
    except Exception as exc:
        print(f"  {ui.L}❌ {exc}{ui.R}")
    _w()


def _hist():
    _c(); width=ui.box_w(); rows=st.history(20)
    lines=[ui.box_top(width),ui.row(f"{ui.H}📋 SPEEDTEST HISTORY{ui.R}",width),ui.divider(width)]
    for row in rows:
        dl=f"{row['download_mbps']:.1f}" if row["download_mbps"] is not None else "—"
        ul=f"{row['upload_mbps']:.1f}" if row["upload_mbps"] is not None else "—"
        ping=f"{row['ping_ms']:.1f}" if row["ping_ms"] is not None else "—"
        lines.append(ui.kv("🕒","Time",row["ts"],width,16,ui.V))
        lines.append(ui.kv("⬇️","Download Mbps",dl,width,16,ui.C))
        lines.append(ui.kv("⬆️","Upload Mbps",ul,width,16,ui.C))
        lines.append(ui.kv("📡","Ping ms",ping,width,16,ui.C))
        lines.append(ui.kv("🔗","Results URL",row.get("result_url") or "—",width,16,ui.V))
        lines.append(ui.divider(width))
    if not rows: lines.append(ui.row(f"{ui.L}No history{ui.R}",width))
    lines.append(ui.box_bot(width)); _p(lines)
    if rows: _copy_prompt(next((r.get("result_url") for r in rows if r.get("result_url")),None))
    _w()


def interactive_speedtest():
    while True:
        show_main()
        try: choice=input(f"\n  {ui.C}Select (03=back): {ui.R}").strip().lower()
        except (KeyboardInterrupt,EOFError): print(); break
        if not choice: continue
        if choice in ("3","03","b","back","q"): break
        if choice in ("1","01"): _run()
        elif choice in ("2","02"): _hist()
        else: print(f"  {ui.L}Unknown{ui.R}"); _w()
