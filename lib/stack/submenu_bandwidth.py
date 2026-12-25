"""Interactive submenu for bandwidth management (item 07)."""
import sys
from .db import DB
from . import bandwidth, ui

CLEAR = "\033[2J\033[H"

def _clear():
    sys.stdout.write(CLEAR); sys.stdout.flush()

def _print(lines):
    for l in lines: print(l)

def _wait(msg="Press Enter to return..."):
    try: input(f"  {ui.C}{msg}{ui.R}")
    except (KeyboardInterrupt, EOFError): print()

def _header(w, title):
    return [ui.box_top(w),
            ui.row(f"{ui.H}🚀 DEIZZEN STACK  ┃ {title}{ui.R}", w),
            ui.box_bot(w)]

def show_main():
    _clear()
    w = ui.box_w()
    lines = _header(w, "📊 BANDWIDTH MANAGEMENT")
    lines.extend(ui.section("📊 BANDWIDTH ACTIONS", w))
    db = DB()
    try:
        total_used = db.conn.execute(
            "SELECT COALESCE(SUM(used_bytes),0) FROM accounts").fetchone()[0]
        n_active = db.conn.execute(
            "SELECT COUNT(*) FROM accounts WHERE status='active'").fetchone()[0]
        usage = bandwidth.usage_summary(db)
    except Exception:
        total_used, n_active = 0, 0
        usage = {"download_today": 0, "upload_today": 0, "monthly_total": 0}
    finally:
        db.close()
    lines.append(ui.row(
        f"{ui.L}Total used {ui.C}{bandwidth.format_bytes(total_used)}"
        f"{ui.L}   Active {ui.C}{n_active}{ui.R}", w))
    lines.append(ui.row(
        f"{ui.L}Today ↓{ui.C}{bandwidth.format_bytes(usage['download_today'])} "
        f"{ui.L}↑{ui.C}{bandwidth.format_bytes(usage['upload_today'])} "
        f"{ui.L}   Month-to-date {ui.C}{bandwidth.format_bytes(usage['monthly_total'])}{ui.R}", w))
    lines.append(ui.row(f"{ui.L}Tracked VPN accounts; SSH sampled per minute (best effort).{ui.R}", w))
    lines.append(ui.divider(w))
    for num, label in [
        ("01", "📊 Top consumers"),
        ("02", "🔍 Account usage detail"),
        ("03", "🔄 Collect now (xray stats)"),
        ("04", "♻️ Reset usage"),
        ("05", "⚖️ Set quota"),
        ("06", "⏰ Check quotas (suspend over-limit)"),
        ("07", "🔙 Back to dashboard"),
    ]:
        lines.append(ui.row(f"{ui.K}{num}{ui.R} {ui.V}{label}{ui.R}", w))
    lines.append(ui.box_bot(w))
    _print(lines)

def _top():
    _clear(); w = ui.box_w()
    db = DB()
    try:
        rows = bandwidth.top_consumers(db, limit=15)
    finally:
        db.close()
    lines = [ui.box_top(w), ui.row(f"{ui.H}📊 TOP CONSUMERS{ui.R}", w), ui.divider(w)]
    if not rows:
        lines.append(ui.row(f"{ui.L}No usage recorded yet.{ui.R}", w))
    else:
        for r in rows:
            used = bandwidth.format_bytes(r["used_bytes"])
            quota = "∞" if r["quota_bytes"] == 0 else bandwidth.format_bytes(r["quota_bytes"])
            dot = "🟢" if r["status"] == "active" else "🔴"
            lines.append(ui.row(
                f"  {dot} {ui.V}{r['username']:<14}{ui.R} "
                f"{ui.L}{r['protocol']:<7}{ui.R} "
                f"{ui.C}{used:>10}{ui.R} / {ui.L}{quota:<10}{ui.R}", w))
    lines.append(ui.box_bot(w))
    _print(lines); _wait()

