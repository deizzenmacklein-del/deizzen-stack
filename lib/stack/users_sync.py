#!/usr/bin/env python3
"""Keep the bot's user list pinned in the admin's Telegram chat.

The script restores the pinned ``bot-users.json`` once on a new VPS, then
saves a new pinned copy whenever users change. Restore is transactional:
if it fails, it exits before uploading, pinning or deleting any message, so
the existing pinned backup stays untouched.

Installed as /usr/local/bin/deizzen-users-sync. Only standard-library
modules are used; the database schema comes from the installed stack
package when it is available.
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEFAULT_DB = "/var/lib/deizzen-stack/deizzen.db"
DEFAULT_ENV = "/etc/deizzen-stack/bot.env"
DEFAULT_STATE = "/var/lib/deizzen-stack/users-sync.json"
DEFAULT_LOCK = "/run/deizzen-users-sync.lock"
DEFAULT_API = "https://api.telegram.org"
NAME = "bot-users.json"
TIMER_UNIT = "deizzen-users-sync.timer"


class TelegramError(RuntimeError):
    """A Telegram API or transport failure (never includes the token)."""


def env_path():
    return (os.environ.get("DEIZZEN_USERS_SYNC_ENV")
            or os.environ.get("DEIZZEN_BOT_ENV") or DEFAULT_ENV)


def db_path():
    return (os.environ.get("DEIZZEN_USERS_SYNC_DB")
            or os.environ.get("DEIZZEN_DB_PATH") or DEFAULT_DB)


def state_path():
    return os.environ.get("DEIZZEN_USERS_SYNC_STATE") or DEFAULT_STATE


def lock_path():
    return os.environ.get("DEIZZEN_USERS_SYNC_LOCK") or DEFAULT_LOCK


def api_base():
    return (os.environ.get("DEIZZEN_USERS_SYNC_API") or DEFAULT_API).rstrip("/")


def timeout_seconds():
    try:
        return max(1, int(os.environ.get("DEIZZEN_USERS_SYNC_TIMEOUT") or "30"))
    except (TypeError, ValueError):
        return 30


def load_config(path=None):
    """Read BOT_TOKEN and ADMIN_ID from bot.env (same tolerant format as the bot)."""
    path = path or env_path()
    cfg = {}
    try:
        with open(path, encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip().strip("\ufeff")
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip().upper()
                if key not in ("BOT_TOKEN", "ADMIN_ID"):
                    continue
                value = value.strip().strip('"').strip("'").strip()
                if value:
                    cfg[key] = value
    except OSError:
        return {}
    return cfg


def configured(cfg=None):
    cfg = load_config() if cfg is None else cfg
    return bool(cfg.get("BOT_TOKEN")) and bool(cfg.get("ADMIN_ID"))


def scrub(text, token=""):
    out = str(text or "")
    if token:
        out = out.replace(token, "***")
    return out


def scrub_secret(text):
    """Scrub the saved token from a message (menu/CLI error reporting)."""
    try:
        token = load_config().get("BOT_TOKEN", "")
    except Exception:
        token = ""
    return scrub(text, token)


# ------------------------------------------------------------------ Telegram

class TelegramClient:
    def __init__(self, token, base=None, timeout=None):
        self.token = token
        self.base = (base or api_base()).rstrip("/")
        self.timeout = timeout or timeout_seconds()

    def _request(self, url, data=None, headers=None, timeout=None):
        req = urllib.request.Request(url, data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout if timeout is None else timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                body = exc.read().decode("utf-8", "replace")
                try:
                    obj = json.loads(body)
                    detail = obj.get("description") or "" if isinstance(obj, dict) else ""
                except Exception:
                    detail = body.strip()[:200]
            except Exception:
                pass
            raise TelegramError(f"Telegram HTTP {exc.code}" + (f": {detail}" if detail else "")) from None
        except urllib.error.URLError as exc:
            raise TelegramError(f"Telegram network error: {exc.reason}") from None
        except TimeoutError:
            raise TelegramError("Telegram request timed out") from None

    def call(self, method, data=None, headers=None, timeout=None):
        url = f"{self.base}/bot{self.token}/{method}"
        if isinstance(data, dict):
            data = urllib.parse.urlencode(data).encode()
        raw = self._request(url, data=data, headers=headers or {}, timeout=timeout)
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            raise TelegramError(f"Telegram {method} returned invalid JSON") from None
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            desc = payload.get("description") if isinstance(payload, dict) else ""
            raise TelegramError(f"Telegram {method} failed" + (f": {desc}" if desc else ""))
        return payload.get("result")

    def download(self, file_path, timeout=None):
        url = f"{self.base}/file/bot{self.token}/{str(file_path).lstrip('/')}"
        return self._request(url, timeout=timeout)


# ------------------------------------------------------------------ storage

def _load_stack_module(module):
    """Import stack.<module> from the installed package or this repo."""
    if __package__:
        try:
            return __import__(f"{__package__}.{module}", fromlist=["*"])
        except Exception:
            pass
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        "/opt/deizzen-stack/lib",
        os.path.abspath(os.path.join(here, "..")),
        os.path.abspath(os.path.join(here, "..", "..")),
    ]
    for cand in candidates:
        if not os.path.isfile(os.path.join(cand, "stack", module + ".py")):
            continue
        if cand not in sys.path:
            sys.path.append(cand)
        try:
            return __import__(f"stack.{module}", fromlist=["*"])
        except Exception:
            continue
    return None


class _RawDB:
    def __init__(self, conn):
        self.conn = conn

    def close(self):
        self.conn.close()


def open_db(path=None):
    """Open the DB, creating/migrating the schema when the stack package exists."""
    path = path or db_path()
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    dbmod = _load_stack_module("db")
    if dbmod is not None and hasattr(dbmod, "DB"):
        db = dbmod.DB(path=path)
        db.conn.row_factory = sqlite3.Row
        bs = _load_stack_module("bot_store")
        if bs is not None and hasattr(bs, "ensure_bot_columns"):
            bs.ensure_bot_columns(db)
        return db
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='bot_users'").fetchone():
        conn.close()
        raise RuntimeError("bot_users table not found; start the bot once or install the stack package")
    return _RawDB(conn)


def columns(conn):
    cols = [r[1] for r in conn.execute("PRAGMA table_info(bot_users)")]
    if not cols:
        raise RuntimeError("bot_users table not found")
    return cols


def users(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM bot_users ORDER BY tg_id")]


def digest(rows):
    # Ignore fields that change on every visit (for example updated_at).
    keep = [(r.get("tg_id"), r.get("status"), r.get("plan_id"))
            for r in sorted(rows, key=lambda x: (x.get("tg_id") is None, x.get("tg_id")))]
    return hashlib.sha256(json.dumps(keep).encode()).hexdigest()


def load_state(path=None):
    try:
        with open(path or state_path(), encoding="utf-8") as fh:
            state = json.load(fh)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save_state(state, path=None):
    """Write state atomically (mode 600). State holds no token and no user data."""
    path = path or state_path()
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    clean = {key: state[key] for key in ("ready", "msg", "hash") if key in state}
    tmp = os.path.join(directory, f".{os.path.basename(path)}.tmp.{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(clean, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@contextlib.contextmanager
def sync_lock(path=None):
    """Serialize sync runs (timer, ExecStartPre and manual runs can overlap)."""
    candidates = [path or lock_path(),
                  os.path.join(os.path.dirname(os.path.abspath(state_path())), ".users-sync.lock")]
    handle = None
    for candidate in candidates:
        try:
            parent = os.path.dirname(os.path.abspath(candidate))
            os.makedirs(parent, exist_ok=True)
            handle = open(candidate, "a+")
            break
        except OSError:
            handle = None
    if handle is None:
        yield
        return
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def validate_rows(saved):
    """Validate the downloaded backup before touching the database."""
    if not isinstance(saved, list):
        raise ValueError("pinned backup is not a JSON list")
    seen = set()
    clean = []
    for index, row in enumerate(saved):
        if not isinstance(row, dict):
            raise ValueError(f"pinned backup row {index} is not an object")
        if "tg_id" not in row or isinstance(row.get("tg_id"), bool):
            raise ValueError(f"pinned backup row {index} has no valid tg_id")
        try:
            tg_id = int(row["tg_id"])
        except (TypeError, ValueError):
            raise ValueError(f"pinned backup row {index} has no valid tg_id") from None
        if tg_id in seen:
            raise ValueError(f"pinned backup has duplicate tg_id {tg_id}")
        seen.add(tg_id)
        item = dict(row)
        item["tg_id"] = tg_id
        clean.append(item)
    return clean


def apply_rows(conn, saved):
    """Upsert backup rows in one transaction; any error rolls everything back."""
    cols = columns(conn)
    with conn:
        for row in saved:
            use = [c for c in cols if c in row]
            if "tg_id" not in use:
                raise ValueError("pinned backup has no tg_id column")
            values = [int(row["tg_id"]) if c == "tg_id" else row[c] for c in use]
            placeholders = ",".join("?" for _ in use)
            if len(use) == 1:
                sql = (f"INSERT INTO bot_users ({','.join(use)}) VALUES ({placeholders}) "
                       "ON CONFLICT(tg_id) DO NOTHING")
            else:
                updates = ",".join(f"{c}=excluded.{c}" for c in use if c != "tg_id")
                sql = (f"INSERT INTO bot_users ({','.join(use)}) VALUES ({placeholders}) "
                       f"ON CONFLICT(tg_id) DO UPDATE SET {updates}")
            conn.execute(sql, values)


def _ensure_owner_row(conn, admin):
    """Keep the configured ADMIN_ID row approved. Never creates the row."""
    try:
        tg_id = int(admin)
        cols = columns(conn)
        if "status" not in cols:
            return False
        row = conn.execute("SELECT status FROM bot_users WHERE tg_id=?", (tg_id,)).fetchone()
        if not row or (row["status"] or "") == "approved":
            return False
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if "updated_at" in cols:
            conn.execute("UPDATE bot_users SET status='approved', updated_at=? WHERE tg_id=?",
                         (now, tg_id))
        else:
            conn.execute("UPDATE bot_users SET status='approved' WHERE tg_id=?", (tg_id,))
        conn.commit()
        return True
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return False


def _pinned_file(client, admin):
    """Return (file_name, message_id) of the admin chat's pinned message."""
    chat = client.call("getChat", {"chat_id": admin})
    pin = (chat or {}).get("pinned_message") or {}
    doc = pin.get("document") or {}
    return str(doc.get("file_name") or ""), pin.get("message_id")


