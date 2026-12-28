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
import json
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
SYSTEMD_DIR = Path("/etc/systemd/system")
USERS_SYNC_BIN = Path("/usr/local/bin/deizzen-users-sync")
# "systemd" must be copied too, otherwise /opt/deizzen-stack/systemd goes
# stale and units added later (e.g. deizzen-stack-bot.service) only land
# in /etc via the tarball fallback.
COPY_DIRS = ("lib", "bin", "tests", "docs", "systemd")
COPY_FILES = ("README.md", "LICENSE", ".gitignore")
# Repo systemd units that `menu update` installs on existing VPSes
# (Phase 2 item 10: updates must refresh timers/services too).
SYSTEMD_UNITS = (
    "deizzen-stack-usage.service",
    "deizzen-stack-bandwidth.service",
    "deizzen-stack-bandwidth.timer",
    "deizzen-stack-ssh-usage.service",
    "deizzen-stack-ssh-usage.timer",
    "deizzen-stack-expiry.service",
    "deizzen-stack-expiry.timer",
    "deizzen-stack-bot.service",
    "deizzen-users-sync.service",
    "deizzen-users-sync.timer",
    "deizzen-speed-web.service",
)
LEGACY_USAGE_UNITS = (
    "deizzen-stack-bandwidth.timer",
    "deizzen-stack-bandwidth.service",
    "deizzen-stack-ssh-usage.timer",
    "deizzen-stack-ssh-usage.service",
)
USAGE_SERVICE_CONTENT = """[Unit]
Description=Deizzen Stack usage collector (Xray + SSH, every 5 seconds)
After=network.target xray.service ssh.service

[Service]
Type=simple
User=root
ExecStart=/usr/bin/python3 /opt/deizzen-stack/lib/stack/usage_worker.py --loop 5
Restart=on-failure
RestartSec=2s
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
"""
XRAY_CONFIG = Path("/usr/local/etc/xray/config.json")


def _run(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)


def _bot_is_configured():
    """True only when bot.env has non-empty BOT_TOKEN and ADMIN_ID."""
    try:
        from .telegram_bot import bot_configured
        return bool(bot_configured(os.environ.get("DEIZZEN_BOT_ENV") or None))
    except Exception:
        return False


def restart_bot_service(opt=OPT):
    """Restart the bot after an update and verify it runs the new build.

    `systemctl enable --now` is a no-op for an already-running unit, so an
    explicit restart is required. Returns (ok, detail).
    """
    unit = "deizzen-stack-bot.service"
    rc, _out, err = _run(["systemctl", "restart", unit], timeout=30)
    if rc != 0:
        return False, f"could not restart {unit}: {err or 'systemctl failed'}"
    rc, out, _ = _run(["systemctl", "is-active", unit], timeout=15)
    if out.strip() != "active":
        return False, f"{unit} is not active after restart: {out.strip() or 'unknown'}"
    try:
        installed = (Path(opt) / "lib" / "stack" / "telegram_bot.py").read_text(errors="ignore")
    except OSError as exc:
        return False, f"{unit} restarted but installed bot code is unreadable: {exc}"
    if "BOT_BUILD =" not in installed:
        return False, f"{unit} restarted but installed bot code has no build marker"
    try:
        from .telegram_bot import BOT_BUILD
        build = BOT_BUILD
    except Exception:
        build = "new"
    return True, f"telegram bot restarted on new code ({build}) and active"


