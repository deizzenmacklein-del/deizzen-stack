"""app_features.py — App API for the full Deizzen Stack feature set.

Called by app_api.AppAPIHandler for /api/app/* and /api/admin/* routes that are
not part of the original auth/health/stats endpoints. Every function uses the
same storage helpers as the Telegram bot (bot_store, paid_flow, account_limits,
ssh_accounts, xray_accounts, ...), so the app and the bot share one source of
truth. The server enforces every plan, trial and admin rule here; the app is
only a view.

Secrets are never returned. Admin actions require the signed-in app account to
be linked to the Telegram ID in ADMIN_ID (same rule as the bot).
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import string
import threading
from datetime import datetime, timedelta, timezone

import stack.db as _db
from stack import app_accounts as accounts
from stack import bot_store as bs
from stack import paid_flow as pf
from stack.bot_emoji import EMOJI as _E  # noqa: F401  (kept for parity)

DEFAULT_TZ = "Africa/Nairobi"
TRIAL_DAYS = 2
M_PESA_NUMBER = pf.M_PESA_NUMBER
OWNER_HANDLE = "@deizzen"
OWNER_LINK = pf.CONTACT_TELEGRAM
WHATSAPP_LINK = pf.CONTACT_WHATSAPP
XRAY_PROTOCOLS = ("trojan", "vless", "vmess")
PROTOCOLS = ("ssh", "trojan", "vless", "vmess")
PROTOCOL_LABEL = {"ssh": "SSH", "trojan": "Trojan", "vless": "VLESS", "vmess": "VMess"}


# --------------------------------------------------------------------------- helpers
def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value):
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _days_until(ts) -> int:
    dt = _parse_ts(ts)
    if not dt:
        return 0
    secs = (dt - _now_dt()).total_seconds()
    if secs <= 0:
        return 0
    return int((secs + 86399) // 86400)


def _api():
    import stack.app_api as api
    return api


def _respond(handler, code: int, body: dict):
    _api()._respond(handler, code, body)


def _err(handler, status: int, code: str, message: str = ""):
    body = {"error": code}
    if message:
        body["detail"] = message
    _respond(handler, status, body)


def _body(handler) -> dict:
    return _api()._read_json(handler)


def _admin_id():
    val = _api()._file_secret("ADMIN_ID")
    try:
        return int(str(val).strip()) if val else None
    except ValueError:
        return None


def _admin_tg_ids(db):
    """Telegram IDs that hold an admin role: ADMIN_ID plus bot admins/owners."""
    ids = set()
    admin_id = _admin_id()
    if admin_id:
        ids.add(int(admin_id))
    try:
        for r in db.conn.execute(
                "SELECT tg_id FROM bot_users WHERE status IN ('owner','admin')"):
            if r["tg_id"]:
                ids.add(int(r["tg_id"]))
    except Exception:
        pass
    return ids


def ensure_schema(db):
    """Make sure migration 17 columns/tables exist (idempotent)."""
    cols = {r[1] for r in db.conn.execute("PRAGMA table_info(app_accounts)")}
    if not cols:
        return
    adds = (
        ("blocked", "INTEGER NOT NULL DEFAULT 0"),
        ("timezone", "TEXT NOT NULL DEFAULT ''"),
        ("trial_granted", "INTEGER NOT NULL DEFAULT 0"),
        ("trial_ssh_used", "INTEGER NOT NULL DEFAULT 0"),
        ("trial_xray_used", "INTEGER NOT NULL DEFAULT 0"),
        ("trial_started_at", "TEXT"),
        ("trial_ends_at", "TEXT"),
        ("trial_ended", "INTEGER NOT NULL DEFAULT 0"),
        ("plan_key", "TEXT NOT NULL DEFAULT ''"),
        ("plan_expires_at", "TEXT"),
        ("last_seen", "TEXT"),
        ("bio", "TEXT NOT NULL DEFAULT ''"),
        ("avatar_url", "TEXT NOT NULL DEFAULT ''"),
        ("show_online", "INTEGER NOT NULL DEFAULT 1"),
        ("show_last_active", "INTEGER NOT NULL DEFAULT 1"),
        ("allow_messages_from", "TEXT NOT NULL DEFAULT 'everyone'"),
    )
    for name, ddl in adds:
        if name not in cols:
            db.conn.execute(f"ALTER TABLE app_accounts ADD COLUMN {name} {ddl}")
    db.conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS app_account_owner (
            account_id INTEGER PRIMARY KEY,
            app_account_id INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_app_owner_acct ON app_account_owner(app_account_id);
        CREATE TABLE IF NOT EXISTS app_trial_accounts (
            account_id INTEGER PRIMARY KEY,
            app_account_id INTEGER NOT NULL,
            kind TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS app_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            app_account_id INTEGER,
            tg_id INTEGER,
            plan_key TEXT NOT NULL,
            plan_label TEXT NOT NULL,
            days INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            access TEXT NOT NULL,
            xray_proto TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            code_norm TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'awaiting_payment',
            created_at TEXT NOT NULL,
            decided_at TEXT,
            granted_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_app_orders_acct ON app_orders(app_account_id);
        CREATE INDEX IF NOT EXISTS idx_app_orders_status ON app_orders(status);
        CREATE TABLE IF NOT EXISTS app_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            app_account_id INTEGER,
            tg_id INTEGER,
            account_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            days INTEGER NOT NULL DEFAULT 0,
            gb REAL NOT NULL DEFAULT 0,
            message TEXT NOT NULL DEFAULT '',
            code_norm TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            decided_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_app_requests_status ON app_requests(status);
        CREATE TABLE IF NOT EXISTS app_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            app_account_id INTEGER,
            tg_id INTEGER,
            kind TEXT NOT NULL DEFAULT '',
            text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            seen INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_app_notifications_acct ON app_notifications(app_account_id);
        CREATE TABLE IF NOT EXISTS community_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            author_acct_id INTEGER,
            author_tg_id INTEGER,
            author_name TEXT NOT NULL DEFAULT '',
            text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            deleted_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_community_posts_id ON community_posts(id);
        CREATE TABLE IF NOT EXISTS community_post_likes (
            post_id INTEGER NOT NULL,
            acct_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (post_id, acct_id)
        );
        CREATE TABLE IF NOT EXISTS community_media (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_acct_id INTEGER,
            mime TEXT NOT NULL,
            bytes INTEGER NOT NULL,
            path TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS community_post_reports (
            post_id INTEGER NOT NULL,
            reporter_acct_id INTEGER NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            PRIMARY KEY (post_id, reporter_acct_id)
        );
        CREATE TABLE IF NOT EXISTS community_comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL,
            author_acct_id INTEGER,
            author_tg_id INTEGER,
            author_name TEXT NOT NULL DEFAULT '',
            text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            deleted_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_community_comments_post ON community_comments(post_id, id);
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL DEFAULT 'direct',
            title TEXT NOT NULL DEFAULT '',
            created_by INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_conversations_updated ON conversations(updated_at);
        CREATE TABLE IF NOT EXISTS conversation_members (
            conversation_id INTEGER NOT NULL,
            acct_id INTEGER NOT NULL,
            joined_at TEXT NOT NULL,
            last_read_id INTEGER NOT NULL DEFAULT 0,
            muted INTEGER NOT NULL DEFAULT 0,
            pinned INTEGER NOT NULL DEFAULT 0,
            archived INTEGER NOT NULL DEFAULT 0,
            wallpaper TEXT NOT NULL DEFAULT '',
            theme TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (conversation_id, acct_id)
        );
        CREATE INDEX IF NOT EXISTS idx_conv_members_acct ON conversation_members(acct_id);
        CREATE TABLE IF NOT EXISTS direct_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            sender_acct_id INTEGER,
            text TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'text',
            created_at TEXT NOT NULL,
            deleted_at TEXT,
            edited_at TEXT,
            reply_to_id INTEGER,
            delivery_status TEXT NOT NULL DEFAULT 'sent'
        );
        CREATE INDEX IF NOT EXISTS idx_dm_conv_id ON direct_messages(conversation_id, id);
        CREATE TABLE IF NOT EXISTS message_reactions (
            message_id INTEGER NOT NULL,
            acct_id INTEGER NOT NULL,
            emoji TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            PRIMARY KEY (message_id, acct_id, emoji)
        );
        """
    )
    # Columns added after the tables above were first created (idempotent).
    for table, col, ddl in (
        ("community_posts", "media_id", "INTEGER NOT NULL DEFAULT 0"),
        ("community_comments", "media_id", "INTEGER NOT NULL DEFAULT 0"),
    ):
        try:
            tcols = {r[1] for r in db.conn.execute(f"PRAGMA table_info({table})")}
            if tcols and col not in tcols:
                db.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
        except Exception:
            pass
    db.conn.commit()
    try:
        bs.ensure_bot_columns(db)
        bs.ensure_topup_table(db)
    except Exception:
        pass
    try:
        from stack import app_push
        app_push.ensure_tables(db)
    except Exception:
        pass
    try:
        from stack import app_chat
        app_chat.ensure_tables(db)
    except Exception:
        pass


# --------------------------------------------------------------------------- identity
def _bot_status_blocked(db, tg_id) -> bool:
    try:
        user = bs.get_user(db, int(tg_id))
    except Exception:
        return False
    return bool(user and (user.get("status") or "") in ("blocked", "suspended", "rejected"))


def who_from_handler(db, handler):
    """Return the signed-in identity or None. Enforces blocked status."""
    ident = _api()._authenticate(handler, db)
    if not ident:
        return None
    admin_ids = _admin_tg_ids(db)
    if "username_lc" in ident:
        acct = accounts.get_account(db, ident["id"])
        if not acct:
            return None
        if int(acct.get("blocked") or 0):
            return {"blocked": True, "tg_id": acct.get("tg_id"), "acct": acct,
                    "acct_id": acct["id"], "kind": "app", "admin": False}
        tg = int(acct["tg_id"]) if acct.get("tg_id") else None
        if tg and _bot_status_blocked(db, tg):
            return {"blocked": True, "tg_id": tg, "acct": acct,
                    "acct_id": acct["id"], "kind": "app", "admin": False}
        if not tg and not acct.get("approved"):
            # App-only accounts have no join approval step.
            accounts.approve_account(db, acct["id"])
            acct = accounts.get_account(db, acct["id"])
        try:
            db.conn.execute("UPDATE app_accounts SET last_seen=? WHERE id=?", (_now(), int(acct["id"])))
            db.conn.commit()
        except Exception:
            pass
        return {
            "blocked": False,
            "kind": "app",
            "acct": acct,
            "acct_id": int(acct["id"]),
            "tg_id": tg,
            "admin": bool(tg and int(tg) in admin_ids),
        }
    tg = ident.get("tg_id")
    if not tg:
        return None
    tg = int(tg)
    if _bot_status_blocked(db, tg):
        return {"blocked": True, "tg_id": tg, "acct": None, "acct_id": None,
                "kind": "tg", "admin": False}
    acct = accounts.get_account_by_tg(db, tg)
    if not acct:
        user = bs.get_user(db, tg)
        if not user or (user.get("status") or "") not in ("approved", "owner"):
            # Unknown or unapproved Telegram user cannot use app features.
            return None
    acct_id = int(acct["id"]) if acct else None
    return {"blocked": False, "kind": "tg", "acct": acct, "acct_id": acct_id,
            "tg_id": tg, "admin": bool(tg in admin_ids)}


def _plan_row(db, name=None, plan_id=None):
    if plan_id is not None:
        return bs.get_plan(db, plan_id=plan_id)
    if name:
        return bs.get_plan(db, name=name)
    return bs.default_plan(db)


def _limit_plan(db):
    return _plan_row(db, name="Standard") or _plan_row(db) or {
        "name": "Standard", "max_days": 30, "quota_gb": 50, "max_devices": 2,
        "speed_mbps": 0, "max_accounts": 2,
    }


def _trial_plan(db):
    return _plan_row(db, name="Trial") or {"name": "Trial", "max_days": 2,
                                           "quota_gb": 50, "max_devices": 50,
                                           "speed_mbps": 0, "max_accounts": 2}


def _app_acct_row(db, acct_id):
    return accounts.get_account(db, int(acct_id))


def _own_account_ids(db, who, include_all=False):
    if include_all and who.get("admin"):
        return None  # means "all accounts"
    ids = set()
    tg = who.get("tg_id")
    if tg:
        try:
            for r in db.conn.execute(
                    "SELECT account_id FROM bot_ownership WHERE tg_id=?", (int(tg),)):
                ids.add(int(r["account_id"]))
        except Exception:
            pass
    aid = who.get("acct_id")
    if aid:
        try:
            for r in db.conn.execute(
                    "SELECT account_id FROM app_account_owner WHERE app_account_id=?",
                    (int(aid),)):
                ids.add(int(r["account_id"]))
        except Exception:
            pass
    return ids


def _accounts_for(db, who):
    ids = _own_account_ids(db, who)
    if ids is None:
        return [dict(r) for r in db.conn.execute(
            "SELECT * FROM accounts WHERE status!='deleted' ORDER BY id DESC")]
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    rows = db.conn.execute(
        f"SELECT * FROM accounts WHERE id IN ({marks}) AND status!='deleted' ORDER BY id DESC",
        tuple(ids)).fetchall()
    return [dict(r) for r in rows]


def _owns(db, who, account_id) -> bool:
    if who.get("admin"):
        return True  # admins manage all accounts (same as the Telegram owner panel)
    ids = _own_account_ids(db, who)
    if ids is None:
        return True
    return int(account_id) in ids


def _finish_due_trial(db, who):
    """Expire a trial whose 2 days are over. Mirrors the bot trial worker."""
    tg = who.get("tg_id")
    if tg and not who.get("acct_id") is None:
        pass
    if tg:
        try:
            from stack import trial as trial_mod
            trial_mod.end_due_trials(db)
        except Exception:
            pass
    aid = who.get("acct_id")
    if aid and not tg:
        acct = _app_acct_row(db, aid)
        if not acct or int(acct.get("trial_ended") or 0):
            return
        ends_at = acct.get("trial_ends_at")
        if ends_at and str(ends_at) <= _now():
            try:
                from stack import trial as trial_mod
                rows = db.conn.execute(
                    "SELECT a.* FROM app_trial_accounts t JOIN accounts a ON a.id=t.account_id "
                    "WHERE t.app_account_id=?", (int(aid),)).fetchall()
                for r in rows:
                    try:
                        trial_mod.end_trial_account(db, dict(r), ends_at)
                    except Exception:
                        pass
            except Exception:
                pass
            db.conn.execute(
                "UPDATE app_accounts SET trial_ended=1, updated_at=? WHERE id=?",
                (_now(), int(aid)))
            db.conn.commit()
            _notify_app(db, aid, "trial_ended", "Your free trial has ended. Subscribe to continue.")


def plan_state(db, who):
    """Single source of truth for what this identity may do right now."""
    _finish_due_trial(db, who)
    std = _limit_plan(db)
    trial = _trial_plan(db)
    tg = who.get("tg_id")
    aid = who.get("acct_id")
    owned = len(_accounts_for(db, who))
    out = {
        "mode": "none", "plan_name": "", "days_left": 0, "expires_at": None,
        "trial": {"granted": False, "ssh_used": False, "xray_used": False,
                  "ends_at": None, "ended": False},
        "limits": {"max_days": int(std.get("max_days") or 30),
                   "quota_gb": float(std.get("quota_gb") or 0),
                   "max_devices": int(std.get("max_devices") or 0),
                   "speed_mbps": float(std.get("speed_mbps") or 0),
                   "max_accounts": int(std.get("max_accounts") or 2)},
        "allowed_protocols": list(PROTOCOLS), "owned": owned,
        "slots_left": 0, "subscription": None,
    }
    if who.get("admin"):
        out.update({"mode": "admin", "plan_name": "Owner", "days_left": 30,
                    "slots_left": max(0, out["limits"]["max_accounts"] - owned)})
        return out
    if tg:
        sub = pf.get_subscription(db, tg)
        if sub and pf.subscription_is_current(sub):
            days = pf.days_left(sub)
            out.update({"mode": "paid", "plan_name": "Standard", "days_left": days,
                        "expires_at": sub.get("expires_at"), "subscription": _sub_public(sub)})
            out["limits"]["max_days"] = max(1, min(int(std.get("max_days") or 30), days))
            try:
                avail = pf.available_protocols(db, sub)
                out["allowed_protocols"] = [p for p in PROTOCOLS if p in avail]
            except Exception:
                pass
            out["slots_left"] = max(0, out["limits"]["max_accounts"] - owned)
            return out
        st = bs.trial_state(db, tg)
        out["trial"] = {"granted": st["granted"], "ssh_used": st["ssh_used"],
                        "xray_used": st["xray_used"], "ends_at": st["ends_at"] or None,
                        "ended": st["ended"]}
        if st["granted"] and not st["ended"]:
            days = _days_until(st["ends_at"]) if st["ends_at"] else TRIAL_DAYS
            if not st["ends_at"]:
                days = TRIAL_DAYS
            if days > 0:
                out.update({"mode": "trial", "plan_name": "Trial (free)", "days_left": days,
                            "expires_at": st["ends_at"] or None,
                            "limits": _trial_limits(trial)})
                out["slots_left"] = (0 if st["ssh_used"] else 1) + (0 if st["xray_used"] else 1)
                return out
        # Trial is over and no paid plan.
        return out
    # App-only account
    acct = who.get("acct") or (_app_acct_row(db, aid) if aid else None)
    if not acct:
        return out
    exp = acct.get("plan_expires_at")
    if exp and str(exp) > _now():
        days = _days_until(exp)
        out.update({"mode": "paid", "plan_name": "Standard", "days_left": days,
                    "expires_at": exp,
                    "subscription": {"status": "active", "plan_key": acct.get("plan_key") or "std",
                                     "plan_label": "Standard", "expires_at": exp, "days_left": days,
                                     "access": "full", "xray_proto": ""}})
        out["limits"]["max_days"] = max(1, min(int(std.get("max_days") or 30), days))
        out["slots_left"] = max(0, out["limits"]["max_accounts"] - owned)
        return out
    st = {
        "granted": bool(acct.get("trial_granted")),
        "ssh_used": bool(acct.get("trial_ssh_used")),
        "xray_used": bool(acct.get("trial_xray_used")),
        "ends_at": acct.get("trial_ends_at") or None,
        "ended": bool(acct.get("trial_ended")),
    }
    out["trial"] = st
    if st["granted"] and not st["ended"]:
        days = _days_until(st["ends_at"]) if st["ends_at"] else TRIAL_DAYS
        if days > 0:
            out.update({"mode": "trial", "plan_name": "Trial (free)", "days_left": days,
                        "expires_at": st["ends_at"],
                        "limits": _trial_limits(trial)})
            out["slots_left"] = (0 if st["ssh_used"] else 1) + (0 if st["xray_used"] else 1)
            return out
    return out


