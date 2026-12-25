import re, shutil, unicodedata

B = "\033[1;38;2;0;136;255m"
D = "\033[38;2;29;78;216m"
H = "\033[1;38;2;56;189;248m"
L = "\033[38;2;125;211;252m"
V = "\033[38;2;224;242;254m"
C = "\033[1;38;2;34;211;238m"
G = "\033[1;38;2;45;212;191m"
K = "\033[1;38;2;96;165;250m"
T = "\033[38;2;30;58;138m"
R = "\033[0m"

def vlen(s):
    clean = re.sub(r"\033\[[0-9;]*m", "", s)
    return sum(2 if unicodedata.east_asian_width(c) in ("W","F") or ord(c) >= 0x1F300 else 1 for c in clean)

def pad_right(s, width):
    return s + " " * max(0, width - vlen(s))

def term_width():
    try:
        return shutil.get_terminal_size((80, 24)).columns
    except Exception:
        return 80

def box_w():
    c = term_width()
    return min(c - 2, 96) if c >= 90 else max(44, c - 2)

def box_top(w):
    return f"{B}┏{'━'*w}┓{R}"

def divider(w):
    return f"{B}┣{'━'*w}┫{R}"

def box_bot(w):
    return f"{B}┗{'━'*w}┛{R}"

def row(txt, w):
    return f"{B}┃{R} {pad_right(txt, w - 2)} {B}┃{R}"

def section(title, w):
    out = [box_top(w), row(f"{H}{title}{R}", w), divider(w)]
    return out

def kv(icon, k, v, w, kw=13, vc=C):
    left = f"{icon} {L}{k:<{kw}}: {vc}{v}{R}"
    return row(left, w)

def bar(pct, length=14):
    pct = max(0, min(100, float(pct)))
    filled = round(pct / 100 * length)
    return f"{C}{'█'*filled}{T}{'░'*(length-filled)}{R}"

def render_header(snap, w):
    lines = [box_top(w)]
    lh = f"{H}🚀 DEIZZEN STACK  {D}┃ {V}VPS CONSOLE{R}"
    rh = f"{G}🟢 ONLINE{R}"
    gap = " " * max(1, (w - 2) - vlen(lh) - vlen(rh) - 2)
    lines.append(row(f"{lh}{gap}{rh}", w))
    lines.append(box_bot(w))
    return lines

def render_server_info(snap, w):
    lines = section("🌐 SERVER INFORMATION", w)
    lines.append(kv("🐧", "OS", snap.get("os", "—"), w, 13, V))
    lines.append(kv("🔩", "Kernel", snap.get("kernel", "—"), w, 13, V))
    lines.append(kv("🧠", "CPU", snap.get("cpu_model", "—"), w, 13, V))
    lines.append(kv("🌍", "Domain", snap.get("domain", "—"), w, 13, C))
    lines.append(kv("📍", "Public IPv4", snap.get("ipv4", "—"), w, 13, C))
    lines.append(kv("📍", "Public IPv6", snap.get("ipv6", "Not configured"), w, 13, C))
    lines.append(kv("🕒", "Uptime", snap.get("uptime", "—"), w, 13, C))
    lines.append(box_bot(w))
    return lines

def render_system_perf(snap, w):
    lines = section("💻 SYSTEM PERFORMANCE", w)
    cpu = snap.get("cpu_pct", 0); ram = snap.get("ram_pct", 0); dsk = snap.get("disk_pct", 0)
    lines.append(row(f"🔥 {L}{'CPU':<8}: {bar(cpu)} {C}{cpu}% {L}({snap.get('cpu_used','—')}/{snap.get('cpu_cores','—')} Cores){R}", w))
    lines.append(row(f"💾 {L}{'RAM':<8}: {bar(ram)} {C}{ram}% {L}({snap.get('ram_used_gb','—')}/{snap.get('ram_total_gb','—')} GiB){R}", w))
    lines.append(row(f"💽 {L}{'STORAGE':<8}: {bar(dsk)} {C}{dsk}% {L}({snap.get('disk_used_gb','—')}/{snap.get('disk_total_gb','—')} GiB){R}", w))
    lines.append(box_bot(w))
    return lines

