"""menu domain — show current domain + change it."""
import argparse
import os
import re
import socket
import subprocess
from pathlib import Path
from . import state

DOMAIN_RE = re.compile(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")

def _run(cmd, timeout=5):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)

def _resolve(domain):
    try:
        return socket.gethostbyname(domain)
    except Exception:
        return None

def _cert_info(domain):
    cert = Path(f"/etc/letsencrypt/live/{domain}/fullchain.pem")
    if not cert.exists():
        return {"exists": False}
    out = {"exists": True, "path": str(cert)}
    rc, o, _ = _run(["openssl", "x509", "-in", str(cert), "-noout", "-enddate", "-subject"])
    for line in o.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    rc, _, _ = _run(["openssl", "x509", "-in", str(cert), "-noout", "-checkend", "604800"])
    out["valid_7d"] = rc == 0
    return out

def _cmd_show(a):
    dom = state.load().get("DOMAIN", "")
    if not dom:
        print("  (no DOMAIN in stack.conf)"); return 1
    print(f"  current DOMAIN: {dom}")
    ip = _resolve(dom)
    print(f"  DNS A record : {ip or 'NOT RESOLVED'}")
    ci = _cert_info(dom)
    if ci["exists"]:
        print(f"  cert         : {ci['path']}")
        if "notAfter" in ci:
            print(f"  cert expires : {ci['notAfter']}")
        print(f"  cert valid>7d: {ci.get('valid_7d')}")
    else:
        print(f"  cert         : MISSING for {dom}")
    nginx = Path("/etc/nginx/sites-available/deizzen-stack.conf")
    if nginx.exists():
        text = nginx.read_text()
        m = re.search(r"server_name\s+([^;]+);", text)
        print(f"  nginx site   : server_name {m.group(1).strip() if m else '?'}")
    return 0

def _nginx_snapshot():
    snap = {}
    def grab(p):
        p = Path(p)
        if p.is_symlink():
            snap[str(p)] = ("link", str(p.readlink()))
        elif p.exists():
            snap[str(p)] = ("file", p.read_bytes())
        else:
            snap[str(p)] = ("absent", None)
    avail = Path("/etc/nginx/sites-available")
    enabled = Path("/etc/nginx/sites-enabled")
    grab(avail / "deizzen-stack.conf")
    grab(enabled / "deizzen-stack.conf")
    grab(enabled / "default")
    try:
        from .installer import _nginx_listen80_configs, NGINX_DIRS
        for p in _nginx_listen80_configs():
            grab(p)
        for d in NGINX_DIRS:
            d = Path(d)
            if d.is_dir():
                for p in d.iterdir():
                    if ".disabled-by-deizzen-" in p.name:
                        snap[str(p)] = ("absent", None)
    except Exception:
        pass
    return snap

def _nginx_restore(snap):
    for path_s, (kind, payload) in snap.items():
        p = Path(path_s)
        try:
            if ".disabled-by-deizzen-" in p.name and kind == "absent":
                if p.is_symlink() or p.exists():
                    p.unlink()
                continue
            if p.is_symlink():
                p.unlink()
            elif p.exists():
                p.unlink()
            p.parent.mkdir(parents=True, exist_ok=True)
            if kind == "file":
                p.write_bytes(payload)
            elif kind == "link":
                p.symlink_to(payload)
        except Exception:
            pass
    backup_dir = Path("/etc/nginx/deizzen-disabled")
    if backup_dir.is_dir():
        for p in backup_dir.iterdir():
            try:
                p.unlink()
            except Exception:
                pass

def _ensure_cert(new, email):
    cert = Path(f"/etc/letsencrypt/live/{new}/fullchain.pem")
    if cert.exists():
        print(f"  ✅ certificate already exists for {new}")
        return True
    relay_was_active = _run(["systemctl", "is-active", "deizzen-ssh-http.service"], timeout=10)[1] == "active"
    try:
        if relay_was_active:
            print("  ⏸ stopping SSH relay briefly for certificate issuance (port 80)…")
            _run(["systemctl", "stop", "deizzen-ssh-http.service"], timeout=30)
        rc, out, err = _run(
            ["certbot", "certonly", "--standalone", "-d", new,
             "--email", email, "--agree-tos", "--non-interactive", "--no-eff-email"],
            timeout=300)
        if rc != 0:
            print(f"  ❌ certbot failed: {(err or out)[-400:]}")
            return False
        if not cert.exists():
            print("  ❌ certbot reported success but no certificate was issued")
            return False
        print(f"  ✅ certificate issued for {new}")
        return True
    finally:
        if relay_was_active:
            _run(["systemctl", "start", "deizzen-ssh-http.service"], timeout=30)
            print("  ▶ SSH relay restarted")

