"""Full snapshot backup, verify, restore and rebuild from the database.

The snapshot is one tar.gz file with:
  manifest.json  -- kind, created_at, counts, digest, sha256 of the database
  settings.json  -- safe settings only (server message, VPS expiry date)
  var/lib/deizzen-stack/deizzen.db -- consistent SQLite online snapshot

The bot token is never included. Restore replaces the database, then
rebuilds Linux users and Xray clients from the database rows (old system
configs are never copied over the new install).
"""
import base64
import copy
import hashlib
import io
import json
import os
import socket
import sqlite3
import subprocess
import tarfile
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .db import _default_db_path
from . import backup_manager as bm

KIND = "deizzen-full-snapshot"
VERSION = "2"
DB_ARCNAME = "var/lib/deizzen-stack/deizzen.db"
SINGLE_FILE = "backup-latest.tar.gz"
KEEP_FILES = 7
TELEGRAM_DOWNLOAD_LIMIT = 20 * 1024 * 1024       # getFile limit for bots
SIZE_WARN_BYTES = 18 * 1024 * 1024               # warn before that limit
PINNED_USERS_NAME = "bot-users.json"


def _now(now=None):
    dt = now or datetime.now(timezone.utc)
    if isinstance(dt, str):
        dt = _dt(dt) or datetime.now(timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")


def _run(cmd, timeout=16):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return 1, "", str(exc)


# ------------------------------------------------------------------ counts / digest

def counts(db):
    """Account and bot-user counts shown on the backup screens/captions."""
    ssh = db.conn.execute(
        "SELECT COUNT(*) FROM accounts WHERE protocol='ssh' AND status!='deleted'"
    ).fetchone()[0]
    xray = db.conn.execute(
        "SELECT COUNT(*) FROM accounts WHERE protocol IN ('vless','vmess','trojan') "
        "AND status!='deleted'").fetchone()[0]
    users = db.conn.execute("SELECT COUNT(*) FROM bot_users").fetchone()[0]
    return {"ssh": int(ssh), "xray": int(xray), "users": int(users),
            "accounts": int(ssh) + int(xray)}


# Tables whose contents mean "something changed" for the 2-minute auto backup.
_DIGEST_TABLES = (
    ("accounts", "id,username,protocol,status,created_at,expires_at,quota_bytes,"
                 "notes,auto_renew,rate_limit_kbps,device_limit"),
    ("ssh_account_map", "account_id,linux_username,uid,shell"),
    ("protocol_credentials", "account_id,protocol,credential,active"),
    ("ssh_password_vault", "account_id,password_b64,updated_at"),
    ("bot_users", "*"),
    ("bot_plans", "*"),
    ("bot_ownership", "*"),
    ("bot_trial_accounts", "*"),
    ("bot_subscriptions", "*"),
    ("bot_renewals", "*"),
    ("bot_topups", "*"),
    ("bot_paid_orders", "*"),
    ("bot_paid_subs", "*"),
    ("bot_paid_sub_accounts", "*"),
    ("bot_paid_reminders", "*"),
    ("bot_settings", "*"),
    ("bot_referrals", "*"),
    ("bot_torrent_attempts", "*"),
    ("bot_maintenance_notices", "*"),
)


# Settings that hold bot runtime state (backup markers, reminder markers,
# alert state, ...) are left out of the digest: saving them must never look
# like a data change and start a backup loop.
_VOLATILE_SETTING_PREFIXES = ("backup_", "vps_", "alert", "torrent", "ref_",
                              "maint", "sales_", "hc_report", "trial_", "notice")


def digest(db):
    """Stable hash of meaningful state (no usage counters, logs or chats)."""
    h = hashlib.sha256()
    existing = {r[0] for r in db.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    for table, cols in _DIGEST_TABLES:
        if table not in existing:
            continue
        order = "id" if table in ("accounts", "bot_paid_orders", "bot_paid_subs",
                                  "bot_maintenance_notices") else "1"
        if table in ("ssh_account_map", "ssh_password_vault"):
            order = "account_id"
        if table == "bot_settings":
            order = "key"
        try:
            if table == "bot_settings":
                rows = [r for r in db.conn.execute(
                    "SELECT key, value FROM bot_settings ORDER BY key")
                    if not str(r[0]).startswith(_VOLATILE_SETTING_PREFIXES)]
            else:
                rows = db.conn.execute(
                    f"SELECT {cols} FROM {table} ORDER BY {order}").fetchall()
        except sqlite3.Error:
            rows = db.conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
        h.update(table.encode())
        for row in rows:
            h.update(json.dumps(list(row), default=str).encode())
        h.update(b"\n")
    try:
        from . import state as state_mod
        st = state_mod.load()
        h.update(str(st.get("SERVER_MESSAGE", "")).encode())
        h.update(str(st.get("VPS_EXPIRY", "")).encode())
    except Exception:
        pass
    return h.hexdigest()


def snapshot_settings():
    """Only safe settings; the bot token and secrets stay out."""
    try:
        from . import state as state_mod
        st = state_mod.load()
    except Exception:
        st = {}
    try:
        from . import banner as bn
        server_message = bn.get_message()
    except Exception:
        server_message = st.get("SERVER_MESSAGE", "") or ""
    return {
        "SERVER_MESSAGE": server_message or "",
        "VPS_EXPIRY": st.get("VPS_EXPIRY", "") or "",
    }


# ------------------------------------------------------------------ create / list / prune

def _db_snapshot_to(path, target_file):
    src = sqlite3.connect(str(path), timeout=10)
    try:
        dst = sqlite3.connect(str(target_file))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def create_snapshot(db=None, notes="", target_dir=None, now=None, single=False):
    """Create one consistent full snapshot tar.gz.

    With ``single=True`` the fixed file ``backup-latest.tar.gz`` is replaced
    atomically. A failed backup leaves the previous good file untouched.
    Returns dict: filename, path, size_bytes, created_at, counts, digest,
    sha256, empty, settings.
    """
    from .db import DB
    own = db is None
    if own:
        db = DB()
    bdir = Path(target_dir) if target_dir else bm.backups_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    ts = _ts()
    if single:
        filename = SINGLE_FILE
        target = bdir / filename
    else:
        filename = f"backup-{ts}.tar.gz"
        target = bdir / filename
        if target.exists():
            i = 1
            while target.exists():
                filename = f"backup-{ts}-{i}.tar.gz"
                target = bdir / filename
                i += 1
    tmpdir = Path(tempfile.mkdtemp(prefix="deizzen-snapshot-"))
    write_target = target
    if single:
        fd, tmp_name = tempfile.mkstemp(prefix=f".{SINGLE_FILE}.", suffix=".tmp", dir=str(bdir))
        os.close(fd)
        write_target = Path(tmp_name)
    try:
        snap_db = tmpdir / "deizzen.db"
        _db_snapshot_to(db.path, snap_db)
        size = snap_db.stat().st_size
        h = hashlib.sha256()
        with open(snap_db, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        sha = h.hexdigest()
        cnt = counts(db)
        created = _now(now)
        settings = snapshot_settings()
        manifest = {
            "version": VERSION, "kind": KIND, "created_at": created,
            "notes": notes or "", "hostname": socket.gethostname(),
            "counts": cnt, "digest": digest(db),
            "db_sha256": sha, "db_size": size,
            "empty": (cnt["accounts"] == 0 and cnt["users"] == 0),
            "bot_token_included": False,
        }
        try:
            os.chmod(snap_db, 0o600)
        except OSError:
            pass
        with tarfile.open(write_target, "w:gz") as tf:
            for name, payload in (
                    ("manifest.json", json.dumps(manifest, indent=2).encode() + b"\n"),
                    ("settings.json", json.dumps(settings, indent=2).encode() + b"\n")):
                info = tarfile.TarInfo(name=name)
                info.size = len(payload)
                info.mode = 0o600
                tf.addfile(info, io.BytesIO(payload))
            tf.add(str(snap_db), arcname=DB_ARCNAME)
        try:
            os.chmod(write_target, 0o600)
        except OSError:
            pass
        if single:
            os.replace(write_target, target)
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
        return {
            "filename": filename, "path": str(target),
            "size_bytes": target.stat().st_size,
            "created_at": created, "counts": cnt, "digest": manifest["digest"],
            "sha256": sha, "empty": manifest["empty"], "settings": settings,
            "kind": KIND,
        }
    except Exception:
        try:
            write_target.unlink()
        except OSError:
            pass
        if not single:
            try:
                target.unlink()
            except OSError:
                pass
        raise
    finally:
        try:
            for p in tmpdir.rglob("*"):
                if p.is_file():
                    p.unlink()
            tmpdir.rmdir()
        except OSError:
            pass
        if own:
            db.close()


def prune_snapshots(keep=KEEP_FILES, target_dir=None):
    """Delete old backup-* files, keeping the newest ``keep``."""
    bdir = Path(target_dir) if target_dir else bm.backups_dir()
    files = sorted(bdir.glob("backup-*.tar.gz"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    removed = []
    for p in files[max(0, int(keep)):]:
        try:
            p.unlink()
            removed.append(p.name)
        except OSError:
            pass
    return removed


def prune_single_snapshots(target_dir=None):
    """Keep the one full backup file and remove older full snapshots.

    Legacy tar backups (safety backups) are left alone; only files with the
    full-snapshot manifest are removed.
    """
    bdir = Path(target_dir) if target_dir else bm.backups_dir()
    removed = []
    for p in bdir.glob("backup-*.tar.gz"):
        if p.name == SINGLE_FILE:
            continue
        try:
            with tarfile.open(p, "r:gz") as tf:
                manifest = json.loads(tf.extractfile("manifest.json").read().decode())
            if not isinstance(manifest, dict) or manifest.get("kind") != KIND:
                continue
        except Exception:
            continue
        try:
            p.unlink()
            removed.append(p.name)
        except OSError:
            pass
    return removed


def list_snapshots(target_dir=None, limit=None):
    """Newest first; both full snapshots and legacy backups are listed."""
    bdir = Path(target_dir) if target_dir else bm.backups_dir()
    rows = []
    for p in sorted(bdir.glob("*.tar.gz"),
                    key=lambda x: x.stat().st_mtime, reverse=True):
        if not (p.name.startswith("backup-") or p.name.startswith("pre-restore-")):
            continue
        info = {"filename": p.name, "path": str(p),
                "size_bytes": p.stat().st_size,
                "modified_at": datetime.fromtimestamp(
                    p.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "kind": "legacy", "manifest": None, "counts": None,
                "created_at": None, "error": None}
        try:
            with tarfile.open(p, "r:gz") as tf:
                try:
                    m = tf.getmember("manifest.json")
                    manifest = json.loads(tf.extractfile(m).read().decode())
                except KeyError:
                    manifest = None
                info["manifest"] = manifest
                if isinstance(manifest, dict) and manifest.get("kind") == KIND:
                    info["kind"] = "snapshot"
                    info["counts"] = manifest.get("counts")
                    info["created_at"] = manifest.get("created_at")
        except Exception as exc:
            info["error"] = str(exc)
        rows.append(info)
    return rows[:limit] if limit else rows


# ------------------------------------------------------------------ verify / restore

def verify_snapshot(path):
    """Check a snapshot file before using it. Returns (ok, detail, meta)."""
    path = Path(path)
    if not path.exists():
        return False, "backup file not found", {}
    tmpdir = Path(tempfile.mkdtemp(prefix="deizzen-verify-"))
    try:
        try:
            with tarfile.open(path, "r:gz") as tf:
                names = tf.getnames()
                if "manifest.json" not in names:
                    return False, "backup manifest is missing", {}
                manifest = json.loads(tf.extractfile("manifest.json").read().decode())
                if not isinstance(manifest, dict):
                    return False, "backup manifest is damaged", {}
                if manifest.get("kind") != KIND:
                    # Legacy tar: it needs the database member to be valid.
                    if DB_ARCNAME not in names:
                        return False, "backup does not contain a database", {}
                    tf.extractall(tmpdir, filter="data")
                    manifest = dict(manifest)
                    manifest.setdefault("kind", "legacy")
                else:
                    for member in ("settings.json", DB_ARCNAME):
                        if member not in names:
                            return False, f"backup member missing: {member}", {}
                    tf.extractall(tmpdir, filter="data")
        except Exception as exc:
            return False, f"backup file is damaged: {exc}", {}
        db_file = tmpdir / DB_ARCNAME
        if not db_file.exists() or db_file.stat().st_size == 0:
            return False, "backup database is missing or empty", {}
        try:
            conn = sqlite3.connect(str(db_file))
            try:
                r = conn.execute("PRAGMA integrity_check").fetchone()
                if not r or r[0] != "ok":
                    return False, f"backup database integrity check failed: {r}", {}
                has_users = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='bot_users'"
                ).fetchone()
                if not has_users:
                    return False, "backup database has no bot users table", {}
                meta_counts = {"ssh": 0, "xray": 0, "users": 0}
                try:
                    meta_counts["ssh"] = int(conn.execute(
                        "SELECT COUNT(*) FROM accounts WHERE protocol='ssh' "
                        "AND status!='deleted'").fetchone()[0])
                    meta_counts["xray"] = int(conn.execute(
                        "SELECT COUNT(*) FROM accounts WHERE protocol IN "
                        "('vless','vmess','trojan') AND status!='deleted'").fetchone()[0])
                    meta_counts["users"] = int(conn.execute(
                        "SELECT COUNT(*) FROM bot_users").fetchone()[0])
                except sqlite3.Error:
                    pass
            finally:
                conn.close()
        except sqlite3.Error as exc:
            return False, f"backup database cannot be read: {exc}", {}
        if manifest.get("kind") == KIND and manifest.get("db_sha256"):
            h = hashlib.sha256()
            with open(db_file, "rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    h.update(chunk)
            if h.hexdigest() != manifest["db_sha256"]:
                return False, "backup database checksum does not match the manifest", {}
        settings = {}
        try:
            settings = json.loads((tmpdir / "settings.json").read_text(encoding="utf-8"))
        except Exception:
            settings = {}
        meta = dict(manifest)
        meta["counts"] = manifest.get("counts") or {
            **meta_counts, "accounts": meta_counts["ssh"] + meta_counts["xray"]}
        meta.setdefault("created_at", manifest.get("created_at") or "")
        meta["settings"] = settings
        cnt = meta.get("counts") or {}
        if int(cnt.get("accounts") or 0) == 0 and int(cnt.get("users") or 0) == 0:
            return False, "backup is empty — it will not replace current data", {}
        return True, "ok", meta
    finally:
        try:
            for p in sorted(tmpdir.rglob("*"), reverse=True):
                if p.is_file():
                    p.unlink()
                elif p.is_dir():
                    p.rmdir()
            tmpdir.rmdir()
        except OSError:
            pass


def _extract_db(path, tmpdir):
    with tarfile.open(path, "r:gz") as tf:
        try:
            member = tf.getmember(DB_ARCNAME)
        except KeyError:
            raise ValueError("backup does not contain a database")
        fh = tf.extractfile(member)
        dest = Path(tmpdir) / "deizzen.db"
        dest.write_bytes(fh.read())
        return dest


def restore_snapshot(path, db_path=None, new_vps=True):
    """Verify, take a safety backup, restore the DB and apply safe settings.

    The VPS expiry date is cleared (new server). systemd/nginx files from
    old servers are never copied: rebuild_from_db() recreates the service
    data from the restored database.
    """
    ok, detail, meta = verify_snapshot(path)
    if not ok:
        raise RuntimeError(detail)
    safety = None
    try:
        safety = bm.create_backup(notes=f"pre-restore before {Path(path).name}")
    except Exception:
        safety = {"filename": None}
    target = Path(db_path or _default_db_path())
    target.parent.mkdir(parents=True, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(prefix="deizzen-restore-"))
    try:
        db_src = _extract_db(path, tmpdir)
        src = sqlite3.connect(str(db_src))
        try:
            dst = sqlite3.connect(str(target), timeout=10)
            try:
                src.backup(dst)
                try:
                    dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
            finally:
                dst.close()
        finally:
            src.close()
    finally:
        try:
            for p in tmpdir.rglob("*"):
                if p.is_file():
                    p.unlink()
            tmpdir.rmdir()
        except OSError:
            pass
    # Safe settings: server message comes back; VPS expiry is cleared.
    from . import state as state_mod
    settings = meta.get("settings") or {}
    try:
        st = state_mod.load()
        if settings.get("SERVER_MESSAGE"):
            st["SERVER_MESSAGE"] = settings["SERVER_MESSAGE"]
        if new_vps:
            st["VPS_EXPIRY"] = ""
        state_mod.save(st)
    except Exception:
        pass
    return {"ok": True, "filename": Path(path).name,
            "safety_backup": safety.get("filename") if safety else None,
            "created_at": meta.get("created_at") or "",
            "counts": meta.get("counts") or {},
            "settings": settings, "new_vps": bool(new_vps)}


# ------------------------------------------------------------------ rebuild from DB

def _rebuild_ssh_account(db, row, map_row, results):
    from . import ssh_accounts as sshmod
    username = row["username"]
    linux = (map_row["linux_username"] if map_row and map_row["linux_username"]
             else username)
    shell = (map_row["shell"] if map_row and map_row["shell"] else "/bin/bash")
    try:
        pwd_row = sshmod.pwd.getpwnam(linux)
    except KeyError:
        pwd_row = None
    except Exception:
        pwd_row = None
    ours = pwd_row is not None and map_row is not None
    if pwd_row is not None and not ours:
        results["failed"].append({"username": username, "protocol": "ssh",
                                  "reason": "system user already exists and is not in the backup"})
        return
    password = None
    try:
        password = sshmod.get_ssh_password(db, username)
    except Exception:
        password = None
    if not password:
        results["failed"].append({"username": username, "protocol": "ssh",
                                  "reason": "no stored password"})
        results["no_password"].append(username)
        return
    if pwd_row is None:
        rc, out, err = sshmod._run(
            sshmod._sudo(["useradd", "-m", "-s", shell, linux]))
        if rc != 0 and linux != linux.lower():
            linux = linux.lower()
            rc, out, err = sshmod._run(
                sshmod._sudo(["useradd", "-m", "-s", shell, linux]))
        if rc != 0:
            results["failed"].append({"username": username, "protocol": "ssh",
                                      "reason": f"useradd failed: {err or out}"})
            return
        try:
            pwd_row = sshmod.pwd.getpwnam(linux)
        except Exception:
            pwd_row = None
    else:
        sshmod._run(sshmod._sudo(["usermod", "-s", shell, linux]))
    rc, out, err = sshmod._run(sshmod._sudo(["chpasswd"]),
                               input_text=f"{linux}:{password}\n")
    if rc != 0:
        results["failed"].append({"username": username, "protocol": "ssh",
                                  "reason": f"chpasswd failed: {err or out}"})
        return
    expires = row["expires_at"]
    if expires:
        rc, out, err = sshmod._run(
            sshmod._sudo(["chage", "-E", str(expires)[:10], linux]))
        if rc != 0:
            results["failed"].append({"username": username, "protocol": "ssh",
                                      "reason": f"chage failed: {err or out}"})
            return
    else:
        sshmod._run(sshmod._sudo(["chage", "-E", "-1", linux]))
    group = None
    try:
        group = sshmod._detect_sshd_group()
    except Exception:
        group = None
    if group:
        sshmod._run(sshmod._sudo(["usermod", "-aG", group, linux]))
    status = (row["status"] or "active").lower()
    sshmod._run(sshmod._sudo(["usermod", "-U" if status == "active" else "-L", linux]))
    try:
        uid = pwd_row.pw_uid if pwd_row is not None else 0
    except Exception:
        uid = 0
    if map_row is not None:
        db.conn.execute(
            "UPDATE ssh_account_map SET linux_username=?, uid=?, shell=? WHERE account_id=?",
            (linux, uid, shell, row["id"]))
    else:
        db.conn.execute(
            "INSERT OR REPLACE INTO ssh_account_map(account_id, linux_username, uid, shell) "
            "VALUES (?,?,?,?)", (row["id"], linux, uid, shell))
    db.conn.commit()
    try:
        from . import limits as lm
        kbps = int(row["rate_limit_kbps"] or 0)
        if kbps > 0:
            lm.apply_ssh_limit(linux, kbps)
        else:
            lm.clear_ssh_limit(linux)
    except Exception:
        pass
    results["restored"] += 1
    results["ok_accounts"].append(("ssh", username))


def _rebuild_xray(db, results, only=None):
    from . import xray_accounts as xa
    rows = db.conn.execute(
        "SELECT a.*, c.credential FROM accounts a LEFT JOIN protocol_credentials c "
        "ON c.account_id=a.id AND c.protocol=a.protocol "
        "WHERE a.protocol IN ('vless','vmess','trojan') AND a.status!='deleted' "
        "ORDER BY a.id").fetchall()
    if only is not None:
        rows = [r for r in rows if (r["protocol"], r["username"]) in only]
    if not rows:
        return
    cfg_path = xa.xray_config_path()
    try:
        cfg = xa._load_config(cfg_path)
    except Exception as exc:
        for r in rows:
            results["failed"].append({"username": r["username"], "protocol": r["protocol"],
                                      "reason": f"xray config unreadable: {exc}"})
        return
    previous = copy.deepcopy(cfg)
    changed = False
    valid_rows = []
    for r in rows:
        protocol = r["protocol"]
        username = r["username"]
        inbound = xa._find_inbound(cfg, protocol)
        if not inbound:
            results["failed"].append({"username": username, "protocol": protocol,
                                      "reason": "no inbound in xray config"})
            continue
        if not r["credential"]:
            results["failed"].append({"username": username, "protocol": protocol,
                                      "reason": "no stored credential"})
            continue
        email = f"{username}@{protocol}"
        clients = inbound.setdefault("settings", {}).setdefault("clients", [])
        old_entry = next((c for c in clients if c.get("email") == email), None)
        want = (r["status"] or "").lower() == "active"
        entry = xa._client_entry(protocol, username, r["credential"]) if want else None
        if old_entry != entry:
            inbound["settings"]["clients"] = [
                c for c in clients if c.get("email") != email]
            if entry is not None:
                inbound["settings"]["clients"].append(entry)
            changed = True
        valid_rows.append(r)
    if changed:
        try:
            xa._save_validate_activate(cfg, cfg_path, previous)
        except Exception as exc:
            for r in valid_rows:
                results["failed"].append({"username": r["username"], "protocol": r["protocol"],
                                          "reason": f"xray apply failed: {exc}"})
            return
    for r in valid_rows:
        results["restored"] += 1
        results["ok_accounts"].append((r["protocol"], r["username"]))


def rebuild_from_db(db, retry_only=None):
    """Recreate Linux users, Xray clients, limits and banner from the DB.

    Idempotent: safe to run twice. ``retry_only`` is an optional list of
    (protocol, username) pairs to try again after a failed restore.
    """
    results = {"restored": 0, "failed": [], "no_password": [],
               "ok_accounts": [], "banner": None}
    only = set(retry_only) if retry_only else None

    ssh_rows = db.conn.execute(
        "SELECT a.*, m.linux_username, m.uid, m.shell FROM accounts a "
        "LEFT JOIN ssh_account_map m ON m.account_id=a.id "
        "WHERE a.protocol='ssh' AND a.status!='deleted' ORDER BY a.id").fetchall()
    for r in ssh_rows:
        if only is not None and ("ssh", r["username"]) not in only:
            continue
        map_row = ({"linux_username": r["linux_username"], "uid": r["uid"],
                    "shell": r["shell"]} if r["linux_username"] is not None else None)
        try:
            _rebuild_ssh_account(db, r, map_row, results)
        except Exception as exc:
            results["failed"].append({"username": r["username"], "protocol": "ssh",
                                      "reason": str(exc)})
    if only is None or any(p != "ssh" for p, _u in only):
        try:
            _rebuild_xray(db, results, only=only)
        except Exception as exc:
            results["failed"].append({"username": "xray", "protocol": "xray",
                                      "reason": str(exc)})
    # Server message: re-apply the saved banner when one exists.
    try:
        from . import banner as bn
        msg = bn.get_message()
        if msg:
            res = bn.set_message(msg)
            results["banner"] = bool(res.get("saved", True)) if isinstance(res, dict) else True
        else:
            results["banner"] = True
    except Exception as exc:
        results["banner"] = False
        results["banner_error"] = str(exc)
    results["ok"] = not results["failed"]
    return results


# ------------------------------------------------------------------ connection tests

def run_connection_tests(domain=None, timeout=4):
    """Check the services and listener before calling the restore 'working'."""
    checks = []
    for label, unit in (("SSH", "ssh"), ("Xray", "xray"), ("Nginx", "nginx")):
        rc, out, _ = _run(["systemctl", "is-active", unit], timeout=timeout)
        checks.append((label, rc == 0 or out == "active", out or "unknown"))
    # SSH banner on the local port (a real login test would need sshpass and
    # a known account password; the banner proves sshd accepts connections).
    ssh_ok = False
    try:
        with socket.create_connection(("127.0.0.1", 22), timeout=timeout) as sock:
            banner = sock.recv(64)
            ssh_ok = banner.startswith(b"SSH-")
    except Exception:
        ssh_ok = False
    checks.append(("SSH login banner", ssh_ok, "SSH-" if ssh_ok else "no banner"))
    xray_cfg_ok = False
    try:
        from . import xray_accounts as xa
        xray_cfg_ok, detail = xa._validate_config()
        checks.append(("Xray config", bool(xray_cfg_ok), str(detail or "ok")))
    except Exception as exc:
        checks.append(("Xray config", False, str(exc)))
    working = all(bool(ok) for _label, ok, _detail in checks)
    return {"working": working, "domain": domain or "", "checks": checks}


# ------------------------------------------------------------------ down days

def apply_down_days(db, days, restore_key):
    """Add days once per restore to accounts that were active at restore."""
    from . import bot_store as bs
    try:
        days = int(days)
    except (TypeError, ValueError):
        return 0
    key = str(restore_key or "")
    if bs.get_setting(db, "backup_days_key", "") == key and key:
        return 0
    changed = 0
    if days > 0:
        rows = db.conn.execute(
            "SELECT id, expires_at FROM accounts WHERE status='active' "
            "AND expires_at IS NOT NULL AND expires_at != ''").fetchall()
        for r in rows:
            dt = _dt(r["expires_at"])
            if not dt:
                continue
            new_exp = _now(dt + timedelta(days=days))
            db.conn.execute("UPDATE accounts SET expires_at=? WHERE id=?",
                            (new_exp, r["id"]))
            changed += 1
        subs = db.conn.execute(
            "SELECT id, expires_at FROM bot_paid_subs WHERE status='active' "
            "AND expires_at IS NOT NULL AND expires_at != ''").fetchall()
        for r in subs:
            dt = _dt(r["expires_at"])
            if not dt:
                continue
            db.conn.execute("UPDATE bot_paid_subs SET expires_at=?, updated_at=? WHERE id=?",
                            (_now(dt + timedelta(days=days)), _now(), r["id"]))
        db.conn.commit()
    bs.set_setting(db, "backup_days_key", key)
    return changed


# ------------------------------------------------------------------ Telegram pin helpers

def _api_call(api, method, payload):
    fn = getattr(api, "_call", None)
    if callable(fn):
        try:
            return fn(method, payload, timeout=20)
        except Exception:
            return None
    if method == "getChat":
        for name in ("get_chat", "getChat"):
            f = getattr(api, name, None)
            if callable(f):
                try:
                    return f(payload.get("chat_id"))
                except Exception:
                    return None
    if method == "pinChatMessage":
        for name in ("pin_message", "pin_chat_message"):
            f = getattr(api, name, None)
            if callable(f):
                try:
                    return f(payload.get("chat_id"), payload.get("message_id"))
                except Exception:
                    return None
    return None


def _doc_from_message(msg):
    if not isinstance(msg, dict):
        return None
    if isinstance(msg.get("result"), dict):
        msg = msg["result"]
    doc = msg.get("document") if isinstance(msg.get("document"), dict) else None
    if doc is None:
        return None
    return doc


def _edit_pinned_document(api, admin_id, msg_id, filename, raw_bytes, caption):
    """Replace the file inside the existing pinned message (same message).

    Returns the result dict when Telegram accepted the edit, else None so
    the caller can fall back to send + pin + delete.
    """
    fn = getattr(api, "edit_document_message", None)
    if not callable(fn) or not msg_id:
        return None
    try:
        res = fn(int(admin_id), int(msg_id), filename, raw_bytes, caption=caption)
    except Exception:
        return None
    if not isinstance(res, dict) or res.get("ok") is False:
        return None
    result = res.get("result") if isinstance(res.get("result"), dict) else res
    mid = result.get("message_id") if isinstance(result, dict) else None
    if res.get("ok") is True or mid is not None:
        return {"message_id": mid or int(msg_id),
                "document": _doc_from_message(res) or {"file_name": filename},
                "edited": True}
    return None


def upload_and_pin(api, admin_id, filename, raw_bytes, caption, old_msg_id=None):
    """Keep one pinned backup: update its file in place, or replace it."""
    if old_msg_id:
        edited = _edit_pinned_document(api, admin_id, old_msg_id, filename,
                                       raw_bytes, caption)
        if edited:
            # Keep the updated message pinned (a no-op when it already is).
            _api_call(api, "pinChatMessage", {
                "chat_id": int(admin_id), "message_id": edited["message_id"],
                "disable_notification": True})
            return edited
    result = api.send_document(int(admin_id), filename, raw_bytes, caption=caption)
    doc = _doc_from_message(result)
    msg_id = result.get("result", {}).get("message_id") if isinstance(result, dict) else None
    if msg_id is None and isinstance(result, dict):
        msg_id = result.get("message_id")
    # Some fakes/APIs return no message id; the state still records the file.
    if msg_id is not None:
        _api_call(api, "pinChatMessage", {
            "chat_id": int(admin_id), "message_id": msg_id,
            "disable_notification": True})
        if old_msg_id and int(old_msg_id) != int(msg_id):
            del_fn = getattr(api, "delete_message", None)
            if callable(del_fn):
                try:
                    del_fn(int(admin_id), int(old_msg_id))
                except Exception:
                    pass
    return {"message_id": msg_id, "document": doc or {}}


def find_pinned_backup(api, admin_id):
    """Return the pinned backup document in the admin chat, if any."""
    chat = _api_call(api, "getChat", {"chat_id": int(admin_id)})
    if isinstance(chat, dict) and isinstance(chat.get("result"), dict):
        chat = chat["result"]
    if not isinstance(chat, dict):
        return None
    pin = chat.get("pinned_message") or {}
    doc = pin.get("document") if isinstance(pin, dict) else None
    if not isinstance(doc, dict):
        return None
    name = doc.get("file_name") or ""
    if name == PINNED_USERS_NAME:
        kind = "users"
    elif name.startswith("backup-") and name.endswith(".tar.gz"):
        kind = "snapshot"
    else:
        return None
    return {"kind": kind, "file_name": name, "file_id": doc.get("file_id"),
            "message_id": pin.get("message_id"),
            "caption": pin.get("caption") or ""}


def download_pinned_backup(api, doc, dest_dir):
    """Download a pinned file through Telegram getFile; returns local path."""
    file_id = (doc or {}).get("file_id")
    if not file_id:
        raise RuntimeError("pinned backup has no file_id")
    info = _api_call(api, "getFile", {"file_id": file_id})
    if isinstance(info, dict) and isinstance(info.get("result"), dict):
        info = info["result"]
    file_path = (info or {}).get("file_path")
    if not file_path:
        raise RuntimeError("Telegram getFile returned no file path")
    raw = None
    downloader = getattr(api, "download_file", None)
    if callable(downloader):
        raw = downloader(file_path)
    elif hasattr(api, "_request"):
        raw = api._request(f"{api.base}/file/bot{api.token}/{str(file_path).lstrip('/')}")
    if raw is None:
        raise RuntimeError("could not download the pinned backup")
    dest = Path(dest_dir) / Path(doc.get("file_name") or "pinned-backup").name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(raw)
    return str(dest)


def parse_admin_time(ts, tz_name="Africa/Nairobi"):
    """'28 Dec 2026, 14:05' in the admin's timezone."""
    dt = _dt(ts)
    if not dt:
        return "—"
    try:
        from zoneinfo import ZoneInfo
        dt = dt.astimezone(ZoneInfo(tz_name or "Africa/Nairobi"))
    except Exception:
        try:
            dt = dt.astimezone(ZoneInfo("Africa/Nairobi"))
        except Exception:
            pass
    return dt.strftime("%d %b %Y, %H:%M")


def short_admin_time(ts, tz_name="Africa/Nairobi", now=None):
    """'today, 14:05' / 'yesterday, 14:05' / '28 Dec, 14:05'."""
    dt = _dt(ts)
    if not dt:
        return "never"
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(tz_name or "Africa/Nairobi")
    except Exception:
        tz = timezone.utc
    local = dt.astimezone(tz)
    now_dt = (now or datetime.now(timezone.utc))
    if isinstance(now_dt, str):
        now_dt = _dt(now_dt) or datetime.now(timezone.utc)
    local_now = now_dt.astimezone(tz)
    day_delta = (local_now.date() - local.date()).days
    if day_delta == 0:
        prefix = "today"
    elif day_delta == 1:
        prefix = "yesterday"
    else:
        prefix = local.strftime("%d %b")
    return f"{prefix}, {local.strftime('%H:%M')}"


def pinned_caption(created_at, cnt, tz_name="Africa/Nairobi"):
    return ("💾 " + parse_admin_time(created_at, tz_name) + "\n"
            f"🔐 {int(cnt.get('ssh', 0))} SSH | ⚡ {int(cnt.get('xray', 0))} Xray | "
            f"🤖 {int(cnt.get('users', 0))} users\n"
            "⚠️ Contains passwords. Do not forward.")


def restore_key_for(filename, created_at=""):
    return f"{filename}|{created_at}"


def _b64(data):
    return base64.b64encode(data).decode()