def render_network(snap, w):
    lines = section("🛰️ NETWORK PERFORMANCE", w)
    lines.append(kv("🌊", "Download today", snap.get("download_today", "—"), w, 20, C))
    lines.append(kv("🪁", "Upload today", snap.get("upload_today", "—"), w, 20, C))
    lines.append(kv("🗓️", "Month-to-date", snap.get("monthly_total", "—"), w, 20, C))
    lines.append(row(f"{L}Tracked VPN accounts. Periods in UTC.{R}", w))
    lines.append(kv("🔌", "Interface", snap.get("interface", "—"), w, 20, C))
    lines.append(box_bot(w))
    return lines

def render_protocols(snap, w):
    lines = section("📊 PROTOCOL & SERVICE STATUS", w)
    hdr = f"{H}{pad_right('Protocol', 8)} {pad_right('Status', 11)} {pad_right('Accounts', 14)} {pad_right('Port', 9)} {'Online':>6}{R}"
    lines.append(row(hdr, w))
    lines.append(row(f"{D}{'━'*(w-2)}{R}", w))
    for p in snap.get("protocols", []):
        name = p.get("name", "—"); st = p.get("status", "—")
        acc = str(p.get("accounts", "—")); port = str(p.get("port", "—")); on = str(p.get("online", "—"))
        col = G if st == "ACTIVE" else L
        lines.append(row(f"{V}{pad_right(name, 8)} {col}{pad_right(st, 11)} {C}{pad_right(acc, 14)} {C}{pad_right(port, 9)} {V}{on:>6}{R}", w))
    lines.append(box_bot(w))
    return lines

MAIN_MENU = [
    ("01", "🔐 SSH ACCOUNT MANAGEMENT", "ssh"),
    ("02", "🔷 TROJAN MANAGEMENT", "trojan"),
    ("03", "🚀 VLESS MANAGEMENT", "vless"),
    ("04", "💎 VMESS MANAGEMENT", "vmess"),
    ("05", "📈 ACCOUNT ENGAGEMENT SUMMARY", "summary"),
    ("06", "🌐 SERVER MANAGEMENT", "server"),
    ("07", "📊 BANDWIDTH MANAGEMENT", "bandwidth"),
    ("08", "👥 ONLINE VPN ACCOUNTS", "online"),
    ("09", "🔧 SERVER DIAGNOSTICS", "diagnostics"),
    ("10", "📦 BACKUP & RESTORE", "backup"),
    ("11", "🔒 SETTINGS", "settings"),
    ("12", "🚪 EXIT", "exit"),
]

MORE_MENU = [
    ("13", "📡 HTTP CUSTOM / SSH-WEBSOCKET", "http_custom"),
    ("14", "🔒 DOMAIN & TLS CERTIFICATES", "tls"),
    ("15", "🌐 NGINX MANAGEMENT", "nginx"),
    ("16", "⚡ XRAY MANAGEMENT", "xray"),
    ("17", "⚙️  SYSTEM SERVICES", "services"),
    ("18", "🛡️  SECURITY & ADMINISTRATION", "security"),
    ("19", "📋 ACTION DIRECTORY", "actions"),
    ("20", "🔙 BACK TO MAIN MENU", "back"),
]

def render_menu(screen, w):
    if screen == "more":
        items, title, footer = MORE_MENU, "🌟 MORE ACTIONS", None
    else:
        items, title, footer = MAIN_MENU, "🧭 MAIN MENU", True
    lines = section(title, w)
    wide = w >= 82
    if wide:
        half = (len(items) + 1) // 2
        left, right = items[:half], items[half:]
        col_w = (w - 7) // 2
        for i in range(half):
            n1, t1, _ = left[i]
            n2, t2, _ = right[i] if i < len(right) else ("", "", "")
            lines.append(row(f"{K}{n1}{R} {V}{pad_right(t1, col_w)} {D}┃ {K}{n2}{R} {V}{t2}{R}", w))
    else:
        for n, t, _ in items:
            lines.append(row(f"{K}{n}{R} {V}{t}{R}", w))
    if footer:
        lines.append(row(f"{K}[L]{R}  {C}🌟 MORE ACTIONS{R}", w))
    lines.append(box_bot(w))
    return lines

def render_dashboard(snap, screen="main", w=None):
    if w is None:
        w = box_w()
    lines = []
    lines.extend(render_header(snap, w))
    lines.extend(render_server_info(snap, w))
    lines.extend(render_system_perf(snap, w))
    lines.extend(render_network(snap, w))
    lines.extend(render_protocols(snap, w))
    lines.extend(render_menu(screen, w))
    db_status = snap.get("db_status", "UNKNOWN")
    db_color = G if db_status == "OK" else L
    lines.append(f"  {C}👑 Powered by DEIZZEN {D}┃ {L}DB: {db_color}{db_status} {D}┃ {L}TZ: {C}{snap.get('tz','—')}{R}")
    return lines

