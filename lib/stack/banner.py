"""Server message / banner — SSH issue.net + share-link ps prefix."""
import subprocess
from pathlib import Path

BANNER_FILE = Path("/etc/deizzen-stack/banner.txt")
SSHD_DROPIN = Path("/etc/ssh/sshd_config.d/99-deizzen-banner.conf")
FAST_SSHD_DROPIN = Path("/etc/ssh/sshd_config.d/98-deizzen-fast-ssh.conf")
FAST_SSHD_CONTENT = (
    "# Deizzen Stack: instant SSH banner for SSH-over-HTTP tunnel users.\n"
    "# UseDNS/GSSAPI reverse lookups make sshd wait seconds before it\n"
    "# sends SSH-2.0 — VPN apps then report a premature close / retry.\n"
    "UseDNS no\n"
    "GSSAPIAuthentication no\n"
    "# Retry storms from tunnel apps must never throttle new banners:\n"
    "# the default MaxStartups starts randomly dropping unauthenticated\n"
    "# connections at 10 concurrent, which turns a 1s hiccup into the\n"
    "# 'connection lost, then connects after a long delay' loop.\n"
    "MaxStartups 30:50:100\n"
    "LoginGraceTime 30\n"
    "# Dead connections must not linger (Phase 2 item 9): probe every\n"
    "# 30s and drop the session after 3 unanswered probes (~90s).\n"
    "ClientAliveInterval 30\n"
    "ClientAliveCountMax 3\n"
)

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

def ensure_fast_sshd():
    """Install the Deizzen fast-sshd drop-in and reload sshd (safe, idempotent).

    Returns a dict: {"dropin": path|None, "reloaded": bool, "skipped": bool}.
    Never raises — a VPS without sshd_config.d simply skips this step.
    """
    results = {"dropin": None, "reloaded": False, "skipped": True}
    if not _ssh_writable():
        return results
    try:
        FAST_SSHD_DROPIN.write_text(FAST_SSHD_CONTENT)
        results["dropin"] = str(FAST_SSHD_DROPIN)
        results["skipped"] = False
        rc, _, _ = _run(["systemctl", "is-active", "ssh"])
        if rc == 0:
            rc2, _, _ = _run(["systemctl", "reload", "ssh"])
            results["reloaded"] = rc2 == 0
    except Exception as e:
        results["error"] = str(e)
    return results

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
    # No added character limit (Phase 5): the operator may enter a new
    # message or edit the current one, any length. Colour is written as
    # HTML-style codes are NOT interpreted by SSH issue.net banners, so
    # plain text is shown as-is; ANSI colour codes typed by the operator
    # pass through unchanged for terminals that support them.
    data = load()
    data["SERVER_MESSAGE"] = msg
    save(data)
    ssh = _apply_ssh(msg)
    return {"message": msg, "ssh": ssh}

def edit_message(new_msg):
    """Replace the current message (same as set, kept as its own verb
    so menus/CLI can offer 'enter new' vs 'edit' distinctly)."""
    return set_message(new_msg)

def clear_message():
    from .state import load, save
    data = load()
    data.pop("SERVER_MESSAGE", None)
    save(data)
    ssh = _apply_ssh("")
    return {"cleared": True, "ssh": ssh}
