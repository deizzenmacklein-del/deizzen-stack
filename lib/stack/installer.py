#!/usr/bin/env python3
"""Deizzen Stack installer — one-command VPS deployment."""
import argparse, json, os, re, secrets, shutil, socket, subprocess, sys, tempfile, time, uuid
from datetime import datetime
from pathlib import Path

OPT = Path("/opt/deizzen-stack")
ETC = Path("/etc/deizzen-stack")
VAR = Path("/var/lib/deizzen-stack")
LOG = Path("/var/log/deizzen-stack")
SYSTEMD_DIR = Path("/etc/systemd/system")
USERS_SYNC_BIN = Path("/usr/local/bin/deizzen-users-sync")
XRAY_ETC = Path("/usr/local/etc/xray")
XRAY_BIN = Path("/usr/local/bin/xray")
XRAY_USER = "xray"
DEIZZEN_USER = "deizzen-ssh"

R = "\033[0m"
G = "\033[1;38;2;45;212;191m"
RD = "\033[1;38;2;248;113;113m"
CY = "\033[1;38;2;34;211;238m"
BL = "\033[1;38;2;0;136;255m"
YL = "\033[1;38;2;250;204;21m"

def ok(m):    print(f"{G}  OK  {R} {m}")
def ok(m):    print(f"{G}  OK  {R} {m}", flush=True)
def fail(m):  print(f"{RD}  FAIL{R} {m}", flush=True)
def info(m):  print(f"{CY}  ..  {R} {m}", flush=True)
def warn(m):  print(f"{YL}  WARN{R} {m}", flush=True)

