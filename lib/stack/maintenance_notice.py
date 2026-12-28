"""Maintenance notices: compose, preview, send now or schedule, report, back-online.

Every delivery is recorded per recipient in bot_maintenance_deliveries so a
scheduled notice (or a retry after a restart) never messages the same user
twice. Telegram rate limits (retry_after) are respected with a short sleep
and a retry of the same message.
"""
import time
from datetime import datetime, timedelta, timezone

MAX_MINUTES = 720
MIN_MINUTES = 1
PACING_SECONDS = 0.05
MAX_RETRIES = 3
RETRY_CAP_SECONDS = 120.0

BACK_TEXT = ("✅ We're Back Online!\n\n"
             "Everything is working normally again. Thank you for your patience 🙏")


def _now(now=None):
    if now is None:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(now, str):
        return now
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(ts):
    try:
        return datetime.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def ensure_tables(db):
    db.conn.execute(
        "CREATE TABLE IF NOT EXISTS bot_maintenance_deliveries ("
        "notice_id INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT 'notice', "
        "tg_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT '', "
        "detail TEXT NOT NULL DEFAULT '', sent_at TEXT, "
        "PRIMARY KEY (notice_id, kind, tg_id))")
    cols = [r[1] for r in db.conn.execute("PRAGMA table_info(bot_maintenance_notices)")]
    if cols and "auto_maint" not in cols:
        db.conn.execute(
            "ALTER TABLE bot_maintenance_notices "
            "ADD COLUMN auto_maint INTEGER NOT NULL DEFAULT 0")
    db.conn.commit()


# ------------------------------------------------------------------ texts

def duration_label(minutes):
    m = int(minutes)
    return f"{m} minute" + ("" if m == 1 else "s")


def notice_text(duration_min, start_hhmm=None):
    dur = duration_label(duration_min)
    if start_hhmm:
        return (f"🛠️ Scheduled maintenance at {start_hhmm},\n"
                f"for about {dur}. Your connection\n"
                f"may drop. Thank you for your patience 🙏")
    return (f"🛠️ Maintenance starts now,\n"
            f"for about {dur}. Your connection\n"
            f"may drop. Thank you for your patience 🙏")


def audience_label(audience):
    return "Active Only" if audience == "active" else "Everyone"


# ------------------------------------------------------------------ time helpers

def next_start(now_utc, hhmm, tz_name="Africa/Nairobi"):
    """Next local occurrence of HH:MM in the admin's time zone.

    Returns ``(start_at_utc_iso, 'HH:MM')``.
    """
    from .telegram_bot import _tz  # lazy: avoid import cycle at module load
    m = str(hhmm or "").strip()
    parts = m.split(":")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("time must be HH:MM")
    tz = _tz(tz_name)
    local_now = now_utc.astimezone(tz)
    candidate = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= local_now:
        candidate = candidate + timedelta(days=1)
    start_utc = candidate.astimezone(timezone.utc)
    return start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), candidate.strftime("%H:%M")


def local_hhmm(start_at, tz_name="Africa/Nairobi"):
    from .telegram_bot import _tz
    dt = _parse(start_at)
    if dt is None:
        return ""
    return dt.astimezone(_tz(tz_name)).strftime("%H:%M")


def format_when(start_at, tz_name="Africa/Nairobi", now=None):
    """Readable local label: 'today, 22:00', 'tomorrow, 22:00' or '28 Dec, 22:00'."""
    from .telegram_bot import _tz
    dt = _parse(start_at)
    if dt is None:
        return str(start_at or "")
    tz = _tz(tz_name)
    local = dt.astimezone(tz)
    now_dt = now if isinstance(now, datetime) else datetime.now(timezone.utc)
    today = now_dt.astimezone(tz).date()
    if local.date() == today:
        return "today, " + local.strftime("%H:%M")
    if local.date() == today + timedelta(days=1):
        return "tomorrow, " + local.strftime("%H:%M")
    return local.strftime("%d %b, %H:%M")


# ------------------------------------------------------------------ storage

