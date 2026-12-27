"""Shared account expiry parsing and terminal receipt helpers."""
from datetime import date, datetime, timedelta, timezone
from . import ui


def parse_expiry(value="30", today=None):
    """Return (days_remaining, expiry_date) for days or a future YYYY-MM-DD."""
    raw = str(value or "30").strip().lower()
    today = today or date.today()
    if raw.endswith(" days"):
        raw = raw[:-5].strip()
    elif raw.endswith("d"):
        raw = raw[:-1].strip()
    try:
        days = int(raw)
    except ValueError:
        try:
            exp = date.fromisoformat(raw)
        except ValueError:
            raise ValueError("expiry must be days, '7d', '30 days', or YYYY-MM-DD")
        days = (exp - today).days
        if days < 1:
            raise ValueError("expiry date must be in the future")
        return days, exp
    if days < 1:
        raise ValueError("days must be >= 1")
    exp = today + timedelta(days=days)
    return days, exp


def expiry_details(expires_at):
    dt = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
    exp_date = dt.date()
    return exp_date.isoformat(), max(0, (exp_date - date.today()).days)


def boxed_receipt(title, fields, width=None, link=None, title_line=None):
    width = width or ui.box_w()
    inner = max(20, width - 4)
    lines = [ui.box_top(width), ui.row(f"{ui.H}{title}{ui.R}", width), ui.divider(width)]
    if title_line:
        lines.append(ui.row(f"{ui.G}{title_line}{ui.R}", width))
    for key, value in fields:
        lines.append(ui.kv("•", key, str(value), width, max(12, len(key)), ui.V))
    if link is not None:
        lines.append(ui.divider(width))
        lines.append(ui.row(f"{ui.H}Share link{ui.R}", width))
        lines.append(ui.divider(width))
        chunk = ""
        for char in link:
            if ui.vlen(chunk + char) > inner:
                lines.append(ui.row(f"{ui.C}{chunk}{ui.R}", width))
                chunk = char
            else:
                chunk += char
        if chunk:
            lines.append(ui.row(f"{ui.C}{chunk}{ui.R}", width))
    lines.append(ui.box_bot(width))
    return lines


def expiry_arg(value):
    """Convert accepted expiry input to days for current account APIs."""
    return parse_expiry(value)[0]


def _strip_ansi(text):
    import re
    return re.sub(r"\033\[[0-9;]*m", "", str(text))


SSH_PAYLOAD_LABELS = ("Payload 1 (Reverse Proxy)", "Payload 2 (WebSocket)")


def ssh_payloads(cfg=None):
    """Return the two SSH payloads as (label, payload) pairs from live config.

    Payload 1 (Reverse Proxy) uses the configured domain and the
    [host_port] placeholder; Payload 2 (WebSocket) uses the configured
    payload host (PAYLOAD_BUILTIN_HOST, or the domain when blank).
    Shared by the terminal receipt and the Telegram bot so they match.
    """
    if cfg is None:
        from . import state
        cfg = state.load()
    host = cfg.get("DOMAIN") or cfg.get("PUBLIC_IP") or "—"
    builtin = cfg.get("PAYLOAD_BUILTIN_HOST") or host
    payload_1 = f"CONNECT {host}:GET HTTP/1.1[crlf]Host: [host_port][crlf][crlf]"
    payload_2 = f"GET / HTTP/1.1[crlf]Host: {builtin}[crlf]Upgrade: websocket[crlf]Connection: Upgrade[crlf][crlf]"
    return list(zip(SSH_PAYLOAD_LABELS, (payload_1, payload_2)))


def ssh_receipt_fields(info, cfg=None, quota_bytes=None):
    """Build the standard SSH account receipt fields from live config + account data.

    Nothing about the server is hardcoded here: host, IP, ports and the
    payload host come from stack.conf (DOMAIN, PUBLIC_IP, SSH_WS_PORT,
    PAYLOAD_BUILTIN_HOST). Username, password, expiry and quota come
    from the account record / DB. Quota is resolved by the caller from
    accounts.quota_bytes (0 = Unlimited) when not passed.
    """
    if cfg is None:
        from . import state
        cfg = state.load()
    host = cfg.get("DOMAIN") or cfg.get("PUBLIC_IP") or "—"
    ip = cfg.get("PUBLIC_IP") or host
    ws_port = cfg.get("SSH_WS_PORT") or "80"
    linux_user = info.get("linux_username") or info.get("username") or "—"
    payload_lines = [value for _label, value in ssh_payloads(cfg)]
    if quota_bytes is None:
        quota_bytes = info.get("quota_bytes") or 0
    try:
        quota_bytes = int(quota_bytes or 0)
    except (TypeError, ValueError):
        quota_bytes = 0
    if quota_bytes and quota_bytes > 0:
        quota_text = f"{quota_bytes / (1024 ** 3):g} GB"
    else:
        quota_text = "Unlimited"
    exp_date, _remaining = expiry_details(info["expires_at"])
    return [
        ("👤", "Username", info.get("username") or "—"),
        ("🔑", "Password", info.get("password") or "—"),
        ("📅", "Expired On", exp_date),
        ("📊", "Bandwidth quota", quota_text),
        ("🌐", "IP Address", ip),
        ("💻", "Host", host),
        ("📡", "SSH-WS", ws_port),
        ("🔐", "SSH", f"{host}:{ws_port}@{linux_user}:{info.get('password') or '—'}"),
        ("📋", "Payload (copy into HTTP Custom)", "\n".join(payload_lines)),
    ]


