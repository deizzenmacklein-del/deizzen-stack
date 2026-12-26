"""Deizzen Stack SSH account manager — real Linux accounts + DB."""
import os
import pwd
import grp
import re
import secrets
import string
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")

def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _run(cmd, input_text=None, timeout=15):
    try:
        r = subprocess.run(
            cmd, input=input_text, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout: {' '.join(cmd)}"
    except Exception as e:
        return 1, "", str(e)

def _sudo(cmd):
    if os.geteuid() == 0:
        return cmd
    return ["sudo"] + cmd

def _validate_username(username):
    if not username:
        raise ValueError("username is required")
    if len(username) > 32 or not USERNAME_RE.fullmatch(username) or username in (".", ".."):
        raise ValueError("username must be 1-32 characters using letters, digits, dot, underscore, or hyphen; spaces, colon, and newline are not allowed")
    try:
        pwd.getpwnam(username)
        raise ValueError(f"user '{username}' already exists on the system")
    except KeyError:
        pass
    return True

def _generate_password(length=16):
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))

def _detect_sshd_group():
    """Some distros use a special group for SSH users (e.g. 'ssh' on Alpine)."""
    for name in ("ssh", "sshd"):
        try:
            grp.getgrnam(name)
            return name
        except KeyError:
            continue
    return None

def create_ssh_account(db, username, days=30, password=None, notes=""):
    """Create a real Linux user with expiry, record in DB.

    Returns dict: {username, password, expires_at, uid}
    """
    _validate_username(username)

    if days is None or days < 1:
        raise ValueError("days must be >= 1")
    expires_dt = datetime.now(timezone.utc) + timedelta(days=days)
    expires_at = expires_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_date = expires_dt.strftime("%Y-%m-%d")

    if password is None:
        password = _generate_password()
    if len(password) < 3 or len(password) > 12:
        raise ValueError("password must be 3 to 12 characters")

    # 1. create user
    rc, out, err = _run(_sudo(["useradd", "-m", "-s", "/bin/bash", username]))
    if rc != 0:
        raise RuntimeError(f"useradd failed: {err or out}")

    # 2. set password (feed via stdin so it never appears in ps)
    rc, out, err = _run(_sudo(["chpasswd"]), input_text=f"{username}:{password}\n")
    if rc != 0:
        _run(_sudo(["userdel", "-r", username]))  # rollback
        raise RuntimeError(f"chpasswd failed: {err or out}")

    # 3. set native Linux expiry (chage -E) so PAM blocks login after that date
    rc, out, err = _run(_sudo(["chage", "-E", expires_date, username]))
    if rc != 0:
        _run(_sudo(["userdel", "-r", username]))
        raise RuntimeError(f"chage failed: {err or out}")

    # 4. add to sshd group if it exists (optional distro support)
    group = _detect_sshd_group()
    if group:
        _run(_sudo(["usermod", "-aG", group, username]))

    # 5. record in DB
    try:
        uid = pwd.getpwnam(username).pw_uid
    except KeyError:
        _run(_sudo(["userdel", "-r", username]))
        raise RuntimeError(f"user {username} created but pwd lookup failed")

    db.conn.execute(
        "INSERT INTO accounts (username, protocol, status, created_at, expires_at, notes) "
        "VALUES (?, 'ssh', 'active', ?, ?, ?)",
        (username, _now(), expires_at, notes or None))
    aid = db.conn.execute("SELECT id FROM accounts WHERE username=?", (username,)).fetchone()[0]
    db.conn.execute(
        "INSERT INTO ssh_account_map (account_id, linux_username, uid) VALUES (?,?,?)",
        (aid, username, uid))
    db.conn.commit()
    db.log_operation("cli", "ssh.create", username, "ok",
                     f"days={days} expires_at={expires_at}")

    return {
        "username": username,
        "password": password,
        "expires_at": expires_at,
        "expires_date": expires_date,
        "uid": uid,
    }

def list_accounts(db, protocol="ssh", status=None):
    sql = ("SELECT a.id, a.username, a.protocol, a.status, a.created_at, "
           "a.expires_at, a.notes, m.linux_username, m.uid "
           "FROM accounts a LEFT JOIN ssh_account_map m ON a.id = m.account_id "
           "WHERE a.protocol = ?")
    params = [protocol]
    if status:
        sql += " AND a.status = ?"
        params.append(status)
    else:
        sql += " AND a.status != 'deleted'"
    sql += " ORDER BY a.created_at DESC"
    return [dict(r) for r in db.conn.execute(sql, params).fetchall()]

