import shutil, subprocess, re
from pathlib import Path
from datetime import datetime, timezone
from .db import DB

def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _find_bin():
    for c in [shutil.which("speedtest-cli"),
              str(Path.home() / ".local/bin/speedtest-cli"),
              "/usr/local/bin/speedtest-cli", "/usr/bin/speedtest-cli"]:
        if c and Path(c).is_file():
            return c
    return None

def ensure_installed():
    if _find_bin():
        return _find_bin()
    for cmd in (["pip3", "install", "--user", "speedtest-cli"],
                ["python3", "-m", "pip", "install", "--user", "speedtest-cli"]):
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if _find_bin():
                return _find_bin()
        except Exception:
            pass
    return None

def _parse(output):
    r = {"download_mbps": None, "upload_mbps": None,
         "ping_ms": None, "result_url": None, "server_name": None}
    for line in output.splitlines():
        s = line.strip()
        if s.startswith("Ping:"):
            m = re.search(r"([\d.]+)", s)
            if m: r["ping_ms"] = float(m.group(1))
        elif s.startswith("Download:"):
            m = re.search(r"([\d.]+)", s)
            if m: r["download_mbps"] = float(m.group(1))
        elif s.startswith("Upload:"):
            m = re.search(r"([\d.]+)", s)
            if m: r["upload_mbps"] = float(m.group(1))
        elif "speedtest.net/my-result" in s:
            m = re.search(r"(https?://\S+)", s)
            if m: r["result_url"] = m.group(1)
    return r

def run_test():
    b = _find_bin() or ensure_installed()
    if not b:
        raise RuntimeError("speedtest-cli not found and auto-install failed")
    try:
        r = subprocess.run([b, "--share", "--simple"],
                           capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        raise RuntimeError("speedtest timed out (>180s)")
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    return _parse(out)

def save_result(r):
    db = DB()
    try:
        db.conn.execute(
            "INSERT INTO speedtest_results (ts, download_mbps, upload_mbps, ping_ms, result_url) "
            "VALUES (?,?,?,?,?)",
            (_now(), r.get("download_mbps"), r.get("upload_mbps"),
             r.get("ping_ms"), r.get("result_url")))
        db.conn.commit()
        rid = db.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        db.log_operation("cli", "speedtest.run", f"id={rid}", "ok",
                         f"dl={r.get('download_mbps')} ul={r.get('upload_mbps')}")
        return rid
    finally:
        db.close()

def history(limit=10):
    db = DB()
    try:
        return [dict(r) for r in db.conn.execute(
            "SELECT * FROM speedtest_results ORDER BY id DESC LIMIT ?", (limit,))]
    finally:
        db.close()