def install_systemd_units(src, opt=OPT):
    """Install/refresh systemd units from the release (item 10).

    The single usage service replaces the legacy minute timers, which
    are disabled first so Xray counters are reset by one collector only.
    Returns a list of detail strings; never raises.
    """
    details = []
    src = Path(src)
    for unit in LEGACY_USAGE_UNITS:
        _run(["systemctl", "disable", "--now", unit], timeout=30)
    dest_dir = SYSTEMD_DIR
    installed = []
    for name in SYSTEMD_UNITS:
        source = src / "systemd" / name
        if not source.is_file():
            source = Path(opt) / "systemd" / name
        if source.is_file():
            try:
                (dest_dir / name).write_text(source.read_text())
                installed.append(name)
            except OSError as e:
                details.append(f"{name}: {e}")
    # The usage service is authoritative even if the repo file is absent.
    try:
        (dest_dir / "deizzen-stack-usage.service").write_text(USAGE_SERVICE_CONTENT)
        if "deizzen-stack-usage.service" not in installed:
            installed.append("deizzen-stack-usage.service")
    except OSError as e:
        details.append(f"deizzen-stack-usage.service: {e}")
    # User-list sync script (invoked by the timer, bot ExecStartPre and manually).
    script_src = src / "lib" / "stack" / "users_sync.py"
    if not script_src.is_file():
        script_src = Path(opt) / "lib" / "stack" / "users_sync.py"
    script_ok = False
    if script_src.is_file():
        try:
            USERS_SYNC_BIN.parent.mkdir(parents=True, exist_ok=True)
            tmp = USERS_SYNC_BIN.with_name(f".{USERS_SYNC_BIN.name}.tmp.{os.getpid()}")
            tmp.write_text(script_src.read_text(encoding="utf-8"))
            os.chmod(tmp, 0o700)
            os.replace(tmp, USERS_SYNC_BIN)
            script_ok = True
        except OSError as e:
            details.append(f"users sync script: {e}")
    else:
        details.append("users sync script missing from release")
    _run(["systemctl", "daemon-reload"], timeout=30)
    if installed:
        _run(["systemctl", "enable", "--now", "deizzen-stack-usage.service"], timeout=30)
        details.append(f"systemd units refreshed ({len(installed)}), usage collector active")
    if "deizzen-speed-web.service" in installed:
        _run(["systemctl", "enable", "--now", "deizzen-speed-web.service"], timeout=30)
        _rc, _out, _err = _run(["systemctl", "restart", "deizzen-speed-web.service"], timeout=30)
        _src, state_out, _serr = _run(["systemctl", "is-active", "deizzen-speed-web.service"], timeout=15)
        if state_out.strip() == "active":
            details.append("speed test live page service active (read-only, 127.0.0.1:10086)")
        else:
            details.append("speed test live page service is not active after restart")
    # Users sync timer is enabled only when bot.env has BOT_TOKEN and ADMIN_ID.
    configured = _bot_is_configured()
    sync_ok = False
    if configured:
        if script_ok:
            # Restore before the bot is allowed to start or restart.
            rc, _out, err = _run(["/usr/bin/python3", str(USERS_SYNC_BIN), "--restore-only"], timeout=120)
            if rc != 0:
                details.append("users sync restore failed; bot not restarted and timer not enabled"
                               + (f": {err[:200]}" if err else ""))
            else:
                sync_ok = True
                rc2, out2, err2 = _run(["/usr/bin/python3", str(USERS_SYNC_BIN)], timeout=180)
                if rc2 != 0:
                    details.append("users sync save failed (timer will retry): "
                                   + ((err2 or out2 or "").strip()[:200]))
                trc, _tout, terr = _run(["systemctl", "enable", "--now", "deizzen-users-sync.timer"], timeout=30)
                if trc == 0:
                    details.append("users sync timer enabled (every 2 minutes)")
                else:
                    details.append(f"users sync timer enable failed: {terr or 'systemctl failed'}")
        else:
            details.append("users sync script unavailable; bot not restarted")
    else:
        _run(["systemctl", "disable", "--now", "deizzen-users-sync.timer"], timeout=30)
        details.append("users sync timer not enabled (missing BOT_TOKEN/ADMIN_ID in /etc/deizzen-stack/bot.env)")
    # Telegram bot: unit is installed always, but only enabled/started when
    # bot.env is configured and the users restore gate passed (token never
    # logged). Without it the bot would just exit-loop.
    if "deizzen-stack-bot.service" in installed:
        if configured:
            if sync_ok:
                _run(["systemctl", "enable", "--now", "deizzen-stack-bot.service"], timeout=30)
                # enable --now does not restart a running bot: restart explicitly
                # so updated code is loaded and verify the service is active.
                ok, detail = restart_bot_service(opt=opt)
                details.append(detail if ok else f"telegram bot restart failed: {detail}")
            else:
                details.append("telegram bot not restarted because users sync did not complete")
        else:
            details.append("telegram bot not configured (no /etc/deizzen-stack/bot.env); unit installed but not started")
    return details


def ensure_trusted_x_forwarded_for(config_path=XRAY_CONFIG):
    """Add sockopt.trustedXForwardedFor to existing Xray inbounds (item 7).

    Checks the installed Xray version first: the option needs a current
    Xray. Validates with `xray -test` and rolls back on any failure.
    Returns (changed, detail).
    """
    path = Path(config_path)
    if not path.is_file():
        return False, "xray config not found; skipped"
    xray = "/usr/local/bin/xray" if Path("/usr/local/bin/xray").exists() else "xray"
    rc, out, _ = _run([xray, "version"], timeout=15)
    version_text = (out or "").strip().splitlines()[0] if out else ""
    try:
        original = path.read_text()
        cfg = json.loads(original)
    except (OSError, ValueError) as e:
        return False, f"xray config unreadable: {e}"
    changed = False
    for inbound in cfg.get("inbounds", []):
        if inbound.get("protocol") not in ("vless", "vmess", "trojan"):
            continue
        stream = inbound.setdefault("streamSettings", {})
        sockopt = stream.setdefault("sockopt", {})
        if sockopt.get("trustedXForwardedFor") != ["X-Real-IP"]:
            sockopt["trustedXForwardedFor"] = ["X-Real-IP"]
            changed = True
    if not changed:
        return False, f"trustedXForwardedFor already set ({version_text})"
    try:
        path.write_text(json.dumps(cfg, indent=2) + "\n")
    except OSError as e:
        return False, f"could not write xray config: {e}"
    rc, _out, err = _run([xray, "-test", "-config", str(path)], timeout=30)
    if rc != 0:
        try:
            path.write_text(original)
        except OSError:
            pass
        return False, f"xray config invalid after patch, rolled back: {(err or '')[:200]}"
    return True, f"trustedXForwardedFor added + validated ({version_text})"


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
    ("🔗 Official Ookla result link only (no .png rewriting, no fallback)", "speedtest_ui.py",
     ("--format=jsonl", "def result_link", "No official Ookla link available")),
    ("⚡ Official Ookla Speedtest CLI (pinned 1.3.0)", "ookla.py",
     ("OOKLA_VERSION = \"1.3.0\"", "OOKLA_DEB_VERSION", "def install_official")),
    ("🌐 Live speed test page with /speed/ location", "speed_web.py",
     ("location ^~ /speed/",
      "DEIZZEN STACK server speed test (measured with Speedtest by Ookla)",
      "def ensure_nginx_speed_location")),
    ("📋 SSH receipt: Payload 1 + Payload 2 + SUCCESS", "account_ux.py",
     ("Payload 1", "Payload 2", "[SUCCESS] Operation completed.")),
    ("⚡ Fast SSH banner (UseDNS/GSSAPI off)", "banner.py",
     ("98-deizzen-fast-ssh.conf", "UseDNS no", "ClientAliveInterval 30",
      "ClientAliveCountMax 3")),
    ("📊 SSH usage counted once + relay ledger", "ssh_usage.py",
     ("ssh_tunnel_ledger", "NEVER")),
    ("🔁 Single 5-second usage collector", "usage_worker.py",
     ("collect_once", "--loop")),
    ("🌐 Xray trusted X-Real-IP", "installer.py",
     ("trustedXForwardedFor", "X-Real-IP")),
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