def _restore_from_pin(db, client, admin, state, state_file):
    """Restore a pinned backup if one exists. Returns (state, restored, count)."""
    chat = client.call("getChat", {"chat_id": admin})
    pin = (chat or {}).get("pinned_message") or {}
    doc = pin.get("document") or {}
    pinned_name = str(doc.get("file_name") or "")
    if pinned_name != NAME:
        if pinned_name.startswith("backup-") and pinned_name.endswith(".tar.gz"):
            # The single full backup is pinned and already contains bot_users.
            # Mark local sync ready so bot restarts never re-check or upload
            # a second bot-users.json file over that pin.
            new_state = {"ready": True, "msg": state.get("msg"),
                         "hash": digest(users(db.conn))}
            try:
                save_state(new_state, state_file)
            except Exception:
                pass
            return new_state, False, 0
        return state, False, 0
    file_id = doc.get("file_id")
    if not file_id:
        raise TelegramError("pinned bot-users.json has no file_id")
    info = client.call("getFile", {"file_id": file_id}) or {}
    file_path = info.get("file_path")
    if not file_path:
        raise TelegramError("Telegram getFile returned no file_path")
    raw = client.download(file_path)
    try:
        saved = json.loads(raw.decode("utf-8"))
    except Exception:
        raise ValueError("pinned bot-users.json is not valid JSON") from None
    saved = validate_rows(saved)
    apply_rows(db.conn, saved)
    _ensure_owner_row(db.conn, admin)
    # Keep the existing pinned backup on a fresh VPS when it already matches
    # the restored database; a later full sync uploads only if data differs.
    new_state = {"ready": True, "msg": pin.get("message_id"), "hash": digest(saved)}
    save_state(new_state, state_file)
    return new_state, True, len(saved)


