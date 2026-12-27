"""Live speed-test run state, one-at-a-time lock and /speed/<id> links.

A run gets a random, unguessable id (192 bits, URL-safe). Its state file
lives under <DEIZZEN_SPEEDTEST_DIR>/live/<id>.json with mode 600. The
public page reads only an allow-listed view: measured numbers, phase,
times, server name and the official Ookla result link. No IP address,
username, interface or server-internal value is ever exposed.

Links expire 24 hours after the run starts. Only one run may be active at
a time across the terminal and the admin bot (file lock).
"""
import fcntl
import json
import os
import re
import secrets
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

TTL_SECONDS = 24 * 3600
RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")

PUBLIC_FIELDS = (
    "id", "status", "phase", "started_at", "updated_at", "finished_at",
    "expires_at", "ping_ms", "jitter_ms", "download_mbps", "upload_mbps",
    "ping_progress", "download_progress", "upload_progress",
    "server_name", "server_location", "result_url", "error",
)


class SpeedTestBusy(RuntimeError):
    """Raised when another speed test (terminal or bot) is still running."""


def _base_dir():
    return Path(os.environ.get("DEIZZEN_SPEEDTEST_DIR", "/var/lib/deizzen-stack/speedtest"))


def _ensure_base():
    base = _base_dir()
    base.mkdir(parents=True, exist_ok=True)
    try:
        base.chmod(0o700)
    except OSError:
        pass
    return base


def live_dir():
    folder = _ensure_base() / "live"
    folder.mkdir(parents=True, exist_ok=True)
    try:
        folder.chmod(0o700)
    except OSError:
        pass
    return folder


def _lock_path():
    return _ensure_base() / "run.lock"


def _iso(epoch=None):
    stamp = datetime.fromtimestamp(time.time() if epoch is None else epoch, tz=timezone.utc)
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


def _valid_id(run_id):
    return bool(isinstance(run_id, str) and RUN_ID_RE.match(run_id))


def _state_path(run_id):
    if not _valid_id(run_id):
        return None
    return live_dir() / f"{run_id}.json"