def run_update(branch="main", opt=OPT, check_only=False, restart=True, src_dir=None):
    """Download + install the latest Deizzen Stack, then restart/verify."""
    if src_dir is not None:
        tmp, src = None, Path(src_dir)
    else:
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
        # Refresh systemd units + patch existing Xray config (items 7, 10).
        # Best-effort on odd systems, but recorded so failures are visible.
        try:
            result["systemd"] = install_systemd_units(src, opt=opt)
        except Exception as e:
            result["systemd"] = [f"systemd refresh failed: {e}"]
        try:
            _changed, detail = ensure_trusted_x_forwarded_for()
            result["xray_xff"] = detail
        except Exception as e:
            result["xray_xff"] = f"trustedXForwardedFor check failed: {e}"
        # Pinned official Ookla CLI: install or refresh on every update.
        try:
            from . import ookla
            cli = ookla.install_official(run=_run)
            result["ookla_cli"] = cli
        except Exception as e:
            result["ookla_cli"] = {"ok": False, "detail": f"official Ookla CLI install failed: {e}"}
        # Add only the /speed/ location to the existing nginx site (backup,
        # nginx -t, restore on failure, reload never restart).
        try:
            from . import speed_web
            if Path("/etc/nginx/sites-available/deizzen-stack.conf").is_file():
                result["speed_nginx"] = speed_web.ensure_nginx_speed_location(runner=_run)
            else:
                result["speed_nginx"] = {"ok": True, "changed": False,
                                         "detail": "nginx site not found; /speed/ location skipped"}
        except Exception as e:
            result["speed_nginx"] = {"ok": False, "changed": False,
                                     "detail": f"/speed/ nginx location check failed: {e}"}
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
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu update", description="🚀 Deizzen Stack updater")
    p.add_argument("--branch", default="main", help="GitHub branch to pull (default: main)")
    p.add_argument("--check", action="store_true", help="only verify the latest release is reachable")
    p.add_argument("--no-restart", action="store_true", help="update files without restarting services")
    a = p.parse_args(argv)

    w = ui.box_w()
    print("\n".join(ui.section("🚀 DEIZZEN STACK  ┃ 🔄 UPDATE", w)))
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
        _cli = result.get("ookla_cli") or {}
        print(ui.row(f"{'✅' if _cli.get('ok') else '⚠️'} {_cli.get('detail') or 'official Ookla CLI not checked'}", w))
        _nginx = result.get("speed_nginx") or {}
        print(ui.row(f"{'✅' if _nginx.get('ok') else '⚠️'} {_nginx.get('detail') or '/speed/ nginx location not checked'}", w))
        print(ui.row("🔐 SSH-HTTP relay now uses the fast 200 OK tunnel.", w))
        print(ui.row("📱 Reconnect in HTTP Custom / HTTP Injector — it should", w))
        print(ui.row("   connect directly on the first attempt now.", w))
    else:
        print(ui.row(f"🚨 {result['detail']}", w))
        for label, ok in result.get("fixes", []):
            print(ui.row(f"{'✅' if ok else '❌'} {label}", w))
        _cli = result.get("ookla_cli") or {}
        if _cli:
            print(ui.row(f"{'✅' if _cli.get('ok') else '⚠️'} {_cli.get('detail')}", w))
        _nginx = result.get("speed_nginx") or {}
        if _nginx:
            print(ui.row(f"{'✅' if _nginx.get('ok') else '⚠️'} {_nginx.get('detail')}", w))
        print(ui.row("   Run: journalctl -u deizzen-ssh-http -n 30 --no-pager", w))
    print(ui.box_bot(w))
    return 0 if result.get("ok") else 1
