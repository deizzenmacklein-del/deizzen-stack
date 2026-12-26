#!/usr/bin/env python3
"""Deizzen Stack Telegram bot — multi-user, inline buttons (Phase 1).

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

    def delete_message(self, chat_id, message_id):
        try:
            return self._call("deleteMessage",
                              {"chat_id": chat_id, "message_id": message_id}, timeout=10)
        except Exception:
            return {}


# ------------------------------------------------------------------ account creation (Phase 2 hooks)

def create_account(protocol, fields):
    """Create one account via the terminal-menu functions. Returns receipt text."""
    from .db import DB
    from . import ssh_accounts as ssh
    from . import xray_accounts as xray
    from . import account_limits as al
    from .account_ux import ssh_receipt_text

    db = DB()
    try:
        if protocol == "ssh":
            info = ssh.create_ssh_account(
                db, fields["username"], days=fields.get("days") or "30",
                password=fields.get("password") or None, notes=fields.get("notes", ""))
            lim = al.set_creation_limits(
                db, "ssh", fields["username"],
                quota_gb=float(fields["quota_gb"]) if fields.get("quota_gb") else 0,
                device_limit=int(fields["device_limit"]) if fields.get("device_limit") else 0,
                speed_mbps=float(fields["speed_mbps"]) if fields.get("speed_mbps") else 0)
            info["quota_bytes"] = lim["quota_bytes"]
            return ssh_receipt_text(info, quota_bytes=lim["quota_bytes"])
        info = xray.create_xray_account(
            db, protocol, fields["username"], days=fields.get("days") or "30",
            notes=fields.get("notes", ""))
        link = xray.share_link(protocol, fields["username"], info["credential"])
        lines = [
            f"✅ {protocol.upper()} ACCOUNT CREATED",
            f"Username : {info['username']}",
            f"Credential : {info['credential']}",
            f"Xray ID : {info['email']}",
            f"Expires : {info['expires_at']}",
            "",
            "📋 Share link :",
            link,
            "",
            "✅ [SUCCESS] Operation completed.",
        ]
        return "\n".join(lines)
    finally:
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
        f"Welcome to your panel. Account creation is coming "
        f"right up in the next update — you're all set on this one."
    )


def main_markup(is_owner):
    rows = [[_btn("👤 User Panel", "up")]]
    if is_owner:
        rows.append([_btn("🛡️ Admin Panel", "ap")])
    rows.append([_contact_btn()])
    return inline(rows)


def user_panel_text(user):
    name = esc(user.get("first_name") or "there") if user else "there"
    return (
        f"👤 Your User Panel\n\n"
        f"Hello, {name} 👋\n\n"
        f"📂 My Accounts, 🔔 Notifications, 👤 My Profile and ❓ Help "
        f"arrive in the next phases. For now, your approved access "
        f"is active and safe."
    )


def user_panel_markup():
    return inline([
        [_btn("📂 My Accounts", "soon"), _btn("🔔 Notifications", "soon")],
        [_btn("👤 My Profile", "soon"), _btn("❓ Help", "h")],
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


def admin_panel_markup(pending_count):
    return inline([
        [_btn(f"📨 Requests ({pending_count})", "rq:0"), _btn("👥 Users", "soon:admin")],
        [_btn("🗂️ Accounts", "soon:admin"), _btn("📦 Plans", "soon:admin")],
        [_btn("📊 Server", "soon:admin"), _btn("📢 Broadcast", "soon:admin")],
        [_btn("🔔 Alerts", "soon:admin"), _btn("🧾 Activity Log", "soon:admin")],
        [_btn("💾 Backup", "soon:admin"), _btn("⏸️ Maintenance", "soon:admin")],
        [_btn("🚪 Log out", "al"), _btn("🏠 Main Menu", "m:main")],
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
            if text.lower() in ("create account", "➕ create account") and (
                    is_owner or (user.get("status") == "approved")):
                # Phase 1: creation arrives in Phase 2. Refuse politely
                # and remember the flow so follow-up text stays handled.
                self._save_state(db, chat_id, {"flow": "create"})
                self._show(chat_id, message_id,
                           "🚧 Account creation is coming in the next update.\n\n"
                           "Your access is approved — thank you for your patience.",
                           markup=soon_markup())
                return
            if flow == "create":
                # Phase 2 arrives later; Phase 1 refuses politely.
                self._show(chat_id, message_id,
                           "🚧 Account creation is coming in the next update.\n\n"
                           "Your access is approved — thank you for your patience.",
                           markup=soon_markup())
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
            if data.startswith(("rq", "rs", "rc")) or data in ("ap", "al"):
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
                    self._show(chat_id, message_id, user_panel_text(user), markup=user_panel_markup())
                else:
                    self._route_home(db, chat_id, message_id, user, is_owner)
            elif data == "ap":
                self._show_admin_panel(db, chat_id, message_id)
            elif data == "al":
                bs.end_admin_session(db, user_id)
                self._save_state(db, chat_id, None)
                self._show(chat_id, message_id, "🔒 Admin session ended. See you soon!",
                           markup=main_markup(is_owner))
            elif data.startswith("soon"):
                back = "ap" if data == "soon:admin" else "m:main"
                self._show(chat_id, message_id,
                           "🚧 This arrives in a later phase.\n\n"
                           "Phase 1 covers welcome, requests and panels — "
                           "the rest is on its way.",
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
        from . import bot_store as bs
        pending = bs.pending_users(db)
        self._show(chat_id, message_id, admin_panel_text(len(pending)),
                   markup=admin_panel_markup(len(pending)))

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
