"""Deizzen Stack backup manager — create, list, inspect, restore, delete."""
import glob
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .db import _default_db_path

VERSION = "1"

def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")

def backups_dir():
    env = os.environ.get("DEIZZEN_BACKUP_DIR")
    if env:
        p = Path(env); p.mkdir(parents=True, exist_ok=True); return p
    canonical = Path("/var/lib/deizzen-stack/backups")
    try:
        canonical.mkdir(parents=True, exist_ok=True)
        t = canonical / ".write-test"; t.touch(); t.unlink()
        return canonical
    except (PermissionError, OSError):
        fallback = Path.home() / ".local" / "share" / "deizzen-stack" / "backups"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

def _source_candidates():
    candidates = []
    db_path = _default_db_path()
    if Path(db_path).exists():
        candidates.append(("var/lib/deizzen-stack/deizzen.db", Path(db_path), "db"))
    for p in ["/usr/local/etc/xray/config.json"]:
        if Path(p).exists():
            candidates.append((p.lstrip("/"), Path(p), "config"))
    es = Path("/etc/deizzen-stack")
    if es.exists() and es.is_dir():
        for f in es.rglob("*"):
            if f.is_file():
                # Never include the bot token (or any secret env file).
                if f.name in ("bot.env", ".bot.env") or f.name.endswith(".env"):
                    continue
                try:
                    head = f.read_bytes()[:4096]
                    if b"BOT_TOKEN" in head:
                        continue
                except OSError:
                    continue
                candidates.append((str(f).lstrip("/"), f, "config"))
    for p in ["/etc/nginx/sites-available/deizzen-stack.conf",
              "/etc/nginx/sites-available/deizzen-xray.conf",
              "/etc/nginx/conf.d/connection_upgrade.conf"]:
        if Path(p).exists():
            candidates.append((p.lstrip("/"), Path(p), "config"))
    for root in ["/etc/letsencrypt/renewal",
                 "/etc/letsencrypt/renewal-hooks/pre",
                 "/etc/letsencrypt/renewal-hooks/post"]:
        rr = Path(root)
        if rr.exists() and rr.is_dir():
            for f in rr.rglob("*"):
                if f.is_file() and ("deizzen" in f.name or "ssh-http" in f.name or "renewal/" in str(f) or f.parent.name == "renewal"):
                    candidates.append((str(f).lstrip("/"), f, "config"))
    for pat in ["/etc/systemd/system/deizzen-stack-*.service",
                "/etc/systemd/system/deizzen-stack-*.timer",
                "/etc/systemd/system/deizzen-ssh-http.service",
                "/etc/systemd/system/xray.service"]:
        for full in glob.glob(pat):
            candidates.append((full.lstrip("/"), Path(full), "unit"))
    return candidates

def create_backup(notes=""):
    bdir = backups_dir()
    ts = _ts()
    filename = f"backup-{ts}.tar.gz"
    target = bdir / filename
    if target.exists():
        i = 1
        while target.exists():
            filename = f"backup-{ts}-{i}.tar.gz"
            target = bdir / filename
            i += 1
    candidates = _source_candidates()
    manifest = {
        "version": VERSION, "kind": "backup",
        "created_at": _now(), "hostname": socket.gethostname(),
        "notes": notes or "",
        "sources": [rel for rel, _, _ in candidates],
        "skipped": [],
    }
    try:
        with tarfile.open(target, "w:gz") as tf:
            mb = json.dumps(manifest, indent=2).encode() + b"\n"
            info = tarfile.TarInfo(name="manifest.json")
            info.size = len(mb)
            tf.addfile(info, io.BytesIO(mb))
            for rel, path, kind in candidates:
                tmp_snap = None
                try:
                    if kind == "db":
                        # Online snapshot: includes committed WAL pages and
                        # stays consistent while the bot is writing.
                        fd, tmp_snap = tempfile.mkstemp(prefix="deizzen-backup-", suffix=".db")
                        os.close(fd)
                        src = sqlite3.connect(str(path), timeout=10)
                        try:
                            dst = sqlite3.connect(tmp_snap)
                            try:
                                src.backup(dst)
                            finally:
                                dst.close()
                        finally:
                            src.close()
                        tf.add(tmp_snap, arcname=rel)
                    else:
                        tf.add(str(path), arcname=rel)
                except Exception as e:
                    manifest["skipped"].append(f"{rel}: {e}")
                finally:
                    if tmp_snap:
                        try:
                            os.unlink(tmp_snap)
                        except OSError:
                            pass
    except Exception as e:
        try: target.unlink()
        except Exception: pass
        raise RuntimeError(f"backup failed: {e}")
    return {
        "path": str(target), "filename": filename,
        "size_bytes": target.stat().st_size,
        "sources": manifest["sources"],
        "created_at": manifest["created_at"],
    }