def _trial_limits(trial):
    return {"max_days": int(trial.get("max_days") or TRIAL_DAYS),
            "quota_gb": float(trial.get("quota_gb") or 0),
            "max_devices": int(trial.get("max_devices") or 0),
            "speed_mbps": float(trial.get("speed_mbps") or 0),
            "max_accounts": 2}


def _sub_public(sub):
    return {
        "id": sub.get("id"), "status": sub.get("status"),
        "plan_key": sub.get("plan_key"), "plan_label": sub.get("plan_label"),
        "days": sub.get("days"), "access": sub.get("access"),
        "xray_proto": sub.get("xray_proto"), "started_at": sub.get("started_at"),
        "expires_at": sub.get("expires_at"),
        "terms_accepted": bool(sub.get("terms_accepted")),
        "days_left": pf.days_left(sub),
    }


def _me_payload(db, who):
    """Profile data for this identity, including app-only plan/trial state."""
    api = _api()
    acct = who.get("acct")
    if acct:
        data = api.me_data_account(db, acct)
    else:
        data = api.me_data(db, int(who["tg_id"]))
    ps = plan_state(db, who)
    if not who.get("tg_id"):
        data["plan"] = ps["plan_name"] if ps["mode"] in ("paid", "trial") else ""
        data["days_left"] = ps["days_left"]
        data["tier"] = "premium" if ps["mode"] == "paid" else ("owner" if who.get("admin") else "free")
        data["subscription_active"] = ps["mode"] == "paid"
    data["plan_state"] = ps
    data["is_admin"] = bool(who.get("admin"))
    data["timezone"] = _get_timezone(db, who)
    data["approved"] = True if not who.get("tg_id") else bool(data.get("approved"))
    return data


def _get_timezone(db, who) -> str:
    tg = who.get("tg_id")
    if tg:
        try:
            tz = bs.get_user_timezone(db, tg)
            if tz:
                return tz
        except Exception:
            pass
    acct = who.get("acct") or (_app_acct_row(db, who.get("acct_id")) if who.get("acct_id") else None)
    if acct and acct.get("timezone"):
        return acct["timezone"]
    return DEFAULT_TZ


def _notify_app(db, app_account_id, kind, text):
    try:
        db.conn.execute(
            "INSERT INTO app_notifications(app_account_id, kind, text, created_at, seen) "
            "VALUES (?,?,?,?,0)", (app_account_id, kind, text, _now()))
        db.conn.commit()
    except Exception:
        pass
    # Phone push for the same alert (expiry, data, announcements, payment decisions).
    try:
        from stack import app_push
        app_push.notify_app_account(db, int(app_account_id), kind, text)
    except Exception:
        pass


def _notify_who(db, who, kind, text):
    aid = who.get("acct_id")
    if aid:
        _notify_app(db, aid, kind, text)
    tg = who.get("tg_id")
    if tg:
        try:
            bs.notify(db, int(tg), kind, text)
        except Exception:
            pass


# --------------------------------------------------------------------------- signup hook
def after_signup(db, acct):
    """No join approval for app accounts: approve now and grant the one trial."""
    ensure_schema(db)
    now = _now()
    db.conn.execute(
        "UPDATE app_accounts SET approved=1, trial_granted=1, timezone=? WHERE id=?",
        (DEFAULT_TZ, int(acct["id"])))
    db.conn.commit()


# --------------------------------------------------------------------------- account detail
def _days_for_expiry(exp) -> int:
    return _days_until(exp) if exp else 0


def _account_summary(a: dict) -> dict:
    return {
        "id": a["id"], "username": a["username"], "protocol": a["protocol"],
        "label": PROTOCOL_LABEL.get(a["protocol"], a["protocol"].upper()),
        "status": a["status"], "created_at": a.get("created_at"),
        "expires_at": a.get("expires_at"), "days_left": _days_for_expiry(a.get("expires_at")),
        "quota_bytes": int(a.get("quota_bytes") or 0), "used_bytes": int(a.get("used_bytes") or 0),
        "device_limit": int(a.get("device_limit") or 0),
        "rate_limit_kbps": int(a.get("rate_limit_kbps") or 0),
    }


def _online_for(db, protocol, username):
    try:
        from stack import online as online_mod
        snap = online_mod.snapshot(db)
    except Exception:
        return {"online": None, "devices": None}
    if protocol == "ssh":
        names = snap.get("ssh_usernames") or []
        online = username in names
        devices = (snap.get("ssh_devices_by_account") or {}).get(username)
        return {"online": bool(online), "devices": devices}
    raw = snap.get("xray") or {}
    emails = raw.get("emails") if isinstance(raw, dict) else None
    email = f"{username}@{protocol}"
    # online._xray_online returns {emails, available, source}; snapshot stores that.
    found = bool(emails is not None and email in emails)
    return {"online": found if raw.get("available") is not False else None, "devices": None}


def account_detail(db, a: dict, who=None) -> dict:
    """Full account card: receipt, both SSH payloads or the Xray link, usage."""
    from stack import account_ux
    from stack import ssh_accounts as ssh
    from stack import xray_accounts as xray
    from stack import state as state_mod
    out = _account_summary(a)
    try:
        cfg = state_mod.load()
    except Exception:
        cfg = {}
    out["host"] = cfg.get("DOMAIN") or cfg.get("PUBLIC_IP") or ""
    out["server_message"] = str(cfg.get("SERVER_MESSAGE") or "").strip()
    proto = a["protocol"]
    username = a["username"]
    out["online"] = None
    out["live_devices"] = None
    try:
        live = _online_for(db, proto, username)
        out["online"] = live["online"]
        out["live_devices"] = live["devices"]
    except Exception:
        pass
    if proto == "ssh":
        try:
            password = ssh.get_ssh_password(db, username) or ""
        except Exception:
            password = ""
        try:
            info = ssh.account_info(db, username) or {}
        except Exception:
            info = {}
        info = dict(info)
        info.update({"username": username, "linux_username": username,
                     "password": password, "expires_at": a.get("expires_at") or "",
                     "quota_bytes": a.get("quota_bytes") or 0})
        out["password"] = password
        try:
            out["qr_payload"] = account_ux.ssh_receipt_text(info, cfg=cfg, quota_bytes=a.get("quota_bytes") or 0)
        except Exception:
            out["qr_payload"] = ""
        try:
            out["receipt_text"] = out["qr_payload"]
        except Exception:
            out["receipt_text"] = ""
        try:
            payloads = account_ux.ssh_payloads(cfg)
            out["payloads"] = [{"label": label, "value": value} for label, value in payloads]
        except Exception:
            out["payloads"] = []
        host = cfg.get("DOMAIN") or cfg.get("PUBLIC_IP") or ""
        ws_port = cfg.get("SSH_WS_PORT") or "80"
        ssh_port = cfg.get("SSH_PORT") or "22"
        out["links"] = [
            {"label": "SSH-WS", "value": f"{host}:{ws_port}"},
            {"label": "SSH", "value": f"ssh {username}@{host} -p {ssh_port}"},
            {"label": "Host", "value": host},
        ]
    else:
        try:
            info = xray.account_info(db, proto, username) or {}
        except Exception:
            info = {}
        info = dict(info)
        if not info.get("credential"):
            try:
                row = db.conn.execute(
                    "SELECT credential FROM protocol_credentials WHERE account_id=? AND protocol=?",
                    (a["id"], proto)).fetchone()
                info["credential"] = row["credential"] if row else ""
            except Exception:
                info["credential"] = ""
        info.setdefault("expires_at", a.get("expires_at") or "")
        out["credential"] = info.get("credential") or ""
        host = cfg.get("DOMAIN") or ""
        link = ""
        if host:
            try:
                link = xray.share_link(proto, username, out["credential"],
                                       host=host, port=int(cfg.get("TLS_PORT") or 443))
            except Exception:
                link = ""
        out["link"] = link
        out["qr_payload"] = link
        try:
            out["receipt_text"] = account_ux.xray_receipt_plain_text(proto, username, info, link or "—")
        except Exception:
            out["receipt_text"] = link
        out["payloads"] = []
        out["links"] = ([{"label": f"{PROTOCOL_LABEL.get(proto, proto)} link", "value": link}]
                        if link else [])
    out["history"] = []
    try:
        rows = db.conn.execute(
            "SELECT ts, action, status, detail FROM operations "
            "WHERE target=? OR target LIKE ? ORDER BY id DESC LIMIT 15",
            (username, f"%/{username}")).fetchall()
        out["history"] = [dict(r) for r in rows]
    except Exception:
        pass
    out["max_speed_mbps"] = round(out["rate_limit_kbps"] / 1024, 2) if out.get("rate_limit_kbps") else 0
    return out


def _find_account(db, account_id):
    try:
        row = db.conn.execute("SELECT * FROM accounts WHERE id=?", (int(account_id),)).fetchone()
    except Exception:
        return None
    return dict(row) if row else None


# --------------------------------------------------------------------------- app routes (GET)
def handle_get(handler, path: str, db):
    ensure_schema(db)
    who = who_from_handler(db, handler)
    if not who:
        _err(handler, 401, "not_signed_in", "Log in again.")
        return
    if who.get("blocked"):
        _err(handler, 403, "account_blocked", "This account is blocked. Contact @deizzen.")
        return
    try:
        if path == "/api/app/home":
            return _get_home(handler, db, who)
        if path == "/api/app/accounts":
            return _get_accounts(handler, db, who)
        if path.startswith("/api/app/accounts/"):
            parts = path.split("/")
            if parts[-1].isdigit():
                return _get_account(handler, db, who, int(parts[-1]))
            if len(parts) >= 6 and parts[-1] == "monitor":
                return _get_monitor(handler, db, who, int(parts[-2]))
        if path == "/api/app/plans":
            return _get_plans(handler, db, who)
        if path == "/api/app/orders":
            return _get_orders(handler, db, who)
        if path == "/api/app/requests":
            return _get_requests(handler, db, who)
        if path == "/api/app/servers":
            return _get_servers(handler, db, who)
        if path.startswith("/api/app/servers/speedtest/"):
            return _get_speedtest(handler, db, who, path.rsplit("/", 1)[-1])
        if path == "/api/app/profile":
            return _get_profile(handler, db, who)
        if path == "/api/app/notifications":
            return _get_notifications(handler, db, who)
        if path == "/api/app/chat":
            return _get_chat(handler, db, who)
        if path == "/api/app/community/feed":
            return _get_community_feed(handler, db, who)
        m_comm_comments = re.match(r"^/api/app/community/posts/(\d+)/comments$", path)
        if m_comm_comments:
            return _get_community_comments(handler, db, who, int(m_comm_comments.group(1)))
        m_media = re.match(r"^/api/app/media/(\d+)$", path)
        if m_media:
            return _get_media(handler, db, who, int(m_media.group(1)))
        if path == "/api/app/pulse":
            return _get_pulse(handler, db, who)
        if path == "/api/app/people":
            return _get_people(handler, db, who)
        m_user_profile = re.match(r"^/api/app/users/(\d+)/profile$", path)
        if m_user_profile:
            return _get_profile_public(handler, db, who, int(m_user_profile.group(1)))
        if path == "/api/app/conversations":
            return _get_conversations(handler, db, who)
        m_conv_msgs = re.match(r"^/api/app/conversations/(\d+)/messages$", path)
        if m_conv_msgs:
            return _get_dm_messages(handler, db, who, int(m_conv_msgs.group(1)))
        if path == "/api/app/referrals":
            return _get_referrals(handler, db, who)
        if path.startswith("/api/admin/"):
            return _admin_get(handler, db, who, path)
        return _err(handler, 404, "not_found")
    except Exception as exc:  # never leak internals
        try:
            import sys
            print(f"app_features GET {path} error: {exc!r}", file=sys.stderr, flush=True)
        except Exception:
            pass
        _err(handler, 500, "server_error", "Try again in a moment.")


def _get_home(handler, db, who):
    api = _api()
    me = _me_payload(db, who)
    try:
        health = api.health_data()
    except Exception:
        health = None
    try:
        stats = api.stats_data(db, who.get("tg_id") or 0)
    except Exception:
        stats = None
    unread = _unread_count(db, who)
    chat_unread = 0
    try:
        from stack import app_chat
        chat_unread = app_chat.get_unread(db, who.get("acct_id"))
    except Exception:
        pass
    # add DM unread
    try:
        acct_id = who.get("acct_id")
        if acct_id:
            rows = db.conn.execute(
                "SELECT m.conversation_id, m.last_read_id FROM conversation_members m WHERE m.acct_id=?", (int(acct_id),)).fetchall()
            for r in rows:
                cid = int(r["conversation_id"])
                lr = int(r["last_read_id"] or 0)
                c = db.conn.execute(
                    "SELECT COUNT(*) FROM direct_messages WHERE conversation_id=? AND id>? AND sender_acct_id<>? AND deleted_at IS NULL",
                    (cid, lr, int(acct_id))).fetchone()[0]
                chat_unread += int(c or 0)
    except Exception:
        pass
    snap = {}
    try:
        from stack import state as state_mod
        cfg = state_mod.load()
        snap = {"domain": cfg.get("DOMAIN") or "", "server_message": str(cfg.get("SERVER_MESSAGE") or "").strip()}
    except Exception:
        pass
    maintenance = False
    try:
        maintenance = bool(bs.maintenance_on(db))
    except Exception:
        pass
    _respond(handler, 200, {
        "me": me, "health": health, "stats": stats, "unread": unread, "chat_unread": chat_unread,
        "server": snap, "maintenance": maintenance,
        "protocols": [{"key": p, "label": PROTOCOL_LABEL[p]} for p in PROTOCOLS],
        "plans": _plans_public(),
    })


def _get_accounts(handler, db, who):
    q = ""
    try:
        from urllib.parse import urlsplit, parse_qs
        qs = parse_qs(urlsplit(handler.path).query)
        q = (qs.get("q") or [""])[0].strip().lower()
        status = (qs.get("status") or [""])[0].strip().lower()
        proto = (qs.get("protocol") or [""])[0].strip().lower()
    except Exception:
        status = ""
        proto = ""
    rows = _accounts_for(db, who)
    out = []
    for a in rows:
        if q and q not in a["username"].lower() and q not in (a.get("protocol") or ""):
            continue
        if status and status != "all":
            if status == "on" and a["status"] != "active":
                continue
            if status == "off" and a["status"] == "active":
                continue
            if status not in ("on", "off") and a["status"] != status:
                continue
        if proto and proto != "all" and a["protocol"] != proto:
            continue
        out.append(_account_summary(a))
    ps = plan_state(db, who)
    _respond(handler, 200, {"accounts": out, "count": len(out), "plan_state": ps,
                            "is_admin": bool(who.get("admin"))})


def _get_account(handler, db, who, account_id):
    a = _find_account(db, account_id)
    if not a or a.get("status") == "deleted":
        return _err(handler, 404, "account_not_found")
    if not _owns(db, who, account_id):
        return _err(handler, 403, "not_your_account")
    data = account_detail(db, a, who)
    data["admin_view"] = bool(who.get("admin"))
    try:
        data["owner"] = _owner_label(db, a)
    except Exception:
        data["owner"] = ""
    # Pending renewal/topup for this account
    reqs = [dict(r) for r in db.conn.execute(
        "SELECT id, kind, days, gb, status, created_at, decided_at FROM app_requests "
        "WHERE account_id=? ORDER BY id DESC LIMIT 5", (account_id,))]
    data["requests"] = reqs
    _respond(handler, 200, data)


def _get_monitor(handler, db, who, account_id):
    a = _find_account(db, account_id)
    if not a or not _owns(db, who, account_id):
        return _err(handler, 404, "account_not_found")
    live = _online_for(db, a["protocol"], a["username"])
    _respond(handler, 200, {
        "account_id": account_id, "username": a["username"], "protocol": a["protocol"],
        "status": a["status"], "online": live["online"], "devices": live["devices"],
        "device_limit": int(a.get("device_limit") or 0),
        "used_bytes": int(a.get("used_bytes") or 0), "quota_bytes": int(a.get("quota_bytes") or 0),
        "expires_at": a.get("expires_at"), "days_left": _days_for_expiry(a.get("expires_at")),
    })


def _plans_public():
    out = []
    for key in pf.PLAN_ORDER:
        p = pf.plan(key)
        if not p:
            continue
        out.append({
            "key": p["key"], "group": p["group"], "label": p["label"],
            "days": p["days"], "amount": p["amount"],
            "includes": {"ssh": "SSH", "xray": "Trojan, VLESS or VMess", "full": "SSH + Trojan, VLESS or VMess"},
        })
    return out