def fit(s, width):
    """Truncate string to fit visual width, with ellipsis."""
    if width <= 0:
        return ""
    if vlen(s) <= width:
        return s
    out, used = [], 0
    for c in s:
        cw = 2 if unicodedata.east_asian_width(c) in ("W","F") or ord(c) >= 0x1F300 else 1
        if used + cw > width - 1:
            break
        out.append(c)
        used += cw
    return "".join(out) + "…"

def row(txt, w):
    inner = max(0, w - 2)
    return f"{B}┃{R} {pad_right(fit(txt, inner), inner)} {B}┃{R}"

def kv(icon, k, v, w, kw=13, vc=C):
    prefix = f"{icon} {k:<{kw}}: "
    avail = max(1, (w - 2) - vlen(prefix))
    vv = fit(str(v), avail)
    return row(f"{icon} {L}{k:<{kw}}: {vc}{vv}{R}", w)

def render_header(snap, w):
    lines = [box_top(w)]
    lh = f"{H}🚀 DEIZZEN STACK  {D}┃ {V}VPS CONSOLE{R}"
    rh = f"{G}🟢 ONLINE{R}"
    inner = w - 2
    lh_avail = max(10, inner - vlen(rh) - 2)
    lh = fit(lh, lh_avail)
    gap = " " * max(1, inner - vlen(lh) - vlen(rh) - 2)
    lines.append(row(f"{lh}{gap}{rh}", w))
    lines.append(box_bot(w))
    return lines

def render_system_perf(snap, w):
    lines = section("💻 SYSTEM PERFORMANCE", w)
    bl = 14 if w >= 70 else (10 if w >= 56 else 6)
    cpu = snap.get("cpu_pct", 0); ram = snap.get("ram_pct", 0); dsk = snap.get("disk_pct", 0)
    lines.append(row(f"🔥 {L}{'CPU':<8}: {bar(cpu, bl)} {C}{cpu}% {L}({snap.get('cpu_used','—')}/{snap.get('cpu_cores','—')} Cores){R}", w))
    lines.append(row(f"💾 {L}{'RAM':<8}: {bar(ram, bl)} {C}{ram}% {L}({snap.get('ram_used_gb','—')}/{snap.get('ram_total_gb','—')} GiB){R}", w))
    lines.append(row(f"💽 {L}{'STORAGE':<8}: {bar(dsk, bl)} {C}{dsk}% {L}({snap.get('disk_used_gb','—')}/{snap.get('disk_total_gb','—')} GiB){R}", w))
    lines.append(box_bot(w))
    return lines

