#!/usr/bin/env python3
"""Deizzen Stack Telegram bot — multi-user, inline buttons (Phase 2).

Long-polling (no webhook, no public port). All buttons are inline
buttons attached to the message; there is no reply keyboard. Users
type only usernames, passwords, custom values, questions and
broadcast text — everything else is a tap, and the same message is
edited where possible.

Phase 1 scope: welcome / How It Works / access-request flow, owner
approval (one or many pending requests, 8 per page, persistent
selections, confirm before applying), approved-user and owner
panels, and the ADMIN_CODE gate (ADMIN_ID checked on every admin
callback, code message deleted, wrong attempts limited, session
expires after 30 minutes idle). New users cannot create accounts
before approval — account creation arrives in Phase 2 and is
refused here with a friendly message.

Credentials from /etc/deizzen-stack/bot.env (mode 600):
    BOT_TOKEN=...
    ADMIN_ID=123456789
    ADMIN_CODE=...
    BOT_TIMEZONE=Africa/Accra
The token and admin code are never logged or committed.

Launched as a module so relative imports work:
    PYTHONPATH=/opt/deizzen-stack/lib python3 -m stack.telegram_bot
"""
import hashlib
import html
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

for _p in (
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."),
    "/opt/deizzen-stack/lib",
):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)
        break

BOT_ENV = os.environ.get("DEIZZEN_BOT_ENV", "/etc/deizzen-stack/bot.env")
API_BASE = "https://api.telegram.org"

OWNER_NAME = "DEIZZEN"
OWNER_USERNAME = "@deizzen"
OWNER_LINK = "https://t.me/deizzen"

PROTOCOLS = ("ssh", "vless", "vmess", "trojan")
PROTO_LABEL = {"ssh": "🔐 SSH", "vless": "🚀 VLESS", "vmess": "💎 VMESS", "trojan": "🔷 TROJAN"}

PAGE_SIZE = 8
MAX_CODE_ATTEMPTS = 5
ADMIN_IDLE_SECONDS = 1800  # 30 minutes

# Callback data is capped at 64 bytes by Telegram. Keep payloads tiny:
# short verbs + numeric ids only. Never put user text in callback data.
#   m:main  w:welcome  h:how  ra:request  cu:contact  up:userpanel
#   ap:adminpanel  ac:admincode  al:logout
#   rq:<page> req toggle  rs:all  rc:clear  rqa:approve  rqr:reject
#   rqac:confirm approve  rqrc:confirm reject  rqp:<page>
#   bk:<target> back navigation
CB_LIMIT = 64


def esc(text):
    """Escape user text for HTML parse mode."""
    return html.escape(str(text or ""), quote=False)


def _btn(text, callback=None, url=None):
    btn = {"text": text}
    if url:
        btn["url"] = url
    else:
        btn["callback_data"] = callback or ""
    return btn


def inline(rows):
    return {"inline_keyboard": rows}


# ------------------------------------------------------------------ config

