"""Server message / banner — SSH login banner + share-link config name."""
import html as _html
import os
import re
import subprocess
import tempfile
from pathlib import Path

BANNER_FILE = Path("/etc/deizzen-stack/banner.txt")
SSHD_DROPIN = Path("/etc/ssh/sshd_config.d/99-deizzen-banner.conf")
FAST_SSHD_DROPIN = Path("/etc/ssh/sshd_config.d/98-deizzen-fast-ssh.conf")
FAST_SSHD_CONTENT = (
    "# Deizzen Stack: instant SSH banner for SSH-over-HTTP tunnel users.\n"
    "# UseDNS/GSSAPI reverse lookups make sshd wait seconds before it\n"
    "# sends SSH-2.0 — VPN apps then report a premature close / retry.\n"
    "UseDNS no\n"
    "GSSAPIAuthentication no\n"
    "# Retry storms from tunnel apps must never throttle new banners:\n"
    "# the default MaxStartups starts randomly dropping unauthenticated\n"
    "# connections at 10 concurrent, which turns a 1s hiccup into the\n"
    "# 'connection lost, then connects after a long delay' loop.\n"
    "MaxStartups 30:50:100\n"
    "LoginGraceTime 30\n"
    "# Dead connections must not linger (Phase 2 item 9): probe every\n"
    "# 30s and drop the session after 3 unanswered probes (~90s).\n"
    "ClientAliveInterval 30\n"
    "ClientAliveCountMax 3\n"
)
STATE_KEY = "SERVER_MESSAGE"
# OpenSSH sends the pre-auth banner in one SSH packet (256 KiB maximum).
# Never truncate: reject with a clear message when the real limit is crossed.
SSH_BANNER_MAX_BYTES = 256 * 1024
CONFIG_NAME_MAX = 32
DARK_WARN_LUMINANCE = 0.06
LIGHT_WARN_LUMINANCE = 0.82

_NAMED_COLOR_HEX = """
aliceblue f0f8ff, antiquewhite faebd7, aqua 00ffff, aquamarine 7fffd4, azure f0ffff,
beige f5f5dc, bisque ffe4c4, black 000000, blanchedalmond ffebcd, blue 0000ff,
blueviolet 8a2be2, brown a52a2a, burlywood deb887, cadetblue 5f9ea0, chartreuse 7fff00,
chocolate d2691e, coral ff7f50, cornflowerblue 6495ed, cornsilk fff8dc, crimson dc143c,
cyan 00ffff, darkblue 00008b, darkcyan 008b8b, darkgoldenrod b8860b, darkgray a9a9a9,
darkgreen 006400, darkgrey a9a9a9, darkkhaki bdb76b, darkmagenta 8b008b,
darkolivegreen 556b2f, darkorange ff8c00, darkorchid 9932cc, darkred 8b0000,
darksalmon e9967a, darkseagreen 8fbc8f, darkslateblue 483d8b, darkslategray 2f4f4f,
darkslategrey 2f4f4f, darkturquoise 00ced1, darkviolet 9400d3, deeppink ff1493,
deepskyblue 00bfff, dimgray 696969, dimgrey 696969, dodgerblue 1e90ff, firebrick b22222,
floralwhite fffaf0, forestgreen 228b22, fuchsia ff00ff, gainsboro dcdcdc,
ghostwhite f8f8ff, gold ffd700, goldenrod daa520, gray 808080, green 008000,
greenyellow adff2f, grey 808080, honeydew f0fff0, hotpink ff69b4, indianred cd5c5c,
indigo 4b0082, ivory fffff0, khaki f0e68c, lavender e6e6fa, lavenderblush fff0f5,
lawngreen 7cfc00, lemonchiffon fffacd, lightblue add8e6, lightcoral f08080,
lightcyan e0ffff, lightgoldenrodyellow fafad2, lightgray d3d3d3, lightgreen 90ee90,
lightgrey d3d3d3, lightpink ffb6c1, lightsalmon ffa07a, lightseagreen 20b2aa,
lightskyblue 87cefa, lightslategray 778899, lightslategrey 778899,
lightsteelblue b0c4de, lightyellow ffffe0, lime 00ff00, limegreen 32cd32,
linen faf0e6, magenta ff00ff, maroon 800000, mediumaquamarine 66cdaa,
mediumblue 0000cd, mediumorchid ba55d3, mediumpurple 9370db, mediumseagreen 3cb371,
mediumslateblue 7b68ee, mediumspringgreen 00fa9a, mediumturquoise 48d1cc,
mediumvioletred c71585, midnightblue 191970, mintcream f5fffa, mistyrose ffe4e1,
moccasin ffe4b5, navajowhite ffdead, navy 000080, oldlace fdf5e6, olive 808000,
olivedrab 6b8e23, orange ffa500, orangered ff4500, orchid da70d6, palegoldenrod eee8aa,
palegreen 98fb98, paleturquoise afeeee, palevioletred db7093, papayawhip ffefd5,
peachpuff ffdab9, peru cd853f, pink ffc0cb, plum dda0dd, powderblue b0e0e6,
purple 800080, rebeccapurple 663399, red ff0000, rosybrown bc8f8f, royalblue 4169e1,
saddlebrown 8b4513, salmon fa8072, sandybrown f4a460, seagreen 2e8b57,
seashell fff5ee, sienna a0522d, silver c0c0c0, skyblue 87ceeb, slateblue 6a5acd,
slategray 708090, slategrey 708090, snow fffafa, springgreen 00ff7f,
steelblue 4682b4, tan d2b48c, teal 008080, thistle d8bfd8, tomato ff6347,
turquoise 40e0d0, violet ee82ee, wheat f5deb3, white ffffff, whitesmoke f5f5f5,
yellow ffff00, yellowgreen 9acd32
"""
_NAMED_COLORS = {}
for _entry in _NAMED_COLOR_HEX.replace("\n", "").split(","):
    _bits = _entry.strip().split()
    if len(_bits) == 2:
        _NAMED_COLORS[_bits[0]] = "#" + _bits[1].upper()


