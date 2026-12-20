import pwd, shutil, subprocess
from pathlib import Path

def _run(cmd, timeout=8):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)

def _default_iface():
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            cols = line.split()
            if len(cols) >= 2 and cols[1] == "00000000":
                return cols[0]
    except Exception:
        pass
    return None

def _uid_of(username):
    try: return pwd.getpwnam(username).pw_uid
    except KeyError: return None

def _mark(uid): return uid
def _class_minor(uid):
    m = 100 + (uid % 4000)
    return 100 if m in (1, 30) else m

def _ensure_htb(iface):
    rc, out, _ = _run(["tc", "qdisc", "show", "dev", iface])
    if "htb 1:" in out: return True
    rc, _, _ = _run(["tc", "qdisc", "add", "dev", iface, "root", "handle", "1:", "htb", "default", "30"])
    if rc != 0: return False
    _run(["tc", "class", "add", "dev", iface, "parent", "1:", "classid", "1:1", "htb", "rate", "1000mbit"])
    _run(["tc", "class", "add", "dev", iface, "parent", "1:1", "classid", "1:30", "htb", "rate", "1000mbit", "ceil", "1000mbit"])
    return True

def _mark_exists(uid):
    rc, _, _ = _run(["iptables", "-t", "mangle", "-C", "OUTPUT",
                     "-m", "owner", "--uid-owner", str(uid),
                     "-j", "MARK", "--set-mark", str(_mark(uid))])
    return rc == 0

def apply_ssh_limit(username, kbps):
    if kbps <= 0: raise ValueError("kbps must be > 0")
    if not shutil.which("tc"): raise RuntimeError("tc not installed (apt install iproute2)")
    if not shutil.which("iptables"): raise RuntimeError("iptables not installed")
    uid = _uid_of(username)
    if uid is None: raise ValueError(f"SSH user '{username}' not found")
    iface = _default_iface()
    if not iface: raise RuntimeError("cannot detect default interface")
    if not _ensure_htb(iface): raise RuntimeError(f"HTB qdisc failed on {iface}")
    mark = _mark(uid)
    if not _mark_exists(uid):
        rc, out, err = _run(["iptables", "-t", "mangle", "-A", "OUTPUT",
                             "-m", "owner", "--uid-owner", str(uid),
                             "-j", "MARK", "--set-mark", str(mark)])
        if rc != 0: raise RuntimeError(f"iptables mark failed: {err or out}")
    minor = _class_minor(uid)
    _run(["tc", "class", "del", "dev", iface, "classid", f"1:{minor}"])
    rc, out, err = _run(["tc", "class", "add", "dev", iface, "parent", "1:1",
                         "classid", f"1:{minor}",
                         "htb", "rate", f"{kbps}kbit", "ceil", f"{kbps}kbit"])
    if rc != 0: raise RuntimeError(f"tc class failed: {err or out}")
    _run(["tc", "filter", "del", "dev", iface, "protocol", "ip", "parent", "1:",
          "prio", "1", "handle", str(mark), "fw"])
    rc, out, err = _run(["tc", "filter", "add", "dev", iface, "protocol", "ip",
                         "parent", "1:", "prio", "1",
                         "handle", str(mark), "fw", "flowid", f"1:{minor}"])
    if rc != 0: raise RuntimeError(f"tc filter failed: {err or out}")
    return {"username": username, "uid": uid, "iface": iface,
            "mark": mark, "class": f"1:{minor}", "kbps": kbps}

def clear_ssh_limit(username):
    uid = _uid_of(username)
    if uid is None: return {"username": username, "ok": False, "detail": "user not found"}
    iface = _default_iface(); mark = _mark(uid); minor = _class_minor(uid)
    if iface:
        _run(["tc", "filter", "del", "dev", iface, "protocol", "ip",
              "parent", "1:", "prio", "1", "handle", str(mark), "fw"])
        _run(["tc", "class", "del", "dev", iface, "classid", f"1:{minor}"])
    _run(["iptables", "-t", "mangle", "-D", "OUTPUT",
          "-m", "owner", "--uid-owner", str(uid),
          "-j", "MARK", "--set-mark", str(mark)])
    return {"username": username, "ok": True}

def status():
    iface = _default_iface()
    rc, out, _ = _run(["tc", "qdisc", "show", "dev", iface]) if iface else (1, "", "")
    return {"iface": iface, "tc_available": bool(shutil.which("tc")),
            "iptables_available": bool(shutil.which("iptables")),
            "htb_active": "htb 1:" in out}
