"""Sales dashboard: approved (granted) payments, totals, expiring list, CSV."""
import csv
import io
from datetime import datetime, timedelta, timezone

from . import vps_expiry as vx

MONTH_NAMES = vx.MONTH_NAMES


def _now(now=None):
    return vx._now(now)


def _parse(value):
    return vx.parse_ts(value)


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _zone(tz_name):
    return vx._zone(tz_name)


def money(amount):
    try:
        n = int(round(float(amount or 0)))
    except (TypeError, ValueError):
        n = 0
    return f"Ksh {n:,}"


def day_bounds(now_dt, tz_name):
    zone = _zone(tz_name)
    local = now_dt.astimezone(zone)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return _iso(start), _iso(start + timedelta(days=1))


def month_bounds(now_dt, tz_name):
    zone = _zone(tz_name)
    local = now_dt.astimezone(zone)
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    year, month = start.year, start.month + 1
    if month > 12:
        year, month = year + 1, 1
    end = start.replace(year=year, month=month, day=1)
    return _iso(start), _iso(end)


def month_bounds_for(month_str, tz_name="Africa/Nairobi"):
    try:
        year, month = [int(x) for x in str(month_str).split("-")[:2]]
    except (TypeError, ValueError):
        return None
    if not 1 <= month <= 12 or year < 2000 or year > 3000:
        return None
    zone = _zone(tz_name)
    start = datetime(year, month, 1, tzinfo=zone)
    y2, m2 = (year + 1, 1) if month == 12 else (year, month + 1)
    end = datetime(y2, m2, 1, tzinfo=zone)
    return _iso(start), _iso(end)


def month_label(month_str):
    try:
        year, month = [int(x) for x in str(month_str).split("-")[:2]]
        return f"{MONTH_NAMES[month - 1]} {year}"
    except Exception:
        return str(month_str or "")


def _granted(db, start=None, end=None, search=None):
    sql = ("SELECT o.id, o.tg_id, o.plan_key, o.plan_label, o.days, o.amount, "
           "o.access, o.xray_proto, o.code_norm, o.message, o.granted_at, "
           "u.first_name, u.username FROM bot_paid_orders o "
           "LEFT JOIN bot_users u ON u.tg_id=o.tg_id WHERE o.status='granted'")
    params = []
    if start and end:
        sql += " AND o.granted_at >= ? AND o.granted_at < ?"
        params += [start, end]
    if search:
        q = f"%{search}%"
        sql += (" AND (u.first_name LIKE ? OR u.username LIKE ? OR o.plan_label LIKE ? "
                "OR o.code_norm LIKE ? OR o.message LIKE ? OR CAST(o.tg_id AS TEXT) LIKE ?)")
        params += [q, q, q, q, q, q]
    sql += " ORDER BY o.granted_at DESC, o.id DESC"
    return [dict(r) for r in db.conn.execute(sql, params).fetchall()]


def totals(db, tz_name="Africa/Nairobi", now=None):
    """Approved payments only."""
    now_dt = _now(now)
    now_iso = _iso(now_dt)
    soon_iso = _iso(now_dt + timedelta(days=3))
    d_start, d_end = day_bounds(now_dt, tz_name)
    m_start, m_end = month_bounds(now_dt, tz_name)

    def _sum(start, end):
        row = db.conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS total, COUNT(*) AS n FROM bot_paid_orders "
            "WHERE status='granted' AND granted_at >= ? AND granted_at < ?",
            (start, end)).fetchone()
        return int(row["total"] or 0), int(row["n"] or 0)

    today_sum, today_n = _sum(d_start, d_end)
    month_sum, month_n = _sum(m_start, m_end)
    active = db.conn.execute(
        "SELECT COUNT(DISTINCT tg_id) FROM bot_paid_subs WHERE status='active' "
        "AND (expires_at IS NULL OR expires_at > ?)", (now_iso,)).fetchone()[0]
    expiring = db.conn.execute(
        "SELECT COUNT(DISTINCT tg_id) FROM bot_paid_subs WHERE status='active' "
        "AND expires_at IS NOT NULL AND expires_at > ? AND expires_at <= ?",
        (now_iso, soon_iso)).fetchone()[0]
    return {"today": today_sum, "today_count": today_n,
            "month": month_sum, "month_count": month_n,
            "active": int(active), "expiring": int(expiring)}