def _get_plans(handler, db, who):
    ps = plan_state(db, who)
    sub = ps.get("subscription")
    terms = bool(sub.get("terms_accepted")) if sub else False
    _respond(handler, 200, {
        "plans": _plans_public(), "mpesa": M_PESA_NUMBER,
        "pay_instruction": f"Send money by M-Pesa to Pochi la Biashara {M_PESA_NUMBER}. "
                           "Then paste the M-Pesa code or message in the app.",
        "owner": OWNER_HANDLE, "owner_link": OWNER_LINK,
        "plan_state": ps, "terms_accepted": terms,
    })


def _get_orders(handler, db, who):
    rows = db.conn.execute(
        "SELECT * FROM app_orders WHERE app_account_id=? OR (tg_id IS NOT NULL AND tg_id=?) "
        "ORDER BY id DESC LIMIT 20",
        (who.get("acct_id") or -1, who.get("tg_id") or -1)).fetchall()
    _respond(handler, 200, {"orders": [dict(r) for r in rows]})


def _get_requests(handler, db, who):
    rows = db.conn.execute(
        "SELECT * FROM app_requests WHERE app_account_id=? OR (tg_id IS NOT NULL AND tg_id=?) "
        "ORDER BY id DESC LIMIT 20",
        (who.get("acct_id") or -1, who.get("tg_id") or -1)).fetchall()
    _respond(handler, 200, {"requests": [dict(r) for r in rows]})


def _get_servers(handler, db, who):
    api = _api()
    try:
        health = api.health_data()
    except Exception:
        health = None
    try:
        stats = api.stats_data(db, who.get("tg_id") or 0)
    except Exception:
        stats = None
    info = {}
    try:
        from stack import state as state_mod
        cfg = state_mod.load()
        info = {
            "domain": cfg.get("DOMAIN") or "",
            "ssh_ws_port": cfg.get("SSH_WS_PORT") or "80",
            "tls_port": cfg.get("TLS_PORT") or "443",
            "server_message": str(cfg.get("SERVER_MESSAGE") or "").strip(),
        }
    except Exception:
        pass
    protocols = []
    try:
        from stack import sysinfo
        pr = sysinfo.protocols() or {}
        if isinstance(pr, dict):
            for name, val in pr.items():
                protocols.append({"name": str(name), "state": bool(val) if isinstance(val, bool) else val})
        else:
            for name in PROTOCOLS:
                protocols.append({"name": name, "state": True})
    except Exception:
        protocols = [{"name": p, "state": None} for p in PROTOCOLS]
    maintenance = False
    try:
        maintenance = bool(bs.maintenance_on(db))
    except Exception:
        pass
    latest_speed = None
    try:
        from stack import speed_live
        # latest finished run is stored in the speedtest history table
        row = db.conn.execute(
            "SELECT * FROM speedtest_results ORDER BY id DESC LIMIT 1").fetchone()
        if row:
            d = dict(row)
            latest_speed = {"ping_ms": d.get("ping_ms"), "download_mbps": d.get("download_mbps"),
                            "upload_mbps": d.get("upload_mbps"),
                            "server_name": d.get("server_name"),
                            "result_url": d.get("result_url"),
                            "measured_at": d.get("ts")}
    except Exception:
        latest_speed = None
    _respond(handler, 200, {
        "health": health, "stats": stats, "server": info,
        "protocols": protocols, "maintenance": maintenance,
        "latest_speed": latest_speed, "is_admin": bool(who.get("admin")),
        "speed_running": _speed_running(),
    })


def _speed_running() -> bool:
    try:
        from stack import speed_live
        return bool(speed_live.speedtest_running())
    except Exception:
        return False


def _get_speedtest(handler, db, who, run_id):
    try:
        from stack import speed_live
        state = speed_live.load_run(run_id)
        if not state:
            return _err(handler, 404, "speedtest_not_found")
        _respond(handler, 200, {"run": speed_live.public_state(state)})
    except Exception:
        _err(handler, 500, "server_error", "Could not read the speed test.")


def _get_timezone_ok(tz_name):
    try:
        from stack.telegram_bot import valid_timezone
        return bool(valid_timezone(tz_name))
    except Exception:
        from zoneinfo import ZoneInfo
        try:
            ZoneInfo(tz_name)
            return True
        except Exception:
            return False


def _get_alerts(db, who):
    prefs = {"expiry": True, "data": True, "ann": True}
    key = f"alerts:{who.get('tg_id')}" if who.get("tg_id") else f"alerts:app:{who.get('acct_id')}"
    try:
        raw = bs.get_setting(db, key, "")
        if raw:
            data = json.loads(raw)
            for k in prefs:
                if k in data:
                    prefs[k] = bool(data[k])
    except Exception:
        pass
    return prefs


def _get_chat(handler, db, who):
    from urllib.parse import urlsplit, parse_qs
    from stack import app_chat
    qs = parse_qs(urlsplit(handler.path).query)
    after_raw = (qs.get("after") or [""])[0].strip()
    after = int(after_raw) if after_raw.isdigit() else None
    messages, latest = app_chat.list_messages(db, who, after)
    _respond(handler, 200, {
        "room": app_chat.ROOM, "room_name": app_chat.ROOM_NAME,
        "messages": messages, "latest_id": latest,
        "unread": app_chat.get_unread(db, who.get("acct_id")),
        "can_moderate": bool(who.get("admin")),
        "me": {"id": who.get("acct_id"), "name": app_chat._sender_name(db, who)},
    })


def _post_chat(handler, db, who, body):
    from stack import app_chat
    message, err = app_chat.send_message(db, who, body.get("text"))
    if err == "too_fast":
        return _err(handler, 429, "too_fast", "Slow down. You are sending messages too fast.")
    if err == "message_too_long":
        return _err(handler, 400, "message_too_long", "Message is too long. Keep it under 1000 characters.")
    if err:
        return _err(handler, 400, err, "Type a message first." if err == "empty_message" else "Create an app account to chat.")
    _respond(handler, 200, {"ok": True, "message": message})


def _post_chat_read(handler, db, who, body):
    from stack import app_chat
    last_id = _int_field(body, "last_id", 0) or 0
    if not last_id:
        _, last_id = app_chat.list_messages(db, who, limit=1)
    unread = app_chat.mark_read(db, who, last_id)
    _respond(handler, 200, {"ok": True, "unread": unread})


def _post_chat_delete(handler, db, who, msg_id):
    from stack import app_chat
    ok, err = app_chat.delete_message(db, who, msg_id)
    if err == "message_not_found":
        return _err(handler, 404, "message_not_found", "That message is gone.")
    if err == "not_your_message":
        return _err(handler, 403, "not_your_message", "Only the sender or the admin can remove this message.")
    if who.get("admin"):
        try:
            bs.log_activity(db, f"tg:{who.get('tg_id')}", "admin.chat_delete", f"msg:{msg_id}")
        except Exception:
            pass
    _respond(handler, 200, {"ok": True})


def _get_profile(handler, db, who):
    me = _me_payload(db, who)
    ps = plan_state(db, who)
    alerts = _get_alerts(db, who)
    notes = _list_notifications(db, who)
    tz_name = _get_timezone(db, who)
    _respond(handler, 200, {
        "me": me, "plan_state": ps, "alerts": alerts, "timezone": tz_name,
        "timezone_default": DEFAULT_TZ, "notifications": notes[:20],
        "unread": sum(1 for n in notes if not n["seen"]),
        "mpesa": M_PESA_NUMBER, "owner": OWNER_HANDLE, "owner_link": OWNER_LINK,
        "whatsapp": WHATSAPP_LINK, "referral_code": _referral_code(db, who),
        "push": _push_status(db, who),
    })


def _get_notifications(handler, db, who):
    notes = _list_notifications(db, who)
    _respond(handler, 200, {"notifications": notes[:50], "unread": sum(1 for n in notes if not n["seen"])})


def _list_notifications(db, who):
    out = []
    tg = who.get("tg_id")
    aid = who.get("acct_id")
    try:
        if tg:
            for r in db.conn.execute(
                    "SELECT id, kind, text, created_at, seen FROM bot_notifications "
                    "WHERE tg_id=? ORDER BY id DESC LIMIT 50", (int(tg),)):
                d = dict(r)
                d["source"] = "bot"
                out.append(d)
        if aid:
            for r in db.conn.execute(
                    "SELECT id, kind, text, created_at, seen FROM app_notifications "
                    "WHERE app_account_id=? ORDER BY id DESC LIMIT 50", (int(aid),)):
                d = dict(r)
                d["source"] = "app"
                out.append(d)
    except Exception:
        pass
    out.sort(key=lambda n: str(n.get("created_at") or ""), reverse=True)
    return out


def _unread_count(db, who):
    notes = _list_notifications(db, who)
    return sum(1 for n in notes if not int(n.get("seen") or 0))


def _referral_code(db, who):
    tg = who.get("tg_id")
    if not tg:
        return ""
    try:
        from stack import referrals as rf
        uname = (bs.get_setting(db, "bot_username", "") or "").strip().lstrip("@")
        return rf.link_for(tg, uname)
    except Exception:
        return ""


def _get_referrals(handler, db, who):
    from stack import referrals as rf
    tg = who.get("tg_id")
    if not tg:
        _respond(handler, 200, {"available": False, "link": "", "reward_days": 0,
                                "invited": 0, "earned": 0, "enabled": False,
                                "text": "Referrals need a Telegram account. Connect your Telegram bot account in Profile."})
        return
    try:
        rf.ensure_tables(db)
        link = _referral_code(db, who)
        invited = db.conn.execute(
            "SELECT COUNT(*) FROM bot_referrals WHERE referrer_tg=?", (int(tg),)).fetchone()[0]
        earned = db.conn.execute(
            "SELECT COALESCE(SUM(days),0) FROM bot_referrals WHERE referrer_tg=?", (int(tg),)).fetchone()[0]
        _respond(handler, 200, {
            "available": True, "enabled": bool(rf.is_on(db)), "link": link,
            "reward_days": int(rf.reward_days(db)), "invited": int(invited),
            "earned": int(earned), "text": "Invite a friend. You earn free days when they join and pay.",
        })
    except Exception:
        _err(handler, 500, "server_error", "Could not load referrals.")


# --------------------------------------------------------------------------- app routes (POST)
def handle_post(handler, path: str, db):
    ensure_schema(db)
    who = who_from_handler(db, handler)
    if not who:
        _err(handler, 401, "not_signed_in", "Log in again.")
        return
    if who.get("blocked"):
        _err(handler, 403, "account_blocked", "This account is blocked. Contact @deizzen.")
        return
    if path == "/api/app/media":
        return _post_media(handler, db, who)  # raw body, not JSON
    body = _body(handler)
    try:
        if path == "/api/app/create":
            return _post_create(handler, db, who, body)
        if path == "/api/app/orders":
            return _post_order(handler, db, who, body)
        if path == "/api/app/orders/cancel":
            return _post_order_cancel(handler, db, who, body)
        if path.startswith("/api/app/orders/") and path.endswith("/message"):
            oid = path.split("/")[-2]
            return _post_order_message(handler, db, who, oid, body)
        if path == "/api/app/accounts/renew":
            return _post_request(handler, db, who, body, "renew")
        if path == "/api/app/accounts/topup":
            return _post_request(handler, db, who, body, "topup")
        m = re.match(r"^/api/app/accounts/(\d+)/action$", path)
        if m:
            return _post_account_action(handler, db, who, int(m.group(1)), body)
        if path == "/api/app/servers/speedtest":
            return _post_speedtest(handler, db, who, body)
        if path == "/api/app/profile/timezone":
            return _post_timezone(handler, db, who, body)
        if path == "/api/app/profile/community":
            return _post_profile_community(handler, db, who, body)
        if path == "/api/app/profile/alerts":
            return _post_alerts(handler, db, who, body)
        if path == "/api/app/push/register":
            return _post_push_register(handler, db, who, body)
        if path == "/api/app/push/unregister":
            return _post_push_unregister(handler, db, who, body)
        if path == "/api/app/profile/notifications/seen":
            return _post_notifications_seen(handler, db, who, body)
        if path == "/api/app/chat":
            return _post_chat(handler, db, who, body)
        if path == "/api/app/community/posts":
            return _post_community_post(handler, db, who, body)
        m_comm_like = re.match(r"^/api/app/community/posts/(\d+)/like$", path)
        if m_comm_like:
            return _post_community_like(handler, db, who, int(m_comm_like.group(1)))
        m_comm_comment = re.match(r"^/api/app/community/posts/(\d+)/comments$", path)
        if m_comm_comment:
            return _post_community_comment(handler, db, who, int(m_comm_comment.group(1)), body)
        m_comm_delete = re.match(r"^/api/app/community/posts/(\d+)/delete$", path)
        if m_comm_delete:
            return _post_community_delete(handler, db, who, int(m_comm_delete.group(1)))
        m_comm_report = re.match(r"^/api/app/community/posts/(\d+)/report$", path)
        if m_comm_report:
            return _post_community_report(handler, db, who, int(m_comm_report.group(1)), body)
        if path == "/api/app/conversations":
            return _post_conversation(handler, db, who, body)
        m_conv_send = re.match(r"^/api/app/conversations/(\d+)/messages$", path)
        if m_conv_send:
            return _post_dm_message(handler, db, who, int(m_conv_send.group(1)), body)
        m_conv_read = re.match(r"^/api/app/conversations/(\d+)/read$", path)
        if m_conv_read:
            return _post_dm_read(handler, db, who, int(m_conv_read.group(1)), body)
        m_conv_prefs = re.match(r"^/api/app/conversations/(\d+)/prefs$", path)
        if m_conv_prefs:
            return _post_conv_prefs(handler, db, who, int(m_conv_prefs.group(1)), body)
        m_dm_delete = re.match(r"^/api/app/dm/(\d+)/delete$", path)
        if m_dm_delete:
            return _post_dm_delete(handler, db, who, int(m_dm_delete.group(1)))
        if path == "/api/app/chat/read":
            return _post_chat_read(handler, db, who, body)
        m_chat = re.match(r"^/api/app/chat/(\d+)/delete$", path)
        if m_chat:
            return _post_chat_delete(handler, db, who, int(m_chat.group(1)))
        if path == "/api/app/profile/terms":
            return _post_terms(handler, db, who, body)
        if path.startswith("/api/admin/"):
            return _admin_post(handler, db, who, path, body)
        return _err(handler, 404, "not_found")
    except Exception as exc:
        try:
            import sys
            print(f"app_features POST {path} error: {exc!r}", file=sys.stderr, flush=True)
        except Exception:
            pass
        _err(handler, 500, "server_error", "Try again in a moment.")


def _rand_username(prefix="dz"):
    alphabet = string.ascii_lowercase + string.digits
    for _ in range(20):
        name = prefix + "".join(secrets.choice(alphabet) for _ in range(6))
        if not name[0].isdigit():
            return name
    return prefix + secrets.token_hex(4)


def _rand_password(n=10):
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