def ssh_receipt_text(info, cfg=None, quota_bytes=None):
    """Plain-text (ANSI-free) version of the standard SSH receipt, for copy/print."""
    fields = ssh_receipt_fields(info, cfg=cfg, quota_bytes=quota_bytes)
    lines = ["✅ SSH ACCOUNT CREATED"]
    labels = [label for label, _value in ssh_payloads(cfg)]
    for icon, key, value in fields:
        if key.startswith("Payload"):
            lines.append(f"{key} :")
            payloads = str(value).splitlines()
            for idx, payload_line in enumerate(payloads):
                label = labels[idx] if idx < len(labels) else f"Payload {idx + 1}"
                lines.append(f"{label} : {payload_line}")
        else:
            lines.append(f"{key} : {value}")
    lines.append("")
    lines.append("✅ [SUCCESS] Operation completed.")
    return "\n".join(lines)


def ssh_receipt_lines(info, cfg=None, quota_bytes=None, width=None):
    """Boxed terminal lines for the standard SSH receipt (menu + CLI)."""
    width = width or ui.box_w()
    fields = ssh_receipt_fields(info, cfg=cfg, quota_bytes=quota_bytes)
    lines = [ui.box_top(width), ui.row(f"{ui.H}🚀 DEIZZEN STACK  ┃ 🔐 SSH ACCOUNT{ui.R}", width), ui.divider(width), ui.row(f"{ui.G}✅ SSH ACCOUNT CREATED{ui.R}", width)]
    inner = max(20, width - 4)

    def _wrap(text, color):
        out = []
        chunk = ""
        for char in text:
            if ui.vlen(chunk + char) > inner:
                out.append(ui.row(f"{color}{chunk}{ui.R}", width))
                chunk = char
            else:
                chunk += char
        if chunk:
            out.append(ui.row(f"{color}{chunk}{ui.R}", width))
        return out

    labels = [label for label, _value in ssh_payloads(cfg)]
    for icon, key, value in fields:
        if key.startswith("Payload"):
            lines.append(ui.row(f"{ui.H}{icon} {key} :{ui.R}", width))
            payloads = str(value).splitlines()
            for idx, payload_line in enumerate(payloads):
                label = labels[idx] if idx < len(labels) else f"Payload {idx + 1}"
                lines.append(ui.row(f"{ui.H}{label} :{ui.R}", width))
                lines.extend(_wrap(payload_line, ui.C))
        else:
            lines.append(ui.kv(icon, key, str(value), width, max(12, len(key)), ui.V))
    lines.append(ui.divider(width))
    lines.append(ui.row(f"{ui.G}✅ [SUCCESS] Operation completed.{ui.R}", width))
    lines.append(ui.box_bot(width))
    return lines


def plain_receipt_text(lines):
    """Strip ANSI codes and box borders so copied receipts are plain text."""
    out = []
    for line in lines:
        clean = _strip_ansi(line).rstrip()
        stripped = clean.strip()
        if not stripped:
            continue
        if all(ch in "┏━┓┗┛┣┫┃ " for ch in stripped):
            continue
        if stripped.startswith("┃") and stripped.endswith("┃"):
            inner = stripped[1:-1]
            if inner.startswith(" "):
                inner = inner[1:]
            if inner.endswith(" "):
                inner = inner[:-1]
            clean = inner.rstrip()
        clean = clean.replace("┃", "|").replace("━", "-").rstrip()
        out.append(clean)
    return "\n".join(out)


def xray_receipt_fields(protocol, name, info):
    """Endpoint + credential fields shared by boxed and plain Xray receipts."""
    from . import state
    exp, left = expiry_details(info["expires_at"])
    cfg = state.load()
    host = cfg.get("DOMAIN") or cfg.get("PUBLIC_IP") or "—"
    port = cfg.get("TLS_PORT", "443")
    path = "/trojan-ws" if protocol == "trojan" else f"/{protocol}"
    return [
        ("Username", name),
        ("Protocol", protocol),
        ("Credential/UUID/password", info.get("credential") or "—"),
        ("Xray ID", f"{name}@{protocol}"),
        ("Expires", f"{exp} ({left} days)"),
        ("Server", host),
        ("Port", port),
        ("Path", path),
        ("Transport", "ws"),
        ("TLS", "tls"),
    ]


def xray_receipt_plain_text(protocol, name, info, link, created=True):
    """Borderless plain-text Xray receipt with the link on its own line."""
    lines = [f"🚀 DEIZZEN STACK - {protocol.upper()} ACCOUNT RECEIPT"]
    if created:
        lines.append(f"✅ {protocol.upper()} ACCOUNT CREATED")
    for key, value in xray_receipt_fields(protocol, name, info):
        lines.append(f"{key}: {value}")
    lines.append("")
    lines.append("Share link:")
    lines.append(str(link) if link else "—")
    return "\n".join(lines)
