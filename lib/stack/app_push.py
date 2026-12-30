"""app_push.py — phone push alerts for app accounts.

Sends alerts through the Expo push service (https://exp.host/--/api/v2/push/send),
which delivers to Android through FCM. The app uploads its Expo push token
through /api/app/push/register; tokens live in app_push_tokens.

No secrets are stored here. An optional Expo access token can be supplied with
the DEIZZEN_EXPO_ACCESS_TOKEN environment variable (or bot.env / app-api.env).

Rules:
- Alert switches (expiry, data, announcements) are read from the same
  `alerts:app:<id>` / `alerts:<tg_id>` settings the Profile screen edits.
  Payment decisions are always sent (there is no switch for them).
- All network errors are swallowed so a push never breaks an API request,
  the bot, or a worker.
- "once:" dedupe keys stop repeated alerts (12h expiry, data 80/100%).
  "msg:" keys suppress the same message for the same account for 5 minutes
  (for example when an app account is also linked to Telegram and both
  notification paths fire).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

DEFAULT_PUSH_URL = "https://exp.host/--/api/v2/push/send"
TOKEN_RE = re.compile(r"^Expo(nent)?PushToken\[[^\[\]\s]{4,200}\]$")
PROTOCOL_LABEL = {"ssh": "SSH", "trojan": "Trojan", "vless": "VLESS", "vmess": "VMess"}

CHANNEL = {
    "payment": "payments",
    "ann": "announcements",
    "expiry": "expiry",
    "data": "data",
    "general": "announcements",
}

TITLES = {
    "order_granted": "Payment confirmed",
    "order_rejected": "Payment not confirmed",
    "request_approved": "Request approved",
    "request_rejected": "Request not approved",
    "broadcast": "Announcement",
    "notice": "Server notice",
    "expiry_12h": "Account expires soon",
    "expiry_ended": "Account expired",
    "data_80": "Data almost finished",
    "data_100": "Data finished",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value):
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _push_url() -> str:
    return (os.environ.get("DEIZZEN_EXPO_PUSH_URL") or DEFAULT_PUSH_URL).strip()


def _push_token() -> str:
    return (os.environ.get("DEIZZEN_EXPO_ACCESS_TOKEN") or "").strip()


def ensure_tables(db):
    db.conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS app_push_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            app_account_id INTEGER NOT NULL,
            token TEXT NOT NULL UNIQUE,
            platform TEXT NOT NULL DEFAULT 'android',
            device_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_ok_at TEXT,
            last_error TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1
        );
        CREATE INDEX IF NOT EXISTS idx_app_push_acct ON app_push_tokens(app_account_id);
        CREATE TABLE IF NOT EXISTS app_push_log (
            key TEXT PRIMARY KEY,
            created_at TEXT NOT NULL
        );
        """
    )
    db.conn.commit()


# --------------------------------------------------------------------------- categories and titles
def category_for_kind(kind: str) -> str:
    kind = str(kind or "")
    if (kind.startswith("order_") or kind.startswith("request_") or kind.startswith("renewal_")
            or kind.startswith("topup_") or kind.startswith("paid_") or kind in ("payment", "payment_decision")):
        return "payment"
    if kind.startswith("notice") or kind.startswith("broadcast") or kind.startswith("announce"):
        return "ann"
    if kind.startswith("data"):
        return "data"
    if kind.startswith("expiry") or kind.startswith("trial"):
        return "expiry"
    return "general"


