"""Deizzen Stack system data collectors."""
import os, re, socket, subprocess, json
from pathlib import Path

def _run(cmd, default=""):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
        return (r.stdout or r.stderr or "").strip() or default
    except Exception:
        return default

def os_release():
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    except Exception:
        pass
    return "Linux"

def kernel():
    return os.uname().release

def cpu_info():
    model = "unknown"
    cores = 0
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name") and model == "unknown":
                model = line.split(":", 1)[1].strip()
            if line.startswith("processor"):
                cores += 1
    except Exception:
        pass
    return f"{model[:40]} ({cores} Cores)", cores

def memory():
    try:
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                mem[parts[0].strip()] = int(parts[1].strip().split()[0])
        total_kb = mem.get("MemTotal", 0)
        avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
        used_kb = total_kb - avail_kb
        total_gb = round(total_kb / 1024 / 1024, 1)
        used_gb = round(used_kb / 1024 / 1024, 1)
        pct = round(used_kb / total_kb * 100) if total_kb else 0
        return pct, used_gb, total_gb
    except Exception:
        return 0, 0.0, 0.0

def disk():
    try:
        st = os.statvfs("/")
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        used = total - free
        return (
            round(used / total * 100) if total else 0,
            round(used / 1024**3, 1),
            round(total / 1024**3, 1),
        )
    except Exception:
        return 0, 0.0, 0.0

