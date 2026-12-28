"""Deizzen Stack action handlers for menu items."""
import json, re, socket, subprocess, tarfile
from datetime import datetime
from pathlib import Path
from . import ui, state, sysinfo

def _run(cmd, timeout=5):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)

def _phase2(title, w, note):
    lines = ui.section(title, w)
    lines.append(ui.row(f"{ui.L}This feature is planned for Phase 2.{ui.R}", w))
    lines.append(ui.row(f"{ui.L}{note}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

def _ssh_users():
    try:
        for line in Path("/etc/passwd").read_text().splitlines():
            parts = line.split(":")
            if len(parts) < 7: continue
            uid = int(parts[2]) if parts[2].isdigit() else 0
            shell = parts[6]
            if 1000 <= uid < 65534 and "nologin" not in shell and "false" not in shell:
                yield parts[0]
    except Exception:
        pass

def act_ssh(w):    return _phase2("🔐 SSH ACCOUNT MANAGEMENT", w, "Linux useradd + password + chage expiry")
def act_trojan(w): return _phase2("🔷 TROJAN MANAGEMENT", w, "Xray trojan inbound user CRUD")
def act_vless(w):  return _phase2("🚀 VLESS MANAGEMENT", w, "Xray vless inbound user CRUD")
def act_vmess(w):  return _phase2("💎 VMESS MANAGEMENT", w, "Xray vmess inbound user CRUD")
def act_bandwidth(w): return _phase2("📊 BANDWIDTH MANAGEMENT", w, "Xray stats collector + per-user aggregation")

def act_summary(w):
    lines = ui.section("📈 ACCOUNT ENGAGEMENT SUMMARY", w)
    try:
        cfg = json.loads(Path("/usr/local/etc/xray/config.json").read_text())
        for inb in cfg.get("inbounds", []):
            proto = inb.get("protocol")
            if proto not in ("vless", "vmess", "trojan"): continue
            clients = inb.get("settings", {}).get("clients", [])
            port = inb.get("port", "—")
            path = inb.get("streamSettings", {}).get("wsSettings", {}).get("path", "—")
            lines.append(ui.kv("📦", proto.upper(),
                f"{len(clients)} user(s)  port {port}  path {path}", w, 10, ui.C))
            for c in clients[:5]:
                lines.append(ui.row(f"     {ui.L}• {c.get('email','—')}{ui.R}", w))
            if len(clients) > 5:
                lines.append(ui.row(f"     {ui.L}… and {len(clients)-5} more{ui.R}", w))
    except Exception as e:
        lines.append(ui.row(f"{ui.L}Could not read xray config: {e}{ui.R}", w))
    users = list(_ssh_users())
    lines.append(ui.kv("🔐", "SSH accounts", f"{len(users)} user(s)", w, 10, ui.C))
    for u in users[:5]:
        lines.append(ui.row(f"     {ui.L}• {u}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

def act_server(w):
    lines = ui.section("🌐 SERVER MANAGEMENT", w)
    conf = state.load()
    lines.append(ui.kv("💻", "Hostname", socket.gethostname(), w, 12, ui.V))
    lines.append(ui.kv("🌍", "Domain", conf.get("DOMAIN", "—"), w, 12, ui.C))
    lines.append(ui.kv("🔐", "SSH port", sysinfo.ssh_port(), w, 12, ui.C))
    lines.append(ui.kv("🌐", "SSH-WS port", conf.get("SSH_WS_PORT", "80"), w, 12, ui.C))
    lines.append(ui.kv("🕒", "Timezone", sysinfo.tz(), w, 12, ui.V))
    lines.append(ui.kv("📅", "Time", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), w, 12, ui.V))
    lines.append(ui.kv("📍", "IPv4", sysinfo.public_ipv4(), w, 12, ui.C))
    lines.append(ui.kv("📍", "IPv6", sysinfo.public_ipv6(), w, 12, ui.C))
    lines.append(ui.box_bot(w))
    return lines

def act_online(w):
    lines = ui.section("👥 ONLINE VPN ACCOUNTS", w)
    db = None
    presence = None
    protocol_rows = []
    load_error = None
    try:
        from .db import DB
        from .online import snapshot
        db = DB()
        presence = snapshot(db)
        protocol_rows = sysinfo.protocols(presence=presence)
    except Exception as e:
        load_error = e
    finally:
        if db is not None:
            db.close()

    if load_error is not None:
        lines.append(ui.row(f"{ui.L}⚠️ Online status is not available right now.{ui.R}", w))
        lines.append(ui.row(f"{ui.L}Please try again in a few seconds.{ui.R}", w))
        lines.append(ui.box_bot(w))
        return lines

    inner = w - 2
    by_name = {row.get("name"): row for row in protocol_rows}
    specs = [("SSH", "🔐"), ("Trojan", "🔷"), ("VLESS", "🚀"), ("VMess", "💎")]
    ssh_ok = bool((presence.get("ssh") or {}).get("available", True))
    xray_ok = bool((presence.get("xray") or {}).get("available", True))

    def _online_count(label):
        if label == "SSH" and not ssh_ok:
            return None
        row = by_name.get(label)
        if not row:
            return None
        val = row.get("online", "—")
        if isinstance(val, bool):
            return int(val)
        if isinstance(val, int):
            return val
        try:
            return int(str(val))
        except (TypeError, ValueError):
            return None

    counts = [_online_count(label) for label, _icon in specs]
    if all(n is not None for n in counts):
        total_txt = f"{ui.G}🟢 {sum(counts)} online now{ui.R}"
    else:
        total_txt = f"{ui.L}⚪ Total online: —{ui.R}"
    head_left = f"{ui.H}📊 VPN ACCOUNTS ONLINE{ui.R}"
    if ui.vlen(head_left) + ui.vlen(total_txt) + 2 <= inner:
        gap = " " * (inner - ui.vlen(head_left) - ui.vlen(total_txt))
        lines.append(ui.row(f"{head_left}{gap}{total_txt}", w))
    else:
        lines.append(ui.row(head_left, w))
        lines.append(ui.row(total_txt, w))
    lines.append(ui.divider(w))

    for label, icon in specs:
        row = by_name.get(label)
        count = _online_count(label)
        names = (row or {}).get("online_accounts") or []
        if not row:
            lines.append(ui.row(
                f"  {ui.V}{icon} {label:<8}{ui.R} {ui.L}⚪ Not configured{ui.R}", w))
            continue
        if count is None:
            status = f"{ui.L}⚪ —{ui.R}"
        elif count > 0:
            status = f"{ui.G}🟢 {count} online{ui.R}"
        else:
            status = f"{ui.L}⚪ 0 online{ui.R}"
        names_text = ", ".join(str(n) for n in names[:4])
        if len(names) > 4:
            names_text += f" +{len(names) - 4} more"
        name_col = f" {ui.L}—{ui.R} {ui.C}{names_text}{ui.R}" if names_text else ""
        lines.append(ui.row(
            f"  {ui.V}{icon} {label:<8}{ui.R} {status}{name_col}", w))

    if not xray_ok:
        lines.append(ui.row(
            f"{ui.L}🟡 Xray online count is not available right now. Check Xray.{ui.R}", w))
    if not ssh_ok:
        lines.append(ui.row(
            f"{ui.L}🟡 SSH online count is not available right now. Check SSH.{ui.R}", w))

    stamp = datetime.now().strftime("%H:%M:%S")
    note = f"{ui.L}🔄 Live view refreshes automatically every 5 seconds.{ui.R}"
    clock = f"{ui.L}🕒 Updated {stamp}{ui.R}"
    if ui.vlen(note) + ui.vlen(clock) + 2 <= inner:
        gap = " " * (inner - ui.vlen(note) - ui.vlen(clock))
        lines.append(ui.row(f"{note}{gap}{clock}", w))
    else:
        lines.append(ui.row(note, w))
        lines.append(ui.row(clock, w))

    lines.append(ui.divider(w))
    lines.append(ui.row(f"{ui.H}🔐 ADMIN SSH SESSIONS{ui.R}", w))
    lines.append(ui.row(f"{ui.L}Server logins that are not VPN accounts.{ui.R}", w))
    admin = (presence.get("ssh") or {}).get("admin_sessions") or []
    unique, seen = [], set()
    for session in admin:
        key = (session.get("user"), session.get("tty"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(session)
    for session in unique[:6]:
        user = session.get("user", "—")
        tty = session.get("tty", "—")
        source = session.get("source", "—") or "—"
        if source == "ssh":
            source = "SSH session"
        lines.append(ui.row(
            f"  {ui.V}👤 {user}{ui.R}  {ui.L}💻 {tty}{ui.R}  {ui.C}🌐 {source}{ui.R}", w))
    if len(unique) > 6:
        lines.append(ui.row(f"{ui.L}  … and {len(unique) - 6} more admin session(s){ui.R}", w))
    if not unique:
        lines.append(ui.row(f"{ui.L}  ✅ No admin SSH sessions right now.{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

def act_diagnostics(w):
    lines = ui.section("🔧 SERVER DIAGNOSTICS", w)
    for label, unit in [("SSH","ssh"),("Nginx","nginx"),("Xray","xray"),
                        ("Bridge","deizzen-stack-bridge"),("Certbot","certbot.timer")]:
        rc, out, _ = _run(["systemctl", "is-active", unit])
        st = out.strip() or "inactive"
        dot = "🟢" if st == "active" else "🔴"
        col = ui.G if st == "active" else ui.L
        lines.append(ui.row(f"{dot} {ui.L}{label:<14}{ui.R} {col}{st}{ui.R}", w))
    conf = state.load()
    dom = conf.get("DOMAIN")
    if dom:
        rc, out, _ = _run(["getent", "hosts", dom])
        if out:
            ip = out.split()[0]
            expected = sysinfo.public_ipv4()
            dot = "🟢" if ip == expected else "🔴"
            lines.append(ui.row(f"{dot} {ui.L}DNS {dom}{ui.R} → {ui.C}{ip}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

def act_backup(w):
    lines = ui.section("📦 BACKUP & RESTORE", w)
    bdir = Path("/var/lib/deizzen-stack/backups")
    bdir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = bdir / f"backup-{ts}.tar.gz"
    sources = [p for p in [
        "/usr/local/etc/xray/config.json",
        "/etc/nginx/sites-available/deizzen-xray.conf",
        "/etc/nginx/sites-available/deizzen-stack.conf",
        "/etc/deizzen-stack",
        "/etc/letsencrypt/renewal",
    ] if Path(p).exists()]
    if not sources:
        lines.append(ui.row(f"{ui.L}No config files found.{ui.R}", w))
        lines.append(ui.box_bot(w))
        return lines
    try:
        with tarfile.open(target, "w:gz") as tf:
            for s in sources:
                tf.add(s, arcname=s.lstrip("/"))
        lines.append(ui.kv("✅", "Created", target.name, w, 10, ui.G))
        lines.append(ui.kv("📊", "Size", f"{target.stat().st_size} bytes", w, 10, ui.C))
        lines.append(ui.kv("📁", "Location", str(bdir), w, 10, ui.C))
        lines.append(ui.row(f"{ui.L}Contains: {', '.join(Path(s).name for s in sources)}{ui.R}", w))
    except Exception as e:
        lines.append(ui.row(f"{ui.L}Backup failed: {e}{ui.R}", w))
    recent = sorted(bdir.glob("backup-*.tar.gz"), reverse=True)[:5]
    if recent:
        lines.append(ui.row(f"{ui.L}Recent backups:{ui.R}", w))
        for b in recent:
            lines.append(ui.row(f"  {ui.C}{b.name}  {b.stat().st_size} bytes{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

def act_settings(w):
    lines = ui.section("🔒 SETTINGS", w)
    conf = state.load()
    if not conf:
        lines.append(ui.row(f"{ui.L}No stack.conf at /etc/deizzen-stack/stack.conf{ui.R}", w))
        lines.append(ui.row(f"{ui.L}Run the installer to create it.{ui.R}", w))
    else:
        for k, v in sorted(conf.items()):
            lines.append(ui.kv("🔧", k, v, w, 12, ui.C))
    lines.append(ui.box_bot(w))
    return lines

def act_http_custom(w):
    lines = ui.section("📡 HTTP CUSTOM / SSH-WEBSOCKET", w)
    rc, out, _ = _run(["systemctl", "is-active", "deizzen-stack-bridge"])
    st = out.strip() or "inactive"
    dot = "🟢" if st == "active" else "🔴"
    col = ui.G if st == "active" else ui.L
    lines.append(ui.row(f"{dot} {ui.L}bridge service{ui.R} : {col}{st}{ui.R}", w))
    rc, out, _ = _run(["ss", "-tlnp"])
    on80 = bool(re.search(r":80\s", out))
    lines.append(ui.row(f"{'🟢' if on80 else '🔴'} {ui.L}port 80{ui.R}     : {ui.C}{'listening' if on80 else 'not listening'}{ui.R}", w))
    lines.append(ui.row(f"{ui.H}Payload (HTTP Custom){ui.R}", w))
    lines.append(ui.row(f"{ui.C}CONNECT [host]:GET HTTP/1.1[crlf][crlf]{ui.R}", w))
    lines.append(ui.row(f"{ui.L}or WebSocket:{ui.R}", w))
    lines.append(ui.row(f"{ui.C}GET / HTTP/1.1[crlf]Host: [host][crlf]Upgrade: websocket[crlf]Connection: Upgrade[crlf][crlf]{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

def act_tls(w):
    lines = ui.section("🔒 DOMAIN & TLS CERTIFICATES", w)
    dom = state.load().get("DOMAIN")
    if not dom:
        lines.append(ui.row(f"{ui.L}No domain configured.{ui.R}", w))
    else:
        cert = Path(f"/etc/letsencrypt/live/{dom}/fullchain.pem")
        lines.append(ui.kv("🌍", "Domain", dom, w, 10, ui.C))
        if cert.exists():
            rc, out, _ = _run(["openssl", "x509", "-in", str(cert), "-noout", "-enddate", "-issuer"])
            for line in out.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    lines.append(ui.kv("📜", k, v.strip(), w, 10, ui.C))
            rc, _, _ = _run(["openssl", "x509", "-in", str(cert), "-noout", "-checkend", "0"])
            lines.append(ui.row(f"{'🟢' if rc==0 else '🔴'} {ui.L}validity{ui.R} : {ui.C}{'valid' if rc==0 else 'EXPIRED'}{ui.R}", w))
        else:
            lines.append(ui.row(f"{ui.L}No cert at {cert}{ui.R}", w))
    rc, out, _ = _run(["systemctl", "is-active", "certbot.timer"])
    lines.append(ui.row(f"{'🟢' if out.strip()=='active' else '🔴'} {ui.L}certbot timer{ui.R} : {ui.C}{out.strip() or 'inactive'}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

def act_nginx(w):
    lines = ui.section("🌐 NGINX MANAGEMENT", w)
    sd = Path("/etc/nginx/sites-enabled")
    if sd.exists():
        sites = sorted(p.name for p in sd.iterdir())
        lines.append(ui.kv("📁", "Enabled sites", f"{len(sites)}", w, 14, ui.C))
        for s in sites:
            lines.append(ui.row(f"     {ui.L}• {s}{ui.R}", w))
    rc, out, err = _run(["nginx", "-t"], timeout=5)
    msg = ((err or out).splitlines() or ["(no output)"])[-1]
    lines.append(ui.row(f"{'🟢' if rc==0 else '🔴'} {ui.L}nginx -t{ui.R} : {ui.C}{msg}{ui.R}", w))
    rc, out, _ = _run(["systemctl", "is-active", "nginx"])
    lines.append(ui.kv("🔧", "service", out.strip() or "inactive", w, 14, ui.C))
    lines.append(ui.box_bot(w))
    return lines

def act_xray(w):
    lines = ui.section("⚡ XRAY MANAGEMENT", w)
    conf = Path("/usr/local/etc/xray/config.json")
    lines.append(ui.kv("📁", "Config", str(conf), w, 10, ui.C))
    if conf.exists():
        try:
            cfg = json.loads(conf.read_text())
            inbounds = cfg.get("inbounds", [])
            lines.append(ui.kv("📊", "Inbounds", str(len(inbounds)), w, 10, ui.C))
            for inb in inbounds:
                lines.append(ui.row(f"     {ui.L}• {inb.get('protocol','—')} :{inb.get('port','—')}{ui.R}", w))
        except Exception as e:
            lines.append(ui.row(f"{ui.L}parse: {e}{ui.R}", w))
    rc, out, err = _run(["xray", "-test", "-config", str(conf)], timeout=5)
    msg = ((err or out).splitlines() or ["(no output)"])[-1]
    lines.append(ui.row(f"{'🟢' if rc==0 else '🔴'} {ui.L}xray -test{ui.R} : {ui.C}{msg}{ui.R}", w))
    rc, out, _ = _run(["systemctl", "is-active", "xray"])
    lines.append(ui.kv("🔧", "service", out.strip() or "inactive", w, 10, ui.C))
    lines.append(ui.box_bot(w))
    return lines

def act_services(w):
    lines = ui.section("🔧 SYSTEM SERVICES", w)
    for unit, label in [("ssh","OpenSSH"),("nginx","Nginx"),("xray","Xray"),
                        ("deizzen-stack-bridge","SSH-HTTP bridge"),("certbot.timer","Certbot renew")]:
        rc, out, _ = _run(["systemctl", "is-active", unit])
        st = out.strip() or "inactive"
        dot = "🟢" if st == "active" else "🔴"
        col = ui.G if st == "active" else ui.L
        lines.append(ui.row(f"{dot} {ui.L}{label:<20}{ui.R} {col}{st}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

def act_security(w):
    lines = ui.section("🔒 SECURITY & ADMINISTRATION", w)
    for path, expected in [("/usr/local/etc/xray/config.json", 0o640),
                           ("/etc/deizzen-stack/stack.conf", 0o600)]:
        p = Path(path)
        if not p.exists():
            lines.append(ui.row(f"⚪ {ui.L}{Path(path).name}{ui.R} — not present", w))
            continue
        mode = oct(p.stat().st_mode)[-3:]
        ok = int(mode, 8) <= expected
        lines.append(ui.row(f"{'🟢' if ok else '🟡'} {ui.L}{p.name:<24}{ui.R} {ui.C}{mode}{ui.R}", w))
    users = list(_ssh_users())
    lines.append(ui.kv("👥", "non-system users", str(len(users)), w, 18, ui.C))
    for u in users[:5]:
        lines.append(ui.row(f"     {ui.L}• {u}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS = {
    "ssh": act_ssh, "trojan": act_trojan, "vless": act_vless, "vmess": act_vmess,
    "summary": act_summary, "server": act_server, "bandwidth": act_bandwidth,
    "online": act_online, "diagnostics": act_diagnostics, "backup": act_backup,
    "settings": act_settings, "http_custom": act_http_custom, "tls": act_tls,
    "nginx": act_nginx, "xray": act_xray, "services": act_services, "security": act_security,
}

def act_directory(w):
    lines = ui.section("📋 ACTION DIRECTORY", w)
    for num, full, short, key in ui.MAIN_MENU + ui.MORE_MENU:
        if key in ("exit", "back"): continue
        fn = ACTIONS.get(key)
        status = "✅ live" if fn else "⏳ phase 2"
        lines.append(ui.row(f"{ui.K}{num}{ui.R} {ui.V}{short:<18}{ui.R} {ui.C}{status}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["actions"] = act_directory

def run(key, w):
    fn = ACTIONS.get(key)
    if fn is None:
        lines = ui.section("❓ Unknown action", w)
        lines.append(ui.row(f"{ui.L}key={key}{ui.R}", w))
        lines.append(ui.box_bot(w))
        return lines
    try:
        return fn(w)
    except Exception as e:
        lines = ui.section("🚨 Action error", w)
        lines.append(ui.row(f"{ui.L}{e}{ui.R}", w))
        lines.append(ui.box_bot(w))
        return lines

PHASE2_KEYS = {"ssh", "trojan", "vless", "vmess", "bandwidth"}

def act_directory(w):
    lines = ui.section("📋 ACTION DIRECTORY", w)
    for num, full, short, key in ui.MAIN_MENU + ui.MORE_MENU:
        if key in ("exit", "back"): continue
        status = "⏳ phase 2" if key in PHASE2_KEYS else "✅ live"
        lines.append(ui.row(f"{ui.K}{num}{ui.R} {ui.V}{short:<18}{ui.R} {ui.C}{status}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["actions"] = act_directory

def _ssh_users():
    locked = set()
    try:
        for line in Path("/etc/shadow").read_text().splitlines():
            parts = line.split(":")
            if len(parts) >= 2:
                user, pw = parts[0], parts[1]
                if not pw or pw.startswith("!") or pw.startswith("*"):
                    locked.add(user)
    except Exception:
        pass
    try:
        for line in Path("/etc/passwd").read_text().splitlines():
            parts = line.split(":")
            if len(parts) < 7: continue
            uid = int(parts[2]) if parts[2].isdigit() else 0
            shell = parts[6]; user = parts[0]
            if not (1000 <= uid < 65534): continue
            if "nologin" in shell or "false" in shell: continue
            if user in locked: continue
            yield user
    except Exception:
        pass

def act_http_custom(w):
    lines = ui.section("📡 HTTP CUSTOM / SSH-WEBSOCKET", w)
    conf = state.load()
    ws_port = conf.get("SSH_WS_PORT", "80")
    host = conf.get("DOMAIN") or "<host>"
    rc, out, _ = _run(["systemctl", "is-active", "deizzen-stack-bridge"])
    st = out.strip() or "inactive"
    dot = "🟢" if st == "active" else "🔴"
    col = ui.G if st == "active" else ui.L
    lines.append(ui.row(f"{dot} {ui.L}bridge service{ui.R} : {col}{st}{ui.R}", w))
    rc, out, _ = _run(["ss", "-tlnp"])
    on_ws = bool(re.search(r":%s\s" % re.escape(ws_port), out))
    lines.append(ui.row(f"{'🟢' if on_ws else '🔴'} {ui.L}port {ws_port}{ui.R}    : {ui.C}{'listening' if on_ws else 'not listening'}{ui.R}", w))
    lines.append(ui.row(f"{ui.L}Endpoint : {ui.C}{host}:{ws_port}{ui.R}", w))
    lines.append(ui.row(f"{ui.H}Example payload (target is ignored):{ui.R}", w))
    lines.append(ui.row(f"{ui.C}CONNECT [host_port] HTTP/1.1[crlf]Host: [host][crlf][crlf]{ui.R}", w))
    lines.append(ui.row(f"{ui.L}Bridge relays everything to local sshd; any CONNECT target works.{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["http_custom"] = act_http_custom

def act_http_custom(w):
    lines = ui.section("📡 HTTP CUSTOM / SSH-WEBSOCKET", w)
    conf = state.load()
    ws_port = conf.get("SSH_WS_PORT", "80")
    host = conf.get("DOMAIN") or "<your-host>"

    active_unit = None
    for unit in ("deizzen-stack-bridge",):
        rc, out, _ = _run(["systemctl", "is-active", unit])
        if out.strip() == "active":
            active_unit = unit
            break
    st = "active" if active_unit else "inactive"
    dot = "🟢" if active_unit else "🔴"
    col = ui.G if active_unit else ui.L
    label = active_unit or "deizzen-stack-bridge"
    lines.append(ui.row(f"{dot} {ui.L}bridge service{ui.R} : {col}{st}{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}unit{ui.R} : {ui.C}{label}{ui.R}", w))

    rc, out, _ = _run(["ss", "-tlnp"])
    on_ws = bool(re.search(r":%s\s" % re.escape(ws_port), out))
    lines.append(ui.row(f"{'🟢' if on_ws else '🔴'} {ui.L}port {ws_port}{ui.R}    : {ui.C}{'listening' if on_ws else 'not listening'}{ui.R}", w))
    lines.append(ui.row(f"{ui.L}endpoint{ui.R} : {ui.C}{host}:{ws_port}{ui.R}", w))

    lines.append(ui.row(f"{ui.H}Payload template (host is user-configurable){ui.R}", w))
    lines.append(ui.row(f"{ui.C}CONNECT [host]:GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"{ui.C}[crlf][Host]: [host_port][crlf][crlf]{ui.R}", w))
    lines.append(ui.row(f"{ui.L}Examples (all equivalent):{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}• CONNECT :GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}• CONNECT any.host:GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}• CONNECT [host]:GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"{ui.L}The bridge ignores the CONNECT target — it always{ui.R}", w))
    lines.append(ui.row(f"{ui.L}relays to the local sshd. Any host works.{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["http_custom"] = act_http_custom

def act_http_custom(w):
    lines = ui.section("📡 HTTP CUSTOM / SSH-WEBSOCKET", w)
    conf = state.load()
    ws_port = conf.get("SSH_WS_PORT", "80")
    host = conf.get("DOMAIN") or "<your-host>"

    active_unit = None
    for unit in ("deizzen-stack-relay",):
        rc, out, _ = _run(["systemctl", "is-active", unit])
        if out.strip() == "active":
            active_unit = unit
            break
    st = "active" if active_unit else "inactive"
    dot = "🟢" if active_unit else "🔴"
    col = ui.G if active_unit else ui.L
    label = active_unit or "deizzen-stack-relay"
    lines.append(ui.row(f"{dot} {ui.L}relay service{ui.R} : {col}{st}{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}unit{ui.R} : {ui.C}{label}{ui.R}", w))

    rc, out, _ = _run(["ss", "-tlnp"])
    on_ws = bool(re.search(r":%s\s" % re.escape(ws_port), out))
    lines.append(ui.row(f"{'🟢' if on_ws else '🔴'} {ui.L}port {ws_port}{ui.R}    : {ui.C}{'listening' if on_ws else 'not listening'}{ui.R}", w))
    lines.append(ui.row(f"{ui.L}endpoint{ui.R} : {ui.C}{host}:{ws_port}{ui.R}", w))

    lines.append(ui.row(f"{ui.H}Payload template (host is user-configurable){ui.R}", w))
    lines.append(ui.row(f"{ui.C}CONNECT [host]:GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"{ui.C}[crlf][Host]: [host_port][crlf][crlf]{ui.R}", w))
    lines.append(ui.row(f"{ui.L}Examples (all equivalent):{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}• CONNECT :GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}• CONNECT any.host:GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}• CONNECT [host]:GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"{ui.L}The relay ignores the CONNECT target — it always{ui.R}", w))
    lines.append(ui.row(f"{ui.L}forwards to the local sshd. Any host works.{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["http_custom"] = act_http_custom

def act_services(w):
    lines = ui.section("🔧 SYSTEM SERVICES", w)
    for unit, label in [("ssh","OpenSSH"),("nginx","Nginx"),("xray","Xray"),
                        ("deizzen-stack-relay","SSH-HTTP relay"),("certbot.timer","Certbot renew")]:
        rc, out, _ = _run(["systemctl", "is-active", unit])
        st = out.strip() or "inactive"
        dot = "🟢" if st == "active" else "🔴"
        col = ui.G if st == "active" else ui.L
        lines.append(ui.row(f"{dot} {ui.L}{label:<20}{ui.R} {col}{st}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["services"] = act_services

def act_diagnostics(w):
    lines = ui.section("🔧 SERVER DIAGNOSTICS", w)
    for label, unit in [("SSH","ssh"),("Nginx","nginx"),("Xray","xray"),
                        ("Relay","deizzen-stack-relay"),("Certbot","certbot.timer")]:
        rc, out, _ = _run(["systemctl", "is-active", unit])
        st = out.strip() or "inactive"
        dot = "🟢" if st == "active" else "🔴"
        col = ui.G if st == "active" else ui.L
        lines.append(ui.row(f"{dot} {ui.L}{label:<14}{ui.R} {col}{st}{ui.R}", w))
    conf = state.load()
    dom = conf.get("DOMAIN")
    if dom:
        rc, out, _ = _run(["getent", "hosts", dom])
        if out:
            ip = out.split()[0]
            expected = sysinfo.public_ipv4()
            dot = "🟢" if ip == expected else "🔴"
            lines.append(ui.row(f"{dot} {ui.L}DNS {dom}{ui.R} → {ui.C}{ip}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["diagnostics"] = act_diagnostics

def act_http_custom(w):
    lines = ui.section("📡 HTTP CUSTOM / SSH-WEBSOCKET", w)
    conf = state.load()
    ws_port = conf.get("SSH_WS_PORT", "80")
    host = conf.get("DOMAIN") or "<your-host>"

    active_unit = None
    for unit in ("deizzen-ssh-http",):
        rc, out, _ = _run(["systemctl", "is-active", unit])
        if out.strip() == "active":
            active_unit = unit
            break
    st = "active" if active_unit else "inactive"
    dot = "🟢" if active_unit else "🔴"
    col = ui.G if active_unit else ui.L
    label = active_unit or "deizzen-ssh-http"
    lines.append(ui.row(f"{dot} {ui.L}Deizzen SSH-HTTP{ui.R} : {col}{st}{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}unit{ui.R} : {ui.C}{label}{ui.R}", w))

    rc, out, _ = _run(["ss", "-tlnp"])
    on_ws = bool(re.search(r":%s\s" % re.escape(ws_port), out))
    lines.append(ui.row(f"{'🟢' if on_ws else '🔴'} {ui.L}port {ws_port}{ui.R}    : {ui.C}{'listening' if on_ws else 'not listening'}{ui.R}", w))
    lines.append(ui.row(f"{ui.L}endpoint{ui.R} : {ui.C}{host}:{ws_port}{ui.R}", w))

    lines.append(ui.row(f"{ui.H}Payload template (host is user-configurable){ui.R}", w))
    lines.append(ui.row(f"{ui.C}CONNECT [host]:GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"{ui.C}[crlf][Host]: [host_port][crlf][crlf]{ui.R}", w))
    lines.append(ui.row(f"{ui.L}Examples (all equivalent):{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}• CONNECT :GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}• CONNECT any.host:GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}• CONNECT [host]:GET HTTP/1.1{ui.R}", w))
    lines.append(ui.row(f"{ui.L}The Deizzen service ignores the CONNECT target{ui.R}", w))
    lines.append(ui.row(f"{ui.L}and always forwards to local sshd. Any host works.{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["http_custom"] = act_http_custom

def act_services(w):
    lines = ui.section("🔧 SYSTEM SERVICES", w)
    for unit, label in [("ssh","OpenSSH"),("nginx","Nginx"),("xray","Xray"),
                        ("deizzen-ssh-http","Deizzen SSH-HTTP"),("certbot.timer","Certbot renew")]:
        rc, out, _ = _run(["systemctl", "is-active", unit])
        st = out.strip() or "inactive"
        dot = "🟢" if st == "active" else "🔴"
        col = ui.G if st == "active" else ui.L
        lines.append(ui.row(f"{dot} {ui.L}{label:<20}{ui.R} {col}{st}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["services"] = act_services

def act_diagnostics(w):
    lines = ui.section("🔧 SERVER DIAGNOSTICS", w)
    for label, unit in [("SSH", "ssh"), ("Nginx", "nginx"), ("Xray", "xray"),
                        ("Deizzen SSH-HTTP", "deizzen-ssh-http"), ("Certbot", "certbot.timer")]:
        rc, out, err = _run(["systemctl", "is-active", unit])
        st = out.strip() or "inactive"
        dot = "🟢" if rc == 0 and st == "active" else "🔴"
        col = ui.G if rc == 0 and st == "active" else ui.L
        lines.append(ui.row(f"{dot} {ui.L}{label:<18}{ui.R} {col}{st}{ui.R}", w))

    conf = state.load()
    dom = conf.get("DOMAIN", "").strip()
    if dom:
        rc, out, err = _run(["getent", "ahostsv4", dom])
        addresses = sorted({row.split()[0] for row in out.splitlines() if row.split()})
        expected = sysinfo.public_ipv4()
        if not addresses:
            lines.append(ui.row(f"🔴 {ui.L}DNS {dom}{ui.R} → {ui.C}NOT RESOLVED ({err or 'no A record'}){ui.R}", w))
        else:
            matches = expected in addresses
            dot = "🟢" if matches else "🔴"
            status = ", ".join(addresses)
            note = "matches public IP" if matches else f"expected {expected}"
            lines.append(ui.row(f"{dot} {ui.L}DNS {dom}{ui.R} → {ui.C}{status} ({note}){ui.R}", w))
        try:
            from .domain_ui import _cert_info
            cert = _cert_info(dom)
            if not cert.get("exists"):
                lines.append(ui.row(f"🔴 {ui.L}TLS certificate{ui.R} → {ui.C}MISSING for {dom}{ui.R}", w))
            else:
                status = cert.get("notAfter", "expiry unknown")
                good = cert.get("valid_7d", False)
                dot = "🟢" if good else "🔴"
                lines.append(ui.row(f"{dot} {ui.L}TLS certificate{ui.R} → {ui.C}{status}{ui.R}", w))
        except Exception as e:
            lines.append(ui.row(f"🔴 {ui.L}TLS certificate{ui.R} → {ui.C}check failed: {e}{ui.R}", w))
    else:
        lines.append(ui.row(f"🔴 {ui.L}DNS / TLS{ui.R} → {ui.C}DOMAIN not configured{ui.R}", w))

    try:
        pct, used, total = sysinfo.disk()
        lines.append(ui.row(f"{ui.L}Disk{ui.R} → {ui.C}{pct}% used ({used}/{total} GiB){ui.R}", w))
    except Exception as e:
        lines.append(ui.row(f"🔴 {ui.L}Disk{ui.R} → {ui.C}unavailable: {e}{ui.R}", w))
    try:
        pct, used, total = sysinfo.memory()
        lines.append(ui.row(f"{ui.L}Memory{ui.R} → {ui.C}{pct}% used ({used}/{total} GiB){ui.R}", w))
    except Exception as e:
        lines.append(ui.row(f"🔴 {ui.L}Memory{ui.R} → {ui.C}unavailable: {e}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["diagnostics"] = act_diagnostics

PHASE2_KEYS = {"trojan", "vless", "vmess", "bandwidth"}

def act_ssh(w):
    lines = ui.section("🔐 SSH ACCOUNT MANAGEMENT", w)
    try:
        from .db import DB
        from . import ssh_accounts as ssh
        db = DB()
        accts = ssh.list_accounts(db, protocol="ssh")
        active = sum(1 for a in accts if a["status"] == "active")
        expired = sum(1 for a in accts if a["status"] == "expired")
        deleted = sum(1 for a in accts if a["status"] == "deleted")
        lines.append(ui.kv("📊", "Total accounts", str(len(accts)), w, 15, ui.C))
        lines.append(ui.kv("🟢", "Active", str(active), w, 15, ui.G))
        lines.append(ui.kv("🔴", "Expired", str(expired), w, 15, ui.L))
        lines.append(ui.kv("⚪", "Deleted", str(deleted), w, 15, ui.L))
        lines.append(ui.row("", w))
        if accts:
            lines.append(ui.row(f"{ui.L}Recent accounts:{ui.R}", w))
            for a in accts[:10]:
                dot = "🟢" if a["status"] == "active" else ("🔴" if a["status"] == "expired" else "⚪")
                exp = (a.get("expires_at") or "—")[:10]
                lines.append(ui.row(
                    f"  {dot} {ui.V}{a['username']:<20}{ui.R} {ui.C}{exp}{ui.R}", w))
            if len(accts) > 10:
                lines.append(ui.row(f"  {ui.L}… and {len(accts)-10} more{ui.R}", w))
        else:
            lines.append(ui.row(f"{ui.L}No SSH accounts yet.{ui.R}", w))
        lines.append(ui.row("", w))
        lines.append(ui.row(f"{ui.H}CLI commands:{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu ssh create <user> --days 30{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu ssh list [--status active]{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu ssh info <user>{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu ssh renew <user> --days 60{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu ssh delete <user>{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu ssh expire{ui.R}", w))
        db.close()
    except Exception as e:
        lines.append(ui.row(f"{ui.L}SSH action error: {e}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["ssh"] = act_ssh

def act_directory(w):
    lines = ui.section("📋 ACTION DIRECTORY", w)
    for num, full, short, key in ui.MAIN_MENU + ui.MORE_MENU:
        if key in ("exit", "back"):
            continue
        status = "⏳ phase 2" if key in PHASE2_KEYS else "✅ live"
        lines.append(ui.row(f"{ui.K}{num}{ui.R} {ui.V}{short:<18}{ui.R} {ui.C}{status}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["actions"] = act_directory

def _act_xray_proto(protocol, emoji, label, w):
    lines = ui.section(f"{emoji} {label} MANAGEMENT", w)
    try:
        from .db import DB
        from . import xray_accounts as xray
        db = DB()
        accts = xray.list_xray_accounts(db, protocol=protocol)
        active = sum(1 for a in accts if a["status"] == "active")
        expired = sum(1 for a in accts if a["status"] == "expired")
        deleted = sum(1 for a in accts if a["status"] == "deleted")
        lines.append(ui.kv("📊", "Total accounts", str(len(accts)), w, 15, ui.C))
        lines.append(ui.kv("🟢", "Active", str(active), w, 15, ui.G))
        lines.append(ui.kv("🔴", "Expired", str(expired), w, 15, ui.L))
        lines.append(ui.kv("⚪", "Deleted", str(deleted), w, 15, ui.L))
        lines.append(ui.row("", w))
        if accts:
            lines.append(ui.row(f"{ui.L}Recent accounts:{ui.R}", w))
            for a in accts[:10]:
                dot = ("🟢" if a["status"] == "active"
                       else ("🔴" if a["status"] == "expired" else "⚪"))
                exp = (a.get("expires_at") or "—")[:10]
                lines.append(ui.row(
                    f"  {dot} {ui.V}{a['username']:<20}{ui.R} {ui.C}{exp}{ui.R}", w))
            if len(accts) > 10:
                lines.append(ui.row(f"  {ui.L}… and {len(accts)-10} more{ui.R}", w))
        else:
            lines.append(ui.row(f"{ui.L}No {protocol} accounts yet.{ui.R}", w))
        lines.append(ui.row("", w))
        lines.append(ui.row(f"{ui.H}CLI commands:{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu {protocol} create <user> --days 30{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu {protocol} list{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu {protocol} info <user>{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu {protocol} renew <user> --days 60{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu {protocol} delete <user>{ui.R}", w))
        db.close()
    except Exception as e:
        lines.append(ui.row(f"{ui.L}{protocol} action error: {e}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

def act_vless(w):  return _act_xray_proto("vless",  "🚀", "VLESS",  w)
def act_vmess(w):  return _act_xray_proto("vmess",  "💎", "VMESS",  w)
def act_trojan(w): return _act_xray_proto("trojan", "🔷", "TROJAN", w)

ACTIONS["vless"]  = act_vless
ACTIONS["vmess"]  = act_vmess
ACTIONS["trojan"] = act_trojan

PHASE2_KEYS = {"bandwidth"}

def act_directory(w):
    lines = ui.section("📋 ACTION DIRECTORY", w)
    for num, full, short, key in ui.MAIN_MENU + ui.MORE_MENU:
        if key in ("exit", "back"):
            continue
        status = "⏳ phase 2" if key in PHASE2_KEYS else "✅ live"
        lines.append(ui.row(
            f"{ui.K}{num}{ui.R} {ui.V}{short:<18}{ui.R} {ui.C}{status}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["actions"] = act_directory


def act_backup(w):
    lines = ui.section("📦 BACKUP & RESTORE", w)
    try:
        from . import backup_manager as bm
        r = bm.create_backup(notes="quick backup via menu run backup")
        lines.append(ui.kv("✅", "Created", r["filename"], w, 12, ui.G))
        lines.append(ui.kv("📊", "Size", f"{r['size_bytes']} bytes", w, 12, ui.C))
        lines.append(ui.kv("📁", "Path", r["path"], w, 12, ui.C))
        lines.append(ui.row("", w))
        rows = bm.list_backups()
        lines.append(ui.kv("📦", "Total backups", str(len(rows)), w, 12, ui.C))
        for rr in rows[:5]:
            prefix = "🔄" if rr["filename"].startswith("pre-restore-") else "📦"
            lines.append(ui.row(f"  {prefix} {ui.V}{rr['filename']}{ui.R}", w))
    except Exception as e:
        lines.append(ui.row(f"{ui.L}Backup error: {e}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["backup"] = act_backup


def act_settings(w):
    from . import state
    lines = ui.section("🔒 SETTINGS", w)
    data = state.load()
    if not data:
        lines.append(ui.row(f"{ui.L}No stack.conf found at {state.conf_path()}{ui.R}", w))
        lines.append(ui.row(f"{ui.L}Run the installer to create it.{ui.R}", w))
    else:
        lines.append(ui.row(f"{ui.L}File: {ui.C}{state.conf_path()}{ui.R}", w))
        lines.append(ui.divider(w))
        for k in sorted(data.keys()):
            lines.append(ui.kv("•", k, str(data[k]), w, 16, ui.V))
        lines.append(ui.row("", w))
        lines.append(ui.row(f"{ui.L}CLI: {ui.C}menu config set DOMAIN <your-domain>{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["settings"] = act_settings


def act_bandwidth(w):
    lines = ui.section("📊 BANDWIDTH MANAGEMENT", w)
    try:
        from .db import DB
        from . import bandwidth
        db = DB()
        rows = bandwidth.top_consumers(db, limit=10)
        total_used = db.conn.execute(
            "SELECT COALESCE(SUM(used_bytes),0) FROM accounts").fetchone()[0]
        n_active = db.conn.execute(
            "SELECT COUNT(*) FROM accounts WHERE status='active'").fetchone()[0]
        db.close()
        lines.append(ui.kv("📊", "Total used", bandwidth.format_bytes(total_used), w, 14, ui.C))
        lines.append(ui.kv("👥", "Active accounts", str(n_active), w, 14, ui.C))
        lines.append(ui.row("", w))
        if rows:
            lines.append(ui.row(f"{ui.L}Top consumers:{ui.R}", w))
            for r in rows:
                used = bandwidth.format_bytes(r["used_bytes"])
                quota = "∞" if r["quota_bytes"] == 0 else bandwidth.format_bytes(r["quota_bytes"])
                dot = "🟢" if r["status"] == "active" else "🔴"
                lines.append(ui.row(
                    f"  {dot} {ui.V}{r['username']:<14}{ui.R} "
                    f"{ui.L}{r['protocol']:<7}{ui.R} "
                    f"{ui.C}{used:>10}{ui.R} / {ui.L}{quota:<10}{ui.R}", w))
        else:
            lines.append(ui.row(f"{ui.L}No usage recorded yet.{ui.R}", w))
        lines.append(ui.row("", w))
        lines.append(ui.row(f"{ui.H}CLI commands:{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu bandwidth collect{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu bandwidth show{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu bandwidth info vless alice{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu bandwidth set-quota vless alice 10G{ui.R}", w))
        lines.append(ui.row(f"  {ui.C}menu bandwidth quota-check{ui.R}", w))
    except Exception as e:
        lines.append(ui.row(f"{ui.L}error: {e}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["bandwidth"] = act_bandwidth

PHASE2_KEYS = set()

def act_directory(w):
    lines = ui.section("📋 ACTION DIRECTORY", w)
    for num, full, short, key in ui.MAIN_MENU + ui.MORE_MENU:
        if key in ("exit", "back"):
            continue
        status = "⏳ phase 2" if key in PHASE2_KEYS else "✅ live"
        lines.append(ui.row(
            f"{ui.K}{num}{ui.R} {ui.V}{short:<18}{ui.R} {ui.C}{status}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["actions"] = act_directory


def act_summary(w):
    lines = ui.section("📈 ACCOUNT ENGAGEMENT SUMMARY", w)
    try:
        from .db import DB
        from . import users as usr
        db = DB()
        st = usr.stats(db)
        lines.append(ui.kv("👥", "Customers", str(st["customers"]), w, 22, ui.C))
        lines.append(ui.kv("🔐", "Single-protocol", str(st["single_protocol"]), w, 22, ui.V))
        lines.append(ui.kv("🔐", "Dual-protocol", str(st["dual_protocol"]), w, 22, ui.V))
        lines.append(ui.kv("🔐", "Triple-protocol", str(st["triple_protocol"]), w, 22, ui.V))
        lines.append(ui.kv("🔐", "All four", str(st["all_four"]), w, 22, ui.G))
        lines.append(ui.divider(w))
        rows = usr.list_customers(db)
        if not rows:
            lines.append(ui.row(f"{ui.L}No customers yet.{ui.R}", w))
        else:
            lines.append(ui.row(f"{ui.H}{'USERNAME':<20} PROTOCOLS{ui.R}", w))
            for c in rows[:20]:
                prots = " ".join(f"{a['protocol'][0]}" for a in c["accounts"])
                lines.append(ui.row(
                    f"  {ui.V}{c['username']:<20}{ui.R} {ui.C}{prots:<20}{ui.R} "
                    f"{ui.L}({len(c['accounts'])}){ui.R}", w))
            if len(rows) > 20:
                lines.append(ui.row(f"  {ui.L}… and {len(rows)-20} more{ui.R}", w))
        lines.append(ui.divider(w))
        lines.append(ui.row(f"{ui.L}CLI: menu users list | info <name> | stats{ui.R}", w))
        db.close()
    except Exception as e:
        lines.append(ui.row(f"{ui.L}error: {e}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["summary"] = act_summary


def act_services(w):
    lines = ui.section("🔧 SYSTEM SERVICES", w)
    try:
        from . import services_ui as svc
        rows = svc.list_services()
        active = sum(1 for r in rows if r["active"])
        lines.append(ui.kv("📊", "Active", f"{active}/{len(rows)}", w, 14, ui.C))
        lines.append(ui.divider(w))
        for r in rows:
            dot = "🟢" if r["active"] else "🔴"
            col = ui.G if r["active"] else ui.L
            lines.append(ui.row(
                f"  {dot} {ui.V}{r['unit']:<28}{ui.R} {col}{'active' if r['active'] else 'inactive'}{ui.R}", w))
        lines.append(ui.divider(w))
        lines.append(ui.row(f"{ui.L}Interactive: press 17 from menu → full control{ui.R}", w))
    except Exception as e:
        lines.append(ui.row(f"{ui.L}error: {e}{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["services"] = act_services


def act_speedtest(w):
    lines = ui.section("⚡ SPEED TEST", w)
    lines.append(ui.row(f"{ui.L}Use: menu speedtest run{ui.R}", w))
    lines.append(ui.row(f"{ui.L}Or press 20 in the interactive menu{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

def act_limit(w):
    lines = ui.section("🚦 BANDWIDTH LIMITS", w)
    lines.append(ui.row(f"{ui.L}Use: menu limit list | set <user> <kbps> | clear{ui.R}", w))
    lines.append(ui.row(f"{ui.L}Or press 21 in the interactive menu{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["speedtest"] = act_speedtest
ACTIONS["limit"] = act_limit


def act_http_custom(w):
    lines = ui.section("📡 HTTP CUSTOM / SSH-WEBSOCKET", w)
    try:
        from .state import load
        from .payloads_ui import _load_payload_config
        cfg = load()
        ws_port = cfg.get("SSH_WS_PORT", "80")
        host = cfg.get("DOMAIN") or "<your-host>"
    except Exception:
        ws_port, host, cfg = "80", "<your-host>", {}

    active_unit = None
    for unit in ("deizzen-ssh-http",):
        rc, out, _ = _run(["systemctl", "is-active", unit])
        if out.strip() == "active":
            active_unit = unit
            break
    st = "active" if active_unit else "inactive"
    dot = "🟢" if active_unit else "🔴"
    col = ui.G if active_unit else ui.L
    label = active_unit or "deizzen-ssh-http"
    lines.append(ui.row(f"{dot} {ui.L}Deizzen SSH-HTTP{ui.R} : {col}{st}{ui.R}", w))
    lines.append(ui.row(f"  {ui.L}unit{ui.R} : {ui.C}{label}{ui.R}", w))

    rc, out, _ = _run(["ss", "-tlnp"])
    on_ws = bool(re.search(r":%s\s" % re.escape(str(ws_port)), out))
    lines.append(ui.row(f"{'🟢' if on_ws else '🔴'} {ui.L}port {ws_port}{ui.R}    : {ui.C}{'listening' if on_ws else 'not listening'}{ui.R}", w))
    lines.append(ui.row(f"{ui.L}endpoint{ui.R} : {ui.C}{host}:{ws_port}{ui.R}", w))

    lines.append(ui.divider(w))
    lines.append(ui.row(f"{ui.H}Accepted payloads{ui.R}", w))
    lines.append(ui.row(f"{ui.L}Verbs: CONNECT GET POST HEAD PUT DELETE OPTIONS PATCH TRACE{ui.R}", w))
    try:
        pc = _load_payload_config()
        if pc["extra_verbs"]:
            lines.append(ui.row(f"{ui.L}Extra: {ui.C}{', '.join(pc['extra_verbs'])}{ui.R}", w))
        if pc["allowed_hosts"]:
            lines.append(ui.row(f"{ui.L}Host allow-list: {ui.C}{', '.join(pc['allowed_hosts'])}{ui.R}", w))
        else:
            lines.append(ui.row(f"{ui.L}Host allow-list: {ui.C}any (open){ui.R}", w))
    except Exception:
        pass
    lines.append(ui.row(f"{ui.L}Sec-WebSocket-Accept: {ui.C}computed if client sends Key{ui.R}", w))

    lines.append(ui.divider(w))
    lines.append(ui.row(f"{ui.H}Examples (host is user-configurable){ui.R}", w))
    builtin = cfg.get("PAYLOAD_BUILTIN_HOST") or host
    lines.append(ui.row(f"{ui.C}CONNECT {host}:GET HTTP/1.1[crlf]Host: {builtin}[crlf][crlf]{ui.R}", w))
    lines.append(ui.row(f"{ui.C}GET / HTTP/1.1[crlf]Host: {builtin}[crlf]Upgrade: websocket[crlf]Connection: Upgrade[crlf][crlf]{ui.R}", w))
    lines.append(ui.row(f"{ui.L}Set builtin host: menu config set PAYLOAD_BUILTIN_HOST your.builtin.host{ui.R}", w))

    lines.append(ui.divider(w))
    lines.append(ui.row(f"{ui.L}CLI: menu payloads show | set-verbs | set-hosts | test{ui.R}", w))
    lines.append(ui.box_bot(w))
    return lines

ACTIONS["http_custom"] = act_http_custom
