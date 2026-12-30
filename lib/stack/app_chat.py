"""app_chat.py — Members Chat for app accounts.

One community room ("general") where every signed-in app account can talk.
The owner/admin can remove any message; members can remove their own.
Messages are stored in chat_messages; read positions in chat_reads.
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone

ROOM = "general"
ROOM_NAME = "Members Chat"
MAX_TEXT = 1000
RATE_LIMIT = 10          # messages
RATE_WINDOW = 30         # seconds per account

_lock = threading.Lock()
_recent = {}             # acct_id -> [timestamps]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_tables(db):
    db.conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room TEXT NOT NULL DEFAULT 'general',
            acct_id INTEGER,
            tg_id INTEGER,
            sender_name TEXT NOT NULL DEFAULT '',
            text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            deleted_at TEXT,
            deleted_by TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_chat_room_id ON chat_messages(room, id);
        CREATE TABLE IF NOT EXISTS chat_reads (
            app_account_id INTEGER NOT NULL,
            room TEXT NOT NULL DEFAULT 'general',
            last_read_id INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (app_account_id, room)
        );
        """
    )
    db.conn.commit()


def _sender_name(db, who) -> str:
    acct = who.get("acct") or {}
    name = str(acct.get("name") or "").strip()
    if not name:
        name = str(acct.get("username") or "").strip()
    if not name and who.get("tg_id"):
        try:
            from stack import bot_store as bs
            user = bs.get_user(db, int(who["tg_id"]))
            if user:
                name = str(user.get("first_name") or user.get("username") or "").strip()
        except Exception:
            pass
    return (name or "Member")[:40]


def _row_public(row, who) -> dict:
    deleted = bool(row["deleted_at"])
    acct_id = row["acct_id"]
    mine = bool(who.get("acct_id") and acct_id and int(acct_id) == int(who["acct_id"]))
    return {
        "id": int(row["id"]),
        "sender_id": int(acct_id) if acct_id else None,
        "sender_name": row["sender_name"] if not deleted else "",
        "text": "Message removed" if deleted else row["text"],
        "deleted": deleted,
        "mine": mine,
        "can_delete": bool(not deleted and (mine or who.get("admin"))),
        "created_at": row["created_at"],
    }


def list_messages(db, who, after_id=None, limit: int = 100):
    limit = max(1, min(200, int(limit or 100)))
    if after_id is not None:
        rows = db.conn.execute(
            "SELECT * FROM chat_messages WHERE room=? AND id>? ORDER BY id ASC LIMIT ?",
            (ROOM, int(after_id), limit)).fetchall()
    else:
        rows = db.conn.execute(
            "SELECT * FROM chat_messages WHERE room=? ORDER BY id DESC LIMIT ?",
            (ROOM, limit)).fetchall()
        rows = list(reversed(rows))
    out = [_row_public(r, who) for r in rows]
    latest = 0
    try:
        row = db.conn.execute("SELECT COALESCE(MAX(id),0) FROM chat_messages WHERE room=?", (ROOM,)).fetchone()
        latest = int(row[0]) if row else 0
    except Exception:
        pass
    return out, latest


def _check_rate(db, acct_id: int):
    import time as _time
    now = _time.time()
    with _lock:
        times = [t for t in _recent.get(acct_id, []) if now - t < RATE_WINDOW]
        if len(times) >= RATE_LIMIT:
            _recent[acct_id] = times
            return False
        times.append(now)
        _recent[acct_id] = times
        return True


def send_message(db, who, text: str):
    """Insert a message. Returns (row_public, error_code)."""
    acct_id = who.get("acct_id")
    if not acct_id:
        return None, "app_account_required"
    clean = str(text or "").replace("\r\n", "\n").strip()
    if not clean:
        return None, "empty_message"
    if len(clean) > MAX_TEXT:
        return None, "message_too_long"
    if not _check_rate(db, int(acct_id)):
        return None, "too_fast"
    cur = db.conn.execute(
        "INSERT INTO chat_messages(room, acct_id, tg_id, sender_name, text, created_at) VALUES (?,?,?,?,?,?)",
        (ROOM, int(acct_id), who.get("tg_id"), _sender_name(db, who), clean, _now()))
    db.conn.commit()
    row = db.conn.execute("SELECT * FROM chat_messages WHERE id=?", (cur.lastrowid,)).fetchone()
    return _row_public(row, who), None


def get_unread(db, acct_id) -> int:
    if not acct_id:
        return 0
    try:
        row = db.conn.execute(
            "SELECT last_read_id FROM chat_reads WHERE app_account_id=? AND room=?",
            (int(acct_id), ROOM)).fetchone()
        last = int(row[0]) if row else 0
        row = db.conn.execute(
            "SELECT COUNT(*) FROM chat_messages WHERE room=? AND id>? AND deleted_at IS NULL "
            "AND (acct_id IS NULL OR acct_id<>?)",
            (ROOM, last, int(acct_id))).fetchone()
        return int(row[0]) if row else 0
    except Exception:
        return 0


def mark_read(db, who, last_id: int) -> int:
    acct_id = who.get("acct_id")
    if not acct_id:
        return 0
    last_id = max(0, int(last_id or 0))
    try:
        row = db.conn.execute("SELECT COALESCE(MAX(id),0) FROM chat_messages WHERE room=?", (ROOM,)).fetchone()
        max_id = int(row[0]) if row else 0
        last_id = min(last_id, max_id)
    except Exception:
        pass
    db.conn.execute(
        "INSERT INTO chat_reads(app_account_id, room, last_read_id, updated_at) VALUES (?,?,?,?) "
        "ON CONFLICT(app_account_id, room) DO UPDATE SET last_read_id=MAX(last_read_id, excluded.last_read_id), "
        "updated_at=excluded.updated_at",
        (int(acct_id), ROOM, last_id, _now()))
    db.conn.commit()
    return get_unread(db, acct_id)


def delete_message(db, who, msg_id: int):
    """Soft-delete a message. Members: own only. Admin: any. Returns (ok, error_code)."""
    row = db.conn.execute("SELECT * FROM chat_messages WHERE id=? AND room=?", (int(msg_id), ROOM)).fetchone()
    if not row:
        return False, "message_not_found"
    mine = bool(who.get("acct_id") and row["acct_id"] and int(row["acct_id"]) == int(who["acct_id"]))
    if not mine and not who.get("admin"):
        return False, "not_your_message"
    if row["deleted_at"]:
        return True, None
    who_label = "admin" if who.get("admin") and not mine else "sender"
    db.conn.execute(
        "UPDATE chat_messages SET deleted_at=?, deleted_by=?, text='' WHERE id=?",
        (_now(), who_label, int(msg_id)))
    db.conn.commit()
    return True, None
