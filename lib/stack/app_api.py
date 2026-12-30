# app_api.py — Stage 2 app API: pairing codes, tokens, /api/me, /api/health, /api/stats, /api/notifications/unread
# Loaded by lib/stack/__init__.py; live on panel.deizzen.net/api behind nginx. Secrets via env (never committed).

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import stack.db as _db
import stack.app_accounts as _accounts
import stack.health as _health
import stack.online as _online
import stack.state as _state
from stack.bot_emoji import EMOJI as _E
from stack.bot_store import get_setting, set_setting
from stack.paid_flow import get_subscription, days_left, plan as _plan
import stack.app_features as _features

APP_API_PORT = int(os.environ.get("DEIZZEN_APP_API_PORT", "8443"))
APP_API_HOST = os.environ.get("DEIZZEN_APP_API_HOST", "127.0.0.1")
PAIRING_SECRET = os.environ.get("DEIZZEN_PAIRING_SECRET", "")
TOKEN_SECRET = os.environ.get("DEIZZEN_TOKEN_SECRET", "")
APP_API_MIGRATION_VERSION = 16
PAIRING_TTL_SECONDS = 300  # 5 minutes
PAIRING_RATE_LIMIT = int(os.environ.get("DEIZZEN_PAIRING_RATE_LIMIT", "5"))
PAIRING_RATE_WINDOW = int(os.environ.get("DEIZZEN_PAIRING_RATE_WINDOW", "60"))
APP_LOGIN_RATE_LIMIT = int(os.environ.get("DEIZZEN_LOGIN_RATE_LIMIT", "10"))
APP_LOGIN_RATE_WINDOW = int(os.environ.get("DEIZZEN_LOGIN_RATE_WINDOW", "600"))
APP_IMPORT_RATE_LIMIT = int(os.environ.get("DEIZZEN_IMPORT_RATE_LIMIT", "10"))
APP_IMPORT_RATE_WINDOW = int(os.environ.get("DEIZZEN_IMPORT_RATE_WINDOW", "600"))

_last_speed_result_lock = False


def _file_secret(name: str) -> str:
    """Read a secret from os.environ, or from the app/bot env files as a fallback."""
    val = os.environ.get(name, "")
    if val:
        return val
    paths = (
        os.environ.get("DEIZZEN_APP_ENV", "/etc/deizzen-stack/app-api.env"),
        os.environ.get("DEIZZEN_BOT_ENV", "/etc/deizzen-stack/bot.env"),
    )
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                for line in fh:
                    key, sep, raw = line.strip().partition("=")
                    if sep and key.strip() == name:
                        value = raw.strip().strip('"').strip("'")
                        if value:
                            return value
        except Exception:
            continue
    return ""


def _pairing_secret() -> str:
    return PAIRING_SECRET or _file_secret("DEIZZEN_PAIRING_SECRET")


def _token_secret() -> str:
    return TOKEN_SECRET or _file_secret("DEIZZEN_TOKEN_SECRET")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hash_pairing_code(code: str, secret: str) -> str:
    return hashlib.sha256(f"{code}\x00{secret}".encode()).hexdigest()


def _rate_limited(key: str) -> bool:
    """Record one attempt for the key. Return True if the key is over the limit."""
    now = time.time()
    win = getattr(_rate_limited, "_window", None)
    if win is None:
        win = {}
        _rate_limited._window = win
    stamps = [ts for ts in win.get(key, []) if ts > now - PAIRING_RATE_WINDOW]
    if len(stamps) >= PAIRING_RATE_LIMIT:
        win[key] = stamps
        return True
    stamps.append(now)
    win[key] = stamps
    return False


def _rate_hit(key: str, limit: int, window: int) -> bool:
    """Record one attempt. Return True when the key is already over the limit."""
    now = time.time()
    win = getattr(_rate_hit, "_win", None)
    if win is None:
        win = {}
        _rate_hit._win = win
    stamps = [ts for ts in win.get(key, []) if ts > now - window]
    if len(stamps) >= limit:
        win[key] = stamps
        return True
    stamps.append(now)
    win[key] = stamps
    return False


def _rate_peek(key: str, limit: int, window: int) -> bool:
    now = time.time()
    win = getattr(_rate_hit, "_win", None) or {}
    stamps = [ts for ts in win.get(key, []) if ts > now - window]
    return len(stamps) >= limit


def _rate_clear(key: str) -> None:
    win = getattr(_rate_hit, "_win", None)
    if win is not None:
        win.pop(key, None)


