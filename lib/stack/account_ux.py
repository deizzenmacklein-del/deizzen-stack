"""Shared account expiry parsing and terminal receipt helpers."""
from datetime import date, datetime, timedelta, timezone
from . import ui


def parse_expiry(value="30", today=None):
    """Return (days_remaining, expiry_date) for days or a future YYYY-MM-DD."""
    raw = str(value or "30").strip().lower()
    today = today or date.today()
    if raw.endswith(" days"):
        raw = raw[:-5].strip()
    elif raw.endswith("d"):
        raw = raw[:-1].strip()
    try:
        days = int(raw)
    except ValueError:
        try:
            exp = date.fromisoformat(raw)
        except ValueError:
            raise ValueError("expiry must be days, '7d', '30 days', or YYYY-MM-DD")
        days = (exp - today).days
        if days < 1:
            raise ValueError("expiry date must be in the future")
        return days, exp
    if days < 1:
        raise ValueError("days must be >= 1")
    exp = today + timedelta(days=days)
    return days, exp


def expiry_details(expires_at):
    dt = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
    exp_date = dt.date()
    return exp_date.isoformat(), max(0, (exp_date - date.today()).days)


def boxed_receipt(title, fields, width=None, link=None):
    width = width or ui.box_w()
    inner = max(20, width - 4)
    lines = [ui.box_top(width), ui.row(f"{ui.H}{title}{ui.R}", width), ui.divider(width)]
    for key, value in fields:
        lines.append(ui.kv("•", key, str(value), width, max(12, len(key)), ui.V))
    if link is not None:
        lines.append(ui.divider(width))
        lines.append(ui.row(f"{ui.H}Share link{ui.R}", width))
        lines.append(ui.divider(width))
        chunk = ""
        for char in link:
            if ui.vlen(chunk + char) > inner:
                lines.append(ui.row(f"{ui.C}{chunk}{ui.R}", width))
                chunk = char
            else:
                chunk += char
        if chunk:
            lines.append(ui.row(f"{ui.C}{chunk}{ui.R}", width))
    lines.append(ui.box_bot(width))
    return lines


def expiry_arg(value):
    """Convert accepted expiry input to days for current account APIs."""
    return parse_expiry(value)[0]