def _norm_color(raw):
    """Return #RRGGBB for a CSS colour value, or None when not recognised."""
    if raw is None:
        return None
    value = str(raw).strip().strip("\"'").strip()
    if not value:
        return None
    low = value.lower()
    if low.startswith("#"):
        hex_value = low[1:]
        if len(hex_value) == 3:
            hex_value = "".join(ch * 2 for ch in hex_value)
        elif len(hex_value) == 4:
            hex_value = "".join(ch * 2 for ch in hex_value[:3])
        elif len(hex_value) == 8:
            hex_value = hex_value[:6]
        if len(hex_value) != 6 or any(ch not in "0123456789abcdef" for ch in hex_value):
            return None
        return "#" + hex_value.upper()
    if low.startswith("rgb"):
        match = re.match(r"rgba?\((.*)\)$", low, re.S)
        if not match:
            return None
        parts = [p for p in re.split(r"[\s,/]+", match.group(1).strip()) if p]
        if len(parts) < 3:
            return None
        numbers = []
        try:
            for part in parts[:3]:
                if part.endswith("%"):
                    number = round(float(part[:-1]) * 255 / 100)
                else:
                    number = round(float(part))
                numbers.append(max(0, min(255, int(number))))
        except (TypeError, ValueError):
            return None
        return "#%02X%02X%02X" % tuple(numbers)
    return _NAMED_COLORS.get(low)


def _css_color(style):
    for declaration in re.split(r";(?![^(]*\))", str(style or "")):
        if ":" not in declaration:
            continue
        prop, value = declaration.split(":", 1)
        if prop.strip().lower() == "color":
            color = _norm_color(value)
            if color:
                return color
    return None


_STYLE_ATTR_RE = re.compile(
    r"""style\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I | re.S)
_COLOR_ATTR_RE = re.compile(
    r"""(?<![\w-])color\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I | re.S)


def _first_group(match):
    for group in match.groups():
        if group is not None:
            return group
    return ""


def _attr_color(attrs):
    style_match = _STYLE_ATTR_RE.search(attrs or "")
    if style_match:
        color = _css_color(_first_group(style_match))
        if color:
            return color
    color_match = _COLOR_ATTR_RE.search(attrs or "")
    if color_match:
        color = _norm_color(_first_group(color_match))
        if color:
            return color
    return None


_TAG_RE = re.compile(r"<\s*(/?)\s*(span|font)\b([^>]*)>", re.I | re.S)


def _convert_span_tags(text):
    out = []
    stack = []
    pos = 0
    for match in _TAG_RE.finditer(text):
        out.append(text[pos:match.start()])
        pos = match.end()
        closing = bool(match.group(1))
        tag = match.group(2).lower()
        attrs = match.group(3) or ""
        if tag == "span":
            if not closing:
                color = _attr_color(attrs)
                if color:
                    out.append(f'<font color="{color}">')
                    stack.append("font")
                else:
                    stack.append("span")
            else:
                kind = stack.pop() if stack else "span"
                if kind == "font":
                    out.append("</font>")
        else:  # font tag
            if not closing:
                color = _attr_color(attrs)
                if color:
                    out.append(f'<font color="{color}">')
                    stack.append("font")
                else:
                    out.append(match.group(0))
                    stack.append("raw_font")
            else:
                kind = stack.pop() if stack else "raw_font"
                if kind in ("font", "raw_font"):
                    out.append("</font>")
    out.append(text[pos:])
    return "".join(out)