def create_pairing(db, code: str, source: str):
    if not _pairing_secret():
        raise RuntimeError("DEIZZEN_PAIRING_SECRET is not set")
    raw_code = secrets.token_urlsafe(6)
    hashed = _hash_pairing_code(raw_code, _pairing_secret())
    expires_at_dt = datetime.now(timezone.utc) + timedelta(seconds=PAIRING_TTL_SECONDS)
    now_str = _now_iso()
    expires_at_str = expires_at_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    db.conn.execute(
        """INSERT INTO app_pairings (code_hash, source, created_at, expires_at, status)
           VALUES (?,?,?,?,?)""",
        (hashed, source, now_str, expires_at_str, "pending"),
    )
    db.conn.commit()
    return raw_code


def _bot_url(start_param: str = "") -> str:
    uname = (
        os.environ.get("DEIZZEN_BOT_USERNAME")
        or os.environ.get("BOT_USERNAME")
        or _file_secret("DEIZZEN_BOT_USERNAME")
        or ""
    ).strip().lstrip("@")
    base = "https://t.me/" + uname if uname else ""
    if base and start_param:
        return base + "?start=" + start_param
    return base


def create_pairing_request(db, key: str = "app"):
    """Create a one-time random Telegram start link and a phone-only secret.

    Returns {"pairing_id", "code", "expires_in", "bot_url"}.
    `code` is the random start parameter that goes into the Telegram deep link
    (https://t.me/<bot>?start=<code>). It works once, expires in 5 minutes and
    binds to the first Telegram user who opens it. Only the phone that holds
    `pairing_id` (with its random source secret) can collect the token.
    """
    if not _pairing_secret():
        raise RuntimeError("DEIZZEN_PAIRING_SECRET is not set")
    if _rate_limited(key):
        raise RuntimeError("rate limited")
    now_dt = datetime.now(timezone.utc)
    expires_dt = now_dt + timedelta(seconds=PAIRING_TTL_SECONDS)
    now_str = _now_iso()
    expires_str = expires_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    source = secrets.token_urlsafe(24)
    for _ in range(10):
        code = secrets.token_urlsafe(24)  # 32 chars: valid Telegram start parameter
        hashed = _hash_pairing_code(code, _pairing_secret())
        clash = db.conn.execute(
            "SELECT 1 FROM app_pairings WHERE code_hash=? AND status='pending' AND expires_at > ?",
            (hashed, now_str),
        ).fetchone()
        if clash:
            continue
        cur = db.conn.execute(
            "INSERT INTO app_pairings (code_hash, source, created_at, expires_at, status) "
            "VALUES (?,?,?,?,?)",
            (hashed, source, now_str, expires_str, "pending"),
        )
        db.conn.commit()
        return {
            "pairing_id": "%d.%s" % (cur.lastrowid, source),
            "code": code,
            "expires_in": PAIRING_TTL_SECONDS,
            "bot_url": _bot_url(code),
        }
    raise RuntimeError("could not create code")


def pairing_pending(db, code: str) -> bool:
    if not _pairing_secret():
        return False
    hashed = _hash_pairing_code(str(code), _pairing_secret())
    row = db.conn.execute(
        "SELECT 1 FROM app_pairings WHERE code_hash=? AND status='pending' AND expires_at > ?",
        (hashed, _now_iso()),
    ).fetchone()
    return row is not None


def pairing_open(db, code: str, tg_id: int) -> bool:
    """Bind an unused start link to this Telegram user and return True.

    The first Telegram user who opens the link owns it. Another user gets False.
    """
    if not _pairing_secret():
        return False
    hashed = _hash_pairing_code(str(code), _pairing_secret())
    now_str = _now_iso()
    cur = db.conn.execute(
        """UPDATE app_pairings SET tg_id=?
           WHERE code_hash=? AND status='pending' AND tg_id IS NULL
           AND created_at <= ? AND expires_at > ?""",
        (int(tg_id), hashed, now_str, now_str),
    )
    db.conn.commit()
    if cur.rowcount > 0:
        return True
    row = db.conn.execute(
        """SELECT 1 FROM app_pairings
           WHERE code_hash=? AND status='pending' AND tg_id=? AND expires_at > ?""",
        (hashed, int(tg_id), now_str),
    ).fetchone()
    return row is not None