def _upload_document(client, admin, rows):
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{admin}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"disable_notification\"\r\n\r\ntrue\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{NAME}\"\r\n"
            f"Content-Type: application/json\r\n\r\n{json.dumps(rows)}\r\n--{boundary}--\r\n").encode()
    result = client.call("sendDocument", body,
                         {"Content-Type": f"multipart/form-data; boundary={boundary}"})
    msg_id = (result or {}).get("message_id") if isinstance(result, dict) else None
    if not msg_id:
        raise TelegramError("Telegram sendDocument returned no message_id")
    return msg_id


def enable_timer_systemd():
    """Enable and start the timer (best effort). Returns (ok, detail)."""
    try:
        r = subprocess.run(["systemctl", "enable", "--now", TIMER_UNIT],
                           capture_output=True, text=True, timeout=30)
        return r.returncode == 0, (r.stderr or r.stdout or "").strip()
    except Exception as exc:
        return False, str(exc)


def run_sync(restore_only=False, enable_timer=False):
    """Restore (first run) and/or save the pinned user list.

    restore_only is the bot-startup gate: it restores the pinned backup when
    the local state is not ready, and never uploads, pins or deletes anything.
    """
    cfg = load_config()
    token = cfg.get("BOT_TOKEN", "")
    admin = cfg.get("ADMIN_ID", "")
    if not token or not admin:
        if restore_only:
            return {"ok": True, "configured": False, "skipped": "not configured",
                    "restored": False, "restored_count": 0}
        raise RuntimeError("bot.env is missing BOT_TOKEN or ADMIN_ID")
    with sync_lock():
        state_file = state_path()
        state = load_state(state_file)
        db = open_db()
        try:
            conn = db.conn
            columns(conn)  # fail before contacting Telegram if the table is missing
            rows = users(conn)
            # A ready state with an empty DB means the DB was lost/replaced.
            # Restore from the pinned backup again instead of trusting state.
            if state.get("ready") and not rows and state.get("hash") != digest([]):
                state = {}
            restored = False
            restored_count = 0
            if not state.get("ready"):
                state, restored, restored_count = _restore_from_pin(
                    db, TelegramClient(token), admin, state, state_file)
            _ensure_owner_row(conn, admin)
            result = {"ok": True, "configured": True, "restored": restored,
                      "restored_count": restored_count, "saved": False}
            if restore_only:
                if enable_timer:
                    timer_ok, detail = enable_timer_systemd()
                    result["timer_enabled"] = timer_ok
                    if not timer_ok:
                        print(f"warning: could not enable {TIMER_UNIT}: {detail}",
                              file=sys.stderr, flush=True)
                return result
            rows = users(conn)
            if not rows:
                result["message"] = "No users yet; nothing saved"
                if enable_timer:
                    timer_ok, detail = enable_timer_systemd()
                    result["timer_enabled"] = timer_ok
                    if not timer_ok:
                        print(f"warning: could not enable {TIMER_UNIT}: {detail}",
                              file=sys.stderr, flush=True)
                return result
            new_hash = digest(rows)
            if new_hash != state.get("hash"):
                client = TelegramClient(token)
                pinned_name = ""
                try:
                    pinned_name, _pinned_msg = _pinned_file(client, admin)
                except Exception:
                    pinned_name = ""
                if pinned_name.startswith("backup-") and pinned_name.endswith(".tar.gz"):
                    # One full backup is pinned and already contains the
                    # bot_users table. Never upload a second file or replace
                    # that pin with bot-users.json.
                    state = {"ready": True, "msg": state.get("msg"), "hash": new_hash}
                    save_state(state, state_file)
                    result["message"] = "Full backup is pinned; users are saved inside it"
                else:
                    old_msg = state.get("msg")
                    msg_id = _upload_document(client, admin, rows)
                    # Pin the replacement BEFORE touching the old message. If the
                    # pin call fails, the old pinned backup is still the pinned one.
                    client.call("pinChatMessage", {"chat_id": admin, "message_id": msg_id,
                                                   "disable_notification": "true"})
                    if old_msg and old_msg != msg_id:
                        try:
                            client.call("deleteMessage", {"chat_id": admin, "message_id": old_msg})
                        except Exception:
                            pass
                    state = {"ready": True, "msg": msg_id, "hash": new_hash}
                    save_state(state, state_file)
                    result["saved"] = True
                    result["message"] = f"Saved {len(rows)} users"
            if enable_timer:
                timer_ok, detail = enable_timer_systemd()
                result["timer_enabled"] = timer_ok
                if not timer_ok:
                    print(f"warning: could not enable {TIMER_UNIT}: {detail}",
                          file=sys.stderr, flush=True)
            return result
        finally:
            try:
                close = getattr(db, "close", None)
                if callable(close):
                    close()
                else:
                    db.conn.close()
            except Exception:
                pass


def main(argv=None):
    parser = argparse.ArgumentParser(description="Save/restore Deizzen bot users")
    parser.add_argument("--restore-only", action="store_true",
                        help="restore the pinned backup if needed, then exit without saving")
    parser.add_argument("--ensure-timer", action="store_true",
                        help="enable the users-sync timer (best effort; used at bot startup)")
    args = parser.parse_args(argv)
    try:
        result = run_sync(restore_only=args.restore_only, enable_timer=args.ensure_timer)
        if result.get("skipped"):
            print(f"users sync skipped: {result['skipped']}")
        if result.get("restored"):
            print(f"Restored {result.get('restored_count', 0)} users")
        if result.get("saved"):
            print(result.get("message") or "Saved users")
        elif result.get("message") and not result.get("restored"):
            print(result["message"])
        return 0
    except Exception as exc:
        print("sync failed: " + scrub_secret(str(exc)), file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
