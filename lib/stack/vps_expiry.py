"""VPS expiry date, reminder rules and short texts for the admin bot."""
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone

from . import state as state_mod
from . import bot_store as bs

STATE_KEY = "VPS_EXPIRY"
REMIND_DAYS = (7, 3, 1, 0)
SNOOZE_HOURS = 6
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December")


def _now(now=None):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, str):
        parsed = parse_ts(now)
        return parsed or datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def parse_ts(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def _zone(tz_name):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tz_name or "Africa/Nairobi")
    except Exception:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo("Africa/Nairobi")
        except Exception:
            return timezone.utc


def today_local(tz_name="Africa/Nairobi", now=None):
    return _now(now).astimezone(_zone(tz_name)).date()


# ------------------------------------------------------------------ date values

def parse_iso(raw):
    """'YYYY-MM-DD' (or an ISO timestamp) -> date, or None."""
    text = str(raw or "").strip()[:10]
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def parse_dmy(text):
    """'DD/MM/YYYY' -> date, or None."""
    try:
        return datetime.strptime(str(text or "").strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def add_one_month(d):
    year, month = d.year, d.month + 1
    if month > 12:
        year, month = year + 1, 1
    day = min(d.day, monthrange(year, month)[1])
    return date(year, month, day)


def get_expiry():
    try:
        raw = state_mod.load().get(STATE_KEY, "") or ""
    except Exception:
        raw = ""
    d = parse_iso(raw)
    return d.isoformat() if d else ""


def set_expiry(iso_date):
    d = parse_iso(iso_date)
    if not d:
        raise ValueError("invalid VPS expiry date")
    data = state_mod.load()
    data[STATE_KEY] = d.isoformat()
    state_mod.save(data)
    return d.isoformat()


def clear_expiry():
    data = state_mod.load()
    if STATE_KEY in data:
        data.pop(STATE_KEY, None)
        state_mod.save(data)


def add_one_month_to_expiry(today=None):
    cur = parse_iso(get_expiry())
    base = cur or today or date.today()
    return set_expiry(add_one_month(base).isoformat())


def format_long(iso):
    d = parse_iso(iso)
    return f"{d.day} {MONTH_NAMES[d.month - 1]} {d.year}" if d else "—"


def format_short(iso):
    d = parse_iso(iso)
    return f"{d.day:02d} {MONTH_NAMES[d.month - 1][:3]} {d.year}" if d else "—"


def days_left(iso, today=None):
    d = parse_iso(iso)
    if not d:
        return None
    return (d - (today or date.today())).days


def days_left_text(days):
    if days is None:
        return "No date set"
    if days > 1:
        return f"{days} days left"
    if days == 1:
        return "1 day left"
    if days == 0:
        return "Expires today ⚠️"
    return f"Expired {-days} {'day' if days == -1 else 'days'} ago ⚠️"


# ------------------------------------------------------------------ reminder state

def _snoozed(db, now):
    until = parse_ts(bs.get_setting(db, "vps_snooze", "") or "")
    return bool(until and until > _now(now))


def snooze(db, hours=SNOOZE_HOURS, now=None):
    until = _now(now) + timedelta(hours=hours)
    bs.set_setting(db, "vps_snooze", until.strftime("%Y-%m-%dT%H:%M:%SZ"))
    return until


def reminder_due(db, iso, tz_name, now=None):
    """Return {'days', 'key', 'date'} when a 7/3/1/0 reminder should be sent."""
    d = parse_iso(iso)
    if not d:
        return None
    today = today_local(tz_name, now)
    left = (d - today).days
    if left not in REMIND_DAYS:
        return None
    key = f"vps_rem:{d.isoformat()}:{left}"
    if bs.get_setting(db, key, "") == "1":
        return None
    if _snoozed(db, now):
        return None
    return {"days": left, "key": key, "date": d.isoformat()}


def mark_reminded(db, key):
    bs.set_setting(db, key, "1")


def no_date_due(db, tz_name, now=None):
    today = today_local(tz_name, now)
    if bs.get_setting(db, "vps_nodate_day", "") == today.isoformat():
        return False
    if _snoozed(db, now):
        return False
    return True


def mark_nodate(db, tz_name, now=None):
    bs.set_setting(db, "vps_nodate_day", today_local(tz_name, now).isoformat())


# ------------------------------------------------------------------ facts for reminders

def paid_users(db, now=None):
    stamp = _now(now).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        return int(db.conn.execute(
            "SELECT COUNT(DISTINCT tg_id) FROM bot_paid_subs WHERE status='active' "
            "AND expires_at IS NOT NULL AND expires_at > ?", (stamp,)).fetchone()[0])
    except Exception:
        return 0


def last_backup_text(db, tz_name, now=None):
    import json
    from . import snapshot as sn
    raw = bs.get_setting(db, "backup_state", "") or ""
    try:
        st = json.loads(raw) if raw else {}
    except Exception:
        st = {}
    last = (st or {}).get("last_at") or ""
    if not last:
        return "💾 Last backup: never ⚠️"
    txt = sn.short_admin_time(last, tz_name, now=now)
    when = sn._dt(last)
    fresh = bool(when and (_now(now) - when) <= timedelta(hours=24))
    return f"💾 Last backup: {txt} {'✅' if fresh else '⚠️'}"


def grant_warning(db, expires_at, tz_name, now=None, days_pending=0):
    """Warning line when a paid plan ends after the VPS expiry date."""
    iso = get_expiry()
    d = parse_iso(iso)
    if not d:
        return ""
    exp = parse_ts(expires_at)
    if exp:
        exp_date = exp.astimezone(_zone(tz_name)).date()
    elif int(days_pending or 0) > 0:
        exp_date = today_local(tz_name, now) + timedelta(days=int(days_pending))
    else:
        return ""
    if exp_date <= d:
        return ""
    over = (exp_date - d).days
    return (f"⚠️ VPS expires {format_short(iso)} — this plan runs {over} "
            f"{'day' if over == 1 else 'days'} past it.")


# ------------------------------------------------------------------ texts

def screen_text(iso, tz_name="Africa/Nairobi", now=None):
    d = parse_iso(iso)
    if not d:
        return ("<b>🖥️ VPS EXPIRY</b>\n\n"
                "📅 Expires: Not set\n"
                "🔔 Reminders: ON\n\n"
                "Set the server expiry date so I can remind you 7, 3 and 1 day "
                "before, and on the day.")
    left = days_left(iso, today_local(tz_name, now))
    return ("<b>🖥️ VPS EXPIRY</b>\n"
            f"📅 Expires: {format_short(iso)}\n"
            f"⏳ {days_left_text(left)}\n"
            "🔔 Reminders: ON")


def reminder_text(iso, days, db, tz_name, now=None):
    if days > 1:
        title = f"⚠️ VPS EXPIRES IN {days} DAYS"
    elif days == 1:
        title = "⚠️ VPS EXPIRES IN 1 DAY"
    else:
        title = "⚠️ VPS EXPIRES TODAY"
    n = paid_users(db, now)
    if n:
        dep = (f"👥 {n} paid {'user depends' if n == 1 else 'users depend'} "
               "on this server.")
    else:
        dep = "👥 No paid users yet. Keep the server safe!"
    return (f"<b>{title}</b>\n"
            f"📅 {format_long(iso)}\n"
            f"{last_backup_text(db, tz_name, now)}\n"
            f"{dep}")


def nodate_text():
    return ("<b>🖥️ VPS EXPIRY DATE NOT SET</b>\n\n"
            "📅 Expires: Not set\n\n"
            "Tell me when this server expires so I can remind you "
            "7, 3 and 1 day before, and on the day.")
