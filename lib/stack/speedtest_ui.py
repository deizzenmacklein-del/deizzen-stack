"""Reliable speedtest-cli execution, parsing, and result persistence."""
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from .db import DB


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _find_bin():
    candidates = [shutil.which("speedtest-cli"), shutil.which("speedtest"),
                  str(Path.home() / ".local/bin/speedtest-cli"),
                  str(Path.home() / ".local/bin/speedtest"),
                  "/usr/local/bin/speedtest-cli", "/usr/bin/speedtest-cli",
                  "/bin/speedtest-cli", "/snap/bin/speedtest-cli"]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def ensure_installed():
    found = _find_bin()
    if found:
        return found
    commands = [
        ["apt-get", "update"],
        ["apt-get", "install", "-y", "speedtest-cli"],
        ["python3", "-m", "pip", "install", "--break-system-packages", "--user", "speedtest-cli"],
        ["pip3", "install", "--user", "speedtest-cli"],
    ]
    for cmd in commands:
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
        found = _find_bin()
        if found:
            return found
    return None


def parse_json(output):
    try:
        data = json.loads(output)
        download = float(data["download"]) * 8 / 1_000_000
        upload = float(data["upload"]) * 8 / 1_000_000
        ping = float(data["ping"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError("invalid speedtest JSON response") from exc
    share = data.get("share") or data.get("result_url") or data.get("url")
    server = data.get("server") or {}
    return {"download_mbps": download, "upload_mbps": upload,
            "ping_ms": ping, "result_url": share,
            "server_name": server.get("name") if isinstance(server, dict) else None}


def _parse(output):
    result = {"download_mbps": None, "upload_mbps": None,
              "ping_ms": None, "result_url": None, "server_name": None}
    for line in output.splitlines():
        text = line.strip()
        if text.lower().startswith("ping:"):
            match = re.search(r"([\d.]+)", text)
            if match: result["ping_ms"] = float(match.group(1))
        elif text.lower().startswith("download:"):
            match = re.search(r"([\d.]+)", text)
            if match: result["download_mbps"] = float(match.group(1))
        elif text.lower().startswith("upload:"):
            match = re.search(r"([\d.]+)", text)
            if match: result["upload_mbps"] = float(match.group(1))
        match = re.search(r"https?://[^\s]+speedtest[^\s]*", text, re.IGNORECASE)
        if match:
            result["result_url"] = match.group(0).rstrip(".,)")
    return result


def _friendly_failure(output, returncode=None):
    text = (output or "").lower()
    if any(token in text for token in ("unable to reach", "no route", "network is unreachable", "name or service not known", "failed to connect", "no internet")):
        return "Unable to reach a Speedtest server. Check the internet connection and try again."
    if returncode:
        detail = (output or "").strip().splitlines()
        tail = detail[-1][:180] if detail else ""
        return f"Speedtest server or command error{': ' + tail if tail else ''}"
    return "Speedtest returned no usable result. Please try again."


def run_test():
    binary = _find_bin() or ensure_installed()
    if not binary:
        raise RuntimeError("speedtest-cli not installed and auto-install failed")
    try:
        response = subprocess.run([binary, "--json", "--share"], capture_output=True,
                                  text=True, timeout=180, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Speedtest timed out after 180 seconds. Try again when the connection is stable.") from exc
    except OSError as exc:
        raise RuntimeError(f"Unable to start speedtest-cli: {exc}") from exc
    combined = (response.stdout or "").strip()
    if response.returncode == 0:
        try:
            return parse_json(combined)
        except ValueError:
            pass
    # The JSON option is unsupported on some packaged/old versions; try human-readable output.
    try:
        fallback = subprocess.run([binary, "--simple", "--share"], capture_output=True,
                                   text=True, timeout=180, check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Speedtest timed out after 180 seconds. Try again when the connection is stable.") from exc
    except OSError as exc:
        raise RuntimeError(f"Unable to start speedtest-cli: {exc}") from exc
    output = (fallback.stdout or "") + "\n" + (fallback.stderr or "")
    if fallback.returncode != 0:
        raise RuntimeError(_friendly_failure(output, fallback.returncode))
    result = _parse(output)
    if any(result[key] is None for key in ("download_mbps", "upload_mbps", "ping_ms")):
        raise RuntimeError(_friendly_failure(output))
    return result


def save_result(result):
    db = DB()
    try:
        db.conn.execute("INSERT INTO speedtest_results (ts, download_mbps, upload_mbps, ping_ms, result_url) VALUES (?,?,?,?,?)",
                        (_now(), result.get("download_mbps"), result.get("upload_mbps"),
                         result.get("ping_ms"), result.get("result_url")))
        db.conn.commit()
        rid = db.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        db.log_operation("cli", "speedtest.run", f"id={rid}", "ok",
                         f"dl={result.get('download_mbps')} ul={result.get('upload_mbps')}")
        return rid
    finally:
        db.close()


def history(limit=10):
    db = DB()
    try:
        return [dict(row) for row in db.conn.execute(
            "SELECT * FROM speedtest_results ORDER BY id DESC LIMIT ?", (limit,))]
    finally:
        db.close()