def _int_field(body, key, default=None):
    val = body.get(key)
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _float_field(body, key, default=None):
    val = body.get(key)
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _post_create(handler, db, who, body):
    """Create SSH, Trojan, VLESS or VMess with server-enforced plan/trial limits."""
    from stack import telegram_bot as bot
    from stack import account_limits as al
    protocol = str(body.get("protocol") or "").strip().lower()
    if protocol not in PROTOCOLS:
        return _err(handler, 400, "invalid_protocol", "Pick SSH, Trojan, VLESS or VMess.")
    ps = plan_state(db, who)
    mode = ps["mode"]
    if mode == "none":
        return _err(handler, 403, "no_active_plan", "Your trial has ended. Choose a plan to create an account.")
    limits = ps["limits"]
    if protocol not in ps.get("allowed_protocols", PROTOCOLS):
        return _err(handler, 403, "protocol_not_in_plan", "Your plan does not include this protocol.")
    xray = protocol != "ssh"
    kind = "xray" if xray else "ssh"
    trial = ps.get("trial") or {}
    if mode == "trial":
        if trial.get("ended"):
            return _err(handler, 403, "trial_limit", "You have used your trial accounts.")
        if xray and trial.get("xray_used"):
            return _err(handler, 403, "trial_limit", "Your trial already has an Xray account (Trojan, VLESS or VMess).")
        if not xray and trial.get("ssh_used"):
            return _err(handler, 403, "trial_limit", "Your trial already has an SSH account.")
    elif mode in ("paid", "admin"):
        if int(ps["owned"]) >= int(limits.get("max_accounts") or 2):
            return _err(handler, 403, "limit_reached", "You reached the account limit for your plan.")
    # Days: trial is limited by the trial end; paid by days left; never more than plan max.
    days_left = int(ps.get("days_left") or 0)
    plan_max_days = int(limits.get("max_days") or 30)
    max_days = max(1, min(plan_max_days, days_left if days_left else plan_max_days))
    req_days = _int_field(body, "days")
    if req_days is None:
        req_days = max_days
    if req_days < 1:
        return _err(handler, 400, "invalid_days", "Days must be 1 or more.")
    days = min(req_days, max_days)
    # Data / devices / speed capped by the plan.
    req_gb = _float_field(body, "data_gb")
    cap_gb = float(limits.get("quota_gb") or 0)
    if cap_gb > 0:
        data_gb = cap_gb if req_gb is None else min(max(req_gb, 0), cap_gb)
    else:
        data_gb = req_gb or 0
    req_dev = _int_field(body, "device_limit")
    cap_dev = int(limits.get("max_devices") or 0)
    if cap_dev > 0:
        device_limit = cap_dev if req_dev is None else min(max(req_dev, 0), cap_dev)
    else:
        device_limit = req_dev or 0
    req_speed = _float_field(body, "speed_mbps")
    cap_speed = float(limits.get("speed_mbps") or 0)
    if cap_speed > 0:
        speed = cap_speed if req_speed is None else min(max(req_speed, 0), cap_speed)
    else:
        speed = req_speed or 0
    if not xray:
        req_speed = _float_field(body, "speed_mbps")
        speed = _float_field(body, "speed_mbps", 0) or 0
        if cap_speed > 0:
            speed = min(speed, cap_speed)
    else:
        speed = 0
    username = str(body.get("username") or "").strip()
    if not username:
        username = _rand_username()
        for _ in range(20):
            exists = db.conn.execute(
                "SELECT 1 FROM accounts WHERE username=? AND status!='deleted'", (username,)).fetchone()
            if not exists:
                break
            username = _rand_username()
    clean, problem = bot.validate_field(protocol, "username", username)
    if problem:
        return _err(handler, 400, "invalid_username", problem)
    username = clean
    try:
        exists = db.conn.execute(
            "SELECT 1 FROM accounts WHERE username=? AND status!='deleted'", (username,)).fetchone()
    except Exception:
        exists = None
    if exists:
        return _err(handler, 409, "username_taken", "That username is already used. Choose another one.")
    password = str(body.get("password") or "").strip()
    if protocol == "ssh":
        if not password or password.lower() == "auto":
            password = _rand_password(10)
        else:
            clean_pw, problem = bot.validate_field("ssh", "password", password)
            if problem:
                return _err(handler, 400, "invalid_password", problem)
            password = clean_pw or password
    else:
        password = None
    # Start the trial clock when the first trial account is created.
    tg = who.get("tg_id")
    aid = who.get("acct_id")
    now = _now()
    trial_ends = None
    if mode == "trial":
        if ps.get("expires_at"):
            trial_ends = ps["expires_at"]
        else:
            trial_ends = (_now_dt() + timedelta(days=TRIAL_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
            if tg:
                try:
                    bs.start_trial_clock(db, tg, now, trial_ends)
                except Exception:
                    pass
            if aid:
                db.conn.execute(
                    "UPDATE app_accounts SET trial_started_at=?, trial_ends_at=?, updated_at=? WHERE id=?",
                    (now, trial_ends, now, int(aid)))
                db.conn.commit()
    fields = {
        "username": username, "days": days, "password": password,
        "quota_gb": data_gb, "device_limit": device_limit, "speed_mbps": speed,
        "notes": "app",
    }
    try:
        receipt, account_id = bot.create_account(
            protocol, fields, db=db, tg_id=int(tg) if (tg and mode != "admin") else None)
    except (ValueError, RuntimeError) as exc:
        return _err(handler, 400, "create_failed", str(exc)[:300])
    if account_id is None:
        row = db.conn.execute(
            "SELECT id FROM accounts WHERE username=? AND protocol=? AND status!='deleted'",
            (username, protocol)).fetchone()
        account_id = int(row[0]) if row else None
    if account_id is None:
        return _err(handler, 500, "create_failed", "Account was not recorded. Try again.")
    if aid:
        try:
            db.conn.execute(
                "INSERT OR REPLACE INTO app_account_owner(account_id, app_account_id, created_at) "
                "VALUES (?,?,?)", (int(account_id), int(aid), now))
            db.conn.commit()
        except Exception:
            pass
    if mode == "trial":
        if tg and mode != "admin":
            try:
                bs.trial_use_slot(db, tg, kind, int(account_id))
            except Exception:
                pass
        if aid:
            try:
                col = "trial_ssh_used" if kind == "ssh" else "trial_xray_used"
                db.conn.execute(
                    f"UPDATE app_accounts SET {col}=1, updated_at=? WHERE id=?", (now, int(aid)))
                db.conn.execute(
                    "INSERT OR REPLACE INTO app_trial_accounts(account_id, app_account_id, kind, created_at) "
                    "VALUES (?,?,?,?)", (int(account_id), int(aid), kind, now))
                db.conn.commit()
            except Exception:
                pass
    else:
        if tg and mode == "paid" and ps.get("subscription"):
            try:
                pf.link_account(db, int(account_id), int(ps["subscription"]["id"]), int(tg), protocol)
            except Exception:
                pass
    a = _find_account(db, int(account_id))
    detail = account_detail(db, a, who) if a else {"id": account_id, "username": username,
                                                    "protocol": protocol}
    _notify_who(db, who, f"{protocol}_created", f"Your {PROTOCOL_LABEL.get(protocol, protocol)} account '{username}' is ready.")
    _respond(handler, 200, {"account": detail, "receipt": receipt,
                            "plan_state": plan_state(db, who)})


def _post_account_action(handler, db, who, account_id, body):
    from stack import account_limits as al
    from stack import ssh_accounts as ssh
    from stack import xray_accounts as xray
    a = _find_account(db, account_id)
    if not a or a.get("status") == "deleted":
        return _err(handler, 404, "account_not_found")
    if not _owns(db, who, account_id):
        return _err(handler, 403, "not_your_account")
    action = str(body.get("action") or "").strip().lower()
    proto = a["protocol"]
    username = a["username"]
    xray_proto = proto != "ssh"
    result = None
    try:
        if action in ("on", "off"):
            want_on = action == "on"
            if not want_on and not (who.get("admin") or True):
                return _err(handler, 403, "forbidden")
            if proto == "ssh":
                result = al.turn_on_ssh(db, username) if want_on else al.turn_off_ssh(db, username)
                if not want_on:
                    result["on"] = False
            else:
                result = al.set_xray_account_enabled(db, proto, username, want_on)
        elif action == "disconnect":
            if proto == "ssh":
                result = al.disconnect_ssh_sessions(db, username)
            else:
                result = {"username": username, "disconnected": 0,
                          "detail": "Xray has no sessions to end. Turn the account off to cut access."}
        elif action == "ssh_password":
            if proto != "ssh":
                return _err(handler, 400, "not_ssh", "Only SSH accounts have a password.")
            pw = str(body.get("password") or "").strip()
            if not pw or pw.lower() == "auto":
                pw = _rand_password(10)
            else:
                clean_pw, problem = _api().password_problem(pw) if False else (None, None)
                if len(pw) < 3 or len(pw) > 12 or any(c in pw for c in "\r\n:"):
                    return _err(handler, 400, "invalid_password", "Password must be 3 to 12 characters, with no colon or newline.")
            result = al.change_ssh_password(db, username, pw)
            try:
                ssh._store_ssh_password(db, username, pw)
            except Exception:
                pass
            result["password"] = pw
        elif action == "reset_id":
            if proto == "ssh":
                pw = _rand_password(10)
                result = al.change_ssh_password(db, username, pw)
                try:
                    ssh._store_ssh_password(db, username, pw)
                except Exception:
                    pass
                result["password"] = pw
            else:
                from stack.telegram_bot import _reset_xray_credential
                new_info = _reset_xray_credential(db, proto, username)
                result = {"username": username, "protocol": proto, "reset": True}
                if isinstance(new_info, dict):
                    result["credential"] = new_info.get("credential")
        elif action == "devices":
            if proto != "ssh":
                return _err(handler, 400, "not_ssh", "Device limits apply to SSH accounts.")
            limit = _int_field(body, "limit")
            if limit is None or limit < 0:
                return _err(handler, 400, "invalid_limit", "Pick 1, 2, or 0 for unlimited.")
            result = al.edit_limits(db, proto, username, device_limit=limit)
        elif action == "speed":
            if proto != "ssh":
                return _err(handler, 400, "not_ssh", "Speed limits apply to SSH accounts.")
            mbps = _float_field(body, "speed_mbps")
            if mbps is None or mbps < 0:
                return _err(handler, 400, "invalid_speed", "Speed must be 0 (unlimited) or more.")
            result = al.edit_limits(db, proto, username, speed_mbps=mbps)
        elif action in ("add_days", "reduce_days"):
            days = _int_field(body, "days") or 0
            if days < 1 or days > 365:
                return _err(handler, 400, "invalid_days", "Days must be 1 to 365.")
            delta = days if action == "add_days" else -days
            result = al.adjust_expiry(db, proto, username, delta)
        elif action == "topup":
            if not who.get("admin"):
                return _err(handler, 403, "forbidden", "Only the admin can apply a top-up directly.")
            gb = _float_field(body, "gb")
            if gb is None or gb <= 0 or gb > 5000:
                return _err(handler, 400, "invalid_gb", "Enter data in GB.")
            result = al.edit_limits(db, proto, username, add_quota_gb=gb)
            try:
                fresh_status = (_find_account(db, account_id) or {}).get("status")
                if fresh_status == "suspended":
                    if proto == "ssh":
                        al.turn_on_ssh(db, username)
                    else:
                        al.set_xray_account_enabled(db, proto, username, True)
            except Exception:
                pass
        elif action == "delete":
            if body.get("confirm") is not True:
                return _err(handler, 400, "confirm_required", "Confirm before deleting an account.")
            if proto == "ssh":
                result = ssh.delete_ssh_account(db, username)
            else:
                result = xray.delete_xray_account(db, proto, username)
            result["deleted"] = True
        else:
            return _err(handler, 400, "invalid_action", "Unknown action.")
    except (ValueError, RuntimeError) as exc:
        return _err(handler, 400, "action_failed", str(exc)[:300])
    except Exception as exc:
        return _err(handler, 500, "action_failed", f"Could not complete: {str(exc)[:200]}")
    fresh = _find_account(db, account_id)
    _respond(handler, 200, {"result": result, "account": _account_summary(fresh) if fresh else None})


def _post_request(handler, db, who, body, kind):
    """Renew (days) or top up (GB) an account: pay by M-Pesa, send the message, admin confirms."""
    account_id = _int_field(body, "account_id")
    a = _find_account(db, account_id) if account_id else None
    if not a or a.get("status") == "deleted":
        return _err(handler, 404, "account_not_found")
    if not _owns(db, who, account_id):
        return _err(handler, 403, "not_your_account")
    message = str(body.get("message") or "").strip()
    if not message:
        return _err(handler, 400, "empty_message", "Paste the M-Pesa code or message first.")
    code_norm = pf.extract_code(message)
    if not code_norm:
        return _err(handler, 400, "empty_message", "Paste the M-Pesa code or message first.")
    for table in ("app_requests", "app_orders"):
        try:
            hit = db.conn.execute(
                f"SELECT 1 FROM {table} WHERE code_norm=? AND status IN ('pending','granted')",
                (code_norm,)).fetchone()
            if hit:
                return _err(handler, 409, "code_used", "That M-Pesa code was already sent.")
        except Exception:
            pass
    try:
        if db.conn.execute(
                "SELECT 1 FROM bot_paid_orders WHERE code_norm=? AND status IN ('pending','granted')",
                (code_norm,)).fetchone():
            return _err(handler, 409, "code_used", "That M-Pesa code was already sent.")
    except Exception:
        pass
    days = _int_field(body, "days", 0) or 0
    gb = _float_field(body, "gb", 0) or 0
    if kind == "renew":
        if days < 1 or days > 365:
            return _err(handler, 400, "invalid_days", "Days must be 1 to 365.")
    else:
        if gb <= 0 or gb > 5000:
            return _err(handler, 400, "invalid_gb", "Enter data in GB.")
    if who.get("admin") and body.get("apply_now") is True:
        # Admin can apply directly.
        if kind == "renew":
            from stack import account_limits as al
            al.adjust_expiry(db, a["protocol"], a["username"], days)
        else:
            from stack import account_limits as al
            al.edit_limits(db, a["protocol"], a["username"], add_quota_gb=gb)
        _respond(handler, 200, {"applied": True, "account": _account_summary(_find_account(db, account_id))})
        return
    now = _now()
    cur = db.conn.execute(
        "INSERT INTO app_requests(app_account_id, tg_id, account_id, kind, days, gb, message, code_norm, status, created_at) "
        "VALUES (?,?,?,?,?,?,?,?, 'pending', ?)",
        (who.get("acct_id"), who.get("tg_id"), int(account_id), kind, int(days), float(gb),
         message, code_norm, now))
    db.conn.commit()
    rid = cur.lastrowid
    _notify_who(db, who, f"{kind}_requested",
                f"Your {kind} request for '{a['username']}' was sent. DEIZZEN will confirm it.")
    _respond(handler, 200, {"request": {
        "id": rid, "kind": kind, "days": days, "gb": gb, "status": "pending",
        "account_id": account_id, "created_at": now},
        "message": "Request sent. DEIZZEN will confirm the payment and apply it."})


def _post_order(handler, db, who, body):
    plan_key = str(body.get("plan_key") or body.get("plan") or "").strip()
    p = pf.plan(plan_key)
    if not p:
        return _err(handler, 400, "invalid_plan", "Choose a plan.")
    access = str(body.get("access") or "").strip().lower()
    proto = str(body.get("xray_proto") or "").strip().lower()
    if p["group"] == "starter":
        if access not in ("ssh", "xray"):
            return _err(handler, 400, "invalid_access", "Choose SSH or Xray.")
        if access == "ssh":
            proto = ""
        elif proto not in XRAY_PROTOCOLS:
            return _err(handler, 400, "invalid_proto", "Choose Trojan, VLESS or VMess.")
    else:
        access = "full"
        if proto not in XRAY_PROTOCOLS:
            return _err(handler, 400, "invalid_proto", "Choose Trojan, VLESS or VMess.")
    aid = who.get("acct_id")
    tg = who.get("tg_id")
    existing = db.conn.execute(
        "SELECT * FROM app_orders WHERE status IN ('awaiting_payment','pending') "
        "AND (app_account_id=? OR (tg_id IS NOT NULL AND tg_id=?)) ORDER BY id DESC LIMIT 1",
        (aid or -1, tg or -1)).fetchone()
    if existing:
        return _respond(handler, 200, {"order": dict(existing), "existing": True})
    now = _now()
    cur = db.conn.execute(
        "INSERT INTO app_orders(app_account_id, tg_id, plan_key, plan_label, days, amount, access, xray_proto, status, created_at) "
        "VALUES (?,?,?,?,?,?,?,?, 'awaiting_payment', ?)",
        (aid, tg, p["key"], p["label"], int(p["days"]), int(p["amount"]),
         access, proto, now))
    db.conn.commit()
    row = db.conn.execute("SELECT * FROM app_orders WHERE id=?", (cur.lastrowid,)).fetchone()
    _respond(handler, 200, {
        "order": dict(row), "mpesa": M_PESA_NUMBER,
        "pay_instruction": f"Send Ksh {p['amount']} by M-Pesa to Pochi la Biashara {M_PESA_NUMBER}. "
                           "Then paste the M-Pesa code or message here.",
    })


def _post_order_message(handler, db, who, order_id, body):
    try:
        oid = int(order_id)
    except ValueError:
        return _err(handler, 400, "invalid_order")
    row = db.conn.execute("SELECT * FROM app_orders WHERE id=?", (oid,)).fetchone()
    if not row:
        return _err(handler, 404, "order_not_found")
    order = dict(row)
    own = (order.get("app_account_id") == who.get("acct_id") and who.get("acct_id")) or \
          (order.get("tg_id") and who.get("tg_id") and int(order["tg_id"]) == int(who["tg_id"]))
    if not own and not who.get("admin"):
        return _err(handler, 403, "not_your_order")
    if order["status"] not in ("awaiting_payment", "pending"):
        return _err(handler, 409, "order_closed", "This order is already closed.")
    message = str(body.get("message") or "").strip()
    if not message:
        return _err(handler, 400, "empty_message", "Paste the M-Pesa code or message first.")
    code_norm = pf.extract_code(message)
    if not code_norm:
        return _err(handler, 400, "empty_message", "Paste the M-Pesa code or message first.")
    for table in ("app_orders", "app_requests"):
        try:
            hit = db.conn.execute(
                f"SELECT 1 FROM {table} WHERE code_norm=? AND status IN ('pending','granted') AND id!=?",
                (code_norm, oid)).fetchone()
            if hit:
                return _err(handler, 409, "code_used", "That M-Pesa code was already sent.")
        except Exception:
            pass
    try:
        if db.conn.execute(
                "SELECT 1 FROM bot_paid_orders WHERE code_norm=? AND status IN ('pending','granted')",
                (code_norm,)).fetchone():
            return _err(handler, 409, "code_used", "That M-Pesa code was already sent.")
    except Exception:
        pass
    db.conn.execute(
        "UPDATE app_orders SET message=?, code_norm=?, status='pending' WHERE id=?",
        (message, code_norm, oid))
    db.conn.commit()
    fresh = dict(db.conn.execute("SELECT * FROM app_orders WHERE id=?", (oid,)).fetchone())
    _respond(handler, 200, {
        "order": fresh,
        "message": "Payment details received. DEIZZEN will confirm and apply your plan.",
    })


def _post_order_cancel(handler, db, who, body):
    oid = _int_field(body, "order_id")
    if not oid:
        return _err(handler, 400, "invalid_order")
    row = db.conn.execute("SELECT * FROM app_orders WHERE id=?", (oid,)).fetchone()
    if not row:
        return _err(handler, 404, "order_not_found")
    order = dict(row)
    own = (order.get("app_account_id") == who.get("acct_id") and who.get("acct_id")) or \
          (order.get("tg_id") and who.get("tg_id") and int(order["tg_id"]) == int(who["tg_id"]))
    if not own and not who.get("admin"):
        return _err(handler, 403, "not_your_order")
    if order["status"] not in ("awaiting_payment", "pending"):
        return _err(handler, 409, "order_closed", "This order is already closed.")
    db.conn.execute("UPDATE app_orders SET status='cancelled', decided_at=? WHERE id=?", (_now(), oid))
    db.conn.commit()
    fresh = dict(db.conn.execute("SELECT * FROM app_orders WHERE id=?", (oid,)).fetchone())
    _respond(handler, 200, {"order": fresh})


def _post_speedtest(handler, db, who, body):
    """Start a live speed test. The share link is returned and stays valid 24 hours."""
    try:
        from stack import speed_live
        handle = speed_live.begin_run()
    except Exception as exc:
        name = type(exc).__name__
        if name == "SpeedTestBusy":
            return _err(handler, 409, "speedtest_busy", str(exc))
        return _err(handler, 400, "speedtest_failed", str(exc)[:250])
    url = handle.get("url") or ""

    def _worker():
        try:
            speed_live.execute_run(handle)
        except Exception:
            pass

    threading.Thread(target=_worker, name="app-speedtest", daemon=True).start()
    _respond(handler, 200, {"run_id": handle["run_id"], "url": url,
                            "state": handle.get("state")})


def _post_timezone(handler, db, who, body):
    tz_name = str(body.get("timezone") or "").strip()
    if not tz_name or not _get_timezone_ok(tz_name):
        return _err(handler, 400, "invalid_timezone", "Unknown time zone. Use a name like Africa/Nairobi.")
    try:
        from stack.telegram_bot import normalize_timezone
        tz_name = normalize_timezone(tz_name) or tz_name
    except Exception:
        pass
    tg = who.get("tg_id")
    if tg:
        try:
            bs.set_user_timezone(db, tg, tz_name)
        except Exception:
            pass
    aid = who.get("acct_id")
    if aid:
        db.conn.execute("UPDATE app_accounts SET timezone=?, updated_at=? WHERE id=?",
                        (tz_name, _now(), int(aid)))
        db.conn.commit()
    _respond(handler, 200, {"timezone": tz_name})


def _push_status(db, who):
    """Phone push state for the profile screen: devices linked to this app account."""
    out = {"devices": 0, "available": True}
    acct_id = who.get("acct_id")
    if not acct_id:
        out["available"] = False
        out["hint"] = "Create an app account to use phone alerts."
        return out
    try:
        from stack import app_push
        out["devices"] = app_push.count_tokens(db, int(acct_id))
    except Exception:
        out["devices"] = 0
    return out


def _post_push_register(handler, db, who, body):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Create an app account to use phone alerts.")
    token = str(body.get("token") or "").strip()
    platform = str(body.get("platform") or "android").strip().lower()
    device_id = str(body.get("device_id") or "").strip()
    try:
        from stack import app_push
        devices = app_push.register_token(db, int(acct_id), token, platform, device_id)
    except ValueError:
        return _err(handler, 400, "invalid_push_token", "The push token is not valid.")
    except Exception:
        return _err(handler, 500, "push_register_failed", "Could not save the push token.")
    bs.log_activity(db, f"app:{acct_id}", "app.push_register", platform[:20],
                    f"devices={devices}")
    return _respond(handler, 200, {"ok": True, "devices": devices})


def _post_push_unregister(handler, db, who, body):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _respond(handler, 200, {"ok": True, "devices": 0})
    try:
        from stack import app_push
        devices = app_push.unregister_token(
            db, int(acct_id), str(body.get("token") or ""), str(body.get("device_id") or ""))
    except Exception:
        return _err(handler, 500, "push_unregister_failed", "Could not remove the push token.")
    return _respond(handler, 200, {"ok": True, "devices": devices})


def _post_alerts(handler, db, who, body):
    key = str(body.get("key") or "").strip()
    if key not in ("expiry", "data", "ann"):
        return _err(handler, 400, "invalid_alert", "Unknown alert switch.")
    prefs = _get_alerts(db, who)
    prefs[key] = bool(body.get("value"))
    skey = f"alerts:{who.get('tg_id')}" if who.get("tg_id") else f"alerts:app:{who.get('acct_id')}"
    try:
        bs.set_setting(db, skey, json.dumps(prefs))
    except Exception:
        pass
    _respond(handler, 200, {"alerts": prefs})


def _post_notifications_seen(handler, db, who, body):
    tg = who.get("tg_id")
    aid = who.get("acct_id")
    try:
        if tg:
            bs.mark_notifications_seen(db, int(tg))
        if aid:
            db.conn.execute("UPDATE app_notifications SET seen=1 WHERE app_account_id=?", (int(aid),))
            db.conn.commit()
    except Exception:
        pass
    _respond(handler, 200, {"unread": 0})


def _post_terms(handler, db, who, body):
    if body.get("agree") is not True:
        return _err(handler, 400, "terms_not_accepted", "Tick I Agree to continue.")
    tg = who.get("tg_id")
    if tg:
        try:
            sub = pf.get_subscription(db, tg)
            if sub and not pf.subscription_is_current(sub):
                pass
            elif sub:
                pf.set_terms_accepted(db, int(sub["id"]), True)
        except Exception:
            pass
    try:
        bs.set_setting(db, f"terms:{who.get('acct_id') or who.get('tg_id')}",
                       f"{_now()}|v1")
    except Exception:
        pass
    _respond(handler, 200, {"terms_accepted": True})


# --------------------------------------------------------------------------- admin (GET)
def _require_admin(handler, who) -> bool:
    if not who.get("admin"):
        _err(handler, 403, "admin_only", "Admin only. Link your Telegram owner account in Profile.")
        return False
    return True


def _admin_get(handler, db, who, path):
    if not _require_admin(handler, who):
        return
    if path == "/api/admin/overview":
        return _admin_overview(handler, db, who)
    if path == "/api/admin/users":
        return _admin_users(handler, db, who)
    if path == "/api/admin/accounts":
        return _admin_accounts(handler, db, who)
    if path == "/api/admin/payments":
        return _admin_payments(handler, db, who)
    if path == "/api/admin/plans":
        return _respond(handler, 200, {"plans": bs.list_plans(db),
                                       "subscription_plans": _plans_public()})
    if path == "/api/admin/sales":
        return _admin_sales(handler, db, who)
    if path == "/api/admin/alerts":
        return _admin_alerts(handler, db, who)
    if path == "/api/admin/activity":
        return _admin_activity(handler, db, who)
    if path == "/api/admin/server":
        return _admin_server(handler, db, who)
    if path == "/api/admin/community/reports":
        return _admin_reports(handler, db, who)
    return _err(handler, 404, "not_found")


def _admin_overview(handler, db, who):
    api = _api()
    try:
        health = api.health_data()
    except Exception:
        health = None
    try:
        stats = api.stats_data(db, 0)
    except Exception:
        stats = None
    counts = bs.user_counts(db)
    app_users = db.conn.execute("SELECT COUNT(*) FROM app_accounts").fetchone()[0]
    pending_orders = db.conn.execute("SELECT COUNT(*) FROM app_orders WHERE status='pending'").fetchone()[0]
    pending_orders += db.conn.execute("SELECT COUNT(*) FROM bot_paid_orders WHERE status='pending'").fetchone()[0]
    pending_requests = db.conn.execute("SELECT COUNT(*) FROM app_requests WHERE status='pending'").fetchone()[0]
    pending_requests += db.conn.execute("SELECT COUNT(*) FROM bot_renewals WHERE status='pending'").fetchone()[0]
    pending_requests += db.conn.execute("SELECT COUNT(*) FROM bot_topups WHERE status='pending'").fetchone()[0]
    accounts = db.conn.execute("SELECT COUNT(*) FROM accounts WHERE status!='deleted'").fetchone()[0]
    maintenance = False
    try:
        maintenance = bool(bs.maintenance_on(db))
    except Exception:
        pass
    _respond(handler, 200, {
        "health": health, "stats": stats, "user_counts": counts, "app_users": app_users,
        "pending_payments": pending_orders, "pending_requests": pending_requests,
        "accounts": accounts, "maintenance": maintenance,
    })


def _owner_label(db, a):
    try:
        row = db.conn.execute(
            "SELECT o.tg_id, u.first_name, u.username FROM bot_ownership o "
            "LEFT JOIN bot_users u ON u.tg_id=o.tg_id WHERE o.account_id=?", (a["id"],)).fetchone()
        if row:
            return row["first_name"] or row["username"] or f"tg {row['tg_id']}"
    except Exception:
        pass
    try:
        row = db.conn.execute(
            "SELECT ac.username FROM app_account_owner ao JOIN app_accounts ac ON ac.id=ao.app_account_id "
            "WHERE ao.account_id=?", (a["id"],)).fetchone()
        if row:
            return "app:" + row["username"]
    except Exception:
        pass
    return "terminal"


def _admin_users(handler, db, who):
    from urllib.parse import urlsplit, parse_qs
    qs = parse_qs(urlsplit(handler.path).query)
    q = (qs.get("q") or [""])[0].strip().lower()
    status = (qs.get("status") or [""])[0].strip().lower()
    kind = (qs.get("kind") or ["all"])[0].strip().lower()
    out = []
    if kind in ("all", "telegram"):
        for u in bs.list_users(db):
            tg = int(u["tg_id"])
            try:
                sub = pf.get_subscription(db, tg)
                days = pf.days_left(sub) if sub else 0
                plan = (sub.get("plan_label") if sub and pf.subscription_is_current(sub) else "Trial")
            except Exception:
                days, plan = 0, ""
            cnt = 0
            try:
                cnt = int(db.conn.execute(
                    "SELECT COUNT(*) FROM bot_ownership o JOIN accounts a ON a.id=o.account_id "
                    "WHERE o.tg_id=? AND a.status!='deleted'", (tg,)).fetchone()[0])
            except Exception:
                pass
            item = {
                "key": f"tg:{tg}", "kind": "telegram", "id": tg,
                "name": u.get("first_name") or "", "username": u.get("username") or "",
                "status": u.get("status") or "new", "plan": plan, "days_left": days,
                "accounts": cnt, "tg_id": tg, "blocked": (u.get("status") == "blocked"),
            }
            if q and q not in item["name"].lower() and q not in item["username"].lower() and q not in str(tg):
                continue
            if status and status != "all" and item["status"] != status:
                continue
            out.append(item)
    if kind in ("all", "app"):
        for acct in accounts.list_accounts(db, limit=500, offset=0):
            aid = int(acct["id"])
            trial = {
                "granted": bool(acct.get("trial_granted")), "ssh_used": bool(acct.get("trial_ssh_used")),
                "xray_used": bool(acct.get("trial_xray_used")), "ends_at": acct.get("trial_ends_at") or None,
                "ended": bool(acct.get("trial_ended")),
            }
            st_blocked = bool(acct.get("blocked"))
            item = {
                "key": f"app:{aid}", "kind": "app", "id": aid,
                "name": acct.get("name") or "", "username": acct.get("username") or "",
                "status": "blocked" if st_blocked else ("approved" if acct.get("approved") else "pending"),
                "plan": "Standard" if (acct.get("plan_expires_at") and str(acct["plan_expires_at"]) > _now()) else ("Trial" if trial["granted"] else ""),
                "days_left": _days_until(acct.get("plan_expires_at")) or _days_until(acct.get("trial_ends_at")),
                "accounts": 0, "tg_id": acct.get("tg_id"), "blocked": st_blocked,
            }
            try:
                item["accounts"] = int(db.conn.execute(
                    "SELECT COUNT(*) FROM app_account_owner ao JOIN accounts a ON a.id=ao.account_id "
                    "WHERE ao.app_account_id=? AND a.status!='deleted'", (aid,)).fetchone()[0])
            except Exception:
                pass
            if q and q not in item["name"].lower() and q not in item["username"].lower() and q not in str(aid):
                continue
            if status and status != "all" and item["status"] != status:
                continue
            out.append(item)
    _respond(handler, 200, {"users": out, "count": len(out)})


def _admin_accounts(handler, db, who):
    from urllib.parse import urlsplit, parse_qs
    qs = parse_qs(urlsplit(handler.path).query)
    q = (qs.get("q") or [""])[0].strip().lower()
    rows = db.conn.execute("SELECT * FROM accounts WHERE status!='deleted' ORDER BY id DESC").fetchall()
    out = []
    for r in rows:
        a = dict(r)
        if q and q not in a["username"].lower() and q not in (a.get("protocol") or "") and q not in str(a["id"]):
            continue
        item = _account_summary(a)
        item["owner"] = _owner_label(db, a)
        out.append(item)
    _respond(handler, 200, {"accounts": out, "count": len(out)})


def _admin_payments(handler, db, who):
    from urllib.parse import urlsplit, parse_qs
    qs = parse_qs(urlsplit(handler.path).query)
    status = (qs.get("status") or ["pending"])[0].strip().lower()
    orders = []
    for r in db.conn.execute("SELECT * FROM app_orders ORDER BY id DESC LIMIT 100"):
        d = dict(r)
        if status and status != "all" and d["status"] != status:
            continue
        d["customer"] = _customer_label(db, d.get("app_account_id"), d.get("tg_id"))
        orders.append(d)
    bot_orders = []
    try:
        for r in db.conn.execute("SELECT * FROM bot_paid_orders ORDER BY id DESC LIMIT 100"):
            d = dict(r)
            if status and status != "all" and d["status"] != status:
                continue
            d["source"] = "bot"
            d["customer"] = _customer_label(db, None, d.get("tg_id"))
            bot_orders.append(d)
    except Exception:
        pass
    reqs = []
    for r in db.conn.execute(
            "SELECT r.*, a.username AS account_username, a.protocol AS account_protocol "
            "FROM app_requests r LEFT JOIN accounts a ON a.id=r.account_id ORDER BY r.id DESC LIMIT 100"):
        d = dict(r)
        if status and status != "all" and d["status"] != status:
            continue
        d["customer"] = _customer_label(db, d.get("app_account_id"), d.get("tg_id"))
        reqs.append(d)
    b_reqs = []
    try:
        for r in db.conn.execute(
                "SELECT r.*, a.username AS account_username, a.protocol AS account_protocol "
                "FROM bot_renewals r LEFT JOIN accounts a ON a.id=r.account_id ORDER BY r.id DESC LIMIT 50"):
            d = dict(r)
            d["kind"] = "renew"
            d["source"] = "bot"
            if status and status != "all" and d["status"] != status:
                continue
            d["customer"] = _customer_label(db, None, d.get("tg_id"))
            b_reqs.append(d)
        for r in db.conn.execute(
                "SELECT r.*, a.username AS account_username, a.protocol AS account_protocol "
                "FROM bot_topups r LEFT JOIN accounts a ON a.id=r.account_id ORDER BY r.id DESC LIMIT 50"):
            d = dict(r)
            d["kind"] = "topup"
            d["source"] = "bot"
            if status and status != "all" and d["status"] != status:
                continue
            d["customer"] = _customer_label(db, None, d.get("tg_id"))
            b_reqs.append(d)
    except Exception:
        pass
    _respond(handler, 200, {
        "orders": orders, "bot_orders": bot_orders,
        "requests": reqs, "bot_requests": b_reqs,
        "counts": {
            "orders": sum(1 for o in orders if o["status"] == "pending"),
            "bot_orders": sum(1 for o in bot_orders if o["status"] == "pending"),
            "requests": sum(1 for r in reqs if r["status"] == "pending") +
                        sum(1 for r in b_reqs if r["status"] == "pending"),
        },
    })


def _customer_label(db, app_account_id, tg_id):
    if app_account_id:
        acct = accounts.get_account(db, app_account_id)
        if acct:
            name = acct.get("name") or acct.get("username")
            if acct.get("tg_id"):
                return f"{name} (tg {acct['tg_id']})"
            return f"{name} (app)"
    if tg_id:
        u = bs.get_user(db, int(tg_id))
        if u:
            return u.get("first_name") or u.get("username") or f"tg {tg_id}"
        return f"tg {tg_id}"
    return "Unknown"


def _admin_sales(handler, db, who):
    from stack import sales as sales_mod
    tz_name = _get_timezone(db, who) or DEFAULT_TZ
    try:
        totals = sales_mod.totals(db, tz_name)
    except Exception:
        totals = {"today": 0, "today_count": 0, "month": 0, "month_count": 0, "active": 0, "expiring": 0}
    app_totals = {"today": 0, "month": 0, "count": 0}
    try:
        today = _now()[:10]
        month = _now()[:7]
        for r in db.conn.execute(
                "SELECT amount, granted_at FROM app_orders WHERE status='granted'"):
            amt = int(r["amount"] or 0)
            ts = str(r["granted_at"] or "")
            if ts[:10] == today:
                app_totals["today"] += amt
            if ts[:7] == month:
                app_totals["month"] += amt
            app_totals["count"] += 1
    except Exception:
        pass
    history = []
    try:
        history = sales_mod.history(db, tz_name, per_page=20)
        if isinstance(history, dict):
            history = history.get("rows") or history.get("items") or []
    except Exception:
        history = []
    app_history = []
    try:
        for r in db.conn.execute(
                "SELECT * FROM app_orders WHERE status='granted' ORDER BY id DESC LIMIT 20"):
            d = dict(r)
            d["customer"] = _customer_label(db, d.get("app_account_id"), d.get("tg_id"))
            d["source"] = "app"
            app_history.append(d)
    except Exception:
        pass
    _respond(handler, 200, {"totals": totals, "app_totals": app_totals,
                            "history": history, "app_history": app_history})


def _admin_alerts(handler, db, who):
    from stack import server_alerts as sa
    history = []
    try:
        history = sa.history(db, limit=20)
    except Exception:
        pass
    maintenance = False
    try:
        maintenance = bool(bs.maintenance_on(db))
    except Exception:
        pass
    notices = []
    try:
        from stack import maintenance_notice as mn
        notices = mn.recent_notices(db, limit=10)
    except Exception:
        pass
    alert_prefs = {}
    try:
        raw = bs.get_setting(db, "server_alerts", "")
        alert_prefs = json.loads(raw) if raw else {}
    except Exception:
        alert_prefs = {}
    _respond(handler, 200, {"history": history, "maintenance": maintenance,
                            "notices": notices, "prefs": alert_prefs,
                            "checks": _server_checks()})


def _server_checks():
    try:
        from stack import health as health_mod
        return [{"label": label, "ok": ok, "detail": detail}
                for label, ok, detail in health_mod.checks()]
    except Exception:
        return []


def _admin_activity(handler, db, who):
    from urllib.parse import urlsplit, parse_qs
    qs = parse_qs(urlsplit(handler.path).query)
    try:
        limit = min(200, max(1, int((qs.get("limit") or ["60"])[0])))
    except ValueError:
        limit = 60
    rows = db.conn.execute(
        "SELECT id, ts, actor, action, target, status, detail FROM operations ORDER BY id DESC LIMIT ?",
        (limit,)).fetchall()
    _respond(handler, 200, {"activity": [dict(r) for r in rows]})


def _admin_server(handler, db, who):
    from stack import sysinfo
    try:
        info = sysinfo.collect()
    except Exception:
        info = {}
    from stack import vps_expiry as vx
    try:
        expiry = vx.get_expiry()
    except Exception:
        expiry = None
    torrent = False
    try:
        from stack import torrent as torrent_mod
        torrent = bool(torrent_mod.is_on(db))
    except Exception:
        pass
    backups = []
    try:
        from stack import backup_manager as bm
        backups = bm.list_backups()
    except Exception:
        backups = []
    notices = []
    try:
        from stack import maintenance_notice as mn
        notices = mn.recent_notices(db, limit=5)
    except Exception:
        pass
    _respond(handler, 200, {
        "server": {k: info.get(k) for k in (
            "os", "kernel", "cpu_model", "domain", "ipv4", "uptime", "cpu_pct",
            "cpu_cores", "ram_pct", "ram_used_gb", "ram_total_gb", "disk_pct",
            "disk_used_gb", "disk_total_gb", "protocols", "db_status", "download_today",
            "upload_today", "monthly_total")},
        "vps_expiry": expiry, "vps_days_left": vx.days_left(expiry) if expiry else None,
        "torrent_blocked": torrent, "backups": backups[:10], "notices": notices,
        "maintenance": bool(bs.maintenance_on(db)),
    })


# --------------------------------------------------------------------------- admin (POST)
def _admin_post(handler, db, who, path, body):
    if not _require_admin(handler, who):
        return
    from stack import account_limits as al
    now = _now()
    if path == "/api/admin/community/reports/decide":
        rid = _int_field(body, "post_id")
        action = str(body.get("action") or "").strip().lower()
        if rid is None:
            return _err(handler, 400, "invalid_post")
        if action not in ("delete", "dismiss"):
            return _err(handler, 400, "invalid_action")
        row = db.conn.execute("SELECT id FROM community_posts WHERE id=?", (rid,)).fetchone()
        if not row:
            return _err(handler, 404, "post_not_found")
        if action == "delete":
            db.conn.execute("UPDATE community_posts SET deleted_at=? WHERE id=?", (now, rid))
        db.conn.execute("UPDATE community_post_reports SET status=? WHERE post_id=?",
                        ("deleted" if action == "delete" else "dismissed", rid))
        db.conn.commit()
        bs.log_activity(db, f"tg:{who.get('tg_id')}", f"admin.report_{action}", str(rid))
        return _respond(handler, 200, {"ok": True})
    if path == "/api/admin/users/action":
        kind = str(body.get("kind") or "").strip()
        uid = _int_field(body, "id")
        action = str(body.get("action") or "").strip().lower()
        if uid is None:
            return _err(handler, 400, "invalid_user")
        if kind == "telegram":
            tg = int(uid)
            if tg == int(_admin_id() or -1):
                return _err(handler, 400, "cannot_change_owner", "That is the owner account.")
            if action in ("block", "suspend", "unblock", "approve", "reject"):
                status = {"block": "blocked", "suspend": "suspended", "unblock": "approved",
                          "approve": "approved", "reject": "rejected"}[action]
                bs.set_user_status(db, tg, status)
                _notify_tg(db, tg, "account_status", f"Your account status is now: {status}.")
                return _respond(handler, 200, {"ok": True, "status": status})
            if action in ("add_days", "reduce_days"):
                days = _int_field(body, "days") or 0
                if days < 1 or days > 365:
                    return _err(handler, 400, "invalid_days", "Days must be 1 to 365.")
                delta = days if action == "add_days" else -days
                sub = pf.get_subscription(db, tg)
                if sub and pf.subscription_is_current(sub) and sub.get("expires_at"):
                    base = _parse_ts(sub["expires_at"]) or _now_dt()
                    new_exp = (base + timedelta(days=delta)).strftime("%Y-%m-%dT%H:%M:%SZ")
                    db.conn.execute("UPDATE bot_paid_subs SET expires_at=?, updated_at=? WHERE id=?",
                                    (new_exp, now, int(sub["id"])))
                    db.conn.commit()
                changed = 0
                for a in bs.user_accounts(db, tg):
                    try:
                        al.adjust_expiry(db, a["protocol"], a["username"], delta)
                        changed += 1
                    except Exception:
                        pass
                bs.log_activity(db, f"tg:{who.get('tg_id')}", "admin.adjust_days", f"tg:{tg}",
                                f"delta={delta} accounts={changed}")
                return _respond(handler, 200, {"ok": True, "accounts_changed": changed})
            return _err(handler, 400, "invalid_action")
        if kind == "app":
            acct = accounts.get_account(db, int(uid))
            if not acct:
                return _err(handler, 404, "user_not_found")
            aid = int(acct["id"])
            if action in ("block", "suspend", "unblock", "approve", "reject"):
                if action == "unblock":
                    db.conn.execute("UPDATE app_accounts SET blocked=0, approved=1, updated_at=? WHERE id=?", (now, aid))
                elif action == "approve":
                    db.conn.execute("UPDATE app_accounts SET approved=1, updated_at=? WHERE id=?", (now, aid))
                elif action == "reject":
                    db.conn.execute("UPDATE app_accounts SET approved=0, updated_at=? WHERE id=?", (now, aid))
                else:
                    db.conn.execute("UPDATE app_accounts SET blocked=1, updated_at=? WHERE id=?", (now, aid))
                db.conn.commit()
                return _respond(handler, 200, {"ok": True})
            if action in ("add_days", "reduce_days"):
                days = _int_field(body, "days") or 0
                if days < 1 or days > 365:
                    return _err(handler, 400, "invalid_days", "Days must be 1 to 365.")
                delta = days if action == "add_days" else -days
                base = None
                if acct.get("plan_expires_at"):
                    base = _parse_ts(acct["plan_expires_at"])
                if not base or base < _now_dt():
                    base = _now_dt()
                new_exp = (base + timedelta(days=delta)).strftime("%Y-%m-%dT%H:%M:%SZ")
                if delta > 0:
                    db.conn.execute(
                        "UPDATE app_accounts SET plan_expires_at=?, plan_key=COALESCE(NULLIF(plan_key,''),'std'), updated_at=? WHERE id=?",
                        (new_exp, now, aid))
                else:
                    db.conn.execute("UPDATE app_accounts SET plan_expires_at=?, updated_at=? WHERE id=?",
                                    (new_exp, now, aid))
                db.conn.commit()
                for aid_acc in db.conn.execute(
                        "SELECT a.* FROM app_account_owner ao JOIN accounts a ON a.id=ao.account_id WHERE ao.app_account_id=?",
                        (aid,)).fetchall():
                    try:
                        al.adjust_expiry(db, aid_acc["protocol"], aid_acc["username"], delta)
                    except Exception:
                        pass
                return _respond(handler, 200, {"ok": True})
            return _err(handler, 400, "invalid_action")
        return _err(handler, 400, "invalid_kind")

    if path == "/api/admin/accounts/action":
        account_id = _int_field(body, "account_id")
        action = str(body.get("action") or "").strip().lower()
        a = _find_account(db, account_id) if account_id else None
        if not a or a.get("status") == "deleted":
            return _err(handler, 404, "account_not_found")
        if action in ("add_days", "reduce_days"):
            days = _int_field(body, "days") or 0
            if days < 1 or days > 365:
                return _err(handler, 400, "invalid_days", "Days must be 1 to 365.")
            delta = days if action == "add_days" else -days
            res = al.adjust_expiry(db, a["protocol"], a["username"], delta)
            bs.log_activity(db, f"tg:{who.get('tg_id')}", f"admin.{action}", a["username"], f"days={days}")
            return _respond(handler, 200, {"ok": True, "result": res})
        # Every other account action is the same as the account owner uses in the app;
        # the admin role may act on any account.
        return _post_account_action(handler, db, who, account_id, body)

    if path.startswith("/api/admin/orders/") and path.endswith("/decide"):
        parts = path.split("/")
        try:
            oid = int(parts[-2])
        except ValueError:
            return _err(handler, 400, "invalid_order")
        decision = str(body.get("action") or "").strip().lower()
        if decision not in ("grant", "reject"):
            return _err(handler, 400, "invalid_action")
        if body.get("source") == "bot":
            return _decide_bot_order(handler, db, who, oid, decision)
        row = db.conn.execute("SELECT * FROM app_orders WHERE id=?", (oid,)).fetchone()
        if not row:
            return _err(handler, 404, "order_not_found")
        order = dict(row)
        if order["status"] not in ("pending", "awaiting_payment") or decision == "grant" and order["status"] != "pending":
            return _err(handler, 409, "order_closed", "This order is already closed.")
        if decision == "reject":
            db.conn.execute("UPDATE app_orders SET status='rejected', decided_at=? WHERE id=?", (now, oid))
            db.conn.commit()
            _order_notify(db, order, "rejected")
            return _respond(handler, 200, {"ok": True, "order": dict(db.conn.execute(
                "SELECT * FROM app_orders WHERE id=?", (oid,)).fetchone())})
        _apply_order_days(db, order)
        db.conn.execute(
            "UPDATE app_orders SET status='granted', decided_at=?, granted_at=? WHERE id=?",
            (now, now, oid))
        db.conn.commit()
        bs.log_activity(db, f"tg:{who.get('tg_id')}", "admin.app_order_grant", f"order:{oid}",
                        f"plan={order['plan_key']} days={order['days']} amount={order['amount']}")
        _order_notify(db, order, "granted")
        return _respond(handler, 200, {"ok": True, "order": dict(db.conn.execute(
            "SELECT * FROM app_orders WHERE id=?", (oid,)).fetchone())})

    if path.startswith("/api/admin/requests/") and path.endswith("/decide"):
        parts = path.split("/")
        try:
            rid = int(parts[-2])
        except ValueError:
            return _err(handler, 400, "invalid_request")
        decision = str(body.get("action") or "").strip().lower()
        if decision not in ("approve", "reject"):
            return _err(handler, 400, "invalid_action")
        if body.get("source") == "bot":
            return _decide_bot_request(handler, db, who, rid, str(body.get("kind") or ""), decision)
        row = db.conn.execute("SELECT * FROM app_requests WHERE id=?", (rid,)).fetchone()
        if not row:
            return _err(handler, 404, "request_not_found")
        req = dict(row)
        if req["status"] != "pending":
            return _err(handler, 409, "request_closed", "This request is already handled.")
        if decision == "reject":
            db.conn.execute("UPDATE app_requests SET status='rejected', decided_at=? WHERE id=?", (now, rid))
            db.conn.commit()
            _request_notify(db, req, "rejected")
            return _respond(handler, 200, {"ok": True})
        a = _find_account(db, req["account_id"])
        if not a:
            return _err(handler, 404, "account_not_found")
        if req["kind"] == "renew":
            res = al.adjust_expiry(db, a["protocol"], a["username"], int(req["days"] or 0))
            text = f"Your renew for '{a['username']}' was approved: +{req['days']} days."
        else:
            res = al.edit_limits(db, a["protocol"], a["username"], add_quota_gb=float(req["gb"] or 0))
            try:
                if a["status"] == "suspended":
                    if a["protocol"] == "ssh":
                        al.turn_on_ssh(db, a["username"])
                    else:
                        al.set_xray_account_enabled(db, a["protocol"], a["username"], True)
            except Exception:
                pass
            text = f"Your top-up for '{a['username']}' was approved: +{req['gb']:g} GB."
        db.conn.execute("UPDATE app_requests SET status='approved', decided_at=? WHERE id=?", (now, rid))
        db.conn.commit()
        bs.log_activity(db, f"tg:{who.get('tg_id')}", f"admin.app_{req['kind']}_approve", a["username"],
                        f"request={rid}")
        _request_notify(db, req, "approved", text)
        return _respond(handler, 200, {"ok": True, "result": res})

    if path.startswith("/api/admin/plans/"):
        try:
            pid = int(path.rsplit("/", 1)[-1])
        except ValueError:
            return _err(handler, 400, "invalid_plan")
        plan = bs.get_plan(db, plan_id=pid)
        if not plan:
            return _err(handler, 404, "plan_not_found")
        fields = {}
        for key in ("max_days", "max_devices", "max_accounts"):
            val = _int_field(body, key)
            if val is not None:
                fields[key] = val
        for key in ("quota_gb", "speed_mbps"):
            val = _float_field(body, key)
            if val is not None:
                fields[key] = val
        if "name" in body and str(body["name"]).strip():
            fields["name"] = str(body["name"]).strip()[:40]
        if not fields:
            return _err(handler, 400, "no_changes")
        updated = bs.update_plan(db, pid, **fields)
        if "speed_mbps" in fields:
            try:
                al.apply_plan_speed(db, pid, fields["speed_mbps"])
            except Exception:
                pass
        bs.log_activity(db, f"tg:{who.get('tg_id')}", "admin.plan_update", str(pid), json.dumps(fields))
        return _respond(handler, 200, {"ok": True, "plan": updated})

    if path == "/api/admin/broadcast":
        text = str(body.get("text") or "").strip()
        if not text or len(text) > 2000:
            return _err(handler, 400, "invalid_message", "Write a message (1 to 2000 characters).")
        audience = str(body.get("audience") or "all").strip().lower()
        app_count = 0
        tg_count = 0
        for acct in accounts.list_accounts(db, limit=100000, offset=0):
            if audience == "active" and not acct.get("approved"):
                continue
            _notify_app(db, int(acct["id"]), "broadcast", text)
            app_count += 1
        for u in bs.list_users(db):
            if audience == "active" and (u.get("status") or "") not in ("approved", "owner"):
                continue
            try:
                bs.notify(db, int(u["tg_id"]), "broadcast", text)
                tg_count += 1
            except Exception:
                pass
        bs.log_activity(db, f"tg:{who.get('tg_id')}", "admin.broadcast", audience,
                        f"app={app_count} tg={tg_count}")
        return _respond(handler, 200, {"ok": True, "app_sent": app_count, "telegram_sent": tg_count})

    if path == "/api/admin/maintenance":
        on = bool(body.get("on"))
        bs.set_setting(db, "maintenance", "1" if on else "0")
        bs.log_activity(db, f"tg:{who.get('tg_id')}", "admin.maintenance", "on" if on else "off")
        return _respond(handler, 200, {"ok": True, "maintenance": on})

    if path == "/api/admin/notice":
        try:
            from stack import maintenance_notice as mn
            mn.ensure_tables(db)
            audience = str(body.get("audience") or "all").strip().lower()
            if audience not in ("all", "active"):
                audience = "all"
            duration = _int_field(body, "duration_min", 30) or 30
            duration = max(mn.MIN_MINUTES, min(mn.MAX_MINUTES, duration))
            message = str(body.get("message") or "").strip() or mn.notice_text(duration)
            start_at = body.get("start_at")
            nid = mn.create_notice(db, audience, start_at, duration, message)
            notice = mn.get_notice(db, nid) or {"id": nid}
            # App users see the notice right away in their notifications.
            app_sent = 0
            for acct in accounts.list_accounts(db, limit=100000, offset=0):
                if audience == "active" and not acct.get("approved"):
                    continue
                _notify_app(db, int(acct["id"]), "notice", message)
                app_sent += 1
            bs.log_activity(db, f"tg:{who.get('tg_id')}", "admin.notice", str(nid),
                            f"audience={audience} duration={duration}")
            return _respond(handler, 200, {"ok": True, "notice": notice, "app_sent": app_sent})
        except Exception as exc:
            return _err(handler, 400, "notice_failed", str(exc)[:250])

    if path == "/api/admin/vps-expiry":
        from stack import vps_expiry as vx
        raw = str(body.get("date") or "").strip()
        if not raw:
            vx.clear_expiry()
            return _respond(handler, 200, {"ok": True, "vps_expiry": None})
        d = vx.parse_iso(raw) or vx.parse_dmy(raw)
        if not d:
            return _err(handler, 400, "invalid_date", "Use YYYY-MM-DD.")
        vx.set_expiry(d.isoformat())
        return _respond(handler, 200, {"ok": True, "vps_expiry": d.isoformat()})

    if path == "/api/admin/torrent":
        from stack import torrent as torrent_mod
        on = bool(body.get("on"))
        try:
            torrent_mod.set_blocking(db, on)
        except Exception as exc:
            return _err(handler, 400, "torrent_failed", str(exc)[:250])
        return _respond(handler, 200, {"ok": True, "torrent_blocked": on})

    if path == "/api/admin/server/action":
        action = str(body.get("action") or "").strip().lower()
        if action == "backup":
            if body.get("confirm") is not True:
                return _err(handler, 400, "confirm_required", "Confirm before creating a backup.")
            try:
                from stack import backup_manager as bm
                res = bm.create_backup(str(body.get("notes") or "app backup"))
                return _respond(handler, 200, {"ok": True, "backup": res})
            except Exception as exc:
                return _err(handler, 400, "backup_failed", str(exc)[:250])
        if action == "restore":
            if body.get("confirm") is not True:
                return _err(handler, 400, "confirm_required", "Confirm before restoring a backup.")
            filename = str(body.get("filename") or "").strip()
            if not filename:
                return _err(handler, 400, "invalid_backup")
            try:
                from stack import backup_manager as bm
                res = bm.restore_backup(filename)
                return _respond(handler, 200, {"ok": True, "restore": res})
            except Exception as exc:
                return _err(handler, 400, "restore_failed", str(exc)[:250])
        if action == "list":
            from stack import backup_manager as bm
            return _respond(handler, 200, {"backups": bm.list_backups()})
        return _err(handler, 400, "invalid_action")

    if path == "/api/admin/alerts/prefs":
        prefs = {}
        try:
            raw = bs.get_setting(db, "server_alerts", "")
            prefs = json.loads(raw) if raw else {}
        except Exception:
            prefs = {}
        key = str(body.get("key") or "").strip()
        if not key:
            return _err(handler, 400, "invalid_alert")
        prefs[key] = bool(body.get("value"))
        bs.set_setting(db, "server_alerts", json.dumps(prefs))
        return _respond(handler, 200, {"ok": True, "prefs": prefs})

    return _err(handler, 404, "not_found")


def _notify_tg(db, tg_id, kind, text):
    try:
        bs.notify(db, int(tg_id), kind, text)
    except Exception:
        pass


def _order_notify(db, order, outcome):
    if order.get("app_account_id"):
        _notify_app(db, int(order["app_account_id"]), f"order_{outcome}",
                    f"Your order for {order['plan_label']} was {outcome}.")
    if order.get("tg_id"):
        bs.notify(db, int(order["tg_id"]), f"order_{outcome}",
                  f"Your order for {order['plan_label']} was {outcome}.")


def _request_notify(db, req, outcome, text=None):
    msg = text or f"Your {req['kind']} request was {outcome}."
    if req.get("app_account_id"):
        _notify_app(db, int(req["app_account_id"]), f"request_{outcome}", msg)
    if req.get("tg_id"):
        bs.notify(db, int(req["tg_id"]), f"request_{outcome}", msg)


def _apply_order_days(db, order):
    """Apply a confirmed paid order to the customer's subscription (app-only or Telegram-linked)."""
    days = int(order["days"])
    now = _now()
    tg = order.get("tg_id")
    aid = order.get("app_account_id")
    if tg:
        sub = pf.get_subscription(db, int(tg))
        if sub and pf.subscription_is_current(sub) and sub.get("expires_at"):
            base = _parse_ts(sub["expires_at"]) or _now_dt()
            new_exp = (base + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            db.conn.execute(
                "UPDATE bot_paid_subs SET expires_at=?, plan_key=?, plan_label=?, access=?, xray_proto=?, updated_at=? WHERE id=?",
                (new_exp, order["plan_key"], order["plan_label"], order["access"],
                 order.get("xray_proto") or "", now, int(sub["id"])))
        elif sub and sub.get("status") == "pending":
            new_exp = (_now_dt() + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            db.conn.execute(
                "UPDATE bot_paid_subs SET status='active', started_at=?, expires_at=?, plan_key=?, "
                "plan_label=?, days=?, amount=?, access=?, xray_proto=?, days_pending=0, updated_at=? WHERE id=?",
                (now, new_exp, order["plan_key"], order["plan_label"], days, int(order["amount"]),
                 order["access"], order.get("xray_proto") or "", now, int(sub["id"])))
        else:
            new_exp = (_now_dt() + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            db.conn.execute(
                "INSERT INTO bot_paid_subs(tg_id, order_id, status, plan_key, plan_label, days, amount, "
                "access, xray_proto, terms_accepted, started_at, expires_at, created_at, updated_at) "
                "VALUES (?,?, 'active', ?,?,?,?,?,?, 1, ?,?,?,?)",
                (int(tg), int(order["id"]), order["plan_key"], order["plan_label"], days,
                 int(order["amount"]), order["access"], order.get("xray_proto") or "",
                 now, new_exp, now, now))
        db.conn.commit()
        try:
            standard = bs.get_plan(db, name="Standard")
            if standard:
                bs.set_user_plan(db, int(tg), standard["id"])
        except Exception:
            pass
        # Existing linked accounts keep working until the new subscription end.
        try:
            for a in bs.user_accounts(db, int(tg)):
                if a.get("expires_at") and str(a["expires_at"]) < new_exp:
                    db.conn.execute("UPDATE accounts SET expires_at=?, status='active' WHERE id=?",
                                    (new_exp, a["id"]))
            db.conn.commit()
        except Exception:
            pass
    if aid:
        acct = accounts.get_account(db, int(aid))
        if acct:
            base = _parse_ts(acct.get("plan_expires_at")) if acct.get("plan_expires_at") else None
            if not base or base < _now_dt():
                base = _now_dt()
            new_exp = (base + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            db.conn.execute(
                "UPDATE app_accounts SET plan_key=?, plan_expires_at=?, updated_at=? WHERE id=?",
                (order["plan_key"], new_exp, now, int(aid)))
            db.conn.commit()
            for r in db.conn.execute(
                    "SELECT a.* FROM app_account_owner ao JOIN accounts a ON a.id=ao.account_id "
                    "WHERE ao.app_account_id=?", (int(aid),)).fetchall():
                if r["expires_at"] and str(r["expires_at"]) < new_exp:
                    db.conn.execute("UPDATE accounts SET expires_at=?, status='active' WHERE id=?",
                                    (new_exp, r["id"]))
            db.conn.commit()


def _decide_bot_order(handler, db, who, oid, decision):
    row = pf.get_order(db, oid)
    if not row:
        return _err(handler, 404, "order_not_found")
    if row.get("status") != "pending":
        return _err(handler, 409, "order_closed", "This order is already closed.")
    if decision == "reject":
        out = pf.reject_order(db, oid)
        if out:
            bs.notify(db, int(row["tg_id"]), "order_rejected",
                      f"Your order for {row['plan_label']} was rejected.")
        return _respond(handler, 200, {"ok": True})
    res = pf.grant_order(db, oid)
    if not res:
        return _err(handler, 409, "order_closed", "This order is already handled.")
    bs.notify(db, int(row["tg_id"]), "order_granted",
              f"Your order for {row['plan_label']} was confirmed. Enjoy!")
    bs.log_activity(db, f"tg:{who.get('tg_id')}", "admin.bot_order_grant", f"order:{oid}",
                    f"amount={row['amount']}")
    return _respond(handler, 200, {"ok": True, "order": res["order"]})


def _decide_bot_request(handler, db, who, rid, kind, decision):
    from stack import account_limits as al
    if kind == "renew":
        req = bs.get_renewal(db, rid)
        if not req or req.get("status") != "pending":
            return _err(handler, 404, "request_not_found")
        approved = decision == "approve"
        bs.decide_renewal(db, rid, approved)
        return _respond(handler, 200, {"ok": True})
    req = bs.get_topup(db, rid)
    if not req or req.get("status") != "pending":
        return _err(handler, 404, "request_not_found")
    bs.decide_topup(db, rid, decision == "approve")
    return _respond(handler, 200, {"ok": True})

# ---------------------------------------------------------------------------
# Community foundation (posts, likes, comments). Real persistence, no mocks.
# ---------------------------------------------------------------------------
def _community_author(who) -> str:
    acct = who.get("acct") or {}
    name = str(acct.get("name") or "").strip()
    if not name:
        name = str(acct.get("username") or "").strip()
    if not name:
        name = "Member"
    return name[:40]


# ---------------------------------------------------------------------------
# Presence + user discovery (real persistence, polling-based updates).
# ---------------------------------------------------------------------------
def _is_online(last_seen) -> bool:
    dt = _parse_ts(last_seen)
    if not dt:
        return False
    secs = (_now_dt() - dt).total_seconds()
    # A user is online when seen within the last 90 seconds.
    return secs <= 90


def _people_row(db, acct, me_acct_id) -> dict:
    last_seen = acct.get("last_seen")
    show_online = bool(int(acct.get("show_online") or 1))
    show_last = bool(int(acct.get("show_last_active") or 1))
    online = _is_online(last_seen) if show_online else None
    name = str(acct.get("name") or "").strip() or str(acct.get("username") or "").strip() or "Member"
    return {
        "id": int(acct["id"]),
        "username": acct.get("username") or "",
        "display_name": name,
        "bio": acct.get("bio") or "",
        "avatar_url": acct.get("avatar_url") or "",
        "online": online if show_online else False,
        "last_seen": last_seen if show_last else None,
        "show_online": show_online,
        "is_me": int(acct["id"]) == int(me_acct_id),
    }


def _get_people(handler, db, who):
    try:
        from urllib.parse import parse_qs, urlsplit
        qs = parse_qs(urlsplit(handler.path).query)
        q = (qs.get("q") or [""])[0].strip().lower()
        limit = int((qs.get("limit") or ["40"])[0])
        offset = int((qs.get("offset") or ["0"])[0])
    except Exception:
        q = ""
        limit = 40
        offset = 0
    limit = max(1, min(80, limit))
    offset = max(0, offset)
    me_acct_id = who.get("acct_id")
    rows = db.conn.execute(
        "SELECT * FROM app_accounts WHERE approved=1 ORDER BY last_seen DESC, id ASC LIMIT ? OFFSET ?",
        (limit + offset + 10, 0)).fetchall()
    out = []
    for r in rows:
        acct = dict(r)
        if int(acct["id"]) == int(me_acct_id or -1):
            continue
        row = _people_row(db, acct, me_acct_id)
        if q:
            hay = (row["username"] + " " + row["display_name"] + " " + row["bio"]).lower()
            if q not in hay:
                continue
        out.append(row)
    # paginate in memory (small scale)
    total = len(out)
    page = out[offset:offset + limit]
    online_now = [p for p in page if p.get("online")]
    recent = [p for p in page if not p.get("online")]
    _respond(handler, 200, {
        "people": page,
        "online_now": online_now,
        "recent": recent,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + limit < total,
    })


def _get_profile_public(handler, db, who, acct_id):
    acct = accounts.get_account(db, int(acct_id))
    if not acct:
        return _err(handler, 404, "user_not_found", "User not found.")
    me_acct_id = who.get("acct_id")
    row = _people_row(db, acct, me_acct_id)
    # include counts
    post_count = db.conn.execute(
        "SELECT COUNT(*) FROM community_posts WHERE author_acct_id=? AND deleted_at IS NULL", (int(acct_id),)).fetchone()[0]
    row["post_count"] = int(post_count or 0)
    _respond(handler, 200, {"profile": row})


def _post_profile_community(handler, db, who, body):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    fields = []
    params = []
    if "display_name" in body or "name" in body:
        name = str(body.get("display_name") or body.get("name") or "").strip()
        if name and len(name) <= 60:
            fields.append("name=?")
            params.append(name)
    if "bio" in body:
        bio = str(body.get("bio") or "").strip()[:280]
        fields.append("bio=?")
        params.append(bio)
    if "avatar_url" in body:
        fields.append("avatar_url=?")
        params.append(str(body.get("avatar_url") or "").strip()[:500])
    if "show_online" in body:
        fields.append("show_online=?")
        params.append(1 if body.get("show_online") else 0)
    if "show_last_active" in body:
        fields.append("show_last_active=?")
        params.append(1 if body.get("show_last_active") else 0)
    if "allow_messages_from" in body:
        val = str(body.get("allow_messages_from") or "everyone").strip().lower()
        if val in ("everyone", "followers", "nobody"):
            fields.append("allow_messages_from=?")
            params.append(val)
    if fields:
        params += [_now(), int(acct_id)]
        db.conn.execute("UPDATE app_accounts SET " + ",".join(fields) + ", updated_at=? WHERE id=?", params)
        db.conn.commit()
    _respond(handler, 200, {"ok": True})


# ---------------------------------------------------------------------------
# Direct messaging (conversations + messages). Polling-based delivery.
# ---------------------------------------------------------------------------
def _get_or_create_conversation(db, acct_a, acct_b):
    # Find an existing direct conversation between the two accounts.
    rows = db.conn.execute(
        "SELECT c.id FROM conversations c "
        "JOIN conversation_members m1 ON m1.conversation_id=c.id AND m1.acct_id=? "
        "JOIN conversation_members m2 ON m2.conversation_id=c.id AND m2.acct_id=? "
        "WHERE c.kind='direct'", (int(acct_a), int(acct_b))).fetchall()
    if rows:
        return int(rows[0]["id"])
    now = _now()
    cur = db.conn.execute(
        "INSERT INTO conversations(kind, title, created_by, created_at, updated_at) VALUES (?,?,?,?,?)",
        ("direct", "", int(acct_a), now, now))
    cid = int(cur.lastrowid)
    db.conn.execute(
        "INSERT INTO conversation_members(conversation_id, acct_id, joined_at) VALUES (?,?,?)",
        (cid, int(acct_a), now))
    db.conn.execute(
        "INSERT INTO conversation_members(conversation_id, acct_id, joined_at) VALUES (?,?,?)",
        (cid, int(acct_b), now))
    db.conn.commit()
    return cid


def _conv_member(db, conv_id, acct_id):
    return db.conn.execute(
        "SELECT * FROM conversation_members WHERE conversation_id=? AND acct_id=?",
        (int(conv_id), int(acct_id))).fetchone()


def _list_conversations(db, who):
    acct_id = who.get("acct_id")
    if not acct_id:
        return []
    rows = db.conn.execute(
        "SELECT c.* FROM conversations c "
        "JOIN conversation_members m ON m.conversation_id=c.id AND m.acct_id=? "
        "ORDER BY c.updated_at DESC", (int(acct_id),)).fetchall()
    out = []
    for r in rows:
        cid = int(r["id"])
        # other member
        other = db.conn.execute(
            "SELECT a.* FROM conversation_members m JOIN app_accounts a ON a.id=m.acct_id "
            "WHERE m.conversation_id=? AND m.acct_id<>?", (cid, int(acct_id))).fetchone()
        other_row = dict(other) if other else None
        member = _conv_member(db, cid, acct_id)
        # last message
        last_msg = db.conn.execute(
            "SELECT * FROM direct_messages WHERE conversation_id=? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
        last = dict(last_msg) if last_msg else None
        # unread count
        last_read = int(member["last_read_id"]) if member else 0
        unread = db.conn.execute(
            "SELECT COUNT(*) FROM direct_messages WHERE conversation_id=? AND id>? AND sender_acct_id<>? AND deleted_at IS NULL",
            (cid, last_read, int(acct_id))).fetchone()[0]
        other_name = ""
        other_online = False
        other_last_seen = None
        if other_row:
            other_name = str(other_row.get("name") or "").strip() or str(other_row.get("username") or "").strip() or "Member"
            other_online = _is_online(other_row.get("last_seen")) if int(other_row.get("show_online") or 1) else False
            other_last_seen = other_row.get("last_seen") if int(other_row.get("show_last_active") or 1) else None
        out.append({
            "id": cid,
            "kind": r["kind"],
            "title": r["title"] or other_name,
            "updated_at": r["updated_at"],
            "other_user": {
                "id": int(other_row["id"]) if other_row else None,
                "username": other_row.get("username") if other_row else "",
                "display_name": other_name,
                "online": other_online,
                "last_seen": other_last_seen,
            } if other_row else None,
            "last_message": {
                "id": int(last["id"]),
                "text": last["text"],
                "sender_id": last["sender_acct_id"],
                "created_at": last["created_at"],
                "mine": int(last["sender_acct_id"]) == int(acct_id),
            } if last else None,
            "unread": int(unread or 0),
            "muted": bool(int(member["muted"]) if member else 0),
            "pinned": bool(int(member["pinned"]) if member else 0),
            "archived": bool(int(member["archived"]) if member else 0),
            "wallpaper": member["wallpaper"] if member else "",
            "theme": member["theme"] if member else "",
        })
    return out


def _get_conversations(handler, db, who):
    convs = _list_conversations(db, who)
    _respond(handler, 200, {"conversations": convs})


def _post_conversation(handler, db, who, body):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    other_id = body.get("user_id") or body.get("other_id")
    try:
        other_id = int(other_id)
    except (TypeError, ValueError):
        return _err(handler, 400, "invalid_user", "Pick a user.")
    if other_id == int(acct_id):
        return _err(handler, 400, "invalid_user", "Cannot message yourself.")
    other = accounts.get_account(db, other_id)
    if not other:
        return _err(handler, 404, "user_not_found", "User not found.")
    # privacy: allow_messages_from
    allow = str(other.get("allow_messages_from") or "everyone")
    if allow == "nobody":
        return _err(handler, 403, "messages_disabled", "This user does not accept messages.")
    cid = _get_or_create_conversation(db, acct_id, other_id)
    _respond(handler, 200, {"ok": True, "conversation_id": cid})


def _get_dm_messages(handler, db, who, conv_id):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    member = _conv_member(db, conv_id, acct_id)
    if not member:
        return _err(handler, 403, "not_a_member", "You are not in this conversation.")
    try:
        from urllib.parse import parse_qs, urlsplit
        qs = parse_qs(urlsplit(handler.path).query)
        after = (qs.get("after") or [""])[0].strip()
        after_id = int(after) if after.isdigit() else None
        limit = int((qs.get("limit") or ["50"])[0])
    except Exception:
        after_id = None
        limit = 50
    limit = max(1, min(100, limit))
    if after_id is not None:
        rows = db.conn.execute(
            "SELECT * FROM direct_messages WHERE conversation_id=? AND id>? ORDER BY id ASC LIMIT ?",
            (int(conv_id), after_id, limit)).fetchall()
    else:
        rows = db.conn.execute(
            "SELECT * FROM direct_messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?",
            (int(conv_id), limit)).fetchall()
        rows = list(reversed(rows))
    out = []
    for r in rows:
        r = dict(r)
        reactions = db.conn.execute(
            "SELECT emoji, acct_id FROM message_reactions WHERE message_id=?", (r["id"],)).fetchall()
        rx = {}
        for rr in reactions:
            rx.setdefault(rr["emoji"], []).append(int(rr["acct_id"]))
        deleted = bool(r["deleted_at"])
        out.append({
            "id": int(r["id"]),
            "conversation_id": int(r["conversation_id"]),
            "sender_id": r["sender_acct_id"],
            "text": "Message removed" if deleted else (r["text"] or ""),
            "kind": r["kind"],
            "created_at": r["created_at"],
            "deleted": deleted,
            "edited": bool(r["edited_at"]),
            "mine": int(r["sender_acct_id"]) == int(acct_id),
            "reply_to_id": r["reply_to_id"],
            "reactions": rx,
            "delivery_status": r["delivery_status"],
        })
    # latest id
    latest = db.conn.execute(
        "SELECT COALESCE(MAX(id),0) FROM direct_messages WHERE conversation_id=?", (int(conv_id),)).fetchone()[0]
    _respond(handler, 200, {"messages": out, "latest_id": int(latest or 0)})


def _post_dm_message(handler, db, who, conv_id, body):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    member = _conv_member(db, conv_id, acct_id)
    if not member:
        return _err(handler, 403, "not_a_member", "You are not in this conversation.")
    text = str(body.get("text") or "").strip()
    if not text:
        return _err(handler, 400, "empty_message", "Type a message first.")
    if len(text) > 4000:
        return _err(handler, 400, "message_too_long", "Message is too long.")
    reply_to = body.get("reply_to_id")
    try:
        reply_to = int(reply_to) if reply_to is not None else None
    except (TypeError, ValueError):
        reply_to = None
    now = _now()
    cur = db.conn.execute(
        "INSERT INTO direct_messages(conversation_id, sender_acct_id, text, kind, created_at, reply_to_id, delivery_status) VALUES (?,?,?,?,?,?,?)",
        (int(conv_id), int(acct_id), text, "text", now, reply_to, "sent"))
    mid = int(cur.lastrowid)
    db.conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, int(conv_id)))
    db.conn.commit()
    _respond(handler, 200, {"ok": True, "message": {
        "id": mid, "conversation_id": int(conv_id), "sender_id": int(acct_id),
        "text": text, "kind": "text", "created_at": now, "deleted": False,
        "edited": False, "mine": True, "reply_to_id": reply_to,
        "reactions": {}, "delivery_status": "sent",
    }})


def _post_dm_read(handler, db, who, conv_id, body):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    member = _conv_member(db, conv_id, acct_id)
    if not member:
        return _err(handler, 403, "not_a_member", "You are not in this conversation.")
    last_id = body.get("last_id")
    try:
        last_id = int(last_id) if last_id is not None else None
    except (TypeError, ValueError):
        last_id = None
    if last_id is None:
        row = db.conn.execute("SELECT COALESCE(MAX(id),0) FROM direct_messages WHERE conversation_id=?", (int(conv_id),)).fetchone()
        last_id = int(row[0]) if row else 0
    db.conn.execute(
        "UPDATE conversation_members SET last_read_id=MAX(last_read_id, ?) WHERE conversation_id=? AND acct_id=?",
        (last_id, int(conv_id), int(acct_id)))
    db.conn.commit()
    _respond(handler, 200, {"ok": True, "last_read_id": last_id})


def _post_conv_prefs(handler, db, who, conv_id, body):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    member = _conv_member(db, conv_id, acct_id)
    if not member:
        return _err(handler, 403, "not_a_member", "You are not in this conversation.")
    fields = []
    params = []
    for key, col in (("muted", "muted"), ("pinned", "pinned"), ("archived", "archived"), ("wallpaper", "wallpaper"), ("theme", "theme")):
        if key in body:
            val = body[key]
            if key in ("muted", "pinned", "archived"):
                val = 1 if val else 0
            fields.append(f"{col}=?")
            params.append(val)
    if fields:
        params += [int(conv_id), int(acct_id)]
        db.conn.execute(
            "UPDATE conversation_members SET " + ",".join(fields) + " WHERE conversation_id=? AND acct_id=?",
            params)
        db.conn.commit()
    _respond(handler, 200, {"ok": True})


def _post_dm_delete(handler, db, who, msg_id):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    row = db.conn.execute("SELECT * FROM direct_messages WHERE id=?", (int(msg_id),)).fetchone()
    if not row:
        return _err(handler, 404, "message_not_found", "Message not found.")
    row = dict(row)
    member = _conv_member(db, row["conversation_id"], acct_id)
    if not member:
        return _err(handler, 403, "not_a_member", "You are not in this conversation.")
    if int(row["sender_acct_id"]) != int(acct_id) and not who.get("admin"):
        return _err(handler, 403, "not_your_message", "Only the sender or admin can remove this message.")
    if row["deleted_at"]:
        _respond(handler, 200, {"ok": True})
        return
    db.conn.execute("UPDATE direct_messages SET deleted_at=? WHERE id=?", (_now(), int(msg_id)))
    db.conn.commit()
    _respond(handler, 200, {"ok": True})


def _get_community_feed(handler, db, who):
    try:
        from urllib.parse import parse_qs, urlsplit
        qs = parse_qs(urlsplit(handler.path).query)
        before = (qs.get("before") or [None])[0]
        limit = int((qs.get("limit") or ["30"])[0])
    except Exception:
        before = None
        limit = 30
    limit = max(1, min(50, limit))
    acct_id = who.get("acct_id")
    sql = "SELECT * FROM community_posts WHERE deleted_at IS NULL"
    params = []
    if before:
        try:
            sql += " AND id < ?"
            params.append(int(before))
        except Exception:
            pass
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    rows = db.conn.execute(sql, params).fetchall()
    posts = []
    for r in reversed(rows):
        pid = int(r["id"])
        like_count = db.conn.execute(
            "SELECT COUNT(*) FROM community_post_likes WHERE post_id=?", (pid,)).fetchone()[0]
        comment_count = db.conn.execute(
            "SELECT COUNT(*) FROM community_comments WHERE post_id=? AND deleted_at IS NULL", (pid,)).fetchone()[0]
        liked = False
        if acct_id:
            liked = db.conn.execute(
                "SELECT 1 FROM community_post_likes WHERE post_id=? AND acct_id=?", (pid, int(acct_id))).fetchone() is not None
        posts.append({
            "id": pid,
            "author_name": r["author_name"],
            "author_id": r["author_acct_id"],
            "text": r["text"],
            "created_at": r["created_at"],
            "like_count": int(like_count or 0),
            "comment_count": int(comment_count or 0),
            "liked": bool(liked),
        })
    _respond(handler, 200, {"posts": posts})


def _post_community_post(handler, db, who, body):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    text = str(body.get("text") or "").strip()
    if not text:
        return _err(handler, 400, "empty_post", "Write something first.")
    if len(text) > 2000:
        return _err(handler, 400, "post_too_long", "Post is too long.")
    media_id = _int_field(body, "media_id", 0) or 0
    if media_id:
        mrow = db.conn.execute("SELECT owner_acct_id FROM community_media WHERE id=?", (media_id,)).fetchone()
        if not mrow or mrow["owner_acct_id"] is None or int(mrow["owner_acct_id"]) != int(acct_id):
            return _err(handler, 400, "media_not_found", "Upload the photo first.")
    author = _community_author(who)
    cur = db.conn.execute(
        "INSERT INTO community_posts(author_acct_id, author_tg_id, author_name, text, created_at, media_id) VALUES (?,?,?,?,?,?)",
        (int(acct_id), who.get("tg_id"), author, text, _now(), media_id))
    db.conn.commit()
    _respond(handler, 200, {"ok": True, "id": int(cur.lastrowid)})


def _post_community_like(handler, db, who, post_id):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    row = db.conn.execute("SELECT id FROM community_posts WHERE id=? AND deleted_at IS NULL", (post_id,)).fetchone()
    if not row:
        return _err(handler, 404, "post_not_found", "Post not found.")
    existing = db.conn.execute(
        "SELECT 1 FROM community_post_likes WHERE post_id=? AND acct_id=?", (post_id, int(acct_id))).fetchone()
    if existing:
        db.conn.execute("DELETE FROM community_post_likes WHERE post_id=? AND acct_id=?", (post_id, int(acct_id)))
        liked = False
    else:
        db.conn.execute("INSERT INTO community_post_likes(post_id, acct_id, created_at) VALUES (?,?,?)",
                        (post_id, int(acct_id), _now()))
        liked = True
    db.conn.commit()
    count = db.conn.execute("SELECT COUNT(*) FROM community_post_likes WHERE post_id=?", (post_id,)).fetchone()[0]
    _respond(handler, 200, {"ok": True, "liked": liked, "like_count": int(count or 0)})


def _get_community_comments(handler, db, who, post_id):
    row = db.conn.execute("SELECT id FROM community_posts WHERE id=? AND deleted_at IS NULL", (post_id,)).fetchone()
    if not row:
        return _err(handler, 404, "post_not_found", "Post not found.")
    rows = db.conn.execute(
        "SELECT * FROM community_comments WHERE post_id=? AND deleted_at IS NULL ORDER BY id ASC", (post_id,)).fetchall()
    out = []
    for r in rows:
        out.append({
            "id": int(r["id"]),
            "author_name": r["author_name"],
            "author_id": r["author_acct_id"],
            "text": r["text"],
            "created_at": r["created_at"],
        })
    _respond(handler, 200, {"comments": out})


def _post_community_comment(handler, db, who, post_id, body):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    row = db.conn.execute("SELECT id FROM community_posts WHERE id=? AND deleted_at IS NULL", (post_id,)).fetchone()
    if not row:
        return _err(handler, 404, "post_not_found", "Post not found.")
    text = str(body.get("text") or "").strip()
    if not text:
        return _err(handler, 400, "empty_comment", "Write a comment first.")
    if len(text) > 1000:
        return _err(handler, 400, "comment_too_long", "Comment is too long.")
    author = _community_author(who)
    cur = db.conn.execute(
        "INSERT INTO community_comments(post_id, author_acct_id, author_tg_id, author_name, text, created_at) VALUES (?,?,?,?,?,?)",
        (post_id, int(acct_id), who.get("tg_id"), author, text, _now()))
    db.conn.commit()
    _respond(handler, 200, {"ok": True, "id": int(cur.lastrowid)})


# --------------------------------------------------------------------------- pulse media
MEDIA_MAX_BYTES = 5 * 1024 * 1024
MEDIA_MIMES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
}
MEDIA_DANGEROUS_EXT = (".exe", ".bat", ".cmd", ".sh", ".com", ".scr", ".apk", ".jar",
                       ".js", ".vbs", ".ps1", ".msi", ".dll", ".py", ".php")


def _media_dir():
    base = os.environ.get("DEIZZEN_MEDIA_DIR") or "/var/lib/deizzen-stack/media"
    try:
        os.makedirs(base, mode=0o750, exist_ok=True)
    except Exception:
        base = os.path.join(os.path.dirname(_db_default_dir()), "media")
        os.makedirs(base, mode=0o750, exist_ok=True)
    return base


def _db_default_dir():
    return os.path.dirname(_api_db_path())


def _api_db_path():
    try:
        return _api()._db_path if hasattr(_api(), "_db_path") else _db.DB().path
    except Exception:
        return "/var/lib/deizzen-stack/deizzen.db"


def _post_media(handler, db, who):
    """Raw upload: Content-Type is the MIME, body is the bytes. Returns media id."""
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    mime = (handler.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if mime not in MEDIA_MIMES:
        return _err(handler, 400, "media_type", "Only JPG, PNG, WebP, PDF or TXT files are allowed.")
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        length = 0
    if length <= 0:
        return _err(handler, 400, "media_empty", "The file is empty.")
    if length > MEDIA_MAX_BYTES:
        # Drain the body first so the client does not get a broken pipe mid-upload.
        try:
            remaining = length
            while remaining > 0:
                chunk = handler.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
        except Exception:
            pass
        return _err(handler, 400, "media_too_large", "Files can be at most 5 MB.")
    name = str(handler.headers.get("X-File-Name") or "").strip()
    if name:
        lower = name.lower()
        if lower.endswith(MEDIA_DANGEROUS_EXT):
            return _err(handler, 400, "media_type", "This file type is not allowed.")
        if any(c in lower for c in ("/", "\\", "..", "\x00")):
            name = name.replace("/", "_").replace("\\", "_").replace("..", "_")
    data = handler.rfile.read(min(length, MEDIA_MAX_BYTES))
    if len(data) != length:
        return _err(handler, 400, "media_read", "Upload was cut off. Try again.")
    import uuid
    media_id = 0
    dirpath = _media_dir()
    fname = f"{uuid.uuid4().hex}{MEDIA_MIMES[mime]}"
    fpath = os.path.join(dirpath, fname)
    with open(fpath, "wb") as f:
        f.write(data)
    try:
        os.chmod(fpath, 0o640)
    except Exception:
        pass
    cur = db.conn.execute(
        "INSERT INTO community_media(owner_acct_id, mime, bytes, path, created_at) VALUES (?,?,?,?,?)",
        (int(acct_id), mime, len(data), fpath, _now()))
    media_id = int(cur.lastrowid)
    db.conn.commit()
    _respond(handler, 200, {"ok": True, "media_id": media_id, "mime": mime})


def _get_media(handler, db, who, media_id):
    row = db.conn.execute("SELECT * FROM community_media WHERE id=?", (media_id,)).fetchone()
    if not row:
        return _err(handler, 404, "media_not_found")
    fpath = str(row["path"])
    if not os.path.isfile(fpath):
        return _err(handler, 404, "media_not_found")
    try:
        with open(fpath, "rb") as f:
            data = f.read()
    except Exception:
        return _err(handler, 500, "media_read")
    handler.send_response(200)
    handler.send_header("Content-Type", str(row["mime"]))
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "private, max-age=86400")
    handler.end_headers()
    handler.wfile.write(data)


def _pulse_post_public(db, r, acct_id):
    pid = int(r["id"])
    like_count = db.conn.execute(
        "SELECT COUNT(*) FROM community_post_likes WHERE post_id=?", (pid,)).fetchone()[0]
    comment_count = db.conn.execute(
        "SELECT COUNT(*) FROM community_comments WHERE post_id=? AND deleted_at IS NULL", (pid,)).fetchone()[0]
    liked = False
    if acct_id:
        liked = db.conn.execute(
            "SELECT 1 FROM community_post_likes WHERE post_id=? AND acct_id=?", (pid, int(acct_id))).fetchone() is not None
    author = r["author_acct_id"]
    out = {
        "id": pid,
        "author_name": r["author_name"],
        "author_id": author,
        "text": r["text"],
        "created_at": r["created_at"],
        "like_count": int(like_count or 0),
        "comment_count": int(comment_count or 0),
        "liked": bool(liked),
        "mine": bool(acct_id and author and int(author) == int(acct_id)),
    }
    media_id = int(r["media_id"] or 0) if r["media_id"] else 0
    if media_id:
        mrow = db.conn.execute("SELECT mime, bytes FROM community_media WHERE id=?", (media_id,)).fetchone()
        if mrow:
            out["media"] = {"id": media_id, "mime": mrow["mime"], "bytes": int(mrow["bytes"] or 0)}
    return out


def _get_pulse(handler, db, who):
    """Pulse feed: same data as community feed but with media and ownership."""
    try:
        from urllib.parse import parse_qs, urlsplit
        qs = parse_qs(urlsplit(handler.path).query)
        before = (qs.get("before") or [None])[0]
        limit = int((qs.get("limit") or ["30"])[0])
    except Exception:
        before = None
        limit = 30
    limit = max(1, min(50, limit))
    acct_id = who.get("acct_id")
    sql = "SELECT * FROM community_posts WHERE deleted_at IS NULL"
    params = []
    if before:
        try:
            sql += " AND id < ?"
            params.append(int(before))
        except Exception:
            pass
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    rows = db.conn.execute(sql, params).fetchall()
    posts = [_pulse_post_public(db, r, acct_id) for r in rows]
    _respond(handler, 200, {"posts": posts})


def _post_community_delete(handler, db, who, post_id):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    row = db.conn.execute("SELECT * FROM community_posts WHERE id=? AND deleted_at IS NULL", (post_id,)).fetchone()
    if not row:
        return _err(handler, 404, "post_not_found", "Post not found.")
    is_mine = row["author_acct_id"] is not None and int(row["author_acct_id"]) == int(acct_id)
    if not is_mine and not who.get("admin"):
        return _err(handler, 403, "not_your_post", "You can only delete your own posts.")
    db.conn.execute("UPDATE community_posts SET deleted_at=? WHERE id=?", (_now(), post_id))
    db.conn.commit()
    _respond(handler, 200, {"ok": True})


def _post_community_report(handler, db, who, post_id, body):
    acct_id = who.get("acct_id")
    if not acct_id:
        return _err(handler, 400, "app_account_required", "Log in again.")
    row = db.conn.execute("SELECT id FROM community_posts WHERE id=? AND deleted_at IS NULL", (post_id,)).fetchone()
    if not row:
        return _err(handler, 404, "post_not_found", "Post not found.")
    reason = str(body.get("reason") or "").strip()[:300]
    db.conn.execute(
        "INSERT OR IGNORE INTO community_post_reports(post_id, reporter_acct_id, reason, created_at) VALUES (?,?,?,?)",
        (post_id, int(acct_id), reason, _now()))
    db.conn.commit()
    _respond(handler, 200, {"ok": True})


def _admin_reports(handler, db, who):
    rows = db.conn.execute(
        "SELECT r.post_id, COUNT(*) AS reports, MAX(r.reason) AS last_reason, MAX(r.created_at) AS reported_at, "
        "p.author_name, p.text, p.media_id, p.created_at AS post_created_at, p.deleted_at "
        "FROM community_post_reports r JOIN community_posts p ON p.id=r.post_id "
        "WHERE r.status='open' GROUP BY r.post_id ORDER BY MAX(r.created_at) DESC LIMIT 100").fetchall()
    out = []
    for r in rows:
        out.append({
            "post_id": int(r["post_id"]), "reports": int(r["reports"]),
            "reason": r["last_reason"] or "", "reported_at": r["reported_at"],
            "author_name": r["author_name"], "text": r["text"],
            "media_id": int(r["media_id"] or 0), "created_at": r["post_created_at"],
            "deleted": r["deleted_at"] is not None,
        })
    _respond(handler, 200, {"reports": out})
