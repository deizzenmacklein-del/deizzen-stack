#!/usr/bin/env python3
"""Deizzen Stack Telegram bot — multi-user, inline buttons (Phase 2).

Long-polling (no webhook, no public port). All buttons are inline
buttons attached to the message; there is no reply keyboard. Users
type only usernames, passwords, custom values, questions and
broadcast text — everything else is a tap, and the same message is
edited where possible.

The owner is the Telegram user whose ID matches ADMIN_ID. The Admin
Panel opens directly for that user, with no code, session or timeout.
ADMIN_ID is checked on every admin callback and owner-only text flow;
other users never see the Admin Panel and cannot use its buttons.
At startup the bot clears Telegram's command menu, sets the menu button
to default, and publishes the bot description and short description.
Every chat gets one persistent "▶️ Start" reply key and never needs to
type a command.

Credentials from /etc/deizzen-stack/bot.env (mode 600):
    BOT_TOKEN=...
    ADMIN_ID=123456789
    BOT_TIMEZONE=Africa/Nairobi
The token is never logged or committed.

Launched as a module so relative imports work:
    PYTHONPATH=/opt/deizzen-stack/lib python3 -m stack.telegram_bot
"""
import html
import json
import math
import os
import re
import secrets
import string
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

for _p in (
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."),
    "/opt/deizzen-stack/lib",
):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)
        break

from .bot_emoji import EMOJI as E

BOT_ENV = os.environ.get("DEIZZEN_BOT_ENV", "/etc/deizzen-stack/bot.env")
API_BASE = "https://api.telegram.org"
DEFAULT_TIMEZONE = "Africa/Nairobi"
EMOJI = E
COMMON_TIMEZONES = (
    "Africa/Nairobi", "Africa/Lagos", "Africa/Johannesburg", "Africa/Cairo",
    "Europe/London", "Europe/Paris", "America/New_York", "Asia/Dubai",
    "Asia/Kolkata",
)

OWNER_NAME = "DEIZZEN"
OWNER_USERNAME = "@deizzen"
OWNER_LINK = "https://t.me/deizzen"
BOT_BUILD = "2026-12-26-monitor"
BOT_DESCRIPTION = (
    "🚀 Welcome to DEIZZEN STACK!\n\n"
    "Your friendly home for fast, simple VPN accounts 🌍\n\n"
    "🔐 SSH  🛡️ Trojan  💎 VMess  🚀 VLESS\n"
    "📊 Track your data and days\n"
    "🔔 Get reminders before expiry\n"
    "🤝 Real support when you need it\n\n"
    "👑 Created by DEIZZEN (@deizzen)\n"
    "👇 Tap START and let's get you connected!"
)
BOT_SHORT_DESCRIPTION = "🚀 Fast, simple VPN accounts with friendly support 🤝 by @deizzen"
START_KEY_TEXT = "▶️ Start"
START_KEY_HINT = "👇 Keep ▶️ Start handy — tap it any time to come back to the welcome 🤗"
COMMAND_SCOPES = (
    {"type": "default"},
    {"type": "all_private_chats"},
    {"type": "all_group_chats"},
    {"type": "all_chat_administrators"},
)

PROTOCOLS = ("ssh", "vless", "vmess", "trojan")
XRAY_PROTOCOLS = ("vless", "vmess", "trojan")
PROTO_LABEL = {"ssh": "🔐 SSH", "vless": "🚀 VLESS", "vmess": "💎 VMESS", "trojan": "🔷 TROJAN"}

PAGE_SIZE = 8

# Callback data is capped at 64 bytes by Telegram. Keep payloads tiny:
# short verbs + numeric ids only. Never put user text in callback data.
#   m:main  w:welcome  h:how  ra:request  cu:contact  up:userpanel
#   ap:adminpanel
#   rq:<page> req toggle  rs:all  rc:clear  rqa:approve  rqr:reject
#   rqac:confirm approve  rqrc:confirm reject  rqp:<page>
#   bk:<target> back navigation
CB_LIMIT = 64

# Admin-only callbacks. ADMIN_ID is checked before any of these run.
ADMIN_CALLBACK_PREFIXES = (
    "rq", "rs", "rc", "rn", "us:", "ud:", "ua:", "pl", "aa:", "ad:",
    "af:", "sv", "so", "sw", "aj:", "bc", "ba:", "bd:", "alrt", "lg:",
    "bk", "bu:", "br:", "bf:", "mt", "aq:", "rr:", "tp:", "sp:", "spl", "sb:", "pr:",
    "vx", "sa", "sl", "tb", "rf", "mnt", "spl", "apu:", "apv:",
)
ADMIN_CALLBACKS = ("ap", "soon:admin", "spl")
OWNER_FLOWS = (
    "ask_user", "ask_wait", "admin_account_password", "plan_edit",
    "admin_search", "broadcast", "backup_restore", "server_live",
    "support_reply", "admin_change_amount", "admin_request_reply",
    "admin_request_decline", "admin_add", "admin_account_speed",
    "paid_reply", "backup_time", "backup_days", "backup_days_pending",
    "backup_found", "vps_date", "alert_disk", "sales_search", "sales_msg",
    "ref_days", "maint_custom", "maint_time", "maint_notice", "app_reset_pw",
)


def is_admin_callback(data):
    """True for every button callback that belongs to the Admin Panel."""
    data = str(data or "")
    return data in ADMIN_CALLBACKS or data.startswith(ADMIN_CALLBACK_PREFIXES)


def esc(text):
    """Escape user text for HTML parse mode."""
    return html.escape(str(text or ""), quote=False)


def _btn(text, callback=None, url=None, copy_text=None):
    btn = {"text": text}
    if url:
        btn["url"] = url
    elif copy_text is not None:
        # Telegram copy button: copies this exact text, never a PIN prompt.
        btn["copy_text"] = {"text": str(copy_text)}
    else:
        btn["callback_data"] = callback or ""
    return btn


def inline(rows):
    """Return an inline keyboard with exactly two buttons per row.

    Existing row boundaries are ignored, so every screen uses the same
    layout. With an odd number of buttons, the last one sits alone.
    """
    buttons = [btn for row in rows for btn in row]
    return {"inline_keyboard": [buttons[i:i + 2] for i in range(0, len(buttons), 2)]}


def start_reply_keyboard():
    """Persistent bottom reply key that opens the welcome screen."""
    return {
        "keyboard": [[{"text": START_KEY_TEXT}]],
        "resize_keyboard": True,
        "is_persistent": True,
    }


# ------------------------------------------------------------------ config

BOT_ENV_KEYS = ("BOT_TOKEN", "ADMIN_ID", "BOT_TIMEZONE")


def load_bot_config(path=None):
    """Read BOT_TOKEN / ADMIN_ID / BOT_TIMEZONE from bot.env.

    Unknown keys are ignored.
    """
    path = path or BOT_ENV
    cfg = {}
    try:
        with open(path, encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip().strip("\ufeff")
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip().upper()
                if key not in BOT_ENV_KEYS:
                    continue
                # Tolerate spaces around '=' and stray quotes/CR from pastes.
                cfg[key] = value.strip().strip('"').strip("'").strip()
    except OSError:
        return {}
    if cfg:
        cfg.setdefault("BOT_TIMEZONE", DEFAULT_TIMEZONE)
    return cfg


def bot_configured(path=None):
    cfg = load_bot_config(path)
    return bool(cfg.get("BOT_TOKEN")) and bool(cfg.get("ADMIN_ID"))


def save_bot_config(updates, path=None):
    """Merge updates into bot.env once; never prompt again on updates.

    Blank values keep the existing saved value. Writes mode 600 via a
    temp file in the same directory, then atomically replaces. Returns
    the merged config (callers must never print secrets).
    """
    path = path or BOT_ENV
    merged = load_bot_config(path)
    for key in BOT_ENV_KEYS:
        value = (updates or {}).get(key)
        if value is not None and str(value).strip() != "":
            merged[key] = str(value).strip()
    merged.setdefault("BOT_TIMEZONE", DEFAULT_TIMEZONE)
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    tmp = os.path.join(directory, f".bot.env.tmp.{os.getpid()}")
    lines = [f"{key}={merged[key]}" for key in BOT_ENV_KEYS if merged.get(key)]
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + ("\n" if lines else ""))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)
    return merged


def _tz(tz_name):
    """Resolve a time zone name to tzinfo; default is Africa/Nairobi."""
    try:
        from zoneinfo import ZoneInfo
        try:
            return ZoneInfo(str(tz_name or DEFAULT_TIMEZONE).strip())
        except Exception:
            return ZoneInfo(DEFAULT_TIMEZONE)
    except Exception:
        return timezone.utc


def valid_timezone(tz_name):
    """True only for a real IANA time zone name such as Europe/London."""
    raw = str(tz_name or "").strip()
    if not raw or len(raw) > 64:
        return False
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(raw)
        return True
    except Exception:
        return False


def normalize_timezone(tz_name):
    raw = str(tz_name or "").strip()
    return raw if valid_timezone(raw) else None


def greeting_for_hour(hour):
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


# ------------------------------------------------------------------ Telegram API

class TelegramAPI:
    def __init__(self, token):
        self.token = token

    def _call(self, method, payload=None, timeout=40):
        url = f"{API_BASE}/bot{self.token}/{method}"
        data = None
        headers = {"Content-Type": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            # 429 carries retry_after; surface it without leaking the token.
            try:
                body = json.loads(exc.read().decode("utf-8") or "{}")
            except Exception:
                body = {}
            params = body.get("parameters") or {}
            err = RuntimeError(f"telegram {method} HTTP {exc.code}")
            err.retry_after = params.get("retry_after")
            err.code = exc.code
            raise err from None

    def get_updates(self, offset=None, timeout=30):
        payload = {"timeout": timeout, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        return self._call("getUpdates", payload, timeout=timeout + 10).get("result", [])

    def send_message(self, chat_id, text, reply_markup=None, parse_mode="HTML"):
        payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self._call("sendMessage", payload, timeout=20)

    def edit_message_text(self, chat_id, message_id, text, reply_markup=None, parse_mode="HTML"):
        payload = {"chat_id": chat_id, "message_id": message_id, "text": text,
                   "disable_web_page_preview": True}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self._call("editMessageText", payload, timeout=20)

    def answer_callback(self, callback_id, text=None, show_alert=False):
        payload = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text[:200]
        if show_alert:
            payload["show_alert"] = True
        try:
            return self._call("answerCallbackQuery", payload, timeout=10)
        except Exception:
            return {}

    def _send_multipart_file(self, method, field, chat_id, filename, data_bytes,
                             caption=None, content_type="application/octet-stream", timeout=30):
        """Upload one file field (sendDocument or sendPhoto) via multipart."""
        import uuid as _uuid
        boundary = "----deizzen" + _uuid.uuid4().hex
        def _field(name, value):
            return (f"--{boundary}\r\nContent-Disposition: form-data; "
                    f"name=\"{name}\"\r\n\r\n{value}\r\n").encode()
        body = _field("chat_id", str(chat_id))
        if caption:
            body += _field("caption", caption)
            body += _field("parse_mode", "HTML")
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f"name=\"{field}\"; filename=\"{filename}\"\r\n"
                 f"Content-Type: {content_type}\r\n\r\n").encode()
        body += bytes(data_bytes) + f"\r\n--{boundary}--\r\n".encode()
        url = f"{API_BASE}/bot{self.token}/{method}"
        req = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            err = RuntimeError(f"telegram {method} HTTP {exc.code}")
            err.code = exc.code
            raise err from None

    def send_document(self, chat_id, filename, data_bytes, caption=None):
        """sendDocument via multipart upload (backup exports, original QR file)."""
        return self._send_multipart_file("sendDocument", "document", chat_id,
                                         filename, data_bytes, caption=caption, timeout=30)

    def edit_document_message(self, chat_id, message_id, filename, data_bytes, caption=None):
        """Replace the file in an existing message (keeps one pinned backup)."""
        import json as _json
        import uuid as _uuid
        boundary = "----deizzen" + _uuid.uuid4().hex
        def _field(name, value):
            return (f"--{boundary}\r\nContent-Disposition: form-data; "
                    f"name=\"{name}\"\r\n\r\n{value}\r\n").encode()
        media = {"type": "document", "media": "attach://backup", "parse_mode": "HTML"}
        if caption:
            media["caption"] = caption
        body = _field("chat_id", str(chat_id))
        body += _field("message_id", str(message_id))
        body += _field("media", _json.dumps(media))
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f"name=\"backup\"; filename=\"{filename}\"\r\n"
                 f"Content-Type: application/gzip\r\n\r\n").encode()
        body += bytes(data_bytes) + f"\r\n--{boundary}--\r\n".encode()
        url = f"{API_BASE}/bot{self.token}/editMessageMedia"
        req = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            err = RuntimeError(f"telegram editMessageMedia HTTP {exc.code}")
            err.code = exc.code
            raise err from None

    def send_photo(self, chat_id, filename, png_bytes, caption=None):
        """sendPhoto via multipart upload (QR code shown whole in chat)."""
        return self._send_multipart_file("sendPhoto", "photo", chat_id, filename,
                                         png_bytes, caption=caption,
                                         content_type="image/png", timeout=45)

    def delete_message(self, chat_id, message_id):
        try:
            return self._call("deleteMessage",
                              {"chat_id": chat_id, "message_id": message_id}, timeout=10)
        except Exception:
            return {}

    def send_chat_action(self, chat_id, action="typing"):
        try:
            return self._call("sendChatAction",
                              {"chat_id": chat_id, "action": action}, timeout=10)
        except Exception:
            return {}

    def delete_my_commands(self, scope=None):
        payload = {}
        if scope is not None:
            payload["scope"] = scope
        return self._call("deleteMyCommands", payload, timeout=15)

    def set_chat_menu_button(self):
        return self._call("setChatMenuButton",
                          {"menu_button": {"type": "default"}}, timeout=15)

    def set_my_description(self, description=None):
        return self._call("setMyDescription",
                          {"description": description or BOT_DESCRIPTION}, timeout=15)

    def set_my_short_description(self, short_description=None):
        return self._call("setMyShortDescription",
                          {"short_description": short_description or BOT_SHORT_DESCRIPTION},
                          timeout=15)


def setup_bot_api(api):
    """Clear Telegram's command menu, set the menu button to default and
    publish the bot description texts.

    deleteMyCommands is called for every scope the bot may use, so no
    command list is left behind. Called once at startup and safe to call
    again. Failures are logged but never stop the bot from polling.
    """
    results = []
    calls = []
    for scope in COMMAND_SCOPES:
        calls.append((f"deleteMyCommands:{scope['type']}",
                      lambda s=scope: api.delete_my_commands(scope=s)))
    calls.extend((
        ("setChatMenuButton", lambda: api.set_chat_menu_button()),
        ("setMyDescription", lambda: api.set_my_description(BOT_DESCRIPTION)),
        ("setMyShortDescription", lambda: api.set_my_short_description(BOT_SHORT_DESCRIPTION)),
    ))
    for name, call in calls:
        try:
            call()
            results.append((name, True))
        except Exception as exc:
            print(f"telegram {name} error: {exc!r}", file=sys.stderr, flush=True)
            results.append((name, False))
    return results


# ------------------------------------------------------------------ account creation (Phase 2)

PROTO_TITLE = {"ssh": "SSH", "trojan": "TROJAN", "vmess": "VMESS", "vless": "VLESS"}
PROTO_EMOJI = {"ssh": "🔐", "trojan": "🔷", "vmess": "💎", "vless": "🚀"}
EXPIRY_OPTIONS = (1, 7, 30)
TRIAL_MAX_DATA_GB = 50
TRIAL_MAX_DEVICES = 50


def username_taken(db, protocol, username):
    """True when a live (not deleted) account with this name exists."""
    row = db.conn.execute(
        "SELECT 1 FROM accounts WHERE username=? AND protocol=? AND status!='deleted'",
        (username, protocol)).fetchone()
    return row is not None


def _fmt_gb(quota_gb):
    try:
        value = float(quota_gb or 0)
    except (TypeError, ValueError):
        return "Unlimited"
    if not value:
        return "Unlimited"
    return f"{value:g} GB"


def _fmt_bytes(value):
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        return "0 B"
    if n <= 0:
        return "0 B"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TiB"


def _days_left(expires_at, tz_name=None):
    if not expires_at:
        return "—", 0
    try:
        dt = datetime.strptime(str(expires_at)[:10], "%Y-%m-%d")
    except ValueError:
        return "—", 0
    today = datetime.now(_tz(tz_name)).date() if tz_name else datetime.now().date()
    left = (dt.date() - today).days
    return dt.date().isoformat(), max(0, left)


def _fmt_date(expires_at, tz_name=None):
    """Format an expiry timestamp as '25 Jan 2027' (in tz_name when given)."""
    if not expires_at:
        return "—"
    raw = str(expires_at)
    try:
        if tz_name:
            dt = datetime.strptime(raw[:19], "%Y-%m-%dT%H:%M:%S").replace(
                tzinfo=timezone.utc).astimezone(_tz(tz_name))
            return dt.strftime("%d %b %Y")
        dt = datetime.strptime(raw[:10], "%Y-%m-%d")
        return dt.strftime("%d %b %Y")
    except ValueError:
        return raw[:10]


def _fmt_days(days):
    try:
        n = int(days)
    except (TypeError, ValueError):
        return str(days)
    return f"{n} day" if n == 1 else f"{n} days"


def _code_value(value):
    """Monospace HTML for one receipt value; long values split into copyable blocks."""
    text = str(value if value is not None else "")
    return "\n".join(f"<code>{esc(block)}</code>" for block in receipt_blocks(text))


def _receipt_blocks_html(title, blocks):
    """Bold title and headings, plain labels, monospace values, blank line between sections."""
    parts = [f"<b>{esc(title)}</b>"]
    for block in blocks:
        section = []
        heading = block.get("heading")
        if heading:
            section.append(f"<b>{esc(heading)}</b>")
        kind = block.get("kind")
        if kind == "fields":
            for icon, label, value in block.get("items") or []:
                name = f"{icon} {label}" if icon else label
                section.append(f"{esc(name)}: {_code_value(value)}")
        elif kind == "lines":
            for line in block.get("lines") or []:
                section.append(_code_value(line))
        elif kind == "note":
            section.append(esc(block.get("text") or ""))
        if section:
            parts.append("\n".join(section))
    return "\n\n".join(parts)


def _receipt_blocks_plain(title, blocks):
    """Clean plain-text copy of a receipt, starting with the title."""
    lines = [title]
    for block in blocks:
        lines.append("")
        heading = block.get("heading")
        if heading:
            lines.append(str(heading))
        kind = block.get("kind")
        if kind == "fields":
            for _icon, label, value in block.get("items") or []:
                lines.append(f"{label}: {value}")
        elif kind == "lines":
            for line in block.get("lines") or []:
                lines.append(str(line))
        elif kind == "note":
            lines.append(str(block.get("text") or ""))
    return "\n".join(lines)


def _ssh_receipt_data(info, quota_bytes=0, tz_name=None):
    """Title and sections for the SSH account receipt."""
    from .account_ux import ssh_receipt_fields, ssh_payloads

    fields = {key: value for _icon, key, value in ssh_receipt_fields(info, quota_bytes=quota_bytes)}
    quota_txt = fields.get("Bandwidth quota") or _fmt_gb(0)
    payloads = ssh_payloads()
    blocks = [
        {"kind": "fields", "items": [
            (E["username"], "Username", info.get("username") or "—"),
            (E["password"], "Password", info.get("password") or "—"),
        ]},
        {"kind": "fields", "items": [
            (E["host"], "Host", fields.get("Host") or "—"),
            (E["ip"], "IP Address", fields.get("IP Address") or "—"),
            (E["port"], "SSH-WS Port", fields.get("SSH-WS") or "—"),
            (E["ssh"], "SSH", fields.get("SSH") or "—"),
        ]},
        {"kind": "fields", "items": [
            (E["expires"], "Expires", _fmt_date(info.get("expires_at"), tz_name)),
            (E["data"], "Data", quota_txt),
            (E["devices"], "Devices", fields.get("Devices") or info.get("device_limit") or "Unlimited"),
        ]},
        {"kind": "fields", "heading": f"{E['payload']} Payload (copy into HTTP Custom)", "items": [
            ("", label, value) for label, value in payloads
        ]},
        {"kind": "note", "text": "✅ [SUCCESS] Operation completed."},
    ]
    return "✅ SSH ACCOUNT CREATED", blocks


def _ssh_receipt(info, quota_bytes=0, tz_name=None):
    """Detailed SSH receipt plain text (used for Copy All)."""
    return _receipt_blocks_plain(*_ssh_receipt_data(info, quota_bytes=quota_bytes, tz_name=tz_name))


def _ssh_receipt_html(info, quota_bytes=0, tz_name=None):
    """Detailed SSH receipt as formatted HTML for the bot message."""
    return _receipt_blocks_html(*_ssh_receipt_data(info, quota_bytes=quota_bytes, tz_name=tz_name))


def _xray_receipt_data(protocol, info, quota_bytes=0, device_limit=0, tz_name=None):
    """Title and sections for an Xray account receipt."""
    from . import xray_accounts as xray
    from . import state

    try:
        cfg = state.load() or {}
    except Exception:
        cfg = {}
    host = cfg.get("DOMAIN") or cfg.get("PUBLIC_IP") or "—"
    port = str(cfg.get("TLS_PORT") or "443")
    path = "/trojan-ws" if protocol == "trojan" else f"/{protocol}"
    credential = info.get("credential") or "—"
    try:
        link = xray.share_link(protocol, info.get("username"), credential)
    except Exception:
        link = "—"
    cred_label = "Password" if protocol == "trojan" else "ID"
    cred_icon = E["password"] if protocol == "trojan" else E["user_id"]
    plan_items = [
        (E["expires"], "Expires", _fmt_date(info.get("expires_at"), tz_name)),
        (E["data"], "Data", _fmt_gb(quota_bytes / (1024 ** 3)) if quota_bytes else "Unlimited"),
    ]
    if device_limit:
        plan_items.append((E["devices"], "Devices", device_limit))
    blocks = [
        {"kind": "fields", "items": [
            (E["username"], "Username", info.get("username") or "—"),
            (cred_icon, cred_label, credential),
        ]},
        {"kind": "fields", "items": [
            (E["xray_id"], "Xray ID", info.get("email") or (str(info.get("username") or "") + "@" + protocol)),
            (E["host"], "Host", host),
            (E["port"], "Port", port),
            (E["path"], "Path", path),
            (E["network"], "Transport", "ws"),
            (E["security"], "TLS", "tls"),
        ]},
        {"kind": "fields", "items": plan_items},
        {"kind": "lines", "heading": f"{E['share_link']} Share link", "lines": [link]},
        {"kind": "note", "text": "✅ [SUCCESS] Operation completed."},
    ]
    return f"✅ {PROTO_TITLE[protocol]} ACCOUNT CREATED", blocks


def _xray_receipt(protocol, info, quota_bytes=0, device_limit=0, tz_name=None):
    """Detailed Xray receipt plain text (used for Copy All)."""
    return _receipt_blocks_plain(*_xray_receipt_data(
        protocol, info, quota_bytes=quota_bytes, device_limit=device_limit, tz_name=tz_name))


def _xray_receipt_html(protocol, info, quota_bytes=0, device_limit=0, tz_name=None):
    """Detailed Xray receipt as formatted HTML for the bot message."""
    return _receipt_blocks_html(*_xray_receipt_data(
        protocol, info, quota_bytes=quota_bytes, device_limit=device_limit, tz_name=tz_name))


def _plan_for(db, user):
    from . import bot_store as bs
    if user and user.get("plan_id"):
        plan = bs.get_plan(db, plan_id=user["plan_id"])
        if plan:
            return plan
    return bs.default_plan(db)


def create_account(protocol, fields, db=None, tg_id=None):
    """Create one account via the terminal-menu functions.

    Returns (receipt_text, account_id). The receipt starts with the
    matching protocol title (e.g. ✅ SSH ACCOUNT CREATED) and carries
    every detail the terminal receipt shows, so copying it keeps the
    title. When tg_id is given, ownership is persisted in the same DB.
    SSH bot accounts are tunnel-only (no shell) per the spec.
    """
    from . import ssh_accounts as ssh
    from . import xray_accounts as xray
    from . import account_limits as al
    from .account_ux import ssh_receipt_text

    own_db = db is None
    if own_db:
        from .db import DB
        db = DB()
    try:
        username = fields["username"]
        if protocol == "ssh":
            info = ssh.create_ssh_account(
                db, username, days=fields.get("days") or "30",
                password=fields.get("password") or None,
                notes=fields.get("notes", ""), tunnel_only=True)
            lim = al.set_creation_limits(
                db, "ssh", username,
                quota_gb=float(fields["quota_gb"]) if fields.get("quota_gb") else 0,
                device_limit=int(fields["device_limit"]) if fields.get("device_limit") else 0,
                speed_mbps=float(fields["speed_mbps"]) if fields.get("speed_mbps") else 0)
            info["quota_bytes"] = lim["quota_bytes"]
            info["device_limit"] = lim["device_limit"]
            receipt = _ssh_receipt(info, quota_bytes=lim["quota_bytes"])
        else:
            info = xray.create_xray_account(
                db, protocol, username, days=fields.get("days") or "30",
                notes=fields.get("notes", ""))
            lim = al.set_creation_limits(
                db, protocol, username,
                quota_gb=float(fields["quota_gb"]) if fields.get("quota_gb") else 0,
                device_limit=int(fields["device_limit"]) if fields.get("device_limit") else 0,
                speed_mbps=float(fields["speed_mbps"]) if fields.get("speed_mbps") else 0)
            receipt = _xray_receipt(protocol, info, quota_bytes=lim["quota_bytes"],
                                    device_limit=lim["device_limit"])
        row = db.conn.execute(
            "SELECT id FROM accounts WHERE username=? AND protocol=? AND status!='deleted'",
            (username, protocol)).fetchone()
        account_id = row[0] if row else None
        if tg_id is not None and account_id is not None:
            from . import bot_store as bs
            bs.set_owner(db, account_id, tg_id)
        return receipt, account_id
    finally:
        if own_db:
            db.close()


def validate_field(protocol, step, value):
    """Validate one answer with the same rules the menu enforces.

    Returns (clean_value, error_or_None). Passwords: 3 to 12 characters,
    no colon or newline (same rule in ssh_accounts, terminal included).
    """
    from .account_limits import validate_quota_gb, validate_device_limit, validate_speed_mbps
    from .account_ux import parse_expiry
    from . import ssh_accounts as ssh
    from . import xray_accounts as xray

    value = (value or "").strip()
    try:
        if step == "username":
            if not value:
                return None, "Username is required."
            if protocol == "ssh":
                import re
                if len(value) > 32 or not ssh.USERNAME_RE.fullmatch(value):
                    return None, ("Username must be 1-32 characters using letters, digits, "
                                  "dot, underscore, or hyphen.")
            else:
                xray._validate_name(value)
            return value, None
        if step == "days":
            parse_expiry(value or "30")
            return (value or "30"), None
        if step == "password":
            if value and (len(value) < 3 or len(value) > 12 or any(c in value for c in "\r\n:")):
                return None, ("Password must be 3 to 12 characters, with no colon or newline. "
                              "Tap 🎲 Auto if you would rather not choose one.")
            return (value or None), None
        if step == "quota_gb":
            validate_quota_gb(value)
            return value, None
        if step == "device_limit":
            validate_device_limit(value)
            return value, None
        if step == "speed_mbps":
            validate_speed_mbps(value)
            return value, None
        if step == "notes":
            return value, None
    except (ValueError, TypeError) as exc:
        return None, str(exc)
    return value, None


# ------------------------------------------------------------------ screens

def _contact_btn(label="💬 Contact DEIZZEN"):
    return _btn(label, url=OWNER_LINK)


def welcome_text(first_name, tz_name):
    now = datetime.now(_tz(tz_name))
    greet = greeting_for_hour(now.hour)
    name = esc(first_name or "there")
    return (
        f"🌤️ {greet}, {name}! 👋\n\n"
        f"<b>🚀 Welcome to DEIZZEN STACK!</b>\n\n"
        f"Your friendly home for fast, simple VPN accounts 🌍\n\n"
        f"🔐 SSH  🛡️ Trojan  💎 VMess  🚀 VLESS\n"
        f"📊 Track your data and days 📅\n"
        f"🔗 Grab your details and links any time ✨\n"
        f"🔔 Get reminders before expiry ⏰\n\n"
        f"━━━━━━━━━━━━━━━━\n"
        f"<blockquote>👑 <b>MEET THE CREATOR</b>\n"
        f"{OWNER_NAME} built DEIZZEN STACK and looks after it every day 🤝\n\n"
        f"💬 <code>{OWNER_USERNAME}</code>\n"
        f"🔗 <code>{OWNER_LINK}</code>\n"
        f"Need a hand? Send a message any time 💌</blockquote>\n"
        f"━━━━━━━━━━━━━━━━"
    )


def welcome_markup(role="new"):
    """Role-aware welcome buttons. Main actions get one full-width row."""
    if role == "owner":
        rows = [
            [_btn("👤 User Panel", "up")],
            [_btn("🛡️ Admin Panel", "ap")],
            [_btn("🆔 Get App ID", "gaid")],
            [_btn("💡 How It Works", "h")],
        ]
    elif role == "approved":
        rows = [
            [_btn("👤 User Panel", "up")],
            [_btn("🆔 Get App ID", "gaid")],
            [_btn("💡 How It Works", "h")],
            [_contact_btn("💬 Contact DEIZZEN")],
        ]
    else:
        rows = [
            [_btn("🚀 Request Access", "ra")],
            [_btn("🆔 Get App ID", "gaid")],
            [_btn("💡 How It Works", "h")],
            [_contact_btn("💬 Contact DEIZZEN")],
        ]
    return inline(rows)


def how_text(role="new"):
    if role == "owner":
        return (
            "<b>💡 Getting connected is simple!</b>\n\n"
            "👑 You are the owner — no access request is needed ✅\n"
            "1️⃣ Tap 👤 User Panel to open your panel and create accounts.\n"
            "2️⃣ Tap 🛡️ Admin Panel for users, plans, payments, backups and settings.\n"
            "3️⃣ Pick 🔐 SSH or 🧬 Xray (Trojan, VLESS or VMess).\n"
            "4️⃣ Choose your username, password, days, data and devices 😊\n"
            "5️⃣ Copy your details into HTTP Custom, HTTP Injector or NetMod — v2rayNG works for Trojan, VMess and VLESS too 📲\n"
            "6️⃣ Connect and enjoy 🌍\n\n"
            f"🤝 Need a hand? Message DEIZZEN: <code>{OWNER_LINK}</code>"
        )
    if role == "approved":
        return (
            "<b>💡 Getting connected is simple!</b>\n\n"
            "✅ Your access is already approved — you can start right away.\n"
            "1️⃣ Tap 👤 User Panel to open your panel.\n"
            "2️⃣ Pick 🔐 SSH or 🧬 Xray (Trojan, VLESS or VMess).\n"
            "3️⃣ Choose your username, password, days, data and devices 😊\n"
            "4️⃣ Copy your details into HTTP Custom, HTTP Injector or NetMod — v2rayNG works for Trojan, VMess and VLESS too 📲\n"
            "5️⃣ Connect and enjoy 🌍\n\n"
            f"🤝 Still stuck? Message DEIZZEN: <code>{OWNER_LINK}</code>"
        )
    return (
        "<b>💡 Getting connected is simple!</b>\n\n"
        "1️⃣ Tap 🚀 Request Access to ask to join.\n"
        "2️⃣ DEIZZEN reviews your request and replies 🤝\n"
        "3️⃣ Once approved, tap 👤 User Panel ✨\n"
        "4️⃣ Pick 🔐 SSH, 🛡️ Trojan, 💎 VMess or 🚀 VLESS.\n"
        "5️⃣ Choose your username, password, days, data and devices 😊\n"
        "6️⃣ Copy your details into HTTP Custom, HTTP Injector or NetMod — v2rayNG works for Trojan, VMess and VLESS too 📲\n"
        "7️⃣ Connect and enjoy 🌍\n\n"
        f"🤝 Still stuck? Message DEIZZEN: <code>{OWNER_LINK}</code>"
    )


def how_markup(role="new"):
    if role == "owner":
        return inline([
            [_btn("👤 User Panel", "up"), _btn("🛡️ Admin Panel", "ap")],
            [_btn("⬅️ Back", "w")],
        ])
    if role == "approved":
        return inline([
            [_btn("👤 User Panel", "up"), _contact_btn("💬 Contact")],
            [_btn("⬅️ Back", "w")],
        ])
    return inline([
        [_btn("🚀 Request Access", "ra")],
        [_contact_btn("💬 Contact")],
        [_btn("⬅️ Back", "w")],
    ])


def pending_text(first_name):
    return (
        f"<b>⏳ Thank you, {esc(first_name or 'there')}! Your request is still under review.</b>\n\n"
        f"DEIZZEN is taking a look and will message you as soon as there's an answer 🤝\n\n"
        f"⏳ Waiting a little longer? Reach DEIZZEN any time: <code>{OWNER_USERNAME}</code>"
    )


def approved_text(first_name):
    return (
        f"<b>🎉 Good news, {esc(first_name or 'there')}! Your access is approved ✅</b>\n\n"
        "Welcome aboard! Tap 👤 User Panel to open your panel and create your first account 😊"
    )


def rejected_text(first_name):
    return (
        f"💙 Thank you for your interest, {esc(first_name or 'there')} 😊\n\n"
        "Your access request was not approved this time 😢 If you think "
        "this is a mistake, or you'd like to talk it over, DEIZZEN "
        "would love to hear from you 🤝"
    )


def blocked_text(first_name, status):
    word = "blocked" if status == "blocked" else "suspended"
    return (
        f"🔒 Hi {esc(first_name or 'there')}, your access is currently {word} ⏸️\n\n"
        "Nothing has been deleted — it's just a short pause on access. "
        "If you believe this is a mistake, please reach out to DEIZZEN and "
        "we'll sort it out together 🤝"
    )


def trial_text(first_name="there"):
    name = esc(first_name or "there")
    return (f"<b>🎁 Your free trial, {name}!</b>\n"
            "You get 2 days to try us out:\n"
            "🔐 1 SSH account\n"
            "🧬 1 Xray account (Trojan, VMess or VLESS)\n"
            "📊 Choose your data — up to 50 GB\n"
            "📱 Choose your devices — up to 50 (SSH)")


def trial_markup(back="up"):
    return inline([
        [_btn("🔐 SSH", "tr:ssh"), _btn("🧬 Xray", "tr:xr")],
        [_btn("⬅️ Back", back)],
    ])


def trial_xray_text(first_name="there"):
    name = esc(first_name or "there")
    return (f"<b>🧬 Choose your Xray type, {name}</b>\n\n"
            "Pick Trojan, VMess or VLESS for your free trial account.")


def trial_xray_markup():
    return inline([
        [_btn("🔷 Trojan", "tr:x:trojan"), _btn("💎 VMess", "tr:x:vmess")],
        [_btn("🚀 VLESS", "tr:x:vless"), _btn("⬅️ Back", "tr")],
    ])


def trial_limit_text(first_name="there"):
    name = esc(first_name or "there")
    return (f"<b>🎁 You've used your trial accounts, {name}.</b>\n"
            "Tap 💳 View Plans to subscribe and create more.")


def trial_limit_markup(back="up"):
    return inline([[_btn("💳 View Plans", "py"), _btn("⬅️ Back", back)]])


def _caps_name(first_name="there"):
    return esc(str(first_name or "there").strip() or "there").upper()


def trial_12h_text(first_name="there", expires_txt=""):
    """12 hours left notice. Trial users see 'trial' wording."""
    lines = [f"<b>⏰ {_caps_name(first_name)}, 12 HOURS LEFT!</b>", "",
             "💙 We've enjoyed keeping you connected.",
             "🚀 Renew now so your browsing isn't",
             "interrupted.", ""]
    lines.append(f"📅 Expires: {esc(expires_txt or '—')}")
    return "\n".join(lines)


def trial_12h_markup():
    return inline([[_btn("💳 View Plans", "py"),
                   _btn("📞 Contact Admin", "ct:0:main")]])


def trial_ended_text(first_name="there"):
    name = esc(first_name or "there")
    return ("<b>🔔 YOUR TRIAL HAS EXPIRED</b>\n\n"
            f"🙏 Thank you for being with DEIZZEN, {name}.\n"
            "✨ We'd love to have you back. Choose a\n"
            "plan and get connected again.")


def trial_ended_markup():
    return inline([[_btn("💳 View Plans", "py"),
                   _btn("📞 Contact Admin", "ct:0:main")]])


def paid_12h_text(first_name="there", expires_txt=""):
    return trial_12h_text(first_name, expires_txt)


def paid_12h_markup():
    return inline([[_btn("🔄 Renew Now", "py"),
                   _btn("📞 Contact Admin", "ct:0:main")]])


def paid_expired_text(first_name="there"):
    name = esc(first_name or "there")
    return ("<b>🔔 YOUR PLAN HAS EXPIRED</b>\n\n"
            f"🙏 Thank you for being with DEIZZEN, {name}.\n"
            "✨ We'd love to have you back. Choose a\n"
            "plan and get connected again.")


def paid_expired_markup():
    return inline([[_btn("💳 View Plans", "py"),
                   _btn("📞 Contact Admin", "ct:0:main")]])


def trial_ready_text(first_name="there"):
    name = esc(first_name or "there")
    return (f"<b>🌟 Your trial is ready, {name}!</b>\n\n"
            "🙏 Thank you for choosing DEIZZEN services.\n"
            "🚀 Enjoy your 2-day trial, and when you're\n"
            "ready to stay connected, we have a plan\n"
            "for you. 💙")


def trial_ready_markup():
    return inline([[_btn("💳 View Plans", "py"), _btn("🏠 Menu", "m:main")]])


def paid_plans_text():
    return ("<b>💎 DEIZZEN SUBSCRIPTION PLANS</b>\n\n"
            "ℹ️ Xray includes Trojan, VLESS and VMess.\n"
            "You pick ONE of them.\n\n"
            "<b>🔹 STARTER: SSH or Xray</b>\n"
            "   2 weeks ........ Ksh 250\n"
            "   3 weeks ........ Ksh 350\n\n"
            "<b>🔥 FULL ACCESS: SSH + one Xray</b>\n"
            "   1 month ........ Ksh 450\n"
            "   2 months ....... Ksh 850\n"
            "   3 months ....... Ksh 1,200\n\n"
            "✅ M-Pesa supported\n"
            "💬 Other payment options: talk to the admin")


def paid_plans_markup(back="m:main"):
    return inline([
        [_btn("🌱 2 Weeks", "py:p:st14"), _btn("🌿 3 Weeks", "py:p:st21")],
        [_btn("⭐ 1 Month", "py:p:fl31"), _btn("🏆 2 Months", "py:p:fl62")],
        [_btn("👑 3 Months", "py:p:fl93"), _btn("⬅️ Back", back)],
    ])


def paid_type_text(first_name, plan_row):
    name = esc(first_name or "there")
    return (f"<b>🎯 Great choice, {name}!</b>\n"
            f"📅 {esc(plan_row['label'])} — Ksh {int(plan_row['amount'])}\n\n"
            "Which would you like?")


def paid_type_markup(plan_key):
    return inline([
        [_btn("🔐 SSH", f"py:s:{plan_key}"), _btn("⚡ Xray", f"py:x:{plan_key}")],
        [_btn("⬅️ Back", "py")],
    ])


def paid_xray_pick_text(first_name, plan_row, starter=False):
    name = esc(first_name or "there")
    if starter:
        return (f"<b>⚡ Choose your Xray type, {name}!</b>\n"
                f"📅 {esc(plan_row['label'])} — Ksh {int(plan_row['amount'])}\n\n"
                "Pick ONE: Trojan, VLESS or VMess.")
    return (f"<b>🎯 Great choice, {name}!</b>\n"
            f"📅 {esc(plan_row['label'])} — Ksh {int(plan_row['amount'])}\n\n"
            "Which Xray type would you like?")


def paid_xray_pick_markup(plan_key, starter=False):
    back = f"py:p:{plan_key}" if starter else "py"
    return inline([
        [_btn("🔷 Trojan", f"py:xv:trojan:{plan_key}"),
         _btn("🚀 VLESS", f"py:xv:vless:{plan_key}")],
        [_btn("💎 VMess", f"py:xv:vmess:{plan_key}"), _btn("⬅️ Back", back)],
    ])


def paid_order_text(first_name, plan_row, access, xray_proto, token):
    from . import paid_flow as pf
    name = esc(first_name or "there")
    return ("<b>🧾 YOUR ORDER</b>\n\n"
            f"👤 Name: {name}\n"
            f"📅 Plan: {esc(plan_row['label'])} ({int(plan_row['days'])} days)\n"
            f"📦 Includes: {esc(pf.includes(access, xray_proto))}\n"
            f"💰 Amount: Ksh {int(plan_row['amount'])}\n\n"
            "📲 M-Pesa supported")


def paid_order_markup(token):
    return inline([
        [_btn("💬 Proceed to Payment", f"py:go:{token}")],
        [_btn("🔄 Change Plan", "py"), _btn("❌ Cancel", "py:c")],
    ])


def paid_pay_text(plan_row):
    from . import paid_flow as pf
    amount = int(plan_row["amount"])
    return ("<b>📲 PAY VIA M-PESA</b>\n"
            f"📅 {esc(plan_row['label'])} | 💰 Ksh {amount}\n\n"
            "1️⃣ Open M-Pesa\n"
            "2️⃣ Choose Lipa na M-Pesa\n"
            "3️⃣ Choose Pochi la Biashara\n"
            f"4️⃣ Paste this number: {pf.M_PESA_NUMBER}\n"
            f"5️⃣ Enter Ksh {amount}\n"
            "6️⃣ Enter your PIN in M-Pesa only\n"
            "7️⃣ Come back and tap \"I Have Paid\"")


def paid_pay_markup(token):
    from . import paid_flow as pf
    return inline([
        [_btn("📋 Copy Number", copy_text=pf.M_PESA_NUMBER)],
        [_btn("✅ I Have Paid", f"py:paid:{token}"), _btn("❌ Cancel Order", "py:c")],
        [_btn("💬 Contact Admin", f"ct:0:pay:{token}")],
    ])


def paid_msg_prompt_text():
    return ("<b>📩 SEND YOUR PAYMENT MESSAGE</b>\n\n"
            "👇 Tap the typing box at the bottom,\n"
            "paste your M-Pesa message or transaction\n"
            "code, then press Send ➤")


def paid_msg_prompt_markup(token):
    return inline([
        [_btn("💬 Contact Admin", f"ct:0:msg:{token}"),
         _btn("❌ Cancel Order", "py:c")],
    ])


def paid_msg_review_text(message, error=None):
    lines = ["<b>🧾 YOU SENT:</b>",
             f'"{esc(message)}"', "",
             "Is this correct?"]
    if error:
        lines += ["", error]
    return "\n".join(lines)


def paid_msg_review_markup():
    return inline([[_btn("📤 Submit", "py:sub"), _btn("✏️ Edit", "py:edit")]])


def paid_received_text():
    return ("<b>✅ Payment details received. Thank you!</b>\n"
            "👨‍💻 The admin has been notified and is\n"
            "reviewing your payment.\n"
            "🔓 Your permission is being processed.\n"
            "⏳ Taking a little long? Contact the admin.")


def paid_received_markup(order_id):
    return inline([
        [_btn("💬 Send Another Message", f"ct:chat:received:{order_id}"),
         _btn("📞 Contact Admin", f"ct:1:received:{order_id}")],
    ])


def paid_cancelled_text():
    return ("<b>❌ Order cancelled</b>\n\n"
            "No payment was taken. Tap View Plans whenever you are ready.")


def paid_cancelled_markup():
    return inline([[_btn("💳 View Plans", "py"), _btn("🏠 Menu", "m:main")]])


def paid_couldnt_confirm_text():
    return ("<b>🔎 We couldn't confirm your payment yet.</b>\n"
            "Please check your M-Pesa message or\n"
            "contact the admin.")


def paid_couldnt_confirm_markup(order_id):
    return inline([
        [_btn("📩 Send Again", "py:again"),
         _btn("📞 Contact Admin", f"ct:1:wait:{order_id}")],
    ])


def paid_congrats_text(first_name, plan_label, days, includes_txt):
    return (f"<b>🎉 CONGRATULATIONS, {_caps_name(first_name)}!</b>\n\n"
            "✅ You have subscribed successfully.\n"
            f"📅 Plan: {esc(plan_label)} ({int(days)} days)\n"
            f"📦 {esc(includes_txt)}\n\n"
            "🙏 Thank you for choosing DEIZZEN\n"
            "services and trusting us 💙")


def paid_congrats_markup(sub_id):
    return inline([[_btn("➡️ Continue", f"ag:c:{sub_id}")]])


def paid_terms_text():
    return ("<b>📜 BEFORE YOU START</b>\n\n"
            "📌 Create only the accounts in your plan.\n"
            "📌 Keep your login details private.\n"
            "📌 Your days start when you create\n"
            "   the account.\n\n"
            "<b>⚠️ TERMS</b>\n"
            "🚫 No torrenting.\n"
            "🚫 No abuse of the servers.\n"
            "🚫 No illegal activity.\n"
            "👤 You are responsible for your own use.\n"
            "   DEIZZEN will not be held responsible.\n"
            "⛔ Breaking these rules may lead to\n"
            "   suspension.")


def paid_terms_markup(sub_id):
    return inline([[_btn("✅ I Agree", f"ag:y:{sub_id}"),
                    _btn("❌ Decline", f"ag:n:{sub_id}")]])


def paid_declined_text():
    return ("ℹ️ Accept the terms to create your account.\n"
            "Your payment and days are safe.")


def paid_declined_markup(sub_id):
    return inline([[_btn("📜 Read Again", f"ag:c:{sub_id}"),
                    _btn("📞 Contact Admin", f"ct:1:terms:{sub_id}")]])


def paid_ready_text(first_name, sub=None):
    name = esc(first_name or "there")
    return f"<b>🚀 You're all set, {name}!</b>"


def paid_ready_markup():
    return inline([[_btn("➕ Create Account", "db"), _btn("🏠 Menu", "m:main")]])


def paid_picker_text(first_name):
    name = esc(first_name or "there")
    return ("<b>🆕 Create Account</b>\n\n"
            f"Hello {name}! 😊 Which account would you like to create today?\n\n"
            "Choose 🔐 SSH, or 🧬 Xray for Trojan, VLESS or VMess.\n"
            "Tap a button below and I'll guide you through every step ✨")


def paid_picker_markup(protocols):
    protos = [str(p or "").lower() for p in (protocols or ())]
    buttons = []
    if "ssh" in protos:
        buttons.append(_btn("🔐 SSH", "c:ssh"))
    if any(p in XRAY_PROTOCOLS for p in protos):
        buttons.append(_btn("🧬 Xray", "c:xr"))
    buttons.append(_btn("🏠 Menu", "m:main"))
    return inline(_rows_of(buttons))


def paid_limit_text(first_name, sub=None):
    name = esc(first_name or "there")
    return ("<b>📂 Plan limit reached</b>\n\n"
            f"You've used all the accounts in your plan, {name}.\n"
            "Tap View Plans to renew your days.")


def paid_limit_markup():
    return inline([[_btn("💳 View Plans", "py"), _btn("🏠 Menu", "m:main")]])


def paid_wiz_review_text(protocol, answers, plan_row, days_txt, expires_txt, first_name="there"):
    title = PROTO_TITLE.get(protocol, str(protocol).upper())
    name = esc(first_name or "there")
    lines = [
        f"<b>👀 Please check your details, {name} ✅</b>", "",
        _kv("👤", "Username", answers.get("username") or "—"),
    ]
    if protocol == "ssh":
        lines.append(_kv("🔑", "Password", answers.get("password") or "—"))
    lines.append(_kv("📅", "Duration", f"{days_txt} (fixed by plan)"))
    lines.append(_kv("📊", "Data", _fmt_gb(answers.get("quota_gb")) if "quota_gb" in answers else "—"))
    if protocol == "ssh":
        devices = answers.get("device_limit")
        devices_txt = "Unlimited" if devices == 0 else (str(devices) if devices else "—")
        lines.append(_kv("📱", "Devices", devices_txt))
    lines.append(_kv("📦", "Account type", title))
    if expires_txt:
        lines.append(_kv("⏳", "Expires", expires_txt))
    return "\n".join(lines)


def contact_text(post=False):
    from . import paid_flow as pf
    if post:
        head = ("<b>⏳ TAKING A LITTLE LONG?</b>\n\n"
                "We're sorry for the wait 🙏 Your payment\n"
                "details are saved. Reach the admin\n"
                "whichever way suits you:\n")
    else:
        head = ("<b>📞 CONTACT ADMIN</b>\n\n"
                "Reach the admin whichever way suits you:\n")
    return (head + "\n"
            "💬 Chat here in the bot\n"
            f"✈️ Telegram: <a href=\"{pf.CONTACT_TELEGRAM}\">{pf.CONTACT_HANDLE}</a>\n"
            f"🟢 WhatsApp: <a href=\"{pf.CONTACT_WHATSAPP}\">{pf.CONTACT_PHONE}</a>\n"
            f"☎️ Call: {pf.CONTACT_PHONE}\n"
            f"✉️ SMS: {pf.CONTACT_PHONE}")


def contact_markup(post, token):
    from . import paid_flow as pf
    flag = "1" if post else "0"
    return inline([
        [_btn("💬 Chat in Bot", f"ct:chat:{token}"),
         _btn("✈️ Telegram", url=pf.CONTACT_TELEGRAM)],
        [_btn("🟢 WhatsApp", url=pf.CONTACT_WHATSAPP),
         _btn("⬅️ Back", f"ct:b:{flag}:{token}")],
    ])


def paid_contact_btn(post=True, token="main"):
    return _btn("📞 Contact Admin", f"ct:{1 if post else 0}:{token}")


def admin_paid_card_text(order, user, note=None):
    from . import paid_flow as pf
    user = user or {}
    uname = (user.get("username") or "").strip()
    who = f"{user.get('first_name') or 'User'}" + (f" (@{uname})" if uname else "")
    lines = ["<b>🔔 NEW PAYMENT</b>", ""]
    if note:
        lines += [note, ""]
    lines += [
        f"👤 {esc(who)}",
        f"📅 {esc(order['plan_label'])} ({int(order['days'])} days)",
        f"📦 {esc(pf.includes(order.get('access'), order.get('xray_proto')))}",
        f"💰 Ksh {int(order['amount'])}",
        f"🧾 Code/message: {esc(order.get('message') or '—')}",
    ]
    return "\n".join(lines)


def admin_paid_card_markup(order, note=None):
    oid = int(order["id"])
    buttons = [_btn("✅ Grant", f"pr:g:{oid}"), _btn("⛔ Reject", f"pr:r:{oid}"),
               _btn("💬 Reply", f"pr:rpl:{oid}"), _btn("⬅️ Back", "pr:0")]
    return inline(_rows_of(buttons))


def admin_paid_grant_text(order, user):
    name = esc((user or {}).get("first_name") or "the user")
    return (f"<b>💰 Have you received Ksh {int(order['amount'])} from {name}?</b>")


def admin_paid_grant_markup(order):
    oid = int(order["id"])
    return inline([[_btn("✅ Yes", f"pr:y:{oid}"), _btn("⏳ Not Yet", f"pr:n:{oid}")],
                   [_btn("⬅️ Back", f"pr:v:{oid}")]])


def admin_paid_confirm_text(order, user):
    from . import paid_flow as pf
    name = esc((user or {}).get("first_name") or "the user")
    inc = esc(pf.includes(order.get("access"), order.get("xray_proto")))
    return (f"<b>🔓 Give {name} {int(order['days'])} days of {inc}?</b>")


def admin_paid_confirm_markup(order):
    oid = int(order["id"])
    return inline([[_btn("✅ Confirm", f"pr:c:{oid}"), _btn("⬅️ Go Back", f"pr:g:{oid}")]])


def admin_paid_list_text(count):
    if not count:
        return ("<b>💰 Paid Requests: 0</b>\n\n"
                "🎉 All caught up — no paid requests waiting.")
    return f"<b>💰 Paid Requests: {count}</b>\n\nTap a request to review it."


def admin_paid_list_markup(orders, users):
    buttons = []
    for o in orders:
        u = users.get(int(o["tg_id"])) or {}
        name = u.get("first_name") or "User"
        buttons.append(_btn(f"👤 {name} · Ksh {int(o['amount'])}", f"pr:v:{o['id']}"))
    buttons += [_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]
    return inline(_rows_of(buttons))


def admin_paid_reply_prompt_text(user):
    name = esc((user or {}).get("first_name") or "the user")
    return (f"<b>💬 Reply to {name}</b>\n\n"
            "Type your answer below. It goes to the user right away ✍️")


def subscribe_result_text(first_name="there", approved=True):
    name = esc(first_name or "there")
    if approved:
        return (f"<b>🎉 Welcome to Standard, {name}!</b>\n\n"
                "Your plan now allows 2 accounts per user.")
    return (f"<b>💙 Standard request declined, {name}</b>\n\n"
            "Message DEIZZEN if you'd like to talk it over.")


def status_markup(first_name, status):
    if status == "approved":
        return inline([[_btn("👤 User Panel", "up")]])
    # Pending, rejected, blocked and suspended: contact the owner only.
    return inline([[_contact_btn("💬 Contact Owner")]])


def main_text(user, is_owner):
    name = esc(user.get("first_name") or "there") if user else "there"
    if is_owner:
        return (
            f"<b>🏠 Main Menu</b>\n\n"
            f"👋 Hello, {name}! Great to see you 😊\n\n"
            f"Your 👤 User Panel and 🛡️ Admin Panel are ready below ✨"
        )
    return (
        f"<b>🏠 Main Menu</b>\n\n"
        f"👋 Hello, {name}! Great to see you 😊\n\n"
        f"Tap 👤 User Panel below to manage your accounts and settings 🚀"
    )


def main_markup(is_owner):
    rows = [[_btn("👤 User Panel", "up")]]
    rows.append([_btn("🆔 Get App ID", "gaid")])
    if is_owner:
        rows.append([_btn("🛡️ Admin Panel", "ap")])
    return inline(rows)


def dashboard_text(user):
    name = esc(user.get("first_name") or "there") if user else "there"
    return (
        f"<b>✨ Create an account</b>\n\n"
        f"Hello {name}! 😊 What would you like to create today?\n\n"
        "Choose 🔐 SSH, or 🧬 Xray for Trojan, VLESS or VMess.\n"
        "Tap a button below and I'll guide you through every step 💪"
    )


def dashboard_markup():
    return inline([
        [_btn("🔐 SSH", "c:ssh"), _btn("🧬 Xray", "c:xr")],
        [_btn("📋 Menu", "mn")],
    ])


def create_xray_text(first_name="there"):
    name = esc(first_name or "there")
    return (
        f"<b>🧬 Choose your Xray type, {name}</b>\n\n"
        "Which Xray type would you like to create today?\n\n"
        "🔷 Trojan  ·  🚀 VLESS  ·  💎 VMess\n\n"
        "Pick one below and I'll guide you through the next steps 😊"
    )


def create_xray_markup(back="db"):
    return inline([
        [_btn("🔷 Trojan", "c:trojan"), _btn("🚀 VLESS", "c:vless")],
        [_btn("💎 VMess", "c:vmess"), _btn("⬅️ Back", back)],
    ])


def menu_text(first_name=""):
    return "<b>📋 Your Menu ✨</b>"


def menu_markup(unread=0):
    return inline([
        [_btn("📂 My Accounts", "ma"), _btn("📡 Monitor", "mon")],
        [_btn("📊 My Data & Days", "md"), _btn("🗓️ Renew", "ren")],
        [_btn("➕ Top Up", "top"), _btn("🩺 Can't Connect?", "hc")],
        [_btn("🕘 Usage History", "uh"), _btn("📲 Setup Guide", "sg")],
        [_btn("🖥️ Server Status", "ss"), _btn("💬 Support", "sp")],
        [_btn("💡 Tips & FAQ", "tf"), _btn("🔔 Notifications", "nt")],
        [_btn("⚙️ Alert Settings", "as"), _btn("👤 My Profile", "pf")],
        [_btn("⬅️ Back", "up"), _btn("🏠 Main Menu", "m:main")],
    ])


def help_text():
    return (
        "<b>❓ Help</b>\n\n"
        "Happy to help you get connected 🤝\n\n"
        "1️⃣ Open your 👤 User Panel and tap 🆕 Create Account.\n"
        "2️⃣ Pick 🔐 SSH, 🛡️ Trojan, 💎 VMess or 🚀 VLESS.\n"
        "3️⃣ Choose your username, days, data and SSH devices 😊\n"
        "4️⃣ Open 📂 My Accounts, tap Show Details and Copy All 📄\n"
        "5️⃣ Paste the details into HTTP Custom, HTTP Injector or NetMod — v2rayNG works for Trojan, VMess and VLESS too 📲\n\n"
        f"🤝 Still stuck? Message DEIZZEN: <code>{OWNER_USERNAME}</code>\n"
        f"🔗 <code>{OWNER_LINK}</code>"
    )


def help_markup():
    return inline([
        [_btn("💡 How It Works", "h")],
        [_contact_btn("💬 Contact Owner")],
        [_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")],
    ])


def _parse_days_answer(text):
    """Accept a positive whole number of days, with optional 'day(s)'."""
    raw = str(text or "").strip().lower()
    for suffix in (" days", " day", "d"):
        if raw.endswith(suffix):
            raw = raw[:-len(suffix)].strip()
            break
    if not raw.isdigit():
        return None
    days = int(raw)
    return days if days >= 1 else None


def _parse_data_answer(text):
    """Accept a positive GB amount, with optional 'GB'."""
    raw = str(text or "").strip().lower()
    if raw.endswith("gb"):
        raw = raw[:-2].strip()
    if not raw:
        return None
    try:
        gb = float(raw)
    except ValueError:
        return None
    if not math.isfinite(gb) or gb <= 0:
        return None
    return gb


def _parse_devices_answer(text):
    """Accept a positive whole number of devices."""
    raw = str(text or "").strip().lower()
    for suffix in (" devices", " device"):
        if raw.endswith(suffix):
            raw = raw[:-len(suffix)].strip()
            break
    if not raw.isdigit():
        return None
    devices = int(raw)
    return devices if devices >= 1 else None


def wiz_intro_text(protocol, first_name="there"):
    name = esc(first_name or "there")
    return (
        f"Wonderful to have you here, {name}! 🤗 Let's create something just for you ✨ "
        "What username 👤 would you like? Short and memorable works best 😊"
    )


def wiz_password_text(username):
    return (
        f"Lovely choice, {esc(username)}! 🎉 Now let's keep it safe 🔐 "
        "Type your password 🔑, or tap 🎲 Auto and I'll happily make one."
    )


def wiz_expiry_text(protocol="ssh"):
    return "Great going! 🙌 How many days ⏱️ would you like to stay connected 🌍?"


def wiz_data_text(protocol="ssh"):
    return "Nice! 😊 How much data 📊 will you need? Type the GB, or choose Unlimited ♾️"


def wiz_devices_text():
    return "Almost done! 💪 How many devices 📱💻 will be joining you?"


def trial_wiz_data_text():
    return ("Nice! 😊 How much data 📊 will you need for your free trial? "
            "Type the GB from 1 to 50 — up to 50 GB is allowed 🌍")


def trial_wiz_devices_text():
    return ("Almost done! 💪 How many devices 📱💻 will be joining you for your free trial? "
            "Type a number from 1 to 50 😊")


def _kv(icon, label, value):
    """Plain label with a monospace value, used on review and receipts."""
    return f"{esc(icon)} {esc(label)}: <code>{esc(value)}</code>"


def wiz_review_text(protocol, answers, plan, first_name="there"):
    title = PROTO_TITLE.get(protocol, str(protocol).upper())
    name = esc(first_name or "there")
    lines = [
        f"Looking good, {name}! 👀 Please check your details ✅ before we create your account.",
        "",
        _kv("👤", "Username", answers.get("username") or "—"),
    ]
    if protocol == "ssh":
        lines.append(_kv("🔑", "Password", answers.get("password") or "—"))
    lines.append(_kv(E["duration"], "Duration", _fmt_days(answers.get("days") or "—")))
    lines.append(_kv("📊", "Data", _fmt_gb(answers.get("quota_gb")) if "quota_gb" in answers else "—"))
    if protocol == "ssh":
        devices = answers.get("device_limit")
        devices_txt = "Unlimited" if devices == 0 else (str(devices) if devices else "—")
        lines.append(_kv("📱", "Devices", devices_txt))
    if protocol == "ssh" and (plan or {}).get("speed_mbps"):
        lines.append(_kv("⚡", "Speed", f"{plan.get('speed_mbps')} Mbps"))
    lines.append(_kv(E["account_type"], "Account type", title))
    return "\n".join(lines)


def wiz_markup(protocol, step, plan=None):
    if step == "password":
        buttons = [_btn("🎲 Auto", "ca"), _btn("🏠 Main Menu", "m:main"),
                   _btn("⬅️ Back", "cb"), _btn("❌ Cancel", "cx")]
    elif step == "expiry":
        buttons = [_btn(f"⏱️ {d} day" + ("s" if d != 1 else ""), f"ce:{d}")
                   for d in EXPIRY_OPTIONS]
        buttons += [_btn("🏠 Main Menu", "m:main"),
                    _btn("⬅️ Back", "cb"), _btn("❌ Cancel", "cx")]
    elif step == "data":
        buttons = [_btn("♾️ Unlimited", "cq:u"), _btn("🏠 Main Menu", "m:main"),
                   _btn("⬅️ Back", "cb"), _btn("❌ Cancel", "cx")]
    elif step == "devices":
        buttons = [_btn("♾️ Unlimited", "cd:u"), _btn("🏠 Main Menu", "m:main"),
                   _btn("⬅️ Back", "cb"), _btn("❌ Cancel", "cx")]
    elif step == "review":
        buttons = [_btn("🆕 Create Account", "cc"), _btn("🏠 Main Menu", "m:main"),
                   _btn("⬅️ Back", "cb"), _btn("❌ Cancel", "cx")]
    else:
        buttons = [_btn("⬅️ Back", "cb"), _btn("❌ Cancel", "cx"),
                   _btn("🏠 Main Menu", "m:main")]
    return inline([buttons])


def _rows_of(buttons, width=2):
    return [buttons[i:i + width] for i in range(0, len(buttons), width)]


def trial_wiz_review_text(protocol, answers, plan, first_name="there",
                          ends_at=None, tz_name=DEFAULT_TIMEZONE):
    title = PROTO_TITLE.get(protocol, str(protocol).upper())
    name = esc(first_name or "there")
    lines = [
        f"<b>🎁 Free trial account</b>",
        "",
        f"Please check your details, {name} ✅",
        "",
        _kv("👤", "Username", answers.get("username") or "—"),
    ]
    if protocol == "ssh":
        lines.append(_kv("🔑", "Password", answers.get("password") or "—"))
    lines.append(_kv(E["duration"], "Duration", "2 days"))
    lines.append(_kv("📊", "Data", _fmt_gb(answers.get("quota_gb")) if "quota_gb" in answers else "—"))
    if protocol == "ssh":
        devices = answers.get("device_limit")
        devices_txt = "Unlimited" if devices == 0 else (str(devices) if devices else "—")
        lines.append(_kv("📱", "Devices", devices_txt))
    if protocol == "ssh" and (plan or {}).get("speed_mbps"):
        lines.append(_kv("⚡", "Speed", f"{plan.get('speed_mbps'):g} Mbps"))
    lines.append(_kv(E["account_type"], "Account type", title))
    if ends_at:
        lines.append(_kv(E["expires"], "Expires",
                         f"{_fmt_local_datetime(ends_at, tz_name)} ({tz_name})"))
    return "\n".join(lines)


def trial_wiz_markup(protocol, step):
    if step == "password":
        buttons = [_btn("🎲 Auto", "ca"), _btn("⬅️ Back", "cb"),
                   _btn("❌ Cancel", "cx")]
    elif step == "review":
        buttons = [_btn("🆕 Create Account", "cc"), _btn("⬅️ Back", "cb"),
                   _btn("❌ Cancel", "cx")]
    else:
        buttons = [_btn("⬅️ Back", "cb"), _btn("❌ Cancel", "cx"),
                   _btn("🏠 Main Menu", "m:main")]
    return inline(_rows_of(buttons))


def creating_text(first_name="there"):
    return (
        f"One moment, {esc(first_name or 'there')}! ⏳ "
        "I'm creating your account right now 🚀"
    )


def success_text(first_name="there"):
    return (
        f"Hooray, {esc(first_name or 'there')}! 🎉 Your account is ready 🚀 "
        "Enjoy your connection 🌍"
    )


def done_text(protocol):
    title = PROTO_TITLE.get(protocol, str(protocol).upper())
    return (
        f"<b>🎉 {esc(title)} account details</b>\n\n"
        "Here is everything you need for this account 😊 Tap 📄 Copy All to keep it safe ✨"
    )


def done_markup(protocol):
    return inline([
        [_btn("📄 Copy All", f"cp:{protocol}"), _btn("🔗 Links", f"lk:{protocol}")],
        [_btn("🆕 Create Another", "db")],
        [_btn("🏠 Main Menu", "m:main")],
    ])


def receipt_blocks(receipt, limit=250):
    """Split a receipt into code blocks under Telegram's 256-char copy limit.

    Nothing is truncated: long lines and long links continue in the next block.
    """
    text = str(receipt or "")
    if not text:
        return [""]
    blocks, current, size = [], [], 0
    for line in text.splitlines() or [""]:
        if len(line) > limit:
            if current:
                blocks.append("\n".join(current))
                current, size = [], 0
            for i in range(0, len(line), limit):
                blocks.append(line[i:i + limit])
            continue
        add = len(line) + (1 if current else 0)
        if current and size + add > limit:
            blocks.append("\n".join(current))
            current, size = [], 0
            add = len(line)
        current.append(line)
        size += add
    if current:
        blocks.append("\n".join(current))
    return blocks


def receipt_copy_text(receipt):
    """Plain receipt text used when the user taps Copy All."""
    return str(receipt or "")


def receipt_message(receipt):
    """HTML message with the whole receipt in monospace blocks.

    Telegram copy only works on code text, so the title lives inside
    the block, never above it. Long receipts split, never truncate.
    """
    return "\n\n".join(f"<code>{esc(block)}</code>" for block in receipt_blocks(receipt))


def user_panel_text(user):
    name = esc(user.get("first_name") or "there") if user else "there"
    return (
        f"<b>👤 Your User Panel</b>\n\n"
        f"👋 Welcome back, {name}! This is your friendly hub 😊\n\n"
        "Tap 🆕 Create Account to start a new account, or open 📋 Menu for all your features ✨"
    )


def user_panel_markup(unread=0):
    return inline([
        [_btn("🆕 Create Account", "db"), _btn("📋 Menu", "mn")],
        [_btn("🎁 Invite a Friend", "iv"), _btn("⬅️ Back", "m:main")],
    ])


def setup_guide_text():
    return (
        "<b>📲 Setup Guide</b>\n\n"
        "Pick your app and follow the steps 🚀 Grab your details from 📂 My Accounts first ✨\n\n"
        "<b>📱 HTTP Custom (SSH)</b>\n"
        "1️⃣ Open HTTP Custom and tap the menu icon ☰\n"
        "2️⃣ Tap Import, then paste your SSH details 📋\n"
        "3️⃣ Enter your host, port, username and password 🔐\n"
        "4️⃣ Save the profile, then tap START ▶️\n\n"
        "<b>📱 HTTP Injector (SSH)</b>\n"
        "1️⃣ Open HTTP Injector and tap the three dots ⋮\n"
        "2️⃣ Choose Import, then paste your SSH details 📋\n"
        "3️⃣ Paste the payload from your account and save it 💾\n"
        "4️⃣ Tap START and enjoy 🌍\n\n"
        "<b>📱 NetMod (SSH)</b>\n"
        "1️⃣ Open NetMod and tap the plus sign ➕\n"
        "2️⃣ Choose SSH and fill in host, port, username and password 🔐\n"
        "3️⃣ Paste the payload, save, then connect ▶️\n\n"
        "<b>📱 v2rayNG (Trojan, VMess, VLESS)</b>\n"
        "1️⃣ Open v2rayNG and tap the plus sign ➕\n"
        "2️⃣ Choose Import from clipboard 📋\n"
        "3️⃣ Paste your share link from Show Details 🔗\n"
        "4️⃣ Tap the connect button and enjoy 🎉"
    )


def setup_guide_markup():
    return inline([[_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")]])


def tips_faq_text():
    return (
        "<b>💡 Tips & FAQ</b>\n\n"
        "<b>🔐 Keep your details safe</b>\n"
        "Never share your password or links with anyone 🤫\n\n"
        "<b>📶 Slow connection?</b>\n"
        "Try another network or move closer to your router 📡\n\n"
        "<b>📊 Check your data</b>\n"
        "Open 📊 My Data & Days to see how much is left ✨\n\n"
        "<b>📅 Account expired?</b>\n"
        "Tap 🗓️ Renew or ➕ Top Up and send a request — DEIZZEN will approve it soon 🙏\n\n"
        "<b>🤝 Still stuck?</b>\n"
        "Tap 💬 Support and send DEIZZEN a message — you'll get a reply right here 💬"
    )


def tips_faq_markup():
    return inline([
        [_btn("💬 Support", "sp"), _btn("⬅️ Back", "mn")],
        [_btn("🏠 Main Menu", "m:main")],
    ])


def support_intro_text(first_name="there"):
    return (
        "<b>💬 Support</b>\n\n"
        f"Hi {esc(first_name or 'there')}! 🤗 Tell me what's on your mind and I'll pass it straight to DEIZZEN ✍️ "
        "You'll get the reply right here in this chat 💬"
    )


def support_markup():
    return inline([[_btn("⬅️ Back", "mn"), _btn("❌ Cancel", "spx")]])


def topup_prompt_text(first_name="there", username=""):
    return (
        "<b>➕ Top Up data</b>\n\n"
        f"Great choice, {esc(first_name or 'there')}! ✨ How many GB would you like to add to "
        f"<code>{esc(username)}</code>? Type the GB amount — for example: 10 😊"
    )


def topup_requested_text(first_name="there", username="", gb=0):
    try:
        gb_txt = f"{float(gb):g} GB"
    except (TypeError, ValueError):
        gb_txt = str(gb)
    return (
        "<b>✅ Top-up requested</b>\n\n"
        f"All set, {esc(first_name or 'there')}! 🎉 I asked DEIZZEN to add {esc(gb_txt)} to "
        f"<code>{esc(username)}</code> ✨ You'll get a message here as soon as it's approved 🤝"
    )


# ------------------------------------------------------------------ monitor / account screens

ALERT_SWITCHES = (("expiry", "⏰", "Expiry reminders"),
                  ("data", "📊", "Data warnings"),
                  ("ann", "📢", "Announcements"))


def _bars(used, quota, cells=10):
    """Text meter built from the real used/quota bytes (10 cells)."""
    if not quota or quota <= 0:
        return ""
    ratio = max(0.0, min(1.0, float(used or 0) / float(quota)))
    filled = int(round(ratio * cells))
    return "▓" * filled + "░" * (cells - filled)


def _data_lines(used, quota):
    used = int(used or 0)
    quota = int(quota or 0)
    if quota > 0:
        left = max(0, quota - used)
        return [f"📊 Data: <code>{_bars(used, quota)}</code>",
                f"   Used {_fmt_bytes(used)} · Left {_fmt_bytes(left)} · Total {_fmt_bytes(quota)}"]
    return ["📊 Data: <code>♾️ Unlimited</code>",
            f"   Used {_fmt_bytes(used)}"]


def _device_word(limit):
    limit = int(limit or 0)
    if limit <= 0:
        return "Unlimited"
    return f"{limit} device" + ("" if limit == 1 else "s")


def monitor_home_text(first_name="there", overview=None):
    """Server Monitor overview: only this user's accounts, safe totals only."""
    name = esc(first_name or "there")
    ov = overview or {}
    lines = [f"<b>📡 {name}'s Server Monitor</b>"]
    if ov.get("total") is not None:
        lines.append(f"📂 Active accounts: {int(ov.get('active') or 0)} of {int(ov.get('total') or 0)}")
    if ov.get("online"):
        lines.append(f"🟢 Online now: {ov['online']}")
    if ov.get("data_today") is not None:
        lines.append(f"📅 Data today: {ov['data_today']}")
    if ov.get("data_month") is not None:
        lines.append(f"📈 This month: {ov['data_month']}")
    for acct in ov.get("accounts") or []:
        lines.append(f"👤 {esc(acct['username'])} ({esc(acct['proto'])}) "
                     f"{acct['dot']} {esc(acct['state'])}")
    if ov.get("updated"):
        lines.append(f"🕒 Updated {ov['updated']}")
    return "\n".join(lines)


def monitor_home_markup():
    return inline([
        [_btn("🔐 SSH", "mon:ssh"), _btn("🧬 Xray", "mon:xr")],
        [_btn("🔄 Refresh", "mon"), _btn("⬅️ Back", "mn")],
    ])


def monitor_empty_text(kind, first_name="there"):
    name = esc(first_name or "there")
    if kind == "ssh":
        return ("<b>🔐 SSH Accounts</b>\n\n"
                f"🌱 No SSH accounts yet, {name}! Tap 🆕 Create and let's make one 😊")
    return ("<b>🧬 Xray Accounts</b>\n\n"
            f"🌱 No Xray accounts yet, {name}! Tap 🆕 Create and let's make one 😊")


def monitor_empty_markup(kind):
    create = _btn("🆕 Create SSH", "c:ssh") if kind == "ssh" else _btn("🆕 Create Xray", "db")
    return inline([
        [create, _btn("⬅️ Back", "mon")],
        [_btn("🏠 Main Menu", "m:main")],
    ])


def monitor_list_markup():
    return inline([
        [_btn("⬅️ Back", "mon"), _btn("🏠 Main Menu", "m:main")],
    ])


def locked_account_text(reason, first_name="there"):
    name = esc(first_name or "there")
    first = {
        "expired": f"🔒 This account has expired, {name}.",
        "out_of_data": f"🔒 This account has run out of data, {name}.",
        "admin_off": f"🔒 This account was turned off by DEIZZEN, {name}.",
        "blocked": f"🔒 This account is blocked right now, {name}.",
    }.get(reason, f"🔒 This account is not active right now, {name}.")
    return f"<b>{first}</b>\nLet's get you back online 😊"


def locked_account_markup(back="mon"):
    return inline([
        [_btn("🗓️ Renew", "ren"), _contact_btn("💬 Contact DEIZZEN")],
        [_btn("⬅️ Back", back)],
    ])


def ssh_password_confirm_text(first_name="there"):
    name = esc(first_name or "there")
    return (f"<b>⚠️ Before you change it, {name}</b>\n"
            "Your old password will stop working 🔒\n"
            "Connected devices will be disconnected 📵\n"
            "Saved setups and config files using it\n"
            "must be updated with the new one 🔄\n\n"
            "Would you like to continue? 🤔")


def ssh_password_confirm_markup(account_id):
    aid = int(account_id)
    return inline([
        [_btn("✅ Yes, Continue", f"mo:pwy:{aid}"),
         _btn("❌ Keep Current", f"mo:pwk:{aid}")],
    ])


def ssh_new_password_text(first_name="there"):
    name = esc(first_name or "there")
    return ("<b>🔑 Choose a new password</b>\n\n"
            f"Type the new password, {name} 😊 Use 3 to 12 characters, "
            "with no colon or newline 🔐 Or tap 🎲 Auto and I'll happily make one.")


def ssh_new_password_markup(account_id):
    aid = int(account_id)
    return inline([
        [_btn("🎲 Auto", f"mo:pwa:{aid}"), _btn("❌ Keep Current", f"mo:pwk:{aid}")],
    ])


def ssh_devices_text(first_name="there", limit=0, note=None):
    name = esc(first_name or "there")
    limit = int(limit or 0)
    cur = "unlimited devices" if limit == 0 else _device_word(limit)
    lines = [f"<b>📱 You currently allow {cur} 😊</b>", ""]
    if note:
        lines += [note, ""]
    lines.append(f"How many would you like, {name}?")
    return "\n".join(lines)


def ssh_devices_markup(account_id):
    aid = int(account_id)
    return inline([
        [_btn("1️⃣ One", f"mo:devs:{aid}:1"), _btn("2️⃣ Two", f"mo:devs:{aid}:2")],
        [_btn("✏️ Other Number", f"mo:devo:{aid}"), _btn("♾️ Unlimited", f"mo:devs:{aid}:0")],
        [_btn("❌ Cancel", f"mo:pwk:{aid}")],
    ])


def ssh_devices_confirm_text(first_name="there", old_limit=0, new_limit=0):
    name = esc(first_name or "there")
    old_n = int(old_limit or 0)
    new_n = int(new_limit or 0)
    old_word = "Unlimited" if old_n == 0 else str(old_n)
    new_word = "Unlimited" if new_n == 0 else _device_word(new_n)
    return (f"<b>⚠️ Change from {old_word} to {new_word}? 🤔</b>\n\n"
            f"All set, {name}! This changes the device limit for your SSH account 📱")


def ssh_devices_confirm_markup(account_id, limit):
    aid = int(account_id)
    return inline([
        [_btn("✅ Yes, Change", f"mo:devy:{aid}:{int(limit)}"),
         _btn("❌ Keep Current", f"mo:pwk:{aid}")],
    ])


def ssh_devices_other_text(first_name="there", limit=0):
    name = esc(first_name or "there")
    limit = int(limit or 0)
    cur = "unlimited devices" if limit == 0 else _device_word(limit)
    return ("<b>✏️ Other number</b>\n\n"
            f"You currently allow {cur}, {name} 😊\n"
            "Type how many devices you'd like — a whole number above 0, for example: 4 🔢")


def ssh_devices_other_markup(account_id):
    aid = int(account_id)
    return inline([
        [_btn("❌ Keep Current", f"mo:pwk:{aid}"), _btn("🏠 Main Menu", "m:main")],
    ])


def ssh_turn_off_confirm_text(username, first_name="there"):
    name = esc(first_name or "there")
    return (f"<b>⚠️ Are you sure, {name}?</b>\n\n"
            f"Turning off <code>{esc(username)}</code> will disconnect connected devices 📵\n"
            "Your account, data and days stay safe ✅\n"
            "You can turn it back on any time 🔄")


def ssh_turn_off_confirm_markup(account_id):
    aid = int(account_id)
    return inline([
        [_btn("✅ Yes, Turn Off", f"mo:offy:{aid}"), _btn("❌ Keep Current", f"mo:pwk:{aid}")],
    ])


def turn_on_confirm_text(username, first_name="there"):
    name = esc(first_name or "there")
    return (f"<b>⚠️ Are you sure, {name}?</b>\n\n"
            f"Turn <code>{esc(username)}</code> back on? ▶️\n"
            "Your username, password, data and days stay the same ✅")


def turn_on_confirm_markup(account_id):
    aid = int(account_id)
    return inline([
        [_btn("✅ Yes, Turn On", f"mo:ony:{aid}"), _btn("❌ Keep Current", f"mo:pwk:{aid}")],
    ])


def disconnect_confirm_text(username=None, first_name="there"):
    return ("<b>✂️ End all current connections?</b>\n"
            "Your own devices will reconnect if auto-reconnect is on 🔁\n"
            "To keep someone else out, change your password 🔑")


def disconnect_confirm_markup(account_id, yes_cb=None, keep_cb=None, cancel_cb=None):
    aid = int(account_id)
    return inline([
        [_btn("✅ End Sessions", yes_cb or f"mo:disy:{aid}"),
         _btn("🔑 Change Password", keep_cb or f"mo:pw:{aid}")],
        [_btn("❌ Cancel", cancel_cb or f"mo:v:{aid}")],
    ])


def timezone_text(tz_name, first_name="there"):
    name = esc(first_name or "there")
    return (f"<b>🕰️ Time Zone</b>\n\n"
            f"Your time zone: <code>{esc(tz_name)}</code>\n\n"
            f"Pick a common zone below, {name}, or type any IANA name "
            "like <code>Europe/London</code> ✍️\n"
            "Dates, times, reminders and Today/This month totals use your zone 🕰️")


def timezone_markup(current_tz):
    rows = []
    btns = []
    for idx, zone in enumerate(COMMON_TIMEZONES):
        mark = "✅" if zone == current_tz else "🕰️"
        btns.append(_btn(f"{mark} {zone}", f"tz:i:{idx}"))
    for i in range(0, len(btns), 2):
        rows.append(btns[i:i + 2])
    rows.append([_btn("✏️ Type a Time Zone", "tz:t")])
    rows.append([_btn("⬅️ Back", "pf"), _btn("🏠 Main Menu", "m:main")])
    return inline(rows)


def xray_reset_confirm_text(first_name="there", protocol="vless"):
    name = esc(first_name or "there")
    cred_word = "password" if protocol == "trojan" else "ID"
    return (f"<b>⚠️ Are you sure, {name}?</b>\n\n"
            "Your username, data and days stay the same ✅\n"
            f"A new {cred_word} and link will be created 🆕\n"
            "The old ones will stop working 🚫\n"
            "You'll need to import the new link.")


def xray_reset_confirm_markup(account_id):
    aid = int(account_id)
    return inline([
        [_btn("✅ Yes, Reset", f"mo:rsty:{aid}"), _btn("❌ Keep Current", f"mo:pwk:{aid}")],
    ])


def cant_connect_intro_text(first_name="there"):
    name = esc(first_name or "there")
    return ("<b>🩺 Can't Connect?</b>\n\n"
            f"Let's sort this out, {name} 🤝\n"
            "Pick the account that's giving you trouble 😊")


def usage_history_intro_text(first_name="there"):
    name = esc(first_name or "there")
    return ("<b>🕘 Usage History</b>\n\n"
            f"Pick an account to see its recorded usage, {name} 😊")


def alerts_prefs(db, tg_id):
    """Per-user alert switches; all on by default."""
    from . import bot_store as bs
    prefs = {"expiry": True, "data": True, "ann": True}
    raw = bs.get_setting(db, f"alerts:{int(tg_id)}", "")
    if raw:
        try:
            data = json.loads(raw)
            for key in prefs:
                if key in data:
                    prefs[key] = bool(data[key])
        except Exception:
            pass
    return prefs


def alerts_set(db, tg_id, key, value):
    from . import bot_store as bs
    if key not in ("expiry", "data", "ann"):
        return None
    prefs = alerts_prefs(db, tg_id)
    prefs[key] = bool(value)
    bs.set_setting(db, f"alerts:{int(tg_id)}", json.dumps(prefs))
    return prefs


def alert_settings_text(prefs, first_name="there"):
    name = esc(first_name or "there")
    lines = ["<b>🔔 Alert Settings</b>", "",
             f"Choose what DEIZZEN may notify you about, {name} 😊 "
             "Tap a switch to turn it on or off.", ""]
    for key, icon, label in ALERT_SWITCHES:
        lines.append(f"{icon} {label}: " + ("✅ On" if prefs.get(key, True) else "❌ Off"))
    return "\n".join(lines)


def alert_settings_markup(prefs):
    def state(key):
        return "✅ On" if prefs.get(key, True) else "❌ Off"
    return inline([
        [_btn(f"⏰ Expiry reminders: {state('expiry')}", "as:exp"),
         _btn(f"📊 Data warnings: {state('data')}", "as:dat")],
        [_btn(f"📢 Announcements: {state('ann')}", "as:ann"), _btn("⬅️ Back", "mn")],
        [_btn("🏠 Main Menu", "m:main")],
    ])


def soon_markup(back="m:main"):
    return inline([
        [_btn("⬅️ Back", back), _btn("🏠 Main Menu", "m:main")],
    ])


def admin_panel_text(pending_count=0):
    return (
        "<b>👋 Welcome back, Admin!</b>\n\n"
        "Here is everything you need to run the stack today ✨ Pick an area below 👇"
    )


def admin_panel_markup(pending_count, renewal_count=0, topup_count=0, paid_count=0):
    return inline([
        [_btn(f"📨 Requests ({pending_count})", "rq:0"), _btn("👥 Users", "us:0")],
        [_btn("📂 Accounts", "aa:0"), _btn("📦 Plans", "pl")],
        [_btn(f"🗓️ Renewals ({renewal_count})", "rn:0"), _btn(f"➕ Top Ups ({topup_count})", "tp:0")],
        [_btn(f"💰 Paid Requests ({paid_count})", "pr:0"), _btn("🖥️ Server", "sv")],
        [_btn("🔔 Alerts", "alrt"), _btn("📢 Broadcast", "bc")],
        [_btn("💰 Sales", "sl"), _btn("🖥️ VPS Expiry", "vx")],
        [_btn("🛡️ Torrent", "tb"), _btn("🎁 Referrals", "rf")],
        [_btn("📜 Activity Log", "lg:0"), _btn("💾 Backup", "bk")],
        [_btn("⏸️ Maintenance", "mt"), _btn("📢 Notice", "mnt")],
        [_btn("📱 App Users", "apu:0"), _btn("⚡ Speed Limits", "spl")],
        [_btn("🏠 Main Menu", "m:main")],
    ])


def request_received_text(first_name):
    return (
        f"<b>✅ Thank you, {esc(first_name or 'there')}! Your request is in 🎉</b>\n\n"
        "It's waiting for DEIZZEN to review 🤝 We'll message you as soon as there's an answer ✨\n\n"
        f"⏳ Waiting a little longer? Reach DEIZZEN any time: <code>{OWNER_USERNAME}</code>"
    )


def _fmt_time(ts, tz_name):
    if not ts:
        return ""
    try:
        dt = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        local = dt.astimezone(_tz(tz_name))
        today = datetime.now(_tz(tz_name)).date()
        if local.date() == today:
            return local.strftime("Today, %H:%M")
        return local.strftime("%d %b, %H:%M")
    except Exception:
        return str(ts)


def _user_label(u):
    name = (u.get("first_name") or "there").strip() or "there"
    uname = (u.get("username") or "").strip()
    return f"{name} (@{uname})" if uname else name


def requests_text(pending, selected, page, tz_name):
    total = len(pending)
    if total == 0:
        return "<b>📨 Pending requests: 0</b>\n\n🎉 All caught up — no requests waiting.", []
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(0, page), pages - 1)
    start = page * PAGE_SIZE
    chunk = pending[start:start + PAGE_SIZE]
    if total == 1:
        u = chunk[0]
        text = (
            f"<b>📨 Pending requests: 1</b>\n\n"
            f"👤 {esc(_user_label(u))}\n"
            f"🆔 <code>{u['tg_id']}</code>\n"
            f"🕒 {esc(_fmt_time(u.get('requested_at'), tz_name))}"
        )
        rows = [
            [_btn("✅ Approve", "rqa"), _btn("❌ Reject", "rqr")],
            [_btn("💬 Ask a Question", f"aq:{u['tg_id']}")],
            [_btn("⬅️ Back", "ap")],
        ]
        return text, rows
    lines = [f"<b>📨 Pending requests: {total}</b>", f"Selected: {len(selected)}", ""]
    rows = []
    for u in chunk:
        mark = "☑️" if u["tg_id"] in selected else "⬜"
        lines.append(f"{mark} {esc(_user_label(u))}")
        rows.append([_btn(f"{mark} {_user_label(u)}", f"rq:{u['tg_id']}")])
    nav = []
    if page > 0:
        nav.append(_btn("◀️ Prev", f"rqp:{page - 1}"))
    if page < pages - 1:
        nav.append(_btn("▶️ Next", f"rqp:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([
        _btn("☑️ Select All", "rs"),
        _btn("⬜ Clear", "rc"),
    ])
    n = len(selected)
    rows.append([
        _btn(f"✅ Approve ({n})" if n else "✅ Approve", "rqa"),
        _btn(f"❌ Reject ({n})" if n else "❌ Reject", "rqr"),
    ])
    rows.append([_btn("⬅️ Back", "ap")])
    return "\n".join(lines), rows


def confirm_text(action, names):
    verb = "approve" if action == "approve" else "reject"
    lines = [f"<b>📨 {verb.capitalize()} {len(names)} request(s)?</b>", ""]
    for n in names[:20]:
        lines.append(f"• {esc(n)}")
    if len(names) > 20:
        lines.append(f"… and {len(names) - 20} more")
    lines.append("")
    lines.append("Nothing is sent until you confirm 😊")
    return "\n".join(lines)


def confirm_markup(action):
    cb = "rqac" if action == "approve" else "rqrc"
    return inline([
        [_btn("✅ Confirm", cb), _btn("❌ Cancel", "rq:0")],
        [_btn("⬅️ Back", "rq:0")],
    ])


def error_text():
    return (
        "💙 Oops — something went wrong on our side 😢\n\n"
        "Please tap Back and try again, or message DEIZZEN if it "
        "keeps happening 🤝"
    )


def error_markup(back="m:main"):
    return inline([
        [_btn("⬅️ Back", back)],
        [_contact_btn("💬 Contact DEIZZEN")],
    ])


def _generate_ssh_password(length=10):
    """Random password inside the 3-12 character SSH rule (letters + digits)."""
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _fmt_local_datetime(ts, tz_name):
    try:
        dt = datetime.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc).astimezone(_tz(tz_name))
        return dt.strftime("%d %b %Y, %H:%M")
    except Exception:
        return str(ts)


def _reset_xray_credential(db, protocol, username):
    """Give one Xray account a new ID (VLESS/VMess) or password (Trojan).

    Uses the existing Xray config helpers, validates and activates the
    config with rollback on failure, and updates the stored credential.
    The old credential stops working. Nothing is logged except the action.
    """
    import copy as _copy
    from . import xray_accounts as xa
    row = db.conn.execute(
        "SELECT * FROM accounts WHERE username=? AND protocol=? AND status!='deleted'",
        (username, protocol)).fetchone()
    if not row:
        raise ValueError("account not found")
    cfg_path = xa.xray_config_path()
    cfg = xa._load_config(cfg_path)
    inbound = xa._find_inbound(cfg, protocol)
    if not inbound:
        raise RuntimeError(f"no {protocol} inbound in xray config")
    previous = _copy.deepcopy(cfg)
    email = xa._make_email(username, protocol)
    settings = inbound.setdefault("settings", {})
    clients = settings.setdefault("clients", [])
    new_cred = xa._make_credential(protocol)
    suspended = row["status"] == "suspended"
    if suspended:
        # Stay off: remove the old entry and save the new credential for Turn On.
        settings["clients"] = [c for c in clients if c.get("email") != email]
    else:
        entry = xa._client_entry(protocol, username, new_cred)
        idx = next((i for i, c in enumerate(clients) if c.get("email") == email), None)
        if idx is None:
            clients.append(entry)
        else:
            clients[idx] = entry
    xa._save_validate_activate(cfg, cfg_path, previous)
    db.conn.execute(
        "INSERT INTO protocol_credentials (account_id, protocol, credential, active) "
        "VALUES (?, ?, ?, ?) ON CONFLICT(account_id, protocol) DO UPDATE SET "
        "credential=excluded.credential, active=excluded.active",
        (row["id"], protocol, new_cred, 0 if suspended else 1))
    db.conn.commit()
    db.log_operation("cli", f"{protocol}.reset", username, "ok")
    return {"username": username, "protocol": protocol, "credential": new_cred}


# ------------------------------------------------------------------ bot

class Bot:
    """Phase 1 multi-user bot.

    Backwards-compatible constructor: Bot(api, admin_id) as before,
    plus optional config (BOT_TIMEZONE) and an injected
    DB factory for tests. Conversation state lives in the DB
    (bot_conversations) so restarts lose nothing; `self.state` is a
    small in-memory cache kept for compatibility with older tests.
    """

    def __init__(self, api, admin_id, config=None, db_factory=None):
        self.api = api
        self.admin_id = str(admin_id)
        self.config = config or {}
        self._db_factory = db_factory
        self.state = {}
        self._start_keyboards = set()

    # -- config ---------------------------------------------------------
    def _cfg(self, key, default=""):
        return (self.config.get(key) or default) if isinstance(self.config, dict) else default

    def _tz_name(self):
        return self._cfg("BOT_TIMEZONE", DEFAULT_TIMEZONE) or DEFAULT_TIMEZONE

    def _user_tz_name(self, db, user):
        from . import bot_store as bs
        try:
            tz = bs.get_user_timezone(db, user["tg_id"])
        except Exception:
            tz = None
        return tz or self._tz_name()

    def _is_owner(self, user_id):
        return str(user_id) == self.admin_id

    # -- db -------------------------------------------------------------
    def _db(self):
        if self._db_factory is not None:
            return self._db_factory()
        from .db import DB
        return DB()

    # -- conversation state (persistent) --------------------------------
    def _save_state(self, db, chat_id, state):
        from . import bot_store as bs
        if state:
            bs.save_conversation(db, chat_id, state)
            self.state[chat_id] = state
        else:
            bs.clear_conversation(db, chat_id)
            self.state.pop(chat_id, None)

    def _load_state(self, db, chat_id):
        from . import bot_store as bs
        if chat_id in self.state:
            return self.state[chat_id]
        st = bs.load_conversation(db, chat_id)
        if st:
            self.state[chat_id] = st
        return st

    # -- sending helpers --------------------------------------------------
    def _send(self, chat_id, text, markup=None, parse_mode="HTML"):
        return self.api.send_message(chat_id, text, reply_markup=markup, parse_mode=parse_mode)

    def _show(self, chat_id, message_id, text, markup=None):
        """Edit the same message when we know it; else send a new one."""
        if message_id:
            try:
                return self.api.edit_message_text(chat_id, message_id, text, reply_markup=markup)
            except Exception:
                pass
        return self._send(chat_id, text, markup=markup)

    def _error_screen(self, chat_id, message_id=None):
        self._show(chat_id, message_id, error_text(), markup=error_markup())

    def _notify_admin(self, text, markup=None):
        try:
            self._send(int(self.admin_id), text, markup=markup)
        except Exception:
            pass

    def _ensure_start_keyboard(self, chat_id):
        """Send the persistent ▶️ Start reply key once per chat."""
        if chat_id in self._start_keyboards:
            return
        try:
            self.api.send_message(chat_id, START_KEY_HINT,
                                  reply_markup=start_reply_keyboard())
            self._start_keyboards.add(chat_id)
        except Exception:
            pass

    def _typing(self, chat_id):
        """Show the typing indicator; harmless when the API has no such method."""
        try:
            sender = getattr(self.api, "send_chat_action", None)
            if sender:
                sender(chat_id, "typing")
        except Exception:
            pass

    # -- entry point ------------------------------------------------------
    def handle(self, update):
        chat_id = None
        message_id = None
        try:
            self._handle(update)
        except Exception as exc:
            # Never go silent: log, tell the user, tell the admin.
            print(f"telegram handle error: {exc!r}", file=sys.stderr, flush=True)
            try:
                cb = update.get("callback_query") or {}
                msg = cb.get("message") or update.get("message") or {}
                chat_id = (msg.get("chat") or {}).get("id")
                message_id = msg.get("message_id")
                if cb:
                    self.api.answer_callback(cb.get("id", ""), "Something went wrong — please try again.")
                if chat_id is not None:
                    self._error_screen(chat_id, message_id)
                self._notify_admin(f"⚠️ Telegram bot error: {exc}")
            except Exception as notify_exc:
                print(f"telegram notify error: {notify_exc!r}", file=sys.stderr, flush=True)

    def _handle(self, update):
        cb = update.get("callback_query")
        if cb:
            self._handle_callback(cb)
            return
        msg = update.get("message") or {}
        sender = msg.get("from") or {}
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        user_id = sender.get("id")
        text = (msg.get("text") or "").strip()
        if chat_id is None or user_id is None:
            return
        first_name = sender.get("first_name") or ""
        username = sender.get("username") or ""
        message_id = msg.get("message_id")

        db = self._db()
        try:
            from . import bot_store as bs
            existing = bs.get_user(db, user_id)
            user = bs.upsert_user(db, user_id, first_name, username)
            is_owner = self._is_owner(user_id)
            if is_owner:
                user = bs.ensure_owner(db, user_id, first_name, username)
            self._ensure_start_keyboard(chat_id)

            cmd = text.split()[0].lower() if text else ""
            if cmd in ("/cancel", "cancel"):
                self._save_state(db, chat_id, None)
                self._route_home(db, chat_id, message_id, user, is_owner)
                return
            if cmd == "/start" or text == START_KEY_TEXT:
                self._save_state(db, chat_id, None)
                parts = text.split()
                if cmd == "/start" and len(parts) > 1 and parts[1].lower().startswith("ref_"):
                    try:
                        from . import referrals as rf
                        rf.capture(db, user_id, parts[1], is_new=(existing is None))
                    except Exception as exc:
                        print(f"referral capture error: {exc!r}", file=sys.stderr, flush=True)
                # Stage 2: phone sign-in start link (https://t.me/<bot>?start=<param>).
                if cmd == "/start" and len(parts) > 1 and not parts[1].lower().startswith("ref_"):
                    try:
                        from . import app_api as _app_api
                        cand = parts[1].strip()
                        if _app_api.pairing_open(db, cand, user_id):
                            self._show_app_link_prompt(db, chat_id, message_id, cand)
                            return
                        if _app_api.pairing_pending(db, cand):
                            self._show(
                                chat_id, message_id,
                                "<b>This sign-in link is already in use</b>\n\n"
                                "Another Telegram account opened this link. Nothing was linked.\n\n"
                                "Open the Deizzen Stack app and tap <b>Sign in with Telegram</b> again.",
                            )
                            return
                    except Exception as exc:
                        print(f"app link detect error: {exc!r}", file=sys.stderr, flush=True)
                self._handle_start(db, chat_id, message_id, user, is_owner)
                return
            # Stage 2: phone sign-in link sent as text or /link <param>.
            try:
                from . import app_api as _app_api
                parts = text.split()
                link_code = None
                if cmd == "/link" and len(parts) > 1:
                    cand = parts[1].strip()
                    if _app_api.pairing_open(db, cand, user_id):
                        link_code = cand
                elif text and not cmd.startswith("/") and _app_api.pairing_open(db, text.strip(), user_id):
                    link_code = text.strip()
                if link_code:
                    self._show_app_link_prompt(db, chat_id, message_id, link_code)
                    return
            except Exception as exc:
                print(f"app link detect error: {exc!r}", file=sys.stderr, flush=True)

            # Typed input only matters inside an active flow.
            st = self._load_state(db, chat_id) or {}
            flow = st.get("flow")
            if text == "":
                if flow in ("pay_msg", "pay_review"):
                    # A photo, sticker or other non-text instead of the code.
                    self._show(chat_id, message_id,
                               "<b>💙 Please send text</b>\n\n"
                               "Send your M-Pesa message or transaction code as text, "
                               "not a photo or file. Tap the typing box and paste it ✍️",
                               markup=paid_msg_prompt_markup(st.get("order") or ""))
                    return
                # Any non-text update outside a flow shows the home screen.
                self._route_home(db, chat_id, message_id, user, is_owner)
                return
            if flow in OWNER_FLOWS and not is_owner:
                self._save_state(db, chat_id, None)
                self._route_home(db, chat_id, message_id, user, is_owner)
                return
            if flow == "app_link":
                self._handle_app_link_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "paid_reply" and is_owner:
                self._handle_paid_reply_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "sales_search" and is_owner:
                self._handle_sales_search_text(db, chat_id, message_id, user, text)
                return
            if flow == "sales_msg" and is_owner:
                self._handle_sales_msg_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "ref_days" and is_owner:
                self._handle_ref_days_text(db, chat_id, message_id, user, text)
                return
            if flow == "maint_custom" and is_owner:
                self._handle_maint_custom_text(db, chat_id, message_id, user, text)
                return
            if flow == "maint_time" and is_owner:
                self._handle_maint_time_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "alert_disk" and is_owner:
                self._handle_alert_disk_text(db, chat_id, message_id, user, text)
                return
            if flow == "vps_date" and is_owner:
                self._handle_vps_date_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "backup_time" and is_owner:
                self._handle_backup_time_text(db, chat_id, message_id, user, text)
                return
            if flow == "backup_days" and is_owner:
                self._handle_backup_days_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "backup_days_pending" and is_owner:
                self._handle_backup(db, chat_id, message_id, user, "bu:days")
                return
            if flow in ("pay_msg", "pay_review") and not is_owner:
                self._handle_pay_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "ask_user" and is_owner:
                self._handle_ask_user_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "ask_wait" and is_owner:
                self._show(chat_id, message_id,
                           "⏳ Waiting for their reply. We'll show it here and notify you.",
                           markup=inline([[_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))
                return
            if flow == "admin_account_password" and is_owner:
                self._handle_account_password_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "plan_edit" and is_owner:
                self._handle_plan_edit_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "admin_add" and is_owner:
                self._handle_admin_add_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "admin_account_speed" and is_owner:
                self._handle_admin_account_speed_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "reply_owner":
                self._handle_user_reply(db, chat_id, message_id, user, text)
                return
            if flow == "support":
                self._handle_support_text(db, chat_id, message_id, user, text)
                return
            if flow == "renew":
                self._renew_entry(db, chat_id, message_id, user, is_owner)
                return
            if flow == "topup":
                self._handle_topup_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "timezone":
                if self._can_create(user, is_owner):
                    self._handle_timezone_text(db, chat_id, message_id, user, text)
                else:
                    self._save_state(db, chat_id, None)
                    self._route_home(db, chat_id, message_id, user, is_owner)
                return
            if flow == "app_reset_pw":
                if is_owner:
                    self._handle_app_reset_pw_text(db, chat_id, message_id, user, st, text)
                else:
                    self._save_state(db, chat_id, None)
                    self._route_home(db, chat_id, message_id, user, is_owner)
                return
            if flow == "admin_change_amount" and is_owner:
                self._handle_admin_change_amount_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "admin_request_reply" and is_owner:
                self._handle_admin_request_reply_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "admin_request_decline" and is_owner:
                self._handle_admin_request_decline_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "support_reply":
                self._handle_support_reply_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "mon_password":
                self._handle_monitor_password_text(db, chat_id, message_id, user, st, text)
                return
            if flow == "mon_devices":
                self._handle_monitor_devices_text(db, chat_id, message_id, user, st, text)
                return
            if text.lower() in ("create account", "➕ create account"):
                if is_owner or (user.get("status") == "approved"):
                    self._show_dashboard(db, chat_id, message_id, user)
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
                return
            if flow == "admin_search":
                kind = st.get("kind") or "users"
                self._save_state(db, chat_id, None)
                if kind == "users":
                    self._show_admin_users(db, chat_id, message_id, 0, search=text)
                else:
                    self._show_admin_accounts(db, chat_id, message_id, 0, search=text)
                return
            if flow == "broadcast":
                self._handle_broadcast_text(db, chat_id, message_id, user, text)
                return
            if flow == "create":
                self._handle_create_text(db, chat_id, message_id, user, is_owner, text)
                return
            # No flow: go home according to status.
            self._route_home(db, chat_id, message_id, user, is_owner)
        finally:
            db.close()

    # -- home routing by user status -------------------------------------
    def _handle_start(self, db, chat_id, message_id, user, is_owner):
        """/start shows the full welcome to owners, approved users and new users.

        Pending, rejected, blocked and suspended users keep their status screen.
        """
        status = (user.get("status") or "new") if user else "new"
        if is_owner or status in ("new", "approved"):
            self._save_state(db, chat_id, None)
            self._show_welcome(chat_id, message_id, user, is_owner)
        else:
            self._route_home(db, chat_id, message_id, user, is_owner)

    def _show_app_link_prompt(self, db, chat_id, message_id, link_code):
        """Ask the user to approve a phone sign-in link. Never links without YES."""
        self._save_state(db, chat_id, {"flow": "app_link", "code": link_code})
        code_line = ("Code: <code>" + esc(link_code) + "</code>\n\n") if len(link_code) <= 8 else ""
        self._show(
            chat_id, message_id,
            "<b>\U0001F4F1 Link this phone?</b>\n\n"
            + code_line +
            "Approve only if <b>you</b> started sign-in in the Deizzen Stack app right now.\n"
            "\u26A0\uFE0F Never approve someone else's sign-in. If another person sent you this link, "
            "reply <b>NO</b>.\n\n"
            "Reply <b>YES</b> to link this phone, or <b>NO</b> to cancel. "
            "The link works once and expires in 5 minutes.",
        )

    def _handle_app_link_text(self, db, chat_id, message_id, user, st, text):
        """Confirm or cancel a phone sign-in code. Never approves without a YES."""
        code = str(st.get("code") or "")
        answer = (text or "").strip().lower()
        try:
            tg_id = int(user["tg_id"])
            is_owner = self._is_owner(tg_id)
        except Exception:
            tg_id = 0
            is_owner = False
        self._save_state(db, chat_id, None)
        if answer in ("yes", "y", "ok", "confirm"):
            ok = False
            try:
                from . import app_api as _app_api
                ok = _app_api.confirm_pairing(db, code, tg_id)
            except Exception as exc:
                print(f"app link confirm error: {exc!r}", file=sys.stderr, flush=True)
            if ok:
                self._show(
                    chat_id, message_id,
                    "<b>\u2705 Phone linked</b>\n\n"
                    "Return to the Deizzen Stack app. It signs in now.\n\n"
                    "If this was not you, sign out in the app at once.",
                )
            else:
                self._show(
                    chat_id, message_id,
                    "<b>Link expired or already used</b>\n\n"
                    "Open the Deizzen Stack app and tap <b>Sign in with Telegram</b> again. "
                    "A link works one time and expires in 5 minutes.",
                )
        else:
            self._show(chat_id, message_id, "<b>\u274C Cancelled</b>\n\nNo phone was linked.")
        self._route_home(db, chat_id, message_id, user, is_owner)

    def _route_home(self, db, chat_id, message_id, user, is_owner):
        status = (user.get("status") or "new") if user else "new"
        if is_owner:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, main_text(user, True), markup=main_markup(True))
            return
        if status == "approved":
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, main_text(user, False), markup=main_markup(False))
        elif status == "pending":
            self._show(chat_id, message_id, pending_text(user.get("first_name")),
                       markup=status_markup(user.get("first_name"), "pending"))
        elif status == "rejected":
            self._show(chat_id, message_id, rejected_text(user.get("first_name")),
                       markup=status_markup(user.get("first_name"), "rejected"))
        elif status in ("blocked", "suspended"):
            self._show(chat_id, message_id, blocked_text(user.get("first_name"), status),
                       markup=status_markup(user.get("first_name"), status))
        else:
            self._save_state(db, chat_id, None)
            self._show_welcome(chat_id, message_id, user, False)

    def _show_welcome(self, chat_id, message_id, user, is_owner=False):
        first = (user.get("first_name") if user else "") or "there"
        status = (user.get("status") or "new") if user else "new"
        role = "owner" if is_owner else ("approved" if status == "approved" else "new")
        tz_name = (user or {}).get("timezone") or self._tz_name()
        self._show(chat_id, message_id, welcome_text(first, tz_name),
                   markup=welcome_markup(role))

    def _show_main(self, db, chat_id, message_id, user, is_owner):
        self._save_state(db, chat_id, None)
        self._show(chat_id, message_id, main_text(user, is_owner), markup=main_markup(is_owner))

    # -- callbacks ---------------------------------------------------------
    def _handle_callback(self, cb):
        msg = cb.get("message") or {}
        chat = msg.get("chat") or {}
        sender = cb.get("from") or {}
        chat_id = chat.get("id")
        message_id = msg.get("message_id")
        user_id = sender.get("id")
        data = (cb.get("data") or "").strip()
        if chat_id is None or user_id is None:
            return
        self.api.answer_callback(cb.get("id", ""))
        first_name = sender.get("first_name") or ""
        username = sender.get("username") or ""

        db = self._db()
        try:
            from . import bot_store as bs
            user = bs.upsert_user(db, user_id, first_name, username)
            is_owner = self._is_owner(user_id)
            if is_owner:
                user = bs.ensure_owner(db, user_id, first_name, username)
            self._ensure_start_keyboard(chat_id)
            status = user.get("status") or "new"

            # Admin surfaces: ADMIN_ID is checked EVERY time, with no code
            # and no session. Other users never reach an admin handler.
            if is_admin_callback(data) and not is_owner:
                self._show(chat_id, message_id, "🔒 This area is for DEIZZEN only.",
                           markup=error_markup())
                return

            # Leaving a typed conversation (Support, Top Up, new SSH password,
            # other device number) clears it, so the next typed message is
            # never mistaken for a pending request.
            _st = self._load_state(db, chat_id) or {}
            _flow = _st.get("flow")
            if _flow in ("support", "topup", "mon_password", "mon_devices",
                         "renew", "timezone", "admin_change_amount",
                         "admin_request_reply", "admin_request_decline",
                         "admin_add", "admin_account_speed", "pay_msg",
                         "pay_review", "paid_reply", "backup_time", "backup_days",
                         "backup_days_pending", "backup_found", "vps_date",
                         "alert_disk", "sales_search", "sales_msg", "ref_days",
                         "maint_custom", "maint_time", "maint_notice", "app_reset_pw"):
                _keep = ((_flow in ("renew", "topup") and data.startswith(("ren", "top")))
                         or (_flow == "timezone" and data.startswith("tz"))
                         or (_flow == "admin_add" and data.startswith("aa:add"))
                         or (_flow == "paid_reply" and data.startswith("pr:"))
                         or (_flow in ("backup_time", "backup_days", "backup_days_pending",
                                       "backup_found")
                             and data.startswith(("bk", "bu:", "br:", "bf:")))
                         or (_flow == "vps_date" and data.startswith("vx"))
                         or (_flow == "alert_disk" and data.startswith("sa"))
                         or (_flow in ("sales_search", "sales_msg") and data.startswith("sl"))
                         or (_flow == "ref_days" and data.startswith("rf"))
                         or (_flow in ("maint_custom", "maint_time", "maint_notice")
                             and data.startswith("mnt"))
                         or (_flow in ("pay_msg", "pay_review")
                             and data.startswith(("py:", "ct:")))
                         or (_flow in ("admin_change_amount", "admin_request_reply",
                                       "admin_request_decline")
                             and data.startswith(("rr:", "tp:"))))
                if not _keep:
                    self._save_state(db, chat_id, None)

            if data == "w":
                self._save_state(db, chat_id, None)
                if is_owner or status in ("new", "approved"):
                    self._show_welcome(chat_id, message_id, user, is_owner)
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "h":
                if is_owner or status in ("new", "approved"):
                    role = "owner" if is_owner else ("approved" if status == "approved" else "new")
                    self._show(chat_id, message_id, how_text(role), markup=how_markup(role))
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "ra":
                self._handle_request_access(db, chat_id, message_id, user, is_owner)
            elif data == "m:main":
                if is_owner or status == "approved":
                    self._show_main(db, chat_id, message_id, user, is_owner)
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "up":
                if is_owner or status == "approved":
                    self._show(chat_id, message_id, user_panel_text(user), markup=user_panel_markup())
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "iv" or data.startswith("iv:"):
                if is_owner or status == "approved":
                    self._show_invite(db, chat_id, message_id, user)
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "spx":
                self._save_state(db, chat_id, None)
                if is_owner or status == "approved":
                    self._show(chat_id, message_id, menu_text(user.get("first_name")), markup=menu_markup())
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "top":
                if is_owner or status == "approved":
                    self._save_state(db, chat_id, None)
                    self._show_topup_list(db, chat_id, message_id, user)
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data in ("rt", "ren") or data.startswith(("ren:", "rt:")):
                # Renew follows the subscription state: if the user has already
                # paid and the subscription is current, go straight to creating
                # an account; otherwise show the plans. Old renewal buttons from
                # earlier messages land here too and never create an old renewal
                # request.
                if is_owner or status == "approved":
                    self._renew_entry(db, chat_id, message_id, user, is_owner)
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "tz" or data.startswith("tz:"):
                self._handle_timezone_callback(db, chat_id, message_id, user, data)
            elif data == "gaid":
                self._handle_get_app_id(db, chat_id, message_id, user, chat_type=chat.get("type") or "")
            elif data == "ap":
                self._show_admin_panel(db, chat_id, message_id)
            elif data == "spl" or data.startswith("spl:"):
                self._handle_speed_limits(db, chat_id, message_id, user, data)
            elif data == "db":
                if is_owner or status == "approved":
                    self._show_dashboard(db, chat_id, message_id, user)
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "mn":
                if is_owner or status == "approved":
                    self._show(chat_id, message_id, menu_text(user.get("first_name")), markup=menu_markup())
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data in ("ma", "nt", "pf", "hl", "md", "sg", "ss", "tf", "sp",
                          "mon", "hc", "uh", "as"):
                if is_owner or status == "approved":
                    if data == "ma":
                        self._show_my_accounts(db, chat_id, message_id, user, include_terminal=is_owner)
                    elif data == "nt":
                        self._show_notifications(db, chat_id, message_id, user)
                    elif data == "pf":
                        self._show_profile(db, chat_id, message_id, user)
                    elif data == "hl":
                        self._show(chat_id, message_id, help_text(), markup=help_markup())
                    elif data == "md":
                        self._show_data_days(db, chat_id, message_id, user)
                    elif data == "sg":
                        self._show(chat_id, message_id, setup_guide_text(), markup=setup_guide_markup())
                    elif data == "ss":
                        self._show_user_server_status(chat_id, message_id, user)
                    elif data == "tf":
                        self._show(chat_id, message_id, tips_faq_text(), markup=tips_faq_markup())
                    elif data == "mon":
                        self._show_monitor_home(db, chat_id, message_id, user)
                    elif data == "hc":
                        self._show_cant_connect_list(db, chat_id, message_id, user)
                    elif data == "uh":
                        self._show_usage_list(db, chat_id, message_id, user)
                    elif data == "as":
                        self._show_alert_settings(db, chat_id, message_id, user)
                    else:
                        self._save_state(db, chat_id, {"flow": "support"})
                        self._show(chat_id, message_id,
                                   support_intro_text(user.get("first_name")), markup=support_markup())
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data.startswith(("ac:", "sd:", "rn:", "rr:", "tp:", "rt:", "ren:", "top:")):
                self._handle_account_callback(db, chat_id, message_id, user, is_owner, data)
            elif data.startswith("c:"):
                proto = data.split(":", 1)[1]
                if proto == "xr":
                    self._show_create_xray(db, chat_id, message_id, user, is_owner)
                else:
                    self._start_create(db, chat_id, message_id, user, is_owner, proto)
            elif data in ("ca", "cb", "cc", "cx") or data.startswith(("ce:", "cq:", "cd:", "cp:", "lk:")):
                self._handle_create_callback(db, chat_id, message_id, user, is_owner, data)
            elif data.startswith("aj:"):
                _parts = data.split(":")
                if len(_parts) == 3:
                    try:
                        bs.set_user_plan(db, int(_parts[1]), int(_parts[2]))
                        bs.log_activity(db, f"tg:{user_id}", "bot.plan_assign", _parts[1])
                        self._show_admin_user(db, chat_id, message_id, int(_parts[1]))
                    except (ValueError, TypeError):
                        self._show_plans(db, chat_id, message_id, user)
                else:
                    self._show_plans(db, chat_id, message_id, user)
            elif data == "pl" or data.startswith("pl:"):
                self._handle_plans(db, chat_id, message_id, user, data)
            elif data == "py" or data.startswith("py:"):
                self._handle_paid_callback(db, chat_id, message_id, user, is_owner, data)
            elif data.startswith("ag:"):
                self._handle_terms_callback(db, chat_id, message_id, user, is_owner, data)
            elif data.startswith("ct:"):
                self._handle_contact_callback(db, chat_id, message_id, user, data)
            elif data.startswith("pr:"):
                self._handle_admin_paid_callback(db, chat_id, message_id, user, data)
            elif data.startswith("sv") or data.startswith("so") or data.startswith("sw"):
                self._handle_server_callback(db, chat_id, message_id, user, data)
            elif data == "sub":
                # Old Subscribe button from earlier messages opens the plans.
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
            elif data == "tr" or data.startswith("tr:"):
                self._handle_trial_callback(db, chat_id, message_id, user, is_owner, data)
            elif data.startswith("sb:"):
                self._handle_subscription_callback(db, chat_id, message_id, user, data)
            elif data.startswith("us:") or data.startswith("ud:") or data.startswith("ua:"):
                self._handle_admin_users(db, chat_id, message_id, user, data)
            elif data.startswith("apu:") or data.startswith("apv:"):
                self._handle_admin_app_users(db, chat_id, message_id, user, data)
            elif data.startswith(("aa:", "ad:", "af:")):
                self._handle_admin_accounts(db, chat_id, message_id, user, data)
            elif data == "bc" or data.startswith(("ba:", "bd:")):
                self._handle_broadcast(db, chat_id, message_id, user, data)
            elif data == "alrt":
                self._show_alerts(db, chat_id, message_id)
            elif data == "sa" or data.startswith("sa:"):
                self._handle_server_alert_callback(db, chat_id, message_id, user, data)
            elif data == "sl" or data.startswith("sl:"):
                self._handle_sales_callback(db, chat_id, message_id, user, data)
            elif data == "tb" or data.startswith("tb:"):
                self._handle_torrent_callback(db, chat_id, message_id, user, data)
            elif data == "rf" or data.startswith("rf:"):
                self._handle_referrals_admin_callback(db, chat_id, message_id, user, data)
            elif data.startswith("lg:"):
                try:
                    _pg = int(data.split(":", 1)[1])
                except ValueError:
                    _pg = 0
                self._show_activity_log(db, chat_id, message_id, _pg)
            elif data == "vx" or data.startswith("vx:"):
                self._handle_vps_callback(db, chat_id, message_id, user, data)
            elif data == "bk" or data.startswith(("bu:", "br:", "bf:")):
                self._handle_backup(db, chat_id, message_id, user, data)
            elif data == "mt" or data.startswith("mt:"):
                self._handle_maintenance(db, chat_id, message_id, user, data)
            elif data == "mnt" or data.startswith("mnt:"):
                self._handle_notice_callback(db, chat_id, message_id, user, data)
            elif data.startswith("soon"):
                back = "ap" if data == "soon:admin" else "m:main"
                self._show(chat_id, message_id,
                           "🚧 This part is on its way!\n\n"
                           "Your accounts and panel are safe 😊 We're building "
                           "this feature for the next update ✨",
                           markup=soon_markup(back))
            elif data.startswith(("mon:", "mo:")):
                self._handle_monitor_callback(db, chat_id, message_id, user, is_owner, data)
            elif data.startswith("hc:"):
                self._handle_cant_connect_callback(db, chat_id, message_id, user, is_owner, data)
            elif data.startswith("uh:"):
                self._handle_usage_callback(db, chat_id, message_id, user, is_owner, data)
            elif data.startswith("as:"):
                self._handle_alert_callback(db, chat_id, message_id, user, is_owner, data)
            elif data.startswith("sp:"):
                self._start_support_reply(db, chat_id, message_id, data)
            elif data.startswith("aq:"):
                self._start_ask_user(db, chat_id, message_id, data)
            elif data == "rqa" or data == "rqr":
                action = "approve" if data == "rqa" else "reject"
                self._confirm_requests(db, chat_id, message_id, action)
            elif data in ("rqac", "rqrc"):
                action = "approve" if data == "rqac" else "reject"
                self._apply_requests(db, chat_id, message_id, user_id, action)
            elif data == "rs":
                pending = bs.pending_users(db)
                bs.set_selections(db, user_id, [u["tg_id"] for u in pending])
                self._show_requests(db, chat_id, message_id, user_id, 0)
            elif data == "rc":
                bs.clear_selections(db, user_id)
                self._show_requests(db, chat_id, message_id, user_id, 0)
            elif data.startswith("rqp:"):
                try:
                    page = int(data.split(":", 1)[1])
                except ValueError:
                    page = 0
                self._show_requests(db, chat_id, message_id, user_id, page)
            elif data.startswith("rq:"):
                raw = data.split(":", 1)[1]
                if raw == "0":
                    # "rq:0" is the requests-list page button (page 0),
                    # never a toggle for Telegram user 0.
                    self._show_requests(db, chat_id, message_id, user_id, 0)
                elif raw.isdigit():
                    self._toggle_request(db, chat_id, message_id, user_id, int(raw))
                else:
                    self._show_requests(db, chat_id, message_id, user_id, 0)
            elif data.startswith("bk:"):
                self._route_home(db, chat_id, message_id, user, is_owner)
            else:
                self._route_home(db, chat_id, message_id, user, is_owner)
        finally:
            db.close()

    # -- access requests ---------------------------------------------------
    def _handle_request_access(self, db, chat_id, message_id, user, is_owner):
        from . import bot_store as bs
        status = user.get("status") or "new"
        if is_owner:
            self._show_main(db, chat_id, message_id, user, True)
            return
        if status == "approved":
            self._show(chat_id, message_id, approved_text(user.get("first_name")),
                       markup=status_markup(user.get("first_name"), "approved"))
            return
        if status == "pending":
            self._show(chat_id, message_id, pending_text(user.get("first_name")),
                       markup=inline([[_contact_btn("💬 Contact Owner")]]))
            return
        if status in ("blocked", "suspended"):
            self._show(chat_id, message_id, blocked_text(user.get("first_name"), status),
                       markup=status_markup(user.get("first_name"), status))
            return
        if bs.maintenance_on(db):
            self._show(chat_id, message_id,
                       "🛠️ We're doing a little maintenance right now.\n\n"
                       "New requests are paused for a short while 😴 Please try again soon — existing accounts keep working fine 🌍",
                       markup=inline([[_contact_btn("💬 Contact Owner")]]))
            return
        # new or rejected -> one pending request
        updated = bs.request_access(db, user["tg_id"])
        bs.log_activity(db, f"tg:{user['tg_id']}", "bot.request_access", str(user["tg_id"]))
        self._show(chat_id, message_id, request_received_text(updated.get("first_name")),
                   markup=inline([[_contact_btn("💬 Contact Owner")]]))
        self._notify_admin(
            f"📨 New access request\n👤 {esc(_user_label(updated))}\n🆔 {updated['tg_id']}")

    # -- admin requests screens --------------------------------------------
    def _show_admin_panel(self, db, chat_id, message_id):
        self._save_state(db, chat_id, None)
        from . import bot_store as bs
        from . import paid_flow as pf
        pending = bs.pending_users(db)
        renewals = bs.list_pending_renewals(db)
        topups = bs.list_pending_topups(db)
        paid = pf.list_pending_orders(db)
        self._show(chat_id, message_id, admin_panel_text(len(pending)),
                   markup=admin_panel_markup(len(pending), len(renewals), len(topups),
                                             len(paid)))

    def _show_requests(self, db, chat_id, message_id, admin_tg_id, page):
        from . import bot_store as bs
        pending = bs.pending_users(db)
        selected = set(bs.get_selections(db, admin_tg_id)) & {u["tg_id"] for u in pending}
        text, rows = requests_text(pending, selected, page, self._tz_name())
        self._show(chat_id, message_id, text, markup=inline(rows))

    def _toggle_request(self, db, chat_id, message_id, admin_tg_id, target_tg_id):
        from . import bot_store as bs
        pending = bs.pending_users(db)
        ids = [u["tg_id"] for u in pending]
        if target_tg_id not in ids:
            self._show_requests(db, chat_id, message_id, admin_tg_id, 0)
            return
        selected = bs.get_selections(db, admin_tg_id)
        if target_tg_id in selected:
            selected = [x for x in selected if x != target_tg_id]
        else:
            selected = selected + [target_tg_id]
        bs.set_selections(db, admin_tg_id, selected)
        page = ids.index(target_tg_id) // PAGE_SIZE
        self._show_requests(db, chat_id, message_id, admin_tg_id, page)

    def _selected_pending(self, db, admin_tg_id):
        from . import bot_store as bs
        pending = bs.pending_users(db)
        selected = bs.get_selections(db, admin_tg_id)
        if len(pending) == 1 and not selected:
            return pending
        chosen = [u for u in pending if u["tg_id"] in set(selected)]
        return chosen

    def _confirm_requests(self, db, chat_id, message_id, action):
        from . import bot_store as bs
        chosen = self._selected_pending(db, self.admin_id)
        if not chosen:
            self._show(chat_id, message_id,
                       "📨 No requests selected yet.\n\nTap a name to select it first.",
                       markup=inline([[_btn("⬅️ Back", "rq:0")]]))
            return
        names = [_user_label(u) for u in chosen]
        self._show(chat_id, message_id, confirm_text(action, names),
                   markup=confirm_markup(action))

    def _apply_requests(self, db, chat_id, message_id, admin_tg_id, action):
        from . import bot_store as bs
        chosen = self._selected_pending(db, admin_tg_id)
        if not chosen:
            self._show_requests(db, chat_id, message_id, admin_tg_id, 0)
            return
        verb = "approve" if action == "approve" else "reject"
        new_status = "approved" if action == "approve" else "rejected"
        for u in chosen:
            bs.set_user_status(db, u["tg_id"], new_status)
            trial_granted = False
            if action == "approve":
                trial_granted = bs.grant_trial(db, u["tg_id"])
            bs.notify(db, u["tg_id"], f"access_{new_status}",
                      "🎉 Your access is approved!" if action == "approve"
                      else "💙 Your access request was not approved this time.")
            if trial_granted:
                bs.notify(db, u["tg_id"], "trial_ready",
                          "🎁 Your free trial is ready: 1 SSH and 1 Xray account for 2 days.")
            bs.log_activity(db, f"tg:{admin_tg_id}", f"bot.request_{verb}", str(u["tg_id"]))
            try:
                if action == "approve":
                    if trial_granted:
                        self._send(u["tg_id"], trial_text(u.get("first_name")),
                                   markup=trial_markup())
                    else:
                        self._send(u["tg_id"], approved_text(u.get("first_name")),
                                   markup=status_markup(u.get("first_name"), "approved"))
                else:
                    self._send(u["tg_id"], rejected_text(u.get("first_name")),
                               markup=status_markup(u.get("first_name"), "rejected"))
            except Exception:
                pass  # notification already stored in bot_notifications
        bs.clear_selections(db, admin_tg_id)
        names = ", ".join(esc(_user_label(u)) for u in chosen)
        self._show(chat_id, message_id,
                   f"✅ {verb.capitalize()}d {len(chosen)} request(s) — all done! 🎉\n\n{names}",
                   markup=inline([
                       [_btn(f"📨 Requests ({len(bs.pending_users(db))})", "rq:0"),
                        _btn("🛡️ Admin Panel", "ap")],
                       [_btn("🏠 Main Menu", "m:main")],
                   ]))

    # -- Ask a Question (owner <-> user) ----------------------------------
    def _start_ask_user(self, db, chat_id, message_id, data):
        from . import bot_store as bs
        try:
            tg = int(data.split(":", 1)[1])
        except (ValueError, IndexError):
            self._show_requests(db, chat_id, message_id, self.admin_id, 0)
            return
        target = bs.get_user(db, tg)
        if not target or target.get("status") != "pending":
            self._show_requests(db, chat_id, message_id, self.admin_id, 0)
            return
        self._save_state(db, chat_id, {"flow": "ask_user", "target_tg": tg})
        self._show(chat_id, message_id,
                   f"<b>💬 Ask a Question</b>\n\n"
                   f"Type the question you'd like to send to {esc(_user_label(target))} ✍️\n"
                   "Their reply will come back to you right here 💬",
                   markup=inline([[_btn("⬅️ Back", "rq:0"), _btn("🏠 Main Menu", "m:main")]]))

    def _handle_ask_user_text(self, db, chat_id, message_id, user, st, text):
        from . import bot_store as bs
        target = bs.get_user(db, st.get("target_tg"))
        self._save_state(db, chat_id, {"flow": "ask_wait", "target_tg": st.get("target_tg")})
        if not target:
            self._show(chat_id, message_id,
                       "💙 That user is no longer available right now 😢 Please pick another request from the list 🤝",
                       markup=inline([[_btn("⬅️ Back", "rq:0"), _btn("🏠 Main Menu", "m:main")]]))
            return
        question = (
            "<b>💬 Question from DEIZZEN</b>\n\n"
            f"{esc(text)}\n\n"
            "Reply here and DEIZZEN will see it 😊"
        )
        delivered = True
        try:
            self._send(target["tg_id"], question)
        except Exception:
            delivered = False
        try:
            bs.save_conversation(db, target["tg_id"], {"flow": "reply_owner"})
            self.state[target["tg_id"]] = {"flow": "reply_owner"}
        except Exception:
            pass
        bs.log_activity(db, f"tg:{self.admin_id}", "bot.ask_user", str(target["tg_id"]))
        if delivered:
            msg = (f"✅ Question sent to {esc(_user_label(target))} 🎉\n\n"
                   "Their reply will appear right here 💬")
        else:
            msg = (f"💙 I couldn't message {esc(_user_label(target))} right now 😢\n\n"
                   "They may have blocked the bot or not started it yet 🤝")
        self._show(chat_id, message_id, msg,
                   markup=inline([[_btn("⬅️ Back", "rq:0"), _btn("🏠 Main Menu", "m:main")]]))

    def _handle_user_reply(self, db, chat_id, message_id, user, text):
        from . import bot_store as bs
        name = esc(_user_label(user))
        admin_msg = (f"<b>💬 Reply from {name}</b>\n\n{esc(text)}")
        try:
            bs.save_conversation(db, int(self.admin_id), {"flow": "ask_wait"})
            self.state.pop(int(self.admin_id), None)
            self._send(int(self.admin_id), admin_msg,
                       markup=inline([[_btn("📨 Requests", "rq:0"), _btn("🛡️ Admin Panel", "ap")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
        except Exception:
            pass
        self._save_state(db, chat_id, None)
        bs.log_activity(db, f"tg:{user['tg_id']}", "bot.question_reply", str(self.admin_id))
        thanks = (f"<b>✅ Thanks, {esc(user.get('first_name') or 'there')}!</b>\n\n"
                  "Your reply was sent to DEIZZEN 🤝")
        if user.get("status") == "pending":
            self._show(chat_id, message_id, thanks,
                       markup=status_markup(user.get("first_name"), "pending"))
        elif self._is_owner(user["tg_id"]) or user.get("status") == "approved":
            self._show(chat_id, message_id, thanks, markup=main_markup(self._is_owner(user["tg_id"])))
        else:
            self._route_home(db, chat_id, message_id, user, False)

    # -- dashboard + account creation wizard (Phase 2) ---------------------
    def _can_create(self, user, is_owner):
        return bool(is_owner or (user and user.get("status") == "approved"))

    def _on_trial_plan(self, db, user):
        from . import bot_store as bs
        if not user:
            return False
        try:
            st = bs.trial_state(db, user["tg_id"])
        except Exception:
            return False
        if not st.get("granted"):
            return False
        plan = _plan_for(db, user) or {}
        return (plan.get("name") or "").lower() == "trial"

    def _show_trial_home(self, db, chat_id, message_id, user):
        from . import bot_store as bs
        first = (user.get("first_name") if user else "") or "there"
        tz_name = self._user_tz_name(db, user)
        st = bs.trial_state(db, user["tg_id"])
        if st.get("ended"):
            self._show(chat_id, message_id, trial_ended_text(first),
                       markup=trial_ended_markup())
            return
        if st.get("ssh_used") and st.get("xray_used"):
            self._show(chat_id, message_id, trial_limit_text(first),
                       markup=trial_limit_markup())
            return
        lines = [trial_text(first)]
        if st.get("ends_at"):
            lines += ["", f"⏳ Ends: {esc(_fmt_local_datetime(st['ends_at'], tz_name))} "
                           f"({esc(tz_name)})"]
        accts = bs.trial_accounts(db, user["tg_id"])
        for a in accts:
            if (a.get("status") or "").lower() == "deleted":
                continue
            lines.append(f"{self._acct_status_dot(a)} {esc(a['username'])} · {esc(a['protocol'].upper())}")
        self._show(chat_id, message_id, "\n".join(lines), markup=trial_markup())

    def _show_create_xray(self, db, chat_id, message_id, user, is_owner):
        """The user picked Xray: ask which Xray type to create."""
        from . import paid_flow as pf
        if not self._can_create(user, is_owner):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        first = (user.get("first_name") if user else "") or "there"
        sub = pf.get_subscription(db, user["tg_id"])
        if sub:
            self._save_state(db, chat_id, None)
            if not pf.subscription_is_current(sub):
                self._show(chat_id, message_id, paid_expired_text(first),
                           markup=inline([[_btn("💳 View Plans", "py"),
                                          _btn("🏠 Menu", "m:main")]]))
                return
            allowed = pf.available_protocols(db, sub)
            if not allowed:
                self._show(chat_id, message_id, paid_limit_text(first, sub),
                           markup=paid_limit_markup())
                return
            has_ssh = "ssh" in allowed
            has_xray = any(p in XRAY_PROTOCOLS for p in allowed)
            if not has_xray:
                self._show(chat_id, message_id,
                           "<b>📂 Account not in your plan</b>\n\n"
                           "Your plan allows: SSH only.\n"
                           f"Pick one of those, {esc(first)} 😊",
                           markup=paid_picker_markup(allowed))
                return
            self._show(chat_id, message_id, create_xray_text(first),
                       markup=create_xray_markup(back="db" if has_ssh else "up"))
            return
        if self._on_trial_plan(db, user):
            self._handle_trial_callback(db, chat_id, message_id, user, is_owner, "tr:xr")
            return
        self._save_state(db, chat_id, None)
        self._show(chat_id, message_id, create_xray_text(first),
                   markup=create_xray_markup(back="db"))

    def _show_dashboard(self, db, chat_id, message_id, user):
        from . import paid_flow as pf
        sub = pf.get_subscription(db, user["tg_id"])
        if sub:
            self._show_paid_create_entry(db, chat_id, message_id, user, sub)
            return
        if self._on_trial_plan(db, user):
            self._show_trial_home(db, chat_id, message_id, user)
            return
        self._save_state(db, chat_id, None)
        self._show(chat_id, message_id, dashboard_text(user), markup=dashboard_markup())

    def _wiz_step(self, protocol, answers, trial=False, paid=False):
        if not answers.get("username"):
            return "username"
        if protocol == "ssh" and not answers.get("password"):
            return "password"
        if trial:
            if "quota_gb" not in answers:
                return "data"
            if protocol == "ssh" and "device_limit" not in answers:
                return "devices"
            return "review"
        if not paid and not answers.get("days"):
            return "expiry"
        if "quota_gb" not in answers:
            return "data"
        if protocol == "ssh" and "device_limit" not in answers:
            return "devices"
        return "review"

    def _show_wiz(self, db, chat_id, message_id, user, st):
        from . import bot_store as bs
        from . import paid_flow as pf
        protocol = st.get("protocol") or "ssh"
        answers = st.get("answers") or {}
        trial = bool(st.get("trial"))
        paid_mode = bool(st.get("paid"))
        plan = _plan_for(db, user)
        first = (user.get("first_name") if user else "") or "there"
        step = self._wiz_step(protocol, answers, trial=trial, paid=paid_mode)
        st["step"] = step
        self._save_state(db, chat_id, st)
        if step == "username":
            text = wiz_intro_text(protocol, first)
        elif step == "password":
            text = wiz_password_text(answers.get("username") or "")
        elif step == "expiry":
            text = wiz_expiry_text(protocol)
        elif step == "data":
            text = trial_wiz_data_text() if trial else wiz_data_text(protocol)
        elif step == "devices":
            text = trial_wiz_devices_text() if trial else wiz_devices_text()
        elif paid_mode:
            tz_name = self._user_tz_name(db, user)
            sub = pf.get_subscription_by_id(db, st.get("sub_id")) or \
                pf.get_subscription(db, user["tg_id"])
            plan_row = (pf.plan((sub or {}).get("plan_key")) or {}).get("label") or ""
            now_dt = datetime.now(timezone.utc)
            if sub and sub.get("expires_at"):
                ends_at = sub["expires_at"]
            elif sub:
                days_pending = int(sub.get("days_pending") or sub.get("days") or 0)
                ends_at = (now_dt + timedelta(days=days_pending)).strftime("%Y-%m-%dT%H:%M:%SZ")
            else:
                ends_at = ""
            days_txt = _fmt_days(pf.days_left(sub, now_dt) if sub else 0)
            expires_txt = (_fmt_local_datetime(ends_at, tz_name) + f" ({tz_name})") if ends_at else ""
            text = paid_wiz_review_text(protocol, answers, plan_row, days_txt,
                                        expires_txt, first)
        elif trial:
            tz_name = self._user_tz_name(db, user)
            tst = bs.trial_state(db, user["tg_id"])
            ends_at = tst.get("ends_at") or (
                datetime.now(timezone.utc) + timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
            text = trial_wiz_review_text(protocol, answers, plan, first, ends_at, tz_name)
        else:
            text = wiz_review_text(protocol, answers, plan, first)
        markup = (trial_wiz_markup(protocol, step) if trial
                  else wiz_markup(protocol, step, plan))
        self._show(chat_id, message_id, text, markup=markup)

    def _start_trial_wiz(self, db, chat_id, message_id, user, protocol):
        st = {"flow": "create", "protocol": protocol, "answers": {},
              "step": "username", "trial": True}
        self._show_wiz(db, chat_id, message_id, user, st)

    def _handle_trial_callback(self, db, chat_id, message_id, user, is_owner, data):
        from . import bot_store as bs
        if not self._can_create(user, is_owner):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        if not self._on_trial_plan(db, user):
            self._show_dashboard(db, chat_id, message_id, user)
            return
        first = (user.get("first_name") if user else "") or "there"
        tst = bs.trial_state(db, user["tg_id"])
        if tst.get("ended"):
            self._show(chat_id, message_id, trial_ended_text(first),
                       markup=trial_ended_markup())
            return
        if data in ("tr", "tr:home"):
            self._show_trial_home(db, chat_id, message_id, user)
            return
        if data == "tr:xr":
            if tst.get("xray_used"):
                self._show(chat_id, message_id, trial_limit_text(first),
                           markup=trial_limit_markup())
                return
            self._show(chat_id, message_id, trial_xray_text(first),
                       markup=trial_xray_markup())
            return
        if data.startswith("tr:x:"):
            protocol = data.split(":", 2)[2]
            if protocol not in XRAY_PROTOCOLS:
                self._show_trial_home(db, chat_id, message_id, user)
                return
            if tst.get("xray_used"):
                self._show(chat_id, message_id, trial_limit_text(first),
                           markup=trial_limit_markup())
                return
            self._start_trial_wiz(db, chat_id, message_id, user, protocol)
            return
        if data == "tr:ssh":
            if tst.get("ssh_used"):
                self._show(chat_id, message_id, trial_limit_text(first),
                           markup=trial_limit_markup())
                return
            self._start_trial_wiz(db, chat_id, message_id, user, "ssh")
            return
        self._show_trial_home(db, chat_id, message_id, user)

    def _handle_subscription_callback(self, db, chat_id, message_id, admin, data):
        # Legacy only: resolves old pending Standard requests from old admin
        # messages. New requests cannot be created; users never reach this.
        from . import bot_store as bs
        parts = data.split(":")
        if len(parts) != 3 or parts[1] not in ("a", "d"):
            self._show_admin_panel(db, chat_id, message_id)
            return
        try:
            sub_id = int(parts[2])
        except ValueError:
            self._show_admin_panel(db, chat_id, message_id)
            return
        sub = bs.get_subscription(db, sub_id)
        if not sub:
            self._show_admin_panel(db, chat_id, message_id)
            return
        approved = parts[1] == "a"
        if sub.get("status") == "pending":
            bs.decide_subscription(db, sub_id, approved)
        target = bs.get_user(db, sub["tg_id"])
        if not target:
            self._show_admin_panel(db, chat_id, message_id)
            return
        name = target.get("first_name") or "there"
        if approved:
            standard = bs.get_plan(db, name="Standard")
            if standard:
                bs.set_user_plan(db, target["tg_id"], standard["id"])
        kind = "subscription_approved" if approved else "subscription_declined"
        msg = subscribe_result_text(name, approved=approved)
        bs.notify(db, target["tg_id"], kind, msg)
        try:
            self._send(target["tg_id"], msg,
                       markup=inline([[_btn("👤 User Panel", "up"), _btn("🏠 Main Menu", "m:main")]]))
        except Exception:
            pass
        bs.log_activity(db, f"tg:{admin['tg_id']}",
                        "bot.subscription_approve" if approved else "bot.subscription_decline",
                        str(target["tg_id"]))
        self._show(chat_id, message_id,
                   f"<b>{'✅ Standard approved' if approved else '🚫 Standard declined'} "
                   f"for {esc(_user_label(target))}</b>",
                   markup=inline([[_btn("🛡️ Admin Panel", "ap"), _btn("🏠 Main Menu", "m:main")]]))

    def _start_create(self, db, chat_id, message_id, user, is_owner, protocol):
        from . import bot_store as bs
        from . import paid_flow as pf
        if protocol not in PROTOCOLS:
            self._show_dashboard(db, chat_id, message_id, user)
            return
        if not self._can_create(user, is_owner):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        sub = pf.get_subscription(db, user["tg_id"])
        if sub:
            self._start_paid_create(db, chat_id, message_id, user, protocol, sub)
            return
        if self._on_trial_plan(db, user):
            from . import bot_store as bs
            tst = bs.trial_state(db, user["tg_id"])
            first = (user.get("first_name") if user else "") or "there"
            if tst.get("ended"):
                self._show(chat_id, message_id, trial_ended_text(first),
                           markup=trial_ended_markup())
                return
            used = tst.get("ssh_used") if protocol == "ssh" else tst.get("xray_used")
            if used:
                self._show(chat_id, message_id, trial_limit_text(first),
                           markup=trial_limit_markup())
                return
            self._show_trial_home(db, chat_id, message_id, user)
            return
        if bs.maintenance_on(db) and not is_owner:
            self._show(chat_id, message_id,
                       "🛠️ We're doing a little maintenance right now.\n\n"
                       "New accounts are paused for a short while 😴 Please try again soon — existing connections keep working fine 🌍",
                       markup=inline([[_btn("✨ Dashboard", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        plan = _plan_for(db, user)
        count = bs.count_user_accounts(db, user["tg_id"]) if user else 0
        max_accounts = int((plan or {}).get("max_accounts") or 0)
        if max_accounts and count >= max_accounts:
            self._show(chat_id, message_id,
                       f"📂 You've reached your plan limit of {max_accounts} account(s) 😊\n\n"
                       f"Message DEIZZEN at {OWNER_USERNAME} if you'd like more ✨",
                       markup=inline([[_btn("⬅️ Back", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        st = {"flow": "create", "protocol": protocol, "answers": {}, "step": "username"}
        self._show_wiz(db, chat_id, message_id, user, st)

    def _wiz_limit(self, db, chat_id, message_id, user, st, step, message):
        protocol = st.get("protocol") or "ssh"
        first = (user.get("first_name") if user else "") or "there"
        self._show(
            chat_id, message_id,
            f"<b>💙 That's the free trial limit, {esc(first)}!</b>\n\n{esc(message)}",
            markup=trial_wiz_markup(protocol, step),
        )

    def _trial_data_limit(self, db, chat_id, message_id, user, st):
        self._wiz_limit(
            db, chat_id, message_id, user, st, "data",
            f"The free trial allows up to {TRIAL_MAX_DATA_GB} GB 📊 of data. "
            f"Please type a number from 1 to {TRIAL_MAX_DATA_GB} 😊")

    def _trial_devices_limit(self, db, chat_id, message_id, user, st):
        self._wiz_limit(
            db, chat_id, message_id, user, st, "devices",
            f"The free trial allows up to {TRIAL_MAX_DEVICES} devices 📱💻. "
            f"Please type a number from 1 to {TRIAL_MAX_DEVICES} 😊")

    def _wiz_error(self, db, chat_id, message_id, user, st, message):
        protocol = st.get("protocol") or "ssh"
        trial = bool(st.get("trial"))
        step = self._wiz_step(protocol, st.get("answers") or {}, trial=trial)
        if st.get("step"):
            step = st.get("step")
        markup = trial_wiz_markup(protocol, step) if trial else wiz_markup(protocol, step)
        self._show(
            chat_id, message_id,
            f"<b>💙 Oops — let's try that again</b>\n\n{esc(message)}",
            markup=markup,
        )

    def _handle_create_text(self, db, chat_id, message_id, user, is_owner, text):
        st = self._load_state(db, chat_id) or {}
        if st.get("flow") != "create":
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        if not self._can_create(user, is_owner):
            self._save_state(db, chat_id, None)
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        protocol = st.get("protocol") or "ssh"
        answers = st.get("answers") or {}
        trial = bool(st.get("trial"))
        paid_mode = bool(st.get("paid"))
        step = self._wiz_step(protocol, answers, trial=trial, paid=paid_mode)
        if step == "username":
            clean, err = validate_field(protocol, "username", text)
            if err:
                self._wiz_error(
                    db, chat_id, message_id, user, st,
                    "Oops, that username doesn't look quite right 🙈 Please use 1 to 32 "
                    "letters, numbers, dots, underscores or hyphens — for example: ali_2026 😊")
                return
            if username_taken(db, protocol, clean):
                first = (user.get("first_name") if user else "") or "there"
                self._wiz_error(
                    db, chat_id, message_id, user, st,
                    f"Ah, that username is already taken, {first} 🙈 Please pick another "
                    "one — for example: ali_2026 😊")
                return
            answers["username"] = clean
        elif step == "password":
            clean, err = validate_field(protocol, "password", text)
            if err or not clean:
                self._wiz_error(
                    db, chat_id, message_id, user, st,
                    "That password needs 3 to 12 characters, with no colon or newline 🙈 "
                    "Try something like moon42 — or tap 🎲 Auto and I'll make one for you 😊")
                return
            answers["password"] = clean
        elif step == "expiry":
            days = _parse_days_answer(text)
            if days is None:
                self._wiz_error(
                    db, chat_id, message_id, user, st,
                    "Please type a whole number of days, 1 or more — for example: 30 😊")
                return
            answers["days"] = days
        elif step == "data":
            gb = _parse_data_answer(text)
            if gb is None:
                msg = ("Please type a number of GB from 1 to 50 — for example: 20 😊"
                       if trial else
                       "Please type a number of GB above 0 — for example: 20 😊 Or tap ♾️ Unlimited.")
                self._wiz_error(db, chat_id, message_id, user, st, msg)
                return
            if trial and gb > TRIAL_MAX_DATA_GB:
                self._trial_data_limit(db, chat_id, message_id, user, st)
                return
            answers["quota_gb"] = gb
        elif step == "devices":
            devices = _parse_devices_answer(text)
            if devices is None:
                msg = ("Please type a whole number from 1 to 50 — for example: 5 😊"
                       if trial else
                       "Please type a whole number, 1 or more — for example: 2 😊 Or tap ♾️ Unlimited.")
                self._wiz_error(db, chat_id, message_id, user, st, msg)
                return
            if trial and devices > TRIAL_MAX_DEVICES:
                self._trial_devices_limit(db, chat_id, message_id, user, st)
                return
            answers["device_limit"] = devices
        else:
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        st["answers"] = answers
        self._show_wiz(db, chat_id, message_id, user, st)

    def _handle_create_callback(self, db, chat_id, message_id, user, is_owner, data):
        st = self._load_state(db, chat_id) or {}
        if data.startswith(("cp:", "lk:")):
            protocol = data.split(":", 1)[1]
            receipt = (st.get("receipt") or "") if st.get("flow") == "done" else ""
            if st.get("flow") == "done" and protocol == st.get("protocol") and receipt:
                if data.startswith("cp:"):
                    self._show(chat_id, message_id, receipt_message(receipt), markup=done_markup(protocol))
                else:
                    links = [ln for ln in receipt.splitlines() if "://" in ln]
                    body = "\n\n".join(f"<code>{esc(ln)}</code>" for ln in links) or "🔗 Your link is in the Copy All details."
                    self._show(chat_id, message_id, f"🔗 Your {PROTO_TITLE[protocol]} link\n\n{body}", markup=done_markup(protocol))
                return
            self._show_dashboard(db, chat_id, message_id, user)
            return
        if st.get("flow") != "create":
            if self._can_create(user, is_owner):
                self._show_dashboard(db, chat_id, message_id, user)
            else:
                self._route_home(db, chat_id, message_id, user, is_owner)
            return
        if not self._can_create(user, is_owner):
            self._save_state(db, chat_id, None)
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        protocol = st.get("protocol") or "ssh"
        answers = st.get("answers") or {}
        trial = bool(st.get("trial"))
        paid_mode = bool(st.get("paid"))
        plan = _plan_for(db, user)
        if data == "cx":
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       "❌ No problem — nothing was created 😊\n\nYour dashboard is ready whenever you are ✨",
                       markup=inline([[_btn("✨ Dashboard", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        if data == "cb":
            step = self._wiz_step(protocol, answers, trial=trial, paid=paid_mode)
            if step == "username":
                if trial:
                    self._save_state(db, chat_id, None)
                    self._show_trial_home(db, chat_id, message_id, user)
                    return
                self._show_dashboard(db, chat_id, message_id, user)
                return
            if trial:
                if step == "password":
                    answers.pop("username", None)
                elif step == "data":
                    if protocol == "ssh":
                        answers.pop("password", None)
                    else:
                        answers.pop("username", None)
                elif step == "devices":
                    answers.pop("quota_gb", None)
                elif step == "review":
                    if protocol == "ssh":
                        answers.pop("device_limit", None)
                    else:
                        answers.pop("quota_gb", None)
                st["answers"] = answers
                self._show_wiz(db, chat_id, message_id, user, st)
                return
            if paid_mode:
                # Paid wizard: username -> [password] -> data -> [devices] -> review
                if step == "review":
                    if protocol == "ssh":
                        answers.pop("device_limit", None)
                    else:
                        answers.pop("quota_gb", None)
                elif step == "devices":
                    answers.pop("quota_gb", None)
                elif step == "data":
                    if protocol == "ssh":
                        answers.pop("password", None)
                    else:
                        answers.pop("username", None)
                elif step == "password":
                    answers.pop("username", None)
                st["answers"] = answers
                self._show_wiz(db, chat_id, message_id, user, st)
                return
            if step == "password":
                answers.pop("username", None)
            elif step == "expiry":
                if protocol == "ssh":
                    answers.pop("password", None)
                else:
                    answers.pop("username", None)
            elif step == "data":
                answers.pop("days", None)
            elif step == "devices":
                answers.pop("quota_gb", None)
            elif step == "review":
                if protocol == "ssh":
                    answers.pop("device_limit", None)
                else:
                    answers.pop("quota_gb", None)
            st["answers"] = answers
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        if data == "ca":
            if self._wiz_step(protocol, answers, trial=trial, paid=paid_mode) != "password":
                self._show_wiz(db, chat_id, message_id, user, st)
                return
            from . import ssh_accounts as sshmod
            answers["password"] = sshmod._generate_password(8)
            st["answers"] = answers
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        if data.startswith("ce:"):
            if self._wiz_step(protocol, answers, trial=trial, paid=paid_mode) != "expiry":
                self._show_wiz(db, chat_id, message_id, user, st)
                return
            try:
                days = int(data.split(":", 1)[1])
            except ValueError:
                days = 0
            if days < 1:
                self._wiz_error(
                    db, chat_id, message_id, user, st,
                    "Please type a whole number of days, 1 or more — for example: 30 😊")
                return
            answers["days"] = days
            st["answers"] = answers
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        if data.startswith("cq:"):
            if self._wiz_step(protocol, answers, trial=trial, paid=paid_mode) != "data":
                self._show_wiz(db, chat_id, message_id, user, st)
                return
            raw = data.split(":", 1)[1]
            if raw != "u":
                self._show_wiz(db, chat_id, message_id, user, st)
                return
            if trial:
                self._trial_data_limit(db, chat_id, message_id, user, st)
                return
            answers["quota_gb"] = 0
            st["answers"] = answers
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        if data.startswith("cd:"):
            if self._wiz_step(protocol, answers, trial=trial, paid=paid_mode) != "devices":
                self._show_wiz(db, chat_id, message_id, user, st)
                return
            raw = data.split(":", 1)[1]
            if raw == "u":
                if trial:
                    self._trial_devices_limit(db, chat_id, message_id, user, st)
                    return
                devices = 0
            else:
                devices = int(raw) if raw.isdigit() else 0
                if devices < 1:
                    self._wiz_error(
                        db, chat_id, message_id, user, st,
                        "Please type a whole number, 1 or more — for example: 2 😊 Or tap ♾️ Unlimited.")
                    return
                if trial and devices > TRIAL_MAX_DEVICES:
                    self._trial_devices_limit(db, chat_id, message_id, user, st)
                    return
            answers["device_limit"] = devices
            st["answers"] = answers
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        if data == "cc":
            if trial:
                self._create_trial_now(db, chat_id, message_id, user, st)
            elif paid_mode:
                self._create_paid_now(db, chat_id, message_id, user, st)
            else:
                self._create_now(db, chat_id, message_id, user, st)
            return
        self._show_wiz(db, chat_id, message_id, user, st)

    # -- paid subscription flow: plans, order, payment, terms --------------
    def _show_paid_plans(self, db, chat_id, message_id, user, is_owner=False):
        if not (is_owner or self._can_create(user, is_owner)):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        self._save_state(db, chat_id, None)
        self._show(chat_id, message_id, paid_plans_text(), markup=paid_plans_markup())

    def _renew_entry(self, db, chat_id, message_id, user, is_owner=False):
        # Renew follows the subscription state: if the user has already paid
        # and the subscription is current, go straight to creating an account;
        # otherwise show the plans so they can pick one and pay.
        from . import paid_flow as pf
        if not (is_owner or self._can_create(user, is_owner)):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        self._save_state(db, chat_id, None)
        sub = pf.get_subscription(db, user["tg_id"]) if user else None
        if sub and pf.subscription_is_current(sub):
            self._show_paid_create_entry(db, chat_id, message_id, user, sub)
        else:
            self._show_paid_plans(db, chat_id, message_id, user, is_owner)

    def _parse_order_token(self, token):
        from . import paid_flow as pf
        parts = str(token or "").split(":")
        p = pf.plan(parts[0]) if parts else None
        if not p:
            return None
        access = parts[1] if len(parts) > 1 else ""
        proto = (parts[2] if len(parts) > 2 else "").lower()
        if p["group"] == "starter":
            if access == "ssh":
                proto = ""
            elif access == "xray":
                if proto not in pf.XRAY_PROTOCOLS:
                    return None
            else:
                return None
        else:
            access = "full"
            if proto not in pf.XRAY_PROTOCOLS:
                return None
        norm = f"{p['key']}:{access}" + (f":{proto}" if proto else "")
        return {"plan": p, "access": access, "xray_proto": proto, "token": norm}

    def _show_paid_summary(self, chat_id, message_id, user, token):
        parsed = self._parse_order_token(token)
        if not parsed:
            self._show(chat_id, message_id, paid_plans_text(), markup=paid_plans_markup())
            return
        first = (user.get("first_name") if user else "") or "there"
        self._show(chat_id, message_id,
                   paid_order_text(first, parsed["plan"], parsed["access"],
                                   parsed["xray_proto"], parsed["token"]),
                   markup=paid_order_markup(parsed["token"]))

    def _show_pay_prompt(self, db, chat_id, message_id, user, token):
        parsed = self._parse_order_token(token)
        if not parsed:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, paid_plans_text(), markup=paid_plans_markup())
            return
        self._save_state(db, chat_id, {"flow": "pay_msg", "order": parsed["token"]})
        self._show(chat_id, message_id, paid_msg_prompt_text(),
                   markup=paid_msg_prompt_markup(parsed["token"]))

    def _show_pay_text(self, chat_id, message_id, token):
        parsed = self._parse_order_token(token)
        if not parsed:
            self._show(chat_id, message_id, paid_plans_text(), markup=paid_plans_markup())
            return False
        self._show(chat_id, message_id, paid_pay_text(parsed["plan"]),
                   markup=paid_pay_markup(parsed["token"]))
        return True

    def _handle_paid_callback(self, db, chat_id, message_id, user, is_owner, data):
        from . import paid_flow as pf
        from . import bot_store as bs
        if not (is_owner or self._can_create(user, is_owner)):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        first = (user.get("first_name") if user else "") or "there"
        tg = int(user["tg_id"])
        parts = str(data).split(":")
        action = parts[1] if len(parts) > 1 else ""
        if not action:
            self._show_paid_plans(db, chat_id, message_id, user, is_owner)
            return
        if action == "p":
            p = pf.plan(parts[2] if len(parts) > 2 else "")
            if not p:
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
                return
            self._save_state(db, chat_id, None)
            if p["group"] == "starter":
                self._show(chat_id, message_id, paid_type_text(first, p),
                           markup=paid_type_markup(p["key"]))
            else:
                self._show(chat_id, message_id, paid_xray_pick_text(first, p, starter=False),
                           markup=paid_xray_pick_markup(p["key"], starter=False))
            return
        if action == "s":
            key = parts[2] if len(parts) > 2 else ""
            self._show_paid_summary(chat_id, message_id, user, f"{key}:ssh")
            return
        if action == "x":
            p = pf.plan(parts[2] if len(parts) > 2 else "")
            if not p or p["group"] != "starter":
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
                return
            self._show(chat_id, message_id, paid_xray_pick_text(first, p, starter=True),
                       markup=paid_xray_pick_markup(p["key"], starter=True))
            return
        if action == "xv":
            proto = (parts[2] if len(parts) > 2 else "").lower()
            key = parts[3] if len(parts) > 3 else ""
            p = pf.plan(key)
            if not p or proto not in pf.XRAY_PROTOCOLS:
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
                return
            access = "xray" if p["group"] == "starter" else "full"
            self._save_state(db, chat_id, None)
            self._show_paid_summary(chat_id, message_id, user, f"{key}:{access}:{proto}")
            return
        if action == "o":
            self._show_paid_summary(chat_id, message_id, user, ":".join(parts[2:]))
            return
        if action == "go":
            parsed = self._parse_order_token(":".join(parts[2:]))
            if not parsed:
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
                return
            self._save_state(db, chat_id, {"flow": "pay_msg", "order": parsed["token"],
                                           "step": "pay"})
            self._show(chat_id, message_id, paid_pay_text(parsed["plan"]),
                       markup=paid_pay_markup(parsed["token"]))
            return
        if action == "paid":
            parsed = self._parse_order_token(":".join(parts[2:]))
            if not parsed:
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
                return
            self._show_pay_prompt(db, chat_id, message_id, user, parsed["token"])
            return
        if action == "edit":
            st = self._load_state(db, chat_id) or {}
            parsed = self._parse_order_token(st.get("order") or "")
            if not parsed:
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
                return
            self._show_pay_prompt(db, chat_id, message_id, user, parsed["token"])
            return
        if action == "sub":
            self._submit_pay_review(db, chat_id, message_id, user)
            return
        if action == "c":
            existing = pf.pending_order(db, tg)
            if existing:
                pf.cancel_order(db, tg, existing["id"])
                bs.log_activity(db, f"tg:{tg}", "bot.paid_cancel", str(existing["id"]))
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, paid_cancelled_text(), markup=paid_cancelled_markup())
            return
        if action == "again":
            pending = pf.pending_order(db, tg)
            if pending:
                self._save_state(db, chat_id, None)
                self._show(chat_id, message_id, paid_received_text(),
                           markup=paid_received_markup(pending["id"]))
                return
            last = pf.latest_order(db, tg)
            if last and last.get("status") in ("rejected", "cancelled"):
                token = f"{last['plan_key']}:{last['access']}" + (
                    f":{last['xray_proto']}" if last.get("xray_proto") else "")
                parsed = self._parse_order_token(token)
                if parsed:
                    self._show_pay_prompt(db, chat_id, message_id, user, parsed["token"])
                    return
            self._show_paid_plans(db, chat_id, message_id, user, is_owner)
            return
        if action in ("r", "w") and len(parts) > 2:
            order = pf.get_order(db, parts[2])
            if not order or int(order["tg_id"]) != tg:
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
                return
            if action == "r":
                self._show(chat_id, message_id, paid_received_text(),
                           markup=paid_received_markup(order["id"]))
            else:
                self._show(chat_id, message_id, paid_couldnt_confirm_text(),
                           markup=paid_couldnt_confirm_markup(order["id"]))
            return
        self._show_paid_plans(db, chat_id, message_id, user, is_owner)

    def _handle_pay_text(self, db, chat_id, message_id, user, st, text):
        is_owner = self._is_owner(user["tg_id"])
        if not (is_owner or self._can_create(user, is_owner)):
            self._save_state(db, chat_id, None)
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        parsed = self._parse_order_token(st.get("order") or "")
        if not parsed:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, paid_plans_text(), markup=paid_plans_markup())
            return
        message = str(text or "").strip()[:1500]
        if not message:
            self._show_pay_prompt(db, chat_id, message_id, user, parsed["token"])
            return
        self._save_state(db, chat_id, {"flow": "pay_review", "order": parsed["token"],
                                       "message": message})
        self._show(chat_id, message_id, paid_msg_review_text(message),
                   markup=paid_msg_review_markup())

    def _submit_pay_review(self, db, chat_id, message_id, user):
        from . import paid_flow as pf
        from . import bot_store as bs
        tg = int(user["tg_id"])
        st = self._load_state(db, chat_id) or {}
        if st.get("flow") != "pay_review":
            # A double tap (or a tap after a restart) never submits twice.
            pending = pf.pending_order(db, tg)
            if pending:
                self._show(chat_id, message_id, paid_received_text(),
                           markup=paid_received_markup(pending["id"]))
            else:
                self._show(chat_id, message_id, paid_plans_text(),
                           markup=paid_plans_markup())
            return
        parsed = self._parse_order_token(st.get("order") or "")
        message = str(st.get("message") or "").strip()
        if not parsed or not message:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, paid_plans_text(), markup=paid_plans_markup())
            return
        order, created, error = pf.submit_order(
            db, tg, parsed["plan"]["key"], parsed["access"], parsed["xray_proto"], message)
        if error == "code_used":
            self._show(chat_id, message_id,
                       paid_msg_review_text(
                           message,
                           error="⚠️ This transaction code was already used. "
                                 "Please send a different code or message."),
                       markup=paid_msg_review_markup())
            return
        if not order:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, paid_plans_text(), markup=paid_plans_markup())
            return
        self._save_state(db, chat_id, None)
        # Payment messages stay in the database only; the log has no message.
        bs.log_activity(db, f"tg:{tg}", "bot.paid_order", str(order["id"]),
                        f"plan={order['plan_key']} amount={order['amount']}")
        if created:
            self._notify_admin_paid_order(db, order)
        self._show(chat_id, message_id, paid_received_text(),
                   markup=paid_received_markup(order["id"]))

    def _notify_admin_paid_order(self, db, order):
        from . import bot_store as bs
        target = bs.get_user(db, order["tg_id"]) or {}
        try:
            self._send(int(self.admin_id), admin_paid_card_text(order, target),
                       markup=admin_paid_card_markup(order))
        except Exception:
            pass
        try:
            bs.notify(db, int(self.admin_id), f"paid_order:{order['id']}",
                      f"New payment request from {target.get('first_name') or 'User'} "
                      f"(Ksh {int(order['amount'])})")
        except Exception:
            pass

    def _notify_paid_not_confirmed(self, db, order, target):
        from . import bot_store as bs
        try:
            self._send(target["tg_id"], paid_couldnt_confirm_text(),
                       markup=paid_couldnt_confirm_markup(order["id"]))
        except Exception:
            pass
        try:
            bs.notify(db, target["tg_id"], f"paid_not_confirmed:{order['id']}",
                      "We couldn't confirm your payment yet. Please check your M-Pesa "
                      "message or contact the admin.")
        except Exception:
            pass

    def _handle_terms_callback(self, db, chat_id, message_id, user, is_owner, data):
        from . import paid_flow as pf
        from . import bot_store as bs
        if not self._can_create(user, is_owner):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        parts = str(data).split(":")
        action = parts[1] if len(parts) > 1 else ""
        try:
            sub_id = int(parts[2])
        except (ValueError, IndexError):
            sub_id = 0
        sub = pf.get_subscription_by_id(db, sub_id)
        if not sub or int(sub["tg_id"]) != int(user["tg_id"]):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        first = (user.get("first_name") if user else "") or "there"
        if action == "c":
            if int(sub.get("terms_accepted") or 0):
                self._show(chat_id, message_id, paid_ready_text(first, sub),
                           markup=paid_ready_markup())
            else:
                self._show(chat_id, message_id, paid_terms_text(),
                           markup=paid_terms_markup(sub_id))
            return
        if action == "y":
            sub = pf.set_terms_accepted(db, sub_id, True)
            bs.log_activity(db, f"tg:{user['tg_id']}", "bot.terms_accepted", str(sub_id))
            self._show(chat_id, message_id, paid_ready_text(first, sub),
                       markup=paid_ready_markup())
            return
        if action == "n":
            self._show(chat_id, message_id, paid_declined_text(),
                       markup=paid_declined_markup(sub_id))
            return
        self._route_home(db, chat_id, message_id, user, is_owner)

    def _start_support_chat(self, db, chat_id, message_id, user):
        first = (user.get("first_name") if user else "") or "there"
        self._save_state(db, chat_id, {"flow": "support"})
        self._show(chat_id, message_id,
                   "<b>💬 Chat with the admin</b>\n\n"
                   f"Hi {esc(first)}! Type your message below and it goes straight to "
                   "DEIZZEN. The reply comes back here 💬",
                   markup=inline([[_btn("❌ Cancel", "spx"), _btn("🏠 Main Menu", "m:main")]]))

    def _handle_contact_callback(self, db, chat_id, message_id, user, data):
        from . import paid_flow as pf
        raw = str(data)[3:] if str(data).startswith("ct:") else ""
        if raw.startswith("chat:"):
            self._start_support_chat(db, chat_id, message_id, user)
            return
        if raw.startswith("b:"):
            rest = raw[2:]
            _flag, _sep, token = rest.partition(":")
            self._contact_back(db, chat_id, message_id, user, token or "main")
            return
        post = raw.startswith("1:")
        token = raw[2:] if len(raw) > 2 and raw[1:2] == ":" else "main"
        self._show(chat_id, message_id, contact_text(post=post),
                   markup=contact_markup(post, token))

    def _contact_back(self, db, chat_id, message_id, user, token):
        from . import paid_flow as pf
        is_owner = self._is_owner(user["tg_id"])
        tg = int(user["tg_id"])
        token = str(token or "main")
        if token == "main":
            self._show(chat_id, message_id, main_text(user, is_owner),
                       markup=main_markup(is_owner))
            return
        if token == "plans":
            self._show_paid_plans(db, chat_id, message_id, user, is_owner)
            return
        if token == "order":
            st = self._load_state(db, chat_id) or {}
            parsed = self._parse_order_token(st.get("order") or "")
            if not parsed:
                last = pf.latest_order(db, tg)
                if last:
                    parsed = self._parse_order_token(
                        f"{last['plan_key']}:{last['access']}" + (
                            f":{last['xray_proto']}" if last.get("xray_proto") else ""))
            if parsed:
                self._show_paid_summary(chat_id, message_id, user, parsed["token"])
            else:
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
            return
        if token.startswith("terms:"):
            self._handle_terms_callback(db, chat_id, message_id, user, is_owner,
                                        "ag:c:" + token.split(":", 1)[1])
            return
        if token.startswith("received:"):
            order = pf.get_order(db, token.split(":", 1)[1])
            if order and int(order["tg_id"]) == tg:
                self._show(chat_id, message_id, paid_received_text(),
                           markup=paid_received_markup(order["id"]))
            else:
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
            return
        if token.startswith("wait:"):
            order = pf.get_order(db, token.split(":", 1)[1])
            if order and int(order["tg_id"]) == tg:
                self._show(chat_id, message_id, paid_couldnt_confirm_text(),
                           markup=paid_couldnt_confirm_markup(order["id"]))
            else:
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
            return
        if token.startswith("pay:"):
            parsed = self._parse_order_token(token.split(":", 1)[1])
            if parsed:
                self._save_state(db, chat_id, {"flow": "pay_msg", "order": parsed["token"],
                                               "step": "pay"})
                self._show(chat_id, message_id, paid_pay_text(parsed["plan"]),
                           markup=paid_pay_markup(parsed["token"]))
            else:
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
            return
        if token.startswith("msg:"):
            parsed = self._parse_order_token(token.split(":", 1)[1])
            if parsed:
                self._show_pay_prompt(db, chat_id, message_id, user, parsed["token"])
            else:
                self._show_paid_plans(db, chat_id, message_id, user, is_owner)
            return
        self._show_paid_plans(db, chat_id, message_id, user, is_owner)

    # -- paid create (after approval and terms) ----------------------------
    def _show_paid_create_entry(self, db, chat_id, message_id, user, sub):
        from . import paid_flow as pf
        first = (user.get("first_name") if user else "") or "there"
        if not pf.subscription_is_current(sub):
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, paid_expired_text(first),
                       markup=inline([[_btn("💳 View Plans", "py"), _btn("🏠 Menu", "m:main")]]))
            return
        allowed = pf.available_protocols(db, sub)
        if not allowed:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, paid_limit_text(first, sub),
                       markup=paid_limit_markup())
            return
        has_ssh = "ssh" in allowed
        has_xray = any(p in XRAY_PROTOCOLS for p in allowed)
        if has_ssh and has_xray:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, paid_picker_text(first),
                       markup=paid_picker_markup(allowed))
            return
        if has_ssh:
            self._start_paid_create(db, chat_id, message_id, user, "ssh", sub)
            return
        # Only the Xray slot is open: ask which Xray type to create.
        self._save_state(db, chat_id, None)
        self._show(chat_id, message_id, create_xray_text(first),
                   markup=create_xray_markup(back="up"))

    def _start_paid_create(self, db, chat_id, message_id, user, protocol, sub):
        from . import bot_store as bs
        from . import paid_flow as pf
        first = (user.get("first_name") if user else "") or "there"
        if not pf.subscription_is_current(sub):
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, paid_expired_text(first),
                       markup=inline([[_btn("💳 View Plans", "py"), _btn("🏠 Menu", "m:main")]]))
            return
        allowed = pf.available_protocols(db, sub)
        if protocol not in allowed:
            self._save_state(db, chat_id, None)
            if not allowed:
                self._show(chat_id, message_id, paid_limit_text(first, sub),
                           markup=paid_limit_markup())
            else:
                names = ", ".join(PROTO_TITLE.get(p, p.upper()) for p in allowed)
                self._show(chat_id, message_id,
                           "<b>📂 Account not in your plan</b>\n\n"
                           f"Your plan allows: {esc(names)}.\n"
                           f"Pick one of those, {esc(first)} 😊",
                           markup=paid_picker_markup(allowed))
            return
        if bs.maintenance_on(db) and not self._is_owner(user["tg_id"]):
            self._show(chat_id, message_id,
                       "🛠️ We're doing a little maintenance right now.\n\n"
                       "New accounts are paused for a short while 😴 Please try again soon — "
                       "existing connections keep working fine 🌍",
                       markup=inline([[_btn("✨ Dashboard", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        st = {"flow": "create", "protocol": protocol, "answers": {}, "step": "username",
              "paid": True, "sub_id": int(sub["id"])}
        self._show_wiz(db, chat_id, message_id, user, st)

    def _create_paid_now(self, db, chat_id, message_id, user, st):
        from . import bot_store as bs
        from . import paid_flow as pf
        from . import account_limits as al
        protocol = st.get("protocol") or "ssh"
        answers = dict(st.get("answers") or {})
        if self._wiz_step(protocol, answers, paid=True) != "review":
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        # Consume the wizard FIRST so a double tap cannot create twice.
        self._save_state(db, chat_id, {"flow": "creating", "protocol": protocol})
        first = (user.get("first_name") if user else "") or "there"
        tg = int(user["tg_id"])
        sub = pf.get_subscription_by_id(db, st.get("sub_id")) or pf.get_subscription(db, tg)
        if (not sub or not pf.subscription_is_current(sub)
                or not pf.can_create_protocol(db, sub, protocol)):
            self._save_state(db, chat_id, None)
            self._show_dashboard(db, chat_id, message_id, user)
            return
        self._typing(chat_id)
        self._show(chat_id, message_id, creating_text(first))
        now = datetime.now(timezone.utc)
        target = pf.expiry_for_new_account(db, sub["id"], now)
        if not target:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, paid_expired_text(first),
                       markup=inline([[_btn("💳 View Plans", "py"), _btn("🏠 Menu", "m:main")]]))
            return
        if username_taken(db, protocol, answers.get("username") or ""):
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       f"<b>💙 Oops — let's try that again</b>\n\n"
                       f"Ah, that username is already taken, {esc(first)} 🙈 Please pick "
                       "another one — for example: ali_2026 😊",
                       markup=inline([[_btn("⬅️ Back", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        try:
            target_dt = datetime.strptime(target, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc)
            days_needed = max(1, int((target_dt - now).total_seconds() + 86399) // 86400)
        except ValueError:
            days_needed = int(sub.get("days") or 1)
        plan = _plan_for(db, user) or {}
        fields = {
            "username": answers.get("username"),
            "days": days_needed,
            "password": answers.get("password"),
            "device_limit": (answers.get("device_limit") or 0) if protocol == "ssh" else 0,
            "quota_gb": answers.get("quota_gb") if answers.get("quota_gb") is not None else 0,
            "speed_mbps": ((plan.get("speed_mbps") or 0) if protocol == "ssh" else 0),
            "notes": "paid subscription via Telegram bot",
        }
        try:
            receipt, account_id = create_account(protocol, fields, db=db, tg_id=tg)
            if account_id is None:
                raise RuntimeError("account was not created")
            # Full Access: both accounts end on the same date.
            db.conn.execute("UPDATE accounts SET expires_at=?, status='active' WHERE id=?",
                            (target, account_id))
            db.conn.execute("UPDATE protocol_credentials SET active=1 WHERE account_id=?",
                            (account_id,))
            db.conn.commit()
            if protocol == "ssh":
                try:
                    linux = al._linux_username(db, answers.get("username")) or answers.get("username")
                    al._run(["chage", "-E", target[:10], linux])
                    al._run(["usermod", "-U", linux])
                except Exception:
                    pass
            pf.link_account(db, account_id, sub["id"], tg, protocol, now)
        except Exception as exc:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       f"💙 Oops — {esc(str(exc))}\n\nNothing was created — please try again 🤝",
                       markup=inline([[_btn("⬅️ Back", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        self._save_state(db, chat_id, {"flow": "done", "protocol": protocol,
                                       "receipt": receipt, "account_id": account_id})
        bs.log_activity(db, f"tg:{tg}", f"bot.paid_create_{protocol}",
                        answers.get("username") or "", f"sub={sub['id']}")
        try:
            bs.notify(db, tg, "account_ready",
                      f"🎉 Your {PROTO_TITLE[protocol]} account "
                      f"'{answers.get('username')}' is ready 🚀 Enjoy your connection 🌍")
        except Exception:
            pass
        receipt_html = receipt_message(receipt)
        row = self._admin_account_row(db, account_id)
        if row:
            try:
                receipt_html = self._receipt_for_account(
                    db, row, as_html=True, tz_name=self._user_tz_name(db, user))
            except Exception:
                receipt_html = receipt_message(receipt)
        self._show(chat_id, message_id,
                   f"{success_text(first)}\n\n{receipt_html}",
                   markup=done_markup(protocol))

    # -- admin: paid requests ----------------------------------------------
    def _show_admin_paid_list(self, db, chat_id, message_id):
        from . import bot_store as bs
        from . import paid_flow as pf
        orders = pf.list_pending_orders(db)
        users = {}
        for o in orders:
            tg = int(o["tg_id"])
            if tg not in users:
                users[tg] = bs.get_user(db, tg) or {}
        self._show(chat_id, message_id, admin_paid_list_text(len(orders)),
                   markup=admin_paid_list_markup(orders, users))

    def _show_admin_paid_handled(self, db, chat_id, message_id, order=None):
        self._show(chat_id, message_id,
                   "<b>⌛ Request already handled</b>\n\n"
                   "This payment request is no longer waiting 😊",
                   markup=inline([[_btn("🛡️ Admin Panel", "ap"),
                                  _btn("💰 Paid Requests", "pr:0")],
                                 [_btn("🏠 Main Menu", "m:main")]]))

    def _handle_admin_paid_callback(self, db, chat_id, message_id, user, data):
        from . import bot_store as bs
        from . import paid_flow as pf
        if not self._is_owner(user["tg_id"]):
            self._show(chat_id, message_id, "🔒 This area is for DEIZZEN only.",
                       markup=error_markup())
            return
        parts = str(data).split(":")
        action = parts[1] if len(parts) > 1 else ""
        if not action or action == "0":
            self._show_admin_paid_list(db, chat_id, message_id)
            return
        try:
            oid = int(parts[2])
        except (ValueError, IndexError):
            oid = 0
        order = pf.get_order(db, oid)
        if not order:
            self._show_admin_paid_list(db, chat_id, message_id)
            return
        target = bs.get_user(db, order["tg_id"]) or {
            "tg_id": order["tg_id"], "first_name": "User", "username": ""}
        name = target.get("first_name") or "the user"
        if action == "v":
            note = None
            if order["status"] != "pending":
                note = f"⌛ Status: {esc(order['status'])}"
            self._show(chat_id, message_id, admin_paid_card_text(order, target, note=note),
                       markup=admin_paid_card_markup(order))
            return
        if action == "g":
            if order["status"] != "pending":
                self._show_admin_paid_handled(db, chat_id, message_id, order)
                return
            self._show(chat_id, message_id, admin_paid_grant_text(order, target),
                       markup=admin_paid_grant_markup(order))
            return
        if action == "y":
            if order["status"] != "pending":
                self._show_admin_paid_handled(db, chat_id, message_id, order)
                return
            self._show(chat_id, message_id, admin_paid_confirm_text(order, target),
                       markup=admin_paid_confirm_markup(order))
            return
        if action == "n":
            if order["status"] != "pending":
                self._show_admin_paid_handled(db, chat_id, message_id, order)
                return
            self._notify_paid_not_confirmed(db, order, target)
            self._show(chat_id, message_id,
                       admin_paid_card_text(order, target,
                                            note="⏳ Not yet — the request is still pending."),
                       markup=admin_paid_card_markup(order))
            return
        if action == "r":
            res = pf.reject_order(db, oid)
            if not res:
                self._show_admin_paid_handled(db, chat_id, message_id, order)
                return
            self._notify_paid_not_confirmed(db, res, target)
            bs.log_activity(db, f"tg:{user['tg_id']}", "bot.paid_reject", str(oid))
            self._show(chat_id, message_id,
                       f"<b>⛔ Rejected</b>\n\n{esc(name)}'s payment request was closed.",
                       markup=inline([[_btn("🛡️ Admin Panel", "ap"),
                                      _btn("🏠 Main Menu", "m:main")]]))
            return
        if action == "c":
            res = pf.grant_order(db, oid)
            if not res:
                self._show_admin_paid_handled(db, chat_id, message_id, order)
                return
            sub = res["subscription"]
            rw = res.get("reward")
            if rw:
                try:
                    from . import referrals as rf
                    self._send(rw["referrer_tg"], rf.welcome_reward(rw["days"]),
                               markup=inline([[_btn("🏠 Main Menu", "m:main")]]))
                except Exception:
                    pass
            inc = pf.includes(order.get("access"), order.get("xray_proto"))
            try:
                self._send(target["tg_id"],
                           paid_congrats_text(name, order["plan_label"],
                                              order["days"], inc),
                           markup=paid_congrats_markup(sub["id"]))
            except Exception:
                pass
            try:
                bs.notify(db, target["tg_id"], f"paid_granted:{order['id']}",
                          f"🎉 Your {order['plan_label']} plan is active. "
                          "Tap Continue to start.")
            except Exception:
                pass
            bs.log_activity(db, f"tg:{user['tg_id']}", "bot.paid_grant", str(oid),
                            f"plan={order['plan_key']} days={order['days']}")
            warn = ""
            try:
                from . import vps_expiry as vx
                warn = vx.grant_warning(db, sub.get("expires_at"), self._admin_tz_name(db),
                                        days_pending=sub.get("days_pending") or order["days"])
            except Exception:
                warn = ""
            done_txt = (f"<b>✅ Confirmed</b>\n\n{esc(name)} now has "
                        f"{esc(order['plan_label'])} ({int(order['days'])} days) of {esc(inc)}.")
            if warn:
                done_txt += f"\n\n{esc(warn)}"
            self._show(chat_id, message_id, done_txt,
                       markup=inline([[_btn("🛡️ Admin Panel", "ap"),
                                      _btn("🏠 Main Menu", "m:main")]]))
            return
        if action == "rpl":
            self._save_state(db, chat_id, {"flow": "paid_reply", "order_id": oid})
            self._show(chat_id, message_id, admin_paid_reply_prompt_text(target),
                       markup=inline([[_btn("⬅️ Back", f"pr:v:{oid}"),
                                      _btn("🏠 Main Menu", "m:main")]]))
            return
        self._show_admin_paid_list(db, chat_id, message_id)

    def _handle_paid_reply_text(self, db, chat_id, message_id, user, st, text):
        from . import bot_store as bs
        from . import paid_flow as pf
        if not self._is_owner(user["tg_id"]):
            self._save_state(db, chat_id, None)
            self._route_home(db, chat_id, message_id, user, False)
            return
        self._save_state(db, chat_id, None)
        order = pf.get_order(db, st.get("order_id"))
        if not order:
            self._show_admin_panel(db, chat_id, message_id)
            return
        target = bs.get_user(db, order["tg_id"]) or {
            "tg_id": order["tg_id"], "first_name": "User", "username": ""}
        delivered = True
        try:
            self._send(target["tg_id"],
                       f"<b>💬 Message from DEIZZEN</b>\n\n{esc(text)}")
        except Exception:
            delivered = False
        try:
            bs.notify(db, target["tg_id"], f"paid_reply:{order['id']}",
                      f"💬 DEIZZEN replied about your payment: {text}")
        except Exception:
            pass
        bs.log_activity(db, f"tg:{user['tg_id']}", "bot.paid_reply", str(order["id"]))
        note = ("✅ Reply sent — the request is still pending."
                if delivered else "⚠️ The user could not be messaged just now.")
        self._show(chat_id, message_id, admin_paid_card_text(order, target, note=note),
                   markup=admin_paid_card_markup(order))

    def _create_trial_now(self, db, chat_id, message_id, user, st):
        from . import bot_store as bs
        from . import ssh_accounts as sshmod
        protocol = st.get("protocol") or "ssh"
        answers = dict(st.get("answers") or {})
        if self._wiz_step(protocol, answers, trial=True) != "review":
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        try:
            quota_gb = float(answers.get("quota_gb") or 0)
        except (TypeError, ValueError):
            quota_gb = 0
        if quota_gb <= 0 or quota_gb > TRIAL_MAX_DATA_GB:
            answers.pop("quota_gb", None)
            answers.pop("device_limit", None)
            st["answers"] = answers
            self._save_state(db, chat_id, st)
            self._trial_data_limit(db, chat_id, message_id, user, st)
            return
        devices = 0
        if protocol == "ssh":
            try:
                devices = int(answers.get("device_limit") or 0)
            except (TypeError, ValueError):
                devices = 0
            if devices < 1 or devices > TRIAL_MAX_DEVICES:
                answers.pop("device_limit", None)
                st["answers"] = answers
                self._save_state(db, chat_id, st)
                self._trial_devices_limit(db, chat_id, message_id, user, st)
                return
        # Consume the wizard FIRST so a double tap cannot create twice.
        self._save_state(db, chat_id, {"flow": "creating", "protocol": protocol})
        first = (user.get("first_name") if user else "") or "there"
        tg = int(user["tg_id"])
        tst = bs.trial_state(db, tg)
        if not self._on_trial_plan(db, user) or tst.get("ended"):
            self._show(chat_id, message_id, trial_ended_text(first),
                       markup=trial_ended_markup())
            return
        kind = "ssh" if protocol == "ssh" else "xray"
        if (kind == "ssh" and tst.get("ssh_used")) or (kind == "xray" and tst.get("xray_used")):
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, trial_limit_text(first),
                       markup=trial_limit_markup())
            return
        self._typing(chat_id)
        self._show(chat_id, message_id, creating_text(first))
        now = datetime.now(timezone.utc)
        ends_at = tst.get("ends_at") or (now + timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
        plan = _plan_for(db, user) or {}
        if username_taken(db, protocol, answers.get("username") or ""):
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       f"<b>💙 Oops — let's try that again</b>\n\n"
                       f"Ah, that username is already taken, {esc(first)} 🙈 Please pick "
                       "another one — for example: ali_2026 😊",
                       markup=inline([[_btn("⬅️ Back", "up"), _btn("🏠 Main Menu", "m:main")]]))
            return
        fields = {
            "username": answers.get("username"),
            "days": 2,
            "password": answers.get("password"),
            "device_limit": devices if protocol == "ssh" else 0,
            "quota_gb": quota_gb,
            "speed_mbps": ((plan or {}).get("speed_mbps") or 0) if protocol == "ssh" else 0,
            "notes": "free trial via Telegram bot",
        }
        try:
            receipt, account_id = create_account(protocol, fields, db=db, tg_id=tg)
            if account_id is None:
                raise RuntimeError("account was not created")
            # Exact end date+time (48h from the FIRST trial account).
            db.conn.execute("UPDATE accounts SET expires_at=?, status='active' WHERE id=?",
                            (ends_at, account_id))
            db.conn.commit()
            if protocol == "ssh":
                row = db.conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
                linux = (dict(row).get("username") if row else None) or answers.get("username")
                try:
                    linux = self._linux_for_trial(db, account_id, linux)
                    sshmod._run(sshmod._sudo(["chage", "-E", ends_at[:10], linux]))
                except Exception:
                    pass
            ends_at = bs.start_trial_clock(db, tg, now.strftime("%Y-%m-%dT%H:%M:%SZ"), ends_at)
            bs.trial_use_slot(db, tg, kind, account_id)
        except Exception as exc:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       f"💙 Oops — {esc(str(exc))}\n\nNothing was created — please try again 🤝",
                       markup=inline([[_btn("⬅️ Back", "up"), _btn("🏠 Main Menu", "m:main")]]))
            return
        self._save_state(db, chat_id, {"flow": "done", "protocol": protocol,
                                       "receipt": receipt, "account_id": account_id})
        bs.log_activity(db, f"tg:{tg}", f"bot.trial_{kind}", answers.get("username") or "")
        try:
            bs.notify(db, tg, "trial_account_ready",
                      f"🎁 Your trial {PROTO_TITLE[protocol]} account '{answers.get('username')}' is ready.")
        except Exception:
            pass
        tz_name = self._user_tz_name(db, user)
        row = self._admin_account_row(db, account_id)
        try:
            receipt_html = (self._receipt_for_account(db, row, as_html=True, tz_name=tz_name)
                            if row else receipt_message(receipt))
        except Exception:
            receipt_html = receipt_message(receipt)
        self._show(chat_id, message_id,
                   f"{success_text(first)}\n\n{receipt_html}\n\n"
                   f"⏳ Trial ends: <code>{esc(_fmt_local_datetime(ends_at, tz_name))}</code> "
                   f"({esc(tz_name)})",
                   markup=done_markup(protocol))
        # The account details come first; then the trial-ready screen.
        self._send(chat_id, trial_ready_text(first), markup=trial_ready_markup())

    def _linux_for_trial(self, db, account_id, fallback):
        try:
            from . import account_limits as al
            row = db.conn.execute("SELECT username FROM accounts WHERE id=?", (account_id,)).fetchone()
            return al._linux_username(db, row[0]) if row else fallback
        except Exception:
            return fallback

    def _create_now(self, db, chat_id, message_id, user, st):
        from . import bot_store as bs
        protocol = st.get("protocol") or "ssh"
        answers = dict(st.get("answers") or {})
        if self._wiz_step(protocol, answers) != "review":
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        # Consume the wizard FIRST: a double tap on Create finds no
        # live wizard and can never create a second account.
        self._save_state(db, chat_id, {"flow": "creating", "protocol": protocol})
        self._typing(chat_id)
        first = (user.get("first_name") if user else "") or "there"
        self._show(chat_id, message_id, creating_text(first))
        plan = _plan_for(db, user)
        if bs.maintenance_on(db) and not self._is_owner(user["tg_id"]):
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       "🛠️ Maintenance is on right now — new accounts are paused for a short while 😴 Please try again soon 🌍",
                       markup=inline([[_btn("✨ Dashboard", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        try:
            max_accounts = int((plan or {}).get("max_accounts") or 0)
            if max_accounts and bs.count_user_accounts(db, user["tg_id"]) >= max_accounts:
                self._save_state(db, chat_id, None)
                self._show(chat_id, message_id,
                           f"📂 You've reached your plan limit of {max_accounts} account(s) 😊\n\n"
                           f"Message DEIZZEN at {OWNER_USERNAME} if you'd like more ✨",
                           markup=inline([[_btn("✨ Dashboard", "db"), _btn("🏠 Main Menu", "m:main")]]))
                return
            if username_taken(db, protocol, answers.get("username") or ""):
                self._save_state(db, chat_id, None)
                self._show(chat_id, message_id,
                           f"<b>💙 Oops — let's try that again</b>\n\n"
                           f"Ah, that username is already taken, {esc(first)} 🙈 Please pick "
                           "another one — for example: ali_2026 😊",
                           markup=inline([[_btn("⬅️ Back", "db"), _btn("🏠 Main Menu", "m:main")]]))
                return
            fields = {
                "username": answers.get("username"),
                "days": answers.get("days") or 1,
                "password": answers.get("password"),
                "device_limit": (answers.get("device_limit") or 0) if protocol == "ssh" else 0,
                "quota_gb": answers.get("quota_gb") if answers.get("quota_gb") is not None else 0,
                "speed_mbps": ((plan or {}).get("speed_mbps") or 0) if protocol == "ssh" else 0,
                "notes": "created via Telegram bot",
            }
            receipt, account_id = create_account(protocol, fields, db=db, tg_id=user["tg_id"])
        except Exception as exc:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       f"💙 Oops — {esc(str(exc))}\n\nNothing was created — please try again 🤝",
                       markup=inline([[_btn("⬅️ Back", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        self._save_state(db, chat_id, {"flow": "done", "protocol": protocol,
                                       "receipt": receipt, "account_id": account_id})
        bs.log_activity(db, f"tg:{user['tg_id']}", f"bot.create_{protocol}",
                        answers.get("username") or "")
        try:
            bs.notify(db, user["tg_id"], "account_ready",
                      f"🎉 Your {PROTO_TITLE[protocol]} account '{answers.get('username')}' is ready 🚀 Enjoy your connection 🌍")
        except Exception:
            pass
        receipt_html = receipt_message(receipt)
        if account_id is not None:
            row = self._admin_account_row(db, account_id)
            if row:
                try:
                    receipt_html = self._receipt_for_account(
                        db, row, as_html=True, tz_name=self._user_tz_name(db, user))
                except Exception:
                    receipt_html = receipt_message(receipt)
        self._show(chat_id, message_id,
                   f"{success_text(first)}\n\n{receipt_html}",
                   markup=done_markup(protocol))

    # -- My Accounts / notifications / profile (Phase 3) -------------------
    def _acct_status_dot(self, row):
        status = (row.get("status") or "active").lower()
        if status == "suspended":
            return "⏸️"
        if status == "expired":
            return "🔴"
        _days, left = _days_left(row.get("expires_at"))
        if left <= 0:
            return "🔴"
        return "🟡" if left <= 3 else "🟢"

    def _visible_accounts(self, db, user, include_terminal=False):
        from . import bot_store as bs
        accts = bs.user_accounts(db, user["tg_id"])
        if include_terminal:
            extra = [dict(r) for r in db.conn.execute(
                "SELECT a.* FROM accounts a LEFT JOIN bot_ownership o ON o.account_id=a.id "
                "WHERE o.account_id IS NULL AND a.status!='deleted' ORDER BY a.id DESC")]
            seen = {a["id"] for a in accts}
            accts += [a for a in extra if a["id"] not in seen]
            accts.sort(key=lambda a: a["id"], reverse=True)
        return accts

    def _show_my_accounts(self, db, chat_id, message_id, user, include_terminal=False):
        accts = self._visible_accounts(db, user, include_terminal=include_terminal)
        if not accts:
            self._show(chat_id, message_id,
                       "<b>📂 Your accounts</b>\n\nYou don't have any accounts yet 🌱 Tap 🆕 Create Account and let's make your first one 😊",
                       markup=inline([[_btn("🆕 Create Account", "db"), _btn("⬅️ Back", "mn")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
            return
        tz_name = self._user_tz_name(db, user)
        lines = ["<b>📂 Your accounts</b>", "", "Tap an account to see its details and links 😊", ""]
        rows = []
        for a in accts:
            dot = self._acct_status_dot(a)
            _exp, left = _days_left(a.get("expires_at"), tz_name)
            if (a.get("status") or "").lower() == "suspended":
                tail = "off"
            elif dot == "🔴":
                tail = "expired"
            else:
                tail = f"{left} days left" if left != 1 else "1 day left"
            lines.append(f"{dot} <code>{esc(a['username'])}</code> · {esc(a['protocol'].upper())} · {tail}")
            rows.append([_btn(f"{dot} {a['username']}", f"ac:{a['id']}"),
                         _btn("🗓️ Renew", f"ren:a:{a['id']}")])
        rows.append([_btn("🆕 Create Account", "db"), _btn("⬅️ Back", "mn")])
        rows.append([_btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _owned_account(self, db, user, account_id, include_terminal=False):
        from . import bot_store as bs
        try:
            account_id = int(account_id)
        except (TypeError, ValueError):
            return None
        owner = bs.owner_of(db, account_id)
        owns = owner == int(user["tg_id"])
        terminal_ok = include_terminal and owner is None
        if not (owns or terminal_ok):
            return None
        row = db.conn.execute(
            "SELECT * FROM accounts WHERE id=? AND status!='deleted'", (account_id,)).fetchone()
        return dict(row) if row else None

    def _show_account_detail(self, db, chat_id, message_id, user, account_id):
        from . import bot_store as bs
        include_terminal = self._is_owner(user["tg_id"])
        row = self._owned_account(db, user, account_id, include_terminal=include_terminal)
        if not row:
            self._show_my_accounts(db, chat_id, message_id, user, include_terminal=include_terminal)
            return
        quota = row.get("quota_bytes") or 0
        used = row.get("used_bytes") or 0
        left_bytes = max(0, quota - used) if quota else 0
        tz_name = self._user_tz_name(db, user)
        _exp, days_left = _days_left(row.get("expires_at"), tz_name)
        exp_date = _fmt_date(row.get("expires_at"), tz_name)
        dot = self._acct_status_dot(row)
        status = (row.get("status") or "active").lower()
        status_word = {"active": "🟢 Active", "suspended": "⏸️ Off (turned off)",
                       "expired": "🔴 Expired"}.get(status, esc(status or "—"))
        if status == "active" and dot == "🔴":
            status_word = "🔴 Expired"
        proto = PROTO_TITLE.get(row["protocol"], row["protocol"].upper())
        quota_txt = _fmt_bytes(quota) if quota else "Unlimited"
        used_line = f"📊 Used {_fmt_bytes(used)} of {quota_txt}"
        if quota:
            used_line += f" · {_fmt_bytes(left_bytes)} left"
        lines = [
            f"<b>{dot} {esc(row['username'])} · {esc(proto)}</b>",
            "",
            "Here is how this account is doing 😊",
            f"Status: {status_word}",
            used_line,
            f"⏳ Expires: {esc(exp_date)} ({esc(_fmt_days(days_left))} left)",
            f"📱 Devices: {esc(str(row.get('device_limit') or 'Unlimited'))}",
        ]
        if row.get("protocol") == "ssh":
            kbps = int(row.get("rate_limit_kbps") or 0)
            speed_txt = f"{kbps / 1024:g} Mbps per device" if kbps else "Unlimited"
            lines.append(f"⚡ Speed: {esc(speed_txt)}")
        pending = bs.pending_renewal(db, row["id"])
        top_pending = bs.pending_topup(db, row["id"])
        rows = [
            [_btn("📄 Show Details", f"sd:{row['id']}"),
             _btn("⌛ Renewal pending", f"ac:{row['id']}") if pending
             else _btn("🗓️ Renew", f"ren:a:{row['id']}")],
            [_btn("⌛ Top-up pending", f"ac:{row['id']}") if top_pending
             else _btn("➕ Top Up", f"top:a:{row['id']}")],
            [_btn("⬅️ Back", "ma"), _btn("🏠 Main Menu", "m:main")],
        ]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _receipt_for_account(self, db, row, as_html=False, tz_name=None):
        from . import ssh_accounts as ssh
        from . import xray_accounts as xray
        protocol = row["protocol"]
        username = row["username"]
        if protocol == "ssh":
            try:
                info = ssh.account_info(db, username) or dict(row)
            except Exception:
                info = dict(row)
            try:
                info["password"] = ssh.get_ssh_password(db, username) or info.get("password") or "—"
            except Exception:
                info["password"] = info.get("password") or "—"
            info["username"] = username
            info["device_limit"] = row.get("device_limit") or 0
            if as_html:
                return _ssh_receipt_html(info, quota_bytes=row.get("quota_bytes") or 0, tz_name=tz_name)
            return _ssh_receipt(info, quota_bytes=row.get("quota_bytes") or 0, tz_name=tz_name)
        try:
            info = xray.account_info(db, protocol, username) or dict(row)
        except Exception:
            info = dict(row)
        info["username"] = username
        if as_html:
            return _xray_receipt_html(protocol, info, quota_bytes=row.get("quota_bytes") or 0,
                                      device_limit=row.get("device_limit") or 0, tz_name=tz_name)
        return _xray_receipt(protocol, info, quota_bytes=row.get("quota_bytes") or 0,
                             device_limit=row.get("device_limit") or 0, tz_name=tz_name)

    def _show_account_receipt(self, db, chat_id, message_id, user, account_id):
        include_terminal = self._is_owner(user["tg_id"])
        row = self._owned_account(db, user, account_id, include_terminal=include_terminal)
        if not row:
            self._show_my_accounts(db, chat_id, message_id, user, include_terminal=include_terminal)
            return
        try:
            receipt = self._receipt_for_account(db, row, as_html=True,
                                                tz_name=self._user_tz_name(db, user))
        except Exception as exc:
            self._show(chat_id, message_id, f"💙 Oops — {esc(str(exc))}\n\nPlease try again in a moment 🤝",
                       markup=inline([[_btn("⬅️ Back", "ma"), _btn("🏠 Main Menu", "m:main")]]))
            return
        body = f"{done_text(row['protocol'])}\n\n{receipt}"
        self._show(chat_id, message_id, body, markup=inline([
            [_btn("⬅️ Back", f"ac:{row['id']}"), _btn("📂 My Accounts", "ma")],
            [_btn("🏠 Main Menu", "m:main")],
        ]))

    def _handle_account_callback(self, db, chat_id, message_id, user, is_owner, data):
        from . import bot_store as bs
        if data.startswith("rn:"):
            self._show_admin_renewals(db, chat_id, message_id)
            return
        if data.startswith("tp:") and data[3:].isdigit():
            self._show_admin_topups(db, chat_id, message_id)
            return
        if data.startswith(("rr:v:", "rr:c:", "rr:r:", "rr:d:", "rr:ds:",
                            "tp:v:", "tp:c:", "tp:r:", "tp:d:", "tp:ds:")):
            self._handle_admin_request_callback(db, chat_id, message_id, user, data)
            return
        if data.startswith("rr:a:"):
            approved = True
            try:
                rid = int(data.split(":", 2)[2])
            except (ValueError, IndexError):
                return
            renewal = bs.decide_renewal(db, rid, approved)
            if not renewal:
                self._show_admin_panel(db, chat_id, message_id)
                return
            acct = db.conn.execute("SELECT * FROM accounts WHERE id=?", (renewal["account_id"],)).fetchone()
            if acct:
                acct = dict(acct)
                if approved:
                    prev_status = (acct.get("status") or "").lower()
                    try:
                        from . import account_limits as al
                        res = al.adjust_expiry(db, acct["protocol"], acct["username"], renewal["days"])
                        if (acct["protocol"] != "ssh" and prev_status == "expired"
                                and res.get("status") == "active"):
                            # Put the renewed Xray client back into the live config.
                            try:
                                al.set_xray_account_enabled(db, acct["protocol"], acct["username"], True)
                            except Exception as exc2:
                                print(f"telegram renewal xray enable error: {exc2!r}", file=sys.stderr, flush=True)
                    except Exception as exc:
                        print(f"telegram renewal apply error: {exc!r}", file=sys.stderr, flush=True)
                granted = renewal.get("granted_days") or renewal["days"]
                reason = str(renewal.get("decision_reason") or "").strip()
                msg = (f"🎉 Your renewal for '{acct['username']}' was approved! "
                       f"✅ {granted} day(s) added. Enjoy your connection 🌍"
                       if approved else
                       f"💙 Your renewal request for '{acct['username']}' was declined this time."
                       + (f"\nReason: {reason}" if reason else "") +
                       f"\nMessage DEIZZEN at {OWNER_USERNAME} if you'd like to talk it over 🤝")
                bs.notify(db, renewal["tg_id"], "renewal_approved" if approved else "renewal_declined", msg)
                try:
                    self._send(renewal["tg_id"], msg, markup=inline([[_btn("📂 My Accounts", "ma")]]))
                except Exception:
                    pass
                bs.log_activity(db, f"tg:{user['tg_id']}", "bot.renewal_approve" if approved else "bot.renewal_decline",
                                str(acct["username"]))
            remaining = len(bs.list_pending_renewals(db)) + len(bs.list_pending_topups(db))
            self._show(chat_id, message_id,
                       f"✅ Done — {remaining} request(s) still waiting ✨",
                       markup=inline([[_btn(f"🔄 Requests ({remaining})", "rn:0"), _btn("🛡️ Admin Panel", "ap")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
            return
        if data.startswith("tp:a:"):
            approved = True
            try:
                tid = int(data.split(":", 2)[2])
            except (ValueError, IndexError):
                return
            topup = bs.decide_topup(db, tid, approved)
            if not topup:
                self._show_admin_panel(db, chat_id, message_id)
                return
            acct = db.conn.execute("SELECT * FROM accounts WHERE id=?", (topup["account_id"],)).fetchone()
            if acct:
                acct = dict(acct)
                re_enabled = False
                if approved:
                    prev = dict(acct)
                    try:
                        from . import account_limits as al
                        # Re-enable only when quota enforcement recorded that the
                        # account was off because data ran out. A manual or terminal
                        # turn-off clears this marker and never sets it.
                        data_off = al.confirmed_data_off(db, prev["id"])
                        al.edit_limits(db, acct["protocol"], acct["username"],
                                       add_quota_gb=float(topup["gb"]))
                        old_quota = int(prev.get("quota_bytes") or 0)
                        old_used = int(prev.get("used_bytes") or 0)
                        was_out = ((prev.get("status") or "").lower() == "suspended"
                                   and old_quota > 0 and old_used >= old_quota
                                   and data_off)
                        user_off = self._get_marker(db, "user_off", prev["id"]) == str(topup["tg_id"])
                        admin_off = self._get_marker(db, "admin_off", prev["id"]) == "1"
                        if was_out and not user_off and not admin_off:
                            if prev["protocol"] == "ssh":
                                r_on = al.turn_on_ssh(db, prev["username"])
                                re_enabled = bool(r_on.get("on"))
                            else:
                                r_on = al.set_xray_account_enabled(db, prev["protocol"], prev["username"], True)
                                re_enabled = bool(r_on.get("api_ok", True))
                            if re_enabled:
                                al.mark_data_off(db, prev["id"], False)
                                bs.log_activity(db, f"tg:{user['tg_id']}", "bot.topup_reenable",
                                                str(prev["username"]))
                    except Exception as exc:
                        print(f"telegram topup apply error: {exc!r}", file=sys.stderr, flush=True)
                granted_gb = topup.get("granted_gb")
                gb_txt = f"{float(granted_gb if granted_gb is not None else topup['gb']):g} GB"
                extra = " Your account is back on ✅" if re_enabled else ""
                reason = str(topup.get("decision_reason") or "").strip()
                msg = (f"🎉 Your top-up for '{acct['username']}' was approved! "
                       f"✅ {gb_txt} added to your data.{extra} Enjoy your connection 🌍"
                       if approved else
                       f"💙 Your top-up request for '{acct['username']}' was declined this time."
                       + (f"\nReason: {reason}" if reason else "") +
                       f"\nMessage DEIZZEN at {OWNER_USERNAME} if you'd like to talk it over 🤝")
                bs.notify(db, topup["tg_id"], "topup_approved" if approved else "topup_declined", msg)
                try:
                    self._send(topup["tg_id"], msg, markup=inline([[_btn("📂 My Accounts", "ma")]]))
                except Exception:
                    pass
                bs.log_activity(db, f"tg:{user['tg_id']}", "bot.topup_approve" if approved else "bot.topup_decline",
                                str(acct["username"]))
            remaining = len(bs.list_pending_renewals(db)) + len(bs.list_pending_topups(db))
            self._show(chat_id, message_id,
                       f"✅ Done — {remaining} request(s) still waiting ✨",
                       markup=inline([[_btn(f"🔄 Requests ({remaining})", "rn:0"), _btn("🛡️ Admin Panel", "ap")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
            return
        # User-side: renew/topup flows + account screens.
        if not (is_owner or (user.get("status") == "approved")):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        raw = data.split(":", 1)[1] if ":" in data else ""
        if data in ("ren", "top") or data.startswith(("ren:", "top:")):
            self._handle_user_request_callback(db, chat_id, message_id, user, data)
            return
        if data.startswith("ac:"):
            self._show_account_detail(db, chat_id, message_id, user, raw)
            return
        if data.startswith("sd:"):
            self._show_account_receipt(db, chat_id, message_id, user, raw)
            return
        if data.startswith("rr:"):
            row = self._owned_account(db, user, raw, include_terminal=self._is_owner(user["tg_id"]))
            if not row:
                self._show_my_accounts(db, chat_id, message_id, user,
                                       include_terminal=self._is_owner(user["tg_id"]))
                return
            self._handle_user_request_callback(db, chat_id, message_id, user, f"ren:a:{row['id']}")
            return

    # -- user panel extras: data & days, renew/top up, support --------------
    def _show_data_days(self, db, chat_id, message_id, user):
        include_terminal = self._is_owner(user["tg_id"])
        accts = self._visible_accounts(db, user, include_terminal=include_terminal)
        name = esc((user.get("first_name") if user else "") or "there")
        tz_name = self._user_tz_name(db, user)
        if not accts:
            self._show(chat_id, message_id,
                       "<b>📊 My Data & Days</b>\n\n"
                       f"Nothing to show yet, {name}! 🌱 Create an account first and your data and days will live here 😊",
                       markup=inline([[_btn("🆕 Create Account", "db"), _btn("⬅️ Back", "mn")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
            return
        lines = ["<b>📊 My Data & Days</b>", "",
                 f"Here is how your accounts are doing, {name} 😊", ""]
        rows = []
        for a in accts:
            quota = a.get("quota_bytes") or 0
            used = a.get("used_bytes") or 0
            left_bytes = max(0, quota - used) if quota else 0
            _exp, left = _days_left(a.get("expires_at"), tz_name)
            dot = self._acct_status_dot(a)
            proto = PROTO_TITLE.get(a["protocol"], a["protocol"].upper())
            if quota:
                data_txt = (f"{_fmt_bytes(used)} of {_fmt_bytes(quota)} used 😊 "
                            f"{_fmt_bytes(left_bytes)} left")
            else:
                data_txt = f"{_fmt_bytes(used)} used · Unlimited ♾️"
            lines.append(f"{dot} {esc(a['username'])} · {esc(proto)}")
            lines.append(f"📊 {esc(data_txt)}")
            lines.append(f"⏳ {esc(_fmt_days(left))} left")
            lines.append(f"expires {esc(_fmt_date(a.get('expires_at'), tz_name))}")
            lines.append("")
            rows.append([_btn(f"📄 {a['username']}", f"ac:{a['id']}"),
                         _btn("🗓️ Renew", f"ren:a:{a['id']}")])
        rows.append([_btn("🗓️ Renew", "ren"), _btn("➕ Top Up", "top")])
        rows.append([_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines).rstrip(), markup=inline(rows))

    # -- separate Renew and Top Up flows -----------------------------------
    def _show_topup_list(self, db, chat_id, message_id, user):
        from . import bot_store as bs
        include_terminal = self._is_owner(user["tg_id"])
        accts = self._visible_accounts(db, user, include_terminal=include_terminal)
        first = (user.get("first_name") or "") or "there"
        name = esc(first)
        if not accts:
            self._show(chat_id, message_id,
                       "<b>➕ Top Up</b>\n\n"
                       f"You don't have any accounts yet, {name} 🌱 Tap 🆕 Create Account and I'll help you get started 😊",
                       markup=inline([[_btn("🆕 Create Account", "db"), _btn("⬅️ Back", "mn")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
            return
        tz_name = self._user_tz_name(db, user)
        lines = ["<b>➕ Top Up</b>", "",
                 f"Pick the account to top up, {name} 😊 You choose the GB, then DEIZZEN checks it ✅", ""]
        rows = []
        for a in accts:
            proto = PROTO_TITLE.get(a["protocol"], a["protocol"].upper())
            quota = a.get("quota_bytes") or 0
            data_txt = _fmt_bytes(quota) if quota else "Unlimited ♾️"
            lines.append(f"{self._acct_status_dot(a)} {esc(a['username'])} · {esc(proto)} · "
                         f"data {esc(data_txt)} · expires {esc(_fmt_date(a.get('expires_at'), tz_name))}")
            if bs.pending_topup(db, a["id"]):
                rows.append([_btn(f"⌛ {a['username']} · pending", f"ac:{a['id']}"),
                             _btn(f"📄 {a['username']}", f"ac:{a['id']}")])
            else:
                rows.append([_btn(f"➕ {a['username']} · {proto}", f"top:a:{a['id']}"),
                             _btn(f"📄 {a['username']}", f"ac:{a['id']}")])
        rows.append([_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _request_account(self, db, user, raw_id):
        return self._owned_account(db, user, raw_id, include_terminal=self._is_owner(user["tg_id"]))

    def _show_topup_gb_prompt(self, db, chat_id, message_id, user, row, note=None, error=None):
        from . import bot_store as bs
        aid = int(row["id"])
        first = (user.get("first_name") or "") or "there"
        if bs.pending_topup(db, aid):
            self._show(chat_id, message_id,
                       "<b>⌛ Top-up already requested</b>\n\n"
                       f"No worries, {esc(first)}! 🤗 Your top-up for <code>{esc(row['username'])}</code> is already "
                       "waiting for DEIZZEN ✨ We'll message you here as soon as there's an answer 🤝",
                       markup=inline([[_btn("⬅️ Back", "top"), _btn("🏠 Main Menu", "m:main")]]))
            return
        if not (row.get("quota_bytes") or 0):
            self._show(chat_id, message_id,
                       f"<b>♾️ Unlimited data</b>\n\nGood news, {esc(first)}! <code>{esc(row['username'])}</code> "
                       "already has unlimited data, so it doesn't need a top-up 😊 You can still renew it any time 🗓️",
                       markup=inline([[_btn("🗓️ Renew", "ren"), _btn("⬅️ Back", "top")]]))
            return
        self._save_state(db, chat_id, {"flow": "topup", "step": "gb",
                                       "account_id": aid, "message": ""})
        lines = [f"<b>➕ Top Up {esc(row['username'])}</b>", ""]
        if note:
            lines += [note, ""]
        if error:
            lines += [error, ""]
        lines += [topup_prompt_text(first, row["username"]), "",
                  "Type the GB amount and send it ✍️"]
        rows = [
            [_btn("⬅️ Back", "top"), _btn("❌ Cancel", "top:c")],
            [_btn("🏠 Main Menu", "m:main")],
        ]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _show_topup_message_prompt(self, db, chat_id, message_id, user, row, gb, note=None, error=None):
        aid = int(row["id"])
        self._save_state(db, chat_id, {"flow": "topup", "step": "message",
                                       "account_id": aid, "gb": float(gb), "message": ""})
        lines = ["<b>💬 Message for DEIZZEN (optional)</b>", ""]
        if note:
            lines += [note, ""]
        if error:
            lines += [error, ""]
        lines += [f"Account: <code>{esc(row['username'])}</code>",
                  f"Asking for: <code>{float(gb):g} GB</code>", "",
                  "Type a short message, or tap ⏭️ Skip ✍️"]
        rows = [
            [_btn("⏭️ Skip", "top:skip"), _btn("❌ Cancel", "top:c")],
            [_btn("⬅️ Back", f"top:a:{aid}"), _btn("🏠 Main Menu", "m:main")],
        ]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _show_topup_review(self, db, chat_id, message_id, user, st):
        row = self._request_account(db, user, st.get("account_id"))
        if not row:
            self._save_state(db, chat_id, None)
            self._show_topup_list(db, chat_id, message_id, user)
            return
        tz_name = self._user_tz_name(db, user)
        gb = float(st.get("gb") or 0)
        message = str(st.get("message") or "").strip()
        self._save_state(db, chat_id, {"flow": "topup", "step": "review",
                                       "account_id": row["id"], "gb": gb, "message": message})
        proto = PROTO_TITLE.get(row["protocol"], str(row["protocol"]).upper())
        msg_txt = f'"{message}"' if message else "—"
        lines = ["<b>➕ Top-up request</b>", "",
                 f"Account: <code>{esc(row['username'])}</code> ({esc(proto)}) · expires {esc(_fmt_date(row.get('expires_at'), tz_name))}",
                 f"Asking for: <code>{gb:g} GB</code>",
                 f"Message: <code>{esc(msg_txt)}</code>"]
        rows = [
            [_btn("📤 Send Request", "top:send"), _btn("✏️ Edit", "top:edit")],
            [_btn("❌ Cancel", "top:c")],
        ]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _handle_user_request_callback(self, db, chat_id, message_id, user, data):
        from . import bot_store as bs
        if data in ("ren", "rt") or data.startswith(("ren:", "rt:")):
            self._renew_entry(db, chat_id, message_id, user, self._is_owner(user["tg_id"]))
            return
        include_terminal = self._is_owner(user["tg_id"])
        first = (user.get("first_name") or "") or "there"
        name = esc(first)
        parts = data.split(":")
        if data == "top":
            self._save_state(db, chat_id, None)
            self._show_topup_list(db, chat_id, message_id, user)
            return
        kind = parts[0]
        action = parts[1] if len(parts) > 1 else ""
        arg = parts[2] if len(parts) > 2 else ""
        extra = parts[3] if len(parts) > 3 else ""
        # Top-up callbacks
        if action == "a":
            row = self._request_account(db, user, arg)
            if not row:
                self._save_state(db, chat_id, None)
                self._show_topup_list(db, chat_id, message_id, user)
                return
            self._show_topup_gb_prompt(db, chat_id, message_id, user, row)
            return
        if action == "skip":
            st = self._load_state(db, chat_id) or {}
            if st.get("flow") != "topup" or st.get("step") != "message":
                self._show_topup_list(db, chat_id, message_id, user)
                return
            st["message"] = ""
            self._show_topup_review(db, chat_id, message_id, user, st)
            return
        if action == "edit":
            st = self._load_state(db, chat_id) or {}
            row = self._request_account(db, user, st.get("account_id"))
            if not row:
                self._show_topup_list(db, chat_id, message_id, user)
                return
            self._show_topup_gb_prompt(db, chat_id, message_id, user, row,
                                       note=f"Current pick: <code>{float(st.get('gb') or 0):g} GB</code> ✏️")
            return
        if action == "c":
            self._save_state(db, chat_id, None)
            self._show_topup_list(db, chat_id, message_id, user)
            return
        if action == "send":
            st = self._load_state(db, chat_id) or {}
            if st.get("flow") != "topup" or st.get("step") != "review":
                self._show_topup_list(db, chat_id, message_id, user)
                return
            row = self._request_account(db, user, st.get("account_id"))
            gb = float(st.get("gb") or 0)
            message = str(st.get("message") or "").strip()[:300]
            if not row or gb <= 0:
                self._save_state(db, chat_id, None)
                self._show_topup_list(db, chat_id, message_id, user)
                return
            if bs.pending_topup(db, row["id"]):
                self._save_state(db, chat_id, None)
                self._show(chat_id, message_id,
                           f"<b>⌛ Top-up already requested</b>\n\nNo worries, {name}! 🤗 Your top-up for "
                           f"<code>{esc(row['username'])}</code> is already waiting for DEIZZEN ✨",
                           markup=inline([[_btn("⬅️ Back", "top"), _btn("🏠 Main Menu", "m:main")]]))
                return
            req = bs.create_topup(db, user["tg_id"], row["id"], gb, message=message)
            tid = req["id"] if req else 0
            bs.log_activity(db, f"tg:{user['tg_id']}", "bot.topup_request", str(row["username"]))
            self._save_state(db, chat_id, None)
            self._notify_admin(
                f"<b>➕ Top-up request</b>\n👤 {esc(_user_label(user))} · <code>{user['tg_id']}</code>\n"
                f"👤 {esc(row['username'])} ({esc(row['protocol'].upper())}) · +{gb:g} GB\n"
                f"💬 {esc(message or '—')}",
                markup=inline([[_btn("👤 Review Top Up", f"tp:v:{tid}")],
                               [_btn("🛡️ Admin Panel", "ap")]]))
            self._show(chat_id, message_id,
                       topup_requested_text(first, row["username"], gb),
                       markup=inline([[_btn("📂 My Accounts", "ma"), _btn("➕ Top Up", "top")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
            return
        self._show_topup_list(db, chat_id, message_id, user)

    def _handle_topup_text(self, db, chat_id, message_id, user, st, text):
        is_owner = self._is_owner(user["tg_id"])
        if not self._can_create(user, is_owner):
            self._save_state(db, chat_id, None)
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        row = self._request_account(db, user, st.get("account_id"))
        if not row:
            self._save_state(db, chat_id, None)
            self._show_topup_list(db, chat_id, message_id, user)
            return
        step = st.get("step") or "gb"
        first = (user.get("first_name") or "") or "there"
        if step == "gb":
            gb = _parse_data_answer(text)
            if gb is None or gb > 100000:
                self._show_topup_gb_prompt(
                    db, chat_id, message_id, user, row,
                    error="<b>💙 Oops — let's try that again</b>\n\n"
                          f"No worries, {esc(first)}! Please type the GB amount as a number above 0 — for example: 10 😊")
                return
            self._show_topup_message_prompt(db, chat_id, message_id, user, row, gb)
            return
        if step == "message":
            message = str(text or "").strip()[:300]
            st["message"] = message
            self._show_topup_review(db, chat_id, message_id, user, st)
            return
        self._show_topup_list(db, chat_id, message_id, user)

    # -- admin request review screens --------------------------------------
    def _show_admin_renewals(self, db, chat_id, message_id):
        from . import bot_store as bs
        reqs = bs.list_pending_renewals(db)
        if not reqs:
            self._show(chat_id, message_id,
                       "<b>🗓️ Renewal requests</b>\n\n🎉 All caught up — no renewal requests waiting ✨",
                       markup=inline([[_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))
            return
        lines = [f"<b>🗓️ Renewal requests: {len(reqs)}</b>", "", "Tap a request to review it 🙏", ""]
        rows = []
        for r in reqs:
            proto = PROTO_TITLE.get(r["protocol"], str(r["protocol"]).upper())
            lines.append(f"👤 {esc(r['username'])} ({esc(proto)}) · +{r['days']} days · user {r['tg_id']}")
            rows.append([_btn(f"👤 {r['username']} · {proto}", f"rr:v:{r['id']}"),
                         _btn("✅ Approve", f"rr:a:{r['id']}")])
        rows.append([_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _show_admin_topups(self, db, chat_id, message_id):
        from . import bot_store as bs
        reqs = bs.list_pending_topups(db)
        if not reqs:
            self._show(chat_id, message_id,
                       "<b>➕ Top-up requests</b>\n\n🎉 All caught up — no top-up requests waiting ✨",
                       markup=inline([[_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))
            return
        lines = [f"<b>➕ Top-up requests: {len(reqs)}</b>", "", "Tap a request to review it 🙏", ""]
        rows = []
        for t in reqs:
            proto = PROTO_TITLE.get(t["protocol"], str(t["protocol"]).upper())
            lines.append(f"👤 {esc(t['username'])} ({esc(proto)}) · +{float(t['gb']):g} GB · user {t['tg_id']}")
            rows.append([_btn(f"👤 {t['username']} · {proto}", f"tp:v:{t['id']}"),
                         _btn("✅ Approve", f"tp:a:{t['id']}")])
        rows.append([_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _show_admin_request_detail(self, db, chat_id, message_id, kind, req_id, note=None):
        from . import bot_store as bs
        is_renew = kind == "renewal"
        kb = "rr" if is_renew else "tp"
        row = bs.get_renewal(db, req_id) if is_renew else bs.get_topup(db, req_id)
        if not row:
            if is_renew:
                self._show_admin_renewals(db, chat_id, message_id)
            else:
                self._show_admin_topups(db, chat_id, message_id)
            return
        u = bs.get_user(db, row["tg_id"]) or {"tg_id": row["tg_id"], "first_name": "User", "username": ""}
        tz_name = self._tz_name()
        _exp, left = _days_left(row.get("expires_at"), tz_name)
        exp_txt = _fmt_date(row.get("expires_at"), tz_name)
        quota = int(row.get("quota_bytes") or 0)
        used = int(row.get("used_bytes") or 0)
        data_txt = (f"{_fmt_bytes(used)} used of {_fmt_bytes(quota)}" if quota
                    else f"{_fmt_bytes(used)} used · Unlimited")
        proto = PROTO_TITLE.get(row["protocol"], str(row["protocol"]).upper())
        status = str(row.get("status") or "pending")
        title = "🗓️ Renewal request" if is_renew else "➕ Top-up request"
        asking = (f"<code>{int(row['days'])} days</code>" if is_renew
                  else f"<code>{float(row['gb']):g} GB</code>")
        msg = str(row.get("message") or "").strip() or "—"
        lines = [f"<b>{title}</b>", ""]
        if note:
            lines += [note, ""]
        lines += [
            f"👤 User: {esc(_user_label(u))} · <code>{row['tg_id']}</code>",
            f"👤 Account: <code>{esc(row['username'])}</code> ({esc(proto)})",
            f"⌛ Current: {esc(_fmt_days(left))} left · expires {esc(exp_txt)}",
            f"📊 Data: {esc(data_txt)}",
            f"{'🗓️' if is_renew else '➕'} Asking for: {asking}",
            f"💬 Message: <code>{esc(msg)}</code>",
            f"⌛ Status: {'pending' if status == 'pending' else esc(status)}",
        ]
        rows = [
            [_btn("✅ Approve", f"{kb}:a:{row['id']}"), _btn("🎚️ Change Amount", f"{kb}:c:{row['id']}")],
            [_btn("💬 Reply", f"{kb}:r:{row['id']}"), _btn("🚫 Decline", f"{kb}:d:{row['id']}")],
            [_btn("⬅️ Back", "rn:0" if is_renew else "tp:0")],
        ]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _handle_admin_request_callback(self, db, chat_id, message_id, admin, data):
        from . import bot_store as bs
        parts = str(data).split(":")
        if len(parts) < 3:
            self._show_admin_panel(db, chat_id, message_id)
            return
        kb, action, raw_id = parts[0], parts[1], parts[2]
        kind = "renewal" if kb == "rr" else "topup"
        try:
            req_id = int(raw_id)
        except ValueError:
            self._show_admin_panel(db, chat_id, message_id)
            return
        row = bs.get_renewal(db, req_id) if kind == "renewal" else bs.get_topup(db, req_id)
        if not row:
            if kind == "renewal":
                self._show_admin_renewals(db, chat_id, message_id)
            else:
                self._show_admin_topups(db, chat_id, message_id)
            return
        label = "renewal" if kind == "renewal" else "top-up"
        if action == "v":
            self._show_admin_request_detail(db, chat_id, message_id, kind, req_id)
            return
        if action == "c":
            if (row.get("status") or "") != "pending":
                self._show_admin_request_detail(db, chat_id, message_id, kind, req_id)
                return
            self._save_state(db, chat_id, {"flow": "admin_change_amount", "kind": kind, "id": req_id})
            unit = "days" if kind == "renewal" else "GB"
            cur = f"{int(row['days'])} days" if kind == "renewal" else f"{float(row['gb']):g} GB"
            self._show(chat_id, message_id,
                       "<b>🎚️ Change Amount</b>\n\n"
                       f"Current ask: <code>{cur}</code>\n\n"
                       f"Type the new amount in {unit} for <code>{esc(row['username'])}</code> and send it ✍️",
                       markup=inline([[_btn("⬅️ Back", f"{kb}:v:{req_id}")]]))
            return
        if action == "r":
            if (row.get("status") or "") != "pending":
                self._show_admin_request_detail(db, chat_id, message_id, kind, req_id)
                return
            self._save_state(db, chat_id, {"flow": "admin_request_reply", "kind": kind, "id": req_id})
            self._show(chat_id, message_id,
                       f"<b>💬 Reply to {esc(_user_label(bs.get_user(db, row['tg_id']) or {}))}</b>\n\n"
                       f"Type your message about this {label} request for <code>{esc(row['username'])}</code> ✍️\n"
                       "The request stays open after your reply ⌛",
                       markup=inline([[_btn("⬅️ Back", f"{kb}:v:{req_id}")]]))
            return
        if action == "d":
            if (row.get("status") or "") != "pending":
                self._show_admin_request_detail(db, chat_id, message_id, kind, req_id)
                return
            self._save_state(db, chat_id, {"flow": "admin_request_decline", "kind": kind, "id": req_id})
            self._show(chat_id, message_id,
                       "<b>🚫 Decline request</b>\n\n"
                       "Type a short reason for the user, or tap ⏭️ Skip to decline without a reason ✍️",
                       markup=inline([[_btn("⏭️ Skip", f"{kb}:ds:{req_id}"),
                                      _btn("⬅️ Back", f"{kb}:v:{req_id}")]]))
            return
        if action == "ds":
            self._apply_request_decision(db, chat_id, message_id, admin, kind, req_id, False, reason="")
            return
        self._show_admin_request_detail(db, chat_id, message_id, kind, req_id)

    def _handle_admin_change_amount_text(self, db, chat_id, message_id, admin, st, text):
        from . import bot_store as bs
        kind, req_id = st.get("kind"), st.get("id")
        kb = "rr" if kind == "renewal" else "tp"
        back = inline([[_btn("⬅️ Back", f"{kb}:v:{req_id}")]])
        if kind == "renewal":
            val = _parse_days_answer(text)
            if val is None or val > 3650:
                self._show(chat_id, message_id,
                           "<b>💙 Let's try that again</b>\n\nSend a whole number of days above 0, for example: 14 😊",
                           markup=back)
                return
            row = bs.set_renewal_days(db, req_id, val)
            note = f"✅ Amount changed to <code>{val} days</code> — tap ✅ Approve to grant it."
        else:
            val = _parse_data_answer(text)
            if val is None or val > 100000:
                self._show(chat_id, message_id,
                           "<b>💙 Let's try that again</b>\n\nSend a GB amount above 0, for example: 10 😊",
                           markup=back)
                return
            row = bs.set_topup_gb(db, req_id, val)
            note = f"✅ Amount changed to <code>{val:g} GB</code> — tap ✅ Approve to grant it."
        self._save_state(db, chat_id, None)
        if not row:
            self._show_admin_panel(db, chat_id, message_id)
            return
        self._show_admin_request_detail(db, chat_id, message_id, kind, req_id, note=note)

    def _handle_admin_request_reply_text(self, db, chat_id, message_id, admin, st, text):
        from . import bot_store as bs
        kind, req_id = st.get("kind"), st.get("id")
        kb = "rr" if kind == "renewal" else "tp"
        row = bs.get_renewal(db, req_id) if kind == "renewal" else bs.get_topup(db, req_id)
        self._save_state(db, chat_id, None)
        if not row:
            self._show_admin_panel(db, chat_id, message_id)
            return
        label = "renewal" if kind == "renewal" else "top-up"
        msg = (f"<b>💬 Message from DEIZZEN</b>\n\n{esc(text)}\n\n"
               f"About your {label} request for <code>{esc(row['username'])}</code>. "
               "Your request is still open ⌛")
        try:
            self._send(row["tg_id"], msg)
        except Exception:
            pass
        try:
            bs.notify(db, row["tg_id"], f"{kind}_reply", f"💬 DEIZZEN replied about {row['username']}: {text}")
        except Exception:
            pass
        bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.request_reply", str(row["username"]))
        self._show_admin_request_detail(db, chat_id, message_id, kind, req_id,
                                        note="✅ Reply sent — the request is still open ⌛")

    def _handle_admin_request_decline_text(self, db, chat_id, message_id, admin, st, text):
        reason = str(text or "").strip()
        if reason.lower() in ("-", "skip", "none"):
            reason = ""
        self._save_state(db, chat_id, None)
        self._apply_request_decision(db, chat_id, message_id, admin, st.get("kind"), st.get("id"),
                                     False, reason=reason[:300])

    def _apply_request_decision(self, db, chat_id, message_id, admin, kind, req_id, approved,
                                granted=None, reason=""):
        from . import bot_store as bs
        reason = str(reason or "").strip()[:300]
        if kind == "renewal":
            row = bs.get_renewal(db, req_id)
            if not row or (row.get("status") or "") != "pending":
                self._show(chat_id, message_id,
                           "<b>⌛ Request already handled</b>\n\nThis renewal request is no longer waiting 😊",
                           markup=inline([[_btn("⬅️ Back", "rn:0"), _btn("🛡️ Admin Panel", "ap")]]))
                return
            renewal = bs.decide_renewal(db, req_id, approved, granted_days=granted, reason=reason)
            raw = db.conn.execute("SELECT * FROM accounts WHERE id=?", (renewal["account_id"],)).fetchone()
            acct = dict(raw) if raw else None
            if acct:
                if approved:
                    prev_status = (acct.get("status") or "").lower()
                    try:
                        from . import account_limits as al
                        res = al.adjust_expiry(db, acct["protocol"], acct["username"],
                                               int(renewal.get("granted_days") or renewal["days"]))
                        if (acct["protocol"] != "ssh" and prev_status == "expired"
                                and res.get("status") == "active"):
                            try:
                                al.set_xray_account_enabled(db, acct["protocol"], acct["username"], True)
                            except Exception as exc2:
                                print(f"telegram renewal xray enable error: {exc2!r}", file=sys.stderr, flush=True)
                    except Exception as exc:
                        print(f"telegram renewal apply error: {exc!r}", file=sys.stderr, flush=True)
                granted_days = int(renewal.get("granted_days") or renewal["days"])
                if approved:
                    msg = (f"🎉 Your renewal for '{acct['username']}' was approved! "
                           f"✅ {granted_days} day(s) added. Enjoy your connection 🌍")
                else:
                    msg = (f"💙 Your renewal request for '{acct['username']}' was declined."
                           + (f"\nReason: {reason}" if reason else "")
                           + f"\nMessage DEIZZEN at {OWNER_USERNAME} if you'd like to talk it over 🤝")
                bs.notify(db, renewal["tg_id"], "renewal_approved" if approved else "renewal_declined", msg)
                try:
                    self._send(renewal["tg_id"], msg, markup=inline([[_btn("📂 My Accounts", "ma")]]))
                except Exception:
                    pass
                bs.log_activity(db, f"tg:{admin['tg_id']}",
                                "bot.renewal_approve" if approved else "bot.renewal_decline",
                                str(acct["username"]))
        else:
            row = bs.get_topup(db, req_id)
            if not row or (row.get("status") or "") != "pending":
                self._show(chat_id, message_id,
                           "<b>⌛ Request already handled</b>\n\nThis top-up request is no longer waiting 😊",
                           markup=inline([[_btn("⬅️ Back", "tp:0"), _btn("🛡️ Admin Panel", "ap")]]))
                return
            topup = bs.decide_topup(db, req_id, approved, granted_gb=granted, reason=reason)
            raw = db.conn.execute("SELECT * FROM accounts WHERE id=?", (topup["account_id"],)).fetchone()
            acct = dict(raw) if raw else None
            if acct:
                re_enabled = False
                granted_gb = float(topup.get("granted_gb") if topup.get("granted_gb") is not None else topup["gb"])
                if approved:
                    prev = dict(acct)
                    try:
                        from . import account_limits as al
                        data_off = al.confirmed_data_off(db, prev["id"])
                        al.edit_limits(db, acct["protocol"], acct["username"], add_quota_gb=granted_gb)
                        old_quota = int(prev.get("quota_bytes") or 0)
                        old_used = int(prev.get("used_bytes") or 0)
                        was_out = ((prev.get("status") or "").lower() == "suspended"
                                   and old_quota > 0 and old_used >= old_quota and data_off)
                        user_off = self._get_marker(db, "user_off", prev["id"]) == str(topup["tg_id"])
                        admin_off = self._get_marker(db, "admin_off", prev["id"]) == "1"
                        if was_out and not user_off and not admin_off:
                            if prev["protocol"] == "ssh":
                                r_on = al.turn_on_ssh(db, prev["username"])
                                re_enabled = bool(r_on.get("on"))
                            else:
                                r_on = al.set_xray_account_enabled(db, prev["protocol"], prev["username"], True)
                                re_enabled = bool(r_on.get("api_ok", True))
                            if re_enabled:
                                al.mark_data_off(db, prev["id"], False)
                                bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.topup_reenable",
                                                str(prev["username"]))
                    except Exception as exc:
                        print(f"telegram topup apply error: {exc!r}", file=sys.stderr, flush=True)
                gb_txt = f"{granted_gb:g} GB"
                extra = " Your account is back on ✅" if re_enabled else ""
                if approved:
                    msg = (f"🎉 Your top-up for '{acct['username']}' was approved! "
                           f"✅ {gb_txt} added to your data.{extra} Enjoy your connection 🌍")
                else:
                    msg = (f"💙 Your top-up request for '{acct['username']}' was declined."
                           + (f"\nReason: {reason}" if reason else "")
                           + f"\nMessage DEIZZEN at {OWNER_USERNAME} if you'd like to talk it over 🤝")
                bs.notify(db, topup["tg_id"], "topup_approved" if approved else "topup_declined", msg)
                try:
                    self._send(topup["tg_id"], msg, markup=inline([[_btn("📂 My Accounts", "ma")]]))
                except Exception:
                    pass
                bs.log_activity(db, f"tg:{admin['tg_id']}",
                                "bot.topup_approve" if approved else "bot.topup_decline",
                                str(acct["username"]))
        ren_n = len(bs.list_pending_renewals(db))
        top_n = len(bs.list_pending_topups(db))
        remaining = ren_n + top_n
        self._show(chat_id, message_id,
                   f"✅ Done — {remaining} request(s) still waiting ✨",
                   markup=inline([[_btn(f"🗓️ Renewals ({ren_n})", "rn:0"),
                                  _btn(f"➕ Top Ups ({top_n})", "tp:0")],
                                 [_btn("🛡️ Admin Panel", "ap"), _btn("🏠 Main Menu", "m:main")]]))

    def _handle_support_text(self, db, chat_id, message_id, user, text):
        from . import bot_store as bs
        is_owner = self._is_owner(user["tg_id"])
        if not self._can_create(user, is_owner):
            self._save_state(db, chat_id, None)
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        first = (user.get("first_name") or "") or "there"
        self._save_state(db, chat_id, None)
        admin_msg = (
            "<b>💬 Support message</b>\n\n"
            f"👤 From: {esc(_user_label(user))} · <code>{user['tg_id']}</code>\n\n"
            f"✍️ {esc(text)}"
        )
        try:
            self._send(int(self.admin_id), admin_msg,
                       markup=inline([[_btn("💬 Reply", f"sp:r:{user['tg_id']}"),
                                      _btn("🛡️ Admin Panel", "ap")],
                                     [_btn("🏠 Main Menu", "m:main")]]))
        except Exception:
            pass
        bs.log_activity(db, f"tg:{user['tg_id']}", "bot.support_message", str(self.admin_id))
        self._show(chat_id, message_id,
                   "<b>✅ Message sent</b>\n\n"
                   f"Thank you, {esc(first)}! 🤝 Your message is on its way to DEIZZEN ✨ "
                   "You'll get the reply right here in this chat 💬",
                   markup=inline([[_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")]]))

    def _start_support_reply(self, db, chat_id, message_id, data):
        from . import bot_store as bs
        try:
            tg = int(data.split(":", 2)[2])
        except (ValueError, IndexError):
            self._show_admin_panel(db, chat_id, message_id)
            return
        target = bs.get_user(db, tg)
        if not target:
            self._show_admin_panel(db, chat_id, message_id)
            return
        self._save_state(db, chat_id, {"flow": "support_reply", "target_tg": tg})
        self._show(chat_id, message_id,
                   f"<b>💬 Reply to {esc(_user_label(target))}</b>\n\n"
                   "Type your reply below and I'll deliver it to them right away ✍️",
                   markup=inline([[_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))

    def _handle_support_reply_text(self, db, chat_id, message_id, user, st, text):
        from . import bot_store as bs
        tg = st.get("target_tg")
        target = bs.get_user(db, tg) if tg else None
        self._save_state(db, chat_id, None)
        if not target:
            self._show(chat_id, message_id,
                       "💙 That user is no longer available right now 😢",
                       markup=inline([[_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))
            return
        reply = (
            "<b>💬 Reply from DEIZZEN</b>\n\n"
            f"{esc(text)}\n\n"
                                  "💬 Need anything else? Tap 📋 Menu → 💬 Support any time 🤝"
        )
        delivered = True
        try:
            self._send(target["tg_id"], reply)
        except Exception:
            delivered = False
        try:
            bs.notify(db, target["tg_id"], "support_reply", f"💬 DEIZZEN replied: {text}")
        except Exception:
            pass
        bs.log_activity(db, f"tg:{self.admin_id}", "bot.support_reply", str(target["tg_id"]))
        if delivered:
            msg = f"✅ Reply sent to {esc(_user_label(target))}! 🎉"
        else:
            msg = (f"💙 I couldn't message {esc(_user_label(target))} right now 😢 "
                   "They may have blocked the bot or not started it yet 🤝")
        self._show(chat_id, message_id, msg,
                   markup=inline([[_btn("🛡️ Admin Panel", "ap"), _btn("🏠 Main Menu", "m:main")]]))

    def _show_notifications(self, db, chat_id, message_id, user):
        from . import bot_store as bs
        items = bs.recent_notifications(db, user["tg_id"], limit=20)
        if not items:
            text = ("<b>🔔 Notifications</b>\n\n"
                    "Nothing here yet 😊 We'll let you know about renewals, expiry and data alerts right here 🔔")
        else:
            lines = ["<b>🔔 Notifications</b>", "", "Here is everything we've sent you so far 💌", ""]
            for n in items:
                lines.append(esc(n.get("text") or ""))
            text = "\n".join(lines)
        bs.mark_notifications_seen(db, user["tg_id"])
        self._show(chat_id, message_id, text,
                   markup=inline([[_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")]]))

    def _show_profile(self, db, chat_id, message_id, user):
        from . import bot_store as bs
        plan = _plan_for(db, user)
        count = bs.count_user_accounts(db, user["tg_id"])
        if self._is_owner(user["tg_id"]):
            count = len(self._visible_accounts(db, user, include_terminal=True))
        tz_name = self._user_tz_name(db, user)
        uname = f"@{user['username']}" if user.get("username") else "—"
        joined = _fmt_date(user.get("joined_at"), tz_name)
        speed = ((plan or {}).get("speed_mbps") or "Unlimited")
        speed_txt = f"{speed} Mbps" if (plan or {}).get("speed_mbps") else "Unlimited speed"
        name = esc(user.get('first_name') or 'there')
        lines = [
            "<b>👤 My Profile</b>",
            "",
            f"👋 Hello, {name}! Here is your account summary 😊",
            "",
            f"Name: <code>{name}</code>",
            f"🆔 ID: <code>{user['tg_id']}</code>",
            f"👤 Username: <code>{esc(uname)}</code>",
            f"🌱 Joined: {esc(joined)}",
            f"📦 Plan: {esc((plan or {}).get('name') or '—')}",
            f"📂 Accounts: {count} of {(plan or {}).get('max_accounts') or '—'}",
        ]
        # Speed is an SSH-only limit. Never show it to a user who has no
        # SSH accounts (for example a trial Xray-only user).
        visible = self._visible_accounts(db, user, include_terminal=self._is_owner(user["tg_id"]))
        if any(a.get("protocol") == "ssh" for a in visible):
            lines.append(f"⚡ Speed: {esc(speed_txt)} per device (SSH only)")
        lines += [
            f"🕰️ Time Zone: <code>{esc(tz_name)}</code>",
            "",
            "⏱️ Duration, 📊 data and 📱 SSH devices are chosen when you create an account ✨",
        ]
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([[_btn("🕰️ Time Zone", "tz"), _btn("⬅️ Back", "mn")],
                                  [_btn("🏠 Main Menu", "m:main")]]))

    def _show_timezone(self, db, chat_id, message_id, user):
        tz_name = self._user_tz_name(db, user)
        first = (user.get("first_name") if user else "") or "there"
        self._show(chat_id, message_id, timezone_text(tz_name, first),
                   markup=timezone_markup(tz_name))

    def _handle_timezone_callback(self, db, chat_id, message_id, user, data):
        from . import bot_store as bs
        is_owner = self._is_owner(user["tg_id"])
        if not (is_owner or user.get("status") == "approved"):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        if data == "tz:t":
            self._save_state(db, chat_id, {"flow": "timezone"})
            cur = self._user_tz_name(db, user)
            first = (user.get("first_name") or "") or "there"
            self._show(chat_id, message_id,
                       "<b>🕰️ Type a Time Zone</b>\n\n"
                       f"Send a name like <code>Europe/London</code> or <code>Africa/Nairobi</code>, {esc(first)} ✍️\n"
                       f"Current zone: <code>{esc(cur)}</code>",
                       markup=inline([[_btn("⬅️ Back", "tz"), _btn("❌ Cancel", "pf")]]))
            return
        if data.startswith("tz:i:"):
            try:
                idx = int(data.split(":", 2)[2])
            except (ValueError, IndexError):
                idx = -1
            if 0 <= idx < len(COMMON_TIMEZONES):
                bs.set_user_timezone(db, user["tg_id"], COMMON_TIMEZONES[idx])
                bs.log_activity(db, f"tg:{user['tg_id']}", "bot.timezone", COMMON_TIMEZONES[idx])
                self._save_state(db, chat_id, None)
                self._show_timezone(db, chat_id, message_id, user)
                return
        self._show_timezone(db, chat_id, message_id, user)

    def _handle_timezone_text(self, db, chat_id, message_id, user, text):
        from . import bot_store as bs
        tz = normalize_timezone(text)
        if not tz:
            self._show(chat_id, message_id,
                       "<b>💙 Oops — that time zone was not found</b>\n\n"
                       f"<code>{esc(text)}</code> is not a valid time zone 😊 "
                       "Please type a name like <code>Europe/London</code> or <code>Africa/Nairobi</code>.",
                       markup=inline([[_btn("⬅️ Back", "tz"), _btn("❌ Cancel", "pf")]]))
            return
        bs.set_user_timezone(db, user["tg_id"], tz)
        bs.log_activity(db, f"tg:{user['tg_id']}", "bot.timezone", tz)
        self._save_state(db, chat_id, None)
        first = (user.get("first_name") or "") or "there"
        self._show(chat_id, message_id,
                   f"<b>✅ Time Zone saved</b>\n\n"
                   f"All set, {esc(first)}! Your time zone is now <code>{esc(tz)}</code> 🕰️",
                   markup=inline([[_btn("⬅️ Back", "tz"), _btn("🏠 Main Menu", "m:main")]]))

    # -- Monitor: own accounts, status screens, safe account actions -------
    def _get_marker(self, db, kind, account_id):
        from . import bot_store as bs
        return bs.get_setting(db, f"{kind}:{int(account_id)}", "")

    def _set_marker(self, db, kind, account_id, value):
        from . import bot_store as bs
        bs.set_setting(db, f"{kind}:{int(account_id)}", "" if value is None else str(value))

    def _clear_marker(self, db, kind, account_id):
        self._set_marker(db, kind, account_id, None)

    def _online_snapshot(self, db):
        try:
            from . import online as online_mod
            return online_mod.snapshot(db)
        except Exception:
            return None

    def _ssh_connected(self, db, row, snap=None):
        """Live SSH connection count for one account, or None if unknown."""
        if (row.get("status") or "").lower() != "active":
            return 0
        snap = snap if snap is not None else self._online_snapshot(db)
        if not snap:
            return None
        ssh_info = snap.get("ssh") or {}
        if ssh_info.get("available") is False:
            return None
        return int((snap.get("ssh_devices_by_account") or {}).get(row["username"], 0) or 0)

    def _account_lock_reason(self, db, row, user=None):
        """Why an account cannot be turned on by the user (None = not locked).

        Users may turn on only an account they turned off themselves.
        Admin-off, blocked, suspended, expired and out-of-data stay locked.
        """
        status = (row.get("status") or "active").lower()
        exp = row.get("expires_at")
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if status == "expired" or (exp and str(exp) <= now):
            return "expired"
        quota = int(row.get("quota_bytes") or 0)
        used = int(row.get("used_bytes") or 0)
        if quota > 0 and used >= quota:
            return "out_of_data"
        if status == "blocked":
            return "blocked"
        if status == "suspended":
            tg = int(user["tg_id"]) if user else None
            if tg is not None and self._get_marker(db, "user_off", row["id"]) == str(tg):
                return None
            # Admin-off (bot or terminal) stays locked: never offer Turn On.
            return "admin_off"
        return None

    def _monitor_dot(self, db, row, user=None):
        reason = self._account_lock_reason(db, row, user)
        if reason in ("expired", "out_of_data"):
            return "🔴"
        if reason:
            return "🟡"
        if (row.get("status") or "").lower() == "suspended":
            return "🟡"
        _exp, left = _days_left(row.get("expires_at"))
        return "🟡" if left <= 3 else "🟢"

    def _monitor_status_label(self, db, row, user=None):
        reason = self._account_lock_reason(db, row, user)
        if reason == "expired":
            return "🔴 Expired"
        if reason == "out_of_data":
            return "🔴 Out of data"
        if reason or (row.get("status") or "").lower() == "suspended":
            return "⏸️ Off"
        return f"{self._monitor_dot(db, row, user)} Active"

    def _ssh_account_info(self, db, row):
        from . import ssh_accounts as ssh
        try:
            info = ssh.account_info(db, row["username"]) or {}
        except Exception:
            info = {}
        info = dict(info)
        for key in ("expires_at", "created_at", "quota_bytes", "used_bytes", "status", "device_limit"):
            info[key] = row.get(key)
        info["username"] = row["username"]
        try:
            pw = ssh.get_ssh_password(db, row["username"])
        except Exception:
            pw = None
        info["password"] = pw or info.get("password") or "—"
        info["linux_username"] = info.get("linux_username") or row["username"]
        return info

    def _monitor_refused(self, chat_id, message_id, user):
        name = esc((user.get("first_name") if user else "") or "there")
        self._show(chat_id, message_id,
                   f"<b>🔒 That account isn't yours, {name}</b>\n\n"
                   "You can only see and manage your own accounts 😊",
                   markup=inline([[_btn("📡 Monitor", "mon"), _btn("⬅️ Back", "mn")]]))

    def _show_monitor_home(self, db, chat_id, message_id, user):
        first = (user.get("first_name") if user else "") or "there"
        tz_name = self._user_tz_name(db, user)
        include_terminal = self._is_owner(user["tg_id"])
        accts = self._visible_accounts(db, user, include_terminal=include_terminal)
        active = sum(1 for a in accts if (a.get("status") or "").lower() == "active"
                     and not self._account_lock_reason(db, a, user))
        overview = {"active": active, "total": len(accts),
                    "accounts": [], "updated": datetime.now(_tz(tz_name)).strftime("%H:%M")}
        snap = self._online_snapshot(db)
        ssh_info = ((snap or {}).get("ssh") or {})
        xray_info = ((snap or {}).get("xray") or {})
        ssh_ok = bool(snap) and ssh_info.get("available") is not False
        xray_ok = bool(snap) and bool(xray_info.get("available"))
        online_parts = []
        if ssh_ok:
            online_ssh = 0
            for a in accts:
                if a.get("protocol") == "ssh":
                    c = self._ssh_connected(db, a, snap)
                    if c:
                        online_ssh += 1
            online_parts.append(f"SSH {online_ssh}")
        if xray_ok:
            emails = set(xray_info.get("emails") or [])
            online_xray = sum(1 for a in accts if a.get("protocol") in XRAY_PROTOCOLS
                              and f"{a['username']}@{a['protocol']}" in emails)
            online_parts.append(f"Xray {online_xray}")
        if online_parts:
            overview["online"] = " · ".join(online_parts)
        today_total = month_total = 0
        usage_ok = bool(accts)
        for a in accts:
            try:
                hist = self._usage_history(db, a, tz_name)
                today_total += int(hist.get("today") or 0)
                month_total += int(hist.get("month") or 0)
            except Exception:
                usage_ok = False
                break
        if usage_ok:
            overview["data_today"] = _fmt_bytes(today_total)
            overview["data_month"] = _fmt_bytes(month_total)
        for a in accts:
            protocol = a.get("protocol") or ""
            proto = PROTO_TITLE.get(protocol, str(protocol).upper())
            online = None
            if protocol == "ssh":
                if ssh_ok:
                    c = self._ssh_connected(db, a, snap)
                    if c is not None:
                        online = c > 0
            elif xray_ok:
                online = f"{a['username']}@{protocol}" in set(xray_info.get("emails") or [])
            if online is True:
                dot, state = "🟢", "online"
            elif online is False:
                dot, state = "🔴", "offline"
            else:
                dot = self._acct_status_dot(a)
                state = "off" if (a.get("status") or "").lower() == "suspended" else (
                    "expired" if dot == "🔴" else "active")
            overview["accounts"].append({"username": a["username"], "proto": proto,
                                         "dot": dot, "state": state})
        self._show(chat_id, message_id, monitor_home_text(first, overview),
                   markup=monitor_home_markup())

    def _show_monitor_list(self, db, chat_id, message_id, user, kind):
        include_terminal = self._is_owner(user["tg_id"])
        first = (user.get("first_name") if user else "") or "there"
        name = esc(first)
        accts = self._visible_accounts(db, user, include_terminal=include_terminal)
        if kind == "ssh":
            accts = [a for a in accts if a.get("protocol") == "ssh"]
        else:
            accts = [a for a in accts if a.get("protocol") in XRAY_PROTOCOLS]
        if not accts:
            self._show(chat_id, message_id, monitor_empty_text(kind, first),
                       markup=monitor_empty_markup(kind))
            return
        if kind == "ssh":
            lines = ["<b>🔐 SSH Accounts</b>", "",
                     f"Pick an account to manage it, {name} 😊", ""]
        else:
            lines = ["<b>🧬 Xray Accounts</b>", "",
                     f"Pick an account to manage it, {name} 😊", ""]
        btns = []
        for a in accts:
            dot = self._monitor_dot(db, a, user)
            proto = PROTO_TITLE.get(a["protocol"], str(a["protocol"]).upper())
            if kind == "ssh":
                lines.append(f"{dot} <code>{esc(a['username'])}</code>")
                btns.append(_btn(f"{dot} {a['username']}", f"mo:{a['id']}"))
            else:
                lines.append(f"{dot} <code>{esc(a['username'])}</code> · {esc(proto)}")
                btns.append(_btn(f"{dot} {a['username']} · {proto}", f"mo:{a['id']}"))
        btns += [_btn("⬅️ Back", "mon"), _btn("🏠 Main Menu", "m:main")]
        rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _show_locked_account(self, db, chat_id, message_id, user, row, reason, note=None):
        first = (user.get("first_name") if user else "") or "there"
        back = "mon:ssh" if row["protocol"] == "ssh" else "mon:xr"
        text = locked_account_text(reason, first)
        if note:
            text = f"{note}\n\n{text}"
        self._show(chat_id, message_id, text, markup=locked_account_markup(back))

    def _show_monitor_account(self, db, chat_id, message_id, user, row, note=None):
        reason = self._account_lock_reason(db, row, user)
        if reason:
            self._show_locked_account(db, chat_id, message_id, user, row, reason)
            return
        if row["protocol"] == "ssh":
            text = self._monitor_ssh_text(db, row, user, note=note)
            markup = self._monitor_ssh_markup(db, row, user)
        elif row["protocol"] in XRAY_PROTOCOLS:
            text = self._monitor_xray_text(db, row, user, note=note)
            markup = self._monitor_xray_markup(db, row, user)
        else:
            self._monitor_refused(chat_id, message_id, user)
            return
        self._show(chat_id, message_id, text, markup=markup)

    def _monitor_ssh_text(self, db, row, user, note=None):
        from .account_ux import ssh_receipt_fields, ssh_payloads
        first = (user.get("first_name") if user else "") or "there"
        name = esc(first)
        info = self._ssh_account_info(db, row)
        fields = {key: value for _i, key, value in
                  ssh_receipt_fields(info, quota_bytes=row.get("quota_bytes") or 0)}
        host = fields.get("Host") or "—"
        ip = fields.get("IP Address") or "—"
        ws_port = fields.get("SSH-WS") or "—"
        password = info.get("password") or "—"
        linux_user = info.get("linux_username") or row["username"]
        ssh_format = fields.get("SSH") or f"{host}:{ws_port}@{linux_user}:{password}"
        status_txt = self._monitor_status_label(db, row, user)
        tz_name = self._user_tz_name(db, user)
        lines = [f"<b>👤 {name}'s SSH Account · {status_txt}</b>", ""]
        if note:
            lines += [note, ""]
        lines += [
            "<b>🚪 LOGIN</b>",
            _kv(E["username"], "Username", row["username"]),
            _kv(E["password"], "Password", password),
            "",
            "<b>🖥️ SERVER</b>",
            _kv(E["ip"], "IP Address", ip),
            _kv(E["host"], "Host", host),
            _kv(E["port"], "SSH-WS", ws_port),
            "",
            "<b>🔐 SSH FORMAT</b>",
            _code_value(ssh_format),
            "",
        ]
        for idx, (_label, value) in enumerate(ssh_payloads(), start=1):
            lines += [f"<b>{E['payload']} PAYLOAD {idx}</b>", _code_value(value), ""]
        _exp, left = _days_left(row.get("expires_at"), tz_name)
        lines += [
            f"<b>{E['subscription']} SUBSCRIPTION</b>",
            _kv(E["created"], "Created", _fmt_date(row.get("created_at"), tz_name)),
            _kv(E["expires"], "Expires", f"{_fmt_date(row.get('expires_at'), tz_name)} ({_fmt_days(left)} left)"),
        ]
        lines += _data_lines(row.get("used_bytes") or 0, row.get("quota_bytes") or 0)
        limit = int(row.get("device_limit") or 0)
        connected = self._ssh_connected(db, row)
        if connected is not None:
            if limit > 0:
                dev_txt = f"{connected} connected of {limit} allowed"
            else:
                dev_txt = f"{connected} connected · Unlimited"
        else:
            dev_txt = f"{limit} allowed" if limit > 0 else "Unlimited"
        lines.append(_kv("📱", "Devices", dev_txt))
        lines.append(_kv(E["updated"], "Updated", datetime.now(_tz(tz_name)).strftime("%H:%M")))
        return "\n".join(lines)

    def _monitor_ssh_markup(self, db, row, user):
        aid = int(row["id"])
        is_off = (row.get("status") or "").lower() == "suspended"
        if is_off and not self._account_lock_reason(db, row, user):
            toggle = _btn("▶️ Turn On", f"mo:on:{aid}")
        else:
            toggle = _btn("⏸️ Turn Off", f"mo:off:{aid}")
        return inline([
            [_btn("🔑 Password", f"mo:pw:{aid}"), toggle],
            [_btn("📱 Devices", f"mo:dev:{aid}"), _btn("📄 Copy Details", f"mo:cp:{aid}")],
            [_btn("✂️ End Sessions", f"mo:dis:{aid}"), _btn("🔄 Refresh", f"mo:r:{aid}")],
            [_btn("⬅️ Back", "mon:ssh")],
        ])

    def _xray_live_endpoint(self, protocol):
        """Client endpoint read from the live stack + Xray configuration."""
        from . import state
        from . import xray_accounts as xa
        try:
            cfg = state.load() or {}
        except Exception:
            cfg = {}
        host = cfg.get("DOMAIN") or cfg.get("PUBLIC_IP") or "—"
        port = str(cfg.get("TLS_PORT") or "443")
        network = "ws"
        path = "/trojan-ws" if protocol == "trojan" else f"/{protocol}"
        try:
            xcfg = xa._load_config(xa.xray_config_path())
            inb = xa._find_inbound(xcfg, protocol) or {}
            stream = inb.get("streamSettings") or {}
            network = stream.get("network") or network
            path = ((stream.get("wsSettings") or {}).get("path")) or path
        except Exception:
            pass
        return {"host": host, "port": port, "network": network,
                "security": "tls", "sni": host, "path": path}

    def _xray_screen_info(self, db, protocol, username):
        from . import xray_accounts as xa
        try:
            info = xa.account_info(db, protocol, username) or {}
        except Exception:
            info = {}
        info = dict(info)
        endpoint = self._xray_live_endpoint(protocol)
        credential = info.get("credential") or ""
        try:
            xcfg = xa._load_config(xa.xray_config_path())
            inb = xa._find_inbound(xcfg, protocol) or {}
            email = f"{username}@{protocol}"
            for client in (inb.get("settings") or {}).get("clients") or []:
                if client.get("email") == email:
                    credential = (client.get("password") if protocol == "trojan"
                                  else client.get("id")) or credential
                    break
        except Exception:
            pass
        info["username"] = username
        info["credential"] = credential
        link = "—"
        if credential and endpoint.get("host") and endpoint["host"] != "—":
            try:
                link = xa.share_link(protocol, username, credential,
                                     host=endpoint["host"], port=endpoint["port"])
            except Exception:
                link = "—"
        info["link"] = link
        info["endpoint"] = endpoint
        return info

    def _monitor_xray_text(self, db, row, user, note=None):
        protocol = row["protocol"]
        first = (user.get("first_name") if user else "") or "there"
        name = esc(first)
        title = PROTO_TITLE.get(protocol, str(protocol).upper())
        emoji = PROTO_EMOJI.get(protocol, "🚀")
        info = self._xray_screen_info(db, protocol, row["username"])
        endpoint = info["endpoint"]
        network = endpoint.get("network") or "ws"
        network_label = {"ws": "WebSocket (ws)", "tcp": "TCP (tcp)", "grpc": "gRPC (grpc)",
                         "http": "HTTP (http)", "kcp": "mKCP (kcp)", "quic": "QUIC (quic)"}.get(network, network)
        security = (endpoint.get("security") or "tls").upper()
        status_txt = self._monitor_status_label(db, row, user)
        tz_name = self._user_tz_name(db, user)
        lines = [f"<b>{emoji} {name}'s {esc(title)} Account · {status_txt}</b>", ""]
        if note:
            lines += [note, ""]
        lines += ["<b>🚪 LOGIN</b>", _kv(E["username"], "Username", row["username"])]
        if protocol == "trojan":
            lines.append(_kv(E["password"], "Password", info.get("credential") or "—"))
        else:
            lines.append(_kv(E["user_id"], "ID", info.get("credential") or "—"))
        lines += [
            "",
            "<b>🖥️ SERVER</b>",
            _kv(E["host"], "Host", endpoint.get("host") or "—"),
            _kv(E["port"], "Port", endpoint.get("port") or "—"),
            _kv(E["network"], "Network", network_label),
            _kv(E["security"], "Security", security),
            _kv(E["sni"], "SNI", endpoint.get("sni") or "—"),
            _kv(E["path"], "Path", endpoint.get("path") or "—"),
            "",
            f"<b>{E['share_link']} {esc(title)} LINK</b>",
            _code_value(info.get("link") or "—"),
            "",
            f"<b>{E['subscription']} SUBSCRIPTION</b>",
        ]
        _exp, left = _days_left(row.get("expires_at"), tz_name)
        lines.append(_kv(E["expires"], "Expires", f"{_fmt_date(row.get('expires_at'), tz_name)} ({_fmt_days(left)} left)"))
        lines += _data_lines(row.get("used_bytes") or 0, row.get("quota_bytes") or 0)
        snap = self._online_snapshot(db)
        xray_online = (snap or {}).get("xray") or {}
        if xray_online.get("available"):
            email = f"{row['username']}@{protocol}"
            online = email in (xray_online.get("emails") or [])
            lines.append(_kv(E["status_check"], "Status", "Online now 🟢" if online else "Offline now 🔴"))
        return "\n".join(lines)

    def _monitor_xray_markup(self, db, row, user):
        aid = int(row["id"])
        protocol = row["protocol"]
        is_off = (row.get("status") or "").lower() == "suspended"
        if is_off and not self._account_lock_reason(db, row, user):
            toggle = _btn("▶️ Turn On", f"mo:on:{aid}")
        else:
            toggle = _btn("⏸️ Turn Off", f"mo:off:{aid}")
        reset_label = "♻️ Reset Password" if protocol == "trojan" else "♻️ Reset ID"
        return inline([
            [_btn(reset_label, f"mo:rst:{aid}"), toggle],
            [_btn("📄 Copy Link", f"mo:cp:{aid}"), _btn("📷 QR Code", f"mo:qr:{aid}")],
            [_btn("🔄 Refresh", f"mo:r:{aid}"), _btn("⬅️ Back", "mon:xr")],
        ])

    def _monitor_copy_text(self, db, row):
        """Plain details for Copy Details (SSH) or Copy Link (Xray)."""
        if row["protocol"] == "ssh":
            from .account_ux import ssh_receipt_fields, ssh_payloads
            info = self._ssh_account_info(db, row)
            fields = {key: value for _i, key, value in
                      ssh_receipt_fields(info, quota_bytes=row.get("quota_bytes") or 0)}
            lines = [
                f"SSH ACCOUNT · {row['username']}", "",
                f"Username: {row['username']}",
                f"Password: {info.get('password') or '—'}", "",
                f"Host: {fields.get('Host') or '—'}",
                f"IP Address: {fields.get('IP Address') or '—'}",
                f"SSH-WS: {fields.get('SSH-WS') or '—'}",
                f"SSH: {fields.get('SSH') or '—'}", "",
            ]
            for label, value in ssh_payloads():
                lines.append(f"{label}: {value}")
            return "\n".join(lines)
        info = self._xray_screen_info(db, row["protocol"], row["username"])
        return f"{PROTO_TITLE.get(row['protocol'], row['protocol']).upper()} LINK · {row['username']}\n\n{info.get('link') or '—'}"

    def _show_monitor_copy(self, db, chat_id, message_id, user, row):
        first = (user.get("first_name") if user else "") or "there"
        name = esc(first)
        plain = self._monitor_copy_text(db, row)
        if row["protocol"] == "ssh":
            head = (f"<b>📄 Copy Details</b>\n\nTap the box below to copy everything for "
                    f"<code>{esc(row['username'])}</code>, {name} ✨")
        else:
            head = (f"<b>🔗 {esc(PROTO_TITLE.get(row['protocol'], 'Account'))} Link</b>\n\nTap the box below to copy the full link for "
                    f"<code>{esc(row['username'])}</code>, {name} ✨")
        self._show(chat_id, message_id, f"{head}\n\n{receipt_message(plain)}",
                   markup=inline([[_btn("⬅️ Back", f"mo:{row['id']}"), _btn("🏠 Main Menu", "m:main")]]))

    def _qr_share_png(self, link):
        """Large QR PNG: scale 11, white border 6 modules (whole code in chat)."""
        from . import bot_qr
        png, _modules = bot_qr.make_share_png(link)
        return png

    def _show_qr_sent(self, chat_id, message_id, user, row, proto, kind="photo"):
        first = (user.get("first_name") if user else "") or "there"
        name = esc(first)
        aid = row["id"]
        if kind == "file":
            text = (f"<b>📎 Original QR PNG sent!</b>\n\nUse the file above if the photo is not "
                    f"clear on your device, {name} ✨ It is the same code for "
                    f"<code>{esc(row['username'])}</code> ({esc(proto)}).")
        else:
            text = (f"<b>📷 QR Code sent!</b>\n\nScan the image above, {name} ✨ "
                    f"It imports <code>{esc(row['username'])}</code> ({esc(proto)}) into your app.\n\n"
                    "Tap 📎 Original PNG for the full-size file.")
        if kind == "file":
            markup = inline([[_btn("⬅️ Back", f"mo:{aid}"), _btn("🏠 Main Menu", "m:main")]])
        else:
            markup = inline([[_btn("📎 Original PNG", f"mo:qrf:{aid}"), _btn("⬅️ Back", f"mo:{aid}")],
                             [_btn("🏠 Main Menu", "m:main")]])
        self._show(chat_id, message_id, text, markup=markup)

    def _send_account_qr(self, db, chat_id, message_id, user, row):
        first = (user.get("first_name") if user else "") or "there"
        name = esc(first)
        back = inline([[_btn("⬅️ Back", f"mo:{row['id']}"), _btn("🏠 Main Menu", "m:main")]])
        if row["protocol"] not in XRAY_PROTOCOLS:
            self._show_monitor_account(db, chat_id, message_id, user, row)
            return
        info = self._xray_screen_info(db, row["protocol"], row["username"])
        link = info.get("link") or "—"
        if not link or link == "—":
            self._show(chat_id, message_id,
                       f"💙 I couldn't build the link for the QR code, {name} 😢 Please try again in a moment 🤝",
                       markup=back)
            return
        try:
            png = self._qr_share_png(link)
        except Exception as exc:
            self._show(chat_id, message_id,
                       f"💙 I couldn't make the QR code, {name}: {esc(str(exc))} 😢 Please try again 🤝",
                       markup=back)
            return
        sender = getattr(self.api, "send_photo", None)
        if sender is None:
            self._show(chat_id, message_id,
                       f"💙 Sending photos isn't available right now, {name} 😢 Please tap 📄 Copy Link instead 🤝",
                       markup=back)
            return
        proto = PROTO_TITLE.get(row["protocol"], str(row["protocol"]).upper())
        caption = (f"📷 QR Code for {row['username']} ({proto}), {esc(first)} ✨ "
                   "Scan it in v2rayNG to import.")
        try:
            sender(chat_id, f"{row['username']}-{row['protocol']}-qr.png", png, caption=caption)
        except Exception as exc:
            self._show(chat_id, message_id,
                       f"💙 I couldn't send the QR code, {name}: {esc(str(exc))} 😢 Please try again 🤝",
                       markup=back)
            return
        self._show_qr_sent(chat_id, message_id, user, row, proto, kind="photo")

    def _send_account_qr_file(self, db, chat_id, message_id, user, row):
        """Second button: send the original QR PNG as a file (no compression)."""
        first = (user.get("first_name") if user else "") or "there"
        name = esc(first)
        back = inline([[_btn("⬅️ Back", f"mo:{row['id']}"), _btn("🏠 Main Menu", "m:main")]])
        if row["protocol"] not in XRAY_PROTOCOLS:
            self._show_monitor_account(db, chat_id, message_id, user, row)
            return
        info = self._xray_screen_info(db, row["protocol"], row["username"])
        link = info.get("link") or "—"
        if not link or link == "—":
            self._show(chat_id, message_id,
                       f"💙 I couldn't build the link for the QR file, {name} 😢 Please try again in a moment 🤝",
                       markup=back)
            return
        try:
            png = self._qr_share_png(link)
        except Exception as exc:
            self._show(chat_id, message_id,
                       f"💙 I couldn't make the QR code, {name}: {esc(str(exc))} 😢 Please try again 🤝",
                       markup=back)
            return
        sender = getattr(self.api, "send_document", None)
        if sender is None:
            self._show(chat_id, message_id,
                       f"💙 Sending files isn't available right now, {name} 😢 Please try again 🤝",
                       markup=back)
            return
        proto = PROTO_TITLE.get(row["protocol"], str(row["protocol"]).upper())
        caption = (f"📷 QR Code for {row['username']} ({proto}), {esc(first)} ✨ "
                   "Original PNG file.")
        try:
            sender(chat_id, f"{row['username']}-{row['protocol']}-qr.png", png, caption=caption)
        except Exception as exc:
            self._show(chat_id, message_id,
                       f"💙 I couldn't send the original QR file, {name}: {esc(str(exc))} 😢 Please try again 🤝",
                       markup=back)
            return
        self._show_qr_sent(chat_id, message_id, user, row, proto, kind="file")

    def _report_change(self, db, user, log_action, row, what, log_detail=None):
        """Log an account action and alert the owner (never with secrets)."""
        from . import bot_store as bs
        tg = int(user["tg_id"])
        bs.log_activity(db, f"tg:{tg}", log_action, f"{row['protocol']}/{row['username']}",
                        log_detail or what)
        proto = PROTO_TITLE.get(row["protocol"], str(row["protocol"]).upper())
        self._notify_admin(
            "<b>🔔 Account change</b>\n\n"
            f"👤 {esc(_user_label(user))} · <code>{tg}</code>\n"
            f"📂 <code>{esc(row['username'])}</code> ({esc(proto)})\n\n"
            f"{what}")

    def _apply_ssh_password_change(self, db, user, row, new_password):
        from . import account_limits as al
        al.change_ssh_password(db, row["username"], new_password)
        try:
            al.disconnect_ssh_sessions(db, row["username"])
        except Exception:
            pass
        self._report_change(
            db, user, "bot.ssh_password_change", row,
            "The user changed their SSH password 🔑 Connected devices were disconnected 📵 "
            "No password is shown in logs or alerts.")

    def _apply_device_change(self, db, user, row, new_limit):
        from . import account_limits as al
        old = int(row.get("device_limit") or 0)
        new = int(new_limit)
        al.edit_limits(db, "ssh", row["username"], device_limit=new)
        self._report_change(
            db, user, "bot.ssh_device_limit", row,
            f"SSH device limit changed: {_device_word(old)} → {_device_word(new)} 📱",
            log_detail=f"from={old} to={new}")

    def _apply_turn(self, db, user, row, turn_on):
        from . import account_limits as al
        name = esc((user.get("first_name") if user else "") or "there")
        protocol, username = row["protocol"], row["username"]
        if not turn_on:
            if protocol == "ssh":
                res = al.turn_off_ssh(db, username)
                ok = True
                killed = int(res.get("sessions_disconnected") or 0)
                note = (f"✅ Done, {name}! <code>{esc(username)}</code> is off now ⏸️ "
                        f"{killed} connected session(s) were disconnected 📵")
            else:
                res = al.set_xray_account_enabled(db, protocol, username, False)
                ok = bool(res.get("api_ok"))
                note = (f"✅ Done, {name}! <code>{esc(username)}</code> is off now ⏸️ "
                        "Tap ▶️ Turn On whenever you're ready 🔄" if ok else
                        f"⚠️ I saved the change, {name}, but Xray did not confirm it yet 😢 "
                        "Please try again in a moment 🤝")
            self._set_marker(db, "user_off", row["id"], user["tg_id"])
            self._clear_marker(db, "admin_off", row["id"])
            what = ("The user turned this account off themselves ⏸️ Connected devices were disconnected 📵"
                    if ok else "The user turned this account off; Xray did not confirm yet ⚠️")
            self._report_change(db, user, "bot.account_off" if ok else "bot.account_off_unconfirmed",
                                row, what, log_detail=f"on=False confirmed={ok}")
            return ok, note
        if protocol == "ssh":
            res = al.turn_on_ssh(db, username)
            ok = bool(res.get("on"))
            if ok:
                note = f"✅ Welcome back, {name}! <code>{esc(username)}</code> is on again ▶️"
            else:
                detail = res.get("detail") or "the account cannot be turned on right now"
                note = f"⚠️ I couldn't turn it on, {name}: {esc(str(detail))} 😢"
        else:
            res = al.set_xray_account_enabled(db, protocol, username, True)
            ok = bool(res.get("api_ok", True))
            note = (f"✅ Welcome back, {name}! <code>{esc(username)}</code> is on again ▶️" if ok else
                    f"⚠️ I saved the change, {name}, but Xray did not confirm it yet 😢 "
                    "Please try again in a moment 🤝")
        if ok:
            self._clear_marker(db, "user_off", row["id"])
            self._clear_marker(db, "admin_off", row["id"])
        what = ("The user turned their account back on ▶️" if ok
                else "The user tried to turn the account on, but it was not confirmed ⚠️")
        self._report_change(db, user, "bot.account_on" if ok else "bot.account_on_failed",
                            row, what, log_detail=f"on={ok}")
        return ok, note

    def _apply_disconnect(self, db, user, row):
        """Disconnect all SSH sessions; claim success only when confirmed."""
        from . import account_limits as al
        name = esc((user.get("first_name") if user else "") or "there")
        username = row["username"]
        res = al.disconnect_ssh_sessions(db, username)
        killed = int(res.get("disconnected") or 0)
        snap = self._online_snapshot(db)
        left = self._ssh_connected(db, row, snap) if snap is not None else None
        self._report_change(db, user, "bot.disconnect_all", row,
                            f"The user disconnected all devices 🔌 {killed} session(s) were closed.",
                            log_detail=f"killed={killed} left={left}")
        if left == 0:
            if killed:
                return True, (f"✅ All done, {name}! Every connected device on "
                              f"<code>{esc(username)}</code> is disconnected 📵")
            return True, (f"✅ All clear, {name}! There were no connected devices on "
                          f"<code>{esc(username)}</code> 😊")
        if left is None:
            return False, (f"⚠️ I sent the disconnect to {killed} session(s), {name}, but I couldn't "
                           "confirm it just now 🙏 Please check again in a moment.")
        return False, (f"⚠️ {left} device(s) are still connected to <code>{esc(username)}</code>, {name}. "
                       "Please try again in a moment 🙏")

    def _apply_xray_reset(self, db, user, row):
        res = _reset_xray_credential(db, row["protocol"], row["username"])
        word = "password" if row["protocol"] == "trojan" else "ID"
        self._report_change(
            db, user, "bot.xray_reset", row,
            f"The user reset their {PROTO_TITLE.get(row['protocol'], row['protocol'])} {word} ♻️ "
            f"No {word} or link is shown in logs or alerts.")
        return res

    def _show_devices_menu(self, db, chat_id, message_id, user, row, note=None):
        first = (user.get("first_name") if user else "") or "there"
        self._show(chat_id, message_id,
                   ssh_devices_text(first, row.get("device_limit") or 0, note=note),
                   markup=ssh_devices_markup(row["id"]))

    def _show_devices_confirm(self, chat_id, message_id, user, row, new_limit):
        first = (user.get("first_name") if user else "") or "there"
        self._show(chat_id, message_id,
                   ssh_devices_confirm_text(first, row.get("device_limit") or 0, new_limit),
                   markup=ssh_devices_confirm_markup(row["id"], new_limit))

    def _handle_monitor_password_text(self, db, chat_id, message_id, user, st, text):
        is_owner = self._is_owner(user["tg_id"])
        if not self._can_create(user, is_owner):
            self._save_state(db, chat_id, None)
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        first = (user.get("first_name") or "") or "there"
        name = esc(first)
        row = self._owned_account(db, user, st.get("account_id"), include_terminal=is_owner)
        if not row:
            self._save_state(db, chat_id, None)
            self._monitor_refused(chat_id, message_id, user)
            return
        if row.get("protocol") != "ssh":
            self._save_state(db, chat_id, None)
            self._show_monitor_account(db, chat_id, message_id, user, row)
            return
        clean, err = validate_field("ssh", "password", text)
        if err or not clean:
            self._show(chat_id, message_id,
                       "<b>💙 Oops — let's try that again</b>\n\n"
                       f"{esc(err or 'Please type a password of 3 to 12 characters, with no colon or newline.')} "
                       f"{name}, or tap 🎲 Auto and I'll make one for you 😊",
                       markup=ssh_new_password_markup(row["id"]))
            return
        try:
            self._apply_ssh_password_change(db, user, row, clean)
        except Exception as exc:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       f"💙 I couldn't change the password right now, {name}: {esc(str(exc))} 😢 "
                       "Your old password still works 🤝",
                       markup=inline([[_btn("⬅️ Back", f"mo:{row['id']}"), _btn("🏠 Main Menu", "m:main")]]))
            return
        self._save_state(db, chat_id, None)
        fresh = self._admin_account_row(db, row["id"]) or row
        self._show_monitor_account(db, chat_id, message_id, user, fresh,
                                   note=f"✅ Password changed, {name}! Here are your new details ✨")

    def _handle_monitor_devices_text(self, db, chat_id, message_id, user, st, text):
        is_owner = self._is_owner(user["tg_id"])
        if not self._can_create(user, is_owner):
            self._save_state(db, chat_id, None)
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        row = self._owned_account(db, user, st.get("account_id"), include_terminal=is_owner)
        if not row:
            self._save_state(db, chat_id, None)
            self._monitor_refused(chat_id, message_id, user)
            return
        if row.get("protocol") != "ssh":
            self._save_state(db, chat_id, None)
            self._show_monitor_account(db, chat_id, message_id, user, row)
            return
        first = (user.get("first_name") or "") or "there"
        name = esc(first)
        devices = _parse_devices_answer(text)
        if devices is None or devices > 1000:
            self._show(chat_id, message_id,
                       "<b>💙 Oops — let's try that again</b>\n\n"
                       f"{name}, please type a whole number of devices above 0 — for example: 4 🔢 "
                       "Or tap ❌ Keep Current to leave it as it is 😊",
                       markup=ssh_devices_other_markup(row["id"]))
            return
        self._save_state(db, chat_id, None)
        if int(devices) == int(row.get("device_limit") or 0):
            self._show_devices_menu(db, chat_id, message_id, user, row,
                                    note=f"You already allow {_device_word(devices)}, {name} 😊 Pick a different number.")
            return
        self._show_devices_confirm(chat_id, message_id, user, row, devices)

    def _handle_monitor_callback(self, db, chat_id, message_id, user, is_owner, data):
        from . import bot_store as bs
        if not (is_owner or (user.get("status") == "approved")):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        first = (user.get("first_name") or "").strip() or "there"
        name = esc(first)
        if data == "mon":
            self._show_monitor_home(db, chat_id, message_id, user)
            return
        if data in ("mon:ssh", "mon:xr"):
            self._show_monitor_list(db, chat_id, message_id, user,
                                    "ssh" if data == "mon:ssh" else "xray")
            return
        if not data.startswith("mo:"):
            self._show_monitor_home(db, chat_id, message_id, user)
            return
        rest = data[3:]
        if rest.isdigit():
            row = self._owned_account(db, user, rest, include_terminal=is_owner)
            if not row:
                self._monitor_refused(chat_id, message_id, user)
                return
            self._show_monitor_account(db, chat_id, message_id, user, row)
            return
        parts = rest.split(":")
        action = parts[0] if parts else ""
        raw_id = parts[1] if len(parts) > 1 else ""
        arg = parts[2] if len(parts) > 2 else None
        row = self._owned_account(db, user, raw_id, include_terminal=is_owner)
        if not row:
            self._monitor_refused(chat_id, message_id, user)
            return
        aid = int(row["id"])
        protocol = row["protocol"]
        username = row["username"]
        back_markup = inline([[_btn("⬅️ Back", f"mo:{aid}"), _btn("🏠 Main Menu", "m:main")]])
        if action == "qrf":
            self._send_account_qr_file(db, chat_id, message_id, user, row)
            return
        # Keep Current / Refresh / unknown: never changes anything.
        if action in ("pwk", "r"):
            self._show_monitor_account(db, chat_id, message_id, user,
                                       self._admin_account_row(db, aid) or row)
            return
        if action == "pw":
            if protocol != "ssh":
                self._show_monitor_account(db, chat_id, message_id, user, row)
                return
            self._show(chat_id, message_id, ssh_password_confirm_text(first),
                       markup=ssh_password_confirm_markup(aid))
            return
        if action == "pwy":
            if protocol != "ssh":
                self._show_monitor_account(db, chat_id, message_id, user, row)
                return
            self._save_state(db, chat_id, {"flow": "mon_password", "account_id": aid})
            self._show(chat_id, message_id, ssh_new_password_text(first),
                       markup=ssh_new_password_markup(aid))
            return
        if action == "pwa":
            if protocol != "ssh":
                self._show_monitor_account(db, chat_id, message_id, user, row)
                return
            self._save_state(db, chat_id, None)
            try:
                self._apply_ssh_password_change(db, user, row, _generate_ssh_password())
            except Exception as exc:
                self._show(chat_id, message_id,
                           f"💙 I couldn't change the password right now, {name}: {esc(str(exc))} 😢 "
                           "Your old password still works 🤝", markup=back_markup)
                return
            fresh = self._admin_account_row(db, aid) or row
            self._show_monitor_account(db, chat_id, message_id, user, fresh,
                                       note=f"✅ New password set, {name}! Here are your new details ✨")
            return
        if action == "dev":
            if protocol != "ssh":
                self._show_monitor_account(db, chat_id, message_id, user, row)
                return
            self._show_devices_menu(db, chat_id, message_id, user, row)
            return
        if action == "devs":
            if protocol != "ssh":
                self._show_monitor_account(db, chat_id, message_id, user, row)
                return
            try:
                new_limit = int(arg)
            except (TypeError, ValueError):
                self._show_devices_menu(db, chat_id, message_id, user, row)
                return
            if new_limit == int(row.get("device_limit") or 0):
                self._show_devices_menu(
                    db, chat_id, message_id, user, row,
                    note=f"You already allow {_device_word(new_limit)}, {name} 😊 Pick a different number.")
                return
            self._show_devices_confirm(chat_id, message_id, user, row, new_limit)
            return
        if action == "devo":
            if protocol != "ssh":
                self._show_monitor_account(db, chat_id, message_id, user, row)
                return
            self._save_state(db, chat_id, {"flow": "mon_devices", "account_id": aid})
            self._show(chat_id, message_id,
                       ssh_devices_other_text(first, row.get("device_limit") or 0),
                       markup=inline([[_btn("❌ Keep Current", f"mo:pwk:{aid}"),
                                      _btn("🏠 Main Menu", "m:main")]]))
            return
        if action == "devy":
            if protocol != "ssh":
                self._show_monitor_account(db, chat_id, message_id, user, row)
                return
            try:
                new_limit = int(arg)
            except (TypeError, ValueError):
                self._show_devices_menu(db, chat_id, message_id, user, row)
                return
            try:
                self._apply_device_change(db, user, row, new_limit)
            except Exception as exc:
                self._show(chat_id, message_id,
                           f"💙 I couldn't change the device limit, {name}: {esc(str(exc))} 😢 Please try again 🤝",
                           markup=back_markup)
                return
            fresh = self._admin_account_row(db, aid) or row
            self._show_monitor_account(
                db, chat_id, message_id, user, fresh,
                note=f"✅ Done, {name}! This account now allows {_device_word(new_limit)} 📱")
            return
        if action in ("off", "on"):
            if (row.get("status") or "").lower() == "suspended" and not self._account_lock_reason(db, row, user):
                self._show(chat_id, message_id, turn_on_confirm_text(username, first),
                           markup=turn_on_confirm_markup(aid))
                return
            if action == "off":
                if protocol == "ssh":
                    self._show(chat_id, message_id, ssh_turn_off_confirm_text(username, first),
                               markup=ssh_turn_off_confirm_markup(aid))
                else:
                    text = (f"<b>⚠️ Are you sure, {name}?</b>\n\n"
                            f"Turn off <code>{esc(username)}</code>? ⏸️\n"
                            "Your account, data and days stay safe ✅\n"
                            "You can turn it back on any time 🔄")
                    self._show(chat_id, message_id, text, markup=ssh_turn_off_confirm_markup(aid))
                return
            self._show_monitor_account(db, chat_id, message_id, user, row)
            return
        if action in ("offy", "ony"):
            turn_on = action == "ony"
            if turn_on and self._account_lock_reason(db, row, user):
                self._show_monitor_account(db, chat_id, message_id, user, row)
                return
            try:
                _ok, note = self._apply_turn(db, user, row, turn_on)
            except Exception as exc:
                self._show(chat_id, message_id,
                           f"💙 I couldn't change this account right now, {name}: {esc(str(exc))} 😢 Please try again 🤝",
                           markup=back_markup)
                return
            fresh = self._admin_account_row(db, aid) or row
            self._show_monitor_account(db, chat_id, message_id, user, fresh, note=note)
            return
        if action in ("dis", "disy"):
            if protocol != "ssh":
                self._show_monitor_account(db, chat_id, message_id, user, row)
                return
            if action == "dis":
                self._show(chat_id, message_id, disconnect_confirm_text(),
                           markup=disconnect_confirm_markup(aid))
                return
            try:
                _ok, note = self._apply_disconnect(db, user, row)
            except Exception as exc:
                self._show(chat_id, message_id,
                           f"💙 I couldn't disconnect the devices, {name}: {esc(str(exc))} 😢 Please try again 🤝",
                           markup=back_markup)
                return
            fresh = self._admin_account_row(db, aid) or row
            self._show_monitor_account(db, chat_id, message_id, user, fresh, note=note)
            return
        if action == "cp":
            self._show_monitor_copy(db, chat_id, message_id, user, row)
            return
        if action == "qr":
            self._send_account_qr(db, chat_id, message_id, user, row)
            return
        if action == "rst":
            if protocol not in XRAY_PROTOCOLS:
                self._show_monitor_account(db, chat_id, message_id, user, row)
                return
            self._show(chat_id, message_id, xray_reset_confirm_text(first, protocol),
                       markup=xray_reset_confirm_markup(aid))
            return
        if action == "rsty":
            if protocol not in XRAY_PROTOCOLS:
                self._show_monitor_account(db, chat_id, message_id, user, row)
                return
            try:
                self._apply_xray_reset(db, user, row)
            except Exception as exc:
                self._show(chat_id, message_id,
                           f"💙 I couldn't reset it right now, {name}: {esc(str(exc))} 😢 "
                           "Your current details still work 🤝", markup=back_markup)
                return
            fresh = self._admin_account_row(db, aid) or row
            word = "password" if protocol == "trojan" else "ID"
            self._show_monitor_account(
                db, chat_id, message_id, user, fresh,
                note=f"✅ New {word} and link are ready, {name}! The old ones stopped working 🚫 "
                     "Import the new link to reconnect ✨")
            return
        self._show_monitor_account(db, chat_id, message_id, user, row)

    # -- Can't Connect? checks ----------------------------------------------
    def _show_cant_connect_list(self, db, chat_id, message_id, user):
        first = (user.get("first_name") if user else "") or "there"
        name = esc(first)
        include_terminal = self._is_owner(user["tg_id"])
        accts = self._visible_accounts(db, user, include_terminal=include_terminal)
        if not accts:
            self._show(chat_id, message_id,
                       "<b>🩺 Can't Connect?</b>\n\n"
                       f"You don't have any accounts to check yet, {name} 🌱 "
                       "Tap 🆕 Create Account and let's make one 😊",
                       markup=inline([[_btn("🆕 Create Account", "db"), _btn("⬅️ Back", "mn")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
            return
        lines = [cant_connect_intro_text(first), ""]
        btns = []
        for a in accts:
            dot = self._monitor_dot(db, a, user)
            proto = PROTO_TITLE.get(a["protocol"], str(a["protocol"]).upper())
            lines.append(f"{dot} <code>{esc(a['username'])}</code> · {esc(proto)}")
            btns.append(_btn(f"{dot} {a['username']} · {proto}", f"hc:{a['id']}"))
        btns += [_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")]
        rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _connect_checks(self, db, row, user):
        """Real checks for one account; returns (lines, flags). No secrets."""
        lines = []
        flags = {}
        server_ok = self._server_online()
        flags["server"] = server_ok
        lines.append("✅ Server is online" if server_ok else "⚠️ Server is offline")
        reason = self._account_lock_reason(db, row, user)
        flags["reason"] = reason
        status = (row.get("status") or "active").lower()
        if reason == "expired":
            lines.append("⚠️ Account has expired")
            flags["active"] = False
        elif reason == "out_of_data":
            lines.append("⚠️ Account has run out of data")
            flags["active"] = False
        elif reason or status == "suspended":
            lines.append("⏸️ Account is turned off")
            flags["active"] = False
        else:
            lines.append("✅ Account is active")
            flags["active"] = True
        quota = int(row.get("quota_bytes") or 0)
        used = int(row.get("used_bytes") or 0)
        if quota > 0:
            left = max(0, quota - used)
            if left > 0:
                lines.append(f"✅ {_fmt_bytes(left)} data left")
                flags["data_ok"] = True
            else:
                lines.append("⚠️ No data left")
                flags["data_ok"] = False
        else:
            lines.append("✅ Unlimited data")
            flags["data_ok"] = True
        _exp, days_left = _days_left(row.get("expires_at"), self._user_tz_name(db, user))
        if flags["active"] and days_left <= 3:
            lines.append(f"⚠️ Expires in {_fmt_days(days_left)}")
            flags["expiring"] = True
        flags["device_limit_reached"] = False
        flags["devices_known"] = False
        if row["protocol"] == "ssh":
            limit = int(row.get("device_limit") or 0)
            connected = self._ssh_connected(db, row)
            if connected is not None:
                flags["devices_known"] = True
                flags["connected"] = connected
                if limit > 0 and connected >= limit:
                    lines.append(f"⚠️ Device limit reached ({connected} of {limit})")
                    flags["device_limit_reached"] = True
                elif limit > 0:
                    lines.append(f"✅ Devices: {connected} of {limit} used")
                else:
                    lines.append(f"✅ Devices: {connected} connected · Unlimited")
        return lines, flags

    def _connect_tip(self, flags):
        if flags.get("device_limit_reached"):
            return "💡 Disconnect a device, then try again 😊"
        if not flags.get("server"):
            return "💡 The server is having a moment — please try again soon 🙏"
        if flags.get("reason") == "expired":
            return "💡 Tap 🗓️ Renew and DEIZZEN will help you get back online 🔄"
        if flags.get("reason") == "out_of_data":
            return "💡 Tap ➕ Top Up to add more data ✨"
        if flags.get("reason") == "admin_off":
            return "💡 Contact DEIZZEN and we'll help you get back online 🤝"
        if not flags.get("active"):
            return "💡 Tap 🗓️ Renew or contact DEIZZEN 🤝"
        if flags.get("expiring"):
            return "💡 Your account expires soon — tap 🗓️ Renew to stay connected 🔄"
        return "💡 Re-import your details or try another network. If it still fails, report it to DEIZZEN 📨"

    def _show_connect_check(self, db, chat_id, message_id, user, row, note=None):
        first = (user.get("first_name") if user else "") or "there"
        name = esc(first)
        lines, flags = self._connect_checks(db, row, user)
        parts = [f"<b>🩺 Let's sort this out, {name} 🤝</b>"]
        if note:
            parts.append(note)
        parts.append("\n".join(lines))
        parts.append(self._connect_tip(flags))
        report = _btn("📨 Report to DEIZZEN", f"hc:rep:{row['id']}")
        if row["protocol"] == "ssh":
            rows = [[_btn("✂️ End Sessions", f"hc:dis:{row['id']}"), report],
                    [_btn("⬅️ Back", "hc")]]
        else:
            rows = [[report, _btn("⬅️ Back", "hc")]]
        self._show(chat_id, message_id, "\n\n".join(parts), markup=inline(rows))

    def _report_cant_connect(self, db, chat_id, message_id, user, row):
        from . import bot_store as bs
        tg = int(user["tg_id"])
        name = esc((user.get("first_name") or "") or "there")
        back = inline([[_btn("⬅️ Back", f"hc:{row['id']}"), _btn("🏠 Main Menu", "m:main")]])
        today = datetime.now(_tz(self._user_tz_name(db, user))).date().isoformat()
        key = f"hc_report:{row['id']}"
        if bs.get_setting(db, key, "") == today:
            self._show(chat_id, message_id,
                       "<b>📨 Already reported today</b>\n\n"
                       f"You already reported <code>{esc(row['username'])}</code> today, {name} 😊 "
                       "DEIZZEN has your report and will check it soon 🙏", markup=back)
            return
        lines, _flags = self._connect_checks(db, row, user)
        proto = PROTO_TITLE.get(row["protocol"], str(row["protocol"]).upper())
        user_tz = self._user_tz_name(db, user)
        now_local = (datetime.now(_tz(user_tz)).strftime("%d %b %Y, %H:%M")
                     + f" ({user_tz})")
        report = ("<b>🩺 Can't Connect report</b>\n\n"
                  f"👤 From: {esc(_user_label(user))} · <code>{tg}</code>\n"
                  f"📂 Account: <code>{esc(row['username'])}</code> ({esc(proto)})\n"
                  f"🕒 {esc(now_local)}\n\n" + "\n".join(lines))
        delivered = True
        try:
            self._send(int(self.admin_id), report,
                       markup=inline([[_btn("🛡️ Admin Panel", "ap")]]))
        except Exception:
            delivered = False
        if not delivered:
            self._show(chat_id, message_id,
                       f"💙 I couldn't send your report right now, {name} 😢 Please try again in a moment 🙏",
                       markup=back)
            return
        bs.set_setting(db, key, today)
        bs.log_activity(db, f"tg:{tg}", "bot.connect_report", f"{row['protocol']}/{row['username']}")
        self._show(chat_id, message_id,
                   "<b>✅ Report sent</b>\n\n"
                   f"Thank you, {name}! 🤝 DEIZZEN has your check results for "
                   f"<code>{esc(row['username'])}</code> and will help you soon ✨", markup=back)

    def _handle_cant_connect_callback(self, db, chat_id, message_id, user, is_owner, data):
        if not (is_owner or (user.get("status") == "approved")):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        parts = str(data).split(":")
        if len(parts) == 2 and parts[1].isdigit():
            row = self._owned_account(db, user, parts[1], include_terminal=is_owner)
            if not row:
                self._monitor_refused(chat_id, message_id, user)
                return
            self._show_connect_check(db, chat_id, message_id, user, row)
            return
        if len(parts) != 3:
            self._show_cant_connect_list(db, chat_id, message_id, user)
            return
        action, raw_id = parts[1], parts[2]
        row = self._owned_account(db, user, raw_id, include_terminal=is_owner)
        if not row:
            self._monitor_refused(chat_id, message_id, user)
            return
        first = (user.get("first_name") or "") or "there"
        if action == "dis":
            if row["protocol"] != "ssh":
                self._show_connect_check(db, chat_id, message_id, user, row)
                return
            self._show(chat_id, message_id, disconnect_confirm_text(),
                       markup=disconnect_confirm_markup(row["id"], yes_cb=f"hc:dsy:{row['id']}",
                                                        keep_cb=f"mo:pw:{row['id']}",
                                                        cancel_cb=f"hc:{row['id']}"))
            return
        if action == "dsy":
            if row["protocol"] != "ssh":
                self._show_connect_check(db, chat_id, message_id, user, row)
                return
            try:
                _ok, msg = self._apply_disconnect(db, user, row)
            except Exception as exc:
                msg = f"💙 I couldn't disconnect the devices right now: {esc(str(exc))} 😢 Please try again 🤝"
            fresh = self._admin_account_row(db, row["id"]) or row
            self._show_connect_check(db, chat_id, message_id, user, fresh, note=msg)
            return
        if action == "rep":
            self._report_cant_connect(db, chat_id, message_id, user, row)
            return
        self._show_connect_check(db, chat_id, message_id, user, row)

    # -- Usage history (recorded samples only) ------------------------------
    def _usage_bounds(self, tz_name=None):
        tz = _tz(tz_name or self._tz_name())
        now_local = datetime.now(tz)
        now_utc = datetime.now(timezone.utc)

        def to_utc(dt_local):
            return dt_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        week_start = midnight - timedelta(days=midnight.weekday())
        month_start = midnight.replace(day=1)
        return {"now": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "today": to_utc(midnight), "week": to_utc(week_start),
                "month": to_utc(month_start)}

    def _usage_history(self, db, row, tz_name=None):
        bounds = self._usage_bounds(tz_name)
        if row["protocol"] == "ssh":
            sql = ("SELECT ts, (uplink_bytes + downlink_bytes) AS total "
                   "FROM usage_samples WHERE account_id=?")
            params = (int(row["id"]),)
        else:
            email = f"{row['username']}@{row['protocol']}"
            sql = ("SELECT ts, total FROM ("
                   "SELECT ts, (uplink_bytes + downlink_bytes) AS total FROM usage_samples WHERE account_id=? "
                   "UNION ALL SELECT ts, (uplink_bytes + downlink_bytes) AS total FROM protocol_usage_samples WHERE email=?)")
            params = (int(row["id"]), email)
        totals = {}
        for key in ("today", "week", "month"):
            totals[key] = int(db.conn.execute(
                f"SELECT COALESCE(SUM(total),0) FROM ({sql}) WHERE ts >= ? AND ts <= ?",
                params + (bounds[key], bounds["now"])).fetchone()[0] or 0)
        first, count = db.conn.execute(
            f"SELECT MIN(ts), COUNT(*) FROM ({sql})", params).fetchone()
        return {"today": totals["today"], "week": totals["week"], "month": totals["month"],
                "began": first, "count": int(count or 0)}

    def _show_usage_list(self, db, chat_id, message_id, user):
        first = (user.get("first_name") if user else "") or "there"
        name = esc(first)
        include_terminal = self._is_owner(user["tg_id"])
        accts = self._visible_accounts(db, user, include_terminal=include_terminal)
        if not accts:
            self._show(chat_id, message_id,
                       "<b>🕘 Usage History</b>\n\n"
                       f"You don't have any accounts yet, {name} 🌱 "
                       "Tap 🆕 Create Account and let's make one 😊",
                       markup=inline([[_btn("🆕 Create Account", "db"), _btn("⬅️ Back", "mn")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
            return
        lines = [usage_history_intro_text(first), ""]
        btns = []
        for a in accts:
            proto = PROTO_TITLE.get(a["protocol"], str(a["protocol"]).upper())
            lines.append(f"🕘 <code>{esc(a['username'])}</code> · {esc(proto)}")
            btns.append(_btn(f"🕘 {a['username']} · {proto}", f"uh:{a['id']}"))
        btns += [_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")]
        rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _show_usage_account(self, db, chat_id, message_id, user, row):
        first = (user.get("first_name") if user else "") or "there"
        name = esc(first)
        proto = PROTO_TITLE.get(row["protocol"], str(row["protocol"]).upper())
        tz_name = self._user_tz_name(db, user)
        try:
            hist = self._usage_history(db, row, tz_name)
        except Exception as exc:
            self._show(chat_id, message_id,
                       f"💙 I couldn't read the recorded usage right now, {name}: {esc(str(exc))} 😢 Please try again 🤝",
                       markup=inline([[_btn("🔄 Refresh", f"uh:{row['id']}"), _btn("⬅️ Back", "uh")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
            return
        lines = [f"<b>🕘 Usage History · {esc(row['username'])}</b>", ""]
        if hist["count"] == 0:
            lines += [f"No usage has been recorded for <code>{esc(row['username'])}</code> yet 🌱", "",
                      "🕒 Recording began: <code>not yet</code> — it starts with the first recorded traffic sample 😊", "",
                      "Only samples the server has recorded are shown 😊"]
        else:
            began = _fmt_local_datetime(hist["began"], tz_name)
            lines += [f"Here is the recorded usage for <code>{esc(row['username'])}</code> ({esc(proto)}) 📊", "",
                      f"📅 Today: <code>{_fmt_bytes(hist['today'])}</code>",
                      f"📆 This week: <code>{_fmt_bytes(hist['week'])}</code>",
                      f"📈 This month: <code>{_fmt_bytes(hist['month'])}</code>",
                      f"🕒 Recording began: <code>{esc(began)}</code> ({esc(tz_name)})", "",
                      "Only samples the server has recorded are shown 😊"]
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([[_btn("🔄 Refresh", f"uh:{row['id']}"), _btn("⬅️ Back", "uh")],
                                  [_btn("🏠 Main Menu", "m:main")]]))

    def _handle_usage_callback(self, db, chat_id, message_id, user, is_owner, data):
        if not (is_owner or (user.get("status") == "approved")):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        raw = str(data).split(":", 1)[1] if ":" in str(data) else ""
        if not raw.isdigit():
            self._show_usage_list(db, chat_id, message_id, user)
            return
        row = self._owned_account(db, user, raw, include_terminal=is_owner)
        if not row:
            self._monitor_refused(chat_id, message_id, user)
            return
        self._show_usage_account(db, chat_id, message_id, user, row)

    # -- Alert settings -----------------------------------------------------
    def _show_alert_settings(self, db, chat_id, message_id, user):
        prefs = alerts_prefs(db, user["tg_id"])
        self._show(chat_id, message_id,
                   alert_settings_text(prefs, user.get("first_name")),
                   markup=alert_settings_markup(prefs))

    def _handle_alert_callback(self, db, chat_id, message_id, user, is_owner, data):
        from . import bot_store as bs
        if not (is_owner or (user.get("status") == "approved")):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        raw = str(data).split(":", 1)[1] if ":" in str(data) else ""
        key = {"exp": "expiry", "dat": "data", "ann": "ann"}.get(raw, raw)
        prefs = alerts_prefs(db, user["tg_id"])
        if key in prefs:
            prefs = alerts_set(db, user["tg_id"], key, not prefs[key])
            bs.log_activity(db, f"tg:{user['tg_id']}", "bot.alert_setting", key,
                            "on" if prefs[key] else "off")
        self._show_alert_settings(db, chat_id, message_id, user)

    # -- Admin: users / accounts / plans / server (Phase 4) ----------------
    def _admin_back_rows(self):
        return [[_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]

    # users ---------------------------------------------------------------
    def _show_admin_users(self, db, chat_id, message_id, page, search=""):
        from . import bot_store as bs
        users = bs.list_users(db, search=search)
        counts = bs.user_counts(db)
        lines = [
            f"<b>👥 Users: {counts['total']}</b>",
            f"🟢 Active {counts['active']}",
            f"⏸️ Suspended {counts['suspended']}",
            f"⛔ Blocked {counts['blocked']}",
            f"💤 Inactive {counts['inactive']}",
        ]
        if search:
            lines.append(f"🔎 Search: {esc(search)} ({len(users)} found)")
        lines.append("")
        pages = max(1, (len(users) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(0, page), pages - 1)
        chunk = users[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
        rows = []
        dot = {"approved": "🟢", "suspended": "⏸️", "blocked": "⛔", "pending": "⏳"}
        for u in chunk:
            label = _user_label(u)
            lines.append(f"{dot.get(u['status'], '💤')} {esc(label)}")
            rows.append([_btn(f"{dot.get(u['status'], '💤')} {label}", f"ud:{u['tg_id']}")])
        if not chunk:
            lines.append("No users found yet 😊 Try another search.")
        nav = []
        if page > 0:
            nav.append(_btn("◀️ Prev", f"us:{page - 1}"))
        if page < pages - 1:
            nav.append(_btn("▶️ Next", f"us:{page + 1}"))
        if nav:
            rows.append(nav)
        rows.append([_btn("🔎 Search", "us:s"), _btn("⬅️ Back", "ap")])
        rows.append([_btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _show_admin_user(self, db, chat_id, message_id, tg_id):
        from . import bot_store as bs
        u = bs.get_user(db, tg_id)
        if not u:
            self._show_admin_users(db, chat_id, message_id, 0)
            return
        plan = bs.get_plan(db, plan_id=u.get("plan_id")) if u.get("plan_id") else bs.default_plan(db)
        accts = bs.user_accounts(db, tg_id)
        status = (u.get("status") or "new").lower()
        dot = {"approved": "🟢 Active", "suspended": "⏸️ Suspended",
               "blocked": "⛔ Blocked", "pending": "⏳ Pending"}.get(status, "💤 Inactive")
        lines = [
            f"<b>👤 {esc(_user_label(u))} · {dot}</b>",
            f"🆔 <code>{u['tg_id']}</code>",
            f"🌱 Joined {esc(_fmt_date(u.get('joined_at')))} ({esc(self._tz_name())})",
            f"📦 {esc((plan or {}).get('name') or '—')}",
            f"📂 {len(accts)} accounts",
        ]
        if accts:
            lines.append("")
            for a in accts:
                lines.append(f"{self._acct_status_dot(a)} {esc(a['username'])} ({esc(a['protocol'].upper())})")
        rows = [
            [_btn("📜 Activity", f"ua:act:{tg_id}"), _btn("📂 Accounts", f"ua:acc:{tg_id}")],
            [_btn("⚙️ Change Limits", f"ua:lim:{tg_id}"),
             _btn("▶️ Unsuspend", f"ua:uns:{tg_id}") if status == "suspended"
             else _btn("⏸️ Suspend", f"ua:sus:{tg_id}")],
            [_btn("✅ Unblock", f"ua:unb:{tg_id}") if status == "blocked"
             else _btn("⛔ Block", f"ua:blk:{tg_id}")],
            [_btn("⬅️ Back", "us:0"), _btn("🏠 Main Menu", "m:main")],
        ]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _pause_user_accounts(self, db, tg_id):
        """Temporarily turn off a user's live accounts; remember which ones."""
        from . import bot_store as bs
        from . import account_limits as al
        paused = []
        for a in bs.user_accounts(db, tg_id):
            if (a.get("status") or "").lower() != "active":
                continue
            try:
                if a["protocol"] == "ssh":
                    al.turn_off_ssh(db, a["username"])
                else:
                    al.set_xray_account_enabled(db, a["protocol"], a["username"], False)
                paused.append(a["id"])
                bs.set_setting(db, f"admin_off:{a['id']}", "1")
                bs.set_setting(db, f"user_off:{a['id']}", "")
            except Exception as exc:
                print(f"telegram pause account error: {exc!r}", file=sys.stderr, flush=True)
        bs.set_setting(db, f"paused_accounts:{int(tg_id)}", json.dumps(paused))
        return paused

    def _resume_user_accounts(self, db, tg_id):
        """Turn back on only the accounts paused by suspend/block."""
        from . import bot_store as bs
        from . import account_limits as al
        raw = bs.get_setting(db, f"paused_accounts:{int(tg_id)}", "[]")
        try:
            ids = [int(x) for x in json.loads(raw or "[]")]
        except Exception:
            ids = []
        for aid in ids:
            row = db.conn.execute("SELECT * FROM accounts WHERE id=? AND status!='deleted'", (aid,)).fetchone()
            if not row:
                continue
            a = dict(row)
            try:
                if (a.get("status") or "").lower() == "suspended":
                    if a["protocol"] == "ssh":
                        al.turn_on_ssh(db, a["username"])
                    else:
                        al.set_xray_account_enabled(db, a["protocol"], a["username"], True)
            except Exception as exc:
                print(f"telegram resume account error: {exc!r}", file=sys.stderr, flush=True)
            bs.set_setting(db, f"admin_off:{aid}", "")
            bs.set_setting(db, f"user_off:{aid}", "")
        bs.set_setting(db, f"paused_accounts:{int(tg_id)}", "[]")

    # -- app accounts: Get App ID + Admin Panel > App Users --------------
    def _handle_get_app_id(self, db, chat_id, message_id, user, chat_type=""):
        from . import app_api as _app_api
        from . import bot_store as bs
        if str(chat_type) != "private":
            self._show(
                chat_id, message_id,
                "<b>🔒 Private chat only</b>\n\n"
                "Get App ID works only in a private chat with the bot. "
                "Open the bot chat and tap Get App ID there.",
                markup=inline([[_btn("🏠 Main Menu", "m:main")]]),
            )
            return
        tg_id = int(user["tg_id"])
        try:
            app_id = _app_api.create_import_id(db, tg_id)
        except Exception as exc:
            print(f"app id create error: {exc!r}", file=sys.stderr, flush=True)
            self._show(
                chat_id, message_id,
                "<b>❌ Could not make an App ID</b>\n\nTry again in a minute.",
                markup=inline([[_btn("🏠 Main Menu", "m:main")]]),
            )
            return
        bs.log_activity(db, f"tg:{tg_id}", "app.app_id", str(tg_id))
        text = (
            "<b>🆔 Your App ID</b>\n\n"
            f"<code>{esc(app_id)}</code>\n\n"
            "Tap <b>📋 Copy App ID</b>, then paste it in the Deizzen Stack app.\n"
            "It works one time and expires in 10 minutes.\n\n"
            "⚠️ <b>Never share this App ID.</b> Anyone who has it can open your account. "
            "A new App ID cancels the old one."
        )
        self._show(
            chat_id, message_id, text,
            markup=inline([
                [_btn("📋 Copy App ID", copy_text=app_id)],
                [_btn("🏠 Main Menu", "m:main")],
            ]),
        )

    def _handle_admin_app_users(self, db, chat_id, message_id, admin, data):
        from . import app_api as _app_api
        from . import bot_store as bs
        if data.startswith("apu:"):
            try:
                page = max(0, int(data.split(":", 1)[1]))
            except ValueError:
                page = 0
            self._show_admin_app_users(db, chat_id, message_id, page)
            return
        if data.startswith("apv:a:"):
            try:
                account_id = int(data.split(":", 2)[2])
            except (ValueError, IndexError):
                self._show_admin_app_users(db, chat_id, message_id, 0)
                return
            acct = _app_api.get_app_account(db, account_id)
            if acct:
                _app_api.approve_app_account(db, account_id)
                bs.log_activity(db, f"tg:{admin['tg_id']}", "app.approve",
                                acct.get("username") or str(account_id))
                if acct.get("tg_id"):
                    note = "✅ Your Deizzen Stack app account is approved. You can create accounts now."
                    bs.notify(db, acct["tg_id"], "app_approved", note)
                    try:
                        self._send(acct["tg_id"], note)
                    except Exception:
                        pass
            self._show_admin_app_account(db, chat_id, message_id, account_id)
            return
        if data.startswith("apv:r:"):
            try:
                account_id = int(data.split(":", 2)[2])
            except (ValueError, IndexError):
                self._show_admin_app_users(db, chat_id, message_id, 0)
                return
            acct = _app_api.get_app_account(db, account_id)
            if not acct:
                self._show_admin_app_users(db, chat_id, message_id, 0)
                return
            self._save_state(db, chat_id, {"flow": "app_reset_pw", "account_id": account_id})
            self._show(
                chat_id, message_id,
                f"<b>🔑 Reset app password</b>\n\nUser: <b>@{esc(acct['username'])}</b>\n\n"
                "Send the new password as a text message.\n"
                "Use at least 8 characters, with letters and numbers.",
                markup=inline([[_btn("⬅️ Cancel", f"apv:{account_id}")]]),
            )
            return
        if data.startswith("apv:"):
            try:
                account_id = int(data.split(":", 1)[1])
            except ValueError:
                self._show_admin_app_users(db, chat_id, message_id, 0)
                return
            self._show_admin_app_account(db, chat_id, message_id, account_id)
            return
        self._show_admin_app_users(db, chat_id, message_id, 0)

    def _show_admin_app_users(self, db, chat_id, message_id, page=0):
        from . import app_api as _app_api
        pending_n = _app_api.count_app_accounts(db, pending_only=True)
        total = _app_api.count_app_accounts(db)
        page_size = 8
        pages = max(1, (total + page_size - 1) // page_size)
        page = min(max(0, page), pages - 1)
        accounts = _app_api.list_app_accounts(db, page_size, page * page_size)
        lines = ["<b>📱 App users</b>", "",
                 f"Total: {total} · Waiting for approval: {pending_n}", ""]
        rows = []
        if not accounts:
            lines.append("No app accounts yet.")
        for a in accounts:
            mark = "✅" if a.get("approved") else "⏳"
            link = f"TG {a['tg_id']}" if a.get("tg_id") else "not linked"
            label = a.get("name") or a.get("username")
            lines.append(f"{mark} @{a['username']} · {esc(label)} · {link}")
            rows.append([_btn(f"{mark} @{a['username']}", f"apv:{a['id']}")])
        if pages > 1:
            nav = []
            if page > 0:
                nav.append(_btn("⬅️ Prev", f"apu:{page - 1}"))
            if page < pages - 1:
                nav.append(_btn("Next ➡️", f"apu:{page + 1}"))
            if nav:
                rows.append(nav)
        rows.append([_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _show_admin_app_account(self, db, chat_id, message_id, account_id):
        from . import app_api as _app_api
        acct = _app_api.get_app_account(db, account_id)
        if not acct:
            self._show_admin_app_users(db, chat_id, message_id, 0)
            return
        tg_text = f"linked (ID {acct['tg_id']})" if acct.get("tg_id") else "not linked"
        lines = [
            "<b>📱 App user</b>", "",
            f"Username: <b>@{esc(acct['username'])}</b>",
            f"Name: {esc(acct.get('name') or '—')}",
            f"Telegram: {tg_text}",
            f"Status: {'✅ Approved' if acct.get('approved') else '⏳ Waiting for approval'}",
            f"Created: {esc(str(acct.get('created_at') or '')[:16])}",
        ]
        rows = []
        if not acct.get("approved"):
            rows.append([_btn("✅ Approve", f"apv:a:{account_id}")])
        rows.append([_btn("🔑 Reset password", f"apv:r:{account_id}")])
        rows.append([_btn("⬅️ Back", "apu:0"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _handle_app_reset_pw_text(self, db, chat_id, message_id, user, st, text):
        from . import app_api as _app_api
        from . import bot_store as bs
        try:
            account_id = int(st.get("account_id"))
        except (TypeError, ValueError):
            account_id = 0
        acct = _app_api.get_app_account(db, account_id) if account_id else None
        if not acct:
            self._save_state(db, chat_id, None)
            self._show_admin_panel(db, chat_id, message_id)
            return
        new_pw = (text or "").strip()
        if _app_api.password_problem(new_pw):
            self._show(
                chat_id, message_id,
                "<b>⚠️ Weak password</b>\n\nUse at least 8 characters, with letters and numbers. "
                "Send the new password again.",
                markup=inline([[_btn("⬅️ Cancel", f"apv:{account_id}")]]),
            )
            return
        _app_api.set_app_account_password(db, account_id, new_pw)
        bs.log_activity(db, f"tg:{user['tg_id']}", "app.reset_password",
                        acct.get("username") or str(account_id))
        self._save_state(db, chat_id, None)
        self._show(
            chat_id, message_id,
            f"<b>✅ Password reset</b>\n\nUser: <b>@{esc(acct['username'])}</b>\n"
            "Send the new password to the user yourself. All app sessions for this user were signed out.",
            markup=inline([[_btn("⬅️ Back", f"apv:{account_id}"), _btn("🏠 Main Menu", "m:main")]]),
        )

    def _handle_admin_users(self, db, chat_id, message_id, admin, data):
        from . import bot_store as bs
        if data == "us:s":
            self._save_state(db, chat_id, {"flow": "admin_search", "kind": "users"})
            self._show(chat_id, message_id,
                       "🔎 Type a name, username or Telegram ID to search users ✍️",
                       markup=inline([[_btn("⬅️ Back", "us:0"), _btn("🏠 Main Menu", "m:main")]]))
            return
        if data.startswith("us:"):
            try:
                page = int(data.split(":", 1)[1])
            except ValueError:
                page = 0
            self._show_admin_users(db, chat_id, message_id, page)
            return
        if data.startswith("ud:"):
            try:
                tg = int(data.split(":", 1)[1])
            except ValueError:
                return
            self._show_admin_user(db, chat_id, message_id, tg)
            return
        if data.startswith("ua:"):
            parts = data.split(":")
            if len(parts) != 3:
                return
            action, raw_tg = parts[1], parts[2]
            try:
                tg = int(raw_tg)
            except ValueError:
                return
            if tg == int(self.admin_id):
                self._show(chat_id, message_id, "🔒 That's you, DEIZZEN — no changes needed here.",
                           markup=inline([[_btn("⬅️ Back", f"ud:{tg}")]]))
                return
            target = bs.get_user(db, tg)
            if not target:
                self._show_admin_users(db, chat_id, message_id, 0)
                return
            if action == "act":
                rows = db.conn.execute(
                    "SELECT ts, action, target, detail FROM operations WHERE actor=? ORDER BY id DESC LIMIT 15",
                    (f"tg:{tg}",)).fetchall()
                if not rows:
                    text = "<b>📜 Activity</b>\n\nNothing recorded yet 😊"
                else:
                    lines = ["<b>📜 Recent activity</b>", ""]
                    for r in rows:
                        lines.append(f"• {esc(str(r['ts'])[:16])} — {esc(r['action'])} {esc(r['target'] or '')}")
                    text = "\n".join(lines)
                self._show(chat_id, message_id, text,
                           markup=inline([[_btn("⬅️ Back", f"ud:{tg}")]]))
                return
            if action == "acc":
                accts = bs.user_accounts(db, tg)
                buttons = []
                if not accts:
                    text = "<b>📂 Accounts</b>\n\nThis user has no accounts yet."
                else:
                    lines = ["<b>📂 Accounts</b>", ""]
                    tz_name = self._tz_name()
                    for a in accts:
                        _exp, left = _days_left(a.get("expires_at"), tz_name)
                        proto = PROTO_TITLE.get(a["protocol"], a["protocol"].upper())
                        lines.append(f"{self._acct_status_dot(a)} {esc(a['username'])} · {esc(proto)}")
                        lines.append(f"📊 {esc(_fmt_bytes(a.get('used_bytes') or 0))} used · "
                                     f"⏳ {esc(_fmt_days(left))} left · {self._monitor_status_label(db, a, target)}")
                        buttons.append(_btn(f"📂 {a['username']} · {proto}", f"ad:{a['id']}"))
                        buttons.append(_btn("🗑️ Delete", f"ad:del:{a['id']}"))
                    text = "\n".join(lines)
                buttons += [_btn("➕ Add Account", f"aa:addt:{tg}"),
                            _btn("⬅️ Back", f"ud:{tg}"),
                            _btn("🏠 Main Menu", "m:main")]
                self._show(chat_id, message_id, text, markup=inline(_rows_of(buttons)))
                return
            if action == "lim":
                plans = bs.list_plans(db)
                rows = [[_btn(f"📦 {p['name']}", f"aj:{tg}:{p['id']}")] for p in plans]
                rows.append([_btn("⬅️ Back", f"ud:{tg}")])
                self._show(chat_id, message_id,
                           "<b>⚙️ Change plan for this user:</b>\n\nPick the new plan — it applies to new accounts right away.",
                           markup=inline(rows))
                return
            new_status = {"sus": "suspended", "uns": "approved", "blk": "blocked", "unb": "approved"}.get(action)
            if new_status:
                if action in ("sus", "blk"):
                    self._pause_user_accounts(db, tg)
                elif action in ("uns", "unb"):
                    self._resume_user_accounts(db, tg)
                bs.set_user_status(db, tg, new_status)
                bs.notify(db, tg, f"access_{new_status}",
                          "⏸️ Your access was suspended by DEIZZEN. Message DEIZZEN if you have any questions 🤝" if new_status == "suspended" else
                          "⛔ Your access was blocked by DEIZZEN. Message DEIZZEN if you think this is a mistake 🤝" if new_status == "blocked" else
                          "✅ Your access is active again! Welcome back 🎉")
                bs.log_activity(db, f"tg:{admin['tg_id']}", f"bot.user_{action}", str(tg))
                try:
                    self._send(tg, "⏸️ Your access was suspended by DEIZZEN. Message DEIZZEN if you have any questions 🤝" if new_status == "suspended" else
                               "⛔ Your access was blocked by DEIZZEN. Message DEIZZEN if you think this is a mistake 🤝" if new_status == "blocked" else
                               "✅ Your access is active again! Welcome back 🎉",
                               markup=inline([[_btn("💬 Contact Owner", url=OWNER_LINK)]]))
                except Exception:
                    pass
                self._show_admin_user(db, chat_id, message_id, tg)
                return

    # accounts --------------------------------------------------------------
    ACCOUNT_FILTERS = (("all", "📂 All"), ("active", "🟢 Active"), ("expiring", "🟡 Expiring"),
                       ("expired", "🔴 Expired"), ("off", "⏸️ Off"), ("terminal", "👑 Terminal"),
                       ("ssh", "🔐 SSH"), ("trojan", "🔷 Trojan"), ("vless", "🚀 VLESS"),
                       ("vmess", "💎 VMess"))

    def _all_admin_accounts(self, db, search=""):
        accts = [dict(r) for r in db.conn.execute(
            "SELECT a.*, o.tg_id AS owner_tg, u.first_name AS owner_first, "
            "u.username AS owner_username, u.status AS owner_status "
            "FROM accounts a LEFT JOIN bot_ownership o ON o.account_id=a.id "
            "LEFT JOIN bot_users u ON u.tg_id=o.tg_id "
            "WHERE a.status!='deleted' ORDER BY a.id DESC")]
        if search:
            needle = search.lower()
            def _match(a):
                owner_bits = " ".join(str(x or "") for x in (
                    a.get("owner_first"), a.get("owner_username"), a.get("owner_tg"),
                    "terminal" if a.get("owner_tg") is None else ""))
                return (needle in (a["username"] or "").lower()
                        or needle in (a["protocol"] or "").lower()
                        or needle in owner_bits.lower())
            accts = [a for a in accts if _match(a)]
        return accts

    def _filter_account(self, a):
        status = (a.get("status") or "active").lower()
        _exp, left = _days_left(a.get("expires_at"))
        dot = self._acct_status_dot(a)
        return status, left, dot

    def _filter_admin_accounts(self, accts, flt):
        if flt == "all":
            return accts
        if flt == "terminal":
            return [a for a in accts if a.get("owner_tg") is None]
        if flt in ("active", "expiring", "expired", "off"):
            out = []
            for a in accts:
                status, left, dot = self._filter_account(a)
                if flt == "active" and status == "active" and dot != "🔴":
                    out.append(a)
                elif flt == "expiring" and status == "active" and dot == "🟡":
                    out.append(a)
                elif flt == "expired" and (status == "expired" or dot == "🔴"):
                    out.append(a)
                elif flt == "off" and status == "suspended":
                    out.append(a)
            return out
        return [a for a in accts if a.get("protocol") == flt]

    def _admin_owner_text(self, a):
        if a.get("owner_tg") is None:
            return "DEIZZEN (terminal)"
        if a.get("owner_username"):
            return f"@{a['owner_username']} · {a['owner_tg']}"
        if a.get("owner_first"):
            return f"{a['owner_first']} · {a['owner_tg']}"
        return str(a["owner_tg"])

    def _admin_online_state(self, db, row, snap=None):
        """(online_bool_or_None, label) using the same snapshot as Monitor."""
        if snap is None:
            snap = self._online_snapshot(db)
        if row.get("protocol") == "ssh":
            if not snap or ((snap.get("ssh") or {}).get("available") is False):
                return None, "🔴 offline"
            count = self._ssh_connected(db, row, snap)
            if count is None:
                return None, "🔴 offline"
            return (count > 0), ("🟢 online" if count > 0 else "🔴 offline")
        xray_info = ((snap or {}).get("xray") or {})
        if not snap or not xray_info.get("available"):
            return None, "🔴 offline"
        email = f"{row['username']}@{row['protocol']}"
        online = email in set(xray_info.get("emails") or [])
        return online, ("🟢 online" if online else "🔴 offline")

    def _show_admin_accounts(self, db, chat_id, message_id, page, search="", flt="all"):
        all_accts = self._all_admin_accounts(db, search=search)
        counts = {}
        flags = {"active": 0, "expiring": 0, "expired": 0, "off": 0}
        for a in all_accts:
            counts[a["protocol"]] = counts.get(a["protocol"], 0) + 1
            status, left, dot = self._filter_account(a)
            if status == "suspended":
                flags["off"] += 1
            elif status == "expired" or dot == "🔴":
                flags["expired"] += 1
            elif dot == "🟡":
                flags["expiring"] += 1
            else:
                flags["active"] += 1
        accts = self._filter_admin_accounts(all_accts, flt)
        flt_label = dict(self.ACCOUNT_FILTERS).get(flt, "📂 All")
        lines = [
            f"<b>📂 Accounts: {len(all_accts)}</b>",
            f"🔐 SSH {counts.get('ssh', 0)}",
            f"🔷 Trojan {counts.get('trojan', 0)}",
            f"🚀 VLESS {counts.get('vless', 0)}",
            f"💎 VMess {counts.get('vmess', 0)}",
            f"🟢 Active {flags['active']}",
            f"🟡 Expiring {flags['expiring']}",
            f"🔴 Expired {flags['expired']}",
            f"⏸️ Off {flags['off']}",
            f"Filter: {flt_label} ({len(accts)})",
        ]
        if search:
            lines.append(f"🔎 Search: {esc(search)} ({len(accts)} found)")
        lines.append("")
        pages = max(1, (len(accts) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(0, page), pages - 1)
        chunk = accts[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
        snap = self._online_snapshot(db)
        tz_name = self._tz_name()
        buttons = []
        for a in chunk:
            dot = self._acct_status_dot(a)
            proto = PROTO_TITLE.get(a["protocol"], str(a["protocol"]).upper())
            _exp, left = _days_left(a.get("expires_at"), tz_name)
            status = (a.get("status") or "active").lower()
            status_txt = {"active": "Active", "suspended": "Off",
                          "expired": "Expired"}.get(status, status.title())
            if status == "active" and dot == "🔴":
                status_txt = "Expired"
            _online, online_txt = self._admin_online_state(db, a, snap)
            used = _fmt_bytes(a.get("used_bytes") or 0)
            quota = int(a.get("quota_bytes") or 0)
            data_txt = f"{used} used of {_fmt_bytes(quota)}" if quota else f"{used} used · Unlimited ♾️"
            lines.append(f"{dot} {esc(a['username'])} · {esc(proto)}")
            lines.append(f"👤 Owner: {esc(self._admin_owner_text(a))}")
            lines.append(f"🏷️ Type: {esc(proto)} · Status: {esc(status_txt)}")
            lines.append(f"Online: {online_txt}")
            lines.append(f"📊 Data: {esc(data_txt)}")
            lines.append(f"⏳ Expires: {esc(_fmt_date(a.get('expires_at'), tz_name))} "
                         f"({esc(_fmt_days(left))} left)")
            lines.append("")
            buttons.append(_btn(f"{dot} {a['username']} · {a['protocol'].upper()}", f"ad:{a['id']}"))
        if not chunk:
            lines.append("No accounts found 😊 Try another filter.")
        filters = self.ACCOUNT_FILTERS
        buttons += [_btn(label, f"af:{key}:0") for key, label in filters]
        if page > 0:
            buttons.append(_btn("◀️ Prev", f"af:{flt}:{page - 1}"))
        if page < pages - 1:
            buttons.append(_btn("▶️ Next", f"af:{flt}:{page + 1}"))
        buttons += [_btn("🔎 Search", "aa:s"), _btn("➕ Add Account", "aa:add"),
                    _btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]
        self._show(chat_id, message_id, "\n".join(lines).rstrip(), markup=inline(_rows_of(buttons)))

    def _admin_account_row(self, db, account_id):
        try:
            account_id = int(account_id)
        except (TypeError, ValueError):
            return None
        row = db.conn.execute(
            "SELECT * FROM accounts WHERE id=? AND status!='deleted'", (account_id,)).fetchone()
        return dict(row) if row else None

    def _show_admin_account(self, db, chat_id, message_id, account_id, note=None):
        from . import bot_store as bs
        row = self._admin_account_row(db, account_id)
        if not row:
            self._show_admin_accounts(db, chat_id, message_id, 0)
            return
        owner = bs.owner_of(db, row["id"])
        _e, left = _days_left(row.get("expires_at"))
        dot = self._acct_status_dot(row)
        status = (row.get("status") or "active").lower()
        status_txt = {"active": "🟢 Active", "suspended": "⏸️ Off",
                      "expired": "🔴 Expired"}.get(status, esc(status))
        if status == "active" and dot == "🔴":
            status_txt = "🔴 Expired"
        if owner is None:
            owner_txt = "DEIZZEN (terminal)"
        else:
            ou = bs.get_user(db, owner) or {}
            owner_txt = _user_label(ou) if ou else str(owner)
            owner_txt = f"{owner_txt} · {owner}"
        _online, online_txt = self._admin_online_state(db, row)
        lines = [
            f"<b>{dot} {esc(row['username'])} · {esc(PROTO_TITLE.get(row['protocol'], row['protocol'].upper()))}</b>",
        ]
        if note:
            lines += [note, ""]
        lines += [
            f"Status: {status_txt}",
            f"Online: {online_txt}",
            f"👤 Owner: {esc(owner_txt)}",
            f"📊 Data: {_fmt_bytes(row.get('used_bytes') or 0)} used" + (f" of {_fmt_bytes(row.get('quota_bytes') or 0)}" if row.get("quota_bytes") else " (unlimited)"),
            f"⏳ Expires: {esc(_fmt_date(row.get('expires_at')))} ({_fmt_days(left)} left)",
        ]
        if row["protocol"] == "ssh":
            lines.append(f"📱 Devices: {row.get('device_limit') or 'Unlimited'}")
            kbps = int(row.get("rate_limit_kbps") or 0)
            speed_txt = f"{kbps / 1024:g} Mbps per device" if kbps else "Unlimited"
            lines.append(f"⚡ Speed: {esc(speed_txt)}")
        is_off = status == "suspended"
        toggle = _btn("▶️ Turn On", f"ad:on:{row['id']}") if is_off else _btn("⏸️ Turn Off", f"ad:off:{row['id']}")
        rows = [
            [_btn("📋 Details", f"ad:det:{row['id']}"), _btn("🔄 Renew +30d", f"ad:ren:{row['id']}")],
            [_btn("➕ +7 days", f"ad:add:{row['id']}"), _btn("➖ -7 days", f"ad:dec:{row['id']}")],
            [toggle, _btn("🔑 Password", f"ad:pw:{row['id']}")] if row["protocol"] == "ssh"
            else [toggle, _btn("🗑️ Delete", f"ad:del:{row['id']}")],
        ]
        if row["protocol"] == "ssh":
            rows.append([_btn("⚡ Speed", f"ad:spd:{row['id']}"),
                         _btn("🗑️ Delete", f"ad:del:{row['id']}")])
        rows.append([_btn("⬅️ Back", "aa:0"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _handle_admin_accounts(self, db, chat_id, message_id, admin, data):
        from . import bot_store as bs
        if data.startswith("aa:add"):
            self._handle_admin_add_callback(db, chat_id, message_id, admin, data)
            return
        if data.startswith("af:"):
            parts = data.split(":")
            flt = parts[1] if len(parts) > 1 else "all"
            if flt not in dict(self.ACCOUNT_FILTERS):
                flt = "all"
            try:
                page = int(parts[2]) if len(parts) > 2 else 0
            except ValueError:
                page = 0
            self._show_admin_accounts(db, chat_id, message_id, page, flt=flt)
            return
        if data == "aa:s":
            self._save_state(db, chat_id, {"flow": "admin_search", "kind": "accounts"})
            self._show(chat_id, message_id,
                       "🔎 Type part of a username or a protocol (ssh, vless, vmess, trojan) ✍️",
                       markup=inline([[_btn("⬅️ Back", "aa:0"), _btn("🏠 Main Menu", "m:main")]]))
            return
        if data.startswith("aa:"):
            try:
                page = int(data.split(":", 1)[1])
            except ValueError:
                page = 0
            self._show_admin_accounts(db, chat_id, message_id, page)
            return
        # ad:<id> detail | ad:<action>:<id>
        parts = data.split(":")
        if len(parts) == 2:
            self._show_admin_account(db, chat_id, message_id, parts[1])
            return
        if len(parts) != 3:
            return
        action, raw_id = parts[1], parts[2]
        row = self._admin_account_row(db, raw_id)
        if not row:
            self._show_admin_accounts(db, chat_id, message_id, 0)
            return
        protocol, username = row["protocol"], row["username"]
        if action == "spd":
            if protocol != "ssh":
                self._show_admin_account(db, chat_id, message_id, row["id"])
                return
            self._save_state(db, chat_id, {"flow": "admin_account_speed", "account_id": row["id"]})
            kbps = int(row.get("rate_limit_kbps") or 0)
            current = f"{kbps / 1024:g} Mbps per device" if kbps else "Unlimited"
            self._show(chat_id, message_id,
                       f"<b>⚡ SSH speed limit</b>\n\n"
                       f"Account: <code>{esc(username)}</code>\n"
                       f"Current: {esc(current)}\n\n"
                       "Type a speed in Mbps per device (for example: 5 or 2.5), "
                       "or type <code>0</code> / <code>unlimited</code> to remove the limit.\n"
                       "This limit applies to each device separately, not shared.",
                       markup=inline([[_btn("⬅️ Back", f"ad:{row['id']}")]]))
            return
        if action == "del":
            self._show(chat_id, message_id,
                       f"<b>⚠️ Delete this account?</b>\n\n"
                       f"{PROTO_EMOJI.get(protocol, '🔐')} {esc(username)} · {esc(protocol.upper())}\n\n"
                       "This removes the account and its connection. This cannot be undone.",
                       markup=inline([[_btn("✅ Yes, delete", f"ad:dely:{row['id']}"),
                                      _btn("❌ Cancel", f"ad:{row['id']}")]]))
            return
        if action == "pw":
            if protocol != "ssh":
                self._show_admin_account(db, chat_id, message_id, row["id"])
                return
            self._save_state(db, chat_id, {"flow": "admin_account_password", "account_id": row["id"]})
            self._show(chat_id, message_id,
                       f"<b>🔑 Change SSH password</b>\n\n"
                       f"Type the new password for <code>{esc(username)}</code>.\n"
                       f"Use 3 to 12 characters, with no colon or newline.",
                       markup=inline([[_btn("⬅️ Back", f"ad:{row['id']}")]]))
            return
        try:
            from . import account_limits as al
            if action == "det":
                receipt = self._receipt_for_account(db, row, as_html=True)
                self._show(chat_id, message_id,
                           f"{done_text(protocol)}\n\n{receipt}",
                           markup=inline([[_btn("⬅️ Back", f"ad:{row['id']}"), _btn("🏠 Main Menu", "m:main")]]))
                return
            if action == "on":
                if protocol == "ssh":
                    al.turn_on_ssh(db, username)
                else:
                    al.set_xray_account_enabled(db, protocol, username, True)
                self._clear_marker(db, "user_off", row["id"])
                self._clear_marker(db, "admin_off", row["id"])
            elif action == "off":
                if protocol == "ssh":
                    al.turn_off_ssh(db, username)
                else:
                    al.set_xray_account_enabled(db, protocol, username, False)
                self._set_marker(db, "admin_off", row["id"], "1")
                self._clear_marker(db, "user_off", row["id"])
            elif action == "ren":
                al.adjust_expiry(db, protocol, username, 30)
            elif action == "add":
                al.adjust_expiry(db, protocol, username, 7)
            elif action == "dec":
                al.adjust_expiry(db, protocol, username, -7)
            elif action == "dely":
                if protocol == "ssh":
                    from . import ssh_accounts as ssh
                    result = ssh.delete_ssh_account(db, username)
                else:
                    from . import xray_accounts as xray
                    result = xray.delete_xray_account(db, protocol, username)
                self._clear_marker(db, "user_off", row["id"])
                self._clear_marker(db, "admin_off", row["id"])
                try:
                    self._save_state(db, chat_id, None)
                except Exception:
                    pass
                warning = (result or {}).get("warning") if isinstance(result, dict) else None
                bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.admin_acct_dely",
                                f"{protocol}/{username}")
                owner = bs.owner_of(db, row["id"])
                if owner:
                    msg = f"📂 Your {protocol.upper()} account '{username}' was deleted 🗑️ by DEIZZEN ✨"
                    try:
                        bs.notify(db, owner, "account_admin", msg)
                        self._send(owner, msg, markup=inline([[_btn("📂 My Accounts", "ma")]]))
                    except Exception:
                        pass
                self._show_admin_accounts(db, chat_id, message_id, 0)
                if warning:
                    try:
                        self._send(chat_id, f"Note: {warning}")
                    except Exception:
                        pass
                return
            else:
                return
        except Exception as exc:
            self._show(chat_id, message_id, f"💙 {esc(str(exc))}\n\nPlease try again.",
                       markup=inline([[_btn("⬅️ Back", f"ad:{row['id']}"), _btn("🏠 Main Menu", "m:main")]]))
            return
        bs.log_activity(db, f"tg:{admin['tg_id']}", f"bot.admin_acct_{action}", f"{protocol}/{username}")
        owner = bs.owner_of(db, row["id"])
        if owner and action in ("on", "off", "ren", "add", "dec", "dely"):
            word = {"on": "turned on ▶️", "off": "turned off ⏸️", "ren": "renewed 🔄",
                    "add": "had 7 days added ➕", "dec": "had 7 days removed ➖",
                    "dely": "was deleted 🗑️"}[action]
            msg = f"📂 Your {protocol.upper()} account '{username}' {word} by DEIZZEN ✨ Tap 📂 My Accounts to check it 🤝"
            bs.notify(db, owner, "account_admin", msg)
            try:
                self._send(owner, msg, markup=inline([[_btn("📂 My Accounts", "ma")]]))
            except Exception:
                pass
        if action == "dely":
            self._show_admin_accounts(db, chat_id, message_id, 0)
        else:
            self._show_admin_account(db, chat_id, message_id, row["id"])

    def _handle_account_password_text(self, db, chat_id, message_id, admin, st, text):
        from . import bot_store as bs
        from . import account_limits as al
        row = self._admin_account_row(db, st.get("account_id"))
        if not row or row.get("protocol") != "ssh":
            self._save_state(db, chat_id, None)
            self._show_admin_accounts(db, chat_id, message_id, 0)
            return
        clean, err = validate_field("ssh", "password", text)
        if err or not clean:
            self._show(chat_id, message_id,
                       f"⚠️ {esc(err or 'Password must be 3 to 12 characters, with no colon or newline.')}",
                       markup=inline([[_btn("⬅️ Back", f"ad:{row['id']}")]]))
            return
        try:
            al.change_ssh_password(db, row["username"], clean)
        except Exception as exc:
            self._show(chat_id, message_id,
                       f"💙 Couldn't change the password: {esc(str(exc))}",
                       markup=inline([[_btn("⬅️ Back", f"ad:{row['id']}")]]))
            return
        self._save_state(db, chat_id, None)
        bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.ssh_password_change", row["username"])
        owner = bs.owner_of(db, row["id"])
        if owner:
            msg = f"🔑 Your SSH password for '{row['username']}' was changed by DEIZZEN ✨ Tap 📂 My Accounts to see it 🤝"
            bs.notify(db, owner, "account_admin", msg)
            try:
                self._send(owner, msg, markup=inline([[_btn("📂 My Accounts", "ma")]]))
            except Exception:
                pass
        self._show(chat_id, message_id,
                   f"<b>✅ SSH password changed</b> for <code>{esc(row['username'])}</code>.",
                   markup=inline([[_btn("⬅️ Back", f"ad:{row['id']}"), _btn("🏠 Main Menu", "m:main")]]))

    # admin add account / per-account speed ---------------------------------
    def _admin_add_step(self, protocol, answers):
        answers = answers or {}
        if not answers.get("username"):
            return "username"
        if protocol == "ssh" and not answers.get("password"):
            return "password"
        return "review"

    def _show_admin_add_targets(self, db, chat_id, message_id, admin, page=0, search=""):
        from . import bot_store as bs
        users = bs.list_users(db, search=search)
        pages = max(1, (len(users) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(0, int(page)), pages - 1)
        chunk = users[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
        lines = ["<b>➕ Add Account</b>", "",
                 "Choose who the new account is for, or add one for yourself 😊"]
        if search:
            lines.append(f"🔎 Search: {esc(search)} ({len(users)} found)")
        lines.append("")
        buttons = [_btn("👑 For Myself", f"aa:addt:{admin['tg_id']}")]
        dot = {"approved": "🟢", "suspended": "⏸️", "blocked": "⛔", "pending": "⏳"}
        for u in chunk:
            lines.append(f"{dot.get(u['status'], '💤')} {esc(_user_label(u))} · <code>{u['tg_id']}</code>")
            buttons.append(_btn(f"{dot.get(u['status'], '💤')} {_user_label(u)}", f"aa:addt:{u['tg_id']}"))
        if not chunk:
            lines.append("No users found 😊")
        if page > 0:
            buttons.append(_btn("◀️ Prev", f"aa:adds:{page - 1}"))
        if page < pages - 1:
            buttons.append(_btn("▶️ Next", f"aa:adds:{page + 1}"))
        buttons += [_btn("🔎 Search", "aa:adds:s"), _btn("⬅️ Back", "aa:0"),
                    _btn("🏠 Main Menu", "m:main")]
        self._show(chat_id, message_id, "\n".join(lines).rstrip(), markup=inline(_rows_of(buttons, 2)))

    def _admin_add_target(self, db, target_tg):
        from . import bot_store as bs
        target_tg = int(target_tg)
        if target_tg == int(self.admin_id):
            return {"tg_id": target_tg, "first_name": "DEIZZEN", "username": None,
                    "status": "approved", "is_self": True}
        return bs.get_user(db, target_tg)

    def _show_admin_add_protocols(self, db, chat_id, message_id, admin, target_tg):
        target = self._admin_add_target(db, target_tg)
        if not target:
            self._show_admin_add_targets(db, chat_id, message_id, admin)
            return
        label = "DEIZZEN (you)" if target_tg == int(self.admin_id) else _user_label(target)
        lines = ["<b>➕ Add Account</b>", "",
                 f"👤 For: {esc(label)} · <code>{target_tg}</code>", "",
                 "Pick the account type:"]
        buttons = [
            _btn("🔐 SSH", f"aa:addp:{target_tg}:ssh"),
            _btn("🧬 VLESS", f"aa:addp:{target_tg}:vless"),
            _btn("🔷 Trojan", f"aa:addp:{target_tg}:trojan"),
            _btn("💎 VMess", f"aa:addp:{target_tg}:vmess"),
            _btn("⬅️ Back", "aa:add"),
            _btn("🏠 Main Menu", "m:main"),
        ]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(_rows_of(buttons, 2)))

    def _show_admin_add_prompt(self, db, chat_id, message_id, admin, st, error=None):
        target_tg = int(st["target_tg"])
        protocol = st.get("protocol") or "ssh"
        target = self._admin_add_target(db, target_tg)
        if not target:
            self._save_state(db, chat_id, None)
            self._show_admin_add_targets(db, chat_id, message_id, admin)
            return
        label = "DEIZZEN (you)" if target_tg == int(self.admin_id) else _user_label(target)
        step = self._admin_add_step(protocol, st.get("answers") or {})
        lines = [f"<b>➕ Add {esc(PROTO_TITLE.get(protocol, protocol.upper()))} account</b>", "",
                 f"👤 For: {esc(label)} · <code>{target_tg}</code>"]
        if error:
            lines += ["", f"⚠️ {esc(error)}"]
        lines.append("")
        if step == "username":
            lines.append("Type the username for the new account ✍️")
            buttons = [_btn("⬅️ Back", f"aa:addt:{target_tg}"), _btn("🏠 Main Menu", "m:main")]
        else:
            lines.append("Type a password, or tap 🎲 Auto and I'll make one 😊")
            buttons = [_btn("🎲 Auto", "aa:addb"), _btn("⬅️ Back", f"aa:addt:{target_tg}")]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(_rows_of(buttons, 2)))

    def _show_admin_add_review(self, db, chat_id, message_id, admin, st):
        from . import bot_store as bs
        target_tg = int(st["target_tg"])
        protocol = st.get("protocol") or "ssh"
        answers = st.get("answers") or {}
        target = self._admin_add_target(db, target_tg)
        if not target:
            self._save_state(db, chat_id, None)
            self._show_admin_add_targets(db, chat_id, message_id, admin)
            return
        label = "DEIZZEN (you)" if target_tg == int(self.admin_id) else _user_label(target)
        plan = _plan_for(db, target) if not target.get("is_self") else bs.default_plan(db)
        plan = plan or bs.default_plan(db) or {}
        lines = ["<b>➕ Confirm new account</b>", "",
                 f"👤 For: {esc(label)} · <code>{target_tg}</code>",
                 f"🏷️ Type: {esc(PROTO_TITLE.get(protocol, protocol.upper()))}",
                 f"Name: <code>{esc(answers.get('username') or '')}</code>"]
        if protocol == "ssh":
            lines.append(f"Password: <code>{esc(answers.get('password') or '')}</code>")
        lines += [
            f"📦 Plan: {esc(plan.get('name') or 'Standard')}",
            f"⏳ Duration: {int(plan.get('max_days') or 30)} days",
            f"📊 Data: {('%g GB' % float(plan.get('quota_gb') or 0)) if plan.get('quota_gb') else 'Unlimited'}",
        ]
        if protocol == "ssh":
            lines.append(f"📱 Devices: {plan.get('max_devices') or 'Unlimited'}")
            if plan.get("speed_mbps"):
                lines.append(f"⚡ Speed: {float(plan['speed_mbps']):g} Mbps per device")
        buttons = [_btn("✅ Create Account", "aa:addgo"), _btn("❌ Cancel", "aa:addx"),
                   _btn("⬅️ Back", "aa:add"), _btn("🏠 Main Menu", "m:main")]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(_rows_of(buttons, 2)))

    def _handle_admin_add_text(self, db, chat_id, message_id, admin, st, text):
        from . import bot_store as bs
        if st.get("step") == "search_user":
            self._show_admin_add_targets(db, chat_id, message_id, admin,
                                         search=str(text or "").strip())
            return
        protocol = st.get("protocol") or "ssh"
        answers = dict(st.get("answers") or {})
        target_tg = st.get("target_tg")
        if not target_tg or protocol not in PROTOCOLS:
            self._save_state(db, chat_id, None)
            self._show_admin_add_targets(db, chat_id, message_id, admin)
            return
        step = self._admin_add_step(protocol, answers)
        if step == "username":
            clean, err = validate_field(protocol, "username", text)
            if err or not clean:
                self._show_admin_add_prompt(db, chat_id, message_id, admin, st,
                                            error=err or "That username doesn't look right 🙈")
                return
            if username_taken(db, protocol, clean):
                self._show_admin_add_prompt(db, chat_id, message_id, admin, st,
                                            error="That username is already taken 🙈 Please pick another one.")
                return
            answers["username"] = clean
        elif step == "password":
            clean, err = validate_field("ssh", "password", text)
            if err or not clean:
                self._show_admin_add_prompt(db, chat_id, message_id, admin, st,
                                            error=err or "Password must be 3 to 12 characters, with no colon or newline.")
                return
            answers["password"] = clean
        else:
            self._show_admin_add_review(db, chat_id, message_id, admin, st)
            return
        st["answers"] = answers
        self._save_state(db, chat_id, st)
        if self._admin_add_step(protocol, answers) == "review":
            self._show_admin_add_review(db, chat_id, message_id, admin, st)
        else:
            self._show_admin_add_prompt(db, chat_id, message_id, admin, st)

    def _handle_admin_add_callback(self, db, chat_id, message_id, admin, data):
        from . import bot_store as bs
        st = self._load_state(db, chat_id) or {}
        if data == "aa:add":
            self._save_state(db, chat_id, None)
            self._show_admin_add_targets(db, chat_id, message_id, admin, page=0)
            return
        if data == "aa:adds:s":
            self._save_state(db, chat_id, {"flow": "admin_add", "step": "search_user"})
            self._show(chat_id, message_id,
                       "🔎 Type a name, username or Telegram ID to search users ✍️",
                       markup=inline([[_btn("⬅️ Back", "aa:add"), _btn("🏠 Main Menu", "m:main")]]))
            return
        if data.startswith("aa:adds:"):
            raw = data.split(":", 2)[2]
            try:
                page = int(raw)
            except ValueError:
                page = 0
            self._show_admin_add_targets(db, chat_id, message_id, admin, page=page)
            return
        if data.startswith("aa:addt:"):
            try:
                target_tg = int(data.split(":", 2)[2])
            except (ValueError, IndexError):
                self._show_admin_add_targets(db, chat_id, message_id, admin)
                return
            if not self._admin_add_target(db, target_tg):
                self._show_admin_add_targets(db, chat_id, message_id, admin)
                return
            self._save_state(db, chat_id, {"flow": "admin_add", "target_tg": target_tg,
                                           "answers": {}, "step": "pick_protocol"})
            self._show_admin_add_protocols(db, chat_id, message_id, admin, target_tg)
            return
        if data.startswith("aa:addp:"):
            parts = data.split(":")
            if len(parts) != 4:
                self._show_admin_add_targets(db, chat_id, message_id, admin)
                return
            try:
                target_tg = int(parts[2])
            except ValueError:
                self._show_admin_add_targets(db, chat_id, message_id, admin)
                return
            protocol = parts[3]
            if protocol not in PROTOCOLS or not self._admin_add_target(db, target_tg):
                self._show_admin_add_targets(db, chat_id, message_id, admin)
                return
            st = {"flow": "admin_add", "target_tg": target_tg, "protocol": protocol,
                  "answers": {}, "step": "username"}
            self._save_state(db, chat_id, st)
            self._show_admin_add_prompt(db, chat_id, message_id, admin, st)
            return
        if data == "aa:addb":
            if st.get("flow") != "admin_add" or (st.get("protocol") or "ssh") != "ssh":
                self._show_admin_add_targets(db, chat_id, message_id, admin)
                return
            protocol = st.get("protocol") or "ssh"
            answers = dict(st.get("answers") or {})
            if not answers.get("username"):
                self._show_admin_add_prompt(db, chat_id, message_id, admin, st)
                return
            from . import ssh_accounts as sshmod
            answers["password"] = sshmod._generate_password(8)
            st["answers"] = answers
            self._save_state(db, chat_id, st)
            self._show_admin_add_review(db, chat_id, message_id, admin, st)
            return
        if data == "aa:addx":
            self._save_state(db, chat_id, None)
            self._show_admin_accounts(db, chat_id, message_id, 0)
            return
        if data == "aa:addgo":
            if st.get("flow") != "admin_add" or not st.get("target_tg"):
                self._save_state(db, chat_id, None)
                self._show_admin_accounts(db, chat_id, message_id, 0)
                return
            protocol = st.get("protocol") or "ssh"
            answers = dict(st.get("answers") or {})
            if self._admin_add_step(protocol, answers) != "review":
                self._show_admin_add_prompt(db, chat_id, message_id, admin, st)
                return
            target_tg = int(st["target_tg"])
            target = self._admin_add_target(db, target_tg)
            if not target:
                self._save_state(db, chat_id, None)
                self._show_admin_add_targets(db, chat_id, message_id, admin)
                return
            plan = _plan_for(db, target) if not target.get("is_self") else bs.default_plan(db)
            plan = plan or bs.default_plan(db) or {}
            # Consume state first so a double tap cannot create twice.
            self._save_state(db, chat_id, None)
            fields = {
                "username": answers.get("username"),
                "days": int(plan.get("max_days") or 30),
                "password": answers.get("password"),
                "device_limit": int(plan.get("max_devices") or 0) if protocol == "ssh" else 0,
                "quota_gb": float(plan.get("quota_gb") or 0),
                "speed_mbps": (float(plan.get("speed_mbps") or 0)) if protocol == "ssh" else 0,
                "notes": "created by admin via Telegram bot",
            }
            if username_taken(db, protocol, answers.get("username") or ""):
                self._show(chat_id, message_id,
                           "⚠️ That username is already taken 🙈 Please start again.",
                           markup=inline([[_btn("⬅️ Back", "aa:add"), _btn("🏠 Main Menu", "m:main")]]))
                return
            try:
                receipt, account_id = create_account(protocol, fields, db=db, tg_id=target_tg)
            except Exception as exc:
                self._show(chat_id, message_id,
                           f"💙 Oops — {esc(str(exc))}\n\nNothing was created — please try again 🤝",
                           markup=inline([[_btn("⬅️ Back", "aa:add"), _btn("🏠 Main Menu", "m:main")]]))
                return
            bs.log_activity(db, f"tg:{admin['tg_id']}", f"bot.admin_add_{protocol}",
                            f"{answers.get('username')} -> {target_tg}")
            if account_id is None:
                self._show(chat_id, message_id,
                           "⚠️ The account could not be created. Please try again.",
                           markup=inline([[_btn("⬅️ Back", "aa:add"), _btn("🏠 Main Menu", "m:main")]]))
                return
            try:
                bs.notify(db, target_tg, "account_admin",
                          f"🎁 DEIZZEN created a {PROTO_TITLE.get(protocol, protocol.upper())} account "
                          f"'{answers.get('username')}' for you ✨")
                if target_tg != int(self.admin_id):
                    self._send(target_tg,
                               f"🎁 DEIZZEN created a {PROTO_TITLE.get(protocol, protocol.upper())} account "
                               f"'{esc(answers.get('username'))}' for you ✨ Tap 📂 My Accounts to see it 🤝",
                               markup=inline([[_btn("📂 My Accounts", "ma"), _btn("🏠 Main Menu", "m:main")]]))
            except Exception:
                pass
            label = "DEIZZEN (you)" if target_tg == int(self.admin_id) else _user_label(target)
            self._show_admin_account(db, chat_id, message_id, account_id,
                                     note=f"✅ Account created for {esc(label)}.")
            return
        self._show_admin_add_targets(db, chat_id, message_id, admin)

    def _handle_admin_account_speed_text(self, db, chat_id, message_id, admin, st, text):
        from . import bot_store as bs
        from . import account_limits as al
        row = self._admin_account_row(db, st.get("account_id"))
        if not row or row.get("protocol") != "ssh":
            self._save_state(db, chat_id, None)
            self._show_admin_accounts(db, chat_id, message_id, 0)
            return
        return_to = (st or {}).get("return_to")
        back_cb = f"spl:a:{row['id']}" if return_to == "spl" else f"ad:{row['id']}"
        raw = str(text or "").strip().lower()
        if raw in ("unlimited", "none", "off", "unlimited speed"):
            raw = "0"
        try:
            value = al.validate_speed_mbps(raw)
        except Exception:
            self._show(chat_id, message_id,
                       "⚠️ Please type a speed in Mbps (1 or more), for example 5 or 2.5 — "
                       "or type 0 to remove the limit.",
                       markup=inline([[_btn("⬅️ Back", back_cb)]]))
            return
        try:
            result = al.edit_limits(db, "ssh", row["username"], speed_mbps=value)
        except Exception as exc:
            self._show(chat_id, message_id,
                       f"💙 Couldn't set the speed limit: {esc(str(exc))}",
                       markup=inline([[_btn("⬅️ Back", back_cb)]]))
            return
        self._save_state(db, chat_id, None)
        bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.account_speed",
                        f"ssh/{row['username']}={value:g}")
        speed_message = (f"{value:g} Mbps per device" if value else "Unlimited")
        note = f"✅ SSH speed limit set to {esc(speed_message)}."
        speed_info = (result or {}).get("speed") if isinstance(result, dict) else None
        if isinstance(speed_info, dict):
            detail = speed_info.get("error") or speed_info.get("tc_error")
            if detail:
                note += f"\n⚠️ {esc(str(detail))}"
        if return_to == "spl":
            self._show_speed_limit_account(db, chat_id, message_id, row["id"], note=note)
        else:
            self._show_admin_account(db, chat_id, message_id, row["id"], note=note)

    # plans -------------------------------------------------------------------
    PLAN_EDIT_FIELDS = {
        "speed": ("⚡ Speed (Mbps)", "speed_mbps",
                  "Enter the speed limit in Mbps per device, not shared (0 = unlimited):"),
        "accounts": ("📂 Accounts per user", "max_accounts", "Enter the account limit per user (1 or more):"),
    }

    def _show_plans(self, db, chat_id, message_id, admin):
        from . import bot_store as bs
        plans = bs.list_plans(db)
        lines = [
            "<b>📦 Plans</b>", "",
            "Users choose their own duration, data and SSH devices when they create an account. "
            "Plans set the SSH speed limit and the account limit.", "",
        ]
        rows = []
        for idx, p in enumerate(plans):
            speed = f"{p['speed_mbps']:g} Mbps" if p.get("speed_mbps") else "Unlimited speed"
            if idx:
                lines.append("")
            lines.append(
                f"📦 {esc(p['name'])}\n"
                f"⚡ {esc(speed)} (SSH only)\n"
                f"📂 {p['max_accounts']} accounts per user")
            rows.append(_btn(f"📦 {p['name']}", f"pl:v:{p['id']}"))
        lines.append("")
        lines.append("Assign a plan from a user's ⚙️ Change Limits screen.")
        lines.append("⚡ Speed limits apply to SSH only, per device (not shared) — Xray has no per-user speed limit.")
        rows += [_btn("👥 Users", "us:0"), _btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(_rows_of(rows, 2)))

    def _show_plan(self, db, chat_id, message_id, plan_id, note=None):
        from . import bot_store as bs
        p = bs.get_plan(db, plan_id=plan_id)
        if not p:
            self._show_plans(db, chat_id, message_id, None)
            return
        speed = f"{p['speed_mbps']:g} Mbps" if p.get("speed_mbps") else "Unlimited speed"
        text = (
            f"<b>📦 {esc(p['name'])} plan</b>\n\n"
            + (f"{note}\n\n" if note else "") +
            f"⚡ Speed limit: {esc(speed)} per device (SSH only)\n"
            f"📂 Accounts per user: {p['max_accounts']}\n\n"
            "⏱️ Duration, 📊 data and 📱 SSH devices are chosen by the user."
        )
        self._show(chat_id, message_id, text,
                   markup=inline([[_btn("✏️ Edit", f"pl:e:{p['id']}"), _btn("⬅️ Back", "pl")]]))

    def _show_plan_edit(self, db, chat_id, message_id, plan_id):
        from . import bot_store as bs
        p = bs.get_plan(db, plan_id=plan_id)
        if not p:
            self._show_plans(db, chat_id, message_id, None)
            return
        speed = f"{p['speed_mbps']:g} Mbps" if p.get("speed_mbps") else "Unlimited speed"
        text = (
            f"<b>✏️ Edit {esc(p['name'])} plan</b>\n\n"
            f"⚡ Speed limit: {esc(speed)} per device (SSH only)\n"
            f"📂 Accounts per user: {p['max_accounts']}\n\n"
            "📅 Duration, 📊 data and 📱 SSH devices are chosen by the user, not set by plans.\n"
            "Speed is per device, not shared. Tap a value to change it."
        )
        rows = [
            [_btn("⚡ Speed", f"pl:f:speed:{p['id']}"), _btn("📂 Accounts", f"pl:f:accounts:{p['id']}")],
            [_btn("⬅️ Back", f"pl:v:{p['id']}")],
        ]
        self._show(chat_id, message_id, text, markup=inline(rows))

    def _handle_plans(self, db, chat_id, message_id, admin, data):
        if data in ("pl", "pl:list"):
            self._show_plans(db, chat_id, message_id, admin)
            return
        parts = data.split(":")
        try:
            if len(parts) == 3 and parts[1] == "v":
                self._show_plan(db, chat_id, message_id, int(parts[2]))
            elif len(parts) == 3 and parts[1] == "e":
                self._show_plan_edit(db, chat_id, message_id, int(parts[2]))
            elif len(parts) == 4 and parts[1] == "f" and parts[2] in self.PLAN_EDIT_FIELDS:
                plan_id = int(parts[3])
                from . import bot_store as bs
                p = bs.get_plan(db, plan_id=plan_id)
                if not p:
                    self._show_plans(db, chat_id, message_id, admin)
                    return
                label, _key, prompt = self.PLAN_EDIT_FIELDS[parts[2]]
                self._save_state(db, chat_id, {"flow": "plan_edit", "plan_id": plan_id,
                                                "field": parts[2]})
                self._show(chat_id, message_id,
                           f"<b>✏️ {esc(p['name'])} plan — {label}</b>\n\n{esc(prompt)}",
                           markup=inline([[_btn("⬅️ Back", f"pl:e:{plan_id}")]]))
            else:
                self._show_plans(db, chat_id, message_id, admin)
        except (ValueError, TypeError):
            self._show_plans(db, chat_id, message_id, admin)

    def _handle_plan_edit_text(self, db, chat_id, message_id, admin, st, text):
        from . import bot_store as bs
        try:
            plan_id = int(st.get("plan_id"))
        except (TypeError, ValueError):
            self._save_state(db, chat_id, None)
            self._show_plans(db, chat_id, message_id, admin)
            return
        field = st.get("field")
        if field not in self.PLAN_EDIT_FIELDS:
            self._save_state(db, chat_id, None)
            self._show_plan_edit(db, chat_id, message_id, plan_id)
            return
        label, key, prompt = self.PLAN_EDIT_FIELDS[field]
        raw = (text or "").strip()
        try:
            from .account_limits import validate_speed_mbps
            if key == "speed_mbps":
                value = validate_speed_mbps(raw)
            else:
                value = int(raw)
                if value < 1:
                    raise ValueError("Account limit must be at least 1")
        except (ValueError, TypeError) as exc:
            self._show(chat_id, message_id,
                       f"⚠️ {esc(str(exc))}\n\n{esc(prompt)}",
                       markup=inline([[_btn("⬅️ Back", f"pl:e:{plan_id}")]]))
            return
        bs.update_plan(db, plan_id, **{key: value})
        note = None
        if key == "speed_mbps":
            try:
                from . import account_limits as al
                applied = al.apply_plan_speed(db, plan_id, value)
                failed = [x for x in (applied or []) if isinstance(x, dict)
                          and (x.get("error") or x.get("tc_error"))]
                if failed:
                    detail = failed[0].get("error") or failed[0].get("tc_error")
                    note = (f"✅ Speed saved. ⚠️ {len(failed)} existing SSH account(s) "
                            "could not be updated right now: "
                            f"{esc(str(detail))}")
                elif applied:
                    note = f"✅ Speed applied to {len(applied)} existing SSH account(s)."
            except Exception as exc:
                note = f"⚠️ Speed saved, but existing accounts could not be updated: {esc(str(exc))}"
        bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.plan_edit", f"{plan_id}:{key}={value}")
        self._save_state(db, chat_id, None)
        self._show_plan(db, chat_id, message_id, plan_id, note=note)

    # server ------------------------------------------------------------------
    def _server_text(self, db):
        from . import sysinfo, bandwidth, state
        from . import online as online_mod
        cfg = {}
        try:
            cfg = state.load() or {}
        except Exception:
            cfg = {}
        domain = cfg.get("DOMAIN") or "—"
        try:
            _model, cores = sysinfo.cpu_info()
        except Exception:
            cores = 1
        try:
            cpu_pct, _load = sysinfo.cpu_pct(cores)
        except Exception:
            cpu_pct = 0
        try:
            mem_pct, _mu, _mt = sysinfo.memory()
        except Exception:
            mem_pct = 0
        try:
            disk_pct, _du, _dt = sysinfo.disk()
        except Exception:
            disk_pct = 0
        try:
            up = sysinfo.uptime()
        except Exception:
            up = "—"
        counts = {}
        for r in db.conn.execute(
                "SELECT protocol, COUNT(*) c FROM accounts WHERE status!='deleted' GROUP BY protocol"):
            counts[r["protocol"]] = r["c"]
        online_counts = {"ssh": 0, "trojan": 0, "vmess": 0, "vless": 0}
        try:
            snap = online_mod.snapshot(db)
            ssh_devs = snap.get("ssh_device_count") or 0
            online_counts["ssh"] = int(ssh_devs)
            xray_on = (snap.get("xray") or {}).get("emails") or []
            proto_by_email = (snap.get("xray") or {}).get("protocol_by_email") or {}
            for email in xray_on:
                proto = proto_by_email.get(email)
                if not proto and "@" in email:
                    proto = email.rsplit("@", 1)[1]
                if proto in online_counts:
                    online_counts[proto] += 1
        except Exception:
            pass
        try:
            usage = bandwidth.usage_summary(db)
            dl_today = _fmt_bytes(usage.get("download_today") or 0)
            ul_today = _fmt_bytes(usage.get("upload_today") or 0)
            month_total = _fmt_bytes(usage.get("monthly_total") or 0)
            month_key = datetime.now(timezone.utc).strftime("%Y-%m")
            mrow = db.conn.execute(
                "SELECT COALESCE(SUM(uplink_bytes),0), COALESCE(SUM(downlink_bytes),0) FROM ("
                "SELECT ts,uplink_bytes,downlink_bytes FROM usage_samples UNION ALL "
                "SELECT ts,uplink_bytes,downlink_bytes FROM protocol_usage_samples) "
                "WHERE substr(ts,1,7)=?", (month_key,)).fetchone()
            month_ul = _fmt_bytes(mrow[0] if mrow else 0)
            month_dl = _fmt_bytes(mrow[1] if mrow else 0)
        except Exception:
            dl_today = ul_today = month_total = month_ul = month_dl = "—"
        now_local = datetime.now(_tz(self._tz_name()))
        def bar(pct):
            filled = max(0, min(10, round(int(pct or 0) / 10)))
            return "█" * filled + "░" * (10 - filled)
        lines = [
            "🚀 DEIZZEN STACK        🟢 LIVE",
            "👋 Hello Admin",
            "",
            f"🌐 {domain}    🕒 Up {up}",
            f"🔥 CPU     {bar(cpu_pct)} {cpu_pct}%",
            f"💾 RAM     {bar(mem_pct)} {mem_pct}%",
            f"💽 STORAGE {bar(disk_pct)} {disk_pct}%",
            "",
            "📊 Service     Accounts  Online",
            f"🔐 SSH             {counts.get('ssh', 0):>3}       {online_counts['ssh']:>2}",
            f"🔷 Trojan           {counts.get('trojan', 0):>3}       {online_counts['trojan']:>2}",
            f"🚀 VLESS            {counts.get('vless', 0):>3}       {online_counts['vless']:>2}",
            f"💎 VMess            {counts.get('vmess', 0):>3}       {online_counts['vmess']:>2}",
            "",
            "📅 Data     Download    Upload",
            f"Today       {dl_today:<11} {ul_today}",
            f"This month  {month_dl:<11} {month_ul}",
            "",
            f"⏱️ Updated {now_local.strftime('%H:%M:%S')}",
        ]
        return "\n".join(lines)

    CORE_SERVICES = ("OpenSSH", "Xray", "Nginx", "SSH-HTTP")

    def _services_text(self, db):
        from . import health
        try:
            checks = [c for c in health.checks() if c[0] in self.CORE_SERVICES]
        except Exception:
            checks = []
        lines = ["⚙️ Services", ""]
        for label, ok, detail in checks:
            lines.append(f"{'🟢' if ok else '🔴'} {label}: {detail}")
        if not checks:
            lines.append("Status unavailable right now.")
        return "\n".join(lines)

    def _server_online(self):
        """True only when every core service reports healthy. No details leak."""
        try:
            from . import health
            checks = [c for c in health.checks() if c[0] in self.CORE_SERVICES]
            return bool(checks) and all(bool(ok) for _label, ok, _detail in checks)
        except Exception:
            return False

    def _show_user_server_status(self, chat_id, message_id, user):
        name = esc((user.get("first_name") if user else "") or "there")
        if self._server_online():
            text = ("<b>🌐 Server Status</b>\n\n"
                    f"🟢 Online, {name}! The server is up and running right now ✨ "
                    "Your connection is good to go whenever you need it 🌍")
        else:
            text = ("<b>🌐 Server Status</b>\n\n"
                    f"🔴 Offline, {name}. The server is not fully available right now 😴 "
                    "DEIZZEN is checking it — please try again in a little while 🙏")
        self._show(chat_id, message_id, text,
                   markup=inline([[_btn("🔄 Refresh", "ss"), _btn("⬅️ Back", "mn")],
                                  [_btn("🏠 Main Menu", "m:main")]]))

    SPEED_WARNING_TEXT = (
        "<b>⚡ Server speed test</b>\n\n"
        "⚠️ <b>Before you start:</b> this test uses a lot of data and may slow "
        "connected users briefly.\n\n"
        "It measures this server with Speedtest by Ookla and takes about 30–60 seconds. "
        "Only one test can run at a time, and the live page link expires after 24 hours.\n\n"
        "Start the test?"
    )

    def _show_speed_warning(self, chat_id, message_id):
        self._show(chat_id, message_id, self.SPEED_WARNING_TEXT,
                   markup=inline([[_btn("▶️ Start test", "sv:spy"), _btn("⬅️ Back", "sv")],
                                  [_btn("🏠 Main Menu", "m:main")]]))

    def _speed_result_text(self, result, record_id, live_url):
        from . import speedtest_ui
        link = speedtest_ui.result_link(result)
        server = result.get("server_name") or "Not reported"
        if result.get("server_location"):
            server += f" ({result['server_location']})"
        lines = [
            "<b>✅ Speed test finished</b>", "",
            f"📡 Ping: <b>{float(result['ping_ms']):.2f} ms</b>",
            f"🔽 Download: <b>{float(result['download_mbps']):.2f} Mbps</b>",
            f"🔼 Upload: <b>{float(result['upload_mbps']):.2f} Mbps</b>",
            f"💻 Server: {esc(server)}",
        ]
        if result.get("jitter_ms") is not None:
            lines.append(f"🎯 Jitter: <b>{float(result['jitter_ms']):.2f} ms</b>")
        if result.get("measured_at"):
            lines.append(f"🕒 Tested (UTC): {esc(str(result['measured_at']))}")
        lines.append("")
        if live_url:
            safe_url = html.escape(live_url, quote=True)
            lines.append(f'🌐 Live page: <a href="{safe_url}">{esc(live_url)}</a>')
        if link:
            safe_link = html.escape(link, quote=True)
            lines.append(f'🏁 Official Ookla result: <a href="{safe_link}">{esc(link)}</a>')
        else:
            lines.append("🏁 Official Ookla result: " + esc(speedtest_ui.NO_OFFICIAL_LINK))
        if record_id is not None:
            lines.append(f"📋 Record #{record_id} saved in Deizzen history.")
        return "\n".join(lines)

    def _start_server_speedtest(self, chat_id, message_id, admin):
        from . import speed_live
        first = (admin.get("first_name") if admin else "") or "there"
        name = esc(first)
        back = inline([[_btn("🖥️ Server", "sv"), _btn("🏠 Main Menu", "m:main")]])
        try:
            handle = speed_live.begin_run()
        except speed_live.SpeedTestBusy as exc:
            self._show(chat_id, message_id,
                       f"⏳ <b>A speed test is already running.</b>\n\n{esc(str(exc))}",
                       markup=back)
            return
        except Exception as exc:
            self._show(chat_id, message_id,
                       f"💙 I couldn't start the speed test, {name}: {esc(str(exc))} 😢 Please try again 🤝",
                       markup=back)
            return
        url = handle.get("url")
        if not url:
            speed_live.release_run_lock(handle.get("lock"))
            self._show(chat_id, message_id,
                       "🌐 No live page link is available because DOMAIN is not set in stack.conf. "
                       "Set it first (menu domain set <domain>), then try again.",
                       markup=back)
            return

        def _worker():
            try:
                out = speed_live.execute_run(handle)
                text = self._speed_result_text(out.get("result") or {},
                                               out.get("record_id"), out.get("url"))
            except Exception as exc:
                safe_url = html.escape(url, quote=True)
                text = (f"<b>❌ Speed test failed</b>\n\n{esc(str(exc))}\n\n"
                        f'🌐 Live page: <a href="{safe_url}">{esc(url)}</a>')
            try:
                self.api.send_message(chat_id, text, reply_markup=inline([
                    [_btn("⚡ New test", "sv:sp"), _btn("🖥️ Server", "sv")],
                    [_btn("🏠 Main Menu", "m:main")],
                ]))
            except Exception:
                pass

        thread = threading.Thread(target=_worker, name="deizzen-speedtest", daemon=True)
        self._speed_thread = thread
        thread.start()
        safe_url = html.escape(url, quote=True)
        self._show(chat_id, message_id,
                   "<b>⚡ Speed test started</b>\n\n"
                   f"Watch it live as it happens, {name} 👇\n"
                   f'<a href="{safe_url}">{esc(url)}</a>\n\n'
                   "Ping and jitter first, then download and upload. The official Ookla result link "
                   "appears here when the test finishes. This link expires after 24 hours.",
                   markup=back)

    def _show_server(self, db, chat_id, message_id):
        text = self._server_text(db)
        self._save_state(db, chat_id, {"flow": "server_live", "since": int(time.time()), "message_id": message_id})
        self._show(chat_id, message_id, f"<code>{esc(text)}</code>",
                   markup=inline([
                       [_btn("🔄 Refresh", "sv"), _btn("👀 Who's Online", "so")],
                       [_btn("⚙️ Services", "sw"), _btn("⚡ Speed Test", "sv:sp")],
                       [_btn("⬅️ Back", "ap")],
                   ]))

    def _handle_server_callback(self, db, chat_id, message_id, admin, data):
        if data == "sv:sp":
            self._save_state(db, chat_id, None)
            self._show_speed_warning(chat_id, message_id)
            return
        if data == "sv:spy":
            self._save_state(db, chat_id, None)
            self._start_server_speedtest(chat_id, message_id, admin)
            return
        if data == "so":
            self._save_state(db, chat_id, None)
            try:
                from . import online as online_mod
                snap = online_mod.snapshot(db)
                ssh_users = snap.get("ssh_usernames") or []
                xray_on = ((snap.get("xray") or {}).get("emails") or [])
                lines = ["👀 Who's Online", ""]
                lines.append(f"🔐 SSH ({snap.get('ssh_device_count') or 0} device(s)):")
                lines.append("• " + ", ".join(ssh_users) if ssh_users else "• nobody right now")
                lines.append(f"\n🚀 Xray accounts online: {len(xray_on)}")
                for email in xray_on[:20]:
                    lines.append(f"• {esc(email)}")
                text = "\n".join(lines)
            except Exception:
                text = "👀 Who's Online\n\nCouldn't check right now — please tap 🔄 Refresh."
            self._show(chat_id, message_id, text,
                       markup=inline([[_btn("🔄 Refresh", "sv"), _btn("⬅️ Back", "ap")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
            return
        if data == "sw":
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       f"<code>{esc(self._services_text(db))}</code>",
                       markup=inline([[_btn("🔄 Refresh", "sv"), _btn("⬅️ Back", "ap")],
                                      [_btn("🏠 Main Menu", "m:main")]]))
            return
        self._show_server(db, chat_id, message_id)

    def _tick_server_live(self):
        """Re-edit any open live Server screens (~3s, max 5 minutes)."""
        try:
            from . import bot_store as bs
            db = self._db()
            try:
                rows = db.conn.execute(
                    "SELECT chat_id, state_json FROM bot_conversations").fetchall()
                now = int(time.time())
                for chat_id, raw in rows:
                    try:
                        st = json.loads(raw)
                    except Exception:
                        continue
                    if not isinstance(st, dict) or st.get("flow") != "server_live":
                        continue
                    since = int(st.get("since") or now)
                    if now - since > 300:
                        bs.clear_conversation(db, chat_id)
                        self.state.pop(chat_id, None)
                        continue
                    if now - int(st.get("last_edit") or 0) < 3:
                        continue
                    st["last_edit"] = now
                    bs.save_conversation(db, chat_id, st)
                    self.state[chat_id] = st
                    try:
                        text = self._server_text(db)
                        self.api.edit_message_text(
                            chat_id, st.get("message_id"),
                            f"<code>{esc(text)}</code>",
                            reply_markup=inline([
                                [_btn("🔄 Refresh", "sv"), _btn("👀 Who's Online", "so")],
                                [_btn("⚙️ Services", "sw"), _btn("⚡ Speed Test", "sv:sp")],
                                [_btn("⬅️ Back", "ap")],
                            ]))
                    except Exception:
                        pass
            finally:
                db.close()
        except Exception:
            pass

    # -- automatic reminders (once each) ----------------------------------
    def _tick_trials(self, db):
        """Send the 12h trial reminder once, end due trials and notify users."""
        from . import bot_store as bs
        from . import paid_flow as pf
        from . import trial as trial_mod
        now = datetime.now(timezone.utc)
        now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        until_iso = (now + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            due_reminders = bs.users_needing_trial_reminder(db, now_iso, until_iso)
        except Exception as exc:
            print(f"trial reminder query error: {exc!r}", file=sys.stderr, flush=True)
            due_reminders = []
        for u in due_reminders:
            tg = int(u["tg_id"])
            if (u.get("status") or "") != "approved":
                continue
            if bs.has_notification(db, tg, "trial_12h"):
                continue
            # A user who already paid is on a plan now; plan reminders apply.
            if pf.get_subscription(db, tg):
                continue
            first = u.get("first_name") or "there"
            tz_name = bs.get_user_timezone(db, tg) or self._tz_name()
            expires_txt = (_fmt_local_datetime(u.get("trial_ends_at"), tz_name)
                           + f" ({tz_name})")
            try:
                self._send(tg, trial_12h_text(first, expires_txt),
                           markup=trial_12h_markup())
            except Exception:
                continue
            try:
                bs.notify(db, tg, "trial_12h", f"Trial ends in 12 hours for {first}")
            except Exception:
                pass
        try:
            trial_mod.end_due_trials(db, now_iso=now_iso)
        except Exception as exc:
            print(f"trial end error: {exc!r}", file=sys.stderr, flush=True)
        try:
            pending = bs.users_pending_trial_end_notice(db)
        except Exception as exc:
            print(f"trial end notice query error: {exc!r}", file=sys.stderr, flush=True)
            pending = []
        for u in pending:
            tg = int(u["tg_id"])
            first = u.get("first_name") or "there"
            if pf.get_subscription(db, tg):
                try:
                    bs.mark_trial_end_notified(db, tg)
                except Exception:
                    pass
                continue
            try:
                self._send(tg, trial_ended_text(first), markup=trial_ended_markup())
            except Exception:
                continue
            try:
                bs.mark_trial_end_notified(db, tg)
            except Exception:
                pass

    def _tick_paid_reminders(self, db):
        """Send plan 12h and expiry notices once per expiry date."""
        from . import bot_store as bs
        from . import paid_flow as pf
        now = datetime.now(timezone.utc)
        for sub in pf.reminder_candidates(db, now=now):
            tg = int(sub["tg_id"])
            exp = sub.get("expires_at")
            kind = pf.reminder_kind(sub, now=now)
            if not kind or pf.reminder_sent(db, tg, kind, exp):
                continue
            user = bs.get_user(db, tg)
            if not user or (user.get("status") or "") != "approved":
                if kind == "expired":
                    pf.mark_subscription_expired(db, sub["id"], now=now)
                continue
            prefs = alerts_prefs(db, tg)
            if not prefs.get("expiry", True):
                pf.mark_reminder(db, tg, kind, exp, now=now)
                if kind == "expired":
                    pf.mark_subscription_expired(db, sub["id"], now=now)
                continue
            first = user.get("first_name") or "there"
            tz_name = bs.get_user_timezone(db, tg) or self._tz_name()
            try:
                if kind == "12h":
                    expires_txt = (_fmt_local_datetime(exp, tz_name)
                                   + f" ({tz_name})")
                    self._send(tg, paid_12h_text(first, expires_txt),
                               markup=paid_12h_markup())
                else:
                    self._send(tg, paid_expired_text(first), markup=paid_expired_markup())
            except Exception:
                continue
            pf.mark_reminder(db, tg, kind, exp, now=now)
            if kind == "expired":
                pf.mark_subscription_expired(db, sub["id"], now=now)
            try:
                if kind == "12h":
                    bs.notify(db, tg, f"paid_12h:{exp}",
                              "Your plan ends in 12 hours. Tap Renew Now to stay connected.")
                else:
                    bs.notify(db, tg, f"paid_expired:{exp}",
                              "Your plan has expired. Tap View Plans to renew.")
            except Exception:
                pass
            bs.log_activity(db, f"tg:{tg}", "bot.paid_reminder", f"{kind}:{exp}")

    def _tick_reminders(self):
        """Send 3-day/1-day expiry and 80%/100% data alerts at most once."""
        from . import bot_store as bs
        db = self._db()
        try:
            self._tick_trials(db)
            self._tick_paid_reminders(db)
            rows = db.conn.execute(
                "SELECT a.*, o.tg_id AS owner_id, u.trial_granted, "
                "COALESCE(p.name, '') AS plan_name FROM accounts a "
                "JOIN bot_ownership o ON o.account_id=a.id "
                "JOIN bot_users u ON u.tg_id=o.tg_id "
                "LEFT JOIN bot_plans p ON p.id=u.plan_id "
                "WHERE a.status!='deleted' AND u.status='approved' "
                "ORDER BY a.id").fetchall()
            for r in rows:
                a = dict(r)
                tg = a["owner_id"]
                if not tg or str(tg) == self.admin_id:
                    continue
                if a.get("trial_granted") and (a.get("plan_name") or "").lower() == "trial":
                    continue
                owner_tz = bs.get_user_timezone(db, tg) or self._tz_name()
                today = datetime.now(_tz(owner_tz)).date()
                prefs = alerts_prefs(db, tg)
                pending = []
                if prefs.get("expiry", True) and a.get("expires_at"):
                    try:
                        exp = datetime.strptime(str(a["expires_at"])[:10], "%Y-%m-%d").date()
                        left = (exp - today).days
                        if left in (3, 1):
                            pending.append((f"expiry_{left}d:{a['id']}",
                                            f"⌛ Heads up! Your account {a['username']} expires in {_fmt_days(left)}. "
                                            "Tap 🗓️ Renew to keep it going 🌍"))
                    except ValueError:
                        pass
                quota = int(a.get("quota_bytes") or 0)
                used = int(a.get("used_bytes") or 0)
                if prefs.get("data", True) and quota > 0 and used / quota >= 1:
                    pending.append((f"data100:{a['id']}",
                                    f"📊 You've used 100% of your data on {a['username']}. "
                                    "Tap ➕ Top Up for more data ✨"))
                elif prefs.get("data", True) and quota > 0 and used / quota >= 0.8:
                    pending.append((f"data80:{a['id']}",
                                    f"📊 You've used 80% of your data on {a['username']}. "
                                    "Tap 📊 My Data & Days to check ✨"))
                for kind, msg in pending:
                    if bs.has_notification(db, tg, kind):
                        continue
                    try:
                        self._send(tg, f"<b>🔔 A little reminder</b>\n\n{esc(msg)}",
                                   markup=inline([[_btn("📂 My Accounts", "ma"),
                                                  _btn("🔔 Notifications", "nt")]]))
                    except Exception:
                        continue
                    bs.notify(db, tg, kind, msg)
        finally:
            db.close()

    # -- Broadcast / alerts / log / backup / maintenance (Phase 5) -------
    def _broadcast_recipients(self, db, audience):
        from . import bot_store as bs
        if audience == "active":
            users = [u for u in bs.list_users(db) if u.get("status") == "approved"]
        else:
            users = bs.list_users(db)
        # Never broadcast to the owner themselves; honour Announcements switches.
        return [u for u in users if str(u["tg_id"]) != self.admin_id
                and alerts_prefs(db, u["tg_id"]).get("ann", True)]

    def _show_speed_limits(self, db, chat_id, message_id, page=0, note=None):
        from . import bot_store as bs
        rows = db.conn.execute(
            "SELECT * FROM accounts WHERE protocol='ssh' AND status!='deleted' ORDER BY username").fetchall()
        accts = [dict(r) for r in rows]
        pages = max(1, (len(accts) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(0, page), pages - 1)
        chunk = accts[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
        lines = ["<b>⚡ SSH Speed Limits</b>", ""]
        if note:
            lines += [note, ""]
        lines.append("Tap an account to set its per-device speed. Speed applies to each device separately, not shared.")
        lines.append("")
        buttons = []
        for a in chunk:
            kbps = int(a.get("rate_limit_kbps") or 0)
            speed_txt = f"{kbps / 1024:g} Mbps" if kbps else "Unlimited"
            status = (a.get("status") or "active").lower()
            dot = {"active": "🟢", "suspended": "⏸️", "expired": "🔴"}.get(status, "⚪")
            lines.append(f"{dot} {esc(a['username'])} · {esc(speed_txt)} per device")
            buttons.append(_btn(f"⚡ {a['username']}", f"spl:a:{a['id']}"))
        if not chunk:
            lines.append("No SSH accounts yet. Create one first 😊")
        if page > 0:
            buttons.append(_btn("◀️ Prev", f"spl:p:{page - 1}"))
        if page < pages - 1:
            buttons.append(_btn("▶️ Next", f"spl:p:{page + 1}"))
        buttons += [_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]
        self._show(chat_id, message_id, "\n".join(lines).rstrip(),
                   markup=inline(_rows_of(buttons)))

    def _show_speed_limit_account(self, db, chat_id, message_id, account_id, note=None):
        row = self._admin_account_row(db, account_id)
        if not row or row.get("protocol") != "ssh":
            self._show_speed_limits(db, chat_id, message_id)
            return
        username = row["username"]
        kbps = int(row.get("rate_limit_kbps") or 0)
        current = f"{kbps / 1024:g} Mbps per device" if kbps else "Unlimited"
        lines = [
            "<b>⚡ SSH speed limit</b>", "",
            f"Account: <code>{esc(username)}</code>",
            f"Current: {esc(current)}", "",
            "Choose a preset or type a custom speed in Mbps per device.",
            "Type 0 or unlimited to remove the limit. This applies to each device separately, not shared.",
        ]
        if note:
            lines += ["", note]
        rows = [
            [_btn("1 Mbps", f"spl:s:{row['id']}:1"), _btn("2 Mbps", f"spl:s:{row['id']}:2")],
            [_btn("5 Mbps", f"spl:s:{row['id']}:5"), _btn("10 Mbps", f"spl:s:{row['id']}:10")],
            [_btn("20 Mbps", f"spl:s:{row['id']}:20"), _btn("50 Mbps", f"spl:s:{row['id']}:50")],
            [_btn("Unlimited", f"spl:s:{row['id']}:0"), _btn("✏️ Custom", f"spl:c:{row['id']}")],
            [_btn("⬅️ Back", "spl"), _btn("🏠 Main Menu", "m:main")],
        ]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _handle_speed_limits(self, db, chat_id, message_id, user, data):
        from . import bot_store as bs
        from . import account_limits as al
        if not self._is_owner(user["tg_id"]):
            self._route_home(db, chat_id, message_id, user, False)
            return
        parts = data.split(":")
        # spl | spl:p:<page> | spl:a:<id> | spl:s:<id>:<mbps> | spl:c:<id>
        if len(parts) == 1 or (len(parts) == 2 and parts[1] == "0"):
            self._show_speed_limits(db, chat_id, message_id)
            return
        if len(parts) == 3 and parts[1] == "p":
            try:
                page = int(parts[2])
            except ValueError:
                page = 0
            self._show_speed_limits(db, chat_id, message_id, page=page)
            return
        if len(parts) == 3 and parts[1] == "a":
            self._show_speed_limit_account(db, chat_id, message_id, parts[2])
            return
        if len(parts) == 4 and parts[1] == "s":
            row = self._admin_account_row(db, parts[2])
            if not row or row.get("protocol") != "ssh":
                self._show_speed_limits(db, chat_id, message_id)
                return
            try:
                value = al.validate_speed_mbps(parts[3])
            except Exception:
                self._show_speed_limit_account(db, chat_id, message_id, row["id"],
                                               note="⚠️ Invalid speed. Use 0 or 1 Mbps and above.")
                return
            try:
                result = al.edit_limits(db, "ssh", row["username"], speed_mbps=value)
            except Exception as exc:
                self._show_speed_limit_account(db, chat_id, message_id, row["id"],
                                               note=f"💙 Couldn't set the speed limit: {esc(str(exc))}")
                return
            speed_message = (f"{value:g} Mbps per device" if value else "Unlimited")
            note = f"✅ SSH speed limit set to {esc(speed_message)}."
            speed_info = (result or {}).get("speed") if isinstance(result, dict) else None
            if isinstance(speed_info, dict):
                detail = speed_info.get("error") or speed_info.get("tc_error")
                if detail:
                    note += f"\n⚠️ {esc(str(detail))}"
            bs.log_activity(db, f"tg:{user['tg_id']}", "bot.speed_limit",
                            f"ssh/{row['username']}={value:g}")
            self._show_speed_limit_account(db, chat_id, message_id, row["id"], note=note)
            return
        if len(parts) == 3 and parts[1] == "c":
            row = self._admin_account_row(db, parts[2])
            if not row or row.get("protocol") != "ssh":
                self._show_speed_limits(db, chat_id, message_id)
                return
            self._save_state(db, chat_id, {"flow": "admin_account_speed", "account_id": row["id"],
                                           "return_to": "spl"})
            kbps = int(row.get("rate_limit_kbps") or 0)
            current = f"{kbps / 1024:g} Mbps per device" if kbps else "Unlimited"
            self._show(chat_id, message_id,
                       f"<b>⚡ SSH speed limit</b>\n\n"
                       f"Account: <code>{esc(row['username'])}</code>\n"
                       f"Current: {esc(current)}\n\n"
                       "Type a speed in Mbps per device (for example: 5 or 2.5), "
                       "or type 0 / unlimited to remove the limit.\n"
                       "This limit applies to each device separately, not shared.",
                       markup=inline([[_btn("⬅️ Back", f"spl:a:{row['id']}")]]))
            return
        self._show_speed_limits(db, chat_id, message_id)

    def _handle_broadcast(self, db, chat_id, message_id, admin, data):
        from . import bot_store as bs
        if data == "bc":
            self._save_state(db, chat_id, {"flow": "broadcast", "step": "text"})
            self._show(chat_id, message_id,
                       "<b>📢 Broadcast</b>\n\nType the message you'd like to send ✍️",
                       markup=inline([[_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))
            return
        st = self._load_state(db, chat_id) or {}
        if st.get("flow") != "broadcast" or not (st.get("text") or "").strip():
            self._save_state(db, chat_id, {"flow": "broadcast", "step": "text"})
            self._show(chat_id, message_id,
                       "<b>📢 Broadcast</b>\n\nType the message you'd like to send ✍️",
                       markup=inline([[_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))
            return
        if data.startswith("ba:"):
            audience = data.split(":", 1)[1]
            if audience not in ("all", "active"):
                audience = "all"
            st["audience"] = audience
            st["step"] = "confirm"
            self._save_state(db, chat_id, st)
            count = len(self._broadcast_recipients(db, audience))
            who = "active users" if audience == "active" else "all users"
            self._show(chat_id, message_id,
                       f"<b>📢 Preview — sending to {count} {who}:</b>\n\n{esc(st['text'])}",
                       markup=inline([
                           [_btn("✅ Send now", "bd:go"), _btn("❌ Cancel", "bd:cancel")],
                           [_btn("⬅️ Back", "bc")],
                       ]))
            return
        if data == "bd:cancel":
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, "📢 Broadcast cancelled — nothing was sent 😊",
                       markup=inline([[_btn("🛡️ Admin Panel", "ap")]]))
            return
        if data == "bd:go":
            text = st.get("text") or ""
            audience = st.get("audience") or "all"
            recipients = self._broadcast_recipients(db, audience)
            self._save_state(db, chat_id, None)
            sent = failed = 0
            for u in recipients:
                try:
                    self._send(u["tg_id"], f"📢 Message from DEIZZEN\n\n{esc(text)}",
                               markup=inline([[_contact_btn("💬 Contact DEIZZEN")]]))
                    sent += 1
                except Exception as exc:
                    failed += 1
                    retry = getattr(exc, "retry_after", None)
                    if retry:
                        try:
                            time.sleep(min(int(retry), 60))
                        except Exception:
                            pass
                try:
                    bs.notify(db, u["tg_id"], "broadcast", f"📢 DEIZZEN: {text}")
                except Exception:
                    pass
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.broadcast", audience,
                            f"sent={sent} failed={failed}")
            self._show(chat_id, message_id,
                       f"<b>📢 Broadcast done! 🎉</b>\n\n✅ Sent: {sent}\n❌ Failed: {failed}",
                       markup=inline([[_btn("🛡️ Admin Panel", "ap"), _btn("🏠 Main Menu", "m:main")]]))
            return

    def _handle_broadcast_text(self, db, chat_id, message_id, admin, text):
        if not (text or "").strip():
            self._show(chat_id, message_id,
                       "<b>📢 Broadcast</b>\n\nType the message you'd like to send ✍️",
                       markup=inline([[_btn("⬅️ Back", "ap")]]))
            return
        st = {"flow": "broadcast", "step": "audience", "text": text}
        self._save_state(db, chat_id, st)
        self._show(chat_id, message_id,
                   f"<b>📢 Preview of your broadcast</b>\n\n{esc(text)}",
                   markup=inline([
                       [_btn("👥 All Users", "ba:all"), _btn("🟢 Active Only", "ba:active")],
                       [_btn("❌ Cancel", "bd:cancel")],
                   ]))

    def _show_alerts(self, db, chat_id, message_id):
        from . import bot_store as bs
        lines = ["<b>🔔 Alerts</b>", ""]
        pending = bs.pending_users(db)
        renewals = bs.list_pending_renewals(db)
        topups = bs.list_pending_topups(db)
        if pending:
            lines.append(f"📨 {len(pending)} access request(s) waiting")
        if renewals:
            lines.append(f"🔄 {len(renewals)} renewal request(s) waiting")
        if topups:
            lines.append(f"➕ {len(topups)} top-up request(s) waiting")
        try:
            from . import health
            for label, ok, detail in health.checks():
                if not ok and label in self.CORE_SERVICES:
                    lines.append(f"🔴 {esc(label)}: {esc(str(detail))}")
        except Exception:
            pass
        if len(lines) == 2:
            lines.append("🎉 All clear — nothing needs attention right now 😊")
        try:
            from . import server_alerts as sa
            _open = sa.get_state(db)
            if _open:
                lines.append(f"🚨 {len(_open)} server alert(s) open")
        except Exception:
            pass
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([[_btn("📨 Requests", "rq:0"), _btn("🔄 Renewals", "rn:0")],
                                  [_btn("🚨 Server Alerts", "sa:menu"),
                                   _btn("📊 Server Status", "sv")],
                                  [_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))

    def _show_activity_log(self, db, chat_id, message_id, page):
        total = db.conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
        pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(0, page), pages - 1)
        rows = db.conn.execute(
            "SELECT ts, actor, action, target, detail FROM operations ORDER BY id DESC LIMIT ? OFFSET ?",
            (PAGE_SIZE, page * PAGE_SIZE)).fetchall()
        lines = [f"<b>📜 Activity Log — {total} event(s)</b>", ""]
        for r in rows:
            lines.append(f"• {esc(str(r['ts'])[:16])} {esc(r['actor'])} — {esc(r['action'])} {esc(r['target'] or '')}")
        if not rows:
            lines.append("Nothing recorded yet 😊")
        nav = []
        if page > 0:
            nav.append(_btn("◀️ Prev", f"lg:{page - 1}"))
        if page < pages - 1:
            nav.append(_btn("▶️ Next", f"lg:{page + 1}"))
        buttons = []
        if nav:
            buttons.append(nav)
        buttons.append([_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(buttons))

    # -- torrent blocking (feature 5) ----------------------------------------
    def _show_torrent(self, db, chat_id, message_id, note=""):
        from . import torrent as tb
        tz = self._admin_tz_name(db)
        on = tb.is_on(db)
        today = tb.blocked_today(db, tz)
        top = tb.top_today(db, tz)
        lines = [f"<b>🛡️ TORRENT BLOCKING: {'ON' if on else 'OFF'}</b>", ""]
        if note:
            lines.append(note)
            lines.append("")
        lines.append(f"🚫 Blocked today: {today}")
        if top:
            lines.append(f"⚠️ Top account: {esc(top['username'])} ({int(top['count'])})")
        else:
            lines.append("✅ No attempts today")
        lines.append("")
        lines.append(tb.XRAY_NOTE if on else "ℹ️ Xray: blocking is OFF. Turn it on to block BitTorrent.")
        lines.append(tb.SSH_LIMIT_NOTE)
        btns = []
        if on:
            btns.append(_btn("🔴 Turn Off", "tb:off"))
        else:
            btns.append(_btn("🟢 Turn On", "tb:on"))
        if top and (top.get("status") or "active") == "active":
            btns.append(_btn(f"👤 Suspend {top['username'][:12]}", f"tb:sus:{top['account_id']}"))
        btns += [_btn("👤 Per-User View", "tb:list"), _btn("⬅️ Back", "ap")]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline([btns]))

    def _show_torrent_list(self, db, chat_id, message_id):
        from . import torrent as tb, snapshot as sn
        tz = self._admin_tz_name(db)
        rows = tb.list_accounts(db, tz)
        lines = ["<b>📋 TORRENT PER-USER VIEW</b>", ""]
        btns = []
        if not rows:
            lines.append("No attempts recorded yet 🎉")
        for r in rows:
            when = sn.short_admin_time(r.get("last_at"), tz) if r.get("last_at") else "never"
            status = (r.get("status") or "active")
            extra = "" if status == "active" else f" · {esc(status)}"
            lines.append(
                f"👤 {esc(r['username'])} ({esc(r['protocol'])}) · 🚫 {int(r['attempts'])} "
                f"attempts · today {int(r['today'])} · last {when}{extra}")
            btns.append(_btn(f"👤 {str(r['username'])[:12]} ({int(r['attempts'])})",
                             f"tb:u:{r['account_id']}"))
        btns += [_btn("⬅️ Back", "tb"), _btn("🏠 Main Menu", "m:main")]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline([btns]))

    def _show_torrent_user(self, db, chat_id, message_id, account_id, note=""):
        from . import torrent as tb, snapshot as sn
        tz = self._admin_tz_name(db)
        try:
            aid = int(account_id)
        except (TypeError, ValueError):
            self._show_torrent_list(db, chat_id, message_id)
            return
        info = tb.attempt_info(db, aid, tz)
        row = db.conn.execute(
            "SELECT id, username, protocol, status FROM accounts WHERE id=?", (aid,)).fetchone()
        if not row and not info.get("attempts"):
            self._show_torrent_list(db, chat_id, message_id)
            return
        name = row["username"] if row else info.get("username") or f"#{aid}"
        proto = ((row["protocol"] if row else info.get("protocol")) or "").upper()
        lines = [f"<b>👤 TORRENT USER: {esc(name)}</b>", ""]
        if note:
            lines.append(note)
            lines.append("")
        lines.append(f"🗂️ Protocol: {esc(proto)}"
                     + (f" · Status: {esc(row['status'])}" if row else ""))
        lines.append(f"🚫 Attempts: {int(info['attempts'])} (today: {int(info['today'])})")
        last = sn.short_admin_time(info["last_at"], tz) if info.get("last_at") else "never"
        warn = sn.short_admin_time(info["warned_at"], tz) if info.get("warned_at") else "never"
        lines.append(f"🕒 Last attempt: {last}")
        lines.append(f"⚠️ Warning sent: {warn}")
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([
                       [_btn("⚠️ Warn User", f"tb:warn:{aid}"), _btn("⛔ Suspend User", f"tb:sus:{aid}")],
                       [_btn("🧹 Clear Attempts", f"tb:clear:{aid}"), _btn("⬅️ Back", "tb:list")],
                   ]))

    def _handle_torrent_callback(self, db, chat_id, message_id, admin, data):
        from . import torrent as tb, bot_store as bs
        if data == "tb":
            self._save_state(db, chat_id, None)
            self._show_torrent(db, chat_id, message_id)
            return
        if data in ("tb:on", "tb:off"):
            want = data == "tb:on"
            try:
                res = tb.set_blocking(db, want)
                bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.torrent_block",
                                "on" if want else "off")
                note = ("✅ Blocking is ON — Xray now blocks BitTorrent."
                        if want else "✅ Blocking is OFF — Xray rules were removed.")
            except Exception as exc:
                note = f"💙 Could not change Torrent blocking: {esc(str(exc))}"
            self._show_torrent(db, chat_id, message_id, note=note)
            return
        if data == "tb:list":
            self._show_torrent_list(db, chat_id, message_id)
            return
        if data.startswith("tb:u:"):
            self._show_torrent_user(db, chat_id, message_id, data.split(":", 2)[2])
            return
        if data.startswith("tb:sus:"):
            rest = data[len("tb:sus:"):]
            confirm = rest.endswith(":yes")
            aid_raw = rest[:-4] if confirm else rest
            try:
                aid = int(aid_raw)
            except ValueError:
                self._show_torrent_list(db, chat_id, message_id)
                return
            row = db.conn.execute(
                "SELECT id, username, protocol, status FROM accounts WHERE id=?",
                (aid,)).fetchone()
            if not row:
                self._show_torrent_list(db, chat_id, message_id)
                return
            if (row["status"] or "") != "active":
                self._show_torrent_user(db, chat_id, message_id, aid,
                                        note="⚠️ This account is not active.")
                return
            name = row["username"]
            if not confirm:
                self._show(chat_id, message_id,
                           f"<b>⚠️ SUSPEND {esc(name.upper())}?</b>\n\n"
                           "This turns off the account. It is reversible and adds no days.",
                           markup=inline([
                               [_btn("✅ Yes, suspend", f"tb:sus:{aid}:yes"),
                                _btn("❌ Cancel", f"tb:u:{aid}")],
                           ]))
                return
            from . import account_limits as al
            try:
                if row["protocol"] == "ssh":
                    al.turn_off_ssh(db, name)
                else:
                    al.set_xray_account_enabled(db, row["protocol"], name, False)
                bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.torrent_suspend", name,
                                row["protocol"])
                note = "⛔ Account suspended. It is reversible from Accounts; no days were added."
            except Exception as exc:
                note = f"💙 Suspend failed: {esc(str(exc))}"
            self._show_torrent_user(db, chat_id, message_id, aid, note=note)
            return
        if data.startswith("tb:warn:"):
            try:
                aid = int(data.split(":", 2)[2])
            except ValueError:
                self._show_torrent_list(db, chat_id, message_id)
                return
            row = db.conn.execute(
                "SELECT id, username, protocol, status FROM accounts WHERE id=?",
                (aid,)).fetchone()
            if not row:
                self._show_torrent_list(db, chat_id, message_id)
                return
            own = db.conn.execute(
                "SELECT tg_id FROM bot_ownership WHERE account_id=?", (aid,)).fetchone()
            warning = "⚠️ Torrenting isn't allowed. Repeated attempts may suspend your account."
            if not own:
                note = "⚠️ No Telegram user is linked to this account."
            else:
                try:
                    self._send(int(own["tg_id"]), warning)
                    tb.mark_warned(db, aid)
                    bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.torrent_warn",
                                    row["username"])
                    note = "✅ Warning sent to the account owner."
                except Exception:
                    note = "💙 Could not send the warning."
            self._show_torrent_user(db, chat_id, message_id, aid, note=note)
            return
        if data.startswith("tb:clear:"):
            try:
                aid = int(data.split(":", 2)[2])
            except ValueError:
                self._show_torrent_list(db, chat_id, message_id)
                return
            tb.clear_account(db, aid)
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.torrent_clear", str(aid))
            self._show_torrent_user(db, chat_id, message_id, aid,
                                    note="🧹 Attempts cleared.")
            return
        self._show_torrent(db, chat_id, message_id)

    def _tick_torrent(self, now=None):
        from . import torrent as tb
        db = self._db()
        try:
            if not tb.is_on(db):
                return None
            return tb.scan_ssh_attempts(db, now=now, tz_name=self._admin_tz_name(db))
        except Exception as exc:
            print(f"telegram torrent tick error: {exc!r}", file=sys.stderr, flush=True)
            return None
        finally:
            db.close()

    def _startup_torrent(self):
        from . import torrent as tb
        db = self._db()
        try:
            res = tb.ensure_applied(db)
            if isinstance(res, dict) and res.get("ok") is False:
                print(f"torrent block apply error: {res.get('error')}",
                      file=sys.stderr, flush=True)
        except Exception as exc:
            print(f"torrent startup error: {exc!r}", file=sys.stderr, flush=True)
        finally:
            db.close()

    # -- referrals (feature 6) ------------------------------------------------
    def _bot_username(self):
        cached = getattr(self, "_username_cache", "")
        if cached:
            return cached
        uname = str(self._cfg("BOT_USERNAME", "") or "").strip().lstrip("@")
        if not uname:
            fn = getattr(self.api, "_call", None)
            if callable(fn):
                try:
                    res = fn("getMe", {})
                    uname = str(((res or {}).get("result") or {}).get("username") or "").strip()
                except Exception:
                    uname = ""
        if uname:
            self._username_cache = uname
        return uname

    def _show_invite(self, db, chat_id, message_id, user, note=""):
        from . import referrals as rf
        tg = int(user["tg_id"])
        stats = rf.user_stats(db, tg)
        uname = self._bot_username()
        link = rf.link_for(tg, uname)
        txt = rf.invite_text(user.get("first_name"), tg, uname, stats,
                             rf.reward_days(db), on=rf.is_on(db))
        if note:
            txt = f"{note}\n\n{txt}"
        markup = inline([
            [_btn("📤 Share Link", url=rf.share_url(link)), _btn("⬅️ Back", "up")],
        ])
        self._show(chat_id, message_id, txt, markup=markup)

    def _show_referrals_admin(self, db, chat_id, message_id, note=""):
        from . import referrals as rf
        on = rf.is_on(db)
        days = rf.reward_days(db)
        tot = rf.totals(db)
        lines = ["<b>🎁 REFERRALS</b>", ""]
        if note:
            lines += [note, ""]
        lines += [
            f"{'🟢' if on else '🔴'} Referrals: {'ON' if on else 'OFF'}",
            f"🎁 Reward: {days} free days",
            f"👥 Invited: {tot['invited']} | ✅ Paid: {tot['paid']}",
            f"🏆 Days earned: {tot['days']}",
        ]
        top = rf.top_referrers(db, limit=1)
        if top:
            t = top[0]
            lines.append(f"🥇 Top referrer: {esc(t['name'])} "
                         f"({int(t['paid'])} paid, {int(t['days'])} days)")
        else:
            lines.append("🥇 Top referrer: none yet")
        markup = inline([
            [_btn("✏️ Change Days", "rf:days"),
             _btn("🔴 Turn Off" if on else "🟢 Turn On", "rf:off" if on else "rf:on")],
            [_btn("🏆 Top Referrers", "rf:top"), _btn("⬅️ Back", "ap")],
        ])
        self._show(chat_id, message_id, "\n".join(lines), markup=markup)

    def _show_referral_top(self, db, chat_id, message_id):
        from . import referrals as rf
        rows = rf.top_referrers(db, limit=10)
        lines = ["<b>🏆 TOP REFERRERS</b>", ""]
        if not rows:
            lines.append("No referrals yet. Share the INVITE A FRIEND link to start. 🚀")
        else:
            for i, r in enumerate(rows, 1):
                lines.append(
                    f"{i}. {esc(r['name'])} — 👥 {int(r['invited'])} invited | "
                    f"✅ {int(r['paid'])} paid | 🏆 {int(r['days'])} days")
        markup = inline([[_btn("⬅️ Back", "rf"), _btn("🏠 Main Menu", "m:main")]])
        self._show(chat_id, message_id, "\n".join(lines), markup=markup)

    def _handle_referrals_admin_callback(self, db, chat_id, message_id, admin, data):
        from . import referrals as rf
        from . import bot_store as bs
        if data in ("rf", "rf:menu"):
            self._show_referrals_admin(db, chat_id, message_id)
            return
        if data in ("rf:on", "rf:off"):
            on = data == "rf:on"
            rf.set_on(db, on)
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.referral_toggle",
                            "on" if on else "off")
            note = "✅ Referrals are ON." if on else "⏸️ Referrals are OFF. No rewards are given."
            self._show_referrals_admin(db, chat_id, message_id, note=note)
            return
        if data == "rf:days":
            self._save_state(db, chat_id, {"flow": "ref_days"})
            self._show(chat_id, message_id,
                       "<b>✏️ REFERRAL REWARD DAYS</b>\n\n"
                       "Send the free days a referrer earns for one paying friend (1–30). "
                       "Example: 3",
                       markup=inline([[_btn("⬅️ Back", "rf")]]))
            return
        if data == "rf:top":
            self._show_referral_top(db, chat_id, message_id)
            return
        self._show_referrals_admin(db, chat_id, message_id)

    def _handle_ref_days_text(self, db, chat_id, message_id, user, text):
        from . import referrals as rf
        from . import bot_store as bs
        if not self._is_owner(user["tg_id"]):
            self._save_state(db, chat_id, None)
            self._route_home(db, chat_id, message_id, user, False)
            return
        try:
            days = int(str(text).strip())
        except (TypeError, ValueError):
            days = 0
        if days < 1 or days > rf.MAX_DAYS:
            self._show(chat_id, message_id,
                       "<b>✏️ REFERRAL REWARD DAYS</b>\n\n"
                       "⚠️ Send a whole number from 1 to 30. Example: 3",
                       markup=inline([[_btn("⬅️ Back", "rf")]]))
            return
        rf.set_reward_days(db, days)
        self._save_state(db, chat_id, None)
        bs.log_activity(db, f"tg:{user['tg_id']}", "bot.referral_days", str(days))
        self._show_referrals_admin(db, chat_id, message_id,
                                   note=f"✅ Reward set to {days} free days.")

    # -- sales dashboard (feature 4) -----------------------------------------
    def _sales_user_label(self, r):
        name = r.get("first_name") or "User"
        uname = (r.get("username") or "").strip()
        return f"{name} (@{uname})" if uname else name

    def _sales_row_line(self, r, tz):
        from . import sales as sl, snapshot as sn
        when = sn.short_admin_time(r.get("granted_at"), tz)
        return (f"🧾 {when} · {esc(self._sales_user_label(r))} · "
                f"{esc(r.get('plan_label') or '')} · {sl.money(r.get('amount'))}")

    def _show_sales(self, db, chat_id, message_id):
        from . import sales as sl
        t = sl.totals(db, self._admin_tz_name(db))
        text = ("<b>💰 SALES</b>\n"
                f"📅 Today: {sl.money(t['today'])}\n"
                f"🗓️ This month: {sl.money(t['month'])}\n"
                f"👥 Active subscribers: {t['active']}\n"
                f"⏰ Expiring in 3 days: {t['expiring']}")
        self._show(chat_id, message_id, text,
                   markup=inline([[_btn("🧾 History", "sl:h"), _btn("⏰ Expiring", "sl:e")],
                                  [_btn("⬅️ Back", "ap")]]))

    def _show_sales_history(self, db, chat_id, message_id, page=0):
        from . import sales as sl
        tz = self._admin_tz_name(db)
        h = sl.history(db, tz, page=page)
        lines = ["<b>🧾 SALES HISTORY</b>", ""]
        if not h["rows"]:
            lines.append("No approved payments yet 💰")
        for r in h["rows"]:
            lines.append(self._sales_row_line(r, tz))
        if h["total"]:
            lines.append("")
            lines.append(f"📄 Page {h['page'] + 1}/{h['pages']} · {h['total']} payments")
        btns = []
        if h["pages"] > 1:
            if h["page"] > 0:
                btns.append(_btn("◀️ Prev", f"sl:h:{h['page'] - 1}"))
            if h["page"] < h["pages"] - 1:
                btns.append(_btn("▶️ Next", f"sl:h:{h['page'] + 1}"))
        btns += [_btn("🔎 Search", "sl:s"), _btn("📅 By Month", "sl:m"),
                 _btn("⬇️ Export CSV", "sl:csv"),
                 _btn("⬅️ Back", "sl"), _btn("🏠 Main Menu", "m:main")]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline([btns]))

    def _show_sales_search_prompt(self, db, chat_id, message_id):
        self._save_state(db, chat_id, {"flow": "sales_search"})
        self._show(chat_id, message_id,
                   "<b>🔎 SEARCH SALES</b>\n\n"
                   "Type a name, username, Telegram ID, plan or payment code.",
                   markup=inline([[_btn("⬅️ Back", "sl:h")]]))

    def _handle_sales_search_text(self, db, chat_id, message_id, user, text):
        from . import sales as sl
        tz = self._admin_tz_name(db)
        q = (text or "").strip()
        if not q:
            self._show(chat_id, message_id,
                       "<b>🔎 SEARCH SALES</b>\n\n"
                       "Please type a name, username, ID, plan or code.",
                       markup=inline([[_btn("⬅️ Back", "sl:h")]]))
            return
        res = sl.history(db, tz, search=q, per_page=10)
        lines = ["<b>🔎 SALES SEARCH</b>", "",
                 f"🔎 Search: {esc(q)} · {res['total']} found", ""]
        if not res["rows"]:
            lines.append("No matching approved payments.")
        for r in res["rows"]:
            lines.append(self._sales_row_line(r, tz))
        self._save_state(db, chat_id, None)
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([[_btn("🔎 Search Again", "sl:s"), _btn("📅 By Month", "sl:m")],
                                  [_btn("⬅️ Back", "sl:h"), _btn("🏠 Main Menu", "m:main")]]))

    def _show_sales_months(self, db, chat_id, message_id):
        from . import sales as sl
        tz = self._admin_tz_name(db)
        months = sl.months(db, tz)
        lines = ["<b>📅 SALES BY MONTH</b>", ""]
        btns = []
        if not months:
            lines.append("No approved payments yet 💰")
        for m in months:
            lines.append(f"🗓️ {m['label']}: {sl.money(m['total'])} ({m['count']} payments)")
            btns.append(_btn(f"📅 {m['label']} — {sl.money(m['total'])}", f"sl:mo:{m['month']}"))
        btns += [_btn("⬅️ Back", "sl:h"), _btn("🏠 Main Menu", "m:main")]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline([btns]))

    def _show_sales_month(self, db, chat_id, message_id, month, page=0):
        from . import sales as sl
        tz = self._admin_tz_name(db)
        if not sl.month_bounds_for(month, tz):
            self._show_sales_months(db, chat_id, message_id)
            return
        info = sl.month_info(db, month, tz)
        h = sl.history(db, tz, month=month, page=page, per_page=8)
        lines = [f"<b>🗓️ {esc(info['label'])}</b>", "",
                 f"💰 Total: {sl.money(info['total'])} · {info['count']} payments", ""]
        if not h["rows"]:
            lines.append("No approved payments in this month.")
        for r in h["rows"]:
            lines.append(self._sales_row_line(r, tz))
        if h["pages"] > 1:
            lines.append("")
            lines.append(f"📄 Page {h['page'] + 1}/{h['pages']}")
        btns = []
        if h["pages"] > 1:
            if h["page"] > 0:
                btns.append(_btn("◀️ Prev", f"sl:mo:{month}:{h['page'] - 1}"))
            if h["page"] < h["pages"] - 1:
                btns.append(_btn("▶️ Next", f"sl:mo:{month}:{h['page'] + 1}"))
        btns += [_btn("⬇️ Export CSV", f"sl:csv:{month}"), _btn("⬅️ Back", "sl:m"),
                 _btn("🏠 Main Menu", "m:main")]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline([btns]))

    def _export_sales_csv(self, db, chat_id, message_id, month=None):
        from . import sales as sl, bot_store as bs
        tz = self._admin_tz_name(db)
        name = sl.csv_filename(month)
        sent = False
        try:
            raw = sl.csv_bytes(db, tz, month=month)
            self.api.send_document(int(self.admin_id), name, raw,
                                   caption="💰 Sales export — approved payments only.")
            sent = True
        except Exception:
            sent = False
        bs.log_activity(db, f"tg:{self.admin_id}", "bot.sales_csv", name,
                        "sent" if sent else "failed")
        back = f"sl:mo:{month}" if month else "sl:h"
        if sent:
            text = f"<b>✅ CSV EXPORT SENT</b>\n\n📄 {esc(name)}\n👤 Sent only to you."
        else:
            text = "<b>💙 CSV EXPORT FAILED</b>\n\nCould not send the file to Telegram."
        self._show(chat_id, message_id, text,
                   markup=inline([[_btn("⬅️ Back", back), _btn("🏠 Main Menu", "m:main")]]))

    def _show_sales_expiring(self, db, chat_id, message_id):
        from . import sales as sl, snapshot as sn
        tz = self._admin_tz_name(db)
        rows = sl.expiring(db, tz, days=3)
        lines = ["<b>⏰ EXPIRING IN 3 DAYS</b>", ""]
        btns = []
        if not rows:
            lines.append("🎉 No subscribers expiring in the next 3 days.")
        for r in rows:
            name = (r.get("first_name") or "User")[:12]
            when = sn.short_admin_time(r.get("expires_at"), tz)
            lines.append(f"👤 {esc(self._sales_user_label(r))} · "
                         f"{esc(r.get('plan_label') or '')} · {esc(when)} · "
                         f"{int(r['days_left'])}d left")
            btns += [_btn(f"🔔 Remind {name}", f"sl:rem:{r['sub_id']}"),
                     _btn(f"💬 Message {name}", f"sl:msg:{r['sub_id']}")]
        btns += [_btn("⬅️ Back", "sl"), _btn("🏠 Main Menu", "m:main")]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline([btns]))

    def _sales_remind(self, db, chat_id, message_id, admin, sub_id):
        from . import sales as sl, bot_store as bs, paid_flow as pf, snapshot as sn
        tz = self._admin_tz_name(db)
        try:
            sub = pf.get_subscription_by_id(db, int(sub_id))
        except (TypeError, ValueError):
            sub = None
        user = bs.get_user(db, int(sub["tg_id"])) if sub else None
        if not sub or not user or (sub.get("status") or "") != "active":
            self._show(chat_id, message_id,
                       "<b>⚠️ NOT ACTIVE</b>\n\nThis subscription is not active any more.",
                       markup=inline([[_btn("⬅️ Back", "sl:e"), _btn("🏠 Main Menu", "m:main")]]))
            return
        name = user.get("first_name") or "there"
        exp = sl._parse(sub.get("expires_at"))
        secs = (exp - datetime.now(timezone.utc)).total_seconds() if exp else 0
        days = max(0, int((secs + 86399) // 86400))
        when = sn.short_admin_time(sub.get("expires_at"), tz)
        text = ("<b>⏰ YOUR PLAN ENDS SOON</b>\n\n"
                f"👋 Hi {esc(name)}, your {esc(sub.get('plan_label') or 'plan')} plan ends in "
                f"{days} {'day' if days == 1 else 'days'} ({esc(when)}).\n"
                "Tap Renew Now to stay connected 🌍")
        try:
            self._send(int(user["tg_id"]), text, markup=paid_12h_markup())
            sent = True
        except Exception:
            sent = False
        bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.sales_remind", str(sub_id),
                        "sent" if sent else "failed")
        if sent:
            out = f"<b>🔔 REMINDER SENT</b>\n\n✅ Reminder sent to {esc(name)}."
        else:
            out = f"<b>💙 REMINDER FAILED</b>\n\nCould not message {esc(name)}."
        self._show(chat_id, message_id, out,
                   markup=inline([[_btn("⬅️ Back", "sl:e"), _btn("🏠 Main Menu", "m:main")]]))

    def _sales_msg_prompt(self, db, chat_id, message_id, admin, sub_id):
        from . import bot_store as bs, paid_flow as pf
        try:
            sub = pf.get_subscription_by_id(db, int(sub_id))
        except (TypeError, ValueError):
            sub = None
        user = bs.get_user(db, int(sub["tg_id"])) if sub else None
        if not sub or not user:
            self._show(chat_id, message_id, "<b>⚠️ NOT FOUND</b>",
                       markup=inline([[_btn("⬅️ Back", "sl:e")]]))
            return
        self._save_state(db, chat_id, {"flow": "sales_msg", "sub_id": int(sub["id"])})
        name = user.get("first_name") or "User"
        self._show(chat_id, message_id,
                   f"<b>💬 MESSAGE TO {esc(name)}</b>\n\nType the message you want to send:",
                   markup=inline([[_btn("⬅️ Back", "sl:e")]]))

    def _handle_sales_msg_text(self, db, chat_id, message_id, user, st, text):
        from . import bot_store as bs, paid_flow as pf
        body = (text or "").strip()
        if not body:
            self._show(chat_id, message_id,
                       "<b>💬 MESSAGE</b>\n\nPlease type the message text.",
                       markup=inline([[_btn("⬅️ Back", "sl:e")]]))
            return
        try:
            sub = pf.get_subscription_by_id(db, int(st.get("sub_id") or 0))
        except (TypeError, ValueError):
            sub = None
        target = bs.get_user(db, int(sub["tg_id"])) if sub else None
        if not sub or not target:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, "<b>⚠️ NOT FOUND</b>",
                       markup=inline([[_btn("⬅️ Back", "sl:e")]]))
            return
        name = target.get("first_name") or "there"
        try:
            self._send(int(target["tg_id"]),
                       f"<b>📩 MESSAGE FROM DEIZZEN</b>\n\n{esc(body)}",
                       markup=inline([[_btn("💳 View Plans", "py"),
                                      _btn("📞 Contact Admin", "ct:0:main")]]))
            sent = True
        except Exception:
            sent = False
        bs.log_activity(db, f"tg:{user['tg_id']}", "bot.sales_message", str(sub["id"]),
                        "sent" if sent else "failed")
        self._save_state(db, chat_id, None)
        if sent:
            out = f"<b>✅ MESSAGE SENT</b>\n\n✅ Message sent to {esc(name)}."
        else:
            out = f"<b>💙 MESSAGE FAILED</b>\n\nCould not message {esc(name)}."
        self._show(chat_id, message_id, out,
                   markup=inline([[_btn("⬅️ Back", "sl:e"), _btn("🏠 Main Menu", "m:main")]]))

    def _handle_sales_callback(self, db, chat_id, message_id, admin, data):
        if data == "sl":
            self._save_state(db, chat_id, None)
            self._show_sales(db, chat_id, message_id)
            return
        if data == "sl:h" or data.startswith("sl:h:"):
            page = 0
            if data.startswith("sl:h:"):
                try:
                    page = int(data.split(":", 2)[2])
                except ValueError:
                    page = 0
            self._save_state(db, chat_id, None)
            self._show_sales_history(db, chat_id, message_id, page)
            return
        if data == "sl:s":
            self._show_sales_search_prompt(db, chat_id, message_id)
            return
        if data == "sl:m":
            self._save_state(db, chat_id, None)
            self._show_sales_months(db, chat_id, message_id)
            return
        if data.startswith("sl:mo:"):
            parts = data.split(":")
            month = parts[2] if len(parts) > 2 else ""
            page = 0
            if len(parts) > 3:
                try:
                    page = int(parts[3])
                except ValueError:
                    page = 0
            self._show_sales_month(db, chat_id, message_id, month, page)
            return
        if data == "sl:csv":
            self._export_sales_csv(db, chat_id, message_id)
            return
        if data.startswith("sl:csv:"):
            self._export_sales_csv(db, chat_id, message_id, data.split(":", 2)[2])
            return
        if data == "sl:e":
            self._save_state(db, chat_id, None)
            self._show_sales_expiring(db, chat_id, message_id)
            return
        if data.startswith("sl:rem:"):
            self._sales_remind(db, chat_id, message_id, admin, data.split(":", 2)[2])
            return
        if data.startswith("sl:msg:"):
            self._sales_msg_prompt(db, chat_id, message_id, admin, data.split(":", 2)[2])
            return
        self._show_sales(db, chat_id, message_id)

    # -- server alerts (feature 3) -------------------------------------------
    def _tick_service_alerts(self, now=None):
        from . import server_alerts as sa
        db = self._db()
        try:
            def _send_alert(text, markup=None):
                self._send(int(self.admin_id), text, markup=markup)
            sa.tick(db, _send_alert, tz_name=self._admin_tz_name(db), now=now)
        except Exception as exc:
            print(f"telegram alert tick error: {exc!r}", file=sys.stderr, flush=True)
        finally:
            db.close()

    def _show_alert_menu(self, db, chat_id, message_id, note=""):
        from . import server_alerts as sa, snapshot as sn, vps_expiry as vx
        tz = self._admin_tz_name(db)
        state = sa.get_state(db)
        lines = ["<b>🚨 SERVER ALERTS</b>", ""]
        if note:
            lines.append(note)
            lines.append("")
        rows = []
        if state:
            lines.append(f"🔴 {len(state)} problem{'s' if len(state) != 1 else ''} open:")
            for aid, info in state.items():
                label = info.get("label") or sa.unit_label(aid)
                since = sn.short_admin_time(info.get("since"), tz)
                lines.append(f"❌ {esc(label)} — since {since}")
                if sa.restart_unit(aid):
                    rows.append([_btn(f"🔄 Restart {label}", f"sa:restart:{aid}")])
        else:
            lines.append("🟢 All OK — no problems right now 😊")
        muted = sa.mute_until(db)
        if muted and muted > datetime.now(timezone.utc):
            lines.append(f"🔇 Muted until {muted.astimezone(vx._zone(tz)).strftime('%H:%M')} ({esc(tz)})")
        rows.append([_btn("⚙️ Settings", "sa:set"), _btn("📜 History", "sa:hist")])
        rows.append([_btn("📊 Server Status", "sv"), _btn("⬅️ Back", "alrt")])
        rows.append([_btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _show_server_alert_settings(self, db, chat_id, message_id, note=""):
        from . import server_alerts as sa, vps_expiry as vx
        tz = self._admin_tz_name(db)
        st = sa.get_settings(db)
        lines = ["<b>⚙️ ALERT SETTINGS</b>", ""]
        if note:
            lines.append(note)
            lines.append("")
        muted = sa.mute_until(db)
        if muted and muted > datetime.now(timezone.utc):
            lines.append(f"🔇 Muted until {muted.astimezone(vx._zone(tz)).strftime('%H:%M')} ({esc(tz)})")
        else:
            lines.append("🔔 Mute: off")
        lines.append(f"📦 Disk alert level: {st['disk_pct']}%")
        lines.append("")
        lines.append("⚠️ A dead VPS cannot send alerts. Check the server from outside too.")
        tog = st["toggles"]

        def _tbtn(key, label):
            on = tog.get(key, True)
            return _btn(f"{'🔔' if on else '🔕'} {label}: {'ON' if on else 'OFF'}", f"sa:t:{key}")

        rows = [
            [_tbtn("ssh", "SSH"), _tbtn("xray", "Xray")],
            [_tbtn("nginx", "Nginx"), _tbtn("helper", "Helper services")],
            [_tbtn("disk", "Disk"), _tbtn("cert", "Certificate")],
            [_tbtn("backup", "Backup"), _btn("✏️ Disk Level", "sa:disk")],
            [_btn("🔇 Mute 1 Hour", "sa:mute"), _btn("📜 History", "sa:hist")],
            [_btn("⬅️ Back", "sa:menu"), _btn("🏠 Main Menu", "m:main")],
        ]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _show_alert_history(self, db, chat_id, message_id):
        from . import server_alerts as sa, snapshot as sn
        tz = self._admin_tz_name(db)
        rows = sa.history(db, 10)
        lines = ["<b>📜 ALERT HISTORY</b>", ""]
        if not rows:
            lines.append("No alerts yet — all quiet 🎉")
        icons = {"down": "❌", "reminder": "🔁", "recovered": "✅"}
        words = {"down": "down", "reminder": "still down (reminder)", "recovered": "recovered"}
        for r in rows:
            lines.append(
                f"{icons.get(r['event'], '•')} {esc(r['label'])} — "
                f"{words.get(r['event'], r['event'])} · {sn.short_admin_time(r['ts'], tz)}")
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([[_btn("⬅️ Back", "sa:set"), _btn("🏠 Main Menu", "m:main")]]))

    def _handle_server_alert_callback(self, db, chat_id, message_id, admin, data):
        from . import server_alerts as sa, bot_store as bs
        if data in ("sa", "sa:menu"):
            self._save_state(db, chat_id, None)
            self._show_alert_menu(db, chat_id, message_id)
            return
        if data == "sa:set":
            self._save_state(db, chat_id, None)
            self._show_server_alert_settings(db, chat_id, message_id)
            return
        if data.startswith("sa:t:"):
            key = data.split(":", 2)[2]
            toggles = sa.get_settings(db)["toggles"]
            if key in toggles:
                cur = toggles.get(key, True)
                sa.set_toggle(db, key, not cur)
                bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.alert_toggle",
                                f"{key}={'off' if cur else 'on'}")
            self._show_server_alert_settings(db, chat_id, message_id)
            return
        if data == "sa:disk":
            self._save_state(db, chat_id, {"flow": "alert_disk"})
            self._show(chat_id, message_id,
                       "<b>✏️ DISK ALERT LEVEL</b>\n\n"
                       "Type the disk % level (a number from 50 to 99), for example 85.",
                       markup=inline([[_btn("⬅️ Back", "sa:set")]]))
            return
        if data == "sa:mute":
            from . import vps_expiry as vx
            until = sa.mute(db, 1)
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.alert_mute", "1h")
            until_txt = until.astimezone(vx._zone(self._admin_tz_name(db))).strftime("%H:%M")
            self._show_server_alert_settings(db, chat_id, message_id,
                                      note=f"🔇 Muted for 1 hour (until {until_txt}).")
            return
        if data == "sa:hist":
            self._show_alert_history(db, chat_id, message_id)
            return
        if data.startswith("sa:restart:"):
            rest = data[len("sa:restart:"):]
            confirm = rest.endswith(":yes")
            aid = rest[:-4] if confirm else rest
            unit = sa.restart_unit(aid)
            if not unit:
                self._show_alert_menu(db, chat_id, message_id)
                return
            label = sa.unit_label(aid)
            if not confirm:
                self._show(chat_id, message_id,
                           f"<b>⚠️ RESTART {esc(label.upper())}?</b>\n\n"
                           f"This restarts {esc(label)} for everyone for a few seconds.",
                           markup=inline([
                               [_btn("✅ Yes, restart", f"sa:restart:{aid}:yes"),
                                _btn("❌ Cancel", "sa:menu")],
                           ]))
                return
            rc, out, err = sa.restart_service(unit)
            if rc == 0:
                bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.alert_restart", unit, "ok")
                self._show(chat_id, message_id,
                           f"<b>🔄 RESTARTED</b>\n\n✅ {esc(label)} was restarted.",
                           markup=inline([[_btn("📊 Server Status", "sv"),
                                          _btn("⬅️ Back", "sa:menu")]]))
            else:
                bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.alert_restart", unit, "failed")
                self._show(chat_id, message_id,
                           f"<b>⚠️ RESTART FAILED</b>\n\n{esc(label)}: "
                           f"{esc(err or out or 'unknown error')}",
                           markup=inline([[_btn("📊 Server Status", "sv"),
                                          _btn("⬅️ Back", "sa:menu")]]))
            return
        self._show_alert_menu(db, chat_id, message_id)

    def _handle_alert_disk_text(self, db, chat_id, message_id, user, text):
        from . import server_alerts as sa, bot_store as bs
        raw = (text or "").strip()
        if not re.match(r"^\d{1,2}$", raw) or not (sa.DISK_MIN <= int(raw) <= sa.DISK_MAX):
            self._show(chat_id, message_id,
                       "<b>✏️ DISK ALERT LEVEL</b>\n\n"
                       "Please type a number from 50 to 99, for example 85.",
                       markup=inline([[_btn("⬅️ Back", "sa:set")]]))
            return
        sa.set_disk_pct(db, int(raw))
        bs.log_activity(db, f"tg:{user['tg_id']}", "bot.alert_disk_level", raw)
        self._save_state(db, chat_id, None)
        self._show_server_alert_settings(db, chat_id, message_id,
                                  note=f"✅ Disk alert level saved: {int(raw)}%")

    # -- VPS expiry (feature 2) ----------------------------------------------
    def _show_vps_expiry(self, db, chat_id, message_id, note=""):
        from . import vps_expiry as vx
        iso = vx.get_expiry()
        text = vx.screen_text(iso, self._admin_tz_name(db))
        if note:
            text = note + "\n\n" + text
        markup = inline([
            [_btn("✏️ Set Date", "vx:date"), _btn("➕ Add 1 Month", "vx:add")],
            [_btn("⬅️ Back", "ap")],
        ])
        self._show(chat_id, message_id, text, markup=markup)

    def _vps_reminder_markup(self):
        return inline([[_btn("✅ I've Renewed", "vx:renew"), _btn("⏰ Remind Later", "vx:later")]])

    def _tick_vps_expiry(self, now=None):
        from . import vps_expiry as vx, bot_store as bs, snapshot as sn
        db = self._db()
        try:
            tz = self._admin_tz_name(db)
            iso = vx.get_expiry()
            if iso:
                due = vx.reminder_due(db, iso, tz, now=now)
                if not due:
                    return None
                text = vx.reminder_text(iso, due["days"], db, tz, now=now)
                self._send(int(self.admin_id), text, markup=self._vps_reminder_markup())
                vx.mark_reminded(db, due["key"])
                return due
            # No date set: ask once a day (only after the bot has data).
            others = db.conn.execute(
                "SELECT COUNT(*) FROM bot_users WHERE tg_id != ?",
                (int(self.admin_id),)).fetchone()[0]
            if sn.counts(db)["accounts"] == 0 and int(others) == 0:
                return None
            if not vx.no_date_due(db, tz, now=now):
                return None
            self._send(int(self.admin_id), vx.nodate_text(),
                       markup=inline([[_btn("✏️ Set Date", "vx:date"),
                                      _btn("⏰ Remind Later", "vx:later")]]))
            vx.mark_nodate(db, tz, now=now)
            return {"no_date": True}
        finally:
            db.close()

    def _handle_vps_callback(self, db, chat_id, message_id, admin, data):
        from . import vps_expiry as vx, bot_store as bs
        tz = self._admin_tz_name(db)
        if data in ("vx", "vx:back"):
            self._save_state(db, chat_id, None)
            self._show_vps_expiry(db, chat_id, message_id)
            return
        if data in ("vx:date", "vx:renew", "vx:change"):
            mode = "renew" if data == "vx:renew" else "set"
            self._save_state(db, chat_id, {"flow": "vps_date", "mode": mode})
            title = "🔄 RENEW VPS" if mode == "renew" else "✏️ SET VPS EXPIRY DATE"
            self._show(chat_id, message_id,
                       f"<b>{title}</b>\n\n"
                       "Type the date as DD/MM/YYYY, for example 27/01/2027.\n"
                       f"Your time zone: <code>{esc(tz)}</code>",
                       markup=inline([[_btn("⬅️ Back", "vx")]]))
            return
        if data == "vx:add":
            try:
                new_iso = vx.add_one_month_to_expiry(today=vx.today_local(tz))
            except Exception as exc:
                self._show(chat_id, message_id, f"💙 Could not add a month: {esc(str(exc))}",
                           markup=inline([[_btn("⬅️ Back", "vx")]]))
                return
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.vps_add_month", new_iso)
            self._save_state(db, chat_id, None)
            self._show_vps_expiry(db, chat_id, message_id,
                                  note=f"✅ 1 month added — new date: {vx.format_short(new_iso)}")
            return
        if data == "vx:save":
            st = self._load_state(db, chat_id) or {}
            pending = st.get("pending") or ""
            if st.get("flow") != "vps_date" or not vx.parse_iso(pending):
                self._save_state(db, chat_id, None)
                self._show_vps_expiry(db, chat_id, message_id)
                return
            new_iso = vx.set_expiry(pending)
            mode = st.get("mode") or "set"
            self._save_state(db, chat_id, None)
            bs.log_activity(db, f"tg:{admin['tg_id']}",
                            "bot.vps_renewed" if mode == "renew" else "bot.vps_date",
                            new_iso)
            self._show_vps_expiry(db, chat_id, message_id,
                                  note=f"✅ Saved — VPS expires: {vx.format_short(new_iso)}")
            return
        if data == "vx:later":
            vx.snooze(db)
            self._show(chat_id, message_id,
                       "<b>⏰ REMINDER SNOOZED</b>\n\n"
                       "OK, I will remind you again in a few hours.",
                       markup=inline([[_btn("🖥️ VPS Expiry", "vx"), _btn("⬅️ Back", "ap")]]))
            return
        self._save_state(db, chat_id, None)
        self._show_vps_expiry(db, chat_id, message_id)

    def _handle_vps_date_text(self, db, chat_id, message_id, user, st, text):
        from . import vps_expiry as vx
        tz = self._admin_tz_name(db)
        mode = st.get("mode") or "set"
        title = "🔄 RENEW VPS" if mode == "renew" else "✏️ SET VPS EXPIRY DATE"
        prompt_markup = inline([[_btn("⬅️ Back", "vx")]])
        d = vx.parse_dmy(text)
        if not d:
            self._show(chat_id, message_id,
                       f"<b>{title}</b>\n\n"
                       "That date is not valid. Type it as DD/MM/YYYY, for example 27/01/2027.",
                       markup=prompt_markup)
            return
        today = vx.today_local(tz)
        if d < today:
            self._show(chat_id, message_id,
                       f"<b>{title}</b>\n\n"
                       "That date is in the past. Type a date from today or later.",
                       markup=prompt_markup)
            return
        iso = d.isoformat()
        left = (d - today).days
        self._save_state(db, chat_id, {"flow": "vps_date", "mode": mode, "pending": iso})
        self._show(chat_id, message_id,
                   "<b>⚠️ SAVE THIS DATE?</b>\n\n"
                   f"📅 VPS expires: {vx.format_long(iso)}\n"
                   f"⏳ {vx.days_left_text(left)}\n\n"
                   "Save or change?",
                   markup=inline([[_btn("✅ Save", "vx:save"), _btn("✏️ Change", "vx:change")],
                                  [_btn("❌ Cancel", "vx")]]))
        return

    # -- backup & restore (full snapshots, feature 1) ------------------------
    def _admin_tz_name(self, db):
        from . import bot_store as bs
        try:
            tz = bs.get_user_timezone(db, int(self.admin_id))
        except Exception:
            tz = ""
        return tz or self._tz_name()

    def _backup_state(self, db):
        from . import bot_store as bs
        raw = bs.get_setting(db, "backup_state", "") or ""
        try:
            st = json.loads(raw) if raw else {}
        except Exception:
            st = {}
        return st if isinstance(st, dict) else {}

    def _backup_state_save(self, db, st):
        from . import bot_store as bs
        bs.set_setting(db, "backup_state", json.dumps(st))

    def _show_backup_home(self, db, chat_id, message_id):
        from . import snapshot as sn, bot_store as bs
        st = self._backup_state(db)
        tz = self._admin_tz_name(db)
        cnt = sn.counts(db)
        auto_on = bs.get_setting(db, "backup_auto", "1") != "0"
        last = sn.short_admin_time(st.get("last_at"), tz) if st.get("last_at") else "never"
        text = ("<b>💾 BACKUP & RESTORE</b>\n"
                f"🕒 Last backup: {last}\n"
                f"👥 {cnt['accounts']} accounts | 🤖 {cnt['users']} bot users\n"
                f"{'🟢 Auto-backup: ON' if auto_on else '🔴 Auto-backup: OFF'}\n\n"
                "⚠️ Backups contain sensitive data — exports go only to you 🤫")
        markup = inline([
            [_btn("📤 Back Up Now", "bu:now"), _btn("♻️ Restore", "bu:restore")],
            [_btn("⚙️ Settings", "bu:set"), _btn("📜 History", "bu:hist")],
            [_btn("⬅️ Back", "ap")],
        ])
        self._show(chat_id, message_id, text, markup=markup)

    def _upload_snapshot_pin(self, db, snap, caption=None):
        from . import snapshot as sn
        st = self._backup_state(db)
        tz = self._admin_tz_name(db)
        cap = caption if caption is not None else sn.pinned_caption(
            snap["created_at"], snap["counts"], tz)
        with open(snap["path"], "rb") as fh:
            raw = fh.read()
        old_id = None
        try:
            pinned = sn.find_pinned_backup(self.api, int(self.admin_id))
            if pinned and pinned.get("message_id") is not None:
                old_id = pinned["message_id"]
        except Exception:
            pinned = None
        if old_id is None:
            old_id = st.get("pin_msg")
        return sn.upload_and_pin(self.api, int(self.admin_id), snap["filename"], raw, cap,
                                 old_msg_id=old_id)

    def _show_backup_restore_list(self, db, chat_id, message_id):
        from . import snapshot as sn
        tz = self._admin_tz_name(db)
        snaps = [s for s in sn.list_snapshots(limit=8)
                 if s.get("kind") == "snapshot" or s.get("manifest")]
        lines = ["<b>♻️ RESTORE A BACKUP</b>", "",
                 "Pick a backup to restore. Each file is checked before use.",
                 "⚠️ The current data will be replaced (a safety backup is taken first).", ""]
        rows = []
        for s in snaps:
            when = sn.parse_admin_time(s.get("created_at") or s.get("modified_at"), tz)
            cnt = s.get("counts") or {}
            lines.append(f"📄 {esc(s['filename'])} · {when} · {_fmt_bytes(s['size_bytes'])}")
            if cnt:
                lines.append(
                    f"   🔐 {cnt.get('ssh', 0)} SSH | ⚡ {cnt.get('xray', 0)} Xray | "
                    f"🤖 {cnt.get('users', 0)} users")
            rows.append([_btn(f"♻️ {s['filename']}", f"br:{s['filename']}")])
        if not snaps:
            lines.append("No local backups yet. Tap Back Up Now to make one 💾")
        rows.append([_btn("⬅️ Back", "bk"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _show_backup_settings(self, db, chat_id, message_id):
        from . import bot_store as bs
        auto_on = bs.get_setting(db, "backup_auto", "1") != "0"
        daily_at = bs.get_setting(db, "backup_daily_at", "03:00") or "03:00"
        tz = self._admin_tz_name(db)
        text = ("<b>⚙️ BACKUP SETTINGS</b>\n\n"
                f"{'🟢 Auto-backup: ON' if auto_on else '🔴 Auto-backup: OFF'}\n"
                f"🕒 Daily backup time: {esc(daily_at)} ({esc(tz)})\n"
                "📦 One backup file, updated on every backup\n\n"
                "Auto-backup runs when data changes (checked every minute), "
                "and once daily at your time.")
        toggle = _btn("🔴 Turn Auto OFF", "bu:auto") if auto_on else _btn("🟢 Turn Auto ON", "bu:auto")
        markup = inline([
            [toggle, _btn("🕒 Change Time", "bu:time")],
            [_btn("📜 History", "bu:hist"), _btn("⬅️ Back", "bk")],
            [_btn("🏠 Main Menu", "m:main")],
        ])
        self._show(chat_id, message_id, text, markup=markup)

    def _show_backup_history(self, db, chat_id, message_id):
        from . import snapshot as sn
        tz = self._admin_tz_name(db)
        snaps = sn.list_snapshots(limit=10)
        lines = ["<b>📜 BACKUP HISTORY</b>", ""]
        if not snaps:
            lines.append("No backups yet 💾")
        for s in snaps:
            when = sn.parse_admin_time(s.get("created_at") or s.get("modified_at"), tz)
            cnt = s.get("counts") or {}
            extra = ""
            if cnt:
                extra = (f" — 🔐 {cnt.get('ssh', 0)} SSH | ⚡ {cnt.get('xray', 0)} Xray | "
                         f"🤖 {cnt.get('users', 0)} users")
            lines.append(f"📄 {esc(s['filename'])} · {when} · {_fmt_bytes(s['size_bytes'])}{extra}")
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([[_btn("⬅️ Back", "bu:set"), _btn("🏠 Main Menu", "m:main")]]))

    def _run_manual_backup(self, db, chat_id, message_id, admin):
        from . import snapshot as sn, bot_store as bs
        try:
            bs.ensure_owner(db, int(self.admin_id),
                            (admin or {}).get("first_name") or "Deizzen",
                            (admin or {}).get("username") or "")
            snap = sn.create_snapshot(db, notes="telegram bot manual backup", single=True)
        except Exception as exc:
            self._show(chat_id, message_id,
                       f"💙 Backup failed: {esc(str(exc))}\n\nOld backups were not changed 🙏",
                       markup=inline([[_btn("⬅️ Back", "bk")]]))
            return
        tz = self._admin_tz_name(db)
        caption = sn.pinned_caption(snap["created_at"], snap["counts"], tz)
        sent = False
        res = {}
        try:
            res = self._upload_snapshot_pin(db, snap, caption)
            sent = True
        except Exception:
            sent = False
        if sent:
            st = self._backup_state(db)
            st["last_at"] = snap["created_at"]
            st["digest"] = snap["digest"]
            st["last_ok"] = 1
            if isinstance(res, dict) and res.get("message_id") is not None:
                st["pin_msg"] = res["message_id"]
            st["pin_file"] = snap["filename"]
            self._backup_state_save(db, st)
            try:
                sn.prune_single_snapshots()
            except Exception:
                pass
        bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.backup_export", snap["filename"])
        warn = ""
        if snap["size_bytes"] > sn.SIZE_WARN_BYTES:
            warn = "\n\n⚠️ This file is close to Telegram's 20 MB bot limit. Clean old data soon."
        if sent:
            text = (f"💾 Backup sent to you ✅\n\n📄 {esc(snap['filename'])} · "
                    f"{_fmt_bytes(snap['size_bytes'])}\n"
                    f"🔐 {snap['counts']['ssh']} SSH | ⚡ {snap['counts']['xray']} Xray | "
                    f"🤖 {snap['counts']['users']} users\n\n"
                    "Keep it safe — it contains sensitive data 🤫" + warn)
        else:
            text = (f"💾 Backup created on the server, but could not be sent here.\n\n"
                    f"📄 {esc(snap['filename'])}\n"
                    "It is saved in the backups folder 😊" + warn)
        self._show(chat_id, message_id, text,
                   markup=inline([[_btn("⬅️ Back", "bk"), _btn("🏠 Main Menu", "m:main")]]))

    def _show_backup_confirm(self, db, chat_id, message_id, filename):
        from . import snapshot as sn, backup_manager as bm
        tz = self._admin_tz_name(db)
        if ("/" in filename or "\\" in filename or filename in (".", "..")
                or not filename.endswith(".tar.gz") or filename.startswith(".")):
            self._show(chat_id, message_id,
                       "💙 Oops — that backup name doesn't look right 😢 Please pick a backup from the list 🤝",
                       markup=inline([[_btn("⬅️ Back", "bu:restore")]]))
            return
        path = bm.backups_dir() / filename
        ok, detail, meta = sn.verify_snapshot(path)
        if not ok:
            self._show(chat_id, message_id,
                       f"<b>⚠️ BACKUP IS DAMAGED</b>\n\n📄 {esc(filename)}\n{esc(detail)}\n\n"
                       "Nothing was changed. Pick another backup or make a new one 🙏",
                       markup=inline([[_btn("⬅️ Back", "bu:restore"), _btn("🏠 Main Menu", "m:main")]]))
            return
        self._save_state(db, chat_id, {"flow": "backup_restore", "filename": filename})
        cnt = (meta.get("counts") or {}) if isinstance(meta, dict) else {}
        saved = sn.parse_admin_time(meta.get("created_at"), tz) if meta.get("created_at") else "—"
        lines = ["⚠️ Restore this backup?", "", f"📄 {esc(filename)}",
                 f"🕒 Saved: {esc(saved)}"]
        if cnt:
            lines.append(f"🔐 {cnt.get('ssh', 0)} SSH | ⚡ {cnt.get('xray', 0)} Xray | "
                         f"🤖 {cnt.get('users', 0)} users")
        lines.append("")
        lines.append("Current data will be replaced (a safety backup is taken first). "
                     "Only confirm if you're sure.")
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([
                       [_btn("♻️ Yes, restore", "bu:go"), _btn("❌ Cancel", "bk")],
                   ]))

    def _show_restore_progress(self, chat_id, message_id, stages):
        icon = {"done": "✅", "run": "🔄", "wait": "⬜"}
        lines = ["<b>⏳ RESTORING...</b>", "",
                 f"{icon[stages.get('users', 'wait')]} Bot users",
                 f"{icon[stages.get('ssh', 'wait')]} SSH accounts",
                 f"{icon[stages.get('xray', 'wait')]} Xray accounts",
                 f"{icon[stages.get('tests', 'wait')]} Connection tests"]
        self._show(chat_id, message_id, "\n".join(lines))

    def _restore_complete_text(self, res, tests):
        lines = ["<b>🎉 RESTORE COMPLETE</b>"]
        lines.append(f"✅ {int(res.get('restored') or 0)} accounts restored")
        failed = res.get("failed") or []
        if failed:
            lines.append(f"⚠️ {len(failed)} failed:")
            for f in failed[:6]:
                proto = str(f.get("protocol") or "").upper() or "XRAY"
                lines.append(f"   • {esc(f.get('username'))} ({proto}): {esc(f.get('reason'))}")
            if len(failed) > 6:
                lines.append(f"   … and {len(failed) - 6} more")
        if res.get("days_added"):
            n_days = int(res["days_added"])
            lines.append(f"📅 {n_days} {'day' if n_days == 1 else 'days'} added")
        tests = tests or {}
        domain = tests.get("domain") or "server"
        if tests.get("working"):
            lines.append(f"🌐 {esc(domain)}: working")
        else:
            lines.append(f"🌐 {esc(domain)}: not confirmed yet")
            for label, ok, detail in (tests.get("checks") or []):
                mark = "✅" if ok else "⚠️"
                lines.append(f"{mark} {esc(label)}: {esc(detail)}")
        return "\n".join(lines)

    def _restore_complete_markup(self, res):
        if res.get("failed"):
            return inline([[_btn("🔁 Retry Failed", "bu:retry"), _btn("🏠 Menu", "m:main")]])
        return inline([[_btn("🛡️ Admin Panel", "ap"), _btn("🏠 Menu", "m:main")]])

    def _show_backup_days(self, chat_id, message_id, days):
        text = ("<b>📅 GIVE DAYS BACK</b>\n\n"
                f"Your server appears to have been down for {days} "
                f"{'day' if days == 1 else 'days'}.\n\n"
                "Add these days to accounts that were active?")
        markup = inline([
            [_btn(f"✅ Add {days} Days", "bu:days"), _btn("✏️ Other Number", "bu:daysx")],
            [_btn("0️⃣ Add None", "bu:none")],
        ])
        self._show(chat_id, message_id, text, markup=markup)

    def _perform_restore(self, db, chat_id, message_id, admin, kind, path, filename,
                         saved_at=""):
        from . import snapshot as sn, bot_store as bs, users_sync as usync
        prev_days_key = ""
        try:
            prev_days_key = bs.get_setting(db, "backup_days_key", "") or ""
        except Exception:
            prev_days_key = ""
        self._show_restore_progress(chat_id, message_id,
                                    {"users": "run", "ssh": "wait", "xray": "wait", "tests": "wait"})
        try:
            if kind == "snapshot":
                info = sn.restore_snapshot(path, new_vps=True)
                saved_at = info.get("created_at") or saved_at
            elif kind == "users":
                with open(path, "r", encoding="utf-8") as fh:
                    rows = usync.validate_rows(json.load(fh))
                stamp = sn._now()
                for row in rows:
                    row.setdefault("joined_at", stamp)
                    row.setdefault("updated_at", stamp)
                    row.setdefault("status", "approved")
                fresh0 = self._db()
                try:
                    usync.apply_rows(fresh0.conn, rows)
                    fresh0.conn.commit()
                finally:
                    fresh0.close()
            else:
                from . import backup_manager as bm
                bm.restore_backup(filename, restart_services=False)
        except Exception as exc:
            self._show(chat_id, message_id,
                       f"💙 Oops — restore failed: {esc(str(exc))}\n\n"
                       "Your old data was not replaced if it failed early 😊",
                       markup=inline([[_btn("⬅️ Back", "bk"), _btn("🏠 Main Menu", "m:main")]]))
            return
        fresh = self._db()
        try:
            bs.ensure_owner(fresh, int(self.admin_id),
                            (admin or {}).get("first_name") or "Deizzen",
                            (admin or {}).get("username") or "")
            self._show_restore_progress(chat_id, message_id,
                                        {"users": "done", "ssh": "run", "xray": "run", "tests": "wait"})
            rebuild = sn.rebuild_from_db(fresh)
            domain = ""
            try:
                from . import state as st_mod
                domain = st_mod.load().get("DOMAIN", "") or ""
            except Exception:
                domain = ""
            tests = sn.run_connection_tests(domain)
            bs.log_activity(fresh, f"tg:{admin['tg_id']}", "bot.backup_restore", filename,
                            f"restored={rebuild.get('restored')} failed={len(rebuild.get('failed') or [])}")
            key = sn.restore_key_for(filename, saved_at or "")
            if prev_days_key and prev_days_key == key:
                # The snapshot was taken before the days key was saved:
                # carry it over so the same restore never adds days twice.
                bs.set_setting(fresh, "backup_days_key", prev_days_key)
            suggested = 0
            created = sn._dt(saved_at) if saved_at else None
            if created:
                suggested = max(0, (datetime.now(timezone.utc) - created).days)
            bstate = self._backup_state(fresh)
            failed = rebuild.get("failed") or []
            bstate["last_restore"] = {"failed": failed,
                                      "restored": int(rebuild.get("restored") or 0),
                                      "filename": filename}
            bstate["digest"] = sn.digest(fresh)
            bstate["last_at"] = sn._now()
            try:
                pinned_now = sn.find_pinned_backup(self.api, int(self.admin_id))
                if pinned_now and pinned_now.get("message_id") is not None:
                    bstate["pin_msg"] = pinned_now["message_id"]
                    if pinned_now.get("file_name"):
                        bstate["pin_file"] = pinned_now["file_name"]
            except Exception:
                pass
            self._backup_state_save(fresh, bstate)
            res = {"restored": int(rebuild.get("restored") or 0), "failed": failed}
            if suggested > 0 and bs.get_setting(fresh, "backup_days_key", "") != key:
                self._save_state(fresh, chat_id, {"flow": "backup_days_pending",
                                                  "restore_key": key,
                                                  "suggested": int(suggested),
                                                  "res": res, "tests": tests})
                self._show_backup_days(chat_id, message_id, int(suggested))
            else:
                self._save_state(fresh, chat_id, None)
                self._show(chat_id, message_id, self._restore_complete_text(res, tests),
                           markup=self._restore_complete_markup(res))
        finally:
            fresh.close()

    def _finish_backup_days(self, db, chat_id, message_id, st, days):
        from . import snapshot as sn
        try:
            days = int(days)
        except (TypeError, ValueError):
            days = 0
        days = max(0, min(days, 90))
        res = dict(st.get("res") or {})
        tests = dict(st.get("tests") or {})
        key = st.get("restore_key") or ""
        changed = 0
        try:
            changed = sn.apply_down_days(db, days, key)
        except Exception:
            changed = 0
        res["days_added"] = days if days > 0 else 0
        res["accounts_extended"] = changed
        res["failed"] = [dict(f) for f in (res.get("failed") or [])]
        bstate = self._backup_state(db)
        last = bstate.get("last_restore") or {}
        last["failed"] = res["failed"]
        last["restored"] = int(res.get("restored") or 0)
        bstate["last_restore"] = last
        self._backup_state_save(db, bstate)
        self._save_state(db, chat_id, None)
        self._show(chat_id, message_id, self._restore_complete_text(res, tests),
                   markup=self._restore_complete_markup(res))

    def _retry_failed_restore(self, db, chat_id, message_id):
        from . import snapshot as sn
        bstate = self._backup_state(db)
        last = bstate.get("last_restore") or {}
        failed = last.get("failed") or []
        if not failed:
            self._show(chat_id, message_id,
                       "<b>✅ Nothing failed</b>\n\nAll accounts were restored already 🎉",
                       markup=inline([[_btn("⬅️ Back", "bk"), _btn("🏠 Main Menu", "m:main")]]))
            return
        only = [(f.get("protocol") or "", f.get("username") or "") for f in failed]
        self._show(chat_id, message_id, "<b>🔁 RETRYING FAILED ACCOUNTS...</b>")
        res = sn.rebuild_from_db(db, retry_only=only)
        restored = int(last.get("restored") or 0) + int(res.get("restored") or 0)
        failed_now = [f for f in (res.get("failed") or [])]
        domain = ""
        try:
            from . import state as st_mod
            domain = st_mod.load().get("DOMAIN", "") or ""
        except Exception:
            domain = ""
        tests = sn.run_connection_tests(domain)
        last["failed"] = failed_now
        last["restored"] = restored
        bstate["last_restore"] = last
        self._backup_state_save(db, bstate)
        out = {"restored": restored, "failed": failed_now}
        self._show(chat_id, message_id, self._restore_complete_text(out, tests),
                   markup=self._restore_complete_markup(out))

    def startup_backup_check(self):
        """New VPS with no data: look for a pinned backup in the admin chat."""
        from . import snapshot as sn, bot_store as bs, users_sync as usync
        import tempfile
        db = self._db()
        try:
            bs.ensure_owner(db, int(self.admin_id), "Deizzen", "")
            cnt = sn.counts(db)
            others = db.conn.execute("SELECT COUNT(*) FROM bot_users WHERE tg_id != ?",
                                     (int(self.admin_id),)).fetchone()[0]
            if cnt["accounts"] or int(others):
                return None
            st = self._backup_state(db)
            if (st.get("fresh") or st.get("last_at") or st.get("pin_msg")
                    or st.get("last_restore")):
                # This server already has a backup history; a restart after a
                # backup must not look like a new VPS.
                return None
            doc = sn.find_pinned_backup(self.api, int(self.admin_id))
            if not doc:
                return None
            tmp = tempfile.mkdtemp(prefix="deizzen-pinned-")
            try:
                path = sn.download_pinned_backup(self.api, doc, tmp)
            except Exception as exc:
                self._show(int(self.admin_id), None,
                           f"<b>⚠️ PINNED BACKUP FOUND BUT NOT READABLE</b>\n\n{esc(str(exc))}",
                           markup=inline([[_btn("🛡️ Admin Panel", "ap")]]))
                return None
            if doc.get("kind") == "users":
                try:
                    with open(path, "r", encoding="utf-8") as fh:
                        rows = usync.validate_rows(json.load(fh))
                except Exception as exc:
                    self._show(int(self.admin_id), None,
                               f"<b>⚠️ PINNED BACKUP IS DAMAGED</b>\n\n{esc(str(exc))}\n\n"
                               "The old data was not touched 🙏",
                               markup=inline([[_btn("🛡️ Admin Panel", "ap")]]))
                    return None
                info = {"kind": "users", "local_path": path, "doc": doc,
                        "created_at": "", "saved_txt": "old users-only backup",
                        "counts": {"ssh": 0, "xray": 0, "users": len(rows), "accounts": 0}}
            else:
                ok, detail, meta = sn.verify_snapshot(path)
                if not ok:
                    self._show(int(self.admin_id), None,
                               f"<b>⚠️ PINNED BACKUP IS DAMAGED</b>\n\n{esc(detail)}\n\n"
                               "The old data was not touched 🙏",
                               markup=inline([[_btn("🛡️ Admin Panel", "ap")]]))
                    return None
                info = {"kind": "snapshot", "local_path": path, "doc": doc,
                        "created_at": meta.get("created_at") or "",
                        "counts": meta.get("counts") or {}}
            try:
                bs.ensure_owner(db, int(self.admin_id), "Deizzen", "")
            except Exception:
                pass
            self._save_state(db, int(self.admin_id), {"flow": "backup_found", **info})
            tz = self._admin_tz_name(db)
            saved = (sn.parse_admin_time(info["created_at"], tz)
                     if info.get("created_at") else info.get("saved_txt", "—"))
            c = info["counts"]
            text = ("<b>📦 BACKUP FOUND</b>\n"
                    f"🕒 Saved: {esc(saved)}\n"
                    f"🔐 {int(c.get('ssh', 0))} SSH | ⚡ {int(c.get('xray', 0))} Xray | "
                    f"🤖 {int(c.get('users', 0))} users\n\n"
                    "Restore this backup onto this server, or start fresh?")
            self._show(int(self.admin_id), None, text,
                       markup=inline([[_btn("♻️ Restore", "bf:go"), _btn("❌ Start Fresh", "bf:fresh")]]))
            bs.log_activity(db, f"tg:{self.admin_id}", "bot.backup_found",
                            doc.get("file_name") or "")
            return info
        finally:
            db.close()

    def _tick_auto_backup(self, now=None):
        from . import snapshot as sn, bot_store as bs
        db = self._db()
        try:
            try:
                bs.ensure_owner(db, int(self.admin_id), "Deizzen", "")
            except Exception:
                pass
            if bs.get_setting(db, "backup_auto", "1") == "0":
                return None
            cnt = sn.counts(db)
            others = db.conn.execute("SELECT COUNT(*) FROM bot_users WHERE tg_id != ?",
                                     (int(self.admin_id),)).fetchone()[0]
            if cnt["accounts"] == 0 and int(others) == 0:
                return None
            st = self._backup_state(db)
            dg = sn.digest(db)
            first = not st.get("digest")
            if first:
                # Baseline: remember the state, backup on the next change.
                st["digest"] = dg
            now_dt = now or datetime.now(timezone.utc)
            if isinstance(now_dt, str):
                now_dt = sn._dt(now_dt) or datetime.now(timezone.utc)
            tz_name = self._admin_tz_name(db)
            try:
                from zoneinfo import ZoneInfo
                local = now_dt.astimezone(ZoneInfo(tz_name))
            except Exception:
                local = now_dt.astimezone(timezone.utc)
            daily_at = bs.get_setting(db, "backup_daily_at", "03:00") or "03:00"
            today = local.strftime("%Y-%m-%d")
            due_daily = local.strftime("%H:%M") >= daily_at and st.get("last_daily") != today
            due_change = (not first) and dg != st.get("digest")
            if not due_daily and not due_change:
                if first:
                    self._backup_state_save(db, st)
                return None
            try:
                snap = sn.create_snapshot(db, notes="automatic backup", single=True)
            except Exception:
                return None
            caption = sn.pinned_caption(snap["created_at"], snap["counts"], tz_name)
            try:
                res = self._upload_snapshot_pin(db, snap, caption)
            except Exception:
                res = None
            if res is None:
                st = self._backup_state(db)
                st["last_error"] = sn._now()
                self._backup_state_save(db, st)
                return None
            st = self._backup_state(db)
            st["last_at"] = snap["created_at"]
            st["digest"] = snap["digest"]
            st["last_ok"] = 1
            st.pop("last_error", None)
            if isinstance(res, dict) and res.get("message_id") is not None:
                st["pin_msg"] = res["message_id"]
            st["pin_file"] = snap["filename"]
            if due_daily:
                st["last_daily"] = today
            self._backup_state_save(db, st)
            try:
                sn.prune_single_snapshots()
            except Exception:
                pass
            bs.log_activity(db, f"tg:{self.admin_id}", "bot.backup_auto", snap["filename"])
            return snap
        finally:
            db.close()

    def _handle_backup(self, db, chat_id, message_id, admin, data):
        from . import bot_store as bs
        from . import snapshot as sn
        if data == "bk":
            self._save_state(db, chat_id, None)
            self._show_backup_home(db, chat_id, message_id)
            return
        if data == "bu:now":
            self._run_manual_backup(db, chat_id, message_id, admin)
            return
        if data == "bu:restore":
            self._show_backup_restore_list(db, chat_id, message_id)
            return
        if data == "bu:set":
            self._show_backup_settings(db, chat_id, message_id)
            return
        if data == "bu:auto":
            cur = bs.get_setting(db, "backup_auto", "1") != "0"
            bs.set_setting(db, "backup_auto", "0" if cur else "1")
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.backup_auto",
                            "off" if cur else "on")
            self._show_backup_settings(db, chat_id, message_id)
            return
        if data == "bu:time":
            self._save_state(db, chat_id, {"flow": "backup_time"})
            self._show(chat_id, message_id,
                       "<b>🕒 DAILY BACKUP TIME</b>\n\n"
                       "Type the time in 24-hour form, for example 03:00.\n"
                       f"Your time zone: <code>{esc(self._admin_tz_name(db))}</code>",
                       markup=inline([[_btn("⬅️ Back", "bu:set")]]))
            return
        if data == "bu:hist":
            self._show_backup_history(db, chat_id, message_id)
            return
        if data.startswith("br:"):
            self._show_backup_confirm(db, chat_id, message_id, data[3:])
            return
        if data == "bu:go":
            st = self._load_state(db, chat_id) or {}
            filename = st.get("filename") or ""
            self._save_state(db, chat_id, None)
            if st.get("flow") != "backup_restore" or not filename:
                self._handle_backup(db, chat_id, message_id, admin, "bu:restore")
                return
            from . import backup_manager as bm
            path = bm.backups_dir() / filename
            ok, detail, meta = sn.verify_snapshot(path)
            if not ok:
                self._show(chat_id, message_id,
                           f"<b>⚠️ BACKUP IS DAMAGED</b>\n\n{esc(detail)}\n\nNothing was changed 🙏",
                           markup=inline([[_btn("⬅️ Back", "bu:restore")]]))
                return
            kind = "snapshot" if (meta or {}).get("kind") != "legacy" else "legacy"
            self._perform_restore(db, chat_id, message_id, admin, kind, str(path), filename,
                                  (meta or {}).get("created_at") or "")
            return
        if data in ("bu:days", "bu:none"):
            st = self._load_state(db, chat_id) or {}
            if st.get("flow") not in ("backup_days_pending", "backup_days"):
                self._show_backup_home(db, chat_id, message_id)
                return
            days = st.get("suggested", 0) if data == "bu:days" else 0
            self._finish_backup_days(db, chat_id, message_id, st, days)
            return
        if data == "bu:daysx":
            st = self._load_state(db, chat_id) or {}
            st["flow"] = "backup_days"
            self._save_state(db, chat_id, st)
            self._show(chat_id, message_id,
                       "<b>✏️ OTHER NUMBER</b>\n\nType how many days to add (a number from 0 to 90).",
                       markup=inline([[_btn("⬅️ Back", "bk")]]))
            return
        if data == "bu:retry":
            self._retry_failed_restore(db, chat_id, message_id)
            return
        if data == "bf:go":
            cst = self._load_state(db, chat_id) or {}
            if cst.get("flow") != "backup_found" or not cst.get("local_path"):
                self._handle_backup(db, chat_id, message_id, admin, "bk")
                return
            self._show(chat_id, message_id,
                       "<b>⚠️ RESTORE THIS BACKUP?</b>\n\n"
                       f"📄 {esc((cst.get('doc') or {}).get('file_name') or 'pinned-backup')}\n\n"
                       "Current data will be replaced (a safety backup is kept).",
                       markup=inline([[_btn("♻️ Yes, restore", "bf:yes"), _btn("❌ Cancel", "bf:cancel")]]))
            return
        if data in ("bf:cancel", "bf:back"):
            cst = self._load_state(db, chat_id) or {}
            if cst.get("flow") != "backup_found" or not cst.get("local_path"):
                self._handle_backup(db, chat_id, message_id, admin, "bk")
                return
            tz = self._admin_tz_name(db)
            saved = (sn.parse_admin_time(cst.get("created_at"), tz)
                     if cst.get("created_at") else "old users-only backup")
            c = cst.get("counts") or {}
            text = ("<b>📦 BACKUP FOUND</b>\n"
                    f"🕒 Saved: {esc(saved)}\n"
                    f"🔐 {int(c.get('ssh', 0))} SSH | ⚡ {int(c.get('xray', 0))} Xray | "
                    f"🤖 {int(c.get('users', 0))} users\n\n"
                    "Restore this backup onto this server, or start fresh?")
            self._show(chat_id, message_id, text,
                       markup=inline([[_btn("♻️ Restore", "bf:go"), _btn("❌ Start Fresh", "bf:fresh")]]))
            return
        if data == "bf:fresh":
            bstate = self._backup_state(db)
            bstate["digest"] = sn.digest(db)
            bstate["fresh"] = sn._now()
            self._backup_state_save(db, bstate)
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       "<b>🌱 START FRESH</b>\n\nThe found backup was not used and was not changed 🙏",
                       markup=inline([[_btn("🛡️ Admin Panel", "ap"), _btn("🏠 Main Menu", "m:main")]]))
            return
        if data == "bf:yes":
            cst = self._load_state(db, chat_id) or {}
            if cst.get("flow") != "backup_found" or not cst.get("local_path"):
                self._handle_backup(db, chat_id, message_id, admin, "bk")
                return
            kind = cst.get("kind") or "snapshot"
            path = cst.get("local_path")
            filename = (cst.get("doc") or {}).get("file_name") or "pinned-backup"
            saved_at = cst.get("created_at") or ""
            self._save_state(db, chat_id, None)
            self._perform_restore(db, chat_id, message_id, admin, kind, path, filename, saved_at)
            return
        self._handle_backup(db, chat_id, message_id, admin, "bk")

    def _handle_backup_time_text(self, db, chat_id, message_id, user, text):
        from . import bot_store as bs
        m = re.match(r"^(\d{1,2}):(\d{2})$", text.strip())
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            self._show(chat_id, message_id,
                       "<b>🕒 DAILY BACKUP TIME</b>\n\n"
                       "Please type a time like 03:00 (24-hour form, HH:MM).",
                       markup=inline([[_btn("⬅️ Back", "bu:set")]]))
            return
        val = f"{int(m.group(1)):02d}:{m.group(2)}"
        bs.set_setting(db, "backup_daily_at", val)
        bs.log_activity(db, f"tg:{user['tg_id']}", "bot.backup_time", val)
        self._save_state(db, chat_id, None)
        self._show_backup_settings(db, chat_id, message_id)

    def _handle_backup_days_text(self, db, chat_id, message_id, user, st, text):
        if not re.match(r"^\d{1,3}$", text.strip()):
            self._show(chat_id, message_id,
                       "<b>✏️ OTHER NUMBER</b>\n\nType how many days to add (a number from 0 to 90).",
                       markup=inline([[_btn("⬅️ Back", "bk")]]))
            return
        days = int(text.strip())
        if days > 90:
            self._show(chat_id, message_id,
                       "<b>✏️ OTHER NUMBER</b>\n\nThat is too many days. Type a number from 0 to 90.",
                       markup=inline([[_btn("⬅️ Back", "bk")]]))
            return
        self._finish_backup_days(db, chat_id, message_id, st, days)

    # -- maintenance control (safe: nothing changes without confirmation) -----
    def _maintenance_home(self, db, chat_id, message_id, note=""):
        from . import bot_store as bs
        from . import maintenance_notice as mn
        on = bs.maintenance_on(db)
        lines = ["<b>🛠️ MAINTENANCE CONTROL</b>", ""]
        if note:
            lines += [note, ""]
        lines.append("Status: ⏸️ ON" if on else "Status: ▶️ OFF")
        if on:
            lines.append("New access requests and new accounts are paused for users.")
            lines.append("Existing connections keep working. The owner is exempt.")
        else:
            lines.append("New access requests and new accounts are open.")
        sched = mn.scheduled_notices(db)
        if sched:
            r = sched[0]
            tag = " — turns maintenance ON" if int(r.get("auto_maint") or 0) else ""
            lines += ["", f"⏳ Scheduled notice: {mn.format_when(r['start_at'], self._admin_tz_name(db))} "
                          f"({mn.duration_label(r['duration_min'])}){tag}"]
        if mn.latest_sent_without_back(db):
            lines += ["", "📢 The last notice has no back-online message yet."]
        lines += ["", "Pick an option below. Nothing changes until you confirm."]
        if on:
            rows = [
                [_btn("▶️ Turn OFF Only", "mt:off"), _btn("✅ Turn OFF + Back Online", "mt:off:notify")],
                [_btn("📢 Send Notice Only", "mnt"), _btn("🕘 Schedule + Turn ON", "mt:sched")],
                [_btn("📜 Notice History", "mt:hist"), _btn("🛠️ Refresh", "mt")],
                [_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")],
            ]
        else:
            rows = [
                [_btn("🛠️ Turn ON + Notify Users", "mt:on"), _btn("🔕 Turn ON Without Notice", "mt:go:none")],
                [_btn("📢 Send Notice Only", "mnt"), _btn("🕘 Schedule + Turn ON", "mt:sched")],
                [_btn("📜 Notice History", "mt:hist"), _btn("🛠️ Refresh", "mt")],
                [_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")],
            ]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _maintenance_on_screen(self, db, chat_id, message_id):
        lines = ["<b>🛠️ TURN MAINTENANCE ON</b>", "",
                 "When maintenance is ON:",
                 "⏸️ New access requests are paused.",
                 "⏸️ New account creation is paused for users.",
                 "✅ Existing accounts and connections keep working.",
                 "👑 The owner is exempt.", "",
                 "Choose who gets a notice first. Nothing changes until you confirm."]
        markup = inline([
            [_btn("👥 Notify Everyone + Turn ON", "mt:go:all"),
             _btn("🟢 Notify Active + Turn ON", "mt:go:active")],
            [_btn("🔕 Turn ON Without Notice", "mt:go:none"),
             _btn("🕘 Schedule + Turn ON", "mt:sched")],
            [_btn("⬅️ Back", "mt"), _btn("🏠 Main Menu", "m:main")],
        ])
        self._show(chat_id, message_id, "\n".join(lines), markup=markup)

    def _maintenance_turn_on(self, db, chat_id, message_id, admin, audience):
        from . import bot_store as bs
        from . import maintenance_notice as mn
        if bs.maintenance_on(db):
            self._maintenance_home(db, chat_id, message_id, note="⏸️ Maintenance is already ON.")
            return
        if audience == "none":
            bs.set_setting(db, "maintenance", "1")
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.maintenance_on", "no_notice")
            self._maintenance_home(db, chat_id, message_id,
                                   note="⏸️ Maintenance is ON. No notice was sent.")
            return
        aud = "active" if audience == "active" else "all"
        duration = 30
        nid = mn.create_notice(db, aud, mn._now(), duration, mn.notice_text(duration),
                               auto_maint=True)
        mn.claim(db, nid, "pending", "sending")
        res = self._deliver_notice(db, nid) or {}
        row = mn.get_notice(db, nid) or {}
        sent = int(row.get("sent") or res.get("sent") or 0)
        failed = int(row.get("failed") or res.get("failed") or 0)
        recips = len(self._broadcast_recipients(db, aud))
        bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.notice_send", str(nid),
                        f"sent={sent} failed={failed}")
        if sent > 0 or (recips == 0 and failed == 0):
            bs.set_setting(db, "maintenance", "1")
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.maintenance_on", f"notice:{nid}")
            self._show(chat_id, message_id,
                       "<b>⏸️ MAINTENANCE IS ON</b>\n\n"
                       f"✅ Notice sent: {sent}\n❌ Failed: {failed}\n"
                       f"👥 Audience: {mn.audience_label(aud)}\n"
                       f"⏱️ Duration: {mn.duration_label(duration)}\n\n"
                       "New requests and new accounts are paused.\n"
                       "Existing connections keep working.",
                       markup=inline([
                           [_btn("✅ We're Back Online", f"mnt:bo:{nid}"), _btn("🛠️ Maintenance", "mt")],
                           [_btn("🏠 Main Menu", "m:main")],
                       ]))
        else:
            self._show(chat_id, message_id,
                       "<b>⚠️ NOTICE NOT SENT — MAINTENANCE STAYS OFF</b>\n\n"
                       f"✅ Sent: {sent}\n❌ Failed: {failed}\n\n"
                       "Users were not told, so nothing was paused.\n"
                       "Try again, or choose Turn ON Without Notice.",
                       markup=inline([
                           [_btn("🔄 Try Again", "mt:on"), _btn("🛠️ Maintenance", "mt")],
                           [_btn("🏠 Main Menu", "m:main")],
                       ]))

    def _maintenance_history(self, db, chat_id, message_id):
        from . import maintenance_notice as mn
        rows = mn.recent_notices(db, 6)
        lines = ["<b>📜 NOTICE HISTORY</b>", ""]
        if not rows:
            lines.append("No maintenance notices yet.")
        tz = self._admin_tz_name(db)
        icons = {"sent": "✅", "scheduled": "⏳", "pending": "🕘",
                 "cancelled": "❌", "sending": "📤"}
        for r in rows:
            when_raw = r.get("sent_at") or r.get("start_at")
            when = mn.format_when(when_raw, tz) if when_raw else "—"
            status = str(r.get("status") or "pending")
            tag = " • 🛠️ turns ON" if int(r.get("auto_maint") or 0) else ""
            lines.append(f"{icons.get(status, '•')} #{r['id']} • {status.title()} • {when}{tag}")
            lines.append(f"   👥 {mn.audience_label(r['audience'])} • ⏱️ {mn.duration_label(r['duration_min'])} "
                         f"• ✅ {int(r.get('sent') or 0)} / ❌ {int(r.get('failed') or 0)}")
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([[_btn("⬅️ Back", "mt"), _btn("🏠 Main Menu", "m:main")]]))

    def _maintenance_off_confirm(self, db, chat_id, message_id):
        from . import bot_store as bs
        from . import maintenance_notice as mn
        if not bs.maintenance_on(db):
            self._maintenance_home(db, chat_id, message_id, note="▶️ Maintenance is already OFF.")
            return
        count = len(self._broadcast_recipients(db, "all"))
        self._show(chat_id, message_id,
                   "<b>✅ TURN OFF + BACK ONLINE NOTICE</b>\n\n"
                   "Turning maintenance OFF opens new requests and new accounts.\n\n"
                   f"📢 A back-online message will be sent to {count} users:\n"
                   f"{esc(mn.BACK_TEXT)}\n\nContinue?",
                   markup=inline([
                       [_btn("✅ Turn OFF + Send", "mt:off:go"), _btn("❌ Cancel", "mt")],
                       [_btn("▶️ Turn OFF Only", "mt:off")],
                   ]))

    def _maintenance_turn_off_notify(self, db, chat_id, message_id, admin):
        from . import bot_store as bs
        from . import maintenance_notice as mn
        if not bs.maintenance_on(db):
            self._maintenance_home(db, chat_id, message_id, note="▶️ Maintenance is already OFF.")
            return
        bs.set_setting(db, "maintenance", "0")
        bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.maintenance_off", "with_notice")
        sent = failed = 0
        for u in self._broadcast_recipients(db, "all"):
            try:
                self._send(u["tg_id"], mn.BACK_TEXT)
                sent += 1
            except Exception as exc:
                failed += 1
                retry = getattr(exc, "retry_after", None)
                if retry:
                    try:
                        time.sleep(min(int(retry), 60))
                    except Exception:
                        pass
        latest = mn.latest_sent_without_back(db)
        if latest:
            mn.mark_back_done(db, latest["id"])
        bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.notice_back_online", "direct",
                        f"sent={sent} failed={failed}")
        self._show(chat_id, message_id,
                   "<b>▶️ MAINTENANCE IS OFF</b>\n\n"
                   f"✅ Back-online notice sent: {sent}\n❌ Failed: {failed}\n\n"
                   "New requests and new accounts are open again.",
                   markup=inline([[_btn("🛠️ Maintenance", "mt"), _btn("🏠 Main Menu", "m:main")]]))

    def _handle_maintenance(self, db, chat_id, message_id, admin, data="mt"):
        from . import bot_store as bs
        parts = data.split(":")
        cmd = parts[1] if len(parts) > 1 else ""
        if data in ("mt", "mt:home") or parts[0] != "mt":
            self._maintenance_home(db, chat_id, message_id)
            return
        if cmd == "on":
            self._maintenance_on_screen(db, chat_id, message_id)
            return
        if cmd == "go" and len(parts) >= 3 and parts[2] in ("all", "active", "none"):
            self._maintenance_turn_on(db, chat_id, message_id, admin, parts[2])
            return
        if cmd == "sched":
            self._save_state(db, chat_id, {"flow": "maint_notice", "auto_maint": True})
            self._notice_home(db, chat_id, message_id,
                              note="🛠️ Maintenance will turn ON when this notice is sent.")
            return
        if cmd == "hist":
            self._maintenance_history(db, chat_id, message_id)
            return
        if cmd == "off" and len(parts) == 2:
            if bs.maintenance_on(db):
                bs.set_setting(db, "maintenance", "0")
                bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.maintenance_off", "no_notice")
                self._maintenance_home(db, chat_id, message_id,
                                       note="▶️ Maintenance is OFF. No back-online notice was sent.")
            else:
                self._maintenance_home(db, chat_id, message_id,
                                       note="▶️ Maintenance is already OFF.")
            return
        if data == "mt:off:notify":
            self._maintenance_off_confirm(db, chat_id, message_id)
            return
        if data == "mt:off:go":
            self._maintenance_turn_off_notify(db, chat_id, message_id, admin)
            return
        self._maintenance_home(db, chat_id, message_id)

    # -- maintenance notice (feature 7) ---------------------------------------
    def _notice_auto(self, db, chat_id):
        st = self._load_state(db, chat_id) or {}
        return bool(st.get("auto_maint")) and st.get("flow") in (
            "maint_notice", "maint_custom", "maint_time")

    def _notice_home(self, db, chat_id, message_id, note=""):
        from . import maintenance_notice as mn
        auto = self._notice_auto(db, chat_id)
        lines = ["<b>📢 MAINTENANCE NOTICE</b>", ""]
        if note:
            lines += [note, ""]
        lines.append("Pick how long the maintenance will take.")
        if auto:
            lines.append("🛠️ Maintenance will turn ON when this notice is sent.")
        sched = mn.scheduled_notices(db)
        if sched:
            r = sched[0]
            tag = " — turns maintenance ON" if int(r.get("auto_maint") or 0) else ""
            lines += ["", f"⏳ Scheduled: {mn.format_when(r['start_at'], self._admin_tz_name(db))} "
                          f"({mn.duration_label(r['duration_min'])}){tag}"]
        rows = [
            [_btn("⏱️ 30 Minutes", "mnt:d:30"), _btn("🕐 1 Hour", "mnt:d:60")],
            [_btn("✏️ Custom", "mnt:custom"), _btn("⬅️ Back", "mt" if auto else "ap")],
        ]
        extra = []
        if sched:
            extra.append(_btn("❌ Cancel Scheduled", f"mnt:cancel:{sched[0]['id']}"))
        pending_back = mn.latest_sent_without_back(db)
        if pending_back:
            extra.append(_btn("✅ We're Back Online", f"mnt:bo:{pending_back['id']}"))
        if extra:
            rows.append(extra)
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _notice_audience_screen(self, db, chat_id, message_id, duration, note="", auto=False):
        from . import maintenance_notice as mn
        lines = ["<b>📢 MAINTENANCE NOTICE</b>", ""]
        if note:
            lines += [note, ""]
        lines += [f"⏱️ Duration: {mn.duration_label(duration)}"]
        if auto:
            lines.append("🛠️ Maintenance will turn ON when this notice is sent.")
        lines += ["", "Who should get this notice?"]
        markup = inline([
            [_btn("👥 Everyone", "mnt:a:all"), _btn("🟢 Active Only", "mnt:a:active")],
            [_btn("⬅️ Back", "mnt")],
        ])
        self._show(chat_id, message_id, "\n".join(lines), markup=markup)

    def _notice_when_screen(self, db, chat_id, message_id, duration, audience, note="", auto=False):
        from . import maintenance_notice as mn
        count = len(self._broadcast_recipients(db, audience))
        lines = ["<b>📢 MAINTENANCE NOTICE</b>", ""]
        if note:
            lines += [note, ""]
        lines += [f"⏱️ Duration: {mn.duration_label(duration)}",
                  f"👥 Audience: {mn.audience_label(audience)} ({count} users)"]
        if auto:
            lines.append("🛠️ Maintenance will turn ON when this notice is sent.")
        lines += ["", "When should it start?"]
        markup = inline([
            [_btn("▶️ Now", "mnt:w:now"), _btn("🕘 Schedule", "mnt:w:sched")],
            [_btn("⬅️ Back", "mnt:aud")],
        ])
        self._show(chat_id, message_id, "\n".join(lines), markup=markup)

    def _notice_preview(self, db, chat_id, message_id, notice, admin):
        from . import maintenance_notice as mn
        count = len(self._broadcast_recipients(db, notice["audience"]))
        tz_name = self._admin_tz_name(db)
        now_iso = mn._now()
        if notice["status"] == "pending" and str(notice["start_at"]) > now_iso:
            when = mn.format_when(notice["start_at"], tz_name)
        else:
            when = "Now"
        lines = ["<b>📢 PREVIEW</b>", "", esc(notice["message"]), "",
                 f"👥 Audience: {mn.audience_label(notice['audience'])} ({count} users)",
                 f"🕒 Starts: {when}"]
        if int(notice.get("auto_maint") or 0):
            lines.append("🛠️ Maintenance turns ON when this notice is sent.")
        markup = inline([
            [_btn(f"✅ Send to {count} Users", f"mnt:send:{notice['id']}"),
             _btn("❌ Cancel", f"mnt:cancel:{notice['id']}")],
        ])
        self._show(chat_id, message_id, "\n".join(lines), markup=markup)

    def _notice_report_lines(self, db, row, title="📬 DELIVERY REPORT"):
        from . import maintenance_notice as mn
        n = mn.get_notice(db, row["id"]) or row
        return [f"<b>{title}</b>", "",
                f"✅ Sent: {int(n.get('sent') or 0)}",
                f"❌ Failed: {int(n.get('failed') or 0)}",
                f"👥 Audience: {mn.audience_label(n['audience'])}",
                f"⏱️ Duration: {mn.duration_label(n['duration_min'])}"]

    def _notice_report_markup(self, row):
        if int(row.get("back_sent") or 0) == 0:
            return inline([
                [_btn("✅ We're Back Online", f"mnt:bo:{row['id']}"), _btn("⬅️ Back", "mnt")],
                [_btn("🏠 Main Menu", "m:main")],
            ])
        return inline([[_btn("⬅️ Back", "mnt"), _btn("🏠 Main Menu", "m:main")]])

    def _deliver_notice(self, db, notice_id, kind="notice", text=None):
        from . import maintenance_notice as mn
        row = mn.get_notice(db, notice_id)
        if not row:
            return None
        recips = [int(u["tg_id"]) for u in self._broadcast_recipients(db, row["audience"])]
        return mn.deliver(db, notice_id, lambda tg, txt: self._send(tg, txt),
                          recips, sleep_fn=mn.sleep_default, kind=kind, text=text)

    def _notice_scheduled_text(self, db, row, note=""):
        from . import maintenance_notice as mn
        count = len(self._broadcast_recipients(db, row["audience"]))
        lines = ["<b>✅ NOTICE SCHEDULED</b>", ""]
        if note:
            lines += [note, ""]
        lines += [f"🕒 Starts: {mn.format_when(row['start_at'], self._admin_tz_name(db))}",
                  f"⏱️ Duration: {mn.duration_label(row['duration_min'])}",
                  f"👥 Audience: {mn.audience_label(row['audience'])} ({count} users)"]
        if int(row.get("auto_maint") or 0):
            lines.append("🛠️ Maintenance will turn ON when this notice is sent.")
        back = "mt" if int(row.get("auto_maint") or 0) else "mnt"
        markup = inline([
            [_btn("❌ Cancel Notice", f"mnt:cancel:{row['id']}"), _btn("⬅️ Back", back)],
            [_btn("🏠 Main Menu", "m:main")],
        ])
        return "\n".join(lines), markup

    def _maybe_turn_on_after_notice(self, db, notice_id):
        """Turn maintenance ON for a sent notice marked auto_maint."""
        from . import bot_store as bs
        from . import maintenance_notice as mn
        row = mn.get_notice(db, notice_id)
        if not row or not int(row.get("auto_maint") or 0):
            return False
        if row.get("status") != "sent":
            return False
        if int(row.get("sent") or 0) > 0 or int(row.get("failed") or 0) == 0:
            if not bs.maintenance_on(db):
                bs.set_setting(db, "maintenance", "1")
                bs.log_activity(db, "system", "bot.maintenance_on", f"notice:{notice_id}")
            return True
        return False

    def _handle_notice_callback(self, db, chat_id, message_id, admin, data):
        from . import maintenance_notice as mn
        from . import bot_store as bs
        parts = data.split(":")
        cmd = parts[1] if len(parts) > 1 else ""
        st = self._load_state(db, chat_id) or {}
        auto = bool(st.get("auto_maint"))
        if data == "mnt":
            if auto:
                self._save_state(db, chat_id, {"flow": "maint_notice", "auto_maint": True})
                self._notice_home(db, chat_id, message_id)
            else:
                self._save_state(db, chat_id, None)
                self._notice_home(db, chat_id, message_id)
            return
        if cmd == "d" and len(parts) >= 3:
            try:
                minutes = int(parts[2])
            except ValueError:
                minutes = 0
            if minutes < mn.MIN_MINUTES or minutes > mn.MAX_MINUTES:
                self._save_state(db, chat_id, {"flow": "maint_notice", "auto_maint": auto})
                self._notice_home(db, chat_id, message_id,
                                  note="⚠️ Pick a duration from 1 to 720 minutes.")
                return
            self._save_state(db, chat_id, {"flow": "maint_notice", "duration": minutes,
                                           "auto_maint": auto})
            self._notice_audience_screen(db, chat_id, message_id, minutes, auto=auto)
            return
        if cmd == "custom":
            self._save_state(db, chat_id, {"flow": "maint_custom", "auto_maint": auto})
            self._show(chat_id, message_id,
                       "<b>✏️ CUSTOM DURATION</b>\n\n"
                       "Send the maintenance minutes (1–720). Example: 45",
                       markup=inline([[_btn("⬅️ Back", "mnt")]]))
            return
        if cmd == "aud":
            duration = int(st.get("duration") or 30)
            self._save_state(db, chat_id, {"flow": "maint_notice", "duration": duration,
                                           "auto_maint": auto})
            self._notice_audience_screen(db, chat_id, message_id, duration, auto=auto)
            return
        if cmd == "a" and len(parts) >= 3 and parts[2] in ("all", "active"):
            duration = int(st.get("duration") or 30)
            audience = parts[2]
            self._save_state(db, chat_id, {"flow": "maint_notice", "duration": duration,
                                           "audience": audience, "auto_maint": auto})
            self._notice_when_screen(db, chat_id, message_id, duration, audience, auto=auto)
            return
        if cmd == "when":
            duration = int(st.get("duration") or 30)
            audience = st.get("audience") or "all"
            self._save_state(db, chat_id, {"flow": "maint_notice", "duration": duration,
                                           "audience": audience, "auto_maint": auto})
            self._notice_when_screen(db, chat_id, message_id, duration, audience, auto=auto)
            return
        if cmd == "w" and len(parts) >= 3:
            duration = int(st.get("duration") or 30)
            audience = st.get("audience") or "all"
            if parts[2] == "now":
                nid = mn.create_notice(db, audience, mn._now(), duration,
                                       mn.notice_text(duration), auto_maint=auto)
                self._save_state(db, chat_id, None)
                self._notice_preview(db, chat_id, message_id, mn.get_notice(db, nid), admin)
                return
            if parts[2] == "sched":
                self._save_state(db, chat_id, {"flow": "maint_time", "duration": duration,
                                               "audience": audience, "auto_maint": auto})
                auto_line = ("\n🛠️ Maintenance will turn ON when this notice is sent."
                             if auto else "")
                self._show(chat_id, message_id,
                           "<b>🕘 SCHEDULE MAINTENANCE</b>\n\n"
                           "Send the start time as HH:MM (24-hour). Example: 22:00"
                           f"{auto_line}",
                           markup=inline([[_btn("⬅️ Back", "mnt:when")]]))
                return
            self._save_state(db, chat_id, None)
            self._notice_home(db, chat_id, message_id)
            return
        if cmd == "send" and len(parts) >= 3:
            try:
                nid = int(parts[2])
            except ValueError:
                nid = 0
            row = mn.get_notice(db, nid)
            if not row:
                self._notice_home(db, chat_id, message_id,
                                  note="⚠️ This notice no longer exists.")
                return
            now_iso = mn._now()
            if row["status"] == "pending":
                if str(row["start_at"]) > now_iso:
                    if mn.claim(db, nid, "pending", "scheduled"):
                        bs.log_activity(db, f"tg:{admin['tg_id']}",
                                        "bot.notice_schedule", str(nid))
                        row = mn.get_notice(db, nid)
                        txt, markup = self._notice_scheduled_text(db, row)
                        self._show(chat_id, message_id, txt, markup=markup)
                        return
                elif mn.claim(db, nid, "pending", "sending"):
                    self._deliver_notice(db, nid)
                row = mn.get_notice(db, nid) or row
            elif row["status"] == "scheduled":
                if str(row["start_at"]) <= now_iso and mn.claim(db, nid, "scheduled", "sending"):
                    self._deliver_notice(db, nid)
                row = mn.get_notice(db, nid) or row
                if row["status"] == "scheduled":
                    txt, markup = self._notice_scheduled_text(
                        db, row, note="⏳ It is already scheduled.")
                    self._show(chat_id, message_id, txt, markup=markup)
                    return
            elif row["status"] == "sending":
                self._deliver_notice(db, nid)
                row = mn.get_notice(db, nid) or row
            if row["status"] == "sent":
                bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.notice_send", str(nid),
                                f"sent={int(row.get('sent') or 0)} "
                                f"failed={int(row.get('failed') or 0)}")
                turned_on = self._maybe_turn_on_after_notice(db, nid)
                lines = self._notice_report_lines(db, row)
                if turned_on:
                    lines += ["", "⏸️ Maintenance is now ON. New requests and new accounts are paused."]
                markup = self._notice_report_markup(row)
                if turned_on:
                    markup = inline([
                        [_btn("✅ We're Back Online", f"mnt:bo:{nid}"), _btn("🛠️ Maintenance", "mt")],
                        [_btn("🏠 Main Menu", "m:main")],
                    ])
                self._show(chat_id, message_id, "\n".join(lines), markup=markup)
                return
            if row["status"] == "cancelled":
                self._notice_home(db, chat_id, message_id, note="❌ This notice was cancelled.")
                return
            if row["status"] == "pending":
                self._notice_preview(db, chat_id, message_id, row, admin)
                return
            self._notice_home(db, chat_id, message_id)
            return
        if cmd == "cancel" and len(parts) >= 3:
            try:
                nid = int(parts[2])
            except ValueError:
                nid = 0
            if mn.cancel_notice(db, nid):
                bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.notice_cancel", str(nid))
                self._save_state(db, chat_id, None)
                self._notice_home(db, chat_id, message_id, note="❌ Notice cancelled.")
            else:
                self._notice_home(db, chat_id, message_id,
                                  note="⚠️ This notice can no longer be cancelled.")
            return
        if cmd == "bo" and len(parts) >= 3:
            try:
                nid = int(parts[2])
            except ValueError:
                nid = 0
            row = mn.get_notice(db, nid)
            if not row or row["status"] != "sent":
                self._notice_home(db, chat_id, message_id, note="⚠️ No sent notice found.")
                return
            if len(parts) >= 4 and parts[3] == "yes":
                if mn.back_already_sent(db, nid) or (
                        not mn.claim_back(db, nid)
                        and int((mn.get_notice(db, nid) or {}).get("back_sent") or 0) != 1):
                    self._notice_home(db, chat_id, message_id,
                                      note="✅ The back online message was already sent.")
                    return
                res = self._deliver_notice(db, nid, kind="back", text=mn.BACK_TEXT) or {}
                bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.notice_back_online", str(nid),
                                f"sent={res.get('sent', 0)} failed={res.get('failed', 0)}")
                self._show(chat_id, message_id,
                           "<b>📬 BACK ONLINE REPORT</b>\n\n"
                           f"✅ Sent: {int(res.get('sent') or 0)}\n"
                           f"❌ Failed: {int(res.get('failed') or 0)}",
                           markup=inline([[_btn("⬅️ Back", "mnt"), _btn("🏠 Main Menu", "m:main")]]))
                return
            count = len(self._broadcast_recipients(db, row["audience"]))
            self._show(chat_id, message_id,
                       "<b>✅ WE'RE BACK ONLINE</b>\n\n"
                       f"{esc(mn.BACK_TEXT)}\n\n"
                       f"👥 Send to {count} users?",
                       markup=inline([
                           [_btn("✅ Send Now", f"mnt:bo:{nid}:yes"), _btn("❌ Cancel", "mnt")],
                       ]))
            return
        self._save_state(db, chat_id, None)
        self._notice_home(db, chat_id, message_id)

    def _handle_maint_custom_text(self, db, chat_id, message_id, user, text):
        from . import maintenance_notice as mn
        if not self._is_owner(user["tg_id"]):
            self._save_state(db, chat_id, None)
            self._route_home(db, chat_id, message_id, user, False)
            return
        try:
            minutes = int(str(text).strip())
        except (TypeError, ValueError):
            minutes = 0
        if minutes < mn.MIN_MINUTES or minutes > mn.MAX_MINUTES:
            self._show(chat_id, message_id,
                       "<b>✏️ CUSTOM DURATION</b>\n\n"
                       "⚠️ Send a whole number from 1 to 720. Example: 45",
                       markup=inline([[_btn("⬅️ Back", "mnt")]]))
            return
        st = self._load_state(db, chat_id) or {}
        auto = bool(st.get("auto_maint"))
        self._save_state(db, chat_id, {"flow": "maint_notice", "duration": minutes,
                                       "auto_maint": auto})
        self._notice_audience_screen(db, chat_id, message_id, minutes, auto=auto)

    def _handle_maint_time_text(self, db, chat_id, message_id, user, st, text):
        from . import maintenance_notice as mn
        if not self._is_owner(user["tg_id"]):
            self._save_state(db, chat_id, None)
            self._route_home(db, chat_id, message_id, user, False)
            return
        duration = int(st.get("duration") or 30)
        audience = st.get("audience") or "all"
        auto = bool(st.get("auto_maint"))
        raw = str(text).strip()
        m = re.match(r"^(\d{1,2}):(\d{2})$", raw)
        hhmm = ""
        if m and int(m.group(1)) <= 23 and int(m.group(2)) <= 59:
            hhmm = f"{int(m.group(1)):02d}:{m.group(2)}"
        if not hhmm:
            self._show(chat_id, message_id,
                       "<b>🕘 SCHEDULE MAINTENANCE</b>\n\n"
                       "⚠️ Send the time as HH:MM (24-hour). Example: 22:00",
                       markup=inline([[_btn("⬅️ Back", "mnt:when")]]))
            return
        start_at, label = mn.next_start(datetime.now(timezone.utc), hhmm,
                                        self._admin_tz_name(db))
        msg = mn.notice_text(duration, start_hhmm=label)
        nid = mn.create_notice(db, audience, start_at, duration, msg, auto_maint=auto)
        self._save_state(db, chat_id, None)
        self._notice_preview(db, chat_id, message_id, mn.get_notice(db, nid), user)

    def _tick_maintenance_notices(self, now=None):
        from . import maintenance_notice as mn
        db = self._db()
        reports = []
        try:
            due_ids = [r["id"] for r in mn.due_notices(db, now=now)]
            todo = []
            for nid in due_ids:
                if mn.claim(db, nid, "scheduled", "sending"):
                    todo.append(nid)
            for r in mn.interrupted_sends(db):
                if r["id"] not in due_ids and r["id"] not in todo:
                    todo.append(r["id"])
            for nid in todo:
                rep = self._deliver_notice(db, nid)
                if rep:
                    reports.append(rep)
                    if rep.get("processed"):
                        nrow = mn.get_notice(db, nid)
                        turned_on = self._maybe_turn_on_after_notice(db, nid)
                        lines = self._notice_report_lines(
                            db, nrow, title="⏰ SCHEDULED NOTICE SENT")
                        if turned_on:
                            lines += ["", "⏸️ Maintenance is now ON. New requests and new accounts are paused."]
                        self._notify_admin(
                            "\n".join(lines),
                            markup=inline([[_btn("🛠️ Maintenance", "mt"),
                                            _btn("📢 Maintenance Notice", "mnt")],
                                           [_btn("🏠 Main Menu", "m:main")]]))
        except Exception as exc:
            print(f"telegram notice tick error: {exc!r}", file=sys.stderr, flush=True)
        finally:
            db.close()
        return reports

    # -- polling loop ---------------------------------------------------------
    def run(self, poll_timeout=30):
        setup_bot_api(self.api)
        try:
            self.startup_backup_check()
        except Exception as exc:
            print(f"telegram startup backup check error: {exc!r}", file=sys.stderr, flush=True)
        self._startup_torrent()
        offset = None
        last_reminder = 0
        while True:
            try:
                updates = self.api.get_updates(offset=offset, timeout=poll_timeout)
            except Exception as exc:
                retry = getattr(exc, "retry_after", None) or 5
                print(f"telegram poll error: {exc}", file=sys.stderr, flush=True)
                time.sleep(min(int(retry), 60))
                continue
            self._tick_server_live()
            now = time.time()
            if now - last_reminder >= 60:
                last_reminder = now
                try:
                    self._tick_reminders()
                    self._tick_service_alerts()
                    self._tick_vps_expiry()
                    self._tick_torrent()
                    self._tick_maintenance_notices()
                except Exception as exc:
                    print(f"telegram reminder error: {exc!r}", file=sys.stderr, flush=True)
                try:
                    self._tick_auto_backup()
                except Exception as exc:
                    print(f"telegram backup tick error: {exc!r}", file=sys.stderr, flush=True)
            for update in updates:
                self.handle(update)
                uid = update.get("update_id")
                if isinstance(uid, int):
                    offset = uid + 1


def main(argv=None):
    cfg = load_bot_config()
    token = cfg.get("BOT_TOKEN", "")
    admin_id = cfg.get("ADMIN_ID", "")
    if not token or not admin_id:
        print("telegram bot not configured: set BOT_TOKEN and ADMIN_ID in "
              "/etc/deizzen-stack/bot.env", file=sys.stderr, flush=True)
        return 1
    bot = Bot(TelegramAPI(token), admin_id, config=cfg)
    bot.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
