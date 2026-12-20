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

def _cmd_set(a):
    new = a.domain.strip().lower()
    if not DOMAIN_RE.match(new):
        print(f"❌ invalid domain: {new}"); return 1
    old = state.load().get("DOMAIN", "")
    if old == new:
        print(f"  DOMAIN already = {new} (no change)"); return 0
    ip = _resolve(new)
    if not ip:
        print(f"⚠  DNS: {new} does not resolve yet — fix the A record before reissuing the cert")
    else:
        print(f"  DNS: {new} → {ip}")
    data = state.load()
    data["DOMAIN"] = new
    state.save(data)
    print(f"  ✅ stack.conf: DOMAIN {old or '(unset)'} → {new}")
    # try to regenerate nginx site if parent dir exists and we have sudo/root
    nginx_site = Path("/etc/nginx/sites-available/deizzen-stack.conf")
    if nginx_site.parent.is_dir():
        try:
            from .installer import write_nginx_conf
            args = argparse.Namespace(
                domain=new,
                vless_port=int(data.get("VLESS_PORT", 10001)),
                vmess_port=int(data.get("VMESS_PORT", 10002)),
                trojan_port=int(data.get("TROJAN_PORT", 10003)),
            )
            write_nginx_conf(args)
            print(f"  ✅ nginx site rewritten for {new}")
            rc, _, _ = _run(["nginx", "-t"])
            if rc == 0:
                _run(["systemctl", "reload", "nginx"])
                print(f"  ✅ nginx reloaded")
            else:
                print(f"  ⚠ nginx -t failed — check the new site file")
        except Exception as e:
            print(f"  ⚠ could not regenerate nginx site: {e}")
    else:
        print(f"  ⚠ nginx sites dir not present — running outside a VPS?")
    print()
    print("  NEXT STEPS (on a real VPS):")
    print(f"   1. Certbot for new domain:")
    print(f"      sudo systemctl stop deizzen-ssh-http")
    print(f"      sudo certbot certonly --standalone -d {new} --email <email> --agree-tos --non-interactive")
    print(f"      sudo systemctl start deizzen-ssh-http")
    print(f"   2. Share links regenerate automatically (they read DOMAIN from stack.conf)")
    print(f"   3. menu vless info alice  → shows new links")
    return 0

def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu domain")
    sub = p.add_subparsers(dest="subcommand", required=True)
    sub.add_parser("show").set_defaults(func=_cmd_show)
    ps = sub.add_parser("set"); ps.add_argument("domain"); ps.set_defaults(func=_cmd_set)
    args = p.parse_args(argv)
    return args.func(args) or 0
