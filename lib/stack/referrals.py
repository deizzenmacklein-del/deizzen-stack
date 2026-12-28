"""Referral programme for DEIZZEN.

A new user who starts the bot with /start ref_<tg> is linked to one
referrer. When that new user makes a first approved payment, the referrer
earns free days (default 3) once. Trials, self-invites and existing users
never earn days. Counts and rewards live in bot_referrals; no reward is
given twice for the same friend.
"""
import html
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from . import bot_store as bs

DEFAULT_DAYS = 3
MAX_DAYS = 30
SHARE_TEXT = "Join DEIZZEN for fast, private internet. Tap my invite link:"


def _now(now=None):
    if now is None:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(now, str):
        return now
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_tables(db):
    db.conn.execute(
        "CREATE TABLE IF NOT EXISTS bot_referrals ("
        "referred_tg INTEGER PRIMARY KEY, referrer_tg INTEGER NOT NULL, "
        "status TEXT NOT NULL DEFAULT 'invited', created_at TEXT NOT NULL, "
        "rewarded_at TEXT)")
    cols = {r[1] for r in db.conn.execute("PRAGMA table_info(bot_referrals)")}
    if "days" not in cols:
        db.conn.execute("ALTER TABLE bot_referrals ADD COLUMN days INTEGER NOT NULL DEFAULT 0")
    db.conn.execute("CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON bot_referrals(referrer_tg)")
    db.conn.commit()


def _get(db, key, default):
    try:
        val = bs.get_setting(db, key, default)
    except Exception:
        val = default
    return default if val is None else val


def is_on(db):
    return str(_get(db, "referral_on", "1")).strip() != "0"


def set_on(db, on):
    bs.set_setting(db, "referral_on", "1" if on else "0")


def reward_days(db):
    try:
        n = int(_get(db, "referral_days", DEFAULT_DAYS))
    except (TypeError, ValueError):
        n = DEFAULT_DAYS
    return min(MAX_DAYS, max(1, n))


def set_reward_days(db, days):
    days = int(days)
    if days < 1 or days > MAX_DAYS:
        raise ValueError("days must be 1 to 30")
    bs.set_setting(db, "referral_days", str(days))
    return days


# ------------------------------------------------------------------ links

def link_for(tg_id, bot_username=""):
    uname = (bot_username or "").strip().lstrip("@")
    return f"https://t.me/{uname}?start=ref_{int(tg_id)}"


def share_url(link):
    return ("https://t.me/share/url?url=" + quote(str(link), safe="")
            + "&text=" + quote(SHARE_TEXT, safe=""))


def welcome_reward(days):
    return f"🎉 You earned {int(days)} free days!"


# ------------------------------------------------------------------ capture + reward

def capture(db, referred_tg, referrer_raw, now=None, is_new=False):
    """Link a brand-new user to one referrer. Returns True when linked."""
    ensure_tables(db)
    if not is_new or not is_on(db):
        return False
    try:
        referred_tg = int(referred_tg)
        txt = str(referrer_raw or "").strip()
        if txt.lower().startswith("ref_"):
            txt = txt[4:]
        referrer_tg = int(txt)
    except (TypeError, ValueError):
        return False
    if referrer_tg <= 0 or referrer_tg == referred_tg:
        return False
    if not bs.get_user(db, referrer_tg):
        return False
    ts = _now(now)
    cur = db.conn.execute(
        "INSERT OR IGNORE INTO bot_referrals(referred_tg, referrer_tg, status, created_at, days) "
        "VALUES (?, ?, 'invited', ?, 0)", (referred_tg, referrer_tg, ts))
    if cur.rowcount != 1:
        db.conn.commit()
        return False
    db.conn.execute("UPDATE bot_users SET referred_by=? WHERE tg_id=?", (referrer_tg, referred_tg))
    db.conn.commit()
    try:
        bs.log_activity(db, f"tg:{referred_tg}", "bot.referral_invite", str(referrer_tg))
    except Exception:
        pass
    return True