def _cmd_set(a):
    new = a.domain.strip().lower()
    if not DOMAIN_RE.match(new):
        print(f"❌ invalid domain: {new}"); return 1
    old = state.load().get("DOMAIN", "")
    if old == new:
        print(f"  DOMAIN already = {new} (no change)"); return 0
    ip = _resolve(new)
    if not ip:
        print(f"❌ DNS: {new} does not resolve yet — point its A record at this VPS first, then retry")
        return 1
    print(f"  DNS: {new} → {ip}")
    email = state.load().get("EMAIL", "")
    if not email:
        print("❌ no EMAIL in stack.conf — set one first (certbot needs it); nothing changed")
        return 1
    # Step 1: certificate first. Nothing modified yet, so failure here
    # leaves the working domain/tunnel completely untouched.
    if not _ensure_cert(new, email):
        print("  ❌ domain change aborted before any change; current domain still works")
        return 1
    # Step 2: snapshot EVERYTHING the nginx rewrite may touch, then
    # switch DOMAIN + site. Any failure restores the full snapshot.
    data = state.load()
    original = dict(data)
    snap = _nginx_snapshot()
    try:
        data["DOMAIN"] = new
        state.save(data)
        print(f"  ✅ stack.conf: DOMAIN {old or '(unset)'} → {new}")
        nginx_site = Path("/etc/nginx/sites-available/deizzen-stack.conf")
        if nginx_site.parent.is_dir():
            from .installer import write_nginx_conf
            args = argparse.Namespace(
                domain=new,
                vless_port=int(data.get("VLESS_PORT", 10001)),
                vmess_port=int(data.get("VMESS_PORT", 10002)),
                trojan_port=int(data.get("TROJAN_PORT", 10003)),
            )
            write_nginx_conf(args)
            rc, _, err = _run(["nginx", "-t"])
            if rc != 0:
                raise RuntimeError(f"nginx -t failed: {err}")
            rc, _, err = _run(["systemctl", "reload", "nginx"])
            if rc != 0:
                raise RuntimeError(f"nginx reload failed: {err}")
            print(f"  ✅ nginx site validated and reloaded for {new}")
        else:
            print(f"  ⚠ nginx sites dir not present — running outside a VPS?")
    except (Exception, SystemExit) as e:
        # write_nginx_conf() calls sys.exit(1) on validation failure,
        # which raises SystemExit — NOT an Exception subclass. Catch
        # both so the FULL rollback below always runs.
        state.save(original)
        _nginx_restore(snap)
        try:
            if _run(["nginx", "-t"])[0] == 0:
                _run(["systemctl", "reload", "nginx"])
        except Exception:
            pass
        print(f"  ❌ domain change rolled back completely (DOMAIN, site, links, disabled configs restored); error: {e}")
        return 1
    # Step 3: keep auto-renewal working for the new domain.
    try:
        from .installer import write_renewal_hooks
        write_renewal_hooks()
        _run(["systemctl", "enable", "--now", "certbot.timer"], timeout=30)
        print("  ✅ automatic certificate renewal enabled for the new domain")
    except (Exception, SystemExit):
        print("  ⚠ renewal hooks could not be refreshed — run: sudo certbot renew --dry-run")
    print()
    print(f"  ✅ Domain is now {new}. Existing tunnelling continues on the new domain.")
    print(f"   Share links regenerate automatically (they read DOMAIN from stack.conf)")
    print(f"   e.g. menu vless info alice  → shows the new links")
    return 0

def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu domain")
    sub = p.add_subparsers(dest="subcommand", required=True)
    sub.add_parser("show").set_defaults(func=_cmd_show)
    ps = sub.add_parser("set"); ps.add_argument("domain"); ps.set_defaults(func=_cmd_set)
    args = p.parse_args(argv)
    return args.func(args) or 0
