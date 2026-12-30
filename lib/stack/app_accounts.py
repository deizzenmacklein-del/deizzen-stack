"""app_accounts.py — App accounts: passwords, sessions and App ID import.

Pure helpers used by app_api.py and the Telegram bot. Secrets are passed in
by the caller. No secrets are stored in this file or logged.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timezone, timedelta

IMPORT_TTL_SECONDS = 600  # 10 minutes
PASSWORD_ITERATIONS = 210_000
USERNAME_RE = re.compile(r"^[a-z0-9_.]{3,30}$")
COMMON_PASSWORDS = {
    "password", "password1", "password123", "passw0rd", "12345678",
    "123456789", "1234567890", "qwerty123", "abc12345", "iloveyou", "11111111",
}
_DUMMY_HASH = None


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm_username(username) -> str:
    return str(username or "").strip().lower()


# ------------------------------------------------------------------ passwords
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return "pbkdf2_sha256$%d$%s$%s" % (
        PASSWORD_ITERATIONS,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(dk).decode("ascii"),
    )


def verify_password(password, stored) -> bool:
    try:
        alg, iters_s, salt_b64, hash_b64 = str(stored or "").split("$")
        if alg != "pbkdf2_sha256":
            return False
        iters = int(iters_s)
        if iters < 10000 or iters > 2000000:
            return False
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(hash_b64.encode("ascii"))
        dk = hashlib.pbkdf2_hmac("sha256", str(password or "").encode("utf-8"), salt, iters)
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


def password_problem(password) -> str | None:
    """Return an error code when the password is weak, else None."""
    if not isinstance(password, str):
        return "weak_password"
    if len(password) < 8 or len(password) > 128:
        return "weak_password"
    if password.lower() in COMMON_PASSWORDS:
        return "weak_password"
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        return "weak_password"
    return None


def username_problem(username) -> str | None:
    u = _norm_username(username)
    if not USERNAME_RE.match(u):
        return "invalid_username"
    return None


# ------------------------------------------------------------------ accounts
def get_account(db, account_id):
    row = db.conn.execute("SELECT * FROM app_accounts WHERE id=?", (int(account_id),)).fetchone()
    return dict(row) if row else None


def get_account_by_username(db, username):
    row = db.conn.execute(
        "SELECT * FROM app_accounts WHERE username_lc=?", (_norm_username(username),)
    ).fetchone()
    return dict(row) if row else None


def get_account_by_tg(db, tg_id):
    row = db.conn.execute("SELECT * FROM app_accounts WHERE tg_id=?", (int(tg_id),)).fetchone()
    return dict(row) if row else None


def create_account(db, username, password, name=""):
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("dummy-password-1")
    u = _norm_username(username)
    now = _now()
    cur = db.conn.execute(
        "INSERT INTO app_accounts(username, username_lc, password_hash, name, approved, created_at, updated_at) "
        "VALUES (?,?,?,?,0,?,?)",
        (u, u, hash_password(password), str(name or "").strip(), now, now),
    )
    db.conn.commit()
    return get_account(db, cur.lastrowid)


def authenticate(db, username, password):
    """Return the account on a correct password, else None. Same work when unknown."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("dummy-password-1")
    acct = get_account_by_username(db, username)
    if not acct:
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, acct.get("password_hash")):
        return None
    return acct


def set_account_name(db, account_id, name):
    db.conn.execute(
        "UPDATE app_accounts SET name=?, updated_at=? WHERE id=?",
        (str(name or "").strip(), _now(), int(account_id)),
    )
    db.conn.commit()
    return get_account(db, account_id)


def approve_account(db, account_id):
    db.conn.execute(
        "UPDATE app_accounts SET approved=1, updated_at=? WHERE id=?", (_now(), int(account_id))
    )
    db.conn.commit()
    return get_account(db, account_id)


def set_account_password(db, account_id, password):
    db.conn.execute(
        "UPDATE app_accounts SET password_hash=?, updated_at=? WHERE id=?",
        (hash_password(password), _now(), int(account_id)),
    )
    db.conn.commit()


def list_accounts(db, limit=8, offset=0, pending_only=False):
    where = "WHERE approved=0" if pending_only else ""
    rows = db.conn.execute(
        "SELECT * FROM app_accounts %s ORDER BY id DESC LIMIT ? OFFSET ?" % where,
        (int(limit), int(offset)),
    ).fetchall()
    return [dict(r) for r in rows]