def history(db, tz_name="Africa/Nairobi", month=None, search=None, page=0,
            per_page=8, now=None):
    start = end = None
    if month:
        bounds = month_bounds_for(month, tz_name)
        if bounds:
            start, end = bounds
    rows = _granted(db, start, end, search)
    total = len(rows)
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(max(0, int(page or 0)), pages - 1)
    return {"rows": rows[page * per_page:(page + 1) * per_page], "total": total,
            "page": page, "pages": pages}


def months(db, tz_name="Africa/Nairobi"):
    zone = _zone(tz_name)
    rows = db.conn.execute(
        "SELECT granted_at, amount FROM bot_paid_orders WHERE status='granted' "
        "AND granted_at IS NOT NULL AND granted_at != ''").fetchall()
    agg = {}
    for r in rows:
        dt = _parse(r["granted_at"])
        if not dt:
            continue
        local = dt.astimezone(zone)
        key = f"{local.year:04d}-{local.month:02d}"
        item = agg.setdefault(key, {"month": key, "total": 0, "count": 0})
        item["total"] += int(r["amount"] or 0)
        item["count"] += 1
    out = []
    for key in sorted(agg, reverse=True):
        item = agg[key]
        item["label"] = month_label(key)
        out.append(item)
    return out


def month_info(db, month, tz_name="Africa/Nairobi"):
    for item in months(db, tz_name):
        if item["month"] == str(month):
            return item
    return {"month": str(month), "label": month_label(month), "total": 0, "count": 0}


def expiring(db, tz_name="Africa/Nairobi", days=3, now=None):
    now_dt = _now(now)
    now_iso = _iso(now_dt)
    soon_iso = _iso(now_dt + timedelta(days=days))
    rows = db.conn.execute(
        "SELECT s.id AS sub_id, s.tg_id, s.plan_label, s.status, s.expires_at, s.days, "
        "u.first_name, u.username FROM bot_paid_subs s "
        "LEFT JOIN bot_users u ON u.tg_id=s.tg_id "
        "WHERE s.status='active' AND s.expires_at IS NOT NULL AND s.expires_at > ? "
        "AND s.expires_at <= ? ORDER BY s.expires_at ASC, s.id ASC",
        (now_iso, soon_iso)).fetchall()
    out = []
    seen = set()
    for r in rows:
        tg = int(r["tg_id"])
        if tg in seen:
            continue
        seen.add(tg)
        item = dict(r)
        exp = _parse(r["expires_at"])
        secs = (exp - now_dt).total_seconds() if exp else 0
        item["days_left"] = max(0, int((secs + 86399) // 86400))
        out.append(item)
    return out


def _cell(value):
    """Protect CSV cells from spreadsheet formula injection."""
    text = "" if value is None else str(value)
    probe = text.lstrip(" \t\r\n")
    if text[:1] in ("=", "+", "-", "@", "\t", "\r", "\n") or probe[:1] in ("=", "+", "-", "@"):
        return "'" + text
    return text


def csv_bytes(db, tz_name="Africa/Nairobi", month=None, search=None):
    zone = _zone(tz_name)
    start = end = None
    if month:
        bounds = month_bounds_for(month, tz_name)
        if bounds:
            start, end = bounds
    rows = _granted(db, start, end, search)
    rows = sorted(rows, key=lambda r: (r.get("granted_at") or "", r.get("id") or 0))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Date", "Name", "Username", "Telegram ID", "Plan", "Days",
                     "Amount (Ksh)", "Code"])
    for r in rows:
        dt = _parse(r.get("granted_at"))
        when = dt.astimezone(zone).strftime("%Y-%m-%d %H:%M") if dt else ""
        writer.writerow([_cell(v) for v in (
            when, r.get("first_name") or "", r.get("username") or "",
            r.get("tg_id") or "", r.get("plan_label") or "", int(r.get("days") or 0),
            int(r.get("amount") or 0), r.get("code_norm") or "")])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def csv_filename(month=None):
    return f"sales-{month}.csv" if month else "sales.csv"
