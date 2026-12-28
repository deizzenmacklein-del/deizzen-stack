"""Paid subscription flow: plans, paid orders, subscriptions and reminders.

Everything is stored in the main SQLite database (tables are created by
migration 13 and also ensured on first use), so orders, subscriptions,
linked accounts, terms acceptance and sent reminders survive restarts and
are part of the normal backup and restore.

Payment messages are kept only in ``bot_paid_orders.message``. They are
never written to the operations log or printed.
"""
from datetime import datetime, timedelta, timezone
import re

from . import bot_store as bs

M_PESA_NUMBER = "0114489522"
CONTACT_HANDLE = "@deizzen"
CONTACT_TELEGRAM = "https://t.me/deizzen"
CONTACT_WHATSAPP = "https://wa.me/254114489522"
CONTACT_PHONE = "+254114489522"

XRAY_PROTOCOLS = ("trojan", "vless", "vmess")
XRAY_LABEL = {"trojan": "TROJAN", "vless": "VLESS", "vmess": "VMESS"}

PLAN_ORDER = ("st14", "st21", "fl31", "fl62", "fl93")

PLANS = {
    "st14": {"key": "st14", "group": "starter", "label": "2 Weeks",
             "days": 14, "amount": 250},
    "st21": {"key": "st21", "group": "starter", "label": "3 Weeks",
             "days": 21, "amount": 350},
    "fl31": {"key": "fl31", "group": "full", "label": "1 Month",
             "days": 31, "amount": 450},
    "fl62": {"key": "fl62", "group": "full", "label": "2 Months",
             "days": 62, "amount": 850},
    "fl93": {"key": "fl93", "group": "full", "label": "3 Months",
             "days": 93, "amount": 1200},
}

REMINDER_WINDOW_HOURS = 12


def plan(key):
    """Return a copy of one plan definition, or None."""
    item = PLANS.get(str(key or ""))
    return dict(item) if item else None


def includes(access, xray_proto=""):
    """Human text for the order summary: SSH, VLESS or SSH + VLESS."""
    access = str(access or "")
    proto = str(xray_proto or "")
    xray = XRAY_LABEL.get(proto, proto.upper())
    if access == "full":
        return f"SSH + {xray}" if xray else "SSH + Xray"
    if access == "ssh":
        return "SSH"
    if access == "xray":
        return xray or "Xray"
    return xray or "SSH"


