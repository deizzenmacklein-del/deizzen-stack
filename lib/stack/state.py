"""Deizzen Stack configuration loader."""
from pathlib import Path

CONF = Path("/etc/deizzen-stack/stack.conf")

def load():
    out = {}
    if CONF.exists():
        for line in CONF.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out