_BB_INNER_RE = re.compile(
    r"\[color\s*=\s*([^\]\r\n]+?)\]([^\[\]]*?)\[/color\]", re.I | re.S)
_BB_RE = re.compile(r"\[color\s*=\s*([^\]\r\n]+?)\](.*?)\[/color\]", re.I | re.S)


def _bb_repl(match):
    color = _norm_color(match.group(1))
    if not color:
        return match.group(0)
    return f'<font color="{color}">{match.group(2)}</font>'


def _convert_bbcode(text):
    for _ in range(20):
        new_text, count = _BB_INNER_RE.subn(_bb_repl, text)
        if not count or new_text == text:
            break
        text = new_text
    return _BB_RE.sub(_bb_repl, text)


def render_message(message):
    """Turn CSS spans/BBCode colours into <font>, keeping all other text."""
    text = str(message if message is not None else "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _convert_bbcode(text)
    text = _convert_span_tags(text)
    return text


def _luminance(hex_color):
    value = hex_color.lstrip("#")
    channels = []
    for i in (0, 2, 4):
        c = int(value[i:i + 2], 16) / 255.0
        channels.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def color_warnings(message):
    """Warn about colours that are hard to read, without changing them."""
    rendered = render_message(message)
    seen = []
    for color in re.findall(r'<font\s+color\s*=\s*["\']?(#[0-9A-Fa-f]{6})', rendered, re.I):
        color = color.upper()
        if color not in seen:
            seen.append(color)
    warnings = []
    for color in seen:
        lum = _luminance(color)
        if lum <= DARK_WARN_LUMINANCE:
            warnings.append(
                f"Colour {color} is very dark and may be hard to read in dark mode. "
                "It was kept unchanged.")
        elif lum >= LIGHT_WARN_LUMINANCE:
            warnings.append(
                f"Colour {color} is very light and may be hard to read in light mode. "
                "It was kept unchanged.")
    return warnings


def get_message():
    from .state import load
    return load().get(STATE_KEY, "") or ""


def config_name(message=None, limit=CONFIG_NAME_MAX):
    """Short single-line plain text for VLESS/VMess/Trojan config names."""
    raw = get_message() if message is None else str(message or "")
    if not raw:
        return ""
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", raw)
    text = _convert_bbcode(text)
    text = re.sub(r"<[^>]*>", "", text)
    text = re.sub(r"\[/?[a-zA-Z][^\]]*\]", "", text)
    try:
        text = _html.unescape(text)
    except Exception:
        pass
    text = " ".join(text.split())
    text = "".join(ch for ch in text if ch >= " " and ch != "\x7f")
    if len(text) > limit:
        text = text[:limit].rstrip()
    return text


def preview(message=None):
    original = get_message() if message is None else str(message if message is not None else "")
    rendered = render_message(original)
    return {
        "message": original,
        "rendered": rendered,
        "warnings": color_warnings(original),
        "bytes": len(rendered.encode("utf-8")),
        "lines": len(original.splitlines()),
        "limit_bytes": SSH_BANNER_MAX_BYTES,
    }


def load_message_file(path):
    p = Path(path).expanduser()
    try:
        raw = p.read_bytes()
    except FileNotFoundError:
        raise ValueError(f"message file not found: {p}")
    except OSError as exc:
        raise ValueError(f"could not read message file {p}: {exc}")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"message file must be UTF-8 text: {exc}")


def _run(cmd, timeout=5):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)


def _ssh_writable():
    return Path("/etc/ssh/sshd_config.d").is_dir()


def ensure_fast_sshd():
    """Install the Deizzen fast-sshd drop-in and reload sshd (safe, idempotent).

    Returns a dict: {"dropin": path|None, "reloaded": bool, "skipped": bool}.
    Never raises — a VPS without sshd_config.d simply skips this step.
    """
    results = {"dropin": None, "reloaded": False, "skipped": True}
    if not _ssh_writable():
        return results
    old_dropin = FAST_SSHD_DROPIN.read_bytes() if FAST_SSHD_DROPIN.exists() else None
    try:
        _atomic_write(FAST_SSHD_DROPIN, FAST_SSHD_CONTENT.encode("utf-8"))
        results["dropin"] = str(FAST_SSHD_DROPIN)
        results["skipped"] = False
        rc, _, _ = _run(["systemctl", "is-active", "ssh"])
        if rc == 0:
            valid, detail = _sshd_validate()
            results["validated"] = valid
            if not valid:
                _restore_path(FAST_SSHD_DROPIN, old_dropin)
                results["restored"] = True
                results["error"] = (
                    "sshd config validation failed; previous fast-ssh drop-in restored: "
                    + (detail or "sshd -t failed"))
                return results
            rc2, _, err2 = _run(["systemctl", "reload", "ssh"])
            results["reloaded"] = rc2 == 0
            if rc2 != 0 and err2:
                results["error"] = err2
    except Exception as e:
        try:
            _restore_path(FAST_SSHD_DROPIN, old_dropin)
            results["restored"] = True
        except Exception:
            pass
        results["error"] = str(e)
    return results