def run(cmd, check=False, timeout=60, env=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
        if check and r.returncode != 0:
            raise RuntimeError(f"cmd failed: {' '.join(cmd)}\n  {r.stderr.strip()}")
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout: {' '.join(cmd)}"
    except Exception as e:
        return 1, "", str(e)

def run_live(cmd, timeout=600, env=None):
    """Run a long command with output streamed live (never silent).

    stdin is /dev/null so no child can block forever waiting for a
    prompt on a terminal the user cannot see — the classic
    'installer hangs with nothing happening' failure.
    """
    label = " ".join(cmd)
    info(f"running: {label}")
    try:
        r = subprocess.run(cmd, timeout=timeout, env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        tail = (r.stdout or "")[-1500:]
        return r.returncode, tail
    except subprocess.TimeoutExpired:
        return 124, f"timeout after {timeout}s: {label}"
    except FileNotFoundError:
        return 127, f"command not found: {cmd[0]}"
    except Exception as e:
        return 1, str(e)

def detect_os():
    p = Path("/etc/os-release")
    if not p.exists():
        return None, None
    data = {}
    for line in p.read_text().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            data[k] = v.strip('"')
    return data.get("ID"), data.get("VERSION_ID")

def public_ip():
    rc, out, _ = run(["curl", "-4", "-s", "--max-time", "3", "https://ifconfig.me"])
    if rc == 0 and re.match(r"^\d+\.\d+\.\d+\.\d+$", out):
        return out
    rc, out, _ = run(["hostname", "-I"])
    if rc == 0 and out:
        return out.split()[0]
    return None

def resolve_domain(domain):
    rc, out, _ = run(["getent", "ahostsv4", domain])
    if rc == 0 and out:
        return sorted({line.split()[0] for line in out.splitlines() if line.split()})
    return []

DOMAIN_RE = re.compile(r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}\Z")
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def _ask(label, env_name, flag_value, pattern, example):
    """Prompt for a value with validation and retry.

    Priority: env var -> flag/default value -> interactive prompt (stdin tty or /dev/tty).
    Invalid interactive input re-prompts up to 5 times instead of aborting.
    """
    if hasattr(pattern, "match"):
        regex = pattern
    else:
        regex = re.compile(pattern)

    def _valid(v):
        return bool(v and regex.match(v.strip()))

    def _normalize(v):
        v = v.strip()
        if "domain" in label.lower():
            return v.lower()
        return v

    if env_name:
        ev = os.environ.get(env_name)
        if ev is not None and ev.strip() != "":
            if not _valid(ev):
                raise ValueError(
                    f"Invalid {label.lower()} from {env_name}: {ev!r}; expected {example}")
            return _normalize(ev)

    if flag_value is not None and str(flag_value).strip() != "":
        fv = str(flag_value).strip()
        if not _valid(fv):
            raise ValueError(
                f"Invalid {label.lower()} {fv!r}; expected {example}")
        return _normalize(fv)

    inp = None
    close_after = False
    try:
        if sys.stdin.isatty():
            inp = sys.stdin
        else:
            try:
                inp = open("/dev/tty", "r", encoding="utf-8")
                close_after = True
            except OSError:
                raise ValueError(
                    f"No interactive terminal for {label.lower()}; "
                    f"pass --domain/--email or set {env_name or 'the matching env var'}")

        for _ in range(5):
            sys.stdout.write(f"  {label}: ")
            sys.stdout.flush()
            line = inp.readline()
            if not line:
                raise ValueError(
                    f"No input for {label.lower()}; expected {example}")
            v = line.strip()
            if _valid(v):
                return _normalize(v)
            sys.stdout.write(
                f"  Invalid {label.lower()} {v!r}; expected {example}\n")
            sys.stdout.flush()

        raise ValueError(
            f"Too many invalid attempts for {label.lower()}; expected {example}")
    finally:
        if close_after and inp is not None:
            inp.close()
def preflight(args):
    problems = []
    if os.geteuid() != 0:
        problems.append("must run as root (use sudo)")
    if not shutil.which("apt-get"):
        problems.append("apt-get not found — only Ubuntu/Debian supported")
    os_id, ver = detect_os()
    if os_id not in ("ubuntu", "debian"):
        problems.append(f"unsupported OS: {os_id} {ver} — need Ubuntu/Debian")
    info(f"OS: {os_id} {ver}")
    ip = public_ip()
    if not ip:
        problems.append("could not detect public IP")
    else:
        info(f"public IP: {ip}")
    if args.skip_dns_check:
        warn("DNS check skipped (--skip-dns-check)")
    else:
        addresses = resolve_domain(args.domain)
        if not addresses:
            problems.append(f"DNS: {args.domain} does not resolve — create an A record to {ip}; set Cloudflare to DNS-only (grey cloud) and wait for TTL propagation.")
        elif ip not in addresses:
            problems.append(f"DNS: {args.domain} → {', '.join(addresses)}, expected public IPv4 {ip}; update its A record, disable Cloudflare proxy (grey cloud), then wait for TTL propagation.")
        else:
            ok(f"DNS: {args.domain} → {ip}")
    if problems:
        for p in problems:
            fail(p)
        sys.exit(1)
    return ip

def apt_install(pkgs):
    info(f"installing: {' '.join(pkgs)} (output streams live — this step can take a few minutes)")
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    rc, tail = run_live(["apt-get", "update"], timeout=300, env=env)
    if rc != 0:
        fail(f"apt-get update failed:\n{tail[-800:]}")
        sys.exit(1)
    rc, tail = run_live(["apt-get", "install", "-y", "-o", "Dpkg::Options::=--force-confdef",
                         "-o", "Dpkg::Options::=--force-confold"] + pkgs, timeout=600, env=env)
    if rc != 0:
        fail(f"apt install failed:\n{tail[-800:]}")
        sys.exit(1)
    ok("packages installed")

def install_xray_if_missing():
    if XRAY_BIN.exists():
        rc, out, _ = run([str(XRAY_BIN), "version"])
        line = out.splitlines()[0] if out else "?"
        info(f"xray already installed: {line}")
        return
    info("installing Xray (official script)")
    rc, tail = run_live(["bash", "-c",
        "curl -fsSL --retry 3 --connect-timeout 15 https://github.com/XTLS/Xray-install/raw/main/install-release.sh | bash -s -- install"],
        timeout=300)
    if rc != 0:
        fail(f"xray install failed:\n{tail[-800:]}")
        sys.exit(1)
    ok(f"xray installed ({XRAY_BIN})")

def setup_dirs():
    for d in (OPT, ETC, VAR, LOG, ETC / "credentials"):
        d.mkdir(parents=True, exist_ok=True)
    for d in (ETC, VAR, LOG, ETC / "credentials"):
        os.chmod(d, 0o700)
    os.chmod(OPT, 0o755)
    ok("directories created")

def ensure_users():
    rc, _, _ = run(["id", "-u", DEIZZEN_USER])
    if rc != 0:
        run(["useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", DEIZZEN_USER])
        ok(f"user {DEIZZEN_USER} created")
    rc, _, _ = run(["id", "-u", XRAY_USER])
    if rc != 0:
        run(["useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", XRAY_USER])
        ok(f"user {XRAY_USER} created")

def generate_credentials(domain):
    creds = {}
    cdir = ETC / "credentials"
    cdir.mkdir(parents=True, exist_ok=True)
    os.chmod(cdir, 0o700)
    for name in ("vless", "vmess", "trojan"):
        p = cdir / f"{name}.txt"
        if p.exists():
            val = p.read_text().strip()
            if val:
                info(f"reusing existing {name} credential")
                creds[name] = val
                continue
        val = secrets.token_hex(16) if name == "trojan" else str(uuid.uuid4())
        p.write_text(val + "\n")
        os.chmod(p, 0o600)
        info(f"generated new {name} credential")
        creds[name] = val
    ok("credentials ready")
    return creds

def write_stack_conf(args, ip):
    p = ETC / "stack.conf"
    existing = {}
    if p.exists():
        for line in p.read_text(errors="replace").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                existing[k.strip()] = v.strip()
    conf = {
        "DOMAIN": args.domain,
        "EMAIL": args.email,
        "SSH_WS_PORT": str(args.ssh_ws_port),
        "VLESS_PORT": str(args.vless_port),
        "VMESS_PORT": str(args.vmess_port),
        "TROJAN_PORT": str(args.trojan_port),
        "XRAY_API_PORT": str(args.xray_api_port),
        "PUBLIC_IP": ip,
        "INSTALLED_AT": existing.get("INSTALLED_AT", datetime.utcnow().isoformat() + "Z"),
        "INSTALLER_VERSION": "0.1.0",
    }
    payload_host = getattr(args, "payload_builtin_host", None) or existing.get("PAYLOAD_BUILTIN_HOST", "")
    if payload_host:
        conf["PAYLOAD_BUILTIN_HOST"] = payload_host
    for key, value in existing.items():
        if key not in conf:
            conf[key] = value
    p.write_text("\n".join(f"{k}={v}" for k, v in conf.items()) + "\n")
    os.chmod(p, 0o600)
    ok(f"stack.conf written ({p})")

def configure_ufw_safely():
    if not shutil.which("ufw"):
        return
    for p in ("22/tcp", "80/tcp", "443/tcp"):
        run(["ufw", "allow", p])
    rc, out, _ = run(["ufw", "status"])
    if "Status: active" in out:
        ok("ufw active — 22/80/443 allowed")
    else:
        info("ufw inactive (provider firewall should allow 22/80/443)")

def write_xray_config(args, creds):
    XRAY_ETC.mkdir(parents=True, exist_ok=True)
    cfg = {
        "log": {"loglevel": "warning"},
        "api": {"tag": "api", "services": ["HandlerService", "StatsService"]},
        "stats": {},
        "policy": {"levels": {"0": {
            "statsUserUplink": True,
            "statsUserDownlink": True,
            "statsUserOnline": True,
        }}},
        "inbounds": [
            {"listen": "127.0.0.1", "port": args.vless_port, "protocol": "vless",
             "settings": {"clients": [{"id": creds["vless"], "email": f"default@{args.domain}"}],
                          "decryption": "none"},
             "streamSettings": {"network": "ws", "wsSettings": {"path": "/vless"},
                                "sockopt": {"trustedXForwardedFor": ["X-Real-IP"]}},
             "tag": "vless-ws"},
            {"listen": "127.0.0.1", "port": args.vmess_port, "protocol": "vmess",
             "settings": {"clients": [{"id": creds["vmess"], "email": f"default@{args.domain}"}]},
             "streamSettings": {"network": "ws", "wsSettings": {"path": "/vmess"},
                                "sockopt": {"trustedXForwardedFor": ["X-Real-IP"]}},
             "tag": "vmess-ws"},
            {"listen": "127.0.0.1", "port": args.trojan_port, "protocol": "trojan",
             "settings": {"clients": [{"password": creds["trojan"], "email": f"default@{args.domain}"}]},
             "streamSettings": {"network": "ws", "wsSettings": {"path": "/trojan-ws"},
                                "sockopt": {"trustedXForwardedFor": ["X-Real-IP"]}},
             "tag": "trojan-ws"},
            {"listen": "127.0.0.1", "port": args.xray_api_port, "protocol": "dokodemo-door",
             "settings": {"address": "127.0.0.1"}, "tag": "api"},
        ],
        "outbounds": [{"protocol": "freedom", "tag": "direct"}],
        "routing": {"rules": [{"type": "field", "inboundTag": ["api"], "outboundTag": "api"}]},
    }
    path = XRAY_ETC / "config.json"
    path.write_text(json.dumps(cfg, indent=2) + "\n")
    rc, _, err = run([str(XRAY_BIN), "-test", "-config", str(path)])
    if rc != 0:
        fail(f"xray config invalid: {err[-400:]}")
        sys.exit(1)
    try:
        xray_uid = __import__("pwd").getpwnam(XRAY_USER).pw_uid
        xray_gid = __import__("grp").getgrnam(XRAY_USER).gr_gid
    except KeyError as exc:
        fail(f"Xray service account missing: {exc}")
        sys.exit(1)
    os.chown(path, xray_uid, xray_gid)
    os.chmod(path, 0o640)
    os.chown(XRAY_ETC, xray_uid, xray_gid)
    os.chmod(XRAY_ETC, 0o750)
    ok(f"xray config written + validated ({path})")

def write_xray_unit():
    unit = Path("/etc/systemd/system/xray.service")
    unit.write_text(f"""[Unit]
Description=Deizzen Stack Xray Service
Documentation=https://github.com/XTLS/Xray-core
After=network.target nss-lookup.target

[Service]
User={XRAY_USER}
Group={XRAY_USER}
NoNewPrivileges=true
ExecStart=/usr/local/bin/xray run -config /usr/local/etc/xray/config.json
Restart=on-failure
RestartPreventExitStatus=23
LimitNPROC=10000
LimitNOFILE=1000000

[Install]
WantedBy=multi-user.target
""")
    run(["systemctl", "daemon-reload"])
    ok("xray.service unit written (User=xray)")

def start_xray_and_verify(args):
    run(["systemctl", "enable", "xray"])
    run(["systemctl", "restart", "xray"])
    time.sleep(1.5)
    rc, out, _ = run(["systemctl", "is-active", "xray"])
    if out.strip() != "active":
        rc2, out2, _ = run(["journalctl", "-u", "xray", "-n", "20", "--no-pager"])
        fail("xray failed to start")
        print(out2[-600:])
        sys.exit(1)
    ok("xray service active")
    rc, out, _ = run(["ss", "-tlnp"])
    for port in (args.vless_port, args.vmess_port, args.trojan_port, args.xray_api_port):
        if f":{port} " in out or f":{port}\t" in out:
            ok(f"xray listening :{port}")
        else:
            fail(f"xray NOT listening :{port}")
            sys.exit(1)

NGINX_SITE_TPL = """server {{
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name {domain}{server_name_extra};

    ssl_certificate     /etc/letsencrypt/live/{domain}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/{domain}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers HIGH:!aNULL:!MD5;

    location ^~ /vless {{
        proxy_pass http://127.0.0.1:{vless_port};
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 1d;
        proxy_send_timeout 1d;
        proxy_buffering off;
        proxy_request_buffering off;
    }}

    location ^~ /vmess {{
        proxy_pass http://127.0.0.1:{vmess_port};
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 1d;
        proxy_send_timeout 1d;
        proxy_buffering off;
        proxy_request_buffering off;
    }}

    location ^~ /trojan-ws {{
        proxy_pass http://127.0.0.1:{trojan_port};
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 1d;
        proxy_send_timeout 1d;
        proxy_buffering off;
        proxy_request_buffering off;
    }}

    location ^~ /speed/ {{
        proxy_pass http://127.0.0.1:10086;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 30s;
        proxy_send_timeout 30s;
        add_header Cache-Control "no-store" always;
    }}
}}
"""

NGINX_DIRS = (Path("/etc/nginx/sites-enabled"), Path("/etc/nginx/conf.d"))
NGINX_LISTEN80_RE = re.compile(r"^\s*listen\s+([^\s;]*:)?80\s*(;|\s)", re.MULTILINE)


def _nginx_listen80_configs(directories=NGINX_DIRS):
    found = []
    for directory in directories:
        try:
            paths = sorted(directory.iterdir())
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            continue
        for path in paths:
            try:
                if ".disabled-by-deizzen-" in path.name:
                    continue
                if path.is_file() and NGINX_LISTEN80_RE.search(path.read_text(errors="replace")):
                    found.append(path)
            except (OSError, UnicodeError):
                continue
    return found


def _disable_nginx_listen80_configs(directories=NGINX_DIRS):
    disabled = []
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    for path in _nginx_listen80_configs(directories):
        was_symlink = path.is_symlink()
        if was_symlink:
            path.unlink()
        else:
            target = path.with_name(f"{path.name}.disabled-by-deizzen-{stamp}")
            n = 1
            while target.exists():
                target = path.with_name(f"{path.name}.disabled-by-deizzen-{stamp}-{n}")
                n += 1
            if path.parent.name == "sites-enabled":
                # nginx.conf commonly includes sites-enabled/*, so a renamed
                # backup left here would still be parsed as an active vhost.
                backup_dir = path.parent.parent / "deizzen-disabled"
                backup_dir.mkdir(parents=True, exist_ok=True)
                target = backup_dir / target.name
                path.rename(target)
            else:
                path.rename(target)
        disabled.append(path)
        warn(f"disabled nginx port-80 config: {path}" + (f" (backup: {target})" if not was_symlink else ""))
    if disabled:
        warn("To restore a saved regular file, move it from /etc/nginx/deizzen-disabled (sites-enabled backup) or conf.d back to its original name/location; review port 80 ownership first.")
    return disabled


def write_nginx_conf(args):
    confd = Path("/etc/nginx/conf.d")
    confd.mkdir(parents=True, exist_ok=True)
    (confd / "connection_upgrade.conf").write_text(
        "map $http_upgrade $connection_upgrade {\n    default upgrade;\n    ''      close;\n}\n"
    )
    site = Path("/etc/nginx/sites-available/deizzen-stack.conf")
    site.parent.mkdir(parents=True, exist_ok=True)
    site.write_text(NGINX_SITE_TPL.format(domain=args.domain,
                                          server_name_extra=" _" if getattr(args, "self_signed", False) else "",
                                          vless_port=args.vless_port, vmess_port=args.vmess_port,
                                          trojan_port=args.trojan_port))
    enabled = Path("/etc/nginx/sites-enabled")
    enabled.mkdir(parents=True, exist_ok=True)
    link = enabled / "deizzen-stack.conf"
    if link.is_symlink() or link.exists(): link.unlink()
    link.symlink_to(site)
    dflt = enabled / "default"
    if dflt.is_symlink() or dflt.exists():
        dflt.unlink()
        info("removed nginx default site")
    _disable_nginx_listen80_configs()
    remaining = _nginx_listen80_configs()
    if remaining:
        fail("nginx port-80 configs remain enabled: " + ", ".join(map(str, remaining)))
        sys.exit(1)
    rc, _, err = run(["nginx", "-t"])
    if rc != 0:
        fail(f"nginx config invalid: {err[-400:]}")
        sys.exit(1)
    ok("nginx config validated")


def free_port_80_for_cert():
    _disable_nginx_listen80_configs()
    _, relay_state, _ = run(["systemctl", "is-active", "deizzen-ssh-http.service"])
    relay_was_active = relay_state.strip() == "active"
    if relay_was_active:
        rc, _, err = run(["systemctl", "stop", "deizzen-ssh-http.service"])
        if rc != 0:
            fail(f"could not stop deizzen-ssh-http before Certbot: {err}")
            sys.exit(1)
    run(["systemctl", "stop", "nginx"])
    time.sleep(1)
    _, out, _ = run(["ss", "-tlnp"])
    if re.search(r":80\s", out):
        fail("port 80 still in use by something — cannot proceed")
        for line in out.splitlines():
            if ":80" in line: fail(f"  {line.strip()}")
        if relay_was_active:
            run(["systemctl", "start", "deizzen-ssh-http.service"])
        sys.exit(1)
    ok("port 80 is free for certbot")
    return relay_was_active


def start_nginx_and_verify():
    remaining = _nginx_listen80_configs()
    if remaining:
        fail("nginx port-80 configs remain before start: " + ", ".join(map(str, remaining)))
        sys.exit(1)
    run(["systemctl", "enable", "nginx"])
    run(["systemctl", "restart", "nginx"])
    time.sleep(1)
    _, active, _ = run(["systemctl", "is-active", "nginx"])
    _, listeners, _ = run(["ss", "-tlnp"])
    if active.strip() != "active" or not re.search(r":443\s", listeners):
        fail("nginx failed to start or has no 443 listener")
        _, journal, _ = run(["journalctl", "-u", "nginx", "-n", "20", "--no-pager"])
        print(journal)
        sys.exit(1)
    ok("nginx active and listening on 443")

def obtain_certificate(domain, email):
    live = Path(f"/etc/letsencrypt/live/{domain}")
    if (live / "fullchain.pem").exists():
        info(f"certificate already exists for {domain}")
        return
    info(f"requesting Let's Encrypt certificate for {domain}")
    rc, tail = run_live([
        "certbot", "certonly", "--standalone",
        "-d", domain,
        "--email", email,
        "--agree-tos", "--non-interactive", "--no-eff-email",
    ], timeout=300)
    if rc != 0:
        fail(f"certbot failed:\n{tail[-800:]}")
        sys.exit(1)
    if not (live / "fullchain.pem").exists():
        fail("certbot succeeded but fullchain.pem not found")
        sys.exit(1)
    ok(f"certificate issued ({live})")


def create_self_signed_certificate(domain, ip):
    live = Path(f"/etc/letsencrypt/live/{domain}")
    fullchain, privkey = live / "fullchain.pem", live / "privkey.pem"
    warn("SELF-SIGNED TEST CERTIFICATE ONLY: clients must enable allow-insecure / skip TLS verification; use a real domain and Certbot certificate for production.")
    if fullchain.exists() and privkey.exists():
        info(f"reusing existing certificate for {domain}")
        return
    live.mkdir(parents=True, exist_ok=True)
    san = f"DNS:{domain},IP:{ip},IP:127.0.0.1"
    with tempfile.TemporaryDirectory(prefix="deizzen-cert-") as tmp:
        staged_cert, staged_key = Path(tmp) / "fullchain.pem", Path(tmp) / "privkey.pem"
        rc, out, err = run(["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048",
                            "-days", "365", "-keyout", str(staged_key), "-out", str(staged_cert),
                            "-subj", f"/CN={domain}", "-addext", f"subjectAltName={san}"], timeout=90)
        if rc != 0 or not staged_cert.exists() or not staged_key.exists():
            fail(f"self-signed certificate generation failed: {(err or out)[-500:]}")
            sys.exit(1)
        shutil.copy2(staged_key, privkey)
        shutil.copy2(staged_cert, fullchain)
    os.chmod(privkey, 0o600)
    os.chmod(fullchain, 0o644)
    ok(f"self-signed TLS certificate created ({live})")


def write_renewal_hooks():
    pre = Path("/etc/letsencrypt/renewal-hooks/pre/stop-deizzen-ssh-http.sh")
    post = Path("/etc/letsencrypt/renewal-hooks/post/start-deizzen-ssh-http.sh")
    pre.parent.mkdir(parents=True, exist_ok=True)
    post.parent.mkdir(parents=True, exist_ok=True)
    pre.write_text("#!/bin/bash\nsystemctl is-active --quiet deizzen-ssh-http && systemctl stop deizzen-ssh-http || true\n")
    post.write_text("#!/bin/bash\nsystemctl start deizzen-ssh-http || true\n")
    os.chmod(pre, 0o755)
    os.chmod(post, 0o755)
    ok("renewal hooks installed")

def write_ssh_http_unit(args):
    unit = Path("/etc/systemd/system/deizzen-ssh-http.service")
    unit.write_text(f"""[Unit]
Description=Deizzen SSH-HTTP service (port {args.ssh_ws_port})
After=network-online.target ssh.service
Wants=network-online.target

[Service]
Type=simple
# The relay reads the root-only SQLite database for per-tunnel speed limits.
User=root
Group=root
ExecStart=/usr/bin/python3 {OPT}/lib/stack/ssh_http.py --host 0.0.0.0 --port {args.ssh_ws_port} --target-host 127.0.0.1 --target-port 22
Restart=on-failure
RestartSec=2s
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictSUIDSGID=true
LockPersonality=true
RestrictAddressFamilies=AF_INET AF_INET6
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
AmbientCapabilities=CAP_NET_BIND_SERVICE

[Install]
WantedBy=multi-user.target
""")
    run(["systemctl", "daemon-reload"])
    ok("deizzen-ssh-http.service unit written")

def start_ssh_http_and_verify(args):
    run(["systemctl", "enable", "deizzen-ssh-http"])
    run(["systemctl", "restart", "deizzen-ssh-http"])
    time.sleep(1.5)
    rc, out, _ = run(["systemctl", "is-active", "deizzen-ssh-http"])
    if out.strip() != "active":
        rc2, out2, _ = run(["journalctl", "-u", "deizzen-ssh-http", "-n", "20", "--no-pager"])
        fail("deizzen-ssh-http failed to start")
        print(out2[-600:])
        sys.exit(1)
    ok("deizzen-ssh-http active")
    rc, out, _ = run(["ss", "-tlnp"])
    if f":{args.ssh_ws_port} " in out or f":{args.ssh_ws_port}\t" in out:
        ok(f"port {args.ssh_ws_port} listening")
    else:
        fail(f"port {args.ssh_ws_port} NOT listening")
        sys.exit(1)

def copy_repo(source):
    src = Path(source).resolve()
    if not (src / "lib" / "stack").is_dir():
        fail(f"{src} doesn't look like the deizzen-stack repo")
        sys.exit(1)
    if src == OPT:
        info("already at /opt/deizzen-stack")
        return
    def ignore(d, files):
        return [f for f in files if f == "__pycache__" or f.endswith(".pyc") or f == ".git"]
    for sub in ("lib", "bin", "tests", "docs", "systemd"):
        sp = src / sub
        if sp.exists():
            dp = OPT / sub
            if dp.exists():
                shutil.rmtree(dp)
            shutil.copytree(sp, dp, ignore=ignore)
    for f in ("README.md", "LICENSE", ".gitignore"):
        sf = src / f
        if sf.exists():
            shutil.copy2(sf, OPT / f)
    menu = OPT / "bin" / "menu"
    if menu.exists():
        os.chmod(menu, 0o755)
    ok(f"repo copied to {OPT}")

def install_menu_launcher():
    src = OPT / "bin" / "menu"
    if not src.exists():
        fail(f"{src} not found")
        sys.exit(1)
    os.chmod(src, 0o755)
    dst = Path("/usr/local/bin/menu")
    if dst.is_symlink() or dst.exists():
        dst.unlink()
    dst.symlink_to(src)
    ok(f"/usr/local/bin/menu → {src}")

def write_expiry_units():
    """Install systemd service + timer for the expiry worker."""
    svc = Path("/etc/systemd/system/deizzen-stack-expiry.service")
    tmr = Path("/etc/systemd/system/deizzen-stack-expiry.timer")
    svc.write_text("""[Unit]
Description=Deizzen Stack expiry worker
After=network.target

[Service]
Type=oneshot
User=root
ExecStart=/usr/bin/python3 /opt/deizzen-stack/lib/stack/expiry_worker.py
StandardOutput=journal
StandardError=journal
""")
    tmr.write_text("""[Unit]
Description=Deizzen Stack expiry timer (every 15 min)

[Timer]
OnCalendar=*:0/15
Persistent=true
RandomizedDelaySec=60

[Install]
WantedBy=timers.target
""")
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", "--now", "deizzen-stack-expiry.timer"])
    rc, out, _ = run(["systemctl", "is-active", "deizzen-stack-expiry.timer"])
    if out.strip() == "active":
        ok("expiry timer active (every 15 min)")
    else:
        warn(f"expiry timer not active: {out.strip()}")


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

# Legacy minute timers: superseded by the single usage service. They are
# disabled (never run alongside it) so Xray counters are reset by exactly
# one collector (Phase 2 item 10).
LEGACY_USAGE_UNITS = (
    "deizzen-stack-bandwidth.timer",
    "deizzen-stack-bandwidth.service",
    "deizzen-stack-ssh-usage.timer",
    "deizzen-stack-ssh-usage.service",
)


def write_usage_units():
    """Install the single coordinated 5-second usage collector service.

    Disables the legacy bandwidth/SSH-usage minute timers first so bytes
    can never be collected (and Xray counters reset) by two collectors.
    """
    for unit in LEGACY_USAGE_UNITS:
        run(["systemctl", "disable", "--now", unit])
    svc = Path("/etc/systemd/system/deizzen-stack-usage.service")
    svc.write_text(USAGE_SERVICE_CONTENT)
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", "--now", "deizzen-stack-usage.service"])
    rc, out, _ = run(["systemctl", "is-active", "deizzen-stack-usage.service"])
    if out.strip() == "active":
        ok("usage collector active (every 5 seconds, single collector)")
    else:
        warn(f"usage collector not active: {out.strip()}")


def write_bandwidth_units():
    """Back-compat alias: bandwidth is now part of the usage service."""
    write_usage_units()


USERS_SYNC_SERVICE_FALLBACK = """[Unit]
Description=Save/restore Deizzen bot users
After=network-online.target
Wants=network-online.target
ConditionPathExists=/etc/deizzen-stack/bot.env

[Service]
Type=oneshot
User=root
ExecStart=/usr/bin/python3 /usr/local/bin/deizzen-users-sync
StandardOutput=journal
StandardError=journal
"""
USERS_SYNC_TIMER_FALLBACK = """[Unit]
Description=Sync Deizzen bot users every 2 minutes

[Timer]
OnBootSec=1min
OnUnitActiveSec=2min
Unit=deizzen-users-sync.service

[Install]
WantedBy=timers.target
"""


def _bot_is_configured(env_path=None):
    """True only when bot.env has non-empty BOT_TOKEN and ADMIN_ID."""
    try:
        _lib = str(Path(__file__).resolve().parent.parent)
        if _lib not in sys.path:
            sys.path.insert(0, _lib)
        from stack.telegram_bot import bot_configured
        return bool(bot_configured(env_path or os.environ.get("DEIZZEN_BOT_ENV") or None))
    except Exception:
        return False


def _scrub_sync_secret(text):
    try:
        _lib = str(Path(__file__).resolve().parent.parent)
        if _lib not in sys.path:
            sys.path.insert(0, _lib)
        from stack.users_sync import scrub_secret
        return scrub_secret(text)
    except Exception:
        return str(text or "")[-300:]


def _find_users_sync_script(source=None):
    candidates = []
    if source:
        candidates.append(Path(source) / "lib" / "stack" / "users_sync.py")
    candidates.append(Path(__file__).resolve().parent / "users_sync.py")
    candidates.append(OPT / "lib" / "stack" / "users_sync.py")
    for path in candidates:
        if path.is_file():
            return path
    return None


def _systemd_text(name, fallback, source=None):
    roots = []
    if source:
        roots.append(Path(source))
    roots.extend((Path(__file__).resolve().parents[2], OPT))
    for root in roots:
        try:
            return (root / "systemd" / name).read_text(encoding="utf-8")
        except OSError:
            continue
    return fallback


def _atomic_install(dest, text, mode):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.tmp.{os.getpid()}")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, dest)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def write_users_sync_units(source=None, systemd_dir=None, bin_path=None, env_path=None):
    """Install the user-list sync script, service and timer.

    The timer is enabled only when bot.env has BOT_TOKEN and ADMIN_ID. The
    pinned backup restore runs synchronously before the bot may be started.
    Returns a status dict; never raises on a normal sync failure.
    """
    dest_dir = Path(systemd_dir) if systemd_dir else SYSTEMD_DIR
    dest_bin = Path(bin_path) if bin_path else USERS_SYNC_BIN
    status = {"configured": False, "ready": False, "restored": False,
              "sync_ok": False, "timer_enabled": False}
    script = _find_users_sync_script(source)
    if script is None:
        warn("users sync script not found — user backup not installed")
        return status
    try:
        _atomic_install(dest_bin, script.read_text(encoding="utf-8"), 0o700)
        _atomic_install(dest_dir / "deizzen-users-sync.service",
                        _systemd_text("deizzen-users-sync.service",
                                      USERS_SYNC_SERVICE_FALLBACK, source), 0o644)
        _atomic_install(dest_dir / "deizzen-users-sync.timer",
                        _systemd_text("deizzen-users-sync.timer",
                                      USERS_SYNC_TIMER_FALLBACK, source), 0o644)
    except OSError as e:
        warn(f"users sync files not installed: {e}")
        return status
    ok("users sync script, service and timer installed")
    run(["systemctl", "daemon-reload"])
    configured = _bot_is_configured(env_path)
    status["configured"] = configured
    if not configured:
        run(["systemctl", "disable", "--now", "deizzen-users-sync.timer"])
        info("users sync timer disabled (set BOT_TOKEN and ADMIN_ID in /etc/deizzen-stack/bot.env to enable)")
        status["ready"] = True
        return status
    py = "/usr/bin/python3"
    # 1) Restore first. On failure, do not enable the timer or start the bot;
    # the sync script leaves the existing pinned backup untouched.
    rc, out, err = run([py, str(dest_bin), "--restore-only"], timeout=120)
    if rc != 0:
        detail = _scrub_sync_secret((err or out or "").strip())[-300:]
        fail("users sync restore failed — bot not started; existing pinned backup was left untouched"
             + (f": {detail}" if detail else ""))
        return status
    status["restored"] = True
    status["ready"] = True
    # 2) Save current users (best effort; the timer retries a save failure).
    rc, out, err = run([py, str(dest_bin)], timeout=180)
    if rc == 0:
        status["sync_ok"] = True
        lines = (out or "").strip().splitlines()
        ok("users sync ready" + (f" ({lines[-1]})" if lines else ""))
    else:
        detail = _scrub_sync_secret((err or out or "").strip())[-300:]
        warn("users sync save failed; the timer will retry" + (f": {detail}" if detail else ""))
    # 3) Enable the timer only after the restore gate passed.
    rc, _out, err = run(["systemctl", "enable", "--now", "deizzen-users-sync.timer"])
    if rc == 0:
        _rc, active, _err = run(["systemctl", "is-active", "deizzen-users-sync.timer"])
        status["timer_enabled"] = active.strip() == "active"
        if status["timer_enabled"]:
            ok("users sync timer active (every 2 minutes)")
        else:
            warn(f"users sync timer not active: {active.strip() or 'unknown'}")
    else:
        warn(f"users sync timer not enabled: {err or 'systemctl failed'}")
    return status


def write_bot_unit(users_sync_ready=True, systemd_dir=None, env_path=None):
    """Install the Telegram bot service (enabled only when bot.env exists).

    The bot starts only after the pinned users restore has passed.
    """
    svc = Path(systemd_dir or SYSTEMD_DIR) / "deizzen-stack-bot.service"
    try:
        svc.write_text("""[Unit]
Description=Deizzen Stack Telegram bot (admin-only account creation)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
Environment=PYTHONPATH=/opt/deizzen-stack/lib
ExecStartPre=/usr/bin/python3 /usr/local/bin/deizzen-users-sync --restore-only --ensure-timer
ExecStart=/usr/bin/python3 -m stack.telegram_bot
Restart=on-failure
RestartSec=5s
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
""")
    except OSError as e:
        warn(f"telegram bot unit not written: {e}")
        return
    run(["systemctl", "daemon-reload"])
    configured = _bot_is_configured(env_path)
    if configured and users_sync_ready:
        run(["systemctl", "enable", "--now", "deizzen-stack-bot.service"])
        ok("telegram bot service active (deizzen-stack-bot)")
    elif configured:
        warn("telegram bot not started because the users restore did not finish")
    else:
        info("telegram bot unit installed but not started (set /etc/deizzen-stack/bot.env to enable)")


def write_ssh_usage_units():
    """Back-compat alias: SSH usage is now part of the usage service."""
    write_usage_units()


SPEED_WEB_UNIT_FALLBACK = """[Unit]
Description=Deizzen Stack live speed test page (read-only, local only)
After=network.target

[Service]
Type=simple
User=root
Group=root
Environment=PYTHONPATH=/opt/deizzen-stack/lib
ExecStart=/usr/bin/python3 -m stack.speed_web --host 127.0.0.1 --port 10086
ExecStartPre=/usr/bin/python3 -m stack.speed_web --cleanup
Restart=on-failure
RestartSec=2s
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictSUIDSGID=true
LockPersonality=true
RestrictAddressFamilies=AF_INET AF_INET6
ReadWritePaths=/var/lib/deizzen-stack

[Install]
WantedBy=multi-user.target
"""


def install_ookla_cli_pinned():
    """Install or refresh the pinned official Ookla Speedtest CLI.

    Uses Ookla's apt repository where it has this OS, otherwise Ookla's
    pinned release archive (SHA-256 checked). The unofficial sivel
    speedtest-cli is never installed. Never raises on a normal failure.
    """
    _lib = str(Path(__file__).resolve().parent.parent)
    if _lib not in sys.path:
        sys.path.insert(0, _lib)
    try:
        from stack import ookla
    except Exception as exc:
        warn(f"official Ookla CLI check skipped: {exc}")
        return {"ok": False, "detail": str(exc)}
    try:
        result = ookla.install_official(run=run)
    except Exception as exc:
        warn(f"official Ookla CLI install failed: {exc}")
        return {"ok": False, "detail": str(exc)}
    if result.get("ok"):
        ok(f"official Ookla Speedtest CLI ready: {result.get('version') or 'Speedtest by Ookla'} ({result.get('method')})")
    else:
        warn(f"official Ookla Speedtest CLI not installed: {result.get('detail')}")
    return result


def write_speed_web_unit(systemd_dir=None, source=None):
    """Install and start the read-only live speed test page service."""
    dest = Path(systemd_dir or SYSTEMD_DIR) / "deizzen-speed-web.service"
    try:
        dest.write_text(_systemd_text("deizzen-speed-web.service", SPEED_WEB_UNIT_FALLBACK, source))
    except OSError as exc:
        warn(f"speed test live page unit not written: {exc}")
        return False
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", "--now", "deizzen-speed-web.service"])
    _rc, active, _err = run(["systemctl", "is-active", "deizzen-speed-web.service"])
    if active.strip() == "active":
        ok("speed test live page active (127.0.0.1:10086, public /speed/ through nginx)")
        return True
    warn(f"speed test live page not active: {active.strip() or 'unknown'}")
    return False


def verify_deployment(args):
    info("VERIFICATION")
    from selftest import run_selftest
    result = run_selftest(args.domain, protocols=("vless", "vmess", "trojan"),
                          insecure=getattr(args, "self_signed", False), quiet=True)
    for unit, active in result.get("services", {}).items():
        if active: ok(f"service {unit} active")
        else: fail(f"service {unit} inactive — run systemctl status {unit}")
    for port, active in result.get("ports", {}).items():
        if active: ok(f"port {port} listening")
        else: fail(f"port {port} not listening")
    for proto, ws in result.get("websockets", {}).items():
        (ok if ws.get("passed") else fail)(f"LOCAL WS /{proto if proto != 'trojan' else 'trojan-ws'}: {ws.get('detail', '')}")
    for proto, check in result.get("protocols", {}).items():
        (ok if check.get("passed") else fail)(f"LOCAL tunnel {proto}: {check.get('detail', '')}")
    relay = result.get("ssh_relay", {})
    (ok if relay.get("passed") else fail)(f"LOCAL SSH-HTTP CONNECT: {relay.get('detail', '')}")
    all_ok = bool(result.get("passed"))
    domain = args.domain
    cert = Path(f"/etc/letsencrypt/live/{domain}/fullchain.pem")
    key = Path(f"/etc/letsencrypt/live/{domain}/privkey.pem")
    stack_conf = ETC / "stack.conf"
    for label, passed in (("TLS certificate", cert.is_file() and key.is_file()),
                          ("stack.conf", stack_conf.is_file())):
        (ok if passed else fail)(f"{label} {'present' if passed else 'missing'}")
        all_ok = all_ok and passed
    for timer in ("deizzen-stack-expiry.timer",):
        _, active, err = run(["systemctl", "is-active", timer])
        passed = active.strip() == "active"
        (ok if passed else fail)(f"timer {timer} {'active' if passed else 'inactive'}{'' if passed else ' — ' + (err or active).strip()}")
        all_ok = all_ok and passed
    # Users sync timer is required only when bot.env has BOT_TOKEN and ADMIN_ID.
    if _bot_is_configured():
        _, sync_active, _ = run(["systemctl", "is-active", "deizzen-users-sync.timer"])
        passed = sync_active.strip() == "active"
        (ok if passed else fail)(f"timer deizzen-users-sync.timer {'active' if passed else 'inactive — users restore/save did not finish; see rows above'}")
        all_ok = all_ok and passed
    # Phase 2 item 10: the single 5s usage collector REPLACED the legacy
    # bandwidth/ssh-usage minute timers (which are deliberately disabled
    # so Xray counters are reset by exactly one collector). Verify the
    # replacement service — and that the legacy timers stay OFF.
    _, usage_active, _ = run(["systemctl", "is-active", "deizzen-stack-usage.service"])
    passed = usage_active.strip() == "active"
    (ok if passed else fail)(f"usage collector deizzen-stack-usage.service {'active' if passed else 'inactive'}")
    all_ok = all_ok and passed
    for legacy in LEGACY_USAGE_UNITS:
        _, legacy_state, _ = run(["systemctl", "is-active", legacy])
        if legacy_state.strip() == "active":
            fail(f"legacy unit {legacy} is active (must stay disabled — single collector only)")
            all_ok = False
    print(f"LOCAL verify: {'PASS' if all_ok else 'FAIL'}")
    external_ok = True
    for url in (f"https://{args.domain}/vless", f"http://{args.domain}/"):
        _, response, _ = run(["curl", "-k", "-s", "-i", "-N", "--max-time", "3",
                              "-H", "Connection: Upgrade", "-H", "Upgrade: websocket", url])
        if "101 Switching Protocols" not in response:
            external_ok = False
    if external_ok: print("EXTERNAL reachability: PASS")
    else: print("EXTERNAL reachability: WARN — External 443/80 unreachable — if VPS is behind NAT/router forward TCP 443 and 80 to this host; check provider firewall.")
    return all_ok

def print_summary(args, creds, ip, all_ok=True):
    import base64
    dom = args.domain
    print()
    print(f"{CY}══════════════════════════════════════════════════════════{R}")
    title = "DEIZZEN STACK — INSTALL COMPLETE" if all_ok else "INSTALL COMPLETE WITH ERRORS — see FAIL rows above"
    print(f"{CY}  {title}{R}")
    print(f"{CY}══════════════════════════════════════════════════════════{R}")
    print()
    print(f"  {BL}Domain    {R}: {dom}")
    print(f"  {BL}Public IP {R}: {ip}")
    print(f"  {BL}Cert      {R}: /etc/letsencrypt/live/{dom}/")
    print(f"  {BL}Config    {R}: /etc/deizzen-stack/stack.conf")
    print(f"  {BL}Menu CLI  {R}: menu")
    print()
    print(f"  {CY}PROTOCOLS{R}")
    print(f"  {BL}SSH       {R}: {dom}:22")
    print(f"  {BL}SSH-WS    {R}: {dom}:{args.ssh_ws_port}  (CONNECT payload)")
    print(f"  {BL}VLESS     {R}: {dom}:443  path /vless")
    print(f"  {BL}VMess     {R}: {dom}:443  path /vmess")
    print(f"  {BL}Trojan    {R}: {dom}:443  path /trojan-ws")
    print()
    print(f"  {CY}CREDENTIALS{R} ({ETC / 'credentials'})")
    print(f"  VLESS UUID : {creds['vless']}")
    print(f"  VMess UUID : {creds['vmess']}")
    print(f"  Trojan pw  : {creds['trojan']}")
    print()
    print(f"  {CY}SHARE LINKS{R}")
    vless_link = (f"vless://{creds['vless']}@{dom}:443?encryption=none&security=tls"
                  f"&sni={dom}&type=ws&host={dom}&path=%2Fvless#deizzen-vless")
    trojan_link = (f"trojan://{creds['trojan']}@{dom}:443?security=tls&sni={dom}"
                   f"&type=ws&host={dom}&path=%2Ftrojan-ws#deizzen-trojan")
    vmess_cfg = {"v": "2", "ps": "deizzen-vmess", "add": dom, "port": "443",
                 "id": creds["vmess"], "aid": "0", "scy": "auto", "net": "ws",
                 "type": "none", "host": dom, "path": "/vmess", "tls": "tls", "sni": dom}
    vmess_link = "vmess://" + base64.b64encode(json.dumps(vmess_cfg, separators=(",", ":")).encode()).decode()
    print(f"  {vless_link}")
    print(f"  {vmess_link}")
    print(f"  {trojan_link}")
    print()
    print(f"  {CY}NEXT{R}")
    print(f"  • Type `menu` to open the dashboard")
    print(f"  • Cert auto-renewal: certbot.timer (twice daily)")
    print("  • If this VPS is behind a home router/NAT: forward TCP 80 and TCP 443 from your router public IP to this host LAN IP; verify from a phone (mobile data): curl -I http://<domain> and curl -sI https://<domain>.")
    print()

def main():
    p = argparse.ArgumentParser(description="Deizzen Stack installer")
    p.add_argument("--domain")
    p.add_argument("--email")
    p.add_argument("--ssh-ws-port", type=int, default=80)
    p.add_argument("--vless-port", type=int, default=10001)
    p.add_argument("--vmess-port", type=int, default=10002)
    p.add_argument("--trojan-port", type=int, default=10003)
    p.add_argument("--xray-api-port", type=int, default=10085)
    p.add_argument("--payload-builtin-host", default=None, help="builtin Host used in SSH-WS payloads (default: domain)")
    p.add_argument("--source", default=".")
    p.add_argument("--skip-dns-check", action="store_true")
    p.add_argument("--skip-packages", action="store_true")
    p.add_argument("--skip-xray", action="store_true")
    p.add_argument("--skip-cert", action="store_true")
    p.add_argument("--self-signed", "--test-mode", dest="self_signed", action="store_true", help="install with a local self-signed test TLS certificate")
    p.add_argument("--force-if-manual", action="store_true")
    args = p.parse_args()
    # Banner FIRST, flushed: the user must always see that the
    # installer is alive before any prompt or long step.
    print(f"{BL}══════════════════════════════════════════════════════════{R}", flush=True)
    print(f"{BL}  DEIZZEN STACK INSTALLER{R}", flush=True)
    print(f"{BL}══════════════════════════════════════════════════════════{R}", flush=True)
    print(flush=True)
    if args.self_signed and args.skip_cert:
        p.error("--self-signed creates its own test certificate and cannot be combined with --skip-cert")
    try:
        if args.self_signed:
            args.domain = _ask("Server domain", "DEIZZEN_DOMAIN", args.domain or "vps.local", DOMAIN_RE, "a valid hostname such as vps.local")
            args.email = args.email or os.environ.get("DEIZZEN_EMAIL", "test@example.invalid")
        else:
            args.domain = _ask("Server domain", "DEIZZEN_DOMAIN", args.domain, DOMAIN_RE, "a valid hostname (for example, a public DNS name)")
            args.email = _ask("Email for Let's Encrypt", "DEIZZEN_EMAIL", args.email, EMAIL_RE, "a valid email address")
    except (ValueError, EOFError) as exc:
        fail(str(exc))
        return 1

    print()

    existing = detect_existing_setup()
    if existing and not args.force_if_manual:
        print(f"{YL}WARNING{R} — detected existing manual setup:")
        for w in existing:
            print(f"      • {w}")
        print()
        print(f"{YL}Running the installer will overwrite it.{R}")
        print(f"Re-run with {CY}--force-if-manual{R} if you're sure.")
        sys.exit(1)

    if args.self_signed:
        args.skip_dns_check = True
        warn("SELF-SIGNED TEST MODE: DNS and Let's Encrypt checks are skipped; this is not a production TLS setup.")
    info("STEP 1: preflight")
    ip = preflight(args)
    print()
    info("STEP 2: packages")
    if args.skip_packages:
        warn("skipped")
    else:
        apt_install(["nginx", "certbot", "curl", "ufw", "openssl", "python3-pil",
                 "iproute2", "iptables"])
        # Official Ookla CLI only (pinned); the unofficial speedtest-cli is
        # never installed and is removed when found on older installs.
        install_ookla_cli_pinned()
    print()
    info("STEP 3: xray")
    if args.skip_xray:
        warn("skipped")
    else:
        install_xray_if_missing()
    print()
    info("STEP 4: users + dirs")
    setup_dirs()
    ensure_users()
    print()
    info("STEP 5: copy repo")
    copy_repo(args.source)
    install_menu_launcher()
    print()
    info("STEP 6: credentials")
    creds = generate_credentials(args.domain)
    print()
    info("STEP 7: stack.conf")
    write_stack_conf(args, ip)
    print()
    info("STEP 8: xray config")
    write_xray_config(args, creds)
    write_xray_unit()
    start_xray_and_verify(args)
    print()
    info("STEP 9: TLS certificate")
    if args.skip_cert:
        warn("skipped")
    elif args.self_signed:
        create_self_signed_certificate(args.domain, ip)
    else:
        relay_was_active = free_port_80_for_cert()
        try:
            obtain_certificate(args.domain, args.email)
        finally:
            if relay_was_active:
                rc, _, err = run(["systemctl", "start", "deizzen-ssh-http.service"])
                if rc != 0:
                    fail(f"could not restore deizzen-ssh-http after Certbot: {err}")
    print()
    info("STEP 10: nginx site")
    write_nginx_conf(args)
    start_nginx_and_verify()
    print()
    info("STEP 11: deizzen-ssh-http service + live speed test page")
    write_ssh_http_unit(args)
    start_ssh_http_and_verify(args)
    write_speed_web_unit(source=getattr(args, "source", None))
    try:
        # The installer runs as a loose script (not a package), so
        # `stack` is not importable until lib/ is on sys.path. Without
        # this the drop-in was silently skipped on fresh installs.
        _lib = str(Path(__file__).resolve().parent.parent)
        if _lib not in sys.path:
            sys.path.insert(0, _lib)
        from stack.banner import ensure_fast_sshd
        fast = ensure_fast_sshd()
        if fast.get("dropin"):
            ok("fast SSH banner drop-in written (UseDNS no, GSSAPIAuthentication no)")
        else:
            info("fast SSH banner drop-in skipped (no sshd_config.d)")
    except Exception as e:
        info(f"fast SSH banner drop-in skipped: {e}")
    print()
    info("STEP 12: renewal hooks + expiry/bandwidth/SSH usage timers")
    write_renewal_hooks()
    write_expiry_units()
    write_bandwidth_units()
    write_ssh_usage_units()
    users_sync = write_users_sync_units(args.source)
    write_bot_unit(users_sync_ready=bool(users_sync.get("ready")))
    print()
    info("STEP 13: ufw")
    configure_ufw_safely()
    print()
    info("STEP 14: verify")
    all_ok = verify_deployment(args)
    print()
    print_summary(args, creds, ip, all_ok)
    return 0 if all_ok else 1



def detect_existing_setup():
    warnings = []
    if Path("/etc/nginx/sites-enabled/deizzen-xray.conf").exists():
        warnings.append("manual nginx site: /etc/nginx/sites-enabled/deizzen-xray.conf")
    rc, out, _ = run(["systemctl", "is-active"])
    if out.strip() == "active":
        warnings.append("legacy service active (owns port 80)")
    return warnings

if __name__ == "__main__":
    sys.exit(main())
