"""Deizzen Stack updater — safely pull the latest code onto a running VPS.

Why this exists: the SSH-HTTP relay runs from /opt/deizzen-stack, so a
plain `systemctl restart deizzen-ssh-http` only reloads whatever code is
already there. If the VPS was never updated, the old buggy relay keeps
running and users keep seeing the same premature-close error. This
command downloads the latest Deizzen Stack release from GitHub, copies
it over /opt/deizzen-stack (config, database and certificates in /etc
are never touched), restarts the relay, and verifies the tunnel.
"""
import argparse
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from . import ui

REPO = "deizzenmacklein-del/deizzen-stack"
OPT = Path("/opt/deizzen-stack")
COPY_DIRS = ("lib", "bin", "tests", "docs")
COPY_FILES = ("README.md", "LICENSE", ".gitignore")


def _run(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)


def download_latest(branch="main", timeout=60):
    """Download the Deizzen Stack tarball; return (tmpdir, extract_root)."""
    url = f"https://github.com/{REPO}/archive/refs/heads/{branch}.tar.gz"
    tmp = Path(tempfile.mkdtemp(prefix="deizzen-update-"))
    archive = tmp / "deizzen-stack.tar.gz"
    req = urllib.request.Request(url, headers={"User-Agent": "deizzen-stack-updater"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(archive, "wb") as fh:
        shutil.copyfileobj(resp, fh)
    with tarfile.open(archive, "r:gz") as tf:
        # Members come from our own GitHub release archive; still refuse
        # anything that would escape the temp directory.
        root = tmp.resolve()
        for member in tf.getmembers():
            dest = (tmp / member.name).resolve()
            if root not in dest.parents and dest != root:
                raise ValueError(f"unsafe path in update archive: {member.name}")
        tf.extractall(tmp)
    roots = [p for p in tmp.iterdir() if p.is_dir()]
    if len(roots) != 1 or not (roots[0] / "lib" / "stack").is_dir():
        raise ValueError("downloaded archive does not look like Deizzen Stack")
    return tmp, roots[0]


def copy_release(src, opt=OPT):
    """Copy a downloaded release over the installed tree (never touches /etc)."""
    src = Path(src)
    if not (src / "lib" / "stack").is_dir():
        raise ValueError(f"{src} doesn't look like the deizzen-stack repo")
    opt = Path(opt)

    def ignore(_d, files):
        return [f for f in files if f == "__pycache__" or f.endswith(".pyc") or f == ".git"]

    for sub in COPY_DIRS:
        sp = src / sub
        if sp.exists():
            dp = opt / sub
            if dp.exists():
                shutil.rmtree(dp)
            shutil.copytree(sp, dp, ignore=ignore)
    for name in COPY_FILES:
        sf = src / name
        if sf.exists():
            shutil.copy2(sf, opt / name)
    menu = opt / "bin" / "menu"
    if menu.exists():
        os.chmod(menu, 0o755)
        # `menu` on PATH is a symlink to the installed launcher; recreate it
        # so it can never keep pointing at a stale copy after an update.
        try:
            link = Path("/usr/local/bin/menu")
            if link.is_symlink() or link.exists():
                link.unlink()
            link.symlink_to(menu)
        except OSError:
            pass
    return opt


def relay_has_fix(opt=OPT):
    """True when the installed relay already contains the 200-tunnel fix."""
    try:
        text = (Path(opt) / "lib" / "stack" / "ssh_http.py").read_text(errors="ignore")
    except OSError:
        return False
    return "_tunnel_response" in text and "_is_websocket_upgrade" in text

def relay_has_chained_fix(opt=OPT):
    """True when the installed relay uses the packet-boundary guard
    (swallows late payload blocks through NEWKEYS; proves the
    mid-handshake freeze fix is actually installed)."""
    try:
        text = (Path(opt) / "lib" / "stack" / "ssh_http.py").read_text(errors="ignore")
    except OSError:
        return False
    return "_starts_http" in text and "SSH_MSG_NEWKEYS" in text and "_relay_guarded" in text


# (label, file under lib/stack/, markers that must ALL be present)
FIX_CHECKS = (
    ("🔐 SSH-HTTP 200 OK tunnel (no premature close)", "ssh_http.py",
     ("_tunnel_response", "_is_websocket_upgrade")),
    ("⚡ Packet-boundary guard: late payload blocks swallowed mid-handshake (Custom/Injector/NetMod, no retries)", "ssh_http.py",
     ("_starts_http", "SSH_MSG_NEWKEYS", "_relay_guarded")),
    ("📊 Dashboard Online/Bandwidth spacing", "ui.py",
     ("Proportional columns",)),
    ("🔗 Speedtest result link (not a file path)", "speedtest_ui.py",
     ("--share", "def result_link")),
    ("📋 SSH receipt: Payload 1 + Payload 2 + SUCCESS", "account_ux.py",
     ("Payload 1", "Payload 2", "[SUCCESS] Operation completed.")),
    ("⚡ Fast SSH banner (UseDNS/GSSAPI off)", "banner.py",
     ("98-deizzen-fast-ssh.conf", "UseDNS no")),
)


def verify_fixes(opt=OPT):
    """Check the INSTALLED files actually contain each fix. Returns [(label, ok)]."""
    results = []
    base = Path(opt) / "lib" / "stack"
    for label, filename, markers in FIX_CHECKS:
        try:
            text = (base / filename).read_text(errors="ignore")
        except OSError:
            results.append((label, False))
            continue
        results.append((label, all(m in text for m in markers)))
    return results


def restart_and_verify(opt=OPT):
    """Restart the SSH-HTTP relay and confirm it serves the fixed tunnel."""
    # sshd must send its banner instantly: without this drop-in, slow
    # reverse DNS/GSSAPI lookups stall the banner and tunnel apps retry.
    try:
        from .banner import ensure_fast_sshd
        ensure_fast_sshd()
    except Exception:
        pass
    rc, _out, err = _run(["systemctl", "restart", "deizzen-ssh-http"], timeout=30)
    if rc != 0:
        return False, f"could not restart deizzen-ssh-http: {err or 'systemctl failed'}"
    rc, out, _ = _run(["systemctl", "is-active", "deizzen-ssh-http"], timeout=15)
    if out.strip() != "active":
        return False, "deizzen-ssh-http is not active after restart"
    if not relay_has_fix(opt):
        return False, "relay restarted but the installed code still lacks the tunnel fix"
    return True, "relay restarted and the 200 OK tunnel fix is live"


def run_update(branch="main", opt=OPT, check_only=False, restart=True):
    """Download + install the latest Deizzen Stack, then restart/verify."""
    tmp, src = download_latest(branch=branch)
    try:
        if check_only:
            return {"ok": True, "updated": False, "check_only": True,
                    "detail": "latest Deizzen Stack downloaded OK; installed copy "
                              + ("already has the tunnel fix" if relay_has_fix(opt)
                                 else "does NOT have the tunnel fix yet — run without --check")}
        copy_release(src, opt=opt)
        result = {"ok": True, "updated": True, "check_only": False,
                  "detail": f"Deizzen Stack updated in {opt}"}
        result["fixes"] = verify_fixes(opt=opt)
        if not all(ok for _label, ok in result["fixes"]):
            missing = ", ".join(label for label, ok in result["fixes"] if not ok)
            result["ok"] = False
            result["detail"] = f"updated {opt} but these fixes are still missing: {missing}"
            return result
        if restart:
            ok, detail = restart_and_verify(opt=opt)
            result["restart_ok"] = ok
            result["detail"] = detail if not ok else result["detail"] + "; " + detail
            result["ok"] = ok
        return result
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu update", description="🚀 Deizzen Stack updater")
    p.add_argument("--branch", default="main", help="GitHub branch to pull (default: main)")
    p.add_argument("--check", action="store_true", help="only verify the latest release is reachable")
    p.add_argument("--no-restart", action="store_true", help="update files without restarting services")
    a = p.parse_args(argv)

    w = ui.box_w()
    print("\n".join(ui.section("🚀 DEIZZEN STACK ┃ 🔄 UPDATE", w)))
    print(ui.row("🔍 Checking the latest Deizzen Stack release…", w))
    print(ui.row("📦 Config, accounts and certificates stay untouched.", w))
    print(ui.divider(w))
    try:
        result = run_update(branch=a.branch, check_only=a.check, restart=not a.no_restart)
    except Exception as e:
        print(ui.row(f"❌ Update failed: {e}", w))
        print(ui.row("   Your current install was left unchanged.", w))
        print(ui.box_bot(w))
        return 1
    if result.get("check_only"):
        print(ui.row(f"✅ {result['detail']}", w))
    elif result.get("ok"):
        print(ui.row("✅ [SUCCESS] Operation completed.", w))
        for label, ok in result.get("fixes", []):
            print(ui.row(f"{'✅' if ok else '❌'} {label}", w))
        print(ui.row("🔐 SSH-HTTP relay now uses the fast 200 OK tunnel.", w))
        print(ui.row("📱 Reconnect in HTTP Custom / HTTP Injector — it should", w))
        print(ui.row("   connect directly on the first attempt now.", w))
    else:
        print(ui.row(f"🚨 {result['detail']}", w))
        for label, ok in result.get("fixes", []):
            print(ui.row(f"{'✅' if ok else '❌'} {label}", w))
        print(ui.row("   Run: journalctl -u deizzen-ssh-http -n 30 --no-pager", w))
    print(ui.box_bot(w))
    return 0 if result.get("ok") else 1