def create_notice(db, audience, start_at, duration_min, message, now=None, auto_maint=False):
    """Store a pending notice (awaiting admin confirmation). Returns its id.

    ``auto_maint`` marks a maintenance start notice: when it is sent, the
    bot turns maintenance ON so users are told before anything is paused.
    """
    ensure_tables(db)
    ts = _now(now)
    cur = db.conn.execute(
        "INSERT INTO bot_maintenance_notices(audience, start_at, duration_min, message, "
        "status, created_at, sent, failed, back_sent, auto_maint) "
        "VALUES (?,?,?,?, 'pending', ?, 0, 0, 0, ?)",
        (audience, _now(start_at), int(duration_min), message, ts,
         1 if auto_maint else 0))
    db.conn.commit()
    return cur.lastrowid


def recent_notices(db, limit=5):
    """Newest notices first for the maintenance history screen."""
    ensure_tables(db)
    rows = db.conn.execute(
        "SELECT * FROM bot_maintenance_notices ORDER BY id DESC LIMIT ?",
        (max(1, int(limit)),)).fetchall()
    return [dict(r) for r in rows]


def get_notice(db, notice_id):
    ensure_tables(db)
    try:
        nid = int(notice_id)
    except (TypeError, ValueError):
        return None
    row = db.conn.execute("SELECT * FROM bot_maintenance_notices WHERE id=?", (nid,)).fetchone()
    return dict(row) if row else None


def claim(db, notice_id, from_status, to_status):
    """Atomic status move. True only for the caller that wins the move."""
    ensure_tables(db)
    cur = db.conn.execute(
        "UPDATE bot_maintenance_notices SET status=? WHERE id=? AND status=?",
        (to_status, int(notice_id), from_status))
    db.conn.commit()
    return cur.rowcount == 1


def cancel_notice(db, notice_id):
    """Cancel a pending preview or a scheduled notice. Returns True when cancelled."""
    ensure_tables(db)
    cur = db.conn.execute(
        "UPDATE bot_maintenance_notices SET status='cancelled' "
        "WHERE id=? AND status IN ('pending', 'scheduled')", (int(notice_id),))
    db.conn.commit()
    return cur.rowcount == 1


def scheduled_notices(db):
    ensure_tables(db)
    rows = db.conn.execute(
        "SELECT * FROM bot_maintenance_notices WHERE status='scheduled' "
        "ORDER BY start_at, id").fetchall()
    return [dict(r) for r in rows]


def due_notices(db, now=None):
    ensure_tables(db)
    ts = _now(now)
    rows = db.conn.execute(
        "SELECT * FROM bot_maintenance_notices WHERE status='scheduled' AND start_at <= ? "
        "ORDER BY start_at, id", (ts,)).fetchall()
    return [dict(r) for r in rows]