def _write_state(state):
    path = _state_path(state.get("id"))
    if path is None:
        raise ValueError("invalid speed test id")
    fd, tmp_name = tempfile.mkstemp(prefix=".speed-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(state, stream, indent=2, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return path


def _read_state(run_id):
    path = _state_path(run_id)
    if path is None or not path.is_file():
        return None
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or state.get("id") != run_id:
        return None
    return state


def _expired(state, now=None):
    try:
        return float(state.get("expires_epoch") or 0) <= (time.time() if now is None else float(now))
    except (TypeError, ValueError):
        return True


def _delete_run(run_id):
    path = _state_path(run_id)
    if path is not None:
        try:
            path.unlink()
        except OSError:
            pass


def new_run_id():
    """32 URL-safe characters = 192 random bits; not guessable."""
    return secrets.token_urlsafe(24)


def create_run(run_id=None, now=None):
    started = time.time() if now is None else float(now)
    ident = run_id or new_run_id()
    if not _valid_id(ident):
        raise ValueError("invalid speed test id")
    state = {
        "id": ident,
        "status": "starting",
        "phase": "starting",
        "started_at": _iso(started),
        "updated_at": _iso(started),
        "finished_at": None,
        "expires_at": _iso(started + TTL_SECONDS),
        "expires_epoch": started + TTL_SECONDS,
        "ping_ms": None,
        "jitter_ms": None,
        "download_mbps": None,
        "upload_mbps": None,
        "ping_progress": 0.0,
        "download_progress": 0.0,
        "upload_progress": 0.0,
        "server_name": None,
        "server_location": None,
        "result_url": None,
        "error": None,
        "error_detail": None,
    }
    _write_state(state)
    return state


def load_run(run_id, now=None):
    """Raw state for a live run, or None when missing/invalid/expired."""
    state = _read_state(run_id) if _valid_id(run_id) else None
    if state is None:
        return None
    if _expired(state, now=now):
        _delete_run(run_id)
        return None
    return state


def public_state(state):
    """Allow-listed view safe to serve on the public read-only page."""
    if not isinstance(state, dict):
        return None
    out = {key: state.get(key) for key in PUBLIC_FIELDS}
    from .speedtest_ui import result_link
    out["result_url"] = result_link({"result_url": out.get("result_url")})
    return out


def _num(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _frac(value):
    number = _num(value)
    if number is None:
        return None
    return max(0.0, min(1.0, number))


def apply_event(state, event):
    """Fold one real CLI JSON-lines event into a run state dict."""
    if not isinstance(event, dict) or not isinstance(state, dict):
        return False
    kind = str(event.get("type") or "")
    if kind == "testStart":
        state["status"] = "running"
        state["phase"] = "starting"
        server = event.get("server")
        if isinstance(server, dict):
            if server.get("name"):
                state["server_name"] = str(server["name"])[:120]
            loc = ", ".join(str(v) for v in (server.get("location"), server.get("country")) if v)
            if loc:
                state["server_location"] = loc[:160]
        return True
    if kind == "ping":
        ping = event.get("ping") if isinstance(event.get("ping"), dict) else {}
        state["status"] = "running"
        state["phase"] = "ping"
        latency = _num(ping.get("latency"))
        jitter = _num(ping.get("jitter"))
        progress = _frac(ping.get("progress"))
        if latency is not None:
            state["ping_ms"] = latency
        if jitter is not None:
            state["jitter_ms"] = jitter
        if progress is not None:
            state["ping_progress"] = progress
        return True
    if kind in ("download", "upload"):
        part = event.get(kind) if isinstance(event.get(kind), dict) else {}
        state["status"] = "running"
        state["phase"] = kind
        bandwidth = _num(part.get("bandwidth"))
        progress = _frac(part.get("progress"))
        if bandwidth is not None and bandwidth > 0:
            state[f"{kind}_mbps"] = bandwidth * 8 / 1_000_000
        if progress is not None:
            state[f"{kind}_progress"] = progress
        return True
    if kind == "log":
        level = str(event.get("level") or "").lower()
        if level in ("error", "fatal"):
            state["error_detail"] = str(event.get("message") or "Speedtest CLI error")[:300]
        return False
    return False


def update_from_event(run_id, event):
    """Apply a CLI event to a stored run and return its public state."""
    state = load_run(run_id)
    if state is None:
        return None
    if apply_event(state, event):
        state["updated_at"] = _iso()
        _write_state(state)
    return public_state(state)


def finish_run(run_id, result=None, error=None):
    """Mark a run done or failed. Partial measurements stay visible."""
    state = load_run(run_id)
    if state is None:
        return None
    now = time.time()
    state["updated_at"] = _iso(now)
    state["finished_at"] = _iso(now)
    state["phase"] = "finished"
    if error:
        state["status"] = "error"
        message = str(error)
        lowered = message.lower()
        if "already running" in lowered:
            state["error"] = "A speed test is already running."
        elif "timed out" in lowered:
            state["error"] = "The speed test timed out."
        elif "not installed" in lowered or "not available" in lowered:
            state["error"] = "The speed test tool is not available on the server."
        elif "unable to reach" in lowered:
            state["error"] = "The server could not reach a Speedtest server."
        elif "official ookla speedtest cli is required" in lowered:
            state["error"] = "The speed test tool is not available on the server."
        else:
            state["error"] = "The speed test could not be completed. Please try again later."
        state["error_detail"] = message[:300]
    else:
        from .speedtest_ui import result_link
        state["status"] = "done"
        state["error"] = None
        state["error_detail"] = None
        if isinstance(result, dict):
            for key in ("download_mbps", "upload_mbps", "ping_ms", "jitter_ms",
                        "server_name", "server_location"):
                if result.get(key) is not None:
                    state[key] = result[key]
            state["result_url"] = result_link(result)
        else:
            state["result_url"] = None
        state["ping_progress"] = 1.0
        state["download_progress"] = 1.0
        state["upload_progress"] = 1.0
    _write_state(state)
    return state


def cleanup_expired(now=None):
    """Delete state files older than 24 hours; returns how many were removed."""
    removed = 0
    try:
        paths = list(live_dir().glob("*.json"))
    except OSError:
        return 0
    for path in paths:
        state = _read_state(path.stem)
        if state is None or _expired(state, now=now):
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def delete_run(run_id):
    _delete_run(run_id)


def acquire_run_lock():
    """Non-blocking exclusive lock shared by terminal and bot processes."""
    path = _lock_path()
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    handle = os.fdopen(fd, "r+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, OSError):
        handle.close()
        raise SpeedTestBusy("A speed test is already running. Wait for it to finish and try again.")
    try:
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
    except OSError:
        pass
    return handle


def release_run_lock(handle):
    if handle is None:
        return
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        handle.close()
    except OSError:
        pass


def speedtest_running():
    """True when a speed test currently holds the run lock."""
    path = _lock_path()
    if not path.exists():
        return False
    try:
        handle = acquire_run_lock()
    except SpeedTestBusy:
        return True
    release_run_lock(handle)
    return False


def live_base_url(domain=None):
    """https://<configured DOMAIN> or None when DOMAIN is not configured."""
    if domain is None:
        try:
            from . import state
            domain = (state.load() or {}).get("DOMAIN", "")
        except Exception:
            domain = ""
    host = str(domain or "").strip().strip("/")
    for prefix in ("https://", "http://"):
        if host.lower().startswith(prefix):
            host = host[len(prefix):]
    if not host or "/" in host or " " in host:
        return None
    return f"https://{host}"


def live_url(run_id, domain=None):
    base = live_base_url(domain)
    if not base or not _valid_id(run_id):
        return None
    return f"{base}/speed/{run_id}"


def begin_run(run_id=None):
    """Acquire the lock and create the run state; raises SpeedTestBusy."""
    lock = acquire_run_lock()
    try:
        state = create_run(run_id=run_id)
    except Exception:
        release_run_lock(lock)
        raise
    return {"run_id": state["id"], "lock": lock,
            "url": live_url(state["id"]), "state": public_state(state)}


def execute_run(handle, timeout=None, on_progress=None):
    """Run the test for a begun run, save the result, finish state, unlock."""
    from . import speedtest_ui
    run_id, lock = handle["run_id"], handle.get("lock")

    def _on_event(event):
        try:
            update_from_event(run_id, event)
        except Exception:
            pass

    saved_error = None
    try:
        result = speedtest_ui.run_test(timeout=timeout, on_progress=on_progress, on_event=_on_event)
        final_state = finish_run(run_id, result=result)
        rid = None
        try:
            rid = speedtest_ui.save_result(result)
        except Exception as exc:
            saved_error = str(exc)
        url = live_url(run_id)
        return {"result": result, "record_id": rid, "run_id": run_id,
                "url": url, "link": speedtest_ui.result_link(result),
                "state": public_state(final_state) if final_state else None,
                "save_error": saved_error}
    except Exception as exc:
        finish_run(run_id, error=str(exc))
        raise
    finally:
        release_run_lock(lock)


def run_live_test(timeout=None, on_progress=None):
    """One-call run: lock, live state, official CLI, save, unlock."""
    handle = begin_run()
    return execute_run(handle, timeout=timeout, on_progress=on_progress)


def describe_progress(state):
    """One-line status for a terminal live display."""
    if not isinstance(state, dict):
        return "starting…"
    label = {
        "starting": "starting", "ping": "ping and jitter", "download": "download",
        "upload": "upload", "finished": "finished",
    }.get(state.get("phase"), state.get("phase") or "running")
    bits = []
    if state.get("ping_ms") is not None:
        bits.append(f"ping {float(state['ping_ms']):.2f} ms")
    if state.get("jitter_ms") is not None:
        bits.append(f"jitter {float(state['jitter_ms']):.2f} ms")
    if state.get("download_mbps") is not None:
        bits.append(f"download {float(state['download_mbps']):.2f} Mbps")
    if state.get("upload_mbps") is not None:
        bits.append(f"upload {float(state['upload_mbps']):.2f} Mbps")
    return f"{label}… " + " · ".join(bits) if bits else f"{label}…"
