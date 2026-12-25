"""Payload configuration + test."""
import argparse, socket, sys
from .state import load, save

def _load_payload_config():
    cfg = load()
    ev = cfg.get("PAYLOAD_EXTRA_VERBS", "")
    ah = cfg.get("PAYLOAD_ALLOWED_HOSTS", "")
    return {
        "extra_verbs": [x.strip() for x in ev.split(",") if x.strip()],
        "allowed_hosts": [x.strip() for x in ah.split(",") if x.strip()],
    }

def _cmd_show(a):
    c = _load_payload_config()
    print(f"  extra_verbs  : {', '.join(c['extra_verbs']) or '(none)'}")
    print(f"  allowed_hosts: {', '.join(c['allowed_hosts']) or '(all allowed)'}")
    print(f"  default_verbs: CONNECT GET POST HEAD PUT DELETE OPTIONS PATCH TRACE")
    return 0

def _cmd_set_verbs(a):
    verbs = [x.strip().upper() for x in a.verbs.split(",") if x.strip()]
    cfg = load(); cfg["PAYLOAD_EXTRA_VERBS"] = ",".join(verbs); save(cfg)
    print(f"  ✅ extra_verbs = {verbs}")
    print(f"  restart required: sudo systemctl restart deizzen-ssh-http")
    return 0

def _cmd_set_hosts(a):
    hosts = [x.strip().lower() for x in a.hosts.split(",") if x.strip()]
    cfg = load(); cfg["PAYLOAD_ALLOWED_HOSTS"] = ",".join(hosts); save(cfg)
    print(f"  ✅ allowed_hosts = {hosts}")
    print(f"  restart required: sudo systemctl restart deizzen-ssh-http")
    return 0

def _cmd_clear(a):
    cfg = load()
    cfg.pop("PAYLOAD_EXTRA_VERBS", None); cfg.pop("PAYLOAD_ALLOWED_HOSTS", None)
    save(cfg)
    print("  ✅ cleared extra_verbs + allowed_hosts")
    print("  restart required: sudo systemctl restart deizzen-ssh-http")
    return 0

def _cmd_test(a):
    host = a.host; port = a.port
    raw = a.payload
    payload = raw.replace("\\r\\n", "\r\n").replace("\\n", "\n").encode()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(3)
        s.connect((host, port))
        s.sendall(payload)
        response = s.recv(2048)
        s.close()
        print(f"  sent {len(payload)} bytes -> {host}:{port}")
        print(f"  got {len(response)} bytes")
        first_line = response.split(b"\r\n", 1)[0] if response else b""
        print(f"  status line: {first_line.decode(errors='replace')}")
        if b"200 OK" in response:
            print("  ✅ 200 OK — tunnel opened (HTTP Custom / Injector style)")
            if b"SSH-2.0" in response:
                print("  ✅ SSH banner received")
        elif b"101" in response:
            print("  ✅ 101 Switching Protocols")
            if b"Sec-WebSocket-Accept" in response:
                print("  ✅ Sec-WebSocket-Accept present")
        else:
            print(f"  ❌ expected 200 OK tunnel or 101 upgrade; response: {response[:200]!r}")
            return 1
        return 0
    except Exception as e:
        print(f"  ❌ {e}"); return 1

def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu payloads")
    sub = p.add_subparsers(dest="subcommand", required=True)

    sub.add_parser("show").set_defaults(func=_cmd_show)

    pv = sub.add_parser("set-verbs")
    pv.add_argument("verbs", help="comma-separated, e.g. FOO,BAR")
    pv.set_defaults(func=_cmd_set_verbs)

    ph = sub.add_parser("set-hosts")
    ph.add_argument("hosts", help="comma-separated hostnames")
    ph.set_defaults(func=_cmd_set_hosts)

    sub.add_parser("clear").set_defaults(func=_cmd_clear)

    pt = sub.add_parser("test")
    pt.add_argument("payload", help="payload string; use \\r\\n for CRLF")
    pt.add_argument("--host", default="127.0.0.1")
    pt.add_argument("--port", type=int, default=80)
    pt.set_defaults(func=_cmd_test)

    args = p.parse_args(argv)
    return args.func(args) or 0