def _detail():
    _clear(); w = ui.box_w()
    _print(_header(w, "🔍 ACCOUNT USAGE DETAIL")); print()
    try:
        proto = input(f"  {ui.C}Protocol (ssh/vless/vmess/trojan): {ui.R}").strip().lower()
        user = input(f"  {ui.C}Username: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if not proto or not user: return
    db = DB()
    try:
        info = bandwidth.account_usage(db, proto, user)
        if not info:
            print(f"  {ui.L}❌ account not found{ui.R}")
        else:
            _clear()
            lines = [ui.box_top(w),
                     ui.row(f"{ui.H}🔍 {proto}/{user}{ui.R}", w), ui.divider(w)]
            lines.append(ui.kv("•", "used", bandwidth.format_bytes(info["used_bytes"]), w, 14, ui.C))
            lines.append(ui.kv("•", "quota", "Unlimited" if info["quota_bytes"] == 0
                               else bandwidth.format_bytes(info["quota_bytes"]), w, 14, ui.C))
            lines.append(ui.kv("•", "lifetime ↑", bandwidth.format_bytes(info["lifetime_uplink"]), w, 14, ui.C))
            lines.append(ui.kv("•", "lifetime ↓", bandwidth.format_bytes(info["lifetime_downlink"]), w, 14, ui.C))
            lines.append(ui.kv("•", "last 24h ↑", bandwidth.format_bytes(info["last_24h_uplink"]), w, 14, ui.C))
            lines.append(ui.kv("•", "last 24h ↓", bandwidth.format_bytes(info["last_24h_downlink"]), w, 14, ui.C))
            lines.append(ui.kv("•", "this month ↑", bandwidth.format_bytes(info["month_uplink"]), w, 14, ui.C))
            lines.append(ui.kv("•", "this month ↓", bandwidth.format_bytes(info["month_downlink"]), w, 14, ui.C))
            if info.get("best_effort"):
                lines.append(ui.row(f"{ui.L}note: SSH sampled per minute; short sessions may be missed{ui.R}", w))
            lines.append(ui.box_bot(w))
            _print(lines)
    finally:
        db.close()
    _wait()

def _collect():
    _clear(); w = ui.box_w()
    db = DB()
    try:
        r = bandwidth.collect_and_update(db)
    finally:
        db.close()
    lines = [ui.box_top(w),
             ui.row(f"{ui.H}🔄 COLLECT FROM XRAY{ui.R}", w), ui.divider(w)]
    if "error" in r:
        lines.append(ui.row(f"{ui.L}❌ {r['error']}{ui.R}", w))
    elif not r["updated"]:
        lines.append(ui.row(f"{ui.L}No traffic to collect.{ui.R}", w))
    else:
        lines.append(ui.row(f"{ui.G}✅ collected {len(r['updated'])} account(s){ui.R}", w))
        for u in r["updated"][:15]:
            lines.append(ui.row(
                f"  {ui.L}{u['protocol']}/{u['username']}: "
                f"↑{bandwidth.format_bytes(u['uplink'])} "
                f"↓{bandwidth.format_bytes(u['downlink'])}{ui.R}", w))
        lines.append(ui.divider(w))
        lines.append(ui.row(
            f"{ui.L}Total ↑{bandwidth.format_bytes(r['total_uplink'])} "
            f"↓{bandwidth.format_bytes(r['total_downlink'])}{ui.R}", w))
    if r.get("unmatched"):
        lines.append(ui.row(f"{ui.L}⚠ {len(r['unmatched'])} unmatched email(s){ui.R}", w))
    lines.append(ui.box_bot(w))
    _print(lines); _wait()

def _reset():
    _clear(); w = ui.box_w()
    _print(_header(w, "♻️ RESET USAGE")); print()
    try:
        proto = input(f"  {ui.C}Protocol: {ui.R}").strip().lower()
        user = input(f"  {ui.C}Username: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if not proto or not user: return
    db = DB()
    try:
        bandwidth.reset_usage(db, proto, user)
        print(f"  {ui.G}✅ reset usage for {proto}/{user}{ui.R}")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _set_quota():
    _clear(); w = ui.box_w()
    _print(_header(w, "⚖️ SET QUOTA")); print()
    try:
        proto = input(f"  {ui.C}Protocol: {ui.R}").strip().lower()
        user = input(f"  {ui.C}Username: {ui.R}").strip()
        quota = input(f"  {ui.C}Quota (e.g. 10G, 500M, 0=unlimited): {ui.R}").strip()
    except (KeyboardInterrupt, EOFError):
        print(); return
    if not proto or not user or not quota: return
    db = DB()
    try:
        qbytes = bandwidth.parse_size(quota)
        r = bandwidth.set_quota(db, proto, user, qbytes)
        print(f"  {ui.G}✅ quota for {proto}/{user} = "
              f"{'Unlimited' if r['quota_bytes'] == 0 else bandwidth.format_bytes(r['quota_bytes'])}{ui.R}")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    finally:
        db.close()
    _wait()

def _quota_check():
    _clear(); w = ui.box_w()
    db = DB()
    try:
        results = bandwidth.check_quotas(db)
    finally:
        db.close()
    lines = [ui.box_top(w),
             ui.row(f"{ui.H}⏰ QUOTA CHECK{ui.R}", w), ui.divider(w)]
    if not results:
        lines.append(ui.row(f"{ui.G}✓ no accounts over quota{ui.R}", w))
    else:
        for r in results:
            mark = "✅ SUSPENDED" if r["ok"] else "❌ FAIL"
            lines.append(ui.row(
                f"  {ui.C}{mark} {r['protocol']}/{r['username']}: "
                f"used={bandwidth.format_bytes(r['used'])} "
                f"quota={bandwidth.format_bytes(r['quota'])}{ui.R}", w))
    lines.append(ui.box_bot(w))
    _print(lines); _wait()

def interactive_bandwidth():
    while True:
        show_main()
        try:
            choice = input(f"\n  {ui.C}Select option (07 = back): {ui.R}").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print(); break
        if not choice: continue
        if choice in ("7", "07", "b", "back", "q"): break
        if choice in ("1", "01"): _top()
        elif choice in ("2", "02"): _detail()
        elif choice in ("3", "03"): _collect()
        elif choice in ("4", "04"): _reset()
        elif choice in ("5", "05"): _set_quota()
        elif choice in ("6", "06"): _quota_check()
        else:
            print(f"  {ui.L}Unknown option{ui.R}"); _wait()