def _apply_days(db, referrer_tg, days, ts):
    """Give free days to the referrer. Extends an active plan when possible."""
    from . import paid_flow as pf
    sub = pf.get_subscription(db, referrer_tg)
    if sub and pf.subscription_is_current(sub):
        sid = int(sub["id"])
        exp = sub.get("expires_at")
        if exp:
            try:
                base = datetime.strptime(str(exp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except ValueError:
                base = datetime.now(timezone.utc)
            new_exp = (base + timedelta(days=int(days))).strftime("%Y-%m-%dT%H:%M:%SZ")
            db.conn.execute("UPDATE bot_paid_subs SET expires_at=?, updated_at=? WHERE id=?",
                            (new_exp, ts, sid))
            db.conn.commit()
            from . import account_limits as al
            for acc in pf.linked_accounts(db, sid):
                try:
                    if acc.get("status") == "active":
                        al.adjust_expiry(db, acc["protocol"], acc["username"], int(days))
                except Exception:
                    pass
            return {"method": "extended", "sub_id": sid, "expires_at": new_exp}
        new_pending = int(sub.get("days_pending") or 0) + int(days)
        db.conn.execute("UPDATE bot_paid_subs SET days_pending=?, updated_at=? WHERE id=?",
                        (new_pending, ts, sid))
        db.conn.commit()
        return {"method": "pending", "sub_id": sid, "days_pending": new_pending}
    # No active paid plan: a bonus plan holds the days until the next account starts.
    db.conn.execute(
        "INSERT INTO bot_paid_subs(tg_id, order_id, status, plan_key, plan_label, days, amount, "
        "access, xray_proto, terms_accepted, days_pending, created_at, updated_at) "
        "VALUES (?, NULL, 'active', 'referral', 'Referral Bonus', ?, 0, 'ssh', '', 1, ?, ?, ?)",
        (int(referrer_tg), int(days), int(days), ts, ts))
    db.conn.commit()
    return {"method": "bonus_sub"}


def reward_on_grant(db, referred_tg, order_id=None, now=None):
    """Reward the referrer once after the referred user's first approved payment."""
    ensure_tables(db)
    if not is_on(db):
        return None
    try:
        referred_tg = int(referred_tg)
    except (TypeError, ValueError):
        return None
    if order_id is not None:
        row = db.conn.execute(
            "SELECT COUNT(*) FROM bot_paid_orders WHERE tg_id=? AND status='granted' AND id!=?",
            (referred_tg, int(order_id))).fetchone()
        if row and int(row[0]) > 0:
            return None
    ref = db.conn.execute(
        "SELECT * FROM bot_referrals WHERE referred_tg=? AND status='invited'",
        (referred_tg,)).fetchone()
    if not ref:
        return None
    referrer_tg = int(ref["referrer_tg"])
    if referrer_tg == referred_tg:
        return None
    days = reward_days(db)
    ts = _now(now)
    cur = db.conn.execute(
        "UPDATE bot_referrals SET status='rewarded', rewarded_at=?, days=? "
        "WHERE referred_tg=? AND status='invited'", (ts, days, referred_tg))
    if cur.rowcount != 1:
        db.conn.rollback()
        return None
    db.conn.commit()
    applied = _apply_days(db, referrer_tg, days, ts)
    try:
        bs.log_activity(db, f"tg:{referred_tg}", "bot.referral_reward", str(referrer_tg),
                        f"days={days} via={applied.get('method')} order={order_id}")
    except Exception:
        pass
    return {"referrer_tg": referrer_tg, "referred_tg": referred_tg, "days": days,
            "method": applied.get("method")}


# ------------------------------------------------------------------ stats

def user_stats(db, tg_id):
    ensure_tables(db)
    rows = db.conn.execute(
        "SELECT status, days FROM bot_referrals WHERE referrer_tg=?", (int(tg_id),)).fetchall()
    paid = [r for r in rows if r["status"] == "rewarded"]
    return {"invited": len(rows), "paid": len(paid),
            "days": sum(int(r["days"] or 0) for r in paid)}


def totals(db):
    ensure_tables(db)
    row = db.conn.execute(
        "SELECT COUNT(*) AS invited, "
        "SUM(CASE WHEN status='rewarded' THEN 1 ELSE 0 END) AS paid, "
        "SUM(CASE WHEN status='rewarded' THEN COALESCE(days,0) ELSE 0 END) AS days "
        "FROM bot_referrals").fetchone()
    return {"invited": int(row["invited"] or 0), "paid": int(row["paid"] or 0),
            "days": int(row["days"] or 0)}


def top_referrers(db, limit=10):
    ensure_tables(db)
    rows = db.conn.execute(
        "SELECT r.referrer_tg AS referrer_tg, COUNT(*) AS invited, "
        "SUM(CASE WHEN r.status='rewarded' THEN 1 ELSE 0 END) AS paid, "
        "SUM(CASE WHEN r.status='rewarded' THEN COALESCE(r.days,0) ELSE 0 END) AS days, "
        "u.first_name AS first_name, u.username AS username "
        "FROM bot_referrals r LEFT JOIN bot_users u ON u.tg_id = r.referrer_tg "
        "GROUP BY r.referrer_tg "
        "ORDER BY paid DESC, days DESC, invited DESC, r.referrer_tg ASC LIMIT ?",
        (int(limit),)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        name = (d.get("first_name") or "").strip()
        uname = (d.get("username") or "").strip()
        if not name and uname:
            name = "@" + uname
        d["name"] = name or f"User {d['referrer_tg']}"
        out.append(d)
    return out


# ------------------------------------------------------------------ texts

def invite_text(first_name, tg_id, bot_username, stats, days, on=True):
    name = html.escape((first_name or "there").strip() or "there")
    link = link_for(tg_id, bot_username)
    lines = ["<b>🎁 INVITE A FRIEND</b>", ""]
    if not on:
        lines += ["🔴 Referrals are paused right now. Your link works again when they are back on.", ""]
    lines += [
        f"Hey {name}! Get {int(days)} free days when your friend",
        "makes their first payment.",
        f"🔗 <code>{html.escape(link)}</code>",
        "",
        f"👥 Invited: {stats['invited']} | ✅ Paid: {stats['paid']}",
        f"🏆 Days earned: {stats['days']}",
    ]
    return "\n".join(lines)