def interrupted_sends(db):
    ensure_tables(db)
    rows = db.conn.execute(
        "SELECT * FROM bot_maintenance_notices WHERE status='sending' ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def latest_scheduled_auto(db):
    """Earliest scheduled notice that will turn maintenance ON."""
    ensure_tables(db)
    row = db.conn.execute(
        "SELECT * FROM bot_maintenance_notices WHERE status='scheduled' "
        "AND auto_maint=1 ORDER BY start_at, id LIMIT 1").fetchone()
    return dict(row) if row else None


def latest_sent_without_back(db):
    ensure_tables(db)
    row = db.conn.execute(
        "SELECT * FROM bot_maintenance_notices WHERE status='sent' AND back_sent=0 "
        "AND sent > 0 ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def mark_back_done(db, notice_id):
    """Mark a sent notice as having its back-online message handled."""
    ensure_tables(db)
    db.conn.execute(
        "UPDATE bot_maintenance_notices SET back_sent=2 WHERE id=? AND status='sent'",
        (int(notice_id),))
    db.conn.commit()


def claim_back(db, notice_id):
    """Atomic claim of the back-online message. True for the caller that wins."""
    ensure_tables(db)
    cur = db.conn.execute(
        "UPDATE bot_maintenance_notices SET back_sent=1 "
        "WHERE id=? AND status='sent' AND back_sent=0", (int(notice_id),))
    db.conn.commit()
    return cur.rowcount == 1


def back_already_sent(db, notice_id):
    row = get_notice(db, notice_id)
    return bool(row and int(row.get("back_sent") or 0) >= 2)


# ------------------------------------------------------------------ delivery

def _try_send(tg_id, text, send_fn, sleep_fn=None, max_retries=MAX_RETRIES,
              retry_cap=RETRY_CAP_SECONDS):
    """Send one message, honouring Telegram retry_after. Returns (ok, detail)."""
    attempt = 0
    while True:
        attempt += 1
        try:
            send_fn(tg_id, text)
            return True, ""
        except Exception as exc:
            retry_after = getattr(exc, "retry_after", None)
            if retry_after and attempt < max_retries:
                wait = min(float(retry_after), float(retry_cap))
                if sleep_fn is not None:
                    try:
                        sleep_fn(wait)
                    except Exception:
                        pass
                continue
            return False, str(exc)[:200]


def deliver(db, notice_id, send_fn, recipients, sleep_fn=None, now=None,
            kind="notice", text=None, pace=PACING_SECONDS, max_retries=MAX_RETRIES):
    """Send a notice (or its back-online message) to recipients without duplicates.

    ``recipients`` is an iterable of Telegram IDs. Each attempt is recorded in
    bot_maintenance_deliveries; recipients that already have a row for this
    notice and kind are skipped, so retries and restarts never double-send.
    Returns ``{'sent': int, 'failed': int, 'processed': int}`` or None when the
    notice is not in a sendable state.
    """
    ensure_tables(db)
    row = get_notice(db, notice_id)
    if row is None:
        return None
    nid = int(row["id"])
    kind = "back" if kind == "back" else "notice"
    if kind == "notice" and row["status"] not in ("sending",):
        return None
    if kind == "back" and int(row.get("back_sent") or 0) not in (1, 2):
        return None
    if text is None:
        text = BACK_TEXT if kind == "back" else row.get("message") or ""
    existing = {}
    for r in db.conn.execute(
            "SELECT tg_id, status FROM bot_maintenance_deliveries "
            "WHERE notice_id=? AND kind=?", (nid, kind)).fetchall():
        existing[int(r["tg_id"])] = r["status"]
    sent = sum(1 for s in existing.values() if s == "sent")
    failed = sum(1 for s in existing.values() if s == "failed")
    processed = 0
    tg_list = []
    seen = set()
    for tg in recipients or []:
        try:
            tg_int = int(tg)
        except (TypeError, ValueError):
            continue
        if tg_int in seen:
            continue
        seen.add(tg_int)
        tg_list.append(tg_int)
    ts = _now(now)
    for idx, tg in enumerate(tg_list):
        if tg in existing:
            continue
        ok, detail = _try_send(tg, text, send_fn, sleep_fn=sleep_fn,
                               max_retries=max_retries)
        db.conn.execute(
            "INSERT OR REPLACE INTO bot_maintenance_deliveries"
            "(notice_id, kind, tg_id, status, detail, sent_at) VALUES (?,?,?,?,?,?)",
            (nid, kind, tg, "sent" if ok else "failed", detail, ts))
        existing[tg] = "sent" if ok else "failed"
        if ok:
            sent += 1
        else:
            failed += 1
        processed += 1
        if kind == "notice":
            db.conn.execute("UPDATE bot_maintenance_notices SET sent=?, failed=? WHERE id=?",
                            (sent, failed, nid))
        db.conn.commit()
        if pace and sleep_fn is not None and idx < len(tg_list) - 1:
            try:
                sleep_fn(pace)
            except Exception:
                pass
    if kind == "notice":
        db.conn.execute(
            "UPDATE bot_maintenance_notices SET status='sent', sent=?, failed=?, sent_at=? "
            "WHERE id=?", (sent, failed, ts, nid))
        db.conn.commit()
    else:
        db.conn.execute("UPDATE bot_maintenance_notices SET back_sent=2 WHERE id=?", (nid,))
        db.conn.commit()
    return {"sent": sent, "failed": failed, "processed": processed}


def sleep_default(seconds):
    time.sleep(seconds)
