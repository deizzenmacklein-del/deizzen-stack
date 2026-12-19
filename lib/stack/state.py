"""Deizzen Stack configuration loader + writer."""
import os
from pathlib import Path

CONF = Path("/etc/deizzen-stack/stack.conf")

def conf_path():
    env = os.environ.get("DEIZZEN_CONFIG_PATH")
    if env:
        return Path(env)
    return CONF

def load():
    p = conf_path()
    out = {}
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out

def save(data):
    p = conf_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{k}={data[k]}" for k in sorted(data.keys())]
    p.write_text("\n".join(lines) + "\n")
    try:
        p.chmod(0o600)
    except Exception:
        pass
    return p
