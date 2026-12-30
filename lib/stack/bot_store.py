"""Persistent storage for the multi-user Telegram bot (Phase 1+).

Tables (migration 11 in db.py):
  bot_users        one row per Telegram user who ever tapped /start
  bot_plans        named limit sets (Trial / Standard / custom)
  bot_ownership    account_id -> owning Telegram user (NULL owner = terminal)
  bot_notifications alerts shown on the Notifications screen
  bot_conversations per-chat wizard state (survives restarts)
  bot_settings     key/value (maintenance mode, etc.)
  bot_selections   admin request multi-select (persists across pages)

All functions take an open DB. Passwords and tokens are never stored
here; activity goes to the existing `operations` log.
"""
import json
from datetime import datetime, timezone

DEFAULT_PLANS = (
    # name, max_days, quota_gb, max_devices, speed_mbps (0=unlimited), max_accounts
    ("Trial", 2, 50, 50, 0, 2),
    ("Standard", 30, 50, 2, 0, 2),
)


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _table_columns(db, table):
    try:
        return {r[1] for r in db.conn.execute(f"PRAGMA table_info({table})")}
    except Exception:
        return set()


def ensure_bot_columns(db):
    """Add optional bot-only columns on older databases (no core migration)."""
    changed = False
    ucols = _table_columns(db, "bot_users")
    if ucols:
        for column, ddl in (
                ("timezone", "TEXT NOT NULL DEFAULT ''"),
                ("trial_granted", "INTEGER NOT NULL DEFAULT 0"),
                ("trial_ssh_used", "INTEGER NOT NULL DEFAULT 0"),
                ("trial_xray_used", "INTEGER NOT NULL DEFAULT 0"),
                ("trial_started_at", "TEXT"),
                ("trial_ends_at", "TEXT"),
                ("trial_ended", "INTEGER NOT NULL DEFAULT 0"),
                ("trial_end_notified", "INTEGER NOT NULL DEFAULT 0")):
            if column not in ucols:
                db.conn.execute(f"ALTER TABLE bot_users ADD COLUMN {column} {ddl}")
                changed = True
    if _table_columns(db, "bot_users"):
        db.conn.execute(
            "CREATE TABLE IF NOT EXISTS bot_trial_accounts ("
            "account_id INTEGER PRIMARY KEY, tg_id INTEGER NOT NULL, "
            "kind TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)")
        db.conn.execute(
            "CREATE TABLE IF NOT EXISTS bot_subscriptions ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER NOT NULL, "
            "status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL, "
            "decided_at TEXT)")
        db.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_bot_subs_tg ON bot_subscriptions(tg_id)")
    rcols = _table_columns(db, "bot_renewals")
    if rcols:
        if "message" not in rcols:
            db.conn.execute("ALTER TABLE bot_renewals ADD COLUMN message TEXT NOT NULL DEFAULT ''")
            changed = True
        if "granted_days" not in rcols:
            db.conn.execute("ALTER TABLE bot_renewals ADD COLUMN granted_days INTEGER")
            changed = True
        if "decision_reason" not in rcols:
            db.conn.execute("ALTER TABLE bot_renewals ADD COLUMN decision_reason TEXT NOT NULL DEFAULT ''")
            changed = True
    tcols = _table_columns(db, "bot_topups")
    if tcols:
        if "message" not in tcols:
            db.conn.execute("ALTER TABLE bot_topups ADD COLUMN message TEXT NOT NULL DEFAULT ''")
            changed = True
        if "granted_gb" not in tcols:
            db.conn.execute("ALTER TABLE bot_topups ADD COLUMN granted_gb REAL")
            changed = True
        if "decision_reason" not in tcols:
            db.conn.execute("ALTER TABLE bot_topups ADD COLUMN decision_reason TEXT NOT NULL DEFAULT ''")
            changed = True
    # Always commit: the new trial/subscription tables above may have been
    # created even when no column was added.
    db.conn.commit()


# ------------------------------------------------------------------ plans

