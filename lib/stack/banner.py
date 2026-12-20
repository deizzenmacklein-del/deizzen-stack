"""Server message / banner — SSH issue.net + share-link ps prefix."""
import subprocess
from pathlib import Path

BANNER_FILE = Path("/etc/deizzen-stack/banner.txt")
SSHD_DROPIN = Path("/etc/ssh/sshd_config.d/99-deizzen-banner.conf")

def get_message():
    from .state import load
    return load().get("SERVER_MESSAGE", "").strip()

def _run(cmd, timeout=5):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)

def _ssh_writable():
    return Path("/etc/ssh/sshd_config.d").is_dir()

def _apply_ssh(msg):
    results = {"banner_file": None, "sshd_dropin": None, "reloaded": False}
    if not _ssh_writable():
        return results
    try:
        BANNER_FILE.parent.mkdir(parents=True, exist_ok=True)
        if msg:
            BANNER_FILE.write_text(msg + "\n")
        else:
            if BANNER_FILE.exists():
                BANNER_FILE.unlink()
        results["banner_file"] = str(BANNER_FILE)
        if msg:
            SSHD_DROPIN.write_text(
                f"Banner {BANNER_FILE}\n"
            )
            results["sshd_dropin"] = str(SSHD_DROPIN)
        else:
            if SSHD_DROPIN.exists():
                SSHD_DROPIN.unlink()
        rc, _, _ = _run(["systemctl", "is-active", "ssh"])
        if rc == 0:
            rc2, _, _ = _run(["systemctl", "reload", "ssh"])
            results["reloaded"] = rc2 == 0
    except Exception as e:
        results["error"] = str(e)
    return results

def set_message(msg):
    from .state import load, save
    msg = msg.strip()
    if not msg:
        raise ValueError("message cannot be empty (use clear_message)")
    if len(msg) > 200:
        raise ValueError("message too long (max 200 chars)")
    data = load()
    data["SERVER_MESSAGE"] = msg
    save(data)
    ssh = _apply_ssh(msg)
    return {"message": msg, "ssh": ssh}

def clear_message():
    from .state import load, save
    data = load()
    data.pop("SERVER_MESSAGE", None)
    save(data)
    ssh = _apply_ssh("")
    return {"cleared": True, "ssh": ssh}