def _atomic_write(path, data, mode=0o644):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".deizzen-banner-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _restore_path(path, old_bytes):
    path = Path(path)
    if old_bytes is None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    else:
        _atomic_write(path, old_bytes)


def _sshd_validate():
    rc, out, err = _run(["sshd", "-t"])
    if rc != 0 and ("no such file" in err.lower() or "not found" in err.lower()) and not out:
        rc, out, err = _run(["/usr/sbin/sshd", "-t"])
    return rc == 0, (err or out).strip()


def _reload_sshd():
    for service in ("ssh", "sshd"):
        rc, _, _ = _run(["systemctl", "is-active", service])
        if rc == 0:
            rc2, out, err = _run(["systemctl", "reload", service])
            return {"service": service, "reloaded": rc2 == 0,
                    "detail": (err or out).strip()}
    return {"service": None, "reloaded": False, "detail": "sshd service not active"}


def _apply_ssh(msg):
    results = {"banner_file": None, "sshd_dropin": None, "reloaded": False,
               "validated": False, "restored": False, "skipped": True}
    if not _ssh_writable():
        return results
    old_banner = BANNER_FILE.read_bytes() if BANNER_FILE.exists() else None
    old_dropin = SSHD_DROPIN.read_bytes() if SSHD_DROPIN.exists() else None

    def restore():
        _restore_path(BANNER_FILE, old_banner)
        _restore_path(SSHD_DROPIN, old_dropin)
        results["restored"] = True

    try:
        if msg:
            body = msg if msg.endswith("\n") else msg + "\n"
            _atomic_write(BANNER_FILE, body.encode("utf-8"))
            results["banner_file"] = str(BANNER_FILE)
            _atomic_write(SSHD_DROPIN, f"Banner {BANNER_FILE}\n".encode("utf-8"))
            results["sshd_dropin"] = str(SSHD_DROPIN)
        else:
            try:
                BANNER_FILE.unlink()
            except FileNotFoundError:
                pass
            try:
                SSHD_DROPIN.unlink()
            except FileNotFoundError:
                pass
        results["skipped"] = False
        valid, detail = _sshd_validate()
        results["validated"] = valid
        if not valid:
            restore()
            results["error"] = (
                "sshd config validation failed; previous banner restored: "
                + (detail or "sshd -t failed"))
            return results
        reload_info = _reload_sshd()
        results["reloaded"] = bool(reload_info.get("reloaded"))
        results["service"] = reload_info.get("service")
        if reload_info.get("detail") and not results["reloaded"]:
            results["reload_detail"] = reload_info["detail"]
    except Exception as exc:
        restore()
        results["error"] = f"could not apply server message; previous banner restored: {exc}"
    return results


def _check_size(rendered):
    size = len(rendered.encode("utf-8"))
    if size > SSH_BANNER_MAX_BYTES:
        raise ValueError(
            f"Server message is {size} bytes. OpenSSH sends the login banner in one "
            f"SSH packet, with a real limit of {SSH_BANNER_MAX_BYTES} bytes (256 KiB). "
            "Nothing was saved or truncated.")
    return size


def set_message(msg):
    from .state import load, save
    if msg is None:
        msg = ""
    if not isinstance(msg, str):
        msg = str(msg)
    if not msg.strip():
        raise ValueError("message cannot be empty (use clear_message)")
    rendered = render_message(msg)
    size = _check_size(rendered)
    previous = load()
    ssh = _apply_ssh(rendered)
    result = {
        "message": msg,
        "rendered": rendered,
        "warnings": color_warnings(msg),
        "ssh": ssh,
        "bytes": size,
        "saved": not bool(ssh.get("error")),
    }
    if ssh.get("error"):
        # _apply_ssh restored the old banner/drop-in; keep the old saved text too.
        return result
    data = dict(previous)
    data[STATE_KEY] = msg
    try:
        save(data)
    except Exception as exc:
        # Put the old SSH banner back if saving the original failed.
        old_msg = previous.get(STATE_KEY, "")
        _apply_ssh(render_message(old_msg) if old_msg else "")
        result["saved"] = False
        result["ssh"] = {"error": f"could not save server message: {exc}", "restored": True}
    return result


def edit_message(new_msg):
    """Replace the current message, keeping edit separate for menus/CLI."""
    return set_message(new_msg)


def clear_message():
    from .state import load, save
    previous = load()
    ssh = _apply_ssh("")
    if ssh.get("error"):
        return {"cleared": False, "ssh": ssh}
    data = dict(previous)
    data.pop(STATE_KEY, None)
    save(data)
    return {"cleared": True, "ssh": ssh}
