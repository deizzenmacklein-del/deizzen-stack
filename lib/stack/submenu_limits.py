import sys
from .db import DB
from . import limits as lm
from . import ui
CLEAR = "\033[2J\033[H"
def _c(): sys.stdout.write(CLEAR); sys.stdout.flush()
def _p(ls):
    for l in ls: print(l)
def _w(m="Press Enter to return..."):
    try: input(f"  {ui.C}{m}{ui.R}")
    except (KeyboardInterrupt, EOFError): print()
def _h(w, t):
    return [ui.box_top(w), ui.row(f"{ui.H}🚀 DEIZZEN STACK  ┃ {t}{ui.R}", w), ui.box_bot(w)]
def show_main():
    _c(); w = ui.box_w()
    ls = _h(w, "🚦 BANDWIDTH LIMITS")
    ls.extend(ui.section("🚦 LIMIT ACTIONS", w))
    ls.append(ui.row(f"{ui.L}⚠ SSH only — Xray doesn't support per-user throttle{ui.R}", w))
    ls.append(ui.divider(w))
    for n, l in [("01","🚦 Set limit"),("02","❌ Clear limit"),("03","📋 List limits"),("04","🔄 Apply all"),("05","🔧 Status"),("06","⬅️ Back to dashboard")]:
        ls.append(ui.row(f"{ui.K}{n}{ui.R} {ui.V}{l}{ui.R}", w))
    ls.append(ui.box_bot(w)); _p(ls)
def _set():
    _c(); w = ui.box_w()
    _p(_h(w, "🚦 SET LIMIT")); print()
    try:
        u = input(f"  {ui.C}Username: {ui.R}").strip()
        if not u: return
        k = input(f"  {ui.C}Rate kbps (e.g. 10240 = 10 Mbps): {ui.R}").strip()
        kbps = int(k)
    except (ValueError, KeyboardInterrupt, EOFError): print(f"  {ui.L}invalid{ui.R}"); _w(); return
    db = DB()
    try:
        rows = db.conn.execute("SELECT protocol FROM accounts WHERE username=? AND status != 'deleted'", (u,)).fetchall()
        if not rows: print(f"  {ui.L}no accounts{ui.R}"); _w(); return
        db.conn.execute("UPDATE accounts SET rate_limit_kbps=? WHERE username=? AND status != 'deleted'", (kbps, u)); db.conn.commit()
        print(f"  {ui.G}✅ DB updated{ui.R}")
        if any(r["protocol"] == "ssh" for r in rows):
            try:
                res = lm.apply_ssh_limit(u, kbps)
                print(f"  {ui.G}✅ tc applied on {res['iface']}{ui.R}")
            except Exception as e: print(f"  {ui.L}⚠ tc failed: {e}{ui.R}")
    finally: db.close()
    _w()
def _clear():
    _c(); w = ui.box_w()
    _p(_h(w, "❌ CLEAR LIMIT")); print()
    try: u = input(f"  {ui.C}Username: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError): print(); return
    if not u: return
    db = DB()
    try:
        db.conn.execute("UPDATE accounts SET rate_limit_kbps=0 WHERE username=?", (u,)); db.conn.commit()
        print(f"  {ui.G}✅ cleared{ui.R}")
        try: lm.clear_ssh_limit(u)
        except Exception: pass
    finally: db.close()
    _w()
def _list():
    _c(); w = ui.box_w()
    ls = [ui.box_top(w), ui.row(f"{ui.H}📋 LIMITS{ui.R}", w), ui.divider(w)]
    db = DB()
    try:
        rows = db.conn.execute("SELECT username, protocol, rate_limit_kbps FROM accounts WHERE rate_limit_kbps > 0 AND status != 'deleted' ORDER BY username").fetchall()
        for r in rows:
            mbps = r["rate_limit_kbps"] / 1024
            ls.append(ui.row(f"  {ui.V}{r['username']:<20}{ui.R} {ui.C}{r['protocol']:<8} {r['rate_limit_kbps']}k ({mbps:.1f}Mbps){ui.R}", w))
        if not rows: ls.append(ui.row(f"{ui.L}none set{ui.R}", w))
    finally: db.close()
    ls.append(ui.box_bot(w)); _p(ls); _w()
def _apply():
    db = DB()
    try:
        rows = db.conn.execute("SELECT username, rate_limit_kbps FROM accounts WHERE rate_limit_kbps > 0 AND protocol='ssh' AND status != 'deleted'").fetchall()
        for r in rows:
            try:
                lm.apply_ssh_limit(r["username"], r["rate_limit_kbps"])
                print(f"  {ui.G}✅ {r['username']}{ui.R}")
            except Exception as e: print(f"  {ui.L}❌ {r['username']}: {e}{ui.R}")
    finally: db.close()
    _w()
def _status():
    _c(); w = ui.box_w()
    st = lm.status()
    ls = [ui.box_top(w), ui.row(f"{ui.H}🔧 LIMIT STATUS{ui.R}", w), ui.divider(w)]
    for k, v in st.items(): ls.append(ui.kv("•", k, str(v), w, 20, ui.V))
    ls.append(ui.box_bot(w)); _p(ls); _w()
def interactive_limits():
    while True:
        show_main()
        try: c = input(f"\n  {ui.C}Select option (06 = back): {ui.R}").strip().lower()
        except (KeyboardInterrupt, EOFError): print(); break
        if not c: continue
        if c in ("6","06","b","back","q"): break
        if c in ("1","01"): _set()
        elif c in ("2","02"): _clear()
        elif c in ("3","03"): _list()
        elif c in ("4","04"): _apply()
        elif c in ("5","05"): _status()
        else: print(f"  {ui.L}Unknown option.{ui.R}"); _w()
