"""Server alert engine: checks, one alert per problem, hourly reminder, recovery.

Alert history is stored in ``bot_alert_history`` (no browsing data, only
service names and event times).
"""
import html
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

from . import bot_store as bs

TOGGLES = (("ssh", "SSH"), ("xray", "Xray"), ("nginx", "Nginx"),
           ("helper", "Helper services"), ("disk", "Disk"),
           ("cert", "Certificate"), ("backup", "Backup"))
DEFAULT_DISK_PCT = 85
DISK_MIN = 50
DISK_MAX = 99
REMIND_EVERY = timedelta(hours=1)
HISTORY_LIMIT = 20

SERVICE_META = {
    "OpenSSH": ("ssh", "SSH"),
    "Xray": ("xray", "Xray"),
    "Nginx": ("nginx", "Nginx"),
    "SSH-HTTP": ("helper", "SSH-HTTP"),
    "Expiry timer": ("helper", "Expiry timer"),
    "Usage collector": ("helper", "Usage collector"),
}
RESTART_UNITS = {
    "svc:OpenSSH": "ssh",
    "svc:Xray": "xray",
    "svc:Nginx": "nginx",
    "svc:SSH-HTTP": "deizzen-ssh-http",
    "svc:Expiry timer": "deizzen-stack-expiry.timer",
    "svc:Usage collector": "deizzen-stack-usage.service",
}


def _now(now=None):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, str):
        return _parse(now) or datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def esc(text):
    return html.escape(str(text or ""), quote=False)


# ------------------------------------------------------------------ settings

def get_settings(db):
    raw = bs.get_setting(db, "server_alert_settings", "") or ""
    try:
        data = json.loads(raw) if raw else {}
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    raw_toggles = data.get("toggles") if isinstance(data.get("toggles"), dict) else {}
    toggles = {key: bool(raw_toggles.get(key, True)) for key, _label in TOGGLES}
    try:
        disk_pct = int(data.get("disk_pct") or DEFAULT_DISK_PCT)
    except (TypeError, ValueError):
        disk_pct = DEFAULT_DISK_PCT
    disk_pct = max(DISK_MIN, min(DISK_MAX, disk_pct))
    return {"toggles": toggles, "disk_pct": disk_pct}


def save_settings(db, settings):
    bs.set_setting(db, "server_alert_settings", json.dumps(settings))


def set_toggle(db, key, on):
    settings = get_settings(db)
    if key in settings["toggles"]:
        settings["toggles"][key] = bool(on)
    save_settings(db, settings)
    return settings


def set_disk_pct(db, pct):
    settings = get_settings(db)
    settings["disk_pct"] = max(DISK_MIN, min(DISK_MAX, int(pct)))
    save_settings(db, settings)
    return settings


def get_state(db):
    raw = bs.get_setting(db, "server_alert_state", "") or ""
    try:
        data = json.loads(raw) if raw else {}
    except Exception:
        data = {}
    return data if isinstance(data, dict) else {}


def save_state(db, state):
    bs.set_setting(db, "server_alert_state", json.dumps(state))


def mute_until(db):
    return _parse(bs.get_setting(db, "server_alert_mute_until", "") or "")


def mute(db, hours=1, now=None):
    until = _now(now) + timedelta(hours=hours)
    bs.set_setting(db, "server_alert_mute_until", _iso(until))
    return until


def is_muted(db, now=None):
    until = mute_until(db)
    return bool(until and until > _now(now))


# ------------------------------------------------------------------ checks

def disk_percent():
    try:
        usage = shutil.disk_usage("/")
        if not usage.total:
            return 0.0
        return round(usage.used / usage.total * 100, 1)
    except Exception:
        return 0.0


def restart_unit(alert_id):
    return RESTART_UNITS.get(str(alert_id or ""), "")


def unit_label(alert_id):
    aid = str(alert_id or "")
    if aid.startswith("svc:"):
        return aid.split(":", 1)[1]
    return {"disk": "Disk", "cert": "Certificate", "backup": "Backup"}.get(aid, aid)


def restart_service(unit):
    try:
        r = subprocess.run(["systemctl", "restart", unit], capture_output=True,
                           text=True, timeout=30)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return 1, "", str(exc)


def collect(db, checks=None):
    """Return one item per alert source: id, toggle, label, ok, text, detail."""
    from . import health
    if checks is None:
        try:
            checks = health.checks()
        except Exception:
            checks = []
    items = []
    cert_seen = False
    cert_ok = True
    for label, ok, detail in checks:
        if label in SERVICE_META:
            toggle, disp = SERVICE_META[label]
            items.append({"id": f"svc:{label}", "toggle": toggle, "label": disp,
                          "ok": bool(ok), "text": f"❌ {disp} has stopped",
                          "detail": str(detail or "")})
        elif str(label).startswith("Cert"):
            cert_seen = True
            if detail == "no domain":
                cert_ok = True
            elif not ok:
                cert_ok = False
                text = ("❌ TLS certificate is missing" if detail == "missing"
                        else "❌ Certificate has under 7 days left")
                items.append({"id": "cert", "toggle": "cert", "label": "Certificate",
                              "ok": False, "text": text, "detail": str(detail or "")})
    if cert_seen and cert_ok:
        items.append({"id": "cert", "toggle": "cert", "label": "Certificate",
                      "ok": True, "text": "✅ Certificate is valid", "detail": "ok"})
    pct = disk_percent()
    limit = get_settings(db)["disk_pct"]
    items.append({"id": "disk", "toggle": "disk", "label": "Disk",
                  "ok": pct <= limit,
                  "text": f"❌ Disk is {pct:g}% full (limit {limit}%)",
                  "detail": f"{pct:g}% used"})
    raw = bs.get_setting(db, "backup_state", "") or ""
    try:
        bst = json.loads(raw) if raw else {}
    except Exception:
        bst = {}
    if not isinstance(bst, dict):
        bst = {}
    err = str(bst.get("last_error") or "")
    last_ok = str(bst.get("last_at") or "")
    failed = bool(err) and (not last_ok or err >= last_ok)
    items.append({"id": "backup", "toggle": "backup", "label": "Backup",
                  "ok": not failed, "text": "❌ Automatic backup failed",
                  "detail": "The last backup could not be sent to Telegram"})
    return items