def ensure_default_plans(db):
    for name, days, gb, devices, speed, accts in DEFAULT_PLANS:
        row = db.conn.execute("SELECT id FROM bot_plans WHERE name=?", (name,)).fetchone()
        if not row:
            db.conn.execute(
                "INSERT INTO bot_plans(name,max_days,quota_gb,max_devices,speed_mbps,max_accounts) "
                "VALUES(?,?,?,?,?,?)", (name, days, gb, devices, speed, accts))
        elif name == "Trial":
            # Old untouched Trial defaults capped choices at 1 GB / 1 device.
            old = db.conn.execute(
                "SELECT id FROM bot_plans WHERE name='Trial' AND max_days=2 "
                "AND quota_gb=1 AND max_devices=1 AND max_accounts=2").fetchone()
            if old:
                db.conn.execute(
                    "UPDATE bot_plans SET quota_gb=?, max_devices=? WHERE id=?",
                    (gb, devices, old["id"]))
    db.conn.commit()


def list_plans(db):
    ensure_default_plans(db)
    return [dict(r) for r in db.conn.execute("SELECT * FROM bot_plans ORDER BY id")]


def get_plan(db, plan_id=None, name=None):
    ensure_default_plans(db)
    if plan_id is not None:
        row = db.conn.execute("SELECT * FROM bot_plans WHERE id=?", (plan_id,)).fetchone()
    else:
        row = db.conn.execute("SELECT * FROM bot_plans WHERE name=?", (name or "Standard",)).fetchone()
    return dict(row) if row else None


def default_plan(db):
    return get_plan(db, name="Standard") or list_plans(db)[0]


def create_plan(db, name, max_days, quota_gb, max_devices, speed_mbps, max_accounts):
    db.conn.execute(
        "INSERT INTO bot_plans(name,max_days,quota_gb,max_devices,speed_mbps,max_accounts) "
        "VALUES(?,?,?,?,?,?)", (name, int(max_days), float(quota_gb), int(max_devices),
                                float(speed_mbps), int(max_accounts)))
    db.conn.commit()
    return get_plan(db, name=name)


