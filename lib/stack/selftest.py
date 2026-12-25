#!/usr/bin/env python3
"""End-to-end local tunnel checks for Deizzen Stack."""
import argparse
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

ETC = Path("/etc/deizzen-stack")
XRAY_CONFIG = Path("/usr/local/etc/xray/config.json")
XRAY_BIN = "/usr/local/bin/xray"
PROTOCOLS = ("vless", "vmess", "trojan")
PORTS = {"nginx": 443, "relay": 80, "vless": 10001, "vmess": 10002,
         "trojan": 10003, "xray-api": 10085}
PATHS = {"vless": "/vless", "vmess": "/vmess", "trojan": "/trojan-ws"}


def _command(args, timeout=8):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode(errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode(errors="replace")
        return 124, stdout.strip(), stderr.strip() or str(exc)
    except OSError as exc:
        return 1, "", str(exc)


def _read_domain(domain):
    if domain:
        return domain
    conf = ETC / "stack.conf"
    if not conf.exists():
        return None
    try:
        lines = conf.read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        if line.strip().startswith("DOMAIN="):
            return line.split("=", 1)[1].strip()
    return None


def _valid_ipv4(value):
    try:
        return str(ipaddress.IPv4Address(value.strip()))
    except (ipaddress.AddressValueError, AttributeError):
        return None


def _public_ipv4():
    _, out, _ = _command(["curl", "-4", "-fsS", "--max-time", "5", "https://ifconfig.me"], timeout=7)
    ip = _valid_ipv4(out)
    if ip:
        return ip, "public"
    _, out, _ = _command(["hostname", "-I"], timeout=4)
    for candidate in out.split():
        ip = _valid_ipv4(candidate)
        if ip:
            return ip, "host"
    return None, "unknown"


def _active_service(unit):
    rc, out, _ = _command(["systemctl", "is-active", unit], timeout=4)
    return rc == 0 and out == "active"


def _port_open(port, host="127.0.0.1", timeout=1):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _protocol_config(proto, domain, credential, email, local_port, insecure):
    if proto == "vless":
        settings = {"address": "127.0.0.1", "port": 443, "id": credential,
                    "encryption": "none", "flow": "", "email": email}
    elif proto == "vmess":
        settings = {"address": "127.0.0.1", "port": 443, "id": credential,
                    "security": "auto", "email": email}
    else:
        settings = {"address": "127.0.0.1", "port": 443,
                    "password": credential, "email": email}
    outbound = {"protocol": proto, "settings": settings,
                "streamSettings": {"network": "ws", "security": "tls",
                    "tlsSettings": {"serverName": domain, "allowInsecure": bool(insecure)},
                    "wsSettings": {"path": PATHS[proto], "headers": {"Host": domain}}},
                "tag": "proxy"}
    return {"log": {"loglevel": "warning"},
            "inbounds": [{"listen": "127.0.0.1", "port": local_port,
                           "protocol": "socks", "settings": {"auth": "noauth", "udp": False},
                           "tag": "socks-in"}],
            "outbounds": [outbound],
            "routing": {"rules": [{"type": "field", "inboundTag": ["socks-in"], "outboundTag": "proxy"}]}}


def _credentials(proto, domain):
    inbound_cfg = {}
    try:
        inbound_cfg = json.loads(XRAY_CONFIG.read_text())
    except (OSError, ValueError):
        pass
    inbound = next((i for i in inbound_cfg.get("inbounds", []) if i.get("protocol") == proto), {})
    clients = inbound.get("settings", {}).get("clients", [])
    expected_email = f"default@{domain}"
    client = next((c for c in clients if c.get("email") == expected_email), clients[0] if clients else {})
    credfile = ETC / "credentials" / f"{proto}.txt"
    try:
        credential = credfile.read_text().strip() if credfile.exists() else ""
    except OSError:
        credential = ""
    key = "password" if proto == "trojan" else "id"
    credential = credential or client.get(key, "")
    email = client.get("email", expected_email)
    return credential, email


def _wait_for_port(port, process, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False, f"Xray client exited early (code {process.returncode})"
        if _port_open(port, timeout=0.25):
            return True, ""
        time.sleep(0.15)
    return False, f"local SOCKS listener 127.0.0.1:{port} did not start"


def _tunneled_ip(port, insecure, timeout):
    base = ["curl", "-4", "-fsS", "--noproxy", "", "--max-time", str(min(10, timeout)),
            "--socks5-hostname", f"127.0.0.1:{port}", "http://ifconfig.me/ip"]
    rc, out, err = _command(base, timeout=min(12, timeout + 2))
    ip = _valid_ipv4(out)
    if ip:
        return ip, ""
    fallback = ["curl", "-4", "-fsS", "--noproxy", "", "--max-time", str(min(10, timeout)),
                "--socks5-hostname", f"127.0.0.1:{port}"]
    if insecure:
        fallback.append("-k")
    fallback.append("https://api.ipify.org")
    rc, out, err = _command(fallback, timeout=min(12, timeout + 2))
    ip = _valid_ipv4(out)
    return (ip, "") if ip else (None, err or "no valid IP returned through SOCKS proxy")


def _run_protocol(proto, domain, expected_ip, ip_source, insecure, timeout):
    credential, email = _credentials(proto, domain)
    if not credential:
        return {"passed": False, "detail": f"missing {proto} credential in /etc/deizzen-stack/credentials or Xray config"}
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        local_port = sock.getsockname()[1]
    cfg = _protocol_config(proto, domain, credential, email, local_port, insecure)
    with tempfile.TemporaryDirectory(prefix=f"deizzen-selftest-{proto}-") as tmp:
        config_path = Path(tmp) / "client.json"
        config_path.write_text(json.dumps(cfg, indent=2))
        os.chmod(config_path, 0o600)
        try:
            proc = subprocess.Popen([XRAY_BIN, "run", "-config", str(config_path)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            return {"passed": False, "detail": f"could not start Xray client: {exc}"}
        try:
            ready, detail = _wait_for_port(local_port, proc, min(timeout, 10))
            if not ready:
                return {"passed": False, "detail": detail}
            tunneled, detail = _tunneled_ip(local_port, insecure, timeout)
            if not tunneled:
                return {"passed": False, "detail": detail}
            try:
                expected = ipaddress.IPv4Address(expected_ip)
                actual = ipaddress.IPv4Address(tunneled)
            except ipaddress.AddressValueError:
                return {"passed": False, "ip": tunneled, "detail": "invalid address returned through tunnel"}
            if ip_source == "public":
                passed = actual == expected
                detail = (f"egress IP {tunneled} matches VPS public IP" if passed else
                          f"egress IP {tunneled} does not match VPS public IP {expected_ip}")
            else:
                passed = actual.is_global and actual != expected
                detail = (f"reachable public egress IP {tunneled} differs from host address {expected_ip}" if passed else
                          f"egress IP {tunneled} is not a public address distinct from host address {expected_ip}")
            return {"passed": passed, "ip": tunneled, "detail": detail}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)


def _test_ssh_relay(domain, timeout):
    # Allow up to 10s: a slow sshd (reverse-DNS/GSSAPI lookups) can take
    # seconds to send its banner. The detail message says which stage
    # actually stalled so the cause is obvious instead of "timed out".
    # The check uses the universal payload flow every tunnel app
    # accepts: one request -> final 200 + SSH banner. (Sending
    # `100 Continue` first is rejected by strict app parsers, which
    # then report premature close and retry.)
    budget = max(3, min(timeout, 10))
    response = b""
    banner_ms = None
    try:
        with socket.create_connection(("127.0.0.1", PORTS["relay"]), timeout=budget) as sock:
            sock.settimeout(budget)
            request = f"CONNECT any:GET HTTP/1.1\r\nHost: {domain}\r\n\r\n".encode()
            started = time.monotonic()
            sock.sendall(request)
            deadline = time.monotonic() + budget
            while (b"200 OK" not in response or b"SSH-2.0" not in response) and time.monotonic() < deadline:
                try:
                    block = sock.recv(4096)
                except socket.timeout:
                    break
                if not block:
                    break
                response += block
                if banner_ms is None and b"SSH-2.0" in response:
                    banner_ms = round((time.monotonic() - started) * 1000)
    except OSError as exc:
        if b"HTTP/1.1 200" in response:
            return {"passed": False, "detail": "relay returned 200 OK but the SSH banner timed out — "
                    "sshd is delaying its banner (check UseDNS/GSSAPIAuthentication: "
                    "run `menu update` or install /etc/ssh/sshd_config.d/98-deizzen-fast-ssh.conf)"}
        return {"passed": False, "detail": f"SSH relay check failed (is sshd active?): {exc}"}
    passed = b"HTTP/1.1 200" in response and b"SSH-2.0" in response
    if passed:
        detail = f"CONNECT tunnel opened (200 OK) and SSH banner received in {banner_ms} ms"
        if banner_ms is not None and banner_ms > 1000:
            detail += " — banner is SLOW (>1s): tunnel apps may time out and retry; check the fast-sshd drop-in (UseDNS/GSSAPIAuthentication/MaxStartups)"
    elif b"HTTP/1.1 200" in response:
        detail = ("relay returned 200 OK but the SSH banner was slow/absent — "
                  "sshd is delaying its banner (check UseDNS/GSSAPIAuthentication: "
                  "run `menu update` or install /etc/ssh/sshd_config.d/98-deizzen-fast-ssh.conf)")
    elif b"HTTP/1.1 101" in response:
        detail = ("relay still returns 101 Switching Protocols for a CONNECT payload — "
                  "the installed relay is outdated; run `menu update`")
    else:
        detail = "relay did not return HTTP 200; verify deizzen-ssh-http is active and sshd listens on 127.0.0.1:22"
    return {"passed": passed, "detail": detail, "banner_ms": banner_ms}


def _test_websocket(domain, path, insecure):
    args = ["curl", "-sS", "-i", "-N", "--max-time", "3",
            "--resolve", f"{domain}:443:127.0.0.1"]
    if insecure:
        args.append("-k")
    args.extend(["-H", "Connection: Upgrade", "-H", "Upgrade: websocket",
                 "-H", "Sec-WebSocket-Version: 13", "-H", "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==",
                 f"https://{domain}{path}"])
    _, out, err = _command(args, timeout=5)
    passed = bool(re.search(r"HTTP/1\.[01] 101\b", out))
    return {"passed": passed, "detail": "HTTP 101 Switching Protocols" if passed else
            f"expected HTTP 101 on {path}; {err or out[:200] or 'no response'}"}


def run_selftest(domain=None, protocols=PROTOCOLS, insecure=False, timeout=20, quiet=False):
    """Run local end-to-end tunnel checks and return JSON-serializable results."""
    domain = _read_domain(domain)
    try:
        selected = tuple(dict.fromkeys(protocols))
        if selected == ("all",):
            selected = PROTOCOLS
        unknown = sorted(set(selected) - set(PROTOCOLS))
    except TypeError:
        selected, unknown = PROTOCOLS, ["invalid protocol selection"]
    if unknown:
        raise ValueError("unknown protocol(s): " + ", ".join(unknown))
    if not selected:
        raise ValueError("select at least one protocol")
    result = {"domain": domain, "insecure": bool(insecure), "services": {}, "ports": {},
              "websockets": {}, "protocols": {}, "ssh_relay": {}, "passed": False}
    if not domain:
        result["error"] = "domain missing; pass --domain or set DOMAIN in /etc/deizzen-stack/stack.conf"
        for proto in selected:
            result["protocols"][proto] = {"passed": False, "detail": result["error"]}
        result["ssh_relay"] = {"passed": False, "detail": result["error"]}
        if not quiet:
            for proto in selected:
                print(f"FAIL {proto}: {result['error']}")
            print(f"FAIL SSH-HTTP relay: {result['error']}")
            print("SELFTEST FAIL")
        return result
    public_ip, ip_source = _public_ipv4()
    result["public_ip"] = public_ip
    service_units = ("xray", "nginx", "deizzen-ssh-http")
    for unit in service_units:
        result["services"][unit] = _active_service(unit)
    for name, port in PORTS.items():
        result["ports"][str(port)] = _port_open(port)
    not_active = [unit for unit, active in result["services"].items() if not active]
    not_listening = [port for port, active in result["ports"].items() if not active]
    prereq_errors = []
    if not_active:
        prereq_errors.append("inactive services: " + ", ".join(not_active) + "; start with systemctl restart xray nginx deizzen-ssh-http")
    if not_listening:
        prereq_errors.append("ports not listening: " + ", ".join(not_listening) + "; inspect ss -tlnp and the service journals")
    if not public_ip:
        prereq_errors.append("could not determine IPv4; check outbound network and curl/hostname")
    for proto in selected:
        if prereq_errors:
            result["protocols"][proto] = {"passed": False, "detail": "; ".join(prereq_errors)}
            result["websockets"][proto] = {"passed": False, "detail": "; ".join(prereq_errors)}
        else:
            result["websockets"][proto] = _test_websocket(domain, PATHS[proto], insecure)
            try:
                result["protocols"][proto] = _run_protocol(proto, domain, public_ip, ip_source, insecure, timeout)
            except Exception as exc:
                result["protocols"][proto] = {"passed": False, "detail": f"unexpected selftest error: {exc}"}
    if prereq_errors:
        result["ssh_relay"] = {"passed": False, "detail": "; ".join(prereq_errors)}
    else:
        result["ssh_relay"] = _test_ssh_relay(domain, timeout)
    # Telegram bot: optional. Only fail when bot.env is configured but the
    # service is not active — an unconfigured bot must never break selftest.
    bot_ok = True
    bot_detail = "not configured (skipped)"
    try:
        import sys as _sys
        if str(Path(__file__).resolve().parent.parent) not in _sys.path:
            _sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from stack.telegram_bot import bot_configured
        if bot_configured():
            bot_ok = _active_service("deizzen-stack-bot")
            bot_detail = ("configured and active" if bot_ok else
                          "configured but deizzen-stack-bot is NOT active — run: systemctl enable --now deizzen-stack-bot")
    except Exception as exc:
        bot_detail = f"check skipped ({exc})"
    result["telegram_bot"] = {"passed": bot_ok, "detail": bot_detail}
    result["passed"] = (not prereq_errors and all(x["passed"] for x in result["websockets"].values())
                        and all(x["passed"] for x in result["protocols"].values())
                        and result["ssh_relay"].get("passed", False)
                        and bot_ok)
    if not quiet:
        for unit, active in result["services"].items():
            print(f"{'PASS' if active else 'FAIL'} service {unit}" + ("" if active else " (inactive)"))
        for port, active in result["ports"].items():
            print(f"{'PASS' if active else 'FAIL'} port {port}" + ("" if active else " (not listening)"))
        for proto, check in result["protocols"].items():
            ws = result["websockets"][proto]
            print(f"{'PASS' if ws['passed'] else 'FAIL'} WS {PATHS[proto]}: {ws.get('detail', '')}")
            print(f"{'PASS' if check['passed'] else 'FAIL'} {proto}: {check.get('detail', '')}")
        ssh = result["ssh_relay"]
        print(f"{'PASS' if ssh['passed'] else 'FAIL'} SSH-HTTP relay: {ssh.get('detail', '')}")
        bot = result.get("telegram_bot") or {}
        print(f"{'PASS' if bot.get('passed') else 'FAIL'} telegram bot: {bot.get('detail', '')}")
        print(f"SELFTEST {'PASS' if result['passed'] else 'FAIL'}")
    return result


def cli(argv=None):
    parser = argparse.ArgumentParser(prog="menu selftest", description="End-to-end Deizzen tunnel verification")
    parser.add_argument("--domain")
    parser.add_argument("--protocol", choices=("vless", "vmess", "trojan", "all"), default="all")
    parser.add_argument("--insecure", action="store_true", help="allow self-signed TLS certificates (test mode only)")
    parser.add_argument("--json", action="store_true", help="print structured JSON only")
    args = parser.parse_args(argv)
    try:
        result = run_selftest(args.domain, PROTOCOLS if args.protocol == "all" else (args.protocol,),
                              args.insecure, quiet=args.json)
    except ValueError as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(cli())
