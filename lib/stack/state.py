"""Deizzen Stack configuration loader + writer."""
import json
import os
from pathlib import Path

CONF = Path("/etc/deizzen-stack/stack.conf")
_JSON_PREFIX = "__deizzen_json__"


def conf_path():
    env = os.environ.get("DEIZZEN_CONFIG_PATH")
    if env:
        return Path(env)
    return CONF


def _encode_value(value):
    """Keep one KEY=VALUE line per setting, even for multiline messages.

    Single-line values stay readable and unchanged. Values that contain
    newlines or leading/trailing spaces use a JSON marker so the exact text
    survives save/load without cutting ASCII-art indentation.
    """
    text = "" if value is None else str(value)
    if "\n" in text or "\r" in text or text != text.strip():
        return _JSON_PREFIX + json.dumps(text, ensure_ascii=False)
    return text


def _decode_value(value):
    if value.startswith(_JSON_PREFIX):
        try:
            return json.loads(value[len(_JSON_PREFIX):])
        except Exception:
            return value
    return value


def load():
    p = conf_path()
    out = {}
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = _decode_value(v.strip())
    return out


def save(data):
    p = conf_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{k}={_encode_value(data[k])}" for k in sorted(data.keys())]
    p.write_text("\n".join(lines) + "\n")
    try:
        p.chmod(0o600)
    except Exception:
        pass
    return p