def _now(now=None):
    if now is None:
        now = datetime.now(timezone.utc)
    if isinstance(now, str):
        return now
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt(value):
    try:
        return datetime.strptime(str(value)[:19], "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


# ------------------------------------------------------------------ schema

def ensure_tables(db):
    db.conn.executescript("""
        CREATE TABLE IF NOT EXISTS bot_paid_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tg_id INTEGER NOT NULL,
            plan_key TEXT NOT NULL,
            plan_label TEXT NOT NULL,
            days INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            access TEXT NOT NULL,
            xray_proto TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            code_norm TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            decided_at TEXT,
            granted_at TEXT,
            sub_id INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_paid_orders_tg ON bot_paid_orders(tg_id);
        CREATE INDEX IF NOT EXISTS idx_paid_orders_status ON bot_paid_orders(status);
        CREATE TABLE IF NOT EXISTS bot_paid_subs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tg_id INTEGER NOT NULL,
            order_id INTEGER,
            status TEXT NOT NULL DEFAULT 'active',
            plan_key TEXT NOT NULL DEFAULT '',
            plan_label TEXT NOT NULL DEFAULT '',
            days INTEGER NOT NULL DEFAULT 0,
            amount INTEGER NOT NULL DEFAULT 0,
            access TEXT NOT NULL DEFAULT 'ssh',
            xray_proto TEXT NOT NULL DEFAULT '',
            terms_accepted INTEGER NOT NULL DEFAULT 0,
            terms_accepted_at TEXT,
            days_pending INTEGER NOT NULL DEFAULT 0,
            started_at TEXT,
            expires_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_paid_subs_tg ON bot_paid_subs(tg_id);
        CREATE TABLE IF NOT EXISTS bot_paid_sub_accounts (
            account_id INTEGER PRIMARY KEY,
            sub_id INTEGER NOT NULL,
            tg_id INTEGER NOT NULL,
            kind TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_paid_sub_accounts_sub
            ON bot_paid_sub_accounts(sub_id);
        CREATE TABLE IF NOT EXISTS bot_paid_reminders (
            tg_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            expires_for TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            PRIMARY KEY (tg_id, kind, expires_for)
        );
    """)
    db.conn.commit()


# ------------------------------------------------------------------ orders

def extract_code(message):
    """Transaction code from a full M-Pesa message, or the message itself.

    M-Pesa confirmation messages start with a 10-character letter+digit
    code (for example QWE12ABC3D). If no such token exists, the normalised
    whole text is used so the same text cannot be submitted twice.
    """
    text = str(message or "").strip()
    for token in re.findall(r"[A-Za-z0-9]{8,12}", text):
        if re.search(r"[A-Za-z]", token) and re.search(r"\d", token):
            return token.upper()
    return re.sub(r"\s+", " ", text).upper()[:120]


def code_in_use(db, code_norm, exclude_id=None):
    ensure_tables(db)
    sql = ("SELECT id FROM bot_paid_orders WHERE code_norm=? "
           "AND status IN ('pending','granted')")
    params = [str(code_norm or "")]
    if exclude_id is not None:
        sql += " AND id!=?"
        params.append(int(exclude_id))
    return db.conn.execute(sql, params).fetchone() is not None


def get_order(db, order_id):
    ensure_tables(db)
    try:
        oid = int(order_id)
    except (TypeError, ValueError):
        return None
    row = db.conn.execute("SELECT * FROM bot_paid_orders WHERE id=?", (oid,)).fetchone()
    return dict(row) if row else None


def pending_order(db, tg_id):
    ensure_tables(db)
    row = db.conn.execute(
        "SELECT * FROM bot_paid_orders WHERE tg_id=? AND status='pending' "
        "ORDER BY id DESC", (int(tg_id),)).fetchone()
    return dict(row) if row else None


def latest_order(db, tg_id):
    ensure_tables(db)
    row = db.conn.execute(
        "SELECT * FROM bot_paid_orders WHERE tg_id=? ORDER BY id DESC LIMIT 1",
        (int(tg_id),)).fetchone()
    return dict(row) if row else None


def list_pending_orders(db):
    ensure_tables(db)
    return [dict(r) for r in db.conn.execute(
        "SELECT * FROM bot_paid_orders WHERE status='pending' ORDER BY id")]


def submit_order(db, tg_id, plan_key, access, xray_proto, message, now=None):
    """Create one pending paid order for a user.

    Returns ``(order, created, error)``. One pending order per user: a
    second submit returns the existing pending order. A transaction code
    already used by a pending or granted order is refused with
    ``error='code_used'``.
    """
    ensure_tables(db)
    p = plan(plan_key)
    if not p:
        return None, False, "invalid_plan"
    access = str(access or "")
    proto = str(xray_proto or "").lower()
    if p["group"] == "starter":
        if access not in ("ssh", "xray"):
            return None, False, "invalid_access"
        if access == "ssh":
            proto = ""
        elif proto not in XRAY_PROTOCOLS:
            return None, False, "invalid_proto"
    else:
        access = "full"
        if proto not in XRAY_PROTOCOLS:
            return None, False, "invalid_proto"
    text = str(message or "").strip()
    if not text:
        return None, False, "empty"
    existing = pending_order(db, tg_id)
    if existing:
        return existing, False, None
    code_norm = extract_code(text)
    if not code_norm:
        return None, False, "empty"
    if code_in_use(db, code_norm):
        return None, False, "code_used"
    ts = _now(now)
    cur = db.conn.execute(
        "INSERT INTO bot_paid_orders(tg_id,plan_key,plan_label,days,amount,access," 
        "xray_proto,message,code_norm,status,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,'pending',?)",
        (int(tg_id), p["key"], p["label"], int(p["days"]), int(p["amount"]),
         access, proto if access != "ssh" else "", text, code_norm, ts))
    db.conn.commit()
    return get_order(db, cur.lastrowid), True, None


def cancel_order(db, tg_id, order_id=None):
    """Cancel a pending order for this user (or the newest pending one)."""
    ensure_tables(db)
    row = get_order(db, order_id) if order_id is not None else pending_order(db, tg_id)
    if not row or int(row["tg_id"]) != int(tg_id) or row.get("status") != "pending":
        return None
    cur = db.conn.execute(
        "UPDATE bot_paid_orders SET status='cancelled', decided_at=? "
        "WHERE id=? AND status='pending'", (_now(), int(row["id"])))
    db.conn.commit()
    return get_order(db, row["id"]) if cur.rowcount == 1 else None


def reject_order(db, order_id, now=None):
    """Close a pending order as rejected. Returns the updated row or None."""
    ensure_tables(db)
    cur = db.conn.execute(
        "UPDATE bot_paid_orders SET status='rejected', decided_at=? "
        "WHERE id=? AND status='pending'", (_now(now), int(order_id)))
    db.conn.commit()
    if cur.rowcount != 1:
        return None
    return get_order(db, order_id)


def grant_order(db, order_id, now=None):
    """Confirm one pending order and apply its days.

    Atomic: the status guard makes a double tap grant only once. Returns
    ``{'order': ..., 'subscription': ...}`` or None when the order was
    already handled or is missing.
    """
    ensure_tables(db)
    row = get_order(db, order_id)
    if not row or row.get("status") != "pending":
        return None
    ts = _now(now)
    cur = db.conn.execute(
        "UPDATE bot_paid_orders SET status='granted', decided_at=?, granted_at=? "
        "WHERE id=? AND status='pending'", (ts, ts, int(row["id"])))
    if cur.rowcount != 1:
        db.conn.rollback()
        return None
    sub = _apply_grant(db, row, now=now)
    db.conn.execute("UPDATE bot_paid_orders SET sub_id=? WHERE id=?",
                    (sub["id"], int(row["id"])))
    db.conn.commit()
    result = {"order": get_order(db, row["id"]), "subscription": sub}
    try:
        from . import referrals as rf
        reward = rf.reward_on_grant(db, int(row["tg_id"]), int(row["id"]), now=now)
        if reward:
            result["reward"] = reward
    except Exception:
        pass
    return result


# ------------------------------------------------------------------ subscriptions

def get_subscription(db, tg_id):
    """Latest paid subscription for one user (active or expired), or None."""
    ensure_tables(db)
    row = db.conn.execute(
        "SELECT * FROM bot_paid_subs WHERE tg_id=? ORDER BY id DESC LIMIT 1",
        (int(tg_id),)).fetchone()
    return dict(row) if row else None


def get_subscription_by_id(db, sub_id):
    ensure_tables(db)
    try:
        sid = int(sub_id)
    except (TypeError, ValueError):
        return None
    row = db.conn.execute("SELECT * FROM bot_paid_subs WHERE id=?", (sid,)).fetchone()
    return dict(row) if row else None


def subscription_is_current(sub, now=None):
    """True while the subscription still gives access (or has not started)."""
    if not sub or sub.get("status") != "active":
        return False
    if not sub.get("expires_at"):
        return True
    return str(sub["expires_at"]) > _now(now)


def subscription_is_expired(sub, now=None):
    if not sub:
        return False
    if sub.get("status") == "expired":
        return True
    exp = sub.get("expires_at")
    return bool(exp) and str(exp) <= _now(now)


def days_left(sub, now=None):
    exp = _dt((sub or {}).get("expires_at"))
    if not exp:
        return int((sub or {}).get("days_pending") or (sub or {}).get("days") or 0)
    now_dt = datetime.strptime(_now(now), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    seconds = (exp - now_dt).total_seconds()
    if seconds <= 0:
        return 0
    return int((seconds + 86399) // 86400)


def set_terms_accepted(db, sub_id, accepted=True, now=None):
    ensure_tables(db)
    ts = _now(now)
    if accepted:
        db.conn.execute(
            "UPDATE bot_paid_subs SET terms_accepted=1, terms_accepted_at=?, "
            "updated_at=? WHERE id=?", (ts, ts, int(sub_id)))
    else:
        db.conn.execute(
            "UPDATE bot_paid_subs SET terms_accepted=0, terms_accepted_at=NULL, "
            "updated_at=? WHERE id=?", (ts, int(sub_id)))
    db.conn.commit()
    return get_subscription_by_id(db, sub_id)


def allowed_slots(sub):
    """How many SSH and Xray accounts one subscription allows."""
    sub = sub or {}
    access = sub.get("access") or "ssh"
    if access == "full":
        return {"ssh": 1, "xray": 1}
    if access == "xray":
        return {"ssh": 0, "xray": 1}
    return {"ssh": 1, "xray": 0}


def linked_accounts(db, sub_id):
    """Live accounts created under one subscription."""
    ensure_tables(db)
    rows = db.conn.execute(
        "SELECT a.*, s.kind AS sub_kind, s.sub_id AS sub_id "
        "FROM bot_paid_sub_accounts s JOIN accounts a ON a.id=s.account_id "
        "WHERE s.sub_id=? AND a.status!='deleted' ORDER BY a.id",
        (int(sub_id),)).fetchall()
    return [dict(r) for r in rows]


def account_kind(protocol):
    return "ssh" if str(protocol) == "ssh" else "xray"


def available_protocols(db, sub):
    """Account types still allowed under this subscription right now.

    SSH and Xray are separate slots. One Xray slot can be filled by any
    Xray type: Trojan, VLESS or VMess.
    """
    sub = sub or {}
    slots = allowed_slots(sub)
    accounts = linked_accounts(db, sub.get("id"))
    ssh_used = any(account_kind(a.get("protocol")) == "ssh" for a in accounts)
    xray_used = any(account_kind(a.get("protocol")) == "xray" for a in accounts)
    out = []
    if slots["ssh"] and not ssh_used:
        out.append("ssh")
    if slots["xray"] and not xray_used:
        out.extend(XRAY_PROTOCOLS)
    return out


def can_create_protocol(db, sub, protocol):
    protocol = str(protocol or "").lower()
    return protocol in available_protocols(db, sub)


def expiry_for_new_account(db, sub_id, now=None):
    """Expiry timestamp for the next account; starts the days on the first.

    Days start when the first account is created. A second account in the
    same subscription ends on the same date as the first.
    """
    ensure_tables(db)
    sub = get_subscription_by_id(db, sub_id)
    if not sub or sub.get("status") != "active":
        return None
    ts = _now(now)
    if sub.get("expires_at"):
        return sub["expires_at"] if str(sub["expires_at"]) > ts else None
    days = int(sub.get("days_pending") or sub.get("days") or 0)
    if days <= 0:
        return None
    now_dt = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    target = _now(now_dt + timedelta(days=days))
    db.conn.execute(
        "UPDATE bot_paid_subs SET started_at=?, expires_at=?, days_pending=0, "
        "status='active', updated_at=? WHERE id=?", (ts, target, ts, int(sub["id"])))
    db.conn.commit()
    return target


def link_account(db, account_id, sub_id, tg_id, protocol, now=None):
    """Remember which subscription created an account."""
    ensure_tables(db)
    db.conn.execute(
        "INSERT OR REPLACE INTO bot_paid_sub_accounts(account_id,sub_id,tg_id,kind,created_at) "
        "VALUES(?,?,?,?,?)",
        (int(account_id), int(sub_id), int(tg_id), account_kind(protocol), _now(now)))
    db.conn.commit()


def _reactivate_account(db, account, target, now_dt):
    """Extend one linked account to ``target`` and bring it back if expired."""
    from . import account_limits as al
    aid = int(account["id"])
    protocol = account["protocol"]
    username = account["username"]
    status = (account.get("status") or "active").lower()
    target_str = str(target)
    was_expired = status == "expired"
    if not was_expired:
        exp = account.get("expires_at")
        if exp and str(exp) <= _now(now_dt):
            was_expired = True
    new_status = status
    if was_expired or status == "expired":
        new_status = "active"
    db.conn.execute("UPDATE accounts SET expires_at=?, status=? WHERE id=?",
                    (target_str, new_status, aid))
    if new_status == "active":
        db.conn.execute("UPDATE protocol_credentials SET active=1 WHERE account_id=?", (aid,))
    db.conn.commit()
    if was_expired and new_status == "active":
        if protocol == "ssh":
            try:
                linux = al._linux_username(db, username) or username
                al._run(["chage", "-E", target_str[:10], linux])
                al._run(["usermod", "-U", linux])
            except Exception:
                pass
        else:
            try:
                al.set_xray_account_enabled(db, protocol, username, True)
            except Exception:
                pass
    return {"account_id": aid, "username": username, "protocol": protocol,
            "expires_at": target_str, "status": new_status}


def _apply_grant(db, order, now=None):
    """Create or extend the user's single paid subscription from one order."""
    ts = _now(now)
    now_dt = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    tg = int(order["tg_id"])
    days = int(order["days"])
    sub = get_subscription(db, tg)
    if sub is None:
        cur = db.conn.execute(
            "INSERT INTO bot_paid_subs(tg_id,order_id,status,plan_key,plan_label,days,"
            "amount,access,xray_proto,terms_accepted,days_pending,created_at,updated_at) "
            "VALUES(?,?,'active',?,?,?,?,?,?,0,?,?,?)",
            (tg, int(order["id"]), order["plan_key"], order["plan_label"], days,
             int(order["amount"]), order["access"], order.get("xray_proto") or "",
             days, ts, ts))
        sub_id = cur.lastrowid
        db.conn.commit()
        sub = get_subscription_by_id(db, sub_id)
    else:
        sub_id = int(sub["id"])
        accounts = linked_accounts(db, sub_id)
        old_exp = sub.get("expires_at")
        if not old_exp:
            # Days have not started yet (no account created): keep them pending.
            new_pending = int(sub.get("days_pending") or 0) + days
            db.conn.execute(
                "UPDATE bot_paid_subs SET order_id=?, status='active', plan_key=?, "
                "plan_label=?, days=?, amount=?, access=?, xray_proto=?, days_pending=?, "
                "updated_at=? WHERE id=?",
                (int(order["id"]), order["plan_key"], order["plan_label"], days,
                 int(order["amount"]), order["access"], order.get("xray_proto") or "",
                 new_pending, ts, sub_id))
            db.conn.commit()
        elif str(old_exp) > ts:
            # Early renewal: add the new days to the remaining days.
            old_dt = _dt(old_exp) or now_dt
            target = _now(old_dt + timedelta(days=days))
            db.conn.execute(
                "UPDATE bot_paid_subs SET order_id=?, status='active', plan_key=?, "
                "plan_label=?, days=?, amount=?, access=?, xray_proto=?, days_pending=0, "
                "expires_at=?, updated_at=? WHERE id=?",
                (int(order["id"]), order["plan_key"], order["plan_label"], days,
                 int(order["amount"]), order["access"], order.get("xray_proto") or "",
                 target, ts, sub_id))
            db.conn.commit()
            for acct in accounts:
                acct_target = target
                acct_exp = _dt(acct.get("expires_at"))
                if acct_exp and acct_exp > (_dt(target) or now_dt):
                    acct_target = _now(acct_exp)
                _reactivate_account(db, acct, acct_target, now_dt)
        else:
            # Renewal after expiry: reactivate the same accounts, no duplicates.
            if accounts:
                target = _now(now_dt + timedelta(days=days))
                db.conn.execute(
                    "UPDATE bot_paid_subs SET order_id=?, status='active', plan_key=?, "
                    "plan_label=?, days=?, amount=?, access=?, xray_proto=?, days_pending=0, "
                    "started_at=?, expires_at=?, updated_at=? WHERE id=?",
                    (int(order["id"]), order["plan_key"], order["plan_label"], days,
                     int(order["amount"]), order["access"], order.get("xray_proto") or "",
                     ts, target, ts, sub_id))
                db.conn.commit()
                for acct in accounts:
                    _reactivate_account(db, acct, target, now_dt)
            else:
                db.conn.execute(
                    "UPDATE bot_paid_subs SET order_id=?, status='active', plan_key=?, "
                    "plan_label=?, days=?, amount=?, access=?, xray_proto=?, days_pending=?, "
                    "expires_at=NULL, updated_at=? WHERE id=?",
                    (int(order["id"]), order["plan_key"], order["plan_label"], days,
                     int(order["amount"]), order["access"], order.get("xray_proto") or "",
                     days, ts, sub_id))
                db.conn.commit()
        sub = get_subscription_by_id(db, sub_id)
    # A paying user leaves the trial plan so trial limits no longer apply.
    standard = bs.get_plan(db, name="Standard")
    if standard:
        bs.set_user_plan(db, tg, standard["id"])
    bs.log_activity(db, f"tg:{tg}", "bot.paid_subscription", str(sub_id),
                    f"order={order['id']} plan={order['plan_key']} days={days}")
    return get_subscription_by_id(db, sub_id)


# ------------------------------------------------------------------ reminders

def reminder_sent(db, tg_id, kind, expires_for):
    ensure_tables(db)
    row = db.conn.execute(
        "SELECT 1 FROM bot_paid_reminders WHERE tg_id=? AND kind=? AND expires_for=?",
        (int(tg_id), str(kind), str(expires_for))).fetchone()
    return row is not None


def mark_reminder(db, tg_id, kind, expires_for, now=None):
    ensure_tables(db)
    db.conn.execute(
        "INSERT OR IGNORE INTO bot_paid_reminders(tg_id,kind,expires_for,sent_at) "
        "VALUES(?,?,?,?)",
        (int(tg_id), str(kind), str(expires_for), _now(now)))
    db.conn.commit()


def mark_subscription_expired(db, sub_id, now=None):
    ensure_tables(db)
    db.conn.execute(
        "UPDATE bot_paid_subs SET status='expired', updated_at=? "
        "WHERE id=? AND status='active'", (_now(now), int(sub_id)))
    db.conn.commit()


def reminder_candidates(db, now=None):
    """Active started subscriptions, soonest expiry first."""
    ensure_tables(db)
    ts = _now(now)
    rows = db.conn.execute(
        "SELECT * FROM bot_paid_subs WHERE status='active' "
        "AND expires_at IS NOT NULL AND expires_at != '' ORDER BY expires_at").fetchall()
    return [dict(r) for r in rows]


def reminder_kind(sub, now=None):
    """'expired', '12h' or None for one subscription at this moment."""
    exp = sub.get("expires_at")
    if not exp:
        return None
    ts = _now(now)
    if str(exp) <= ts:
        return "expired"
    exp_dt = _dt(exp)
    now_dt = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if exp_dt and exp_dt <= now_dt + timedelta(hours=REMINDER_WINDOW_HOURS):
        return "12h"
    return None