def render_menu(screen, w):
    if screen == "more":
        items, title, footer = MORE_MENU, "🌟 MORE ACTIONS", None
    else:
        items, title, footer = MAIN_MENU, "🧭 MAIN MENU", True
    lines = section(title, w)
    wide = w >= 82
    if wide:
        half = (len(items) + 1) // 2
        left, right = items[:half], items[half:]
        col_w = max(12, (w - 11) // 2)
        for i in range(half):
            n1, t1, _ = left[i]
            n2, t2, _ = right[i] if i < len(right) else ("", "", "")
            c1 = f"{K}{n1}{R} {V}{pad_right(fit(t1, col_w), col_w)}"
            c2 = f"{K}{n2}{R} {V}{fit(t2, col_w)}" if n2 else ""
            lines.append(row(f"{c1} {D}┃ {c2}", w))
    else:
        for n, t, _ in items:
            lines.append(row(f"{K}{n}{R} {V}{fit(t, w - 8)}{R}", w))
    if footer:
        lines.append(row(f"{K}[L]{R}  {C}🌟 MORE ACTIONS{R}", w))
    lines.append(box_bot(w))
    return lines

PROTO_ICONS = {"SSH": "🔐", "SSH-WS": "🌐", "Trojan": "🔷", "VLESS": "🚀", "VMess": "💎", "UDPGW": "🎮"}

MAIN_MENU = [
    ("01", "🔐 SSH ACCOUNT MANAGEMENT", "🔐 SSH ACCOUNTS", "ssh"),
    ("02", "🔷 TROJAN MANAGEMENT", "🔷 TROJAN", "trojan"),
    ("03", "🚀 VLESS MANAGEMENT", "🚀 VLESS", "vless"),
    ("04", "💎 VMESS MANAGEMENT", "💎 VMESS", "vmess"),
    ("05", "📈 ACCOUNT ENGAGEMENT SUMMARY", "📈 ACCOUNTS", "summary"),
    ("06", "🌐 SERVER MANAGEMENT", "🌐 SERVER", "server"),
    ("07", "📊 BANDWIDTH MANAGEMENT", "📊 BANDWIDTH", "bandwidth"),
    ("08", "👥 ONLINE VPN ACCOUNTS", "👥 ONLINE", "online"),
    ("09", "🔧 SERVER DIAGNOSTICS", "🔧 DIAGNOSTICS", "diagnostics"),
    ("10", "📦 BACKUP & RESTORE", "📦 BACKUP", "backup"),
    ("11", "🔒 SETTINGS", "🔒 SETTINGS", "settings"),
    ("12", "🚪 EXIT", "🚪 EXIT", "exit"),
]

MORE_MENU = [
    ("13", "📡 HTTP CUSTOM / SSH-WEBSOCKET", "📡 HTTP CUSTOM", "http_custom"),
    ("14", "🔒 DOMAIN & TLS CERTIFICATES", "🔒 TLS CERTS", "tls"),
    ("15", "🌐 NGINX MANAGEMENT", "🌐 NGINX", "nginx"),
    ("16", "⚡ XRAY MANAGEMENT", "⚡ XRAY", "xray"),
    ("17", "⚙️ SYSTEM SERVICES", "⚙️ SERVICES", "services"),
    ("18", "🛡️ SECURITY & ADMINISTRATION", "🛡️ SECURITY", "security"),
    ("19", "📋 ACTION DIRECTORY", "📋 ACTIONS", "actions"),
    ("20", "🔙 BACK TO MAIN MENU", "🔙 BACK", "back"),
]

def render_protocols(snap, w):
    lines = section("📊 PROTOCOL & SERVICE STATUS", w)
    inner = w - 2
    prots = snap.get("protocols", [])
    if inner >= 52:
        # Proportional columns: spread the table across the FULL box width
        # (instead of a fixed ~58-char block hugging the left edge), with a
        # clear gap between Online and Bandwidth so they never collide.
        gap = 2
        avail = inner - gap * 5
        # Shares of `avail` that always sum to exactly avail (no minimum can
        # overflow the box at narrower widths); Bandwidth takes the remainder.
        widths = [avail * 20 // 100, avail * 14 // 100, avail * 15 // 100,
                  avail * 10 // 100, avail * 13 // 100]
        widths.append(avail - sum(widths))
        def _cells(vals, color):
            parts = []
            for i, val in enumerate(vals):
                text = fit(str(val), widths[i])
                if i == 4:  # Online: right-align numbers under the header
                    text = text.rjust(widths[i])
                parts.append(f"{color}{pad_right(text, widths[i])}{R}")
            return (" " * gap).join(parts)
        lines.append(row(_cells(["Protocol", "Status", "Accounts", "Port", "Online", "Bandwidth"], H), w))
        lines.append(row(f"{D}{'━'*inner}{R}", w))
        for p in prots:
            name = p.get("name", "—"); st = p.get("status", "—")
            icon = PROTO_ICONS.get(name, "•")
            col = G if st == "ACTIVE" else L
            bw = p.get("bandwidth", "—")
            if isinstance(bw, (int, float)):
                from .bandwidth import format_bytes
                bw = format_bytes(bw)
            vals = [f"{icon} {name}", st, p.get("accounts", "—"),
                    p.get("port", "—"), p.get("online", "—"), bw]
            lines.append(row(_cells(vals, V if vals[0] else C), w))
    else:
        for p in prots:
            name = p.get("name", "—"); st = p.get("status", "—")
            icon = PROTO_ICONS.get(name, "•")
            dot = "🟢" if st == "ACTIVE" else "🔴"
            short_st = "ON" if st == "ACTIVE" else "OFF"
            bw = p.get("bandwidth", "—")
            if isinstance(bw, (int, float)):
                from .bandwidth import format_bytes
                bw = format_bytes(bw)
            lines.append(row(
                f"{V}{icon} {name:<7}{R} {dot} {C}{short_st:<3}{R} "
                f"{C}:{p.get('port', '—')} on:{p.get('online', '—')} bw:{bw}{R}", w))
    lines.append(box_bot(w))
    return lines

def _menu_cell(item, cw):
    num, full, short, _ = item
    label = full if vlen(full) <= cw - 3 else short
    plain = f"{num} {label}"
    return f"{K}{num}{R} {V}{label}{R}", vlen(plain)

def render_menu(screen, w):
    if screen == "more":
        items, title, footer = MORE_MENU, "🌟 MORE ACTIONS", False
    else:
        items, title, footer = MAIN_MENU, "🧭 MAIN MENU", True
    lines = section(title, w)
    inner = w - 2
    two_col = inner >= 64
    if two_col:
        half = (len(items) + 1) // 2
        left, right = items[:half], items[half:]
        col_w = (inner - 5) // 2
        for i in range(half):
            a = left[i]
            b = right[i] if i < len(right) else None
            ca, la = _menu_cell(a, col_w)
            pad = " " * max(1, col_w - la)
            if b:
                cb, _ = _menu_cell(b, col_w)
                lines.append(row(f"{ca}{pad} {D}┃{R} {cb}", w))
            else:
                lines.append(row(ca, w))
    else:
        for item in items:
            num, full, short, _ = item
            label = full if vlen(full) <= inner - 5 else short
            lines.append(row(f"{K}{num}{R} {V}{label}{R}", w))
    if footer:
        lines.append(row(f"{K}[L]{R}  {C}🌟 MORE ACTIONS{R}", w))
    lines.append(box_bot(w))
    return lines

def vlen(s):
    clean = re.sub(r"\033\[[0-9;]*m", "", s)
    total = 0
    for c in clean:
        o = ord(c)
        if unicodedata.combining(c) or o in (0xFE0E, 0xFE0F, 0x200D, 0x20E3):
            continue
        if o >= 0x1F300 or unicodedata.east_asian_width(c) in ("W", "F"):
            total += 2
        else:
            total += 1
    return total

def box_w():
    c = term_width()
    if c >= 100:
        return 90
    if c >= 90:
        return c - 4
    return max(40, c - 2)

def _menu_cell(item, cw):
    num, full, short, _ = item
    limit = max(4, cw - 3)
    label = full if vlen(full) <= limit else short
    if vlen(label) > limit:
        label = fit(label, limit)
    plain = f"{num} {label}"
    return f"{K}{num}{R} {V}{label}{R}", vlen(plain)

def render_menu(screen, w):
    if screen == "more":
        items, title, footer = MORE_MENU, "🌟 MORE ACTIONS", False
    else:
        items, title, footer = MAIN_MENU, "🧭 MAIN MENU", True
    lines = section(title, w)
    inner = w - 2
    two_col = inner >= 62
    if two_col:
        half = (len(items) + 1) // 2
        left, right = items[:half], items[half:]
        col_w = (inner - 5) // 2
        for i in range(half):
            a = left[i]
            b = right[i] if i < len(right) else None
            ca, la = _menu_cell(a, col_w)
            pad = " " * max(1, col_w - la)
            if b:
                cb, _ = _menu_cell(b, col_w)
                lines.append(row(f"{ca}{pad} {D}┃{R} {cb}", w))
            else:
                lines.append(row(ca, w))
    else:
        for item in items:
            num, full, short, _ = item
            label = full if vlen(full) <= inner - 5 else short
            lines.append(row(f"{K}{num}{R} {V}{fit(label, inner-5)}{R}", w))
    if footer:
        lines.append(row(f"{K}[L]{R}  {C}🌟 MORE ACTIONS{R}", w))
    lines.append(box_bot(w))
    return lines

def _char_w(c):
    o = ord(c)
    if unicodedata.combining(c) or o in (0xFE0E, 0xFE0F, 0x200D, 0x20E3):
        return 0
    if o >= 0x1F000 or 0x2600 <= o <= 0x27BF or 0x2B00 <= o <= 0x2BFF:
        return 2
    if unicodedata.east_asian_width(c) in ("W", "F"):
        return 2
    return 1

def vlen(s):
    clean = re.sub(r"\033\[[0-9;]*m", "", s)
    return sum(_char_w(c) for c in clean)

def fit(s, width):
    if width <= 0:
        return ""
    if vlen(s) <= width:
        return s
    clean = re.sub(r"\033\[[0-9;]*m", "", s)
    out, used = [], 0
    for c in clean:
        cw = _char_w(c)
        if cw == 0:
            out.append(c)
            continue
        if used + cw > width - 1:
            break
        out.append(c)
        used += cw
    return "".join(out) + "…"

def box_w():
    c = term_width()
    return max(24, min(90, c - 4))

def _char_w(c):
    o = ord(c)
    if unicodedata.combining(c) or o in (0xFE0E, 0xFE0F, 0x200D, 0x20E3):
        return 0
    if o >= 0x1F000 or 0x2600 <= o <= 0x27BF or 0x2B00 <= o <= 0x2BFF:
        return 2
    if unicodedata.east_asian_width(c) in ("W", "F"):
        return 2
    return 1

def vlen(s):
    clean = re.sub(r"\033\[[0-9;]*m", "", s)
    return sum(_char_w(c) for c in clean)

def fit(s, width):
    if width <= 0:
        return ""
    if vlen(s) <= width:
        return s
    clean = re.sub(r"\033\[[0-9;]*m", "", s)
    out, used = [], 0
    for c in clean:
        cw = _char_w(c)
        if cw == 0:
            out.append(c)
            continue
        if used + cw > width - 1:
            break
        out.append(c)
        used += cw
    return "".join(out) + "…"

def box_w():
    c = term_width()
    return max(24, min(90, c - 4))

def render_dashboard(snap, screen="main", w=None):
    if w is None:
        w = box_w()
    lines = []
    lines.extend(render_header(snap, w))
    lines.extend(render_server_info(snap, w))
    lines.extend(render_system_perf(snap, w))
    lines.extend(render_network(snap, w))
    lines.extend(render_protocols(snap, w))
    lines.extend(render_menu(screen, w))
    db_status = snap.get("db_status", "UNKNOWN")
    footer = f"  👑 Powered by DEIZZEN │ DB: {db_status} │ TZ: {snap.get('tz','—')}"
    maxw = min(term_width(), w + 2)
    lines.append(f"{C}{fit(footer, maxw)}{R}")
    return lines


def render_health(snap, w):
    from .health import score
    lines = section("❤️  SYSTEM HEALTH", w)
    try:
        passed, total, pct = score()
        col = G if pct >= 90 else (C if pct >= 70 else L)
        bl = 14 if w >= 70 else 10
        filled = round(pct / 100 * bl)
        bar_s = f"{col}{'█'*filled}{T}{'░'*(bl-filled)}{R}"
        lines.append(row(f"❤️  {L}{'Health':<10}: {bar_s} {col}{pct}% {L}({passed}/{total}){R}", w))
    except Exception as e:
        lines.append(row(f"{L}Health: {e}{R}", w))
    lines.append(box_bot(w))
    return lines

def render_dashboard(snap, screen="main", w=None):
    if w is None: w = box_w()
    lines = []
    lines.extend(render_header(snap, w))
    lines.extend(render_server_info(snap, w))
    lines.extend(render_system_perf(snap, w))
    lines.extend(render_network(snap, w))
    lines.extend(render_health(snap, w))
    lines.extend(render_protocols(snap, w))
    lines.extend(render_menu(screen, w))
    db_status = snap.get("db_status", "UNKNOWN")
    footer = f"  👑 Powered by DEIZZEN │ DB: {db_status} │ TZ: {snap.get('tz','—')}"
    maxw = min(term_width(), w + 2)
    lines.append(f"{C}{fit(footer, maxw)}{R}")
    return lines


MORE_MENU = [
    ("13", "📡 HTTP CUSTOM / SSH-WEBSOCKET", "📡 HTTP CUSTOM", "http_custom"),
    ("14", "🔒 DOMAIN & TLS CERTIFICATES", "🔒 TLS CERTS", "tls"),
    ("15", "🌐 NGINX MANAGEMENT", "🌐 NGINX", "nginx"),
    ("16", "⚡ XRAY MANAGEMENT", "⚡ XRAY", "xray"),
    ("17", "⚙️ SYSTEM SERVICES", "⚙️ SERVICES", "services"),
    ("18", "🛡️ SECURITY & ADMINISTRATION", "🛡️ SECURITY", "security"),
    ("19", "📋 ACTION DIRECTORY", "📋 ACTIONS", "actions"),
    ("20", "⚡ SPEED TEST", "⚡ SPEEDTEST", "speedtest"),
    ("21", "🚦 BANDWIDTH LIMITS", "🚦 LIMITS", "limit"),
    ("22", "🔙 BACK TO MAIN MENU", "🔙 BACK", "back"),
]