def account_info(db, username):
    row = db.conn.execute(
        "SELECT a.*, m.linux_username, m.uid, m.shell "
        "FROM accounts a LEFT JOIN ssh_account_map m ON a.id = m.account_id "
        "WHERE a.username = ?", (username,)).fetchone()
    if not row:
        return None
    info = dict(row)
    # real OS state for verification
    linux_username = info.get("linux_username") or username
    info["linux_username"] = linux_username
    try:
        pw = pwd.getpwnam(linux_username)
        info["os_exists"] = True
        info["os_uid"] = getattr(pw, "pw_uid", None)
        info["os_shell"] = getattr(pw, "pw_shell", "")
        info["os_home"] = getattr(pw, "pw_dir", "")
    except Exception:
        info["os_exists"] = False
    rc, out, _ = _run(_sudo(["chage", "-l", linux_username]))
    if rc == 0:
        for line in out.splitlines():
            if "Account expires" in line:
                info["chage_expires"] = line.split(":", 1)[1].strip()
                break
    return info

def delete_ssh_account(db, username, keep_home=False):
    info = account_info(db, username)
    if not info:
        raise ValueError(f"account '{username}' not found in DB")
    linux_username = info.get("linux_username") or username
    args = ["userdel"] + ([] if keep_home else ["-r"]) + [linux_username]
    rc, out, err = _run(_sudo(args))
    # userdel returns 6 if user already gone — treat that as OK
    if rc not in (0, 6):
        raise RuntimeError(f"userdel failed: {err or out}")
    db.conn.execute("UPDATE accounts SET status='deleted' WHERE username=?", (username,))
    db.conn.commit()
    db.log_operation("cli", "ssh.delete", username, "ok", f"keep_home={keep_home}")
    return {"username": username, "deleted": True}

def renew_ssh_account(db, username, days=30):
    info = account_info(db, username)
    if not info:
        raise ValueError(f"account '{username}' not found in DB")
    if info["status"] == "deleted":
        raise ValueError(f"cannot renew deleted account '{username}'")
    expires_dt = datetime.now(timezone.utc) + timedelta(days=days)
    expires_at = expires_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_date = expires_dt.strftime("%Y-%m-%d")
    rc, out, err = _run(_sudo(["chage", "-E", expires_date, username]))
    if rc != 0:
        raise RuntimeError(f"chage failed: {err or out}")
    db.conn.execute(
        "UPDATE accounts SET expires_at = ?, status = 'active' WHERE username = ?",
        (expires_at, username))
    db.conn.commit()
    db.log_operation("cli", "ssh.renew", username, "ok",
                     f"days={days} expires_at={expires_at}")
    return {"username": username, "expires_at": expires_at, "expires_date": expires_date}

def expire_due_accounts(db):
    """Find accounts whose expires_at is in the past and lock them."""
    now = _now()
    due = db.conn.execute(
        "SELECT a.id, a.username FROM accounts a "
        "WHERE a.protocol='ssh' AND a.status='active' AND a.expires_at IS NOT NULL "
        "AND a.expires_at <= ?", (now,)).fetchall()
    results = []
    for row in due:
        username = row["username"]
        rc, out, err = _run(_sudo(["usermod", "-L", username]))
        if rc not in (0, 6):
            results.append({"username": username, "ok": False, "detail": err or out})
            continue
        db.conn.execute("UPDATE accounts SET status='expired' WHERE username=?", (username,))
        db.conn.commit()
        db.log_operation("worker", "ssh.expire", username, "ok")
        results.append({"username": username, "ok": True})
    return results

# --- Phase 2c.1: protocol-aware functions + reuse of deleted rows ---

def account_info(db, username):
    row = db.conn.execute(
        "SELECT a.*, m.linux_username, m.uid, m.shell "
        "FROM accounts a LEFT JOIN ssh_account_map m ON a.id = m.account_id "
        "WHERE a.username = ? AND a.protocol = 'ssh'", (username,)).fetchone()
    if not row:
        return None
    info = dict(row)
    linux_username = info.get("linux_username") or username
    info["linux_username"] = linux_username
    try:
        pw = pwd.getpwnam(linux_username)
        info["os_exists"] = True
        info["os_uid"] = getattr(pw, "pw_uid", None)
        info["os_shell"] = getattr(pw, "pw_shell", "")
        info["os_home"] = getattr(pw, "pw_dir", "")
    except Exception:
        info["os_exists"] = False
    rc, out, _ = _run(_sudo(["chage", "-l", linux_username]))
    if rc == 0:
        for line in out.splitlines():
            if "Account expires" in line:
                info["chage_expires"] = line.split(":", 1)[1].strip()
                break
    return info