def update_plan(db, plan_id, **fields):
    allowed = {"name", "max_days", "quota_gb", "max_devices", "speed_mbps", "max_accounts"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if updates:
        sets = ", ".join(f"{k}=?" for k in updates)
        db.conn.execute(f"UPDATE bot_plans SET {sets} WHERE id=?", (*updates.values(), plan_id))
        db.conn.commit()
    return get_plan(db, plan_id=plan_id)


# ------------------------------------------------------------------ users

def get_user(db, tg_id):
    ensure_bot_columns(db)
    row = db.conn.execute("SELECT * FROM bot_users WHERE tg_id=?", (int(tg_id),)).fetchone()
    return dict(row) if row else None


def get_user_timezone(db, tg_id):
    user = get_user(db, tg_id)
    return (user or {}).get("timezone") or ""


def set_user_timezone(db, tg_id, tz_name):
    ensure_bot_columns(db)
    db.conn.execute("UPDATE bot_users SET timezone=?, updated_at=? WHERE tg_id=?",
                    (str(tz_name or ""), _now(), int(tg_id)))
    db.conn.commit()
    return get_user(db, tg_id)


def upsert_user(db, tg_id, first_name="", username=""):
    """Create/refresh a bot user. New users start as 'new' (no request yet)."""
    existing = get_user(db, tg_id)
    if existing:
        if (existing.get("first_name") or "") != first_name or (existing.get("username") or "") != username:
            db.conn.execute("UPDATE bot_users SET first_name=?, username=? WHERE tg_id=?",
                            (first_name or existing.get("first_name") or "", username or "", int(tg_id)))
            db.conn.commit()
        return get_user(db, tg_id)
    plan = default_plan(db)
    db.conn.execute(
        "INSERT INTO bot_users(tg_id,first_name,username,status,plan_id,joined_at,updated_at) "
        "VALUES(?,?,?,'new',?,?,?)",
        (int(tg_id), first_name or "", username or "", plan["id"] if plan else None, _now(), _now()))
    db.conn.commit()
    return get_user(db, tg_id)


def set_user_status(db, tg_id, status):
    db.conn.execute("UPDATE bot_users SET status=?, updated_at=? WHERE tg_id=?",
                    (status, _now(), int(tg_id)))
    db.conn.commit()
    return get_user(db, tg_id)


def ensure_owner(db, tg_id, first_name="", username=""):
    """Create or repair the owner row so ADMIN_ID is never left as 'new'."""
    ensure_bot_columns(db)
    user = get_user(db, tg_id)
    if not user:
        user = upsert_user(db, tg_id, first_name or "Deizzen", username or "")
    sets, params = [], []
    if (user.get("status") or "") != "approved":
        sets.append("status='approved'")
    if first_name and not (user.get("first_name") or ""):
        sets.append("first_name=?")
        params.append(first_name)
    if username and not (user.get("username") or ""):
        sets.append("username=?")
        params.append(username)
    if sets:
        sets.append("updated_at=?")
        params.append(_now())
        params.append(int(tg_id))
        db.conn.execute(f"UPDATE bot_users SET {', '.join(sets)} WHERE tg_id=?", params)
        db.conn.commit()
        user = get_user(db, tg_id)
    return user


def request_access(db, tg_id):
    """Move a user to 'pending' (one pending request per user)."""
    user = get_user(db, tg_id)
    if not user or user["status"] == "pending":
        return user
    db.conn.execute(
        "UPDATE bot_users SET status='pending', requested_at=?, updated_at=? WHERE tg_id=?",
        (_now(), _now(), int(tg_id)))
    db.conn.commit()
    return get_user(db, tg_id)


def pending_users(db):
    return [dict(r) for r in db.conn.execute(
        "SELECT * FROM bot_users WHERE status='pending' ORDER BY requested_at, tg_id")]


def list_users(db, status=None, search=""):
    sql = "SELECT * FROM bot_users WHERE 1=1"
    params = []
    if status:
        sql += " AND status=?"
        params.append(status)
    if search:
        sql += " AND (first_name LIKE ? OR username LIKE ? OR CAST(tg_id AS TEXT) LIKE ?)"
        params += [f"%{search}%"] * 3
    sql += " ORDER BY joined_at, tg_id"
    return [dict(r) for r in db.conn.execute(sql, params)]


def user_counts(db):
    counts = {"total": 0, "active": 0, "suspended": 0, "blocked": 0, "inactive": 0, "pending": 0}
    for row in db.conn.execute("SELECT status, COUNT(*) c FROM bot_users GROUP BY status"):
        counts[row["status"]] = row["c"]
        counts["total"] += row["c"]
    # The sample shows four groups (active, suspended, blocked, inactive).
    # Pending/new/rejected users are counted as inactive so the groups add up.
    counts["inactive"] = counts["total"] - counts["active"] - counts["suspended"] - counts["blocked"]
    return counts


def set_user_plan(db, tg_id, plan_id):
    db.conn.execute("UPDATE bot_users SET plan_id=?, updated_at=? WHERE tg_id=?",
                    (int(plan_id), _now(), int(tg_id)))
    db.conn.commit()


# ------------------------------------------------------------------ ownership

def set_owner(db, account_id, tg_id):
    db.conn.execute(
        "INSERT OR REPLACE INTO bot_ownership(account_id,tg_id,created_at) VALUES(?,?,?)",
        (int(account_id), int(tg_id), _now()))
    db.conn.commit()


def owner_of(db, account_id):
    row = db.conn.execute("SELECT tg_id FROM bot_ownership WHERE account_id=?",
                          (int(account_id),)).fetchone()
    return row[0] if row else None


def user_account_ids(db, tg_id):
    return [r[0] for r in db.conn.execute(
        "SELECT account_id FROM bot_ownership WHERE tg_id=?", (int(tg_id),))]


def count_user_accounts(db, tg_id):
    row = db.conn.execute(
        "SELECT COUNT(*) FROM bot_ownership o JOIN accounts a ON a.id=o.account_id "
        "WHERE o.tg_id=? AND a.status!='deleted'", (int(tg_id),)).fetchone()
    return row[0] if row else 0


# ------------------------------------------------------------------ renewals

def create_renewal(db, tg_id, account_id, days=30, message=""):
    """One pending renewal per account; returns the row dict."""
    ensure_bot_columns(db)
    existing = db.conn.execute(
        "SELECT * FROM bot_renewals WHERE account_id=? AND status='pending'",
        (int(account_id),)).fetchone()
    if existing:
        return dict(existing)
    db.conn.execute(
        "INSERT INTO bot_renewals(tg_id,account_id,days,message,status,created_at) "
        "VALUES(?,?,?,?,'pending',?)",
        (int(tg_id), int(account_id), int(days), str(message or "")[:500], _now()))
    db.conn.commit()
    row = db.conn.execute("SELECT * FROM bot_renewals WHERE id=?",
                          (db.conn.execute("SELECT last_insert_rowid()").fetchone()[0],)).fetchone()
    return dict(row) if row else None


def pending_renewal(db, account_id):
    ensure_bot_columns(db)
    row = db.conn.execute(
        "SELECT * FROM bot_renewals WHERE account_id=? AND status='pending' ORDER BY id DESC",
        (int(account_id),)).fetchone()
    return dict(row) if row else None


def _renewal_select():
    return ("SELECT r.*, a.username, a.protocol, a.expires_at, a.quota_bytes, "
            "a.used_bytes, a.status AS account_status, a.device_limit "
            "FROM bot_renewals r JOIN accounts a ON a.id=r.account_id ")


def get_renewal(db, renewal_id):
    ensure_bot_columns(db)
    row = db.conn.execute(_renewal_select() + "WHERE r.id=?", (int(renewal_id),)).fetchone()
    return dict(row) if row else None


def list_pending_renewals(db):
    ensure_bot_columns(db)
    return [dict(r) for r in db.conn.execute(
        _renewal_select() + "WHERE r.status='pending' ORDER BY r.id")]


def set_renewal_days(db, renewal_id, days):
    ensure_bot_columns(db)
    db.conn.execute("UPDATE bot_renewals SET days=? WHERE id=? AND status='pending'",
                    (int(days), int(renewal_id)))
    db.conn.commit()
    return get_renewal(db, renewal_id)


def decide_renewal(db, renewal_id, approved, granted_days=None, reason=""):
    ensure_bot_columns(db)
    row = db.conn.execute("SELECT * FROM bot_renewals WHERE id=?", (int(renewal_id),)).fetchone()
    if not row:
        return None
    days = int(granted_days if granted_days is not None else row["days"])
    db.conn.execute(
        "UPDATE bot_renewals SET status=?, decided_at=?, granted_days=?, decision_reason=? WHERE id=?",
        ("approved" if approved else "declined", _now(),
         days if approved else None, str(reason or "")[:300], int(renewal_id)))
    db.conn.commit()
    row = db.conn.execute("SELECT * FROM bot_renewals WHERE id=?", (int(renewal_id),)).fetchone()
    return dict(row) if row else None


# ------------------------------------------------------------------ top-ups

def ensure_topup_table(db):
    """Create the bot_topups table on first use (no core DB migration needed)."""
    db.conn.execute(
        "CREATE TABLE IF NOT EXISTS bot_topups ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "tg_id INTEGER NOT NULL, "
        "account_id INTEGER NOT NULL, "
        "gb REAL NOT NULL DEFAULT 0, "
        "message TEXT NOT NULL DEFAULT '', "
        "granted_gb REAL, "
        "decision_reason TEXT NOT NULL DEFAULT '', "
        "status TEXT NOT NULL DEFAULT 'pending', "
        "created_at TEXT NOT NULL, "
        "decided_at TEXT, "
        "FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE)")
    db.conn.commit()
    ensure_bot_columns(db)


def create_topup(db, tg_id, account_id, gb, message=""):
    """One pending top-up per account; returns the row dict."""
    ensure_topup_table(db)
    existing = db.conn.execute(
        "SELECT * FROM bot_topups WHERE account_id=? AND status='pending'",
        (int(account_id),)).fetchone()
    if existing:
        return dict(existing)
    db.conn.execute(
        "INSERT INTO bot_topups(tg_id,account_id,gb,message,status,created_at) "
        "VALUES(?,?,?,?,'pending',?)",
        (int(tg_id), int(account_id), float(gb), str(message or "")[:500], _now()))
    db.conn.commit()
    row = db.conn.execute("SELECT * FROM bot_topups WHERE id=?",
                          (db.conn.execute("SELECT last_insert_rowid()").fetchone()[0],)).fetchone()
    return dict(row) if row else None


def pending_topup(db, account_id):
    ensure_topup_table(db)
    row = db.conn.execute(
        "SELECT * FROM bot_topups WHERE account_id=? AND status='pending' ORDER BY id DESC",
        (int(account_id),)).fetchone()
    return dict(row) if row else None


def _topup_select():
    return ("SELECT t.*, a.username, a.protocol, a.expires_at, a.quota_bytes, "
            "a.used_bytes, a.status AS account_status, a.device_limit "
            "FROM bot_topups t JOIN accounts a ON a.id=t.account_id ")


def get_topup(db, topup_id):
    ensure_topup_table(db)
    row = db.conn.execute(_topup_select() + "WHERE t.id=?", (int(topup_id),)).fetchone()
    return dict(row) if row else None


def list_pending_topups(db):
    ensure_topup_table(db)
    return [dict(r) for r in db.conn.execute(
        _topup_select() + "WHERE t.status='pending' ORDER BY t.id")]


def set_topup_gb(db, topup_id, gb):
    ensure_topup_table(db)
    db.conn.execute("UPDATE bot_topups SET gb=? WHERE id=? AND status='pending'",
                    (float(gb), int(topup_id)))
    db.conn.commit()
    return get_topup(db, topup_id)


def decide_topup(db, topup_id, approved, granted_gb=None, reason=""):
    ensure_topup_table(db)
    row = db.conn.execute("SELECT * FROM bot_topups WHERE id=?", (int(topup_id),)).fetchone()
    if not row:
        return None
    gb = float(granted_gb if granted_gb is not None else row["gb"])
    db.conn.execute(
        "UPDATE bot_topups SET status=?, decided_at=?, granted_gb=?, decision_reason=? WHERE id=?",
        ("approved" if approved else "declined", _now(),
         gb if approved else None, str(reason or "")[:300], int(topup_id)))
    db.conn.commit()
    row = db.conn.execute("SELECT * FROM bot_topups WHERE id=?", (int(topup_id),)).fetchone()
    return dict(row) if row else None


def user_accounts(db, tg_id):
    """The user's own live accounts (ownership rows only), newest first."""
    return [dict(r) for r in db.conn.execute(
        "SELECT a.* FROM bot_ownership o JOIN accounts a ON a.id=o.account_id "
        "WHERE o.tg_id=? AND a.status!='deleted' ORDER BY a.id DESC", (int(tg_id),))]


# ------------------------------------------------------------------ trials

def grant_trial(db, tg_id):
    """Give the one-time trial entitlement to a newly approved user.

    Existing approved users are never passed here. A Telegram ID can get
    the trial only once, even after deleting accounts or re-requesting.
    Returns True only when the trial was granted by this call.
    """
    ensure_bot_columns(db)
    user = get_user(db, tg_id)
    if not user or int(user.get("trial_granted") or 0):
        return False
    trial_plan = get_plan(db, name="Trial") or default_plan(db)
    db.conn.execute(
        "UPDATE bot_users SET trial_granted=1, trial_ssh_used=0, trial_xray_used=0, "
        "trial_started_at=NULL, trial_ends_at=NULL, trial_ended=0, "
        "trial_end_notified=0, plan_id=?, updated_at=? WHERE tg_id=?",
        (trial_plan["id"] if trial_plan else None, _now(), int(tg_id)))
    db.conn.commit()
    return True


def trial_state(db, tg_id):
    ensure_bot_columns(db)
    user = get_user(db, tg_id) or {}
    return {
        "granted": bool(user.get("trial_granted")),
        "ssh_used": bool(user.get("trial_ssh_used")),
        "xray_used": bool(user.get("trial_xray_used")),
        "started_at": user.get("trial_started_at") or "",
        "ends_at": user.get("trial_ends_at") or "",
        "ended": bool(user.get("trial_ended")),
        "end_notified": bool(user.get("trial_end_notified")),
    }


def start_trial_clock(db, tg_id, now_iso, ends_at_iso):
    ensure_bot_columns(db)
    user = get_user(db, tg_id) or {}
    if user.get("trial_started_at"):
        return user.get("trial_ends_at") or ends_at_iso
    db.conn.execute(
        "UPDATE bot_users SET trial_started_at=?, trial_ends_at=?, updated_at=? WHERE tg_id=?",
        (now_iso, ends_at_iso, _now(), int(tg_id)))
    db.conn.commit()
    return ends_at_iso


def trial_use_slot(db, tg_id, kind, account_id):
    """Mark one trial slot used and remember the account for trial expiry."""
    ensure_bot_columns(db)
    col = "trial_ssh_used" if kind == "ssh" else "trial_xray_used"
    db.conn.execute(
        f"UPDATE bot_users SET {col}=1, updated_at=? WHERE tg_id=?",
        (_now(), int(tg_id)))
    db.conn.execute(
        "INSERT OR REPLACE INTO bot_trial_accounts(account_id,tg_id,kind,created_at) "
        "VALUES(?,?,?,?)", (int(account_id), int(tg_id), kind, _now()))
    db.conn.commit()


def trial_accounts(db, tg_id):
    ensure_bot_columns(db)
    return [dict(r) for r in db.conn.execute(
        "SELECT a.*, t.kind AS trial_kind FROM bot_trial_accounts t "
        "JOIN accounts a ON a.id=t.account_id WHERE t.tg_id=? ORDER BY a.id",
        (int(tg_id),))]


def due_trial_ends(db, now_iso):
    ensure_bot_columns(db)
    return [dict(r) for r in db.conn.execute(
        "SELECT * FROM bot_users WHERE trial_granted=1 AND trial_ended=0 "
        "AND trial_ends_at IS NOT NULL AND trial_ends_at != '' "
        "AND trial_ends_at <= ? ORDER BY tg_id", (now_iso,))]


def users_needing_trial_reminder(db, now_iso, until_iso):
    ensure_bot_columns(db)
    return [dict(r) for r in db.conn.execute(
        "SELECT * FROM bot_users WHERE trial_granted=1 AND trial_ended=0 "
        "AND trial_ends_at IS NOT NULL AND trial_ends_at > ? "
        "AND trial_ends_at <= ? ORDER BY tg_id", (now_iso, until_iso))]


def mark_trial_ended(db, tg_id):
    ensure_bot_columns(db)
    db.conn.execute(
        "UPDATE bot_users SET trial_ended=1, updated_at=? WHERE tg_id=?",
        (_now(), int(tg_id)))
    db.conn.commit()


def mark_trial_end_notified(db, tg_id):
    ensure_bot_columns(db)
    db.conn.execute(
        "UPDATE bot_users SET trial_end_notified=1, updated_at=? WHERE tg_id=?",
        (_now(), int(tg_id)))
    db.conn.commit()


def users_pending_trial_end_notice(db):
    ensure_bot_columns(db)
    return [dict(r) for r in db.conn.execute(
        "SELECT * FROM bot_users WHERE trial_granted=1 AND trial_ended=1 "
        "AND trial_end_notified=0 ORDER BY tg_id")]


# ------------------------------------------------------------------ subscriptions

def ensure_subscription_table(db):
    ensure_bot_columns(db)


def pending_subscription(db, tg_id):
    ensure_subscription_table(db)
    row = db.conn.execute(
        "SELECT * FROM bot_subscriptions WHERE tg_id=? AND status='pending' ORDER BY id DESC",
        (int(tg_id),)).fetchone()
    return dict(row) if row else None


def create_subscription(db, tg_id):
    ensure_subscription_table(db)
    existing = pending_subscription(db, tg_id)
    if existing:
        return existing
    db.conn.execute(
        "INSERT INTO bot_subscriptions(tg_id,status,created_at) VALUES(?, 'pending', ?)",
        (int(tg_id), _now()))
    db.conn.commit()
    row = db.conn.execute("SELECT * FROM bot_subscriptions WHERE id=?",
                          (db.conn.execute("SELECT last_insert_rowid()").fetchone()[0],)).fetchone()
    return dict(row) if row else None


def get_subscription(db, sub_id):
    ensure_subscription_table(db)
    row = db.conn.execute("SELECT * FROM bot_subscriptions WHERE id=?", (int(sub_id),)).fetchone()
    return dict(row) if row else None


def list_pending_subscriptions(db):
    ensure_subscription_table(db)
    return [dict(r) for r in db.conn.execute(
        "SELECT * FROM bot_subscriptions WHERE status='pending' ORDER BY id")]


def decide_subscription(db, sub_id, approved):
    ensure_subscription_table(db)
    row = get_subscription(db, sub_id)
    if not row:
        return None
    db.conn.execute(
        "UPDATE bot_subscriptions SET status=?, decided_at=? WHERE id=?",
        ("approved" if approved else "declined", _now(), int(sub_id)))
    db.conn.commit()
    return get_subscription(db, sub_id)


# ------------------------------------------------------------------ notifications
def notify(db, tg_id, kind, text):
    db.conn.execute(
        "INSERT INTO bot_notifications(tg_id,kind,text,created_at,seen) VALUES(?,?,?,?,0)",
        (int(tg_id), kind, text, _now()))
    db.conn.commit()
    # Phone push for app accounts linked to this Telegram ID. Never raises.
    try:
        from stack import app_push
        app_push.push_for_tg(db, int(tg_id), kind, text)
    except Exception:
        pass


def has_notification(db, tg_id, kind):
    row = db.conn.execute(
        "SELECT 1 FROM bot_notifications WHERE tg_id=? AND kind=? LIMIT 1",
        (int(tg_id), str(kind))).fetchone()
    return row is not None


def notify_once(db, tg_id, kind, text):
    """Store a notification at most once for each (user, kind) pair."""
    if has_notification(db, tg_id, kind):
        return False
    notify(db, tg_id, kind, text)
    return True


def recent_notifications(db, tg_id, limit=20):
    return [dict(r) for r in db.conn.execute(
        "SELECT * FROM bot_notifications WHERE tg_id=? ORDER BY id DESC LIMIT ?",
        (int(tg_id), int(limit)))]


def unread_count(db, tg_id):
    row = db.conn.execute(
        "SELECT COUNT(*) FROM bot_notifications WHERE tg_id=? AND seen=0", (int(tg_id),)).fetchone()
    return row[0] if row else 0


def mark_notifications_seen(db, tg_id):
    db.conn.execute("UPDATE bot_notifications SET seen=1 WHERE tg_id=? AND seen=0", (int(tg_id),))
    db.conn.commit()


# ------------------------------------------------------------------ conversations

def save_conversation(db, chat_id, state):
    db.conn.execute(
        "INSERT OR REPLACE INTO bot_conversations(chat_id,state_json,updated_at) VALUES(?,?,?)",
        (int(chat_id), json.dumps(state), _now()))
    db.conn.commit()


def load_conversation(db, chat_id):
    row = db.conn.execute("SELECT state_json FROM bot_conversations WHERE chat_id=?",
                          (int(chat_id),)).fetchone()
    if not row:
        return None
    try:
        return json.loads(row[0])
    except (ValueError, TypeError):
        return None


def clear_conversation(db, chat_id):
    db.conn.execute("DELETE FROM bot_conversations WHERE chat_id=?", (int(chat_id),))
    db.conn.commit()


# ------------------------------------------------------------------ settings / selections

def get_setting(db, key, default=None):
    row = db.conn.execute("SELECT value FROM bot_settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def set_setting(db, key, value):
    db.conn.execute("INSERT OR REPLACE INTO bot_settings(key,value) VALUES(?,?)", (key, str(value)))
    db.conn.commit()


def maintenance_on(db):
    return get_setting(db, "maintenance", "0") == "1"


def get_selections(db, tg_id):
    row = db.conn.execute("SELECT tg_ids_json FROM bot_selections WHERE tg_id=?",
                          (int(tg_id),)).fetchone()
    if not row:
        return []
    try:
        return [int(x) for x in json.loads(row[0])]
    except (ValueError, TypeError):
        return []


def set_selections(db, tg_id, tg_ids):
    db.conn.execute(
        "INSERT OR REPLACE INTO bot_selections(tg_id,tg_ids_json,updated_at) VALUES(?,?,?)",
        (int(tg_id), json.dumps([int(x) for x in tg_ids]), _now()))
    db.conn.commit()


def clear_selections(db, tg_id):
    db.conn.execute("DELETE FROM bot_selections WHERE tg_id=?", (int(tg_id),))
    db.conn.commit()


def log_activity(db, actor, action, target=None, detail=None):
    """Activity log via the existing operations table. Never log secrets."""
    try:
        db.log_operation(actor, action, target, "ok", detail)
    except Exception:
        pass