def claim_pairing(db, pairing_id: str):
    """Exchange the phone-only pairing_id for a token after the bot confirmed."""
    if not _token_secret():
        raise RuntimeError("DEIZZEN_TOKEN_SECRET is not set")
    raw = str(pairing_id or "")
    if "." not in raw:
        raise RuntimeError("bad pairing id")
    pid_s, source = raw.split(".", 1)
    try:
        pid = int(pid_s)
    except ValueError:
        raise RuntimeError("bad pairing id")
    return create_token(db, pid, source)


def confirm_pairing(db, code: str, tg_id: int):
    if not _pairing_secret():
        raise RuntimeError("DEIZZEN_PAIRING_SECRET is not set")
    hashed = _hash_pairing_code(str(code), _pairing_secret())
    cur = db.conn.execute(
        """UPDATE app_pairings
           SET tg_id=?, status='confirmed', confirmed_at=?
           WHERE code_hash=? AND status='pending'
           AND (tg_id IS NULL OR tg_id=?)
           AND created_at <= ? AND expires_at > ?""",
        (int(tg_id), _now_iso(), hashed, int(tg_id), _now_iso(), _now_iso()),
    )
    db.conn.commit()
    return cur.rowcount > 0


def consume_pairing(db, code: str):
    if not _pairing_secret():
        raise RuntimeError("DEIZZEN_PAIRING_SECRET is not set")
    hashed = _hash_pairing_code(str(code), _pairing_secret())
    cur = db.conn.execute(
        """UPDATE app_pairings
           SET status='consumed'
           WHERE code_hash=? AND status='pending'""",
        (hashed,),
    )
    db.conn.commit()
    return cur.rowcount > 0


# ---------------------------------------------------------------------------
# App accounts: helpers used by the Telegram bot (Admin Panel) and the app.
# ---------------------------------------------------------------------------
def create_import_id(db, tg_id: int) -> str:
    """Make a new single-use App ID for this Telegram user (10 minutes)."""
    return _accounts.create_import_id(db, tg_id, _pairing_secret())


def list_app_accounts(db, limit=8, offset=0, pending_only=False):
    return _accounts.list_accounts(db, limit, offset, pending_only)


def count_app_accounts(db, pending_only=False) -> int:
    return _accounts.count_accounts(db, pending_only)


def get_app_account(db, account_id):
    return _accounts.get_account(db, account_id)


def approve_app_account(db, account_id):
    acct = _accounts.approve_account(db, account_id)
    if acct and acct.get("tg_id"):
        try:
            import stack.bot_store as bs
            user = bs.get_user(db, acct["tg_id"])
            if user and (user.get("status") or "") in ("new", "pending"):
                bs.set_user_status(db, acct["tg_id"], "approved")
        except Exception:
            pass
    return acct


def set_app_account_password(db, account_id, password):
    _accounts.set_account_password(db, account_id, password)
    _accounts.revoke_account_sessions(db, account_id)


def password_problem(password) -> str | None:
    return _accounts.password_problem(password)


def create_token(db, pairing_id: int, source: str) -> str:
    cur = db.conn.execute(
        "SELECT id, source, status, expires_at FROM app_pairings WHERE id=?",
        (pairing_id,),
    )
    pairing = cur.fetchone()
    if not pairing:
        raise RuntimeError("pairing not found")
    if pairing["source"] != source:
        raise RuntimeError("source mismatch")
    if pairing["status"] != "confirmed":
        raise RuntimeError("pairing not confirmed")
    if not pairing["expires_at"] or pairing["expires_at"] <= _now_iso():
        raise RuntimeError("pairing expired")
    # Single use: only the first claim can change confirmed -> consumed.
    now_str = _now_iso()
    claimed = db.conn.execute(
        """UPDATE app_pairings SET status='consumed'
           WHERE id=? AND source=? AND status='confirmed' AND expires_at > ?""",
        (pairing_id, source, now_str),
    )
    if claimed.rowcount != 1:
        db.conn.commit()
        raise RuntimeError("pairing already claimed")
    token = secrets.token_urlsafe(48)
    token_hash = hashlib.sha256(f"{token}\x00{_token_secret()}".encode()).hexdigest()
    db.conn.execute(
        """INSERT INTO app_tokens (pairing_id, token_hash, source, created_at, revoked_at)
           VALUES (?,?,?,?,?)""",
        (pairing_id, token_hash, source, now_str, None),
    )
    db.conn.commit()
    return token


