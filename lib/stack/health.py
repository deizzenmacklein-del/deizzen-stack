import shutil, subprocess
from pathlib import Path

def _run(cmd, timeout=3):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e: return 1, "", str(e)

def checks():
    out = []
    for unit, label in [("xray","Xray"),("nginx","Nginx"),("deizzen-ssh-http","SSH-HTTP"),
                        ("deizzen-stack-expiry.timer","Expiry timer"),
                        ("deizzen-stack-bandwidth.timer","BW timer"),
                        ("deizzen-stack-ssh-usage.timer","SSH usage"),("ssh","OpenSSH")]:
        rc, o, _ = _run(["systemctl","is-active",unit])
        out.append((label, o.strip() == "active", o.strip() or "unknown"))
    try:
        st = shutil.disk_usage("/"); pct = st.free / st.total * 100
        out.append(("Disk>10%", pct > 10, f"{pct:.0f}% free"))
    except Exception: out.append(("Disk", False, "n/a"))
    try:
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            p = line.split(":")
            if len(p) == 2: mem[p[0].strip()] = int(p[1].strip().split()[0])
        t = mem.get("MemTotal", 0); a = mem.get("MemAvailable", 0)
        u = (1 - a/t)*100 if t else 0
        out.append(("Mem<90%", u < 90, f"{u:.0f}% used"))
    except Exception: out.append(("Mem", False, "n/a"))
    try:
        from .state import load
        dom = load().get("DOMAIN","")
        if dom:
            c = Path(f"/etc/letsencrypt/live/{dom}/fullchain.pem")
            if c.exists():
                rc, _, _ = _run(["openssl","x509","-in",str(c),"-noout","-checkend","604800"])
                out.append(("Cert>7d", rc == 0, "ok" if rc == 0 else "expiring"))
            else: out.append(("Cert", False, "missing"))
        else: out.append(("Cert", True, "no domain"))
    except Exception: out.append(("Cert", False, "n/a"))
    return out

def score():
    cs = checks(); p = sum(1 for _, ok, _ in cs if ok); t = len(cs)
    return p, t, (int(p/t*100) if t else 0)