def load_bot_config(path=None):
    """Read BOT_TOKEN / ADMIN_ID / ADMIN_CODE / BOT_TIMEZONE from bot.env."""
    path = path or BOT_ENV
    cfg = {}
    try:
        with open(path, encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip().strip("\ufeff")
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                # Tolerate spaces around '=' and stray quotes/CR from pastes.
                cfg[key.strip().upper()] = value.strip().strip('"').strip("'").strip()
    except OSError:
        return {}
    return cfg


def bot_configured(path=None):
    cfg = load_bot_config(path)
    return bool(cfg.get("BOT_TOKEN")) and bool(cfg.get("ADMIN_ID"))


BOT_ENV_KEYS = ("BOT_TOKEN", "ADMIN_ID", "ADMIN_CODE", "BOT_TIMEZONE")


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
    """Resolve BOT_TIMEZONE name to a tzinfo; fall back to UTC."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tz_name or "UTC")
    except Exception:
        return timezone.utc


def greeting_for_hour(hour):
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


def _code_matches(typed, expected):
    """Constant-time-ish compare; never log either value."""
    if not expected:
        return False
    digest = lambda v: hashlib.sha256(str(v).encode("utf-8")).hexdigest()
    return secrets.compare_digest(digest(typed), digest(expected))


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

    def send_document(self, chat_id, filename, data_bytes, caption=None):
        """sendDocument via multipart upload (used for backup exports)."""
        import uuid as _uuid
        boundary = "----deizzen" + _uuid.uuid4().hex
        def _field(name, value):
            return (f"--{boundary}\r\nContent-Disposition: form-data; "
                    f"name=\"{name}\"\r\n\r\n{value}\r\n").encode()
        body = _field("chat_id", str(chat_id))
        if caption:
            body += _field("caption", caption)
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f"name=\"document\"; filename=\"{filename}\"\r\n"
                 f"Content-Type: application/octet-stream\r\n\r\n").encode()
        body += bytes(data_bytes) + f"\r\n--{boundary}--\r\n".encode()
        url = f"{API_BASE}/bot{self.token}/sendDocument"
        req = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            err = RuntimeError(f"telegram sendDocument HTTP {exc.code}")
            err.code = exc.code
            raise err from None

    def delete_message(self, chat_id, message_id):
        try:
            return self._call("deleteMessage",
                              {"chat_id": chat_id, "message_id": message_id}, timeout=10)
        except Exception:
            return {}


# ------------------------------------------------------------------ account creation (Phase 2)

PROTO_TITLE = {"ssh": "SSH", "trojan": "TROJAN", "vmess": "VMESS", "vless": "VLESS"}
PROTO_EMOJI = {"ssh": "🔐", "trojan": "🔷", "vmess": "💎", "vless": "🚀"}
EXPIRY_OPTIONS = (1, 7, 30)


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


def _days_left(expires_at):
    if not expires_at:
        return "—", 0
    try:
        dt = datetime.strptime(str(expires_at)[:10], "%Y-%m-%d")
    except ValueError:
        return "—", 0
    left = (dt.date() - datetime.now().date()).days
    return dt.date().isoformat(), max(0, left)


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
            receipt = ssh_receipt_text(info, quota_bytes=lim["quota_bytes"])
        else:
            info = xray.create_xray_account(
                db, protocol, username, days=fields.get("days") or "30",
                notes=fields.get("notes", ""))
            lim = al.set_creation_limits(
                db, protocol, username,
                quota_gb=float(fields["quota_gb"]) if fields.get("quota_gb") else 0,
                device_limit=int(fields["device_limit"]) if fields.get("device_limit") else 0,
                speed_mbps=float(fields["speed_mbps"]) if fields.get("speed_mbps") else 0)
            link = xray.share_link(protocol, username, info["credential"])
            exp_date = str(info.get("expires_at") or "")[:10]
            lines = [
                f"✅ {PROTO_TITLE[protocol]} ACCOUNT CREATED",
                f"Username : {info['username']}",
                f"Credential : {info['credential']}",
                f"Xray ID : {info['email']}",
                f"Expires : {exp_date}",
                f"Bandwidth quota : {_fmt_gb(fields.get('quota_gb'))}",
                "",
                "📋 Share link :",
                link,
                "",
                "✅ [SUCCESS] Operation completed.",
            ]
            receipt = "\n".join(lines)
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
        f"🌤️ {greet}, {name}!\n"
        f"✨ Welcome to DEIZZEN STACK ✨\n\n"
        f"A VPS management system where you can create\n"
        f"and manage your own VPN accounts, right here\n"
        f"in Telegram.\n\n"
        f"🔐 SSH, Trojan, VMess and VLESS accounts\n"
        f"📊 Track your data and days left\n"
        f"🔗 Get your details and links any time\n"
        f"🔔 Reminders before expiry\n\n"
        f"━━━━━━━━━━━━━━━━\n"
        f"👑 MEET THE CREATOR\n"
        f"{OWNER_NAME} is the mind behind DEIZZEN STACK,\n"
        f"personally looking after the system and\n"
        f"the people who use it.\n\n"
        f"💬 {OWNER_USERNAME}\n"
        f"🔗 {OWNER_LINK}\n"
        f"Questions or help? Message me any time.\n"
        f"━━━━━━━━━━━━━━━━"
    )


def welcome_markup():
    return inline([
        [_btn("🚀 Request Access", "ra"), _btn("💡 How It Works", "h")],
        [_contact_btn()],
    ])


def how_text():
    return (
        "💡 Getting connected is simple\n\n"
        "1️⃣ Tap Request Access to ask to join\n"
        "2️⃣ DEIZZEN reviews your request\n"
        "3️⃣ We message you once you're approved\n"
        "4️⃣ Pick SSH, Trojan, VMess or VLESS\n"
        "5️⃣ Choose your account details\n"
        "6️⃣ Add them to your VPN app, such as\n"
        "   HTTP Custom, HTTP Injector or NetMod\n"
        "   (v2rayNG also works for VMess, VLESS\n"
        "   and Trojan), then connect\n\n"
        f"🤝 Need help? {OWNER_LINK}"
    )


def how_markup():
    return inline([
        [_btn("🚀 Request Access", "ra"), _contact_btn("💬 Contact")],
        [_btn("⬅️ Back", "w")],
    ])


def pending_text(first_name):
    return (
        f"⏳ Your request is still under review, {esc(first_name or 'there')}.\n\n"
        f"DEIZZEN is looking at it and we'll message you as soon as "
        f"there's an answer.\n\n"
        f"⏳ Taking longer than expected?\n"
        f"Reach the owner: {OWNER_USERNAME}"
    )


def approved_text(first_name):
    return (
        f"🎉 Good news, {esc(first_name or 'there')}! Your access is approved.\n\n"
        f"Welcome to DEIZZEN STACK — your panel is ready whenever you are."
    )


def rejected_text(first_name):
    return (
        f"💙 Thank you for your interest, {esc(first_name or 'there')}.\n\n"
        f"Your access request was not approved this time. If you think "
        f"this is a mistake, or you'd like to talk it over, DEIZZEN "
        f"would love to hear from you."
    )


def blocked_text(first_name, status):
    word = "blocked" if status == "blocked" else "suspended"
    return (
        f"🔒 {esc(first_name or 'there')}, your access is currently {word}.\n\n"
        f"Nothing has been deleted — this is just a pause on access. "
        f"If you believe this is a mistake, please reach out to DEIZZEN."
    )


def status_markup(first_name, status):
    if status == "approved":
        return inline([[_btn("🚀 Get Started", "m:main")]])
    if status == "pending":
        return inline([[_contact_btn("💬 Contact Owner")]])
    if status in ("blocked", "suspended"):
        return inline([[_contact_btn("💬 Contact Owner")]])
    # new / rejected
    return inline([
        [_btn("🚀 Request Access", "ra"), _contact_btn("💬 Contact Owner")],
        [_btn("⬅️ Back", "w")],
    ])


def main_text(user, is_owner):
    name = esc(user.get("first_name") or "there") if user else "there"
    if is_owner:
        return (
            f"🏠 Main Menu\n\n"
            f"Hello, {name} 👋\n"
            f"Your User Panel is ready, and the Admin Panel is "
            f"just a tap away."
        )
    return (
        f"🏠 Main Menu\n\n"
        f"Hello, {name} 👋\n"
        f"Welcome to your panel — tap 🚀 Get Started to open your "
        f"dashboard and create your first account."
    )


def main_markup(is_owner):
    rows = [[_btn("🚀 Get Started", "db"), _btn("👤 User Panel", "up")]]
    if is_owner:
        rows.append([_btn("🛡️ Admin Panel", "ap")])
    rows.append([_contact_btn()])
    return inline(rows)


def dashboard_text(user):
    name = esc(user.get("first_name") or "there") if user else "there"
    return (
        f"✨ Hello {name}, what would you like to create?\n"
        f"Choose an account type below."
    )


def dashboard_markup():
    return inline([
        [_btn("🔐 SSH", "c:ssh"), _btn("🛡️ Trojan", "c:trojan")],
        [_btn("💎 VMess", "c:vmess"), _btn("🚀 VLESS", "c:vless")],
        [_btn("☰ Menu", "mn")],
    ])


def menu_text():
    return "☰ Your menu"


def menu_markup(unread=0):
    notif = f"🔔 Notifications ({unread})" if unread else "🔔 Notifications"
    return inline([
        [_btn("📂 My Accounts", "ma"), _btn(notif, "nt")],
        [_btn("👤 My Profile", "pf"), _btn("❓ Help", "hl")],
        [_btn("⬅️ Back to Dashboard", "db")],
    ])


def help_text():
    return (
        "❓ Help — getting connected\n\n"
        "1️⃣ Pick SSH, Trojan, VMess or VLESS on your dashboard\n"
        "2️⃣ Choose a username, expiry and devices\n"
        "3️⃣ Tap 📋 Copy All, then paste the details into your\n"
        "   VPN app (HTTP Custom, HTTP Injector, NetMod —\n"
        "   or v2rayNG for VMess, VLESS and Trojan)\n"
        "4️⃣ Connect and enjoy 🎉\n\n"
        f"🤝 Need help? Message DEIZZEN: {OWNER_USERNAME}\n"
        f"🔗 {OWNER_LINK}"
    )


def help_markup():
    return inline([
        [_contact_btn("💬 Contact Owner")],
        [_btn("💡 How It Works", "h")],
        [_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")],
    ])


def expiry_options(plan):
    max_days = int((plan or {}).get("max_days") or 30)
    opts = [d for d in EXPIRY_OPTIONS if d <= max_days]
    return opts or [max_days]


def device_options(plan):
    max_dev = int((plan or {}).get("max_devices") or 0)
    if max_dev <= 0:
        return [1, 2]
    return list(range(1, min(max_dev, 4) + 1))


def wiz_intro_text(protocol):
    emoji = PROTO_EMOJI.get(protocol, "🔐")
    title = PROTO_TITLE.get(protocol, protocol.upper())
    return (
        f"{emoji} Let's set up your {title} account.\n"
        f"It takes less than a minute.\n"
        f"👤 Type the username you'd like:"
    )


def wiz_password_text(username):
    return (
        f"🔑 Great choice, {esc(username)}! Now pick a password,\n"
        f"or tap 🎲 Auto.\n"
        f"3 to 12 characters — simple ones like 123 are fine."
    )


def wiz_expiry_text(protocol):
    return "📅 How long should your account last?"


def wiz_devices_text():
    return "📱 How many devices will you connect?"


def wiz_review_text(protocol, answers, plan):
    emoji = PROTO_EMOJI.get(protocol, "🔐")
    title = PROTO_TITLE.get(protocol, protocol.upper())
    lines = [
        "🔎 Almost there! Check your details.",
        f"{emoji} {title} account",
        f"👤 Username: {esc(answers.get('username') or '—')}",
    ]
    if protocol == "ssh":
        lines.append(f"🔑 Password: {esc(answers.get('password') or '—')}")
    days = answers.get("days") or "—"
    lines.append(f"📅 Expiry: {esc(str(days))} day(s)")
    if protocol == "ssh":
        lines.append(f"📱 Devices: {esc(str(answers.get('device_limit') or '—'))}")
    lines.append(f"📊 Data: {_fmt_gb((plan or {}).get('quota_gb'))}")
    if (plan or {}).get("speed_mbps"):
        lines.append(f"⚡ Speed: {esc(str(plan.get('speed_mbps')))} Mbps")
    lines.append("")
    lines.append("Happy with everything? Tap ✅ Create.")
    return "\n".join(lines)


def wiz_markup(protocol, step, plan):
    rows = []
    if step == "password":
        rows.append([_btn("🎲 Auto", "ca")])
    elif step == "expiry":
        row = [_btn(f"{d} day" + ("s" if d != 1 else ""), f"ce:{d}") for d in expiry_options(plan)]
        rows.append(row[:2])
        if len(row) > 2:
            rows.append(row[2:])
    elif step == "devices":
        row = [_btn(str(d), f"cd:{d}") for d in device_options(plan)]
        rows.append(row[:2])
        if len(row) > 2:
            rows.append(row[2:])
    elif step == "review":
        rows.append([_btn("✅ Create", "cc"), _btn("❌ Cancel", "cx")])
    nav = [_btn("⬅️ Back", "cb")]
    if step != "review":
        nav.append(_btn("❌ Cancel", "cx"))
    nav.append(_btn("🏠 Main Menu", "m:main"))
    rows.append(nav)
    return inline(rows)


def done_text(protocol):
    emoji = PROTO_EMOJI.get(protocol, "🔐")
    title = PROTO_TITLE.get(protocol, protocol.upper())
    return f"🎉 All done! Your {title} account is ready {emoji}\n\nTap 📋 Copy All to copy the full details, title included."


def done_markup(protocol):
    return inline([
        [_btn("📋 Copy All", f"cp:{protocol}"), _btn("🔗 Links", f"lk:{protocol}")],
        [_btn("➕ Create Another", "db"), _btn("🏠 Main Menu", "m:main")],
    ])


def receipt_blocks(receipt):
    """Split a receipt into Telegram-safe blocks, title first."""
    text = str(receipt or "")
    if len(text) <= 3500:
        return [text]
    blocks, current = [], []
    for line in text.splitlines():
        if current and len("\n".join(current)) + len(line) + 1 > 3500:
            blocks.append("\n".join(current))
            current = []
        current.append(line)
    if current:
        blocks.append("\n".join(current))
    return blocks


def receipt_message(receipt):
    """HTML message with the whole receipt in monospace blocks.

    Telegram copy only works on code text, so the title lives inside
    the block, never above it. Long receipts split, never truncate.
    """
    return "\n\n".join(f"<code>{esc(block)}</code>" for block in receipt_blocks(receipt))


def user_panel_text(user):
    name = esc(user.get("first_name") or "there") if user else "there"
    return (
        f"👤 Your User Panel\n\n"
        f"Hello, {name} 👋\n\n"
        f"Tap 🚀 Get Started to open your dashboard, or use the "
        f"menu below. 📂 My Accounts, 🔔 Notifications and "
        f"👤 My Profile arrive in the next phase."
    )


def user_panel_markup(unread=0):
    notif = f"🔔 Notifications ({unread})" if unread else "🔔 Notifications"
    return inline([
        [_btn("🚀 Get Started", "db"), _btn("☰ Menu", "mn")],
        [_btn("📂 My Accounts", "ma"), _btn(notif, "nt")],
        [_btn("👤 My Profile", "pf"), _btn("❓ Help", "hl")],
        [_btn("⬅️ Back", "m:main"), _btn("🏠 Main Menu", "m:main")],
    ])


def soon_markup(back="m:main"):
    return inline([
        [_btn("⬅️ Back", back), _btn("🏠 Main Menu", "m:main")],
    ])


def admin_panel_text(pending_count):
    return (
        f"👋 Welcome back, Admin.\n\n"
        f"📨 Pending requests: {pending_count}"
    )


def admin_panel_markup(pending_count, renewal_count=0):
    return inline([
        [_btn(f"📨 Requests ({pending_count})", "rq:0"), _btn(f"🔄 Renewals ({renewal_count})", "rn:0")],
        [_btn("👥 Users", "us:0"), _btn("🗂️ Accounts", "aa:0")],
        [_btn("📦 Plans", "pl"), _btn("📊 Server", "sv")],
        [_btn("📢 Broadcast", "bc"), _btn("🔔 Alerts", "alrt")],
        [_btn("🧾 Activity Log", "lg:0"), _btn("💾 Backup", "bk")],
        [_btn("⏸️ Maintenance", "mt"), _btn("🚪 Log out", "al")],
        [_btn("🏠 Main Menu", "m:main")],
    ])


def admin_code_text():
    return (
        "🛡️ Admin Panel\n\n"
        "Please type your admin code to continue.\n"
        "Your code message will be deleted straight away, and "
        "this session expires after 30 minutes without a tap."
    )


def admin_code_markup():
    return inline([
        [_btn("⬅️ Back", "m:main"), _btn("🏠 Main Menu", "m:main")],
    ])


def request_received_text(first_name):
    return (
        f"✅ Thank you, {esc(first_name or 'there')}. Your request is in!\n\n"
        f"It's now waiting for review, and we'll message\n"
        f"you as soon as there's an answer.\n\n"
        f"⏳ Taking longer than expected?\n"
        f"Reach the owner: {OWNER_USERNAME}"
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
        return "📨 Pending requests: 0\n\n🎉 All caught up — no requests waiting.", []
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(0, page), pages - 1)
    start = page * PAGE_SIZE
    chunk = pending[start:start + PAGE_SIZE]
    if total == 1:
        u = chunk[0]
        text = (
            f"📨 Pending requests: 1\n\n"
            f"👤 {esc(_user_label(u))}\n"
            f"🆔 {u['tg_id']}   🕒 {esc(_fmt_time(u.get('requested_at'), tz_name))}"
        )
        rows = [
            [_btn("✅ Approve", f"rqa"), _btn("❌ Reject", f"rqr")],
            [_btn("💬 Ask a Question", "soon:req")],
            [_btn("⬅️ Back", "ap")],
        ]
        return text, rows
    lines = [f"📨 Pending requests: {total}", f"Selected: {len(selected)}", ""]
    rows = []
    for u in chunk:
        mark = "☑️" if u["tg_id"] in selected else "⬜"
        lines.append(f"{mark} {esc(_user_label(u))}")
        rows.append([_btn(f"{mark} {esc(_user_label(u))}", f"rq:{u['tg_id']}")])
    nav = []
    if page > 0:
        nav.append(_btn("◀️ Prev", f"rqp:{page - 1}"))
    if page < pages - 1:
        nav.append(_btn("Next ▶️", f"rqp:{page + 1}"))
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
    lines = [f"📨 {verb.capitalize()} {len(names)} request(s)?", ""]
    for n in names[:20]:
        lines.append(f"• {esc(n)}")
    if len(names) > 20:
        lines.append(f"… and {len(names) - 20} more")
    lines.append("")
    lines.append("Nothing is sent until you confirm.")
    return "\n".join(lines)


def confirm_markup(action):
    cb = "rqac" if action == "approve" else "rqrc"
    return inline([
        [_btn("✅ Confirm", cb), _btn("❌ Cancel", "rq:0")],
        [_btn("⬅️ Back", "ap")],
    ])


def error_text():
    return (
        "💙 Sorry about that — something went wrong on our side.\n\n"
        "Please tap Back and try again, or message DEIZZEN if it "
        "keeps happening."
    )


def error_markup(back="m:main"):
    return inline([
        [_btn("⬅️ Back", back)],
        [_contact_btn("💬 Contact DEIZZEN")],
    ])


# ------------------------------------------------------------------ bot

class Bot:
    """Phase 1 multi-user bot.

    Backwards-compatible constructor: Bot(api, admin_id) as before,
    plus optional config (ADMIN_CODE / BOT_TIMEZONE) and an injected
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

    # -- config ---------------------------------------------------------
    def _cfg(self, key, default=""):
        return (self.config.get(key) or default) if isinstance(self.config, dict) else default

    def _tz_name(self):
        return self._cfg("BOT_TIMEZONE", "UTC") or "UTC"

    def _admin_code(self):
        return self._cfg("ADMIN_CODE", "")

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

    def _notify_admin(self, text):
        try:
            self._send(int(self.admin_id), text)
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
            user = bs.upsert_user(db, user_id, first_name, username)
            is_owner = self._is_owner(user_id)

            cmd = text.split()[0].lower() if text else ""
            if cmd in ("/cancel", "cancel"):
                self._save_state(db, chat_id, None)
                self._show_main(db, chat_id, None, user, is_owner)
                return
            if cmd == "/start" or text == "":
                if not text and cmd != "/start":
                    # Plain text with no active flow: route by status below.
                    pass
                self._route_home(db, chat_id, message_id, user, is_owner)
                return

            # Typed input only matters inside an active flow.
            st = self._load_state(db, chat_id) or {}
            flow = st.get("flow")
            if flow == "admin_code" and is_owner:
                self._handle_admin_code(db, chat_id, message_id, user_id, text)
                return
            if text.lower() in ("create account", "➕ create account"):
                if is_owner or (user.get("status") == "approved"):
                    self._show_dashboard(db, chat_id, message_id, user)
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
                return
            if flow == "admin_search":
                kind = st.get("kind") or "users"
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
    def _route_home(self, db, chat_id, message_id, user, is_owner):
        status = (user.get("status") or "new") if user else "new"
        if is_owner:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, main_text(user, True), markup=main_markup(True))
            return
        if status == "approved":
            self._show(chat_id, message_id, main_text(user, False), markup=main_markup(False))
        elif status == "pending":
            self._show(chat_id, message_id, pending_text(user.get("first_name")),
                       markup=inline([[_contact_btn("💬 Contact Owner")]]))
        elif status == "rejected":
            self._show(chat_id, message_id, rejected_text(user.get("first_name")),
                       markup=status_markup(user.get("first_name"), "rejected"))
        elif status in ("blocked", "suspended"):
            self._show(chat_id, message_id, blocked_text(user.get("first_name"), status),
                       markup=status_markup(user.get("first_name"), status))
        else:
            self._show_welcome(chat_id, message_id, user)

    def _show_welcome(self, chat_id, message_id, user):
        first = (user.get("first_name") if user else "") or "there"
        self._show(chat_id, message_id, welcome_text(first, self._tz_name()),
                   markup=welcome_markup())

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
            status = user.get("status") or "new"

            # Admin surfaces: ADMIN_ID + live session, checked EVERY time.
            _is_admin_decision = data.startswith(("rq", "rs", "rc", "rn", "us:", "ud:", "ua:", "pl", "aa:", "ad:", "sv", "so", "sw", "aj:", "bc", "ba:", "bd:", "alrt", "lg:", "bk", "bu:", "br:", "mt")) or data.startswith(("rr:a:", "rr:d:")) or data in ("ap", "al")
            if _is_admin_decision:
                if not is_owner or not bs.admin_session(db, user_id, ADMIN_IDLE_SECONDS):
                    self.api.answer_callback(cb.get("id", ""), "Please enter your admin code first.", show_alert=True)
                    if is_owner:
                        self._prompt_admin_code(db, chat_id, message_id)
                    else:
                        self._show(chat_id, message_id, "🔒 This area is for DEIZZEN only.",
                                   markup=error_markup())
                    return
                bs.touch_admin_session(db, user_id)

            if data == "w":
                self._save_state(db, chat_id, None)
                self._show_welcome(chat_id, message_id, user)
            elif data == "h":
                self._show(chat_id, message_id, how_text(), markup=how_markup())
            elif data == "ra":
                self._handle_request_access(db, chat_id, message_id, user, is_owner)
            elif data == "m:main":
                if is_owner or status == "approved":
                    self._show_main(db, chat_id, message_id, user, is_owner)
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "up":
                if is_owner or status == "approved":
                    self._show(chat_id, message_id, user_panel_text(user), markup=user_panel_markup(bs.unread_count(db, user["tg_id"])))
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "ap":
                self._show_admin_panel(db, chat_id, message_id)
            elif data == "al":
                bs.end_admin_session(db, user_id)
                self._save_state(db, chat_id, None)
                self._show(chat_id, message_id, "🔒 Admin session ended. See you soon!",
                           markup=main_markup(is_owner))
            elif data == "db":
                if is_owner or status == "approved":
                    self._show_dashboard(db, chat_id, message_id, user)
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "mn":
                if is_owner or status == "approved":
                    self._show(chat_id, message_id, menu_text(), markup=menu_markup(bs.unread_count(db, user["tg_id"])))
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data in ("ma", "nt", "pf", "hl"):
                if is_owner or status == "approved":
                    if data == "ma":
                        self._show_my_accounts(db, chat_id, message_id, user)
                    elif data == "nt":
                        self._show_notifications(db, chat_id, message_id, user)
                    elif data == "pf":
                        self._show_profile(db, chat_id, message_id, user)
                    else:
                        self._show(chat_id, message_id, help_text(), markup=help_markup())
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data.startswith(("ac:", "sd:", "rn:", "rr:")):
                self._handle_account_callback(db, chat_id, message_id, user, is_owner, data)
            elif data.startswith("c:"):
                self._start_create(db, chat_id, message_id, user, is_owner, data.split(":", 1)[1])
            elif data in ("ca", "cb", "cc", "cx") or data.startswith(("ce:", "cd:", "cp:", "lk:")):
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
            elif data == "pl":
                self._show_plans(db, chat_id, message_id, user)
            elif data.startswith("sv") or data.startswith("so") or data.startswith("sw"):
                self._handle_server_callback(db, chat_id, message_id, user, data)
            elif data.startswith("us:") or data.startswith("ud:") or data.startswith("ua:"):
                self._handle_admin_users(db, chat_id, message_id, user, data)
            elif data.startswith("aa:") or data.startswith("ad:"):
                self._handle_admin_accounts(db, chat_id, message_id, user, data)
            elif data == "bc" or data.startswith(("ba:", "bd:")):
                self._handle_broadcast(db, chat_id, message_id, user, data)
            elif data == "alrt":
                self._show_alerts(db, chat_id, message_id)
            elif data.startswith("lg:"):
                try:
                    _pg = int(data.split(":", 1)[1])
                except ValueError:
                    _pg = 0
                self._show_activity_log(db, chat_id, message_id, _pg)
            elif data == "bk" or data.startswith(("bu:", "br:")):
                self._handle_backup(db, chat_id, message_id, user, data)
            elif data == "mt":
                self._handle_maintenance(db, chat_id, message_id, user)
            elif data.startswith("soon"):
                back = "ap" if data == "soon:admin" else "m:main"
                self._show(chat_id, message_id,
                           "🚧 This arrives in a later phase.\n\n"
                           "Your accounts and panel are safe — this part "
                           "is on its way in the next update.",
                           markup=soon_markup(back))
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
        if is_owner or status == "approved":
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
                       "New requests are paused for a short while — please try again soon. "
                       "Existing accounts keep working as normal.",
                       markup=inline([[_contact_btn("💬 Contact Owner")]]))
            return
        # new or rejected -> one pending request
        updated = bs.request_access(db, user["tg_id"])
        bs.log_activity(db, f"tg:{user['tg_id']}", "bot.request_access", str(user["tg_id"]))
        self._show(chat_id, message_id, request_received_text(updated.get("first_name")),
                   markup=inline([[_contact_btn("💬 Contact Owner")]]))
        self._notify_admin(
            f"📨 New access request\n👤 {esc(_user_label(updated))}\n🆔 {updated['tg_id']}")

    # -- admin code ---------------------------------------------------------
    def _prompt_admin_code(self, db, chat_id, message_id):
        from . import bot_store as bs
        bs.begin_admin_attempts(db, self.admin_id)
        self._save_state(db, chat_id, {"flow": "admin_code"})
        self._show(chat_id, message_id, admin_code_text(), markup=admin_code_markup())

    def _handle_admin_code(self, db, chat_id, message_id, user_id, text):
        from . import bot_store as bs
        # Delete the typed code message first, whatever happens next.
        if message_id:
            self.api.delete_message(chat_id, message_id)
        expected = self._admin_code()
        if not expected:
            self._save_state(db, chat_id, None)
            self._show(chat_id, None,
                       "🛡️ Admin code is not set yet.\n\n"
                       "Set ADMIN_CODE in /etc/deizzen-stack/bot.env (mode 600), "
                       "then restart the bot service.",
                       markup=error_markup())
            self._notify_admin("⚠️ Admin Panel opened but ADMIN_CODE is not set in bot.env.")
            return
        if _code_matches(text, expected):
            bs.start_admin_session(db, user_id)
            self._save_state(db, chat_id, None)
            bs.log_activity(db, f"tg:{user_id}", "bot.admin_login")
            self._show_admin_panel(db, chat_id, message_id)
            return
        attempts = bs.record_failed_attempt(db, user_id)
        if attempts >= MAX_CODE_ATTEMPTS:
            bs.end_admin_session(db, user_id)
            self._save_state(db, chat_id, None)
            self._show(chat_id, None,
                       "🔒 Too many wrong codes — please wait a moment and try again from Main Menu.",
                       markup=main_markup(True))
            self._notify_admin(f"⚠️ Admin code attempts exceeded ({attempts} wrong tries).")
            return
        remaining = MAX_CODE_ATTEMPTS - attempts
        self._show(chat_id, None,
                   f"🔑 That code wasn't right. {remaining} attempt(s) left — please type it again.",
                   markup=admin_code_markup())

    # -- admin requests screens --------------------------------------------
    def _show_admin_panel(self, db, chat_id, message_id):
        self._save_state(db, chat_id, None)
        from . import bot_store as bs
        pending = bs.pending_users(db)
        renewals = bs.list_pending_renewals(db)
        self._show(chat_id, message_id, admin_panel_text(len(pending)),
                   markup=admin_panel_markup(len(pending), len(renewals)))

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
            bs.notify(db, u["tg_id"], f"access_{new_status}",
                      "🎉 Your access is approved!" if action == "approve"
                      else "💙 Your access request was not approved this time.")
            bs.log_activity(db, f"tg:{admin_tg_id}", f"bot.request_{verb}", str(u["tg_id"]))
            try:
                if action == "approve":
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
                   f"✅ {verb.capitalize()}d {len(chosen)} request(s).\n\n{names}",
                   markup=inline([
                       [_btn(f"📨 Requests ({len(bs.pending_users(db))})", "rq:0"),
                        _btn("🛡️ Admin Panel", "ap")],
                       [_btn("🏠 Main Menu", "m:main")],
                   ]))

    # -- dashboard + account creation wizard (Phase 2) ---------------------
    def _can_create(self, user, is_owner):
        return bool(is_owner or (user and user.get("status") == "approved"))

    def _show_dashboard(self, db, chat_id, message_id, user):
        self._save_state(db, chat_id, None)
        self._show(chat_id, message_id, dashboard_text(user), markup=dashboard_markup())

    def _wiz_step(self, protocol, answers):
        if not answers.get("username"):
            return "username"
        if protocol == "ssh" and not answers.get("password"):
            return "password"
        if not answers.get("days"):
            return "expiry"
        if protocol == "ssh" and not answers.get("device_limit"):
            return "devices"
        return "review"

    def _show_wiz(self, db, chat_id, message_id, user, st):
        protocol = st.get("protocol") or "ssh"
        answers = st.get("answers") or {}
        plan = _plan_for(db, user)
        step = self._wiz_step(protocol, answers)
        st["step"] = step
        self._save_state(db, chat_id, st)
        if step == "username":
            text = wiz_intro_text(protocol)
        elif step == "password":
            text = wiz_password_text(answers.get("username") or "")
        elif step == "expiry":
            text = wiz_expiry_text(protocol)
        elif step == "devices":
            text = wiz_devices_text()
        else:
            text = wiz_review_text(protocol, answers, plan)
        self._show(chat_id, message_id, text, markup=wiz_markup(protocol, step, plan))

    def _start_create(self, db, chat_id, message_id, user, is_owner, protocol):
        from . import bot_store as bs
        if protocol not in PROTOCOLS:
            self._show_dashboard(db, chat_id, message_id, user)
            return
        if not self._can_create(user, is_owner):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        if bs.maintenance_on(db) and not is_owner:
            self._show(chat_id, message_id,
                       "🛠️ We're doing a little maintenance right now.\n\n"
                       "New accounts are paused for a short while — please try again soon. "
                       "Existing connections keep working as normal.",
                       markup=inline([[_btn("✨ Dashboard", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        plan = _plan_for(db, user)
        count = bs.count_user_accounts(db, user["tg_id"]) if user else 0
        max_accounts = int((plan or {}).get("max_accounts") or 0)
        if max_accounts and count >= max_accounts:
            self._show(chat_id, message_id,
                       f"📂 You've reached your plan limit of {max_accounts} account(s).\n\n"
                       f"Message DEIZZEN at {OWNER_USERNAME} if you'd like more.",
                       markup=inline([[_btn("⬅️ Back", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        st = {"flow": "create", "protocol": protocol, "answers": {}, "step": "username"}
        self._show_wiz(db, chat_id, message_id, user, st)

    def _wiz_error(self, db, chat_id, message_id, user, st, message):
        protocol = st.get("protocol") or "ssh"
        plan = _plan_for(db, user)
        step = self._wiz_step(protocol, st.get("answers") or {})
        self._show(chat_id, message_id, f"💙 {esc(message)}\n\nPlease try again.",
                   markup=wiz_markup(protocol, step, plan))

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
        step = self._wiz_step(protocol, answers)
        if step == "username":
            clean, err = validate_field(protocol, "username", text)
            if err:
                self._wiz_error(db, chat_id, message_id, user, st, err)
                return
            if username_taken(db, protocol, clean):
                self._wiz_error(db, chat_id, message_id, user, st,
                                f"That username is already taken for {PROTO_TITLE[protocol]}. Please pick another one.")
                return
            answers["username"] = clean
        elif step == "password":
            clean, err = validate_field(protocol, "password", text)
            if err:
                self._wiz_error(db, chat_id, message_id, user, st, err)
                return
            answers["password"] = clean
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
        plan = _plan_for(db, user)
        if data == "cx":
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       "❌ No problem — nothing was created.\n\nYour dashboard is ready whenever you are.",
                       markup=inline([[_btn("✨ Dashboard", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        if data == "cb":
            step = self._wiz_step(protocol, answers)
            if step == "username":
                self._show_dashboard(db, chat_id, message_id, user)
                return
            if step == "password":
                answers.pop("password", None)
            elif step == "expiry":
                answers.pop("days", None)
                if protocol == "ssh":
                    answers.pop("password", None)
            elif step == "devices":
                answers.pop("device_limit", None)
                answers.pop("days", None)
            elif step == "review":
                answers.pop("device_limit", None)
                if protocol != "ssh":
                    answers.pop("days", None)
            st["answers"] = answers
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        if data == "ca":
            if self._wiz_step(protocol, answers) != "password":
                self._show_wiz(db, chat_id, message_id, user, st)
                return
            from . import ssh_accounts as sshmod
            answers["password"] = sshmod._generate_password(8)
            st["answers"] = answers
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        if data.startswith("ce:"):
            if self._wiz_step(protocol, answers) != "expiry":
                self._show_wiz(db, chat_id, message_id, user, st)
                return
            try:
                days = int(data.split(":", 1)[1])
            except ValueError:
                days = 0
            if days not in expiry_options(plan):
                self._wiz_error(db, chat_id, message_id, user, st,
                                f"Your plan allows up to {plan.get('max_days') if plan else 30} day(s).")
                return
            answers["days"] = days
            st["answers"] = answers
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        if data.startswith("cd:"):
            if self._wiz_step(protocol, answers) != "devices":
                self._show_wiz(db, chat_id, message_id, user, st)
                return
            try:
                devices = int(data.split(":", 1)[1])
            except ValueError:
                devices = 0
            if devices not in device_options(plan):
                self._wiz_error(db, chat_id, message_id, user, st,
                                f"Your plan allows up to {plan.get('max_devices') if plan else 2} device(s).")
                return
            answers["device_limit"] = devices
            st["answers"] = answers
            self._show_wiz(db, chat_id, message_id, user, st)
            return
        if data == "cc":
            self._create_now(db, chat_id, message_id, user, st)
            return
        self._show_wiz(db, chat_id, message_id, user, st)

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
        plan = _plan_for(db, user)
        if bs.maintenance_on(db) and not self._is_owner(user["tg_id"]):
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id,
                       "🛠️ Maintenance is on — new accounts are paused for a short while. Please try again soon.",
                       markup=inline([[_btn("✨ Dashboard", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        try:
            max_accounts = int((plan or {}).get("max_accounts") or 0)
            if max_accounts and bs.count_user_accounts(db, user["tg_id"]) >= max_accounts:
                self._save_state(db, chat_id, None)
                self._show(chat_id, message_id,
                           f"📂 You've reached your plan limit of {max_accounts} account(s).",
                           markup=inline([[_btn("✨ Dashboard", "db"), _btn("🏠 Main Menu", "m:main")]]))
                return
            if username_taken(db, protocol, answers.get("username") or ""):
                self._save_state(db, chat_id, None)
                self._show(chat_id, message_id,
                           "💙 That username was just taken by someone else. Please pick another one.",
                           markup=inline([[_btn("✨ Dashboard", "db"), _btn("🏠 Main Menu", "m:main")]]))
                return
            fields = {
                "username": answers.get("username"),
                "days": answers.get("days") or 30,
                "password": answers.get("password"),
                "device_limit": answers.get("device_limit") or 0,
                "quota_gb": (plan or {}).get("quota_gb") or 0,
                "speed_mbps": (plan or {}).get("speed_mbps") or 0,
                "notes": "created via Telegram bot",
            }
            receipt, account_id = create_account(protocol, fields, db=db, tg_id=user["tg_id"])
        except (ValueError, RuntimeError) as exc:
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, f"💙 {esc(str(exc))}\n\nNothing was created — please try again.",
                       markup=inline([[_btn("✨ Dashboard", "db"), _btn("🏠 Main Menu", "m:main")]]))
            return
        self._save_state(db, chat_id, {"flow": "done", "protocol": protocol,
                                       "receipt": receipt, "account_id": account_id})
        bs.log_activity(db, f"tg:{user['tg_id']}", f"bot.create_{protocol}",
                        answers.get("username") or "")
        try:
            bs.notify(db, user["tg_id"], "account_ready",
                      f"🎉 Your {PROTO_TITLE[protocol]} account '{answers.get('username')}' is ready!")
        except Exception:
            pass
        self._show(chat_id, message_id,
                   f"{done_text(protocol)}\n\n{receipt_message(receipt)}",
                   markup=done_markup(protocol))

    # -- My Accounts / notifications / profile (Phase 3) -------------------
    def _acct_status_dot(self, row):
        status = (row.get("status") or "active").lower()
        if status == "suspended":
            return "⏸️"
        if status == "expired":
            return "🔴"
        _days, left = _days_left(row.get("expires_at"))
        return "🟡" if left <= 3 else "🟢"

    def _show_my_accounts(self, db, chat_id, message_id, user):
        from . import bot_store as bs
        accts = bs.user_accounts(db, user["tg_id"])
        if not accts:
            self._show(chat_id, message_id,
                       "📂 My Accounts\n\nYou have no accounts yet — tap 🚀 Get Started on your dashboard to create your first one!",
                       markup=inline([[_btn("🚀 Get Started", "db")],
                                      [_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")]]))
            return
        lines = ["📂 My Accounts", ""]
        rows = []
        for a in accts:
            dot = self._acct_status_dot(a)
            lines.append(f"{dot} {esc(PROTO_EMOJI.get(a['protocol'], '🔐'))} {esc(a['username'])} ({esc(a['protocol'].upper())})")
            rows.append([_btn(f"{dot} {a['username']}", f"ac:{a['id']}")])
        rows.append([_btn("➕ Create New", "db"), _btn("⬅️ Back", "mn")])
        rows.append([_btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _owned_account(self, db, user, account_id):
        from . import bot_store as bs
        try:
            account_id = int(account_id)
        except (TypeError, ValueError):
            return None
        if account_id not in bs.user_account_ids(db, user["tg_id"]):
            return None
        row = db.conn.execute(
            "SELECT * FROM accounts WHERE id=? AND status!='deleted'", (account_id,)).fetchone()
        return dict(row) if row else None

    def _show_account_detail(self, db, chat_id, message_id, user, account_id):
        from . import bot_store as bs
        row = self._owned_account(db, user, account_id)
        if not row:
            self._show_my_accounts(db, chat_id, message_id, user)
            return
        plan = _plan_for(db, user)
        quota = row.get("quota_bytes") or 0
        used = row.get("used_bytes") or 0
        left_bytes = max(0, quota - used) if quota else 0
        _exp, days_left = _days_left(row.get("expires_at"))
        exp_date = str(row.get("expires_at") or "—")[:10]
        status_word = {"active": "🟢 Active", "suspended": "⏸️ Off (turned off)",
                       "expired": "🔴 Expired"}.get((row.get("status") or "").lower(), esc(row.get("status") or "—"))
        lines = [
            f"{PROTO_EMOJI.get(row['protocol'], '🔐')} {esc(row['username'])} — {esc(row['protocol'].upper())}",
            "",
            f"Status: {status_word}",
            f"📊 Data used: {_fmt_bytes(used)}" + (f" of {_fmt_bytes(quota)}" if quota else " (unlimited)"),
        ]
        if quota:
            lines.append(f"📊 Data left: {_fmt_bytes(left_bytes)}")
        lines.append(f"📅 Expires: {esc(exp_date)} ({days_left} day(s) left)")
        if row["protocol"] == "ssh":
            lines.append(f"📱 Devices: {row.get('device_limit') or 'Unlimited'}")
        pending = bs.pending_renewal(db, row["id"])
        rows = [[_btn("📋 Show Details", f"sd:{row['id']}")]]
        if pending:
            rows.append([_btn("🔄 Renewal requested ⏳", "rn:0")])
        else:
            rows.append([_btn("🔄 Request Renewal", f"rr:{row['id']}")])
        rows.append([_btn("⬅️ Back", "ma"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _receipt_for_account(self, db, row):
        from . import ssh_accounts as ssh
        from . import xray_accounts as xray
        protocol = row["protocol"]
        username = row["username"]
        if protocol == "ssh":
            info = ssh.account_info(db, username) or dict(row)
            info["password"] = ssh.get_ssh_password(db, username) or "—"
            info["username"] = username
            return ssh_receipt_text(info, quota_bytes=row.get("quota_bytes") or 0)
        info = xray.account_info(db, protocol, username) or dict(row)
        credential = info.get("credential") or "—"
        try:
            link = xray.share_link(protocol, username, credential)
        except Exception:
            link = "—"
        exp_date = str(row.get("expires_at") or "—")[:10]
        lines = [
            f"✅ {PROTO_TITLE[protocol]} ACCOUNT CREATED",
            f"Username : {username}",
            f"Credential : {credential}",
            f"Xray ID : {info.get('email') or username + '@' + protocol}",
            f"Expires : {exp_date}",
            f"Bandwidth quota : {_fmt_bytes(row.get('quota_bytes') or 0)}",
            "",
            "📋 Share link :",
            link,
            "",
            "✅ [SUCCESS] Operation completed.",
        ]
        return "\n".join(lines)

    def _show_account_receipt(self, db, chat_id, message_id, user, account_id):
        row = self._owned_account(db, user, account_id)
        if not row:
            self._show_my_accounts(db, chat_id, message_id, user)
            return
        try:
            receipt = self._receipt_for_account(db, row)
        except Exception as exc:
            self._show(chat_id, message_id, f"💙 {esc(str(exc))}\n\nPlease try again in a moment.",
                       markup=inline([[_btn("⬅️ Back", "ma"), _btn("🏠 Main Menu", "m:main")]]))
            return
        body = f"{done_text(row['protocol'])}\n\n{receipt_message(receipt)}"
        self._show(chat_id, message_id, body, markup=inline([
            [_btn("⬅️ Back", f"ac:{row['id']}"), _btn("📂 My Accounts", "ma")],
            [_btn("🏠 Main Menu", "m:main")],
        ]))

    def _handle_account_callback(self, db, chat_id, message_id, user, is_owner, data):
        from . import bot_store as bs
        if data.startswith("rn:"):
            # Owner renewal list (admin gate already checked above).
            renewals = bs.list_pending_renewals(db)
            if not renewals:
                self._show(chat_id, message_id,
                           "🔄 Renewals\n\n🎉 No renewal requests waiting.",
                           markup=inline([[_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))
                return
            lines = [f"🔄 Renewal requests: {len(renewals)}", ""]
            rows = []
            for r in renewals:
                lines.append(f"• {esc(r['username'])} ({esc(r['protocol'].upper())}) +{r['days']}d — user {r['tg_id']}")
                rows.append([_btn(f"✅ {r['username']}", f"rr:a:{r['id']}"), _btn("❌ Decline", f"rr:d:{r['id']}")])
            rows.append([_btn("⬅️ Back", "ap")])
            self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))
            return
        if data.startswith("rr:a:") or data.startswith("rr:d:"):
            approved = data.startswith("rr:a:")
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
                    try:
                        from . import account_limits as al
                        al.adjust_expiry(db, acct["protocol"], acct["username"], renewal["days"])
                    except Exception as exc:
                        print(f"telegram renewal apply error: {exc!r}", file=sys.stderr, flush=True)
                msg = (f"🎉 Your renewal for '{acct['username']}' was approved! "
                       f"✅ {renewal['days']} day(s) added."
                       if approved else
                       f"💙 Your renewal request for '{acct['username']}' was declined this time. "
                       f"Message DEIZZEN at {OWNER_USERNAME} if you'd like to talk it over.")
                bs.notify(db, renewal["tg_id"], "renewal_approved" if approved else "renewal_declined", msg)
                try:
                    self._send(renewal["tg_id"], msg, markup=inline([[_btn("📂 My Accounts", "ma")]]))
                except Exception:
                    pass
                bs.log_activity(db, f"tg:{user['tg_id']}", "bot.renewal_approve" if approved else "bot.renewal_decline",
                                str(acct["username"]))
            renewals = bs.list_pending_renewals(db)
            self._show(chat_id, message_id,
                       f"✅ Done — {len(renewals)} renewal(s) still waiting.",
                       markup=inline([[_btn(f"🔄 Renewals ({len(renewals)})", "rn:0"), _btn("🛡️ Admin Panel", "ap")]]))
            return
        # User-side: ac:<id> detail, rr:<id> request renewal.
        if not (is_owner or (user.get("status") == "approved")):
            self._route_home(db, chat_id, message_id, user, is_owner)
            return
        raw = data.split(":", 1)[1] if ":" in data else ""
        if data.startswith("ac:"):
            self._show_account_detail(db, chat_id, message_id, user, raw)
            return
        if data.startswith("sd:"):
            self._show_account_receipt(db, chat_id, message_id, user, raw)
            return
        if data.startswith("rr:"):
            row = self._owned_account(db, user, raw)
            if not row:
                self._show_my_accounts(db, chat_id, message_id, user)
                return
            from . import bot_store as _bs
            if _bs.pending_renewal(db, row["id"]):
                self._show(chat_id, message_id,
                           "🔄 Renewal already requested — DEIZZEN will review it soon. We'll message you the result.",
                           markup=inline([[_btn("⬅️ Back", f"ac:{row['id']}"), _btn("🏠 Main Menu", "m:main")]]))
                return
            plan = _plan_for(db, user)
            days = int((plan or {}).get("max_days") or 30)
            _bs.create_renewal(db, user["tg_id"], row["id"], days)
            _bs.log_activity(db, f"tg:{user['tg_id']}", "bot.renewal_request", str(row["username"]))
            self._notify_admin(
                f"🔄 Renewal request\n👤 {esc(_user_label(user))}\n"
                f"📂 {esc(row['username'])} ({esc(row['protocol'].upper())}) +{days} day(s)")
            self._show(chat_id, message_id,
                       f"🔄 Renewal requested!\n\nDEIZZEN will review your {esc(row['protocol'].upper())} account "
                       f"'{esc(row['username'])}' (+{days} day(s)) and message you the result.",
                       markup=inline([[_btn("⬅️ Back", f"ac:{row['id']}"), _btn("🏠 Main Menu", "m:main")]]))
            return

    def _show_notifications(self, db, chat_id, message_id, user):
        from . import bot_store as bs
        items = bs.recent_notifications(db, user["tg_id"], limit=20)
        if not items:
            text = "🔔 Notifications\n\nNothing here yet — we'll let you know about renewals, expiry and data alerts right here."
        else:
            lines = ["🔔 Notifications", ""]
            for n in items:
                when = _fmt_time(n.get("created_at"), self._tz_name())
                lines.append(f"{esc(when)} — {esc(n.get('text') or '')}")
            text = "\n".join(lines)
        bs.mark_notifications_seen(db, user["tg_id"])
        self._show(chat_id, message_id, text,
                   markup=inline([[_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")]]))

    def _show_profile(self, db, chat_id, message_id, user):
        from . import bot_store as bs
        plan = _plan_for(db, user)
        count = bs.count_user_accounts(db, user["tg_id"])
        uname = f"@{user['username']}" if user.get("username") else "—"
        joined = str(user.get("joined_at") or "—")[:10]
        lines = [
            "👤 My Profile",
            "",
            f"Name: {esc(user.get('first_name') or '—')}",
            f"Username: {esc(uname)}",
            f"🆔 Telegram ID: {user['tg_id']}",
            f"📅 Joined: {esc(joined)}",
            f"📦 Plan: {esc((plan or {}).get('name') or '—')}",
            f"📂 Accounts: {count} of {(plan or {}).get('max_accounts') or '—'}",
            f"📅 Max days: {(plan or {}).get('max_days') or '—'}",
            f"📊 Data: {_fmt_gb((plan or {}).get('quota_gb'))}",
            f"📱 Devices: {(plan or {}).get('max_devices') or 'Unlimited'}",
            f"⚡ Speed: {((plan or {}).get('speed_mbps') or 'Unlimited')} Mbps" if (plan or {}).get("speed_mbps") else "⚡ Speed: Unlimited",
        ]
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([[_btn("⬅️ Back", "mn"), _btn("🏠 Main Menu", "m:main")]]))

    # -- Admin: users / accounts / plans / server (Phase 4) ----------------
    def _admin_back_rows(self):
        return [[_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]

    # users ---------------------------------------------------------------
    def _show_admin_users(self, db, chat_id, message_id, page, search=""):
        from . import bot_store as bs
        users = bs.list_users(db, search=search)
        counts = bs.user_counts(db)
        lines = [
            f"👥 Users: {counts['total']}",
            f"🟢 Active {counts['active']}   ⏸️ Suspended {counts['suspended']}",
            f"⛔ Blocked {counts['blocked']}   💤 Inactive {counts['inactive']}",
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
            rows.append([_btn(f"{dot.get(u['status'], '💤')} {label[:40]}", f"ud:{u['tg_id']}")])
        if not chunk:
            lines.append("No users found.")
        nav = []
        if page > 0:
            nav.append(_btn("◀️ Prev", f"us:{page - 1}"))
        if page < pages - 1:
            nav.append(_btn("Next ▶️", f"us:{page + 1}"))
        if nav:
            rows.append(nav)
        rows.append([_btn("🔎 Search", "us:s"), _btn("🛡️ Admin Panel", "ap")])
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
        lines = [
            f"👤 {esc(_user_label(u))}",
            f"🆔 {u['tg_id']}   📅 Joined {esc(str(u.get('joined_at') or '—')[:10])}",
            f"Status: {esc(u.get('status') or 'new')}",
            f"📦 Plan: {esc((plan or {}).get('name') or '—')}",
            f"📂 Accounts: {len(accts)}",
        ]
        if accts:
            lines.append("")
            for a in accts:
                lines.append(f"{self._acct_status_dot(a)} {esc(a['username'])} ({esc(a['protocol'].upper())})")
        rows = [
            [_btn("🧾 Activity", f"ua:act:{tg_id}"), _btn("🗂️ Accounts", f"ua:acc:{tg_id}")],
            [_btn("⚙️ Change Limits", f"ua:lim:{tg_id}")],
        ]
        if u.get("status") == "suspended":
            rows.append([_btn("▶️ Unsuspend", f"ua:uns:{tg_id}"), _btn("⛔ Block", f"ua:blk:{tg_id}")])
        elif u.get("status") == "blocked":
            rows.append([_btn("✅ Unblock", f"ua:unb:{tg_id}")])
        else:
            rows.append([_btn("⏸️ Suspend", f"ua:sus:{tg_id}"), _btn("⛔ Block", f"ua:blk:{tg_id}")])
        rows.append([_btn("⬅️ Back", "us:0"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _handle_admin_users(self, db, chat_id, message_id, admin, data):
        from . import bot_store as bs
        if data == "us:s":
            self._save_state(db, chat_id, {"flow": "admin_search", "kind": "users"})
            self._show(chat_id, message_id,
                       "🔎 Type a name, username or Telegram ID to search users:",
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
                    text = "🧾 Activity\n\nNothing recorded yet."
                else:
                    lines = ["🧾 Recent activity", ""]
                    for r in rows:
                        lines.append(f"• {esc(str(r['ts'])[:16])} — {esc(r['action'])} {esc(r['target'] or '')}")
                    text = "\n".join(lines)
                self._show(chat_id, message_id, text,
                           markup=inline([[_btn("⬅️ Back", f"ud:{tg}")]]))
                return
            if action == "acc":
                accts = bs.user_accounts(db, tg)
                if not accts:
                    text = "🗂️ Accounts\n\nThis user has no accounts yet."
                    rows = []
                else:
                    lines = ["🗂️ Accounts", ""]
                    rows = []
                    for a in accts:
                        lines.append(f"{self._acct_status_dot(a)} {esc(a['username'])} ({esc(a['protocol'].upper())})")
                        rows.append([_btn(f"{a['username']}", f"ad:{a['id']}")])
                    text = "\n".join(lines)
                rows.append([_btn("⬅️ Back", f"ud:{tg}")])
                self._show(chat_id, message_id, text, markup=inline(rows))
                return
            if action == "lim":
                plans = bs.list_plans(db)
                rows = [[_btn(f"📦 {p['name']}", f"aj:{tg}:{p['id']}")] for p in plans]
                rows.append([_btn("⬅️ Back", f"ud:{tg}")])
                self._show(chat_id, message_id,
                           "⚙️ Change plan for this user:\n\nPick the new plan — it applies to new accounts right away.",
                           markup=inline(rows))
                return
            new_status = {"sus": "suspended", "uns": "approved", "blk": "blocked", "unb": "approved"}.get(action)
            if new_status:
                bs.set_user_status(db, tg, new_status)
                bs.notify(db, tg, f"access_{new_status}",
                          "⏸️ Your access was suspended by DEIZZEN." if new_status == "suspended" else
                          "⛔ Your access was blocked by DEIZZEN." if new_status == "blocked" else
                          "✅ Your access is active again!")
                bs.log_activity(db, f"tg:{admin['tg_id']}", f"bot.user_{action}", str(tg))
                try:
                    self._send(tg, "⏸️ Your access was suspended." if new_status == "suspended" else
                               "⛔ Your access was blocked." if new_status == "blocked" else
                               "✅ Your access is active again!",
                               markup=inline([[_btn("💬 Contact Owner", url=OWNER_LINK)]]))
                except Exception:
                    pass
                self._show_admin_user(db, chat_id, message_id, tg)
                return

    # accounts --------------------------------------------------------------
    def _show_admin_accounts(self, db, chat_id, message_id, page, search=""):
        accts = [dict(r) for r in db.conn.execute(
            "SELECT * FROM accounts WHERE status!='deleted' ORDER BY id DESC")]
        if search:
            needle = search.lower()
            accts = [a for a in accts if needle in (a["username"] or "").lower() or needle in (a["protocol"] or "").lower()]
        counts = {}
        for a in accts:
            counts[a["protocol"]] = counts.get(a["protocol"], 0) + 1
        lines = [
            "🗂️ Accounts",
            f"🔐 SSH {counts.get('ssh', 0)}   🔷 Trojan {counts.get('trojan', 0)}   🚀 VLESS {counts.get('vless', 0)}   💎 VMess {counts.get('vmess', 0)}",
        ]
        if search:
            lines.append(f"🔎 Search: {esc(search)} ({len(accts)} found)")
        lines.append("")
        pages = max(1, (len(accts) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(0, page), pages - 1)
        chunk = accts[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
        rows = []
        for a in chunk:
            lines.append(f"{self._acct_status_dot(a)} {esc(a['username'])} ({esc(a['protocol'].upper())})")
            rows.append([_btn(f"{a['username']}", f"ad:{a['id']}")])
        if not chunk:
            lines.append("No accounts found.")
        nav = []
        if page > 0:
            nav.append(_btn("◀️ Prev", f"aa:{page - 1}"))
        if page < pages - 1:
            nav.append(_btn("Next ▶️", f"aa:{page + 1}"))
        if nav:
            rows.append(nav)
        rows.append([_btn("🔎 Search", "aa:s"), _btn("🛡️ Admin Panel", "ap")])
        rows.append([_btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _admin_account_row(self, db, account_id):
        try:
            account_id = int(account_id)
        except (TypeError, ValueError):
            return None
        row = db.conn.execute(
            "SELECT * FROM accounts WHERE id=? AND status!='deleted'", (account_id,)).fetchone()
        return dict(row) if row else None

    def _show_admin_account(self, db, chat_id, message_id, account_id):
        from . import bot_store as bs
        row = self._admin_account_row(db, account_id)
        if not row:
            self._show_admin_accounts(db, chat_id, message_id, 0)
            return
        owner = bs.owner_of(db, row["id"])
        exp_date = str(row.get("expires_at") or "—")[:10]
        _e, left = _days_left(row.get("expires_at"))
        lines = [
            f"{PROTO_EMOJI.get(row['protocol'], '🔐')} {esc(row['username'])} — {esc(row['protocol'].upper())}",
            "",
            f"Status: {esc(row.get('status') or '—')}",
            f"Owner: {owner if owner else 'DEIZZEN (terminal)'}",
            f"📊 Data: {_fmt_bytes(row.get('used_bytes') or 0)} used" + (f" of {_fmt_bytes(row.get('quota_bytes') or 0)}" if row.get("quota_bytes") else " (unlimited)"),
            f"📅 Expires: {esc(exp_date)} ({left} day(s) left)",
        ]
        is_off = (row.get("status") or "").lower() == "suspended"
        toggle = _btn("▶️ Turn On", f"ad:on:{row['id']}") if is_off else _btn("⏸️ Turn Off", f"ad:off:{row['id']}")
        rows = [
            [_btn("📋 Details", f"ad:det:{row['id']}"), toggle],
            [_btn("🔄 Renew +30d", f"ad:ren:{row['id']}"), _btn("➖ -7d", f"ad:dec:{row['id']}")],
            [_btn("🗑️ Delete", f"ad:del:{row['id']}")],
            [_btn("⬅️ Back", "aa:0"), _btn("🏠 Main Menu", "m:main")],
        ]
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))

    def _handle_admin_accounts(self, db, chat_id, message_id, admin, data):
        from . import bot_store as bs
        if data == "aa:s":
            self._save_state(db, chat_id, {"flow": "admin_search", "kind": "accounts"})
            self._show(chat_id, message_id,
                       "🔎 Type part of a username or a protocol (ssh, vless, vmess, trojan):",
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
        try:
            from . import account_limits as al
            if action == "det":
                receipt = self._receipt_for_account(db, row)
                self._show(chat_id, message_id,
                           f"{done_text(protocol)}\n\n{receipt_message(receipt)}",
                           markup=inline([[_btn("⬅️ Back", f"ad:{row['id']}"), _btn("🏠 Main Menu", "m:main")]]))
                return
            if action == "on":
                if protocol == "ssh":
                    al.turn_on_ssh(db, username)
                else:
                    al.set_xray_account_enabled(db, protocol, username, True)
            elif action == "off":
                if protocol == "ssh":
                    al.turn_off_ssh(db, username)
                else:
                    al.set_xray_account_enabled(db, protocol, username, False)
            elif action == "ren":
                al.adjust_expiry(db, protocol, username, 30)
            elif action == "dec":
                al.adjust_expiry(db, protocol, username, -7)
            elif action == "del":
                if protocol == "ssh":
                    from . import ssh_accounts as ssh
                    ssh.delete_ssh_account(db, username)
                else:
                    from . import xray_accounts as xray
                    xray.delete_xray_account(db, protocol, username)
            else:
                return
        except Exception as exc:
            self._show(chat_id, message_id, f"💙 {esc(str(exc))}\n\nPlease try again.",
                       markup=inline([[_btn("⬅️ Back", f"ad:{row['id']}"), _btn("🏠 Main Menu", "m:main")]]))
            return
        bs.log_activity(db, f"tg:{admin['tg_id']}", f"bot.admin_acct_{action}", f"{protocol}/{username}")
        owner = bs.owner_of(db, row["id"])
        if owner and action in ("on", "off", "ren", "dec", "del"):
            word = {"on": "turned on ▶️", "off": "turned off ⏸️", "ren": "renewed 🔄",
                    "dec": "had 7 days removed ➖", "del": "was deleted 🗑️"}[action]
            msg = f"📂 Your {protocol.upper()} account '{username}' {word} by DEIZZEN."
            bs.notify(db, owner, "account_admin", msg)
            try:
                self._send(owner, msg, markup=inline([[_btn("📂 My Accounts", "ma")]]))
            except Exception:
                pass
        if action == "del":
            self._show_admin_accounts(db, chat_id, message_id, 0)
        else:
            self._show_admin_account(db, chat_id, message_id, row["id"])

    # plans -------------------------------------------------------------------
    def _show_plans(self, db, chat_id, message_id, admin):
        from . import bot_store as bs
        plans = bs.list_plans(db)
        lines = ["📦 Plans", ""]
        for p in plans:
            lines.append(
                f"• {esc(p['name'])}: {p['max_days']}d, {_fmt_gb(p['quota_gb'])}, "
                f"{p['max_devices'] or '∞'} device(s), "
                f"{(str(p['speed_mbps']) + ' Mbps') if p['speed_mbps'] else '∞ speed'}, "
                f"{p['max_accounts']} account(s)")
        lines.append("")
        lines.append("Assign a plan from a user's ⚙️ Change Limits screen.")
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([[_btn("👥 Users", "us:0"), _btn("🛡️ Admin Panel", "ap")],
                                  [_btn("🏠 Main Menu", "m:main")]]))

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
        except Exception:
            dl_today = ul_today = month_total = "—"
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
            f"Today       {dl_today:<10} {ul_today}",
            f"This month  {month_total} total",
            "",
            f"⏱️ Updated {now_local.strftime('%H:%M:%S')}",
        ]
        return "\n".join(lines)

    def _services_text(self, db):
        from . import health
        try:
            checks = health.checks()
        except Exception:
            checks = []
        lines = ["⚙️ Services", ""]
        for label, ok, detail in checks:
            lines.append(f"{'🟢' if ok else '🔴'} {label}: {esc(str(detail))}")
        if not checks:
            lines.append("Status unavailable right now.")
        return "\n".join(lines)

    def _show_server(self, db, chat_id, message_id):
        text = self._server_text(db)
        self._save_state(db, chat_id, {"flow": "server_live", "since": int(time.time()), "message_id": message_id})
        self._show(chat_id, message_id, f"<code>{esc(text)}</code>",
                   markup=inline([
                       [_btn("🔄 Refresh", "sv"), _btn("👀 Who's Online", "so")],
                       [_btn("⚙️ Services", "sw"), _btn("⬅️ Back", "ap")],
                   ]))

    def _handle_server_callback(self, db, chat_id, message_id, admin, data):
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
            self._show(chat_id, message_id, self._services_text(db),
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
                                [_btn("⚙️ Services", "sw"), _btn("⬅️ Back", "ap")],
                            ]))
                    except Exception:
                        pass
            finally:
                db.close()
        except Exception:
            pass

    # -- Broadcast / alerts / log / backup / maintenance (Phase 5) -------
    def _broadcast_recipients(self, db, audience):
        from . import bot_store as bs
        if audience == "active":
            users = [u for u in bs.list_users(db) if u.get("status") == "approved"]
        else:
            users = bs.list_users(db)
        # Never broadcast to the owner themselves.
        return [u for u in users if str(u["tg_id"]) != self.admin_id]

    def _handle_broadcast(self, db, chat_id, message_id, admin, data):
        from . import bot_store as bs
        if data == "bc":
            self._save_state(db, chat_id, {"flow": "broadcast", "step": "text"})
            self._show(chat_id, message_id,
                       "📢 Broadcast\n\nType the message you'd like to send:",
                       markup=inline([[_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))
            return
        st = self._load_state(db, chat_id) or {}
        if st.get("flow") != "broadcast" or not (st.get("text") or "").strip():
            self._save_state(db, chat_id, {"flow": "broadcast", "step": "text"})
            self._show(chat_id, message_id,
                       "📢 Broadcast\n\nType the message you'd like to send:",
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
                       f"📢 Preview — sending to {count} {who}:\n\n{esc(st['text'])}",
                       markup=inline([
                           [_btn("✅ Send now", "bd:go"), _btn("❌ Cancel", "bd:cancel")],
                           [_btn("⬅️ Back", "bc")],
                       ]))
            return
        if data == "bd:cancel":
            self._save_state(db, chat_id, None)
            self._show(chat_id, message_id, "📢 Broadcast cancelled — nothing was sent.",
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
                       f"📢 Broadcast done!\n\n✅ Sent: {sent}\n❌ Failed: {failed}",
                       markup=inline([[_btn("🛡️ Admin Panel", "ap"), _btn("🏠 Main Menu", "m:main")]]))
            return

    def _handle_broadcast_text(self, db, chat_id, message_id, admin, text):
        if not (text or "").strip():
            self._show(chat_id, message_id,
                       "📢 Broadcast\n\nType the message you'd like to send:",
                       markup=inline([[_btn("⬅️ Back", "ap")]]))
            return
        st = {"flow": "broadcast", "step": "audience", "text": text}
        self._save_state(db, chat_id, st)
        self._show(chat_id, message_id,
                   f"📢 Preview:\n\n{esc(text)}\n\nWho should receive it?",
                   markup=inline([
                       [_btn("👥 All users", "ba:all"), _btn("🟢 Active users", "ba:active")],
                       [_btn("❌ Cancel", "bd:cancel"), _btn("⬅️ Back", "ap")],
                   ]))

    def _show_alerts(self, db, chat_id, message_id):
        from . import bot_store as bs
        lines = ["🔔 Alerts", ""]
        pending = bs.pending_users(db)
        renewals = bs.list_pending_renewals(db)
        if pending:
            lines.append(f"📨 {len(pending)} access request(s) waiting")
        if renewals:
            lines.append(f"🔄 {len(renewals)} renewal request(s) waiting")
        try:
            from . import health
            for label, ok, detail in health.checks():
                if not ok:
                    lines.append(f"🔴 {esc(label)}: {esc(str(detail))}")
        except Exception:
            pass
        if len(lines) == 2:
            lines.append("🎉 All clear — nothing needs attention.")
        self._show(chat_id, message_id, "\n".join(lines),
                   markup=inline([[_btn("📨 Requests", "rq:0"), _btn("🔄 Renewals", "rn:0")],
                                  [_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))

    def _show_activity_log(self, db, chat_id, message_id, page):
        total = db.conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
        pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(0, page), pages - 1)
        rows = db.conn.execute(
            "SELECT ts, actor, action, target, detail FROM operations ORDER BY id DESC LIMIT ? OFFSET ?",
            (PAGE_SIZE, page * PAGE_SIZE)).fetchall()
        lines = [f"🧾 Activity Log — {total} event(s)", ""]
        for r in rows:
            lines.append(f"• {esc(str(r['ts'])[:16])} {esc(r['actor'])} — {esc(r['action'])} {esc(r['target'] or '')}")
        if not rows:
            lines.append("Nothing recorded yet.")
        nav = []
        if page > 0:
            nav.append(_btn("◀️ Prev", f"lg:{page - 1}"))
        if page < pages - 1:
            nav.append(_btn("Next ▶️", f"lg:{page + 1}"))
        buttons = []
        if nav:
            buttons.append(nav)
        buttons.append([_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")])
        self._show(chat_id, message_id, "\n".join(lines), markup=inline(buttons))

    def _handle_backup(self, db, chat_id, message_id, admin, data):
        from . import bot_store as bs
        from . import backup_manager as bm
        if data == "bk":
            try:
                backups = bm.list_backups()
            except Exception:
                backups = []
            lines = ["💾 Backup", "", "⚠️ Backups contain sensitive data — exports go only to you."]
            rows = [[_btn("⬇️ Export now", "bu:now")]]
            for b in backups[:8]:
                lines.append(f"• {esc(b['filename'])} ({_fmt_bytes(b['size_bytes'])})")
                rows.append([_btn(f"♻️ Restore {b['filename'][:24]}", f"br:{b['filename']}")])
            rows.append([_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")])
            self._show(chat_id, message_id, "\n".join(lines), markup=inline(rows))
            return
        if data == "bu:now":
            try:
                result = bm.create_backup(notes="telegram bot export")
                with open(result["path"], "rb") as fh:
                    payload = fh.read()
            except Exception as exc:
                self._show(chat_id, message_id, f"💙 Backup export failed: {esc(str(exc))}",
                           markup=inline([[_btn("⬅️ Back", "bk")]]))
                return
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.backup_export", result["filename"])
            caption = "💾 DEIZZEN STACK backup — sensitive, keep it safe."
            sent = False
            try:
                self.api.send_document(int(self.admin_id), result["filename"], payload, caption=caption)
                sent = True
            except Exception:
                sent = False
            if sent:
                text = (f"💾 Backup sent to you ✅\n\n📄 {esc(result['filename'])}\n"
                        f"Keep it safe — it contains sensitive data.")
            else:
                text = (f"💾 Backup created on the server:\n\n📄 {esc(result['filename'])}\n"
                        f"(Couldn't attach it here — it's saved in the backups folder.)")
            self._show(chat_id, message_id, text,
                       markup=inline([[_btn("⬅️ Back", "bk"), _btn("🏠 Main Menu", "m:main")]]))
            return
        if data.startswith("br:"):
            filename = data.split(":", 1)[1]
            # Only ever restore files inside the backups dir, by name.
            if "/" in filename or "\\" in filename or filename in (".", ".."):
                self._show(chat_id, message_id, "💙 Invalid backup name.",
                           markup=inline([[_btn("⬅️ Back", "bk")]]))
                return
            self._save_state(db, chat_id, {"flow": "backup_restore", "filename": filename})
            self._show(chat_id, message_id,
                       f"⚠️ Restore this backup?\n\n📄 {esc(filename)}\n\n"
                       f"Current data will be replaced (a safety backup is taken first). "
                       f"This cannot be undone easily — only confirm if you're sure.",
                       markup=inline([
                           [_btn("♻️ Yes, restore", "bu:go"), _btn("❌ Cancel", "bk")],
                       ]))
            return
        if data == "bu:go":
            st = self._load_state(db, chat_id) or {}
            filename = st.get("filename") or ""
            self._save_state(db, chat_id, None)
            if st.get("flow") != "backup_restore" or not filename:
                self._handle_backup(db, chat_id, message_id, admin, "bk")
                return
            try:
                bm.restore_backup(filename, restart_services=False)
            except Exception as exc:
                self._show(chat_id, message_id, f"💙 Restore failed: {esc(str(exc))}\n\nNothing was changed if it failed early — check the terminal menu if unsure.",
                           markup=inline([[_btn("⬅️ Back", "bk")]]))
                return
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.backup_restore", filename)
            self._show(chat_id, message_id,
                       f"♻️ Restore complete ✅\n\n📄 {esc(filename)}\n\n"
                       f"Please run `sudo menu update` / restart services on the VPS if anything looks off.",
                       markup=inline([[_btn("🛡️ Admin Panel", "ap"), _btn("🏠 Main Menu", "m:main")]]))
            return

    def _handle_maintenance(self, db, chat_id, message_id, admin):
        from . import bot_store as bs
        if bs.maintenance_on(db):
            bs.set_setting(db, "maintenance", "0")
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.maintenance_off")
            text = ("▶️ Maintenance is OFF.\n\nNew accounts and access requests are open again. "
                    "Existing connections were never interrupted.")
            btn = _btn("⏸️ Turn Maintenance On", "mt")
        else:
            bs.set_setting(db, "maintenance", "1")
            bs.log_activity(db, f"tg:{admin['tg_id']}", "bot.maintenance_on")
            text = ("⏸️ Maintenance is ON.\n\nNew accounts and access requests are paused with a polite message. "
                    "Existing connections keep working.")
            btn = _btn("▶️ Turn Maintenance Off", "mt")
        self._show(chat_id, message_id, text,
                   markup=inline([[btn], [_btn("⬅️ Back", "ap"), _btn("🏠 Main Menu", "m:main")]]))

    # -- polling loop ---------------------------------------------------------
    def run(self, poll_timeout=30):
        offset = None
        while True:
            try:
                updates = self.api.get_updates(offset=offset, timeout=poll_timeout)
            except Exception as exc:
                retry = getattr(exc, "retry_after", None) or 5
                print(f"telegram poll error: {exc}", file=sys.stderr, flush=True)
                time.sleep(min(int(retry), 60))
                continue
            self._tick_server_live()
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
