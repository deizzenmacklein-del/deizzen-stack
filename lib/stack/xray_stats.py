"""Query Xray stats API for per-user traffic."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

XRAY_BIN = Path("/usr/local/bin/xray")

def _find_xray():
    if XRAY_BIN.exists():
        return str(XRAY_BIN)
    return shutil.which("xray")

def _run(cmd, timeout=15):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except Exception as e:
        return 1, "", str(e)

def _parse_json_stats(data):
    if isinstance(data, dict) and "stat" in data:
        items = data["stat"]
    elif isinstance(data, list):
        items = data
    else:
        return {}
    out = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        name = it.get("name", "")
        try:
            value = int(it.get("value", 0))
        except (ValueError, TypeError):
            continue
        parts = name.split(">>>")
        if len(parts) == 4 and parts[0] == "user" and parts[2] == "traffic":
            email, direction = parts[1], parts[3]
            e = out.setdefault(email, {"uplink": 0, "downlink": 0})
            if direction in ("uplink", "downlink"):
                e[direction] = value
    return out

def _parse_text_stats(output):
    out = {}
    for block in re.findall(r"stat:\s*<\s*(.*?)\s*>", output, re.DOTALL):
        nm = re.search(r'name:\s*"([^"]+)"', block)
        vm = re.search(r"value:\s*(\d+)", block)
        if not nm or not vm:
            continue
        name = nm.group(1)
        value = int(vm.group(1))
        parts = name.split(">>>")
        if len(parts) == 4 and parts[0] == "user" and parts[2] == "traffic":
            email, direction = parts[1], parts[3]
            e = out.setdefault(email, {"uplink": 0, "downlink": 0})
            if direction in ("uplink", "downlink"):
                e[direction] = value
    return out

def parse_stats(output):
    output = (output or "").strip()
    if not output:
        return {}
    try:
        data = json.loads(output)
        return _parse_json_stats(data)
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    return _parse_text_stats(output)


def client_protocols(config_path=None):
    """Map every configured client email to its protocol, including legacy emails.

    Deizzen-created accounts use `name@protocol`, but older/default clients may
    have emails such as `default@example.com`. The inbound config is authoritative
    and attributes those clients without guessing from the email suffix.
    """
    if config_path is None:
        config_path = os.environ.get("DEIZZEN_XRAY_CONFIG", "/usr/local/etc/xray/config.json")
    try:
        config = json.loads(Path(config_path).read_text())
    except (OSError, ValueError, TypeError):
        return {}
    out = {}
    for inbound in config.get("inbounds", []):
        protocol = inbound.get("protocol")
        if protocol not in ("trojan", "vless", "vmess"):
            continue
        clients = inbound.get("settings", {}).get("clients", [])
        for client in clients:
            email = client.get("email")
            if isinstance(email, str) and email:
                out[email] = protocol
    return out


def query_stats(api_address="127.0.0.1:10085", pattern="user>>>", reset=True):
    """Return {email: {'uplink': N, 'downlink': N}}."""
    xray = _find_xray()
    if not xray:
        raise RuntimeError("xray binary not found (expected /usr/local/bin/xray)")
    cmd = [xray, "api", "statsquery",
           f"-server={api_address}", "-pattern", pattern]
    if reset:
        cmd.append("-reset")
    rc, out, err = _run(cmd)
    if rc != 0:
        raise RuntimeError(f"statsquery failed: {(err or out)[:200]}")
    return parse_stats(out)
