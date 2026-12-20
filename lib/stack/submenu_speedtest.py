import sys
from . import speedtest_ui as st
from . import ui
CLEAR = "\033[2J\033[H"
def _c(): sys.stdout.write(CLEAR); sys.stdout.flush()
def _p(ls):
    for l in ls: print(l)
def _w(m="Press Enter..."):
    try: input(f"  {ui.C}{m}{ui.R}")
    except (KeyboardInterrupt, EOFError): print()
def _h(w, t):
    return [ui.box_top(w), ui.row(f"{ui.H}🚀 DEIZZEN STACK  ┃ {t}{ui.R}", w), ui.box_bot(w)]
def show_main():
    _c(); w = ui.box_w()
    ls = _h(w, "⚡ SPEED TEST")
    ls.extend(ui.section("⚡ SPEED TEST ACTIONS", w))
    rows = st.history(3)
    if rows:
        for r in rows:
            ls.append(ui.row(f"  {ui.L}{r['ts'][:16]} {ui.C}↓{r['download_mbps'] or 0:.1f} ↑{r['upload_mbps'] or 0:.1f}{ui.R}", w))
    else:
        ls.append(ui.row(f"{ui.L}No tests yet{ui.R}", w))
    ls.append(ui.divider(w))
    for n, l in [("01","🚀 Run speed test now"),("02","📋 History"),("03","🔙 Back")]:
        ls.append(ui.row(f"{ui.K}{n}{ui.R} {ui.V}{l}{ui.R}", w))
    ls.append(ui.box_bot(w)); _p(ls)
def _run():
    _c(); w = ui.box_w()
    _p(_h(w, "🚀 RUNNING SPEED TEST")); print()
    print(f"  {ui.L}This takes ~30s...{ui.R}")
    try:
        r = st.run_test(); rid = st.save_result(r)
        _c(); w = ui.box_w()
        ls = [ui.box_top(w), ui.row(f"{ui.G}✅ SPEED TEST COMPLETE{ui.R}", w), ui.divider(w)]
        ls.append(ui.kv("⬇️","Download",f"{r['download_mbps']} Mbps",w,12,ui.C))
        ls.append(ui.kv("⬆️","Upload",f"{r['upload_mbps']} Mbps",w,12,ui.C))
        ls.append(ui.kv("📡","Ping",f"{r['ping_ms']} ms",w,12,ui.C))
        if r.get("result_url"):
            ls.append(ui.divider(w))
            ls.append(ui.row(f"{ui.H}🔗 Results URL:{ui.R}", w))
            ls.append(ui.row(f"{ui.C}{r['result_url']}{ui.R}", w))
        ls.append(ui.box_bot(w)); _p(ls)
    except Exception as e: print(f"  {ui.L}❌ {e}{ui.R}")
    _w()
def _hist():
    _c(); w = ui.box_w()
    rows = st.history(20)
    ls = [ui.box_top(w), ui.row(f"{ui.H}📋 HISTORY{ui.R}", w), ui.divider(w)]
    for r in rows:
        dl = f"{r['download_mbps']:.1f}" if r["download_mbps"] else "—"
        ul = f"{r['upload_mbps']:.1f}" if r["upload_mbps"] else "—"
        ls.append(ui.row(f"  {ui.L}{r['ts'][:16]} {ui.C}↓{dl} ↑{ul}{ui.R}", w))
    if not rows: ls.append(ui.row(f"{ui.L}No history{ui.R}", w))
    ls.append(ui.box_bot(w)); _p(ls); _w()
def interactive_speedtest():
    while True:
        show_main()
        try: c = input(f"\n  {ui.C}Select (03=back): {ui.R}").strip().lower()
        except (KeyboardInterrupt, EOFError): print(); break
        if not c: continue
        if c in ("3","03","b","back","q"): break
        if c in ("1","01"): _run()
        elif c in ("2","02"): _hist()
        else: print(f"  {ui.L}Unknown{ui.R}"); _w()