def title_for_kind(kind: str) -> str:
    kind = str(kind or "")
    if kind in TITLES:
        return TITLES[kind]
    if kind.startswith("order_"):
        return TITLES["order_granted"] if kind.endswith("granted") else TITLES["order_rejected"]
    if kind.startswith("request_"):
        return TITLES["request_approved"] if kind.endswith("approved") else TITLES["request_rejected"]
    if kind.startswith("renewal_") or kind.startswith("topup_"):
        return TITLES["request_approved"] if kind.endswith("approved") else TITLES["request_rejected"]
    if kind.startswith("paid_granted"):
        return TITLES["order_granted"]
    if kind.startswith("paid_"):
        return "DEIZZEN replied"
    if kind.startswith("broadcast"):
        return TITLES["broadcast"]
    if kind.startswith("notice"):
        return TITLES["notice"]
    if kind.startswith("trial_12h"):
        return "Trial ends in 12 hours"
    if kind.startswith("expiry"):
        return TITLES["expiry_12h"]
    if kind.startswith("data"):
        return TITLES["data_80"]
    return "Deizzen Stack"


# --------------------------------------------------------------------------- preferences
def _pref_allowed(db, acct_id: int, category: str) -> bool:
    """Alert switches for expiry, data and announcements. Payments always pass."""
    if category in ("general", "payment"):
        return True
    try:
        from stack import bot_store as bs
    except Exception:
        return True
    prefs = {"expiry": True, "data": True, "ann": True}
    keys = []
    try:
        row = db.conn.execute("SELECT tg_id FROM app_accounts WHERE id=?", (int(acct_id),)).fetchone()
        if row and row[0]:
            keys.append(f"alerts:{int(row[0])}")
    except Exception:
        pass
    keys.append(f"alerts:app:{int(acct_id)}")
    for key in keys:
        try:
            raw = bs.get_setting(db, key, "")
            if raw:
                data = json.loads(raw)
                for k in prefs:
                    if k in data:
                        prefs[k] = bool(data[k])
        except Exception:
            pass
    return bool(prefs.get(category, True))