def count_accounts(db, pending_only=False):
    where = "WHERE approved=0" if pending_only else ""
    row = db.conn.execute("SELECT COUNT(*) AS c FROM app_accounts %s" % where).fetchone()
    return int(row["c"]) if row else 0


# ------------------------------------------------------------------ sessions
def _hash_token(token: str, secret: str) -> str:
    return hashlib.sha256(f"{token}\x00{secret}".encode()).hexdigest()


def create_session(db, account_id, token_secret: str) -> str:
    if not token_secret:
        raise RuntimeError("DEIZZEN_TOKEN_SECRET is not set")
    raw = secrets.token_urlsafe(48)
    db.conn.execute(
        "INSERT INTO app_sessions(account_id, token_hash, created_at, revoked_at) VALUES (?,?,?,NULL)",
        (int(account_id), _hash_token(raw, token_secret), _now()),
    )
    db.conn.commit()
    return raw


def verify_session(db, token: str, token_secret: str):
    if not token_secret or not token:
        return None
    row = db.conn.execute(
        "SELECT a.* FROM app_sessions s JOIN app_accounts a ON a.id = s.account_id "
        "WHERE s.token_hash=? AND s.revoked_at IS NULL",
        (_hash_token(token, token_secret),),
    ).fetchone()
    return dict(row) if row else None


def revoke_session(db, token: str, token_secret: str) -> bool:
    if not token_secret or not token:
        return False
    cur = db.conn.execute(
        "UPDATE app_sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
        (_now(), _hash_token(token, token_secret)),
    )
    db.conn.commit()
    return cur.rowcount > 0


def revoke_account_sessions(db, account_id) -> None:
    db.conn.execute(
        "UPDATE app_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
        (_now(), int(account_id)),
    )
    db.conn.commit()


# ------------------------------------------------------------------ App IDs
def _hash_app_id(app_id: str, secret: str) -> str:
    return hashlib.sha256(f"{app_id}\x00{secret}".encode()).hexdigest()


def create_import_id(db, tg_id, pairing_secret: str) -> str:
    """Make a new App ID for this Telegram user. A new ID cancels older ones."""
    if not pairing_secret:
        raise RuntimeError("DEIZZEN_PAIRING_SECRET is not set")
    now_dt = datetime.now(timezone.utc)
    now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires = (now_dt + timedelta(seconds=IMPORT_TTL_SECONDS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.conn.execute(
        "UPDATE app_import_ids SET cancelled_at=? WHERE tg_id=? AND used_at IS NULL AND cancelled_at IS NULL",
        (now, int(tg_id)),
    )
    db.conn.commit()
    for _ in range(10):
        raw = secrets.token_urlsafe(24)  # 32 chars, long random ID
        try:
            db.conn.execute(
                "INSERT INTO app_import_ids(id_hash, tg_id, created_at, expires_at) VALUES (?,?,?,?)",
                (_hash_app_id(raw, pairing_secret), int(tg_id), now, expires),
            )
            db.conn.commit()
            return raw
        except Exception:
            continue
    raise RuntimeError("could not create App ID")


def redeem_import_id(db, account, app_id, pairing_secret: str):
    """Validate and consume an App ID. Return (error_code, tg_id)."""
    raw = str(app_id or "").strip()
    if not raw or len(raw) > 200 or not pairing_secret:
        return "invalid_id", None
    now = _now()
    row = db.conn.execute(
        "SELECT * FROM app_import_ids WHERE id_hash=?", (_hash_app_id(raw, pairing_secret),)
    ).fetchone()
    if not row:
        return "invalid_id", None
    if row["used_at"]:
        return "id_used", None
    if row["expires_at"] <= now:
        return "id_expired", None
    if row["cancelled_at"]:
        return "id_cancelled", None
    tg_id = int(row["tg_id"])
    current_tg = account.get("tg_id")
    if current_tg and int(current_tg) != tg_id:
        return "account_already_linked", None
    other = db.conn.execute(
        "SELECT id FROM app_accounts WHERE tg_id=? AND id<>?", (tg_id, int(account["id"]))
    ).fetchone()
    if other:
        return "telegram_already_linked", None
    cur = db.conn.execute(
        "UPDATE app_import_ids SET used_at=? WHERE id=? AND used_at IS NULL "
        "AND cancelled_at IS NULL AND expires_at > ?",
        (now, row["id"], now),
    )
    db.conn.commit()
    if cur.rowcount != 1:
        return "id_used", None
    return None, tg_id