def create_ssh_account(db, username, days=30, password=None, notes="", tunnel_only=False):
    from .account_ux import parse_expiry
    _validate_username(username)
    days, expdate = parse_expiry(days)
    existing = db.conn.execute("SELECT id, status FROM accounts WHERE username=? AND protocol='ssh'", (username,)).fetchone()
    if existing and existing["status"] != "deleted":
        raise ValueError(f"SSH account '{username}' already exists in DB")
    if password is None: password = _generate_password()
    if not password or len(password) < 3 or len(password) > 12 or any(c in password for c in "\r\n:"):
        raise ValueError("password must be 3 to 12 characters, with no colon or newline")
    expires_at = datetime.combine(expdate, datetime.min.time(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    linux_username = username
    shell = "/usr/sbin/nologin" if tunnel_only else "/bin/bash"
    rc, out, err = _run(_sudo(["useradd", "-m", "-s", shell, linux_username]))
    if rc != 0 and username != username.lower():
        linux_username = username.lower()
        if linux_username in (".", "..") or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,31}", linux_username):
            raise RuntimeError(f"useradd failed: {err or out}")
        rc, out, err = _run(_sudo(["useradd", "-m", "-s", shell, linux_username]))
        if rc == 0: print(f"Linux account created as {linux_username}; SSH login must use {linux_username}")
    if rc != 0: raise RuntimeError(f"useradd failed: {err or out}")
    def rollback(): _run(_sudo(["userdel", "-r", linux_username]))
    rc, out, err = _run(_sudo(["chpasswd"]), input_text=f"{linux_username}:{password}\n")
    if rc != 0: rollback(); raise RuntimeError(f"chpasswd failed: {err or out}")
    rc, out, err = _run(_sudo(["chage", "-E", expdate.isoformat(), linux_username]))
    if rc != 0: rollback(); raise RuntimeError(f"chage failed: {err or out}")
    group = _detect_sshd_group()
    if group: _run(_sudo(["usermod", "-aG", group, linux_username]))
    try: uid = pwd.getpwnam(linux_username).pw_uid
    except KeyError: rollback(); raise RuntimeError(f"user {linux_username} created but pwd lookup failed")
    if existing:
        aid = existing["id"]
        db.conn.execute("UPDATE accounts SET status='active', created_at=?, expires_at=?, notes=? WHERE id=?", (_now(), expires_at, notes or None, aid))
        db.conn.execute("UPDATE ssh_account_map SET linux_username=?, uid=?, shell=? WHERE account_id=?", (linux_username, uid, shell, aid))
    else:
        db.conn.execute("INSERT INTO accounts (username, protocol, status, created_at, expires_at, notes) VALUES (?, 'ssh', 'active', ?, ?, ?)", (username, _now(), expires_at, notes or None))
        aid = db.conn.execute("SELECT id FROM accounts WHERE username=? AND protocol='ssh'", (username,)).fetchone()[0]
        db.conn.execute("INSERT INTO ssh_account_map (account_id, linux_username, uid, shell) VALUES (?,?,?,?)", (aid, linux_username, uid, shell))
    db.conn.commit(); db.log_operation("cli", "ssh.create", username, "ok", f"days={days} expires_at={expires_at}")
    return {"username":username,"linux_username":linux_username,"password":password,"expires_at":expires_at,"expires_date":expdate.isoformat(),"uid":uid,"shell":shell}

def delete_ssh_account(db, username, keep_home=False):
    info = account_info(db, username)
    if not info:
        raise ValueError(f"SSH account '{username}' not found in DB")
    if (info.get("status") or "").lower() == "deleted":
        return {"username": username, "deleted": True, "already": True}
    linux_username = info.get("linux_username") or username
    # End live sessions and remove any speed-limit rules before userdel.
    # userdel fails with "user is currently used by process" while a
    # tunnel/session is still open, which blocked Delete from the bot.
    try:
        from . import limits as lm
        lm.clear_ssh_limit(linux_username)
    except Exception:
        pass
    _run(_sudo(["pkill", "-TERM", "-u", linux_username]))
    args = ["userdel"] + ([] if keep_home else ["-r"]) + [linux_username]
    rc, out, err = _run(_sudo(args))
    if rc not in (0, 6):
        _run(_sudo(["pkill", "-KILL", "-u", linux_username]))
        rc, out, err = _run(_sudo(["userdel", "-f"] + ([] if keep_home else ["-r"])
                                  + [linux_username]))
    os_removed = rc in (0, 6)
    warning = "" if os_removed else (err or out or f"userdel rc={rc}")
    if not os_removed:
        print(f"ssh delete warning for {username}: Linux user '{linux_username}' "
              f"could not be removed: {warning}", flush=True)
    # Remove it from every live list even if the OS cleanup failed.
    db.conn.execute(
        "UPDATE accounts SET status='deleted' WHERE username=? AND protocol='ssh'",
        (username,))
    db.conn.execute(
        "UPDATE protocol_credentials SET active=0 WHERE account_id IN "
        "(SELECT id FROM accounts WHERE username=? AND protocol='ssh')", (username,))
    db.conn.execute(
        "DELETE FROM ssh_tunnel_seen WHERE account_id IN "
        "(SELECT id FROM accounts WHERE username=? AND protocol='ssh')", (username,))
    db.conn.commit()
    db.log_operation("cli", "ssh.delete", username, "ok" if os_removed else "warn",
                     f"keep_home={keep_home} os_removed={os_removed}"
                     + (f" detail={warning}" if warning else ""))
    return {"username": username, "deleted": True, "os_removed": os_removed,
            "warning": warning}

def renew_ssh_account(db, username, days=30):
    info = account_info(db, username)
    if not info:
        raise ValueError(f"SSH account '{username}' not found in DB")
    if info["status"] == "deleted":
        raise ValueError(f"cannot renew deleted account '{username}'")
    expires_dt = datetime.now(timezone.utc) + timedelta(days=days)
    expires_at = expires_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_date = expires_dt.strftime("%Y-%m-%d")
    rc, out, err = _run(_sudo(["chage", "-E", expires_date, username]))
    if rc != 0:
        raise RuntimeError(f"chage failed: {err or out}")
    db.conn.execute(
        "UPDATE accounts SET expires_at=?, status='active' WHERE username=? AND protocol='ssh'",
        (expires_at, username))
    db.conn.commit()
    db.log_operation("cli", "ssh.renew", username, "ok",
                     f"days={days} expires_at={expires_at}")
    return {"username": username, "expires_at": expires_at, "expires_date": expires_date}

def expire_due_accounts(db):
    now = _now()
    due = db.conn.execute(
        "SELECT a.id, a.username, m.linux_username FROM accounts a "
        "LEFT JOIN ssh_account_map m ON m.account_id=a.id "
        "WHERE a.protocol='ssh' AND a.status='active' AND a.expires_at IS NOT NULL "
        "AND expires_at <= ?", (now,)).fetchall()
    results = []
    for row in due:
        username = row["username"]; aid = row["id"]
        linux_username = row["linux_username"] or username
        rc, out, err = _run(_sudo(["usermod", "-L", linux_username]))
        if rc not in (0, 6):
            results.append({"username": username, "ok": False, "detail": err or out})
            continue
        db.conn.execute("UPDATE accounts SET status='expired' WHERE id=?", (aid,))
        db.conn.commit()
        db.log_operation("worker", "ssh.expire", username, "ok")
        results.append({"username": username, "ok": True})
    return results

def renew_ssh_account(db, username, days=30):
    from .account_ux import parse_expiry
    info=account_info(db, username)
    if not info: raise ValueError(f"SSH account '{username}' not found in DB")
    if info["status"] == "deleted": raise ValueError(f"cannot renew deleted account '{username}'")
    days, expdate=parse_expiry(days); expires_at=datetime.combine(expdate, datetime.min.time(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    linux=info.get("linux_username") or username
    rc,out,err=_run(_sudo(["chage","-E",expdate.isoformat(),linux]))
    if rc: raise RuntimeError(f"chage failed: {err or out}")
    _run(_sudo(["usermod","-U",linux]))
    db.conn.execute("UPDATE accounts SET expires_at=?, status='active' WHERE username=? AND protocol='ssh'",(expires_at,username)); db.conn.commit()
    db.log_operation("cli","ssh.renew",username,"ok",f"days={days} expires_at={expires_at}")
    return {"username":username,"expires_at":expires_at,"expires_date":expdate.isoformat()}


def _store_ssh_password(db, username, password):
    import base64
    row = db.conn.execute(
        "SELECT id FROM accounts WHERE username=? AND protocol='ssh'",
        (username,)).fetchone()
    if not row:
        return
    db.conn.execute(
        "INSERT OR REPLACE INTO ssh_password_vault (account_id, password_b64, updated_at) "
        "VALUES (?, ?, ?)",
        (row["id"], base64.b64encode(password.encode()).decode(), _now()))
    db.conn.commit()

def get_ssh_password(db, username):
    import base64
    row = db.conn.execute(
        "SELECT v.password_b64 FROM accounts a "
        "JOIN ssh_password_vault v ON a.id = v.account_id "
        "WHERE a.username=? AND a.protocol='ssh'", (username,)).fetchone()
    if not row:
        return None
    try:
        return base64.b64decode(row["password_b64"]).decode()
    except Exception:
        return None

_orig_create_ssh_account = create_ssh_account

def create_ssh_account(db, username, days=30, password=None, notes="", tunnel_only=False):
    result = _orig_create_ssh_account(db, username, days=days, password=password, notes=notes, tunnel_only=tunnel_only)
    try:
        _store_ssh_password(db, username, result["password"])
    except Exception:
        pass
    return result
