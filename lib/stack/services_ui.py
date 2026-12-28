"""Service control — start/stop/restart, pause-all, resume-all."""
import subprocess
from datetime import datetime, timezone

# Services managed by Deizzen Stack. SSH is NOT in the list — stopping it
# would lock the admin out of the VPS.
MANAGED = [
    ("xray", "Xray protocol engine"),
    ("nginx", "TLS reverse proxy"),
    ("deizzen-ssh-http", "SSH-over-HTTP relay (port 80)"),
    ("deizzen-stack-expiry.timer", "Expiry timer (15 min)"),
    ("deizzen-stack-usage.service", "Usage collector (Xray + SSH, every 5 s)"),
    ("deizzen-users-sync.timer", "Bot users backup (every 2 min)"),
]

FORBIDDEN_STOP = {"ssh", "sshd", "ssh.service"}

def _run(cmd, timeout=8):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)

def _is_active(unit):
    rc, out, _ = _run(["systemctl", "is-active", unit])
    return out.strip() == "active"

def _is_enabled(unit):
    rc, out, _ = _run(["systemctl", "is-enabled", unit])
    return out.strip() in ("enabled", "static")

def list_services():
    rows = []
    for unit, desc in MANAGED:
        rows.append({
            "unit": unit, "desc": desc,
            "active": _is_active(unit),
            "enabled": _is_enabled(unit),
        })
    return rows

def control(unit, action):
    if action in ("stop", "restart") and unit in FORBIDDEN_STOP:
        raise ValueError(f"refusing to {action} {unit} (would lock out SSH access)")
    if action not in ("start", "stop", "restart", "reload"):
        raise ValueError(f"unknown action: {action}")
    rc, out, err = _run(["systemctl", action, unit])
    return {"unit": unit, "action": action, "ok": rc == 0, "detail": err or out}

def pause_all():
    """Stop deizzen-managed services (does NOT touch ssh)."""
    results = []
    for unit, _ in MANAGED:
        if unit.endswith(".timer"):
            r = control(unit, "stop")
        else:
            r = control(unit, "stop")
        results.append(r)
    return {"paused": True, "results": results}

def resume_all():
    """Start deizzen-managed services back."""
    results = []
    for unit, _ in MANAGED:
        r = control(unit, "start")
        results.append(r)
    return {"resumed": True, "results": results}

def summary():
    rows = list_services()
    active = sum(1 for r in rows if r["active"])
    return {"total": len(rows), "active": active, "rows": rows}