def list_backups():
    bdir = backups_dir()
    rows = []
    for p in sorted(bdir.glob("*.tar.gz"),
                    key=lambda x: x.stat().st_mtime, reverse=True):
        if not (p.name.startswith("backup-") or p.name.startswith("pre-restore-")):
            continue
        info = {
            "filename": p.name, "path": str(p),
            "size_bytes": p.stat().st_size,
            "modified_at": datetime.fromtimestamp(
                p.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "manifest": None,
        }
        try:
            with tarfile.open(p, "r:gz") as tf:
                try:
                    m = tf.getmember("manifest.json")
                    f = tf.extractfile(m)
                    info["manifest"] = json.loads(f.read().decode())
                except KeyError:
                    pass
        except Exception as e:
            info["error"] = str(e)
        rows.append(info)
    return rows

def inspect_backup(filename):
    bdir = backups_dir()
    p = bdir / filename
    if not p.exists():
        raise ValueError(f"backup not found: {filename}")
    members = []
    manifest = None
    with tarfile.open(p, "r:gz") as tf:
        for m in tf.getmembers():
            members.append({"name": m.name, "size": m.size,
                            "type": "file" if m.isfile() else "other"})
            if m.name == "manifest.json":
                f = tf.extractfile(m)
                manifest = json.loads(f.read().decode())
    return {"filename": filename, "path": str(p),
            "size_bytes": p.stat().st_size,
            "manifest": manifest, "members": members}

def delete_backup(filename):
    bdir = backups_dir()
    p = bdir / filename
    if not p.exists():
        raise ValueError(f"backup not found: {filename}")
    if p.parent.resolve() != bdir.resolve():
        raise ValueError("refusing to delete outside backups dir")
    p.unlink()
    return {"filename": filename, "deleted": True}

def restore_backup(filename, restart_services=True):
    bdir = backups_dir()
    p = bdir / filename
    if not p.exists():
        raise ValueError(f"backup not found: {filename}")

    safety = create_backup(notes=f"pre-restore before {filename}")
    tmpdir = Path(tempfile.mkdtemp(prefix="deizzen-restore-"))
    try:
        try:
            with tarfile.open(p, "r:gz") as tf:
                tf.extractall(tmpdir, filter="data")
        except TypeError:
            with tarfile.open(p, "r:gz") as tf:
                tf.extractall(tmpdir)

        xray_rel = "usr/local/etc/xray/config.json"
        xray_src = tmpdir / xray_rel
        if xray_src.exists():
            try:
                staged = json.loads(xray_src.read_text(encoding="utf-8"))
                if not isinstance(staged, dict) or not isinstance(staged.get("inbounds"), list):
                    raise ValueError("expected a JSON object with an inbounds list")
                from . import xray_accounts as xa
                valid, detail = xa._validate_config(xray_src)
                if not valid:
                    raise ValueError(detail or "xray -test rejected staged config")
            except Exception as e:
                raise RuntimeError(f"backup Xray config invalid: {e}")

        db_rel = "var/lib/deizzen-stack/deizzen.db"
        db_src = tmpdir / db_rel
        if db_src.exists():
            try:
                conn = sqlite3.connect(str(db_src))
                r = conn.execute("PRAGMA integrity_check").fetchone()
                conn.close()
                if not r or r[0] != "ok":
                    raise RuntimeError(f"DB integrity_check failed: {r}")
            except Exception as e:
                raise RuntimeError(f"backup DB invalid: {e}")

        restored, failed = [], []

        if db_src.exists():
            target_db = Path(_default_db_path())
            target_db.parent.mkdir(parents=True, exist_ok=True)
            try:
                # Restore through SQLite's online backup API so a live WAL
                # database is replaced consistently (a plain file copy can
                # leave stale WAL frames shadowing the restored pages).
                src_db = sqlite3.connect(str(db_src))
                try:
                    dst_db = sqlite3.connect(str(target_db), timeout=10)
                    try:
                        src_db.backup(dst_db)
                        try:
                            dst_db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                        except sqlite3.Error:
                            pass
                    finally:
                        dst_db.close()
                finally:
                    src_db.close()
                restored.append(str(target_db))
            except Exception as e:
                failed.append(f"db: {e}")

        for rel, dest in [
            ("usr/local/etc/xray/config.json", "/usr/local/etc/xray/config.json"),
        ]:
            s = tmpdir / rel
            if s.exists():
                try:
                    d = Path(dest); d.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(s, d); restored.append(dest)
                except Exception as e:
                    failed.append(f"{dest}: {e}")

        for subtree in ["etc/deizzen-stack", "etc/nginx/sites-available",
                        "etc/nginx/conf.d", "etc/letsencrypt/renewal",
                        "etc/letsencrypt/renewal-hooks/pre",
                        "etc/letsencrypt/renewal-hooks/post",
                        "etc/systemd/system"]:
            ssub = tmpdir / subtree
            if ssub.exists():
                for f in ssub.rglob("*"):
                    if not f.is_file(): continue
                    nm = f.name
                    if subtree == "etc/deizzen-stack":
                        # Never bring back bot secrets or an old ADMIN_ID.
                        if nm in ("bot.env", ".bot.env") or nm.endswith(".env"):
                            continue
                        try:
                            if b"BOT_TOKEN" in f.read_bytes()[:4096]:
                                continue
                        except OSError:
                            continue
                    if subtree.endswith("system") and not nm.startswith("deizzen"):
                        continue
                    if subtree.endswith("sites-available") and not nm.startswith("deizzen"):
                        continue
                    if subtree.endswith("conf.d") and nm != "connection_upgrade.conf":
                        continue
                    rel = f.relative_to(tmpdir)
                    dest = Path("/") / rel
                    try:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(f, dest); restored.append(str(dest))
                    except Exception as e:
                        failed.append(f"{dest}: {e}")

        reloaded = []
        if restart_services:
            for unit in ("xray", "nginx", "deizzen-ssh-http",
                         "deizzen-stack-expiry.timer"):
                try:
                    r = subprocess.run(
                        ["systemctl", "reload-or-restart", unit],
                        capture_output=True, text=True, timeout=10)
                    if r.returncode == 0:
                        reloaded.append(unit)
                except Exception:
                    break

        return {"filename": filename, "safety_backup": safety["filename"],
                "restored_files": restored, "failed_files": failed,
                "reloaded_services": reloaded}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