def uptime():
    try:
        secs = float(Path("/proc/uptime").read_text().split()[0])
        load = Path("/proc/loadavg").read_text().split()[0]
        days = int(secs // 86400)
        hours = int((secs % 86400) // 3600)
        mins = int((secs % 3600) // 60)
        parts = []
        if days: parts.append(f"{days}d")
        if hours: parts.append(f"{hours}h")
        if mins and not days: parts.append(f"{mins}m")
        return f"{' '.join(parts) or '<1m'} (Load: {load})"
    except Exception:
        return "—"

def cpu_pct(cores):
    try:
        load = float(Path("/proc/loadavg").read_text().split()[0])
        return min(100, round(load / max(1, cores) * 100)), round(load, 1)
    except Exception:
        return 0, 0.0

def get_interface():
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            cols = line.split()
            if len(cols) >= 2 and cols[1] == "00000000":
                return cols[0]
    except Exception:
        pass
    return "—"

def public_ipv4():
    out = _run(["curl", "-s", "--max-time", "2", "https://ifconfig.me"])
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", out):
        return out
    out = _run(["hostname", "-I"])
    if out:
        return out.split()[0]
    return "—"

def public_ipv6():
    try:
        s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
        s.settimeout(1)
        s.connect(("2001:4860:4860::8888", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip or "Not configured"
    except Exception:
        return "Not configured"

def _proto_inbounds():
    try:
        cfg = json.loads(Path("/usr/local/etc/xray/config.json").read_text())
    except Exception:
        return {}
    out = {}
    for inb in cfg.get("inbounds", []):
        p = inb.get("protocol")
        if p in ("vless", "vmess", "trojan"):
            out[p] = {
                "port": inb.get("port", "—"),
                "accounts": len(inb.get("settings", {}).get("clients", [])),
            }
    return out

def _established_count(local_port):
    """Count established TCP sockets with this local port."""
    output = _run(["ss", "-Htn", "state", "established"])
    count = 0
    for line in output.splitlines():
        fields = line.split()
        # `ss -Htn state established` omits the state column: Recv-Q,
        # Send-Q, Local Address:Port, Peer Address:Port.
        if len(fields) < 4:
            continue
        # Local endpoint is the penultimate field (IPv4 or bracketed IPv6).
        if fields[-2].rsplit(":", 1)[-1] == str(local_port):
            count += 1
    return count

def protocols():
    pin = _proto_inbounds()
    ssh_on = _run(["systemctl", "is-active", "ssh"]) == "active"
    br_on = _run(["systemctl", "is-active", "deizzen-stack-bridge"]) == "active"
    out = [
        {"name": "SSH", "status": "ACTIVE" if ssh_on else "DOWN",
         "accounts": "—", "port": "22", "online": 0},
        {"name": "SSH-WS", "status": "ACTIVE" if br_on else "DOWN",
         "accounts": "—", "port": "80", "online": 0},
    ]
    for key, label in [("trojan", "Trojan"), ("vless", "VLESS"), ("vmess", "VMess")]:
        if key in pin:
            out.append({"name": label, "status": "ACTIVE",
                        "accounts": pin[key]["accounts"],
                        "port": pin[key]["port"], "online": 0})
    return out

def tz():
    try:
        return Path("/etc/timezone").read_text().strip()
    except Exception:
        return "UTC"

def domain():
    try:
        from .state import load
        return load().get("DOMAIN", "—")
    except Exception:
        return "—"

def database_status():
    """Return OK only when an existing Deizzen SQLite DB passes quick_check."""
    try:
        from .db import _default_db_path
        db_path = Path(_default_db_path())
        if not db_path.is_file():
            return "MISSING"
        import sqlite3
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1)
        try:
            result = conn.execute("PRAGMA quick_check").fetchone()
            return "OK" if result and result[0] == "ok" else "ERROR"
        finally:
            conn.close()
    except Exception:
        return "ERROR"

def collect():
    model, cores = cpu_info()
    ram_pct, ram_used, ram_total = memory()
    disk_pct, disk_used, disk_total = disk()
    cpu_p, load = cpu_pct(cores)
    network = {"download_today": "—", "upload_today": "—", "monthly_total": "—"}
    db = None
    try:
        from .db import DB
        from .bandwidth import usage_summary, format_bytes
        db = DB()
        usage = usage_summary(db)
        network = {key: format_bytes(usage[key]) for key in
                   ("download_today", "upload_today", "monthly_total")}
        network["network_scope"] = "Xray accounts only; SSH is not included"
    except Exception:
        network["network_scope"] = "Xray account usage not available"
    finally:
        if db is not None:
            db.close()
    return {
        "os": os_release(), "kernel": kernel(), "cpu_model": model,
        "domain": domain(), "ipv4": public_ipv4(), "ipv6": public_ipv6(),
        "uptime": uptime(), "cpu_pct": cpu_p, "cpu_used": str(load),
        "cpu_cores": cores, "ram_pct": ram_pct, "ram_used_gb": ram_used,
        "ram_total_gb": ram_total, "disk_pct": disk_pct,
        "disk_used_gb": disk_used, "disk_total_gb": disk_total,
        **network,
        "interface": get_interface(), "protocols": protocols(), "db_status": database_status(), "tz": tz(),
    }

def ssh_port():
    try:
        for line in Path("/etc/ssh/sshd_config").read_text().splitlines():
            s = line.strip()
            if s and not s.startswith("#") and s.lower().startswith("port "):
                return s.split()[1]
    except Exception:
        pass
    for line in _run(["ss", "-tlnp"]).splitlines():
        if "sshd" in line:
            m = re.search(r":(\d+)\s", line)
            if m:
                return m.group(1)
    return "22"

def bridge_port():
    try:
        from .state import load
        return load().get("SSH_WS_PORT", "80")
    except Exception:
        return "80"

def protocols():
    pin = _proto_inbounds()
    ssh_on = _run(["systemctl", "is-active", "ssh"]) == "active"
    br_on = _run(["systemctl", "is-active", "deizzen-stack-bridge"]) == "active"
    out = [
        {"name": "SSH", "status": "ACTIVE" if ssh_on else "DOWN",
         "accounts": "—", "port": ssh_port(), "online": 0},
        {"name": "SSH-WS", "status": "ACTIVE" if br_on else "DOWN",
         "accounts": "—", "port": bridge_port(), "online": 0},
    ]
    for key, label in [("trojan", "Trojan"), ("vless", "VLESS"), ("vmess", "VMess")]:
        if key in pin:
            out.append({"name": label, "status": "ACTIVE",
                        "accounts": pin[key]["accounts"],
                        "port": pin[key]["port"], "online": 0})
    return out

def relay_port():
    try:
        from .state import load
        return load().get("SSH_WS_PORT", "80")
    except Exception:
        return "80"

def protocols():
    pin = _proto_inbounds()
    ssh_on = _run(["systemctl", "is-active", "ssh"]) == "active"
    relay_on = any(
        _run(["systemctl", "is-active", u]) == "active"
        for u in ("deizzen-stack-relay", "neverbandits-ssh-http")
    )
    out = [
        {"name": "SSH", "status": "ACTIVE" if ssh_on else "DOWN",
         "accounts": "—", "port": ssh_port(), "online": 0},
        {"name": "SSH-WS", "status": "ACTIVE" if relay_on else "DOWN",
         "accounts": "—", "port": relay_port(), "online": 0},
    ]
    for key, label in [("trojan", "Trojan"), ("vless", "VLESS"), ("vmess", "VMess")]:
        if key in pin:
            out.append({"name": label, "status": "ACTIVE",
                        "accounts": pin[key]["accounts"],
                        "port": pin[key]["port"], "online": 0})
    return out

def protocols():
    pin = _proto_inbounds()
    xray_on = _run(["systemctl", "is-active", "xray"]) == "active"
    ssh_on = _run(["systemctl", "is-active", "ssh"]) == "active"
    relay_on = any(
        _run(["systemctl", "is-active", u]) == "active"
        for u in ("deizzen-ssh-http", "neverbandits-ssh-http")
    )
    out = [
        {"name": "SSH", "status": "ACTIVE" if ssh_on else "DOWN",
         "accounts": "—", "port": ssh_port(),
         "online": _established_count(ssh_port())},
        {"name": "SSH-WS", "status": "ACTIVE" if relay_on else "DOWN",
         "accounts": "—", "port": relay_port(),
         "online": _established_count(relay_port())},
    ]
    for key, label in [("trojan", "Trojan"), ("vless", "VLESS"), ("vmess", "VMess")]:
        if key in pin:
            out.append({"name": label, "status": "ACTIVE" if xray_on else "DOWN",
                        "accounts": pin[key]["accounts"],
                        "port": pin[key]["port"],
                        "online": _established_count(pin[key]["port"])})
    return out