def verify_token(db, token: str) -> dict | None:
    if not _token_secret():
        raise RuntimeError("DEIZZEN_TOKEN_SECRET is not set")
    token_hash = hashlib.sha256(f"{token}\x00{_token_secret()}".encode()).hexdigest()
    cur = db.conn.execute(
        """SELECT a.id, a.pairing_id, a.source, a.created_at, a.revoked_at, p.tg_id
           FROM app_tokens a JOIN app_pairings p ON p.id = a.pairing_id
           WHERE a.token_hash=? AND a.revoked_at IS NULL
           AND p.status IN ('confirmed','consumed') AND p.expires_at > ?""",
        (token_hash, _now_iso()),
    )
    row = cur.fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "pairing_id": row["pairing_id"],
        "source": row["source"],
        "created_at": row["created_at"],
        "tg_id": row["tg_id"],
    }


def verify_auth(db, token: str) -> dict | None:
    """Accept an app account session token or an old phone sign-in token."""
    try:
        v = verify_token(db, token)
    except Exception:
        v = None
    if v:
        return v
    try:
        return _accounts.verify_session(db, token, _token_secret())
    except Exception:
        return None


def revoke_token(db, token: str) -> bool:
    if not _token_secret():
        raise RuntimeError("DEIZZEN_TOKEN_SECRET is not set")
    token_hash = hashlib.sha256(f"{token}\x00{_token_secret()}".encode()).hexdigest()
    cur = db.conn.execute(
        """UPDATE app_tokens
           SET revoked_at=?
           WHERE token_hash=? AND revoked_at IS NULL""",
        (_now_iso(), token_hash),
    )
    db.conn.commit()
    ok = cur.rowcount > 0
    try:
        if _accounts.revoke_session(db, token, _token_secret()):
            ok = True
    except Exception:
        pass
    return ok


def me_data(db, tg_id: int) -> dict:
    user = db.conn.execute(
        "SELECT tg_id, first_name, username, status, plan_id FROM bot_users WHERE tg_id=?",
        (tg_id,),
    ).fetchone()
    if not user:
        return {"tg_id": tg_id, "is_signed_in": False, "error": "Not available"}
    sub = get_subscription(db, tg_id)
    days = days_left(sub) if sub else 0
    plan_key = sub.get("plan_key") if sub else None
    plan = _plan(plan_key) if plan_key else None
    tier = "free"
    if sub and sub.get("status") == "active":
        tier = "premium"
    elif user["status"] == "owner":
        tier = "owner"
    return {
        "tg_id": user["tg_id"],
        "first_name": user["first_name"] or "\u2014",
        "username": user["username"] or "",
        "status": user["status"] or "new",
        "tier": tier,
        "plan": plan["label"] if plan else ((sub or {}).get("plan_label") or ""),
        "days_left": days,
        "subscription_active": bool(sub and sub.get("status") == "active"),
    }