# ------------------------------------------------------------------ history

def _log_history(db, now_dt, event, label, text, detail=""):
    try:
        full = str(text or "")
        if detail:
            full = f"{full} ({detail})"
        db.conn.execute(
            "INSERT INTO bot_alert_history (ts, kind, label, event, detail) "
            "VALUES (?,?,?,?,?)",
            (_iso(now_dt), "alert", str(label or ""), str(event), full))
        db.conn.commit()
    except Exception:
        pass


def history(db, limit=10):
    try:
        rows = db.conn.execute(
            "SELECT ts, kind, label, event, detail FROM bot_alert_history "
            "ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def clear_history(db):
    try:
        db.conn.execute("DELETE FROM bot_alert_history")
        db.conn.commit()
    except Exception:
        pass


# ------------------------------------------------------------------ texts

def _clock(now_dt, tz_name):
    try:
        from . import vps_expiry as vx
        return now_dt.astimezone(vx._zone(tz_name)).strftime("%H:%M")
    except Exception:
        return now_dt.strftime("%H:%M")


def alert_text(item, clock, reminder_hours=None):
    lines = ["<b>🚨 SERVER ALERT</b>", "", esc(item["text"]), f"🕒 {clock}"]
    if reminder_hours:
        lines.append(f"🔁 Still down after {reminder_hours} "
                     f"{'hour' if reminder_hours == 1 else 'hours'}")
    return "\n".join(lines)


def recovered_text(label, clock):
    return f"<b>✅ RECOVERED</b>\n\n✅ {esc(label)} is back online\n🕒 {clock}"


def alert_markup(alert_id):
    row = []
    if restart_unit(alert_id):
        row.append({"text": "🔄 Restart",
                    "callback_data": f"sa:restart:{alert_id}"})
    row.append({"text": "📊 Server Status", "callback_data": "sv"})
    return {"inline_keyboard": [row]}


def tick(db, send, tz_name="Africa/Nairobi", now=None, checks=None):
    """Run all checks; call send(text, markup) for new, hourly and recovery notices."""
    settings = get_settings(db)
    now_dt = _now(now)
    state = get_state(db)
    muted = is_muted(db, now_dt)
    clock = _clock(now_dt, tz_name)
    items = collect(db, checks=checks)
    # Drop open alerts left by the retired minute timers; the single usage
    # collector replaces them, so they must not stay in the alert menu.
    for retired in ("svc:BW timer", "svc:SSH usage"):
        state.pop(retired, None)
    events = []
    for item in items:
        aid = item["id"]
        toggle_on = settings["toggles"].get(item["toggle"], True)
        if not item["ok"]:
            if not toggle_on:
                continue
            cur = state.get(aid)
            if cur is None:
                state[aid] = {"since": _iso(now_dt),
                              "last_sent": None if muted else _iso(now_dt),
                              "label": item["label"], "toggle": item["toggle"]}
                if not muted:
                    _log_history(db, now_dt, "down", item["label"], item["text"],
                                 item.get("detail") or "")
                    events.append({"kind": "down", "id": aid, "label": item["label"],
                                   "text": item["text"]})
                    send(alert_text(item, clock), alert_markup(aid))
            else:
                cur["label"] = item["label"]
                cur["toggle"] = item["toggle"]
                last = _parse(cur.get("last_sent"))
                if not muted and (last is None or now_dt - last >= REMIND_EVERY):
                    cur["last_sent"] = _iso(now_dt)
                    since = _parse(cur.get("since"))
                    hours = 1
                    if since:
                        hours = max(1, int((now_dt - since).total_seconds() // 3600))
                    _log_history(db, now_dt, "reminder", item["label"], item["text"],
                                 item.get("detail") or "")
                    events.append({"kind": "reminder", "id": aid, "label": item["label"],
                                   "text": item["text"]})
                    send(alert_text(item, clock, reminder_hours=hours), alert_markup(aid))
        else:
            cur = state.pop(aid, None)
            if cur is not None:
                label = cur.get("label") or item["label"]
                _log_history(db, now_dt, "recovered", label, f"✅ {label} is back online", "")
                if not muted and toggle_on:
                    events.append({"kind": "recovered", "id": aid, "label": label})
                    send(recovered_text(label, clock), None)
    save_state(db, state)
    return events
