#!/usr/bin/env python3
"""Deizzen Stack Telegram bot — admin-only account creation.

Long-polling (no webhook, no public port). Reuses the exact terminal
creation path: ``ssh_accounts.create_ssh_account`` /
``xray_accounts.create_xray_account`` + ``account_limits.set_creation_limits``
+ the same receipt builders (``account_ux.ssh_receipt_text`` /
``xray_accounts.share_link``). No logic is copied and no typed shell
commands are run.

Credentials come from /etc/deizzen-stack/bot.env (mode 600):
    BOT_TOKEN=...
    ADMIN_ID=123456789
The token is never logged.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

for _p in (
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."),
    "/opt/deizzen-stack/lib",
):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)
        break

BOT_ENV = os.environ.get("DEIZZEN_BOT_ENV", "/etc/deizzen-stack/bot.env")
API_BASE = "https://api.telegram.org"

PROTOCOLS = ("ssh", "vless", "vmess", "trojan")
PROTO_LABEL = {"ssh": "🔐 SSH", "vless": "🚀 VLESS", "vmess": "💎 VMESS", "trojan": "🔷 TROJAN"}


# ------------------------------------------------------------------ config

def load_bot_config(path=None):
    """Read BOT_TOKEN / ADMIN_ID from bot.env (KEY=value lines)."""
    path = path or BOT_ENV
    cfg = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                cfg[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        return {}
    return cfg


def bot_configured(path=None):
    cfg = load_bot_config(path)
    return bool(cfg.get("BOT_TOKEN")) and bool(cfg.get("ADMIN_ID"))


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
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")

    def get_updates(self, offset=None, timeout=30):
        payload = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        return self._call("getUpdates", payload, timeout=timeout + 10).get("result", [])

    def send_message(self, chat_id, text, reply_markup=None):
        payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self._call("sendMessage", payload, timeout=20)


def _keyboard(rows):
    return {"keyboard": rows, "resize_keyboard": True, "one_time_keyboard": True}


# ------------------------------------------------------------------ creation (same functions as the menu)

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

    Returns (clean_value, error_or_None). Empty answers mean the menu
    default (30 days / unlimited / auto password / no notes).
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
                # Same checks as ssh_accounts._validate_username, minus the
                # live system-user probe (creation itself re-validates).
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
            if value and (len(value) < 6 or any(c in value for c in "\r\n:")):
                return None, "Password must be at least 6 characters, with no colon or newline. Send just Enter for auto."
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


# ------------------------------------------------------------------ conversation

SSH_STEPS = [
    ("username", "👤 Username:"),
    ("days", "📅 Expiry (days or YYYY-MM-DD) [30]:"),
    ("password", "🔑 Password (blank = auto):"),
    ("quota_gb", "📊 Bandwidth quota (GB, lifetime; 0 = unlimited) [0]:"),
    ("device_limit", "📱 Device limit (0 = unlimited) [0]:"),
    ("speed_mbps", "⚡ Speed per device (Mbps, 0 = unlimited, min 1) [0]:"),
    ("notes", "📝 Notes (optional):"),
]
XRAY_STEPS = [
    ("username", "👤 Username:"),
    ("days", "📅 Expiry (days or YYYY-MM-DD) [30]:"),
    ("notes", "📝 Notes (optional):"),
]

WELCOME = (
    "🚀 DEIZZEN STACK\n\n"
    "Welcome, admin. Use the buttons below to create an account.\n"
    "Send /cancel at any step to stop."
)


class Bot:
    """One admin's conversation state. Only ADMIN_ID may do anything."""

    def __init__(self, api, admin_id):
        self.api = api
        self.admin_id = str(admin_id)
        self.state = {}  # chat_id -> {"protocol":..., "step":0, "fields":{}}

    # -- helpers ------------------------------------------------------
    def _send(self, chat_id, text, markup=None):
        self.api.send_message(chat_id, text, reply_markup=markup)

    def _protocol_keyboard(self):
        return _keyboard([["🔐 SSH", "🚀 VLESS"], ["💎 VMESS", "🔷 TROJAN"]])

    def _ask(self, chat_id, st):
        steps = SSH_STEPS if st["protocol"] == "ssh" else XRAY_STEPS
        _key, prompt = steps[st["step"]]
        self._send(chat_id, prompt)

    def _confirm_text(self, st):
        f = st["fields"]
        lines = [f"➕ Create {PROTO_LABEL[st['protocol']]} account?",
                 "",
                 f"👤 Username: {f.get('username', '')}",
                 f"📅 Expiry: {f.get('days') or '30'}"]
        if st["protocol"] == "ssh":
            lines.append(f"🔑 Password: {f.get('password') or 'auto-generated'}")
            lines.append(f"📊 Bandwidth quota (GB): {f.get('quota_gb') or '0 (unlimited)'}")
            lines.append(f"📱 Device limit: {f.get('device_limit') or '0 (unlimited)'}")
            lines.append(f"⚡ Speed per device (Mbps): {f.get('speed_mbps') or '0 (unlimited)'}")
        if f.get("notes"):
            lines.append(f"📝 Notes: {f['notes']}")
        lines.append("")
        lines.append("Reply YES to create, or /cancel to stop.")
        return "\n".join(lines)

    # -- entry point --------------------------------------------------
    def handle(self, update):
        try:
            self._handle(update)
        except Exception as exc:
            # Never go silent: log it AND tell the admin (short, no secrets).
            print(f"telegram handle error: {exc}", file=sys.stderr, flush=True)
            try:
                msg = update.get("message") or {}
                chat_id = (msg.get("chat") or {}).get("id")
                user_id = (msg.get("from") or {}).get("id")
                if chat_id is not None and str(user_id) == self.admin_id:
                    self._send(chat_id,
                               f"❌ Something went wrong: {exc}\n\n"
                               "Send /start to try again.",
                               markup=_keyboard([["➕ Create account"]]))
                    self.state.pop(chat_id, None)
            except Exception as notify_exc:
                print(f"telegram notify error: {notify_exc}", file=sys.stderr, flush=True)

    def _handle(self, update):
        msg = update.get("message") or {}
        sender = msg.get("from") or {}
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        user_id = sender.get("id")
        text = (msg.get("text") or "").strip()
        if chat_id is None or user_id is None:
            return

        if str(user_id) != self.admin_id:
            # Anyone else: /start (or any message) gets only their own ID.
            self._send(chat_id, f"🆔 Your Telegram ID: {user_id}")
            return

        cmd = text.split()[0].lower() if text else ""
        if cmd in ("/cancel", "cancel"):
            self.state.pop(chat_id, None)
            self._send(chat_id, "❌ Cancelled. Send /start to begin again.",
                       markup=_keyboard([["➕ Create account"]]))
            return
        if cmd == "/start":
            self.state.pop(chat_id, None)
            self._send(chat_id, WELCOME, markup=_keyboard([["➕ Create account"]]))
            return

        st = self.state.get(chat_id)
        if st is None:
            if text in ("➕ Create account", "Create account") or cmd == "/create":
                self.state[chat_id] = {"protocol": None, "step": 0, "fields": {}, "awaiting": "protocol"}
                self._send(chat_id, "Choose the account type:", markup=self._protocol_keyboard())
            else:
                self._send(chat_id, WELCOME, markup=_keyboard([["➕ Create account"]]))
            return

        if st.get("awaiting") == "protocol":
            for proto, label in PROTO_LABEL.items():
                if text == label or text.lower() == proto:
                    st["protocol"] = proto
                    st["step"] = 0
                    st["fields"] = {}
                    st["awaiting"] = "field"
                    self._ask(chat_id, st)
                    return
            self._send(chat_id, "Please choose SSH, VLESS, VMESS or TROJAN.",
                       markup=self._protocol_keyboard())
            return

        if st.get("awaiting") == "confirm":
            if text.lower() == "yes":
                self._create_now(chat_id, st)
            else:
                self._send(chat_id, "Reply YES to create, or /cancel to stop.")
            return

        # collecting fields, one at a time
        steps = SSH_STEPS if st["protocol"] == "ssh" else XRAY_STEPS
        key, _prompt = steps[st["step"]]
        clean, error = validate_field(st["protocol"], key, text)
        if error:
            self._send(chat_id, f"❌ {error}")
            self._ask(chat_id, st)
            return
        st["fields"][key] = clean
        st["step"] += 1
        if st["step"] < len(steps):
            self._ask(chat_id, st)
        else:
            st["awaiting"] = "confirm"
            self._send(chat_id, self._confirm_text(st),
                       markup=_keyboard([["YES"], ["/cancel"]]))

    def _create_now(self, chat_id, st):
        self.state.pop(chat_id, None)
        try:
            receipt = create_account(st["protocol"], st["fields"])
        except Exception as exc:  # validation/system errors go back to admin only
            self._send(chat_id, f"❌ {exc}\n\nSend /start to try again.",
                       markup=_keyboard([["➕ Create account"]]))
            return
        self._send(chat_id, receipt, markup=_keyboard([["➕ Create account"]]))

    # -- polling loop ---------------------------------------------------
    def run(self, poll_timeout=30):
        offset = None
        while True:
            try:
                updates = self.api.get_updates(offset=offset, timeout=poll_timeout)
            except (urllib.error.URLError, OSError, ValueError) as exc:
                print(f"telegram poll error: {exc}", file=sys.stderr, flush=True)
                time.sleep(5)
                continue
            for update in updates:
                try:
                    self.handle(update)
                except Exception as exc:  # one bad message must not kill the bot
                    print(f"telegram handle error: {exc}", file=sys.stderr, flush=True)
                    try:
                        msg = update.get("message") or {}
                        chat_id = (msg.get("chat") or {}).get("id")
                        user_id = (msg.get("from") or {}).get("id")
                        if chat_id is not None and str(user_id) == self.admin_id:
                            self._send(chat_id, f"❌ Something went wrong: {exc}\n\nSend /start to try again.",
                                       markup=_keyboard([["➕ Create account"]]))
                    except Exception:
                        pass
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
    bot = Bot(TelegramAPI(token), admin_id)
    bot.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