def me_data_account(db, acct) -> dict:
    """Profile data for an app account. Linked accounts show bot plan and days."""
    tg_id = acct.get("tg_id")
    if tg_id:
        data = me_data(db, int(tg_id))
        if data.get("is_signed_in") is False:
            data = {
                "tg_id": int(tg_id),
                "first_name": acct.get("name") or acct.get("username") or "\u2014",
                "username": acct.get("username") or "",
                "status": "approved" if acct.get("approved") else "pending",
                "tier": "free",
                "plan": "",
                "days_left": 0,
                "subscription_active": False,
            }
        elif acct.get("name"):
            data["first_name"] = acct["name"]
        if acct.get("approved") and (data.get("status") or "") in ("new", "pending"):
            data["status"] = "approved"
    else:
        data = {
            "tg_id": None,
            "first_name": acct.get("name") or acct.get("username") or "\u2014",
            "username": acct.get("username") or "",
            "status": "approved" if acct.get("approved") else "pending",
            "tier": "free",
            "plan": "",
            "days_left": 0,
            "subscription_active": False,
        }
    data["app_username"] = acct.get("username") or ""
    data["linked"] = bool(tg_id)
    data["approved"] = bool(acct.get("approved") or (tg_id and data.get("status") == "approved"))
    if not tg_id:
        # App-only account: plan and days come from the app subscription columns.
        exp = acct.get("plan_expires_at")
        if exp and str(exp) > _now_iso():
            try:
                from datetime import datetime as _dt
                exp_dt = _dt.strptime(str(exp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                now_dt = _dt.now(timezone.utc)
                secs = (exp_dt - now_dt).total_seconds()
                data["days_left"] = max(0, int((secs + 86399) // 86400)) if secs > 0 else 0
            except Exception:
                data["days_left"] = 0
            data["plan"] = "Standard"
            data["tier"] = "premium"
            data["subscription_active"] = True
        elif acct.get("trial_granted") and not acct.get("trial_ended"):
            data["plan"] = "Trial (free)"
    return data


def health_data() -> dict:
    passed, total, pct = _health.score()
    server_up = _server_up()
    mph = _last_speed_mph()
    return {
        "score_percent": pct,
        "checks_passed": passed,
        "checks_total": total,
        "server_up": server_up,
        "speed_mbps": mph,
    }



def _server_up() -> bool:
    try:
        # health.score returns (passed, total, pct); server_up derived from checks if available.
        passed, total, pct = _health.score()
        # If health exposes a server_up check, use it; else assume True when checks run.
        if hasattr(_health, "server_up"):
            return _health.server_up()
        # best-effort: treat server as up if score can be computed (no exception).
        return True
    except Exception:
        return False


def _last_speed_mph() -> float | None:
    global _last_speed_result_lock
    if _last_speed_result_lock:
        return _last_speed_result_lock
    try:
        from . import speed_liver as _speed_liver
        mph = _speed_liver.public_state().get("download_mbps")
        if mph is not None:
            _last_speed_result_lock = mph
            return mph
    except Exception:
        pass
    try:
        from . import speed_live as _speed_live
        mph = _speed_live.public_state().get("download_mbps")
        if mph is not None:
            _last_speed_result_lock = mph
            return mph
    except Exception:
        pass
    return None



def _state_snapshot(db):
    try:
        if hasattr(_state, "snapshot"):
            return _state.snapshot(db)
        # fallback: derive from known tables
        n_active = db.conn.execute("SELECT COUNT(*) FROM accounts WHERE active=1").fetchone()[0]
        n_total = db.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        return {"server_count": 1, "active_accounts": n_active, "total_accounts": n_total}
    except Exception:
        return {"server_count": 1, "active_accounts": 0, "total_accounts": 0}

def stats_data(db, tg_id: int) -> dict:
    # Public totals only; never per-user details.
    s = _state_snapshot(db)
    online = _online_count_verified(db)
    return {
        "server_count": s.get("server_count") or 0,
        "active_accounts": s.get("active_accounts") or 0,
        "total_accounts": s.get("total_accounts") or 0,
        "online_users": online if online is not None else 0,
    }


def _online_count_verified(db):
    try:
        snap = _online.snapshot(db)
        ssh_users = snap.get("ssh", {}).get("users") or []
        xray_emails = snap.get("xray", {}).get("accounts") or []
        union = set(str(u) for u in ssh_users) | set(str(e) for e in xray_emails)
        return len(union)
    except Exception:
        return None


def notifications_unread(db, tg_id: int) -> dict:
    row = db.conn.execute(
        "SELECT COUNT(*) AS c FROM bot_notifications WHERE tg_id=? AND seen=0",
        (int(tg_id),),
    ).fetchone()
    return {"unread": row["c"]}


def _handle_me(handler: BaseHTTPRequestHandler, db):
    ident = _authenticate(handler, db)
    if not ident:
        _respond(handler, 401, {"error": "not_signed_in"})
        return
    try:
        if "username_lc" in ident:
            acct = _accounts.get_account(db, ident["id"])
            if not acct:
                _respond(handler, 401, {"error": "not_signed_in"})
                return
            data = me_data_account(db, acct)
        else:
            tg_id = ident.get("tg_id")
            if not tg_id:
                _respond(handler, 401, {"error": "not_signed_in"})
                return
            data = me_data(db, tg_id)
    except Exception:
        _respond(handler, 500, {"error": "server_error"})
        return
    _respond(handler, 200, data)


def _handle_health(handler: BaseHTTPRequestHandler):
    try:
        data = health_data()
    except Exception:
        _respond(handler, 500, {"error": "Not available"})
        return
    _respond(handler, 200, data)


def _handle_stats(handler: BaseHTTPRequestHandler, db):
    try:
        data = stats_data(db, 0)
    except Exception:
        _respond(handler, 500, {"error": "Not available"})
        return
    _respond(handler, 200, data)


def _handle_notifications(handler: BaseHTTPRequestHandler, db):
    ident = _authenticate(handler, db)
    if not ident:
        _respond(handler, 401, {"error": "not_signed_in"})
        return
    tg_id = ident.get("tg_id")
    if not tg_id:
        # An app account that is not linked to Telegram has no notifications.
        _respond(handler, 200, {"unread": 0})
        return
    try:
        data = notifications_unread(db, int(tg_id))
    except Exception:
        _respond(handler, 500, {"error": "server_error"})
        return
    _respond(handler, 200, data)


def _authenticate(handler: BaseHTTPRequestHandler, db):
    """Return the signed-in identity: an app account row or an old token dict."""
    auth = handler.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return verify_auth(db, auth.split(" ", 1)[1])
    qs = urlsplit(handler.path).query
    params = {}
    for pair in qs.split("&"):
        if "=" in pair:
            k, val = pair.split("=", 1)
            params[k] = val
    if "tg_id" in params:
        try:
            return {"tg_id": int(params["tg_id"])}
        except ValueError:
            return None
    return None


def _parse_tg_id(handler: BaseHTTPRequestHandler, db=None) -> int | None:
    if db is None:
        db = _db.DB()
    ident = _authenticate(handler, db)
    if not ident:
        return None
    return ident.get("tg_id")


def _client_ip(handler: BaseHTTPRequestHandler) -> str:
    try:
        return str(handler.client_address[0]) if handler.client_address else "?"
    except Exception:
        return "?"


def _app_error(handler: BaseHTTPRequestHandler, status: int, code: str):
    _respond(handler, status, {"error": code})


def _handle_app_signup(handler: BaseHTTPRequestHandler, db):
    body = _read_json(handler)
    username = body.get("username")
    password = body.get("password")
    problem = _accounts.username_problem(username) or _accounts.password_problem(password)
    if problem:
        _app_error(handler, 400, problem)
        return
    if _rate_hit("signup:" + _client_ip(handler), 20, 600):
        _app_error(handler, 429, "rate_limited")
        return
    if _accounts.get_account_by_username(db, username):
        _app_error(handler, 409, "username_taken")
        return
    try:
        acct = _accounts.create_account(db, username, password)
    except Exception:
        if _accounts.get_account_by_username(db, username):
            _app_error(handler, 409, "username_taken")
        else:
            _app_error(handler, 500, "server_error")
        return
    try:
        # App accounts have no join approval step. They get the one 2-day trial.
        _features.after_signup(db, acct)
        acct = _accounts.get_account(db, acct["id"])
    except Exception:
        pass
    try:
        token = _accounts.create_session(db, acct["id"], _token_secret())
    except Exception:
        _app_error(handler, 500, "server_error")
        return
    _respond(handler, 200, {"token": token, "me": me_data_account(db, acct)})


def _handle_app_login(handler: BaseHTTPRequestHandler, db):
    body = _read_json(handler)
    username = str(body.get("username") or "").strip().lower()
    password = body.get("password")
    if not username or not isinstance(password, str) or not password:
        _app_error(handler, 400, "invalid_credentials")
        return
    ip = _client_ip(handler)
    k_pair = "login:" + ip + ":" + username
    k_user = "login:user:" + username
    k_ip = "login:ip:" + ip
    if (_rate_peek(k_pair, APP_LOGIN_RATE_LIMIT, APP_LOGIN_RATE_WINDOW)
            or _rate_peek(k_user, 20, APP_LOGIN_RATE_WINDOW)
            or _rate_peek(k_ip, 40, APP_LOGIN_RATE_WINDOW)):
        _app_error(handler, 429, "rate_limited")
        return
    _rate_hit(k_pair, APP_LOGIN_RATE_LIMIT, APP_LOGIN_RATE_WINDOW)
    _rate_hit(k_user, 20, APP_LOGIN_RATE_WINDOW)
    _rate_hit(k_ip, 40, APP_LOGIN_RATE_WINDOW)
    try:
        acct = _accounts.authenticate(db, username, password)
    except Exception:
        _app_error(handler, 500, "server_error")
        return
    if not acct:
        _app_error(handler, 401, "invalid_credentials")
        return
    _rate_clear(k_pair)
    try:
        token = _accounts.create_session(db, acct["id"], _token_secret())
    except Exception:
        _app_error(handler, 500, "server_error")
        return
    _respond(handler, 200, {"token": token, "me": me_data_account(db, acct)})


def _handle_app_profile(handler: BaseHTTPRequestHandler, db):
    ident = _authenticate(handler, db)
    if not ident or "username_lc" not in ident:
        _app_error(handler, 401, "not_signed_in")
        return
    acct = _accounts.get_account(db, ident["id"])
    if not acct:
        _app_error(handler, 401, "not_signed_in")
        return
    body = _read_json(handler)
    name = str(body.get("name") or "").strip()
    if not name or len(name) > 60 or any(ord(ch) < 32 for ch in name):
        _app_error(handler, 400, "invalid_name")
        return
    try:
        acct = _accounts.set_account_name(db, acct["id"], name)
    except Exception:
        _app_error(handler, 500, "server_error")
        return
    _respond(handler, 200, {"me": me_data_account(db, acct)})


def _handle_app_import(handler: BaseHTTPRequestHandler, db):
    ident = _authenticate(handler, db)
    if not ident or "username_lc" not in ident:
        _app_error(handler, 401, "not_signed_in")
        return
    acct = _accounts.get_account(db, ident["id"])
    if not acct:
        _app_error(handler, 401, "not_signed_in")
        return
    ip = _client_ip(handler)
    k_acct = "import:acct:%d" % acct["id"]
    k_ip = "import:ip:" + ip
    if (_rate_peek(k_acct, APP_IMPORT_RATE_LIMIT, APP_IMPORT_RATE_WINDOW)
            or _rate_peek(k_ip, 30, APP_IMPORT_RATE_WINDOW)):
        _app_error(handler, 429, "rate_limited")
        return
    _rate_hit(k_acct, APP_IMPORT_RATE_LIMIT, APP_IMPORT_RATE_WINDOW)
    _rate_hit(k_ip, 30, APP_IMPORT_RATE_WINDOW)
    body = _read_json(handler)
    try:
        err, tg_id = _accounts.redeem_import_id(db, acct, body.get("app_id"), _pairing_secret())
    except Exception:
        _app_error(handler, 500, "server_error")
        return
    if err:
        status = 409 if err in ("account_already_linked", "telegram_already_linked") else 400
        _app_error(handler, status, err)
        return
    approved = 1 if acct.get("approved") else 0
    try:
        import stack.bot_store as bs
        user = bs.get_user(db, tg_id)
        if user and (user.get("status") or "") in ("approved", "owner"):
            approved = 1
        if approved and user and (user.get("status") or "") in ("new", "pending"):
            bs.set_user_status(db, tg_id, "approved")
    except Exception:
        pass
    now = _now_iso()
    try:
        db.conn.execute(
            "UPDATE app_accounts SET tg_id=?, approved=?, updated_at=? WHERE id=?",
            (int(tg_id), approved, now, int(acct["id"])),
        )
        db.conn.commit()
    except Exception:
        _app_error(handler, 409, "telegram_already_linked")
        return
    fresh = _accounts.get_account(db, acct["id"])
    _respond(handler, 200, {"me": me_data_account(db, fresh)})


def _respond(handler: BaseHTTPRequestHandler, code: int, body: dict):
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json")
    handler.end_headers()
    handler.wfile.write(json.dumps(body, ensure_ascii=False).encode("utf-8"))


def _read_json(handler: BaseHTTPRequestHandler) -> dict:
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        length = 0
    if length <= 0 or length > 4096:
        return {}
    try:
        body = json.loads(handler.rfile.read(length).decode("utf-8"))
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}


class AppAPIHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return  # quiet

    def _db_handle(self):
        """Return (db, owned). The dev server opens one connection per request."""
        d = getattr(self.server, "_db", None)
        if d is not None:
            return d, False
        return _db.DB(), True

    def do_GET(self):
        path = urlsplit(self.path).path.rstrip("/")
        if path == "/api/health":
            _handle_health(self)
            return
        if path.startswith("/api/app/") or path.startswith("/api/admin/"):
            db, owned = self._db_handle()
            try:
                _features.handle_get(self, path, db)
            finally:
                if owned:
                    try:
                        db.close()
                    except Exception:
                        pass
            return
        if path not in ("/api/me", "/api/stats", "/api/notifications/unread"):
            _respond(self, 404, {"error": "Not available"})
            return
        db, owned = self._db_handle()
        try:
            if path == "/api/me":
                _handle_me(self, db)
            elif path == "/api/stats":
                _handle_stats(self, db)
            else:
                _handle_notifications(self, db)
        finally:
            if owned:
                try:
                    db.close()
                except Exception:
                    pass

    def do_POST(self):
        path = urlsplit(self.path).path.rstrip("/")
        allowed = ("/api/pair/start", "/api/pair/claim", "/api/pair/revoke",
                   "/api/app/signup", "/api/app/login", "/api/app/logout",
                   "/api/app/profile", "/api/app/import")
        if path not in allowed and (path.startswith("/api/app/") or path.startswith("/api/admin/")):
            db, owned = self._db_handle()
            try:
                _features.handle_post(self, path, db)
            finally:
                if owned:
                    try:
                        db.close()
                    except Exception:
                        pass
            return
        if path not in allowed:
            _respond(self, 404, {"error": "Not available"})
            return
        db, owned = self._db_handle()
        try:
            if path == "/api/pair/start":
                try:
                    data = create_pairing_request(db, "ip:" + _client_ip(self))
                except RuntimeError as exc:
                    if str(exc) == "rate limited":
                        _respond(self, 429, {"error": "Too many codes. Wait a minute and try again."})
                    else:
                        _respond(self, 500, {"error": "Not available"})
                    return
                except Exception:
                    _respond(self, 500, {"error": "Not available"})
                    return
                _respond(self, 200, data)
            elif path == "/api/pair/claim":
                body = _read_json(self)
                try:
                    token = claim_pairing(db, body.get("pairing_id", ""))
                except Exception:
                    _respond(self, 409, {"error": "Not available"})
                    return
                _respond(self, 200, {"token": token})
            elif path == "/api/app/signup":
                _handle_app_signup(self, db)
            elif path == "/api/app/login":
                _handle_app_login(self, db)
            elif path == "/api/app/profile":
                _handle_app_profile(self, db)
            elif path == "/api/app/import":
                _handle_app_import(self, db)
            else:
                # /api/pair/revoke and /api/app/logout both revoke the bearer token.
                auth = self.headers.get("Authorization", "")
                if not auth.startswith("Bearer "):
                    _respond(self, 401, {"error": "not_signed_in"})
                    return
                try:
                    ok = revoke_token(db, auth.split(" ", 1)[1])
                except Exception:
                    ok = False
                if path == "/api/app/logout":
                    _respond(self, 200, {"ok": bool(ok)})
                else:
                    _respond(self, 200, {"revoked": bool(ok)})
        finally:
            if owned:
                try:
                    db.close()
                except Exception:
                    pass


@_db._migration(15, "app API: pairings, tokens, last speed cache")
def _migration_fn(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS app_pairings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code_hash TEXT NOT NULL,
            source TEXT NOT NULL,
            tg_id INTEGER,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            confirmed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_app_pairings_code_hash ON app_pairings(code_hash);
        CREATE INDEX IF NOT EXISTS idx_app_pairings_status ON app_pairings(status);
        CREATE TABLE IF NOT EXISTS app_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pairing_id INTEGER NOT NULL,
            token_hash TEXT NOT NULL,
            source TEXT NOT NULL,
            created_at TEXT NOT NULL,
            revoked_at TEXT,
            FOREIGN KEY(pairing_id) REFERENCES app_pairings(id)
        );
        CREATE INDEX IF NOT EXISTS idx_app_tokens_token_hash ON app_tokens(token_hash);
        CREATE INDEX IF NOT EXISTS idx_app_tokens_pairing ON app_tokens(pairing_id);
    """)
    db.commit()


# ---------------------------------------------------------------------------
# Standalone dev server (not used in production — panel.deizzen.net/api is
# served by the main stack process via the nginx /api proxy). Kept here so
# the module can be run directly for local smoke tests.
# ---------------------------------------------------------------------------
@_db._migration(16, "app accounts: passwords, sessions, App ID import")
def _migration_accounts(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS app_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            username_lc TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            tg_id INTEGER UNIQUE,
            approved INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_app_accounts_tg ON app_accounts(tg_id);
        CREATE TABLE IF NOT EXISTS app_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            token_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            revoked_at TEXT,
            FOREIGN KEY(account_id) REFERENCES app_accounts(id)
        );
        CREATE INDEX IF NOT EXISTS idx_app_sessions_token_hash ON app_sessions(token_hash);
        CREATE INDEX IF NOT EXISTS idx_app_sessions_account ON app_sessions(account_id);
        CREATE TABLE IF NOT EXISTS app_import_ids (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            id_hash TEXT NOT NULL UNIQUE,
            tg_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used_at TEXT,
            cancelled_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_app_import_ids_tg ON app_import_ids(tg_id);
    """)
    db.commit()


if __name__ == "__main__":
    import stack.app_api  # ensure migration 15 registered
    import stack.db as _dbfirst
    _seed = _dbfirst.DB()  # ensure the schema exists; one connection per request after this
    _seed.close()
    server = ThreadingHTTPServer((APP_API_HOST, APP_API_PORT), AppAPIHandler)
    print(f"app API dev server on http://{APP_API_HOST}:{APP_API_PORT} (pid {os.getpid()})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