# --------------------------------------------------------------------------- dedupe
def _seen_keys(db, keys):
    if not keys:
        return set()
    out = set()
    cutoff = (_now_dt() - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for key in keys:
        try:
            row = db.conn.execute("SELECT created_at FROM app_push_log WHERE key=?", (key,)).fetchone()
        except Exception:
            continue
        if not row:
            continue
        if key.startswith("once:"):
            out.add(key)
        elif str(row[0]) >= cutoff:
            out.add(key)
    return out


def _mark_keys(db, keys):
    now = _now()
    for key in keys:
        try:
            db.conn.execute(
                "INSERT OR IGNORE INTO app_push_log(key, created_at) VALUES (?,?)", (key, now))
        except Exception:
            pass
    try:
        db.conn.commit()
    except Exception:
        pass


def _msg_key(acct_id: int, kind: str, text: str) -> str:
    digest = hashlib.sha1(f"{acct_id}|{kind}|{text}".encode("utf-8", "replace")).hexdigest()[:20]
    return f"msg:{digest}"


# --------------------------------------------------------------------------- tokens
def register_token(db, acct_id: int, token: str, platform: str = "android", device_id: str = "") -> int:
    ensure_tables(db)
    token = str(token or "").strip()
    if not TOKEN_RE.match(token):
        raise ValueError("invalid_push_token")
    platform = (str(platform or "android").strip().lower() or "android")[:20]
    device_id = str(device_id or "").strip()[:100]
    now = _now()
    if device_id:
        db.conn.execute(
            "UPDATE app_push_tokens SET active=0, updated_at=? "
            "WHERE app_account_id=? AND device_id=? AND token<>?",
            (now, int(acct_id), device_id, token))
    db.conn.execute(
        "INSERT INTO app_push_tokens(app_account_id, token, platform, device_id, created_at, updated_at, active) "
        "VALUES (?,?,?,?,?,?,1) "
        "ON CONFLICT(token) DO UPDATE SET app_account_id=excluded.app_account_id, platform=excluded.platform, "
        "device_id=excluded.device_id, updated_at=excluded.updated_at, active=1, last_error=''",
        (int(acct_id), token, platform, device_id, now, now))
    db.conn.commit()
    return count_tokens(db, acct_id)


def unregister_token(db, acct_id: int, token: str = "", device_id: str = "") -> int:
    ensure_tables(db)
    now = _now()
    token = str(token or "").strip()
    device_id = str(device_id or "").strip()
    if token:
        db.conn.execute(
            "UPDATE app_push_tokens SET active=0, updated_at=? WHERE app_account_id=? AND token=?",
            (now, int(acct_id), token))
    elif device_id:
        db.conn.execute(
            "UPDATE app_push_tokens SET active=0, updated_at=? WHERE app_account_id=? AND device_id=?",
            (now, int(acct_id), device_id))
    else:
        db.conn.execute(
            "UPDATE app_push_tokens SET active=0, updated_at=? WHERE app_account_id=?",
            (now, int(acct_id)))
    db.conn.commit()
    return count_tokens(db, acct_id)


def count_tokens(db, acct_id: int) -> int:
    try:
        row = db.conn.execute(
            "SELECT COUNT(*) FROM app_push_tokens WHERE app_account_id=? AND active=1",
            (int(acct_id),)).fetchone()
        return int(row[0]) if row else 0
    except Exception:
        return 0


def _active_tokens(db, acct_id: int):
    try:
        rows = db.conn.execute(
            "SELECT id, token FROM app_push_tokens WHERE app_account_id=? AND active=1",
            (int(acct_id),)).fetchall()
        return [(int(r["id"]), r["token"]) for r in rows]
    except Exception:
        return []


# --------------------------------------------------------------------------- transport
def _post_push(messages):
    """POST messages to the Expo push API. Returns one ticket-ish dict per message."""
    fallback = [{"status": "error", "details": {"error": "NetworkError"}} for _ in messages]
    if not messages:
        return []
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    access = _push_token()
    if access:
        headers["Authorization"] = f"Bearer {access}"
    try:
        req = urllib.request.Request(
            _push_url(), data=json.dumps(messages).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        return [{"status": "error", "details": {"error": f"HTTP{exc.code}"}} for _ in messages]
    except Exception:
        return fallback
    tickets = data.get("data") if isinstance(data, dict) else None
    if isinstance(tickets, dict):
        tickets = [tickets]
    if not isinstance(tickets, list) or len(tickets) != len(messages):
        return fallback
    return tickets


def _send_to_rows(db, rows, title: str, body: str, category: str, kind: str, data=None) -> int:
    """Send one message to the given (row_id, token) pairs; clean up dead tokens."""
    if not rows:
        return 0
    channel = CHANNEL.get(category, "announcements")
    payload_data = {"kind": kind, "category": category}
    if isinstance(data, dict):
        payload_data.update(data)
    messages = []
    for _, token in rows:
        messages.append({
            "to": token,
            "title": str(title)[:120],
            "body": str(body)[:500],
            "sound": "default",
            "priority": "high",
            "channelId": channel,
            "data": payload_data,
        })
    sent = 0
    now = _now()
    for start in range(0, len(messages), 100):
        batch = messages[start:start + 100]
        row_batch = rows[start:start + 100]
        tickets = _post_push(batch)
        for (row_id, token), ticket in zip(row_batch, tickets):
            try:
                if isinstance(ticket, dict) and ticket.get("status") == "ok":
                    sent += 1
                    db.conn.execute(
                        "UPDATE app_push_tokens SET last_ok_at=?, last_error='' WHERE id=?",
                        (now, row_id))
                    continue
                err = ""
                if isinstance(ticket, dict):
                    details = ticket.get("details") or {}
                    err = str(details.get("error") or ticket.get("message") or "error")[:200]
                db.conn.execute(
                    "UPDATE app_push_tokens SET last_error=? WHERE id=?", (err or "error", row_id))
                if err == "DeviceNotRegistered":
                    db.conn.execute(
                        "UPDATE app_push_tokens SET active=0, updated_at=? WHERE id=?", (now, row_id))
            except Exception:
                pass
    try:
        db.conn.commit()
    except Exception:
        pass
    return sent


# --------------------------------------------------------------------------- public send paths
def notify_app_account(db, acct_id: int, kind: str, text: str, title: str = "",
                       data=None, dedupe: str = "") -> int:
    """Push one alert to every active device of an app account. Never raises."""
    try:
        ensure_tables(db)
        acct_id = int(acct_id)
        category = category_for_kind(kind)
        if not _pref_allowed(db, acct_id, category):
            return 0
        keys = []
        if dedupe:
            keys.append(f"once:{dedupe}")
        keys.append(_msg_key(acct_id, kind, text))
        if _seen_keys(db, keys):
            return 0
        rows = _active_tokens(db, acct_id)
        _mark_keys(db, [k for k in keys if k.startswith("once:")])
        if not rows:
            return 0
        sent = _send_to_rows(db, rows, title or title_for_kind(kind), text, category, kind, data)
        _mark_keys(db, [_msg_key(acct_id, kind, text)])
        return sent
    except Exception:
        return 0


def push_for_tg(db, tg_id: int, kind: str, text: str) -> int:
    """Push a bot notification to the app account linked to this Telegram ID (if any)."""
    try:
        ensure_tables(db)
        row = db.conn.execute(
            "SELECT id FROM app_accounts WHERE tg_id=?", (int(tg_id),)).fetchone()
        if not row:
            return 0
        return notify_app_account(db, int(row[0]), kind, text)
    except Exception:
        return 0


# --------------------------------------------------------------------------- account owners
def _owners_for_account(db, account_id: int):
    owners = set()
    try:
        for r in db.conn.execute(
                "SELECT app_account_id FROM app_account_owner WHERE account_id=?", (int(account_id),)):
            owners.add(int(r[0]))
    except Exception:
        pass
    try:
        for r in db.conn.execute(
                "SELECT ao.app_account_id FROM bot_ownership bo "
                "JOIN app_accounts ao ON ao.tg_id=bo.tg_id WHERE bo.account_id=?",
                (int(account_id),)):
            owners.add(int(r[0]))
    except Exception:
        pass
    return sorted(owners)


# --------------------------------------------------------------------------- workers
def run_expiry_alerts(db, now=None) -> list:
    """Send 12-hour and expired alerts. Called by expiry_worker (every 15 min)."""
    sent = []
    try:
        ensure_tables(db)
    except Exception:
        return sent
    now_dt = now or _now_dt()
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    soon_iso = (now_dt + timedelta(hours=12)).strftime("%Y-%m-%dT%H:%M:%SZ")
    recent_iso = (now_dt - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1) Active accounts that end in the next 12 hours.
    try:
        rows = db.conn.execute(
            "SELECT id, username, protocol, expires_at FROM accounts "
            "WHERE status='active' AND expires_at IS NOT NULL AND expires_at > ? AND expires_at <= ?",
            (now_iso, soon_iso)).fetchall()
    except Exception:
        rows = []
    for a in rows:
        exp = _parse_ts(a["expires_at"])
        hours = max(1, int(round((exp - now_dt).total_seconds() / 3600.0))) if exp else 12
        label = PROTOCOL_LABEL.get(a["protocol"], a["protocol"])
        text = f"Your {label} account '{a['username']}' expires in about {hours} hour{'s' if hours != 1 else ''}. Renew to keep it on."
        for owner in _owners_for_account(db, a["id"]):
            n = notify_app_account(
                db, owner, "expiry_12h", text,
                data={"account_id": int(a["id"]), "protocol": a["protocol"]},
                dedupe=f"exp12:{a['id']}:{owner}:{a['expires_at']}")
            if n:
                sent.append({"kind": "expiry_12h", "app_account_id": owner, "account_id": int(a["id"])})

    # 2) Accounts that ended in the last 24 hours.
    try:
        rows = db.conn.execute(
            "SELECT id, username, protocol, expires_at FROM accounts "
            "WHERE status<>'deleted' AND expires_at IS NOT NULL AND expires_at <= ? AND expires_at >= ?",
            (now_iso, recent_iso)).fetchall()
    except Exception:
        rows = []
    for a in rows:
        label = PROTOCOL_LABEL.get(a["protocol"], a["protocol"])
        text = f"Your {label} account '{a['username']}' expired. Its sessions were ended and it is now off."
        for owner in _owners_for_account(db, a["id"]):
            n = notify_app_account(
                db, owner, "expiry_ended", text,
                data={"account_id": int(a["id"]), "protocol": a["protocol"]},
                dedupe=f"expired:{a['id']}:{owner}:{a['expires_at']}")
            if n:
                sent.append({"kind": "expiry_ended", "app_account_id": owner, "account_id": int(a["id"])})

    # 3) Paid plan or trial that ends in the next 12 hours.
    try:
        accts = db.conn.execute(
            "SELECT id, plan_expires_at, trial_ends_at FROM app_accounts").fetchall()
    except Exception:
        accts = []
    for acct in accts:
        plan_end = acct["plan_expires_at"]
        trial_end = acct["trial_ends_at"]
        ts = plan_end if (plan_end and str(plan_end) > now_iso) else trial_end
        if not ts or not (now_iso < str(ts) <= soon_iso):
            continue
        exp = _parse_ts(ts)
        hours = max(1, int(round((exp - now_dt).total_seconds() / 3600.0))) if exp else 12
        what = "plan" if ts == plan_end else "free trial"
        text = f"Your {what} ends in about {hours} hour{'s' if hours != 1 else ''}. Pay by M-Pesa to keep your accounts."
        n = notify_app_account(
            db, int(acct["id"]), "expiry_12h", text,
            dedupe=f"plan12:{acct['id']}:{ts}")
        if n:
            sent.append({"kind": "expiry_12h", "app_account_id": int(acct["id"]), "account_id": None})
    return sent


def run_data_alerts(db, now=None) -> list:
    """Send 80% and 100% data alerts. Called by bandwidth_worker."""
    sent = []
    try:
        ensure_tables(db)
    except Exception:
        return sent
    try:
        rows = db.conn.execute(
            "SELECT id, username, protocol, used_bytes, quota_bytes, expires_at FROM accounts "
            "WHERE status='active' AND quota_bytes > 0 AND used_bytes > 0").fetchall()
    except Exception:
        return sent
    for a in rows:
        try:
            used = float(a["used_bytes"] or 0)
            quota = float(a["quota_bytes"] or 0)
        except Exception:
            continue
        if quota <= 0:
            continue
        ratio = used / quota
        if ratio >= 1.0:
            kind, pct = "data_100", 100
        elif ratio >= 0.8:
            kind, pct = "data_80", 80
        else:
            continue
        label = PROTOCOL_LABEL.get(a["protocol"], a["protocol"])
        used_gb = used / (1024 ** 3)
        quota_gb = quota / (1024 ** 3)
        if kind == "data_100":
            text = (f"Your {label} account '{a['username']}' has used all its data "
                    f"({used_gb:.2f} of {quota_gb:.2f} GB). Top up to turn it back on.")
        else:
            text = (f"Your {label} account '{a['username']}' has used {int(ratio * 100)}% of its data "
                    f"({used_gb:.2f} of {quota_gb:.2f} GB).")
        stamp = f"{int(quota)}:{a['expires_at'] or ''}"
        for owner in _owners_for_account(db, a["id"]):
            n = notify_app_account(
                db, owner, kind, text,
                data={"account_id": int(a["id"]), "protocol": a["protocol"]},
                dedupe=f"data{pct}:{a['id']}:{owner}:{stamp}")
            if n:
                sent.append({"kind": kind, "app_account_id": owner, "account_id": int(a["id"])})
    return sent
