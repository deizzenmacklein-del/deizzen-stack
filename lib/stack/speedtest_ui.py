"""Run the official Ookla Speedtest CLI, print measured results, save backups.

Rules (Deizzen Stack):
  * Only Ookla's official `speedtest` CLI is used (pinned 1.3.0, installed
    by stack.ookla). The unofficial sivel `speedtest-cli` is never used.
  * The official `result.url` is shown exactly as the CLI returns it. A
    .png address is never turned into a page address, and no link is
    invented from a test id or an old share field. If the official CLI
    gives no URL, the text "No official Ookla link available" is shown.
  * Live progress comes from the CLI's real JSON-lines output
    (`--format=jsonl --progress=yes`): ping/jitter, then download, then
    upload, then the final result. Nothing is simulated.
"""
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import ookla
from .db import DB

DEFAULT_TIMEOUT = 120
NO_OFFICIAL_LINK = "No official Ookla link available"

# Official Speedtest.net result PAGE only (e.g. /result/c/<uuid> or
# /result/<id>). Share images (*.png), legacy /my-result/ and other hosts
# are not official result pages and are never rewritten into one.
_OFFICIAL_RESULT_RE = re.compile(
    r"^https?://(?:www\.)?speedtest\.net/result/(?:c/)?[A-Za-z0-9][A-Za-z0-9_-]*$"
)


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _report_dir():
    return Path(os.environ.get("DEIZZEN_SPEEDTEST_DIR", "/var/lib/deizzen-stack/speedtest"))


def report_parts(path):
    """Return folder/name separately to keep both visible in a narrow TUI."""
    return (str(Path(path).parent), Path(path).name) if path else ("—", "—")


def _official_result_url(url):
    """True only for an official speedtest.net RESULT PAGE URL."""
    text = str(url or "").strip()
    if not text or text.lower().split("?", 1)[0].endswith(".png"):
        return False
    return bool(_OFFICIAL_RESULT_RE.match(text))


def result_link(result):
    """Official Speedtest.net result page URL exactly as the CLI gave it, or None."""
    if not result:
        return None
    url = result.get("result_url")
    if isinstance(url, str) and _official_result_url(url):
        return url.strip()
    return None


def wrap_link(url, width=44):
    """Wrap a long URL into display chunks (never truncate the real link)."""
    text = str(url or "")
    if len(text) <= width:
        return [text]
    return [text[i:i + width] for i in range(0, len(text), width)]


def _ookla_binary(binary):
    """True when `binary --version` identifies Ookla's official CLI."""
    try:
        response = subprocess.run([binary, "--version"], capture_output=True,
                                  text=True, timeout=5, check=False,
                                  stdin=subprocess.DEVNULL)
        text = (response.stdout or "") + (response.stderr or "")
        return response.returncode == 0 and "ookla" in text.lower()
    except (OSError, subprocess.TimeoutExpired):
        return False


def _find_bin():
    """Return the official Ookla `speedtest` binary path, or None.

    The sivel Python `speedtest-cli` is intentionally ignored, even when it
    is installed: its share link is an image, not an official result page.
    """
    path, _line = ookla.find_official()
    return path


def ensure_installed():
    """Install/verify the pinned official Ookla CLI and return its path."""
    found = _find_bin()
    if found:
        return found
    result = ookla.install_official()
    if not result.get("ok"):
        return None
    return _find_bin()


def _number(value):
    """Accept plain numbers and Ookla's nested latency objects."""
    if isinstance(value, dict):
        value = value.get("latency", value.get("jitter"))
    try:
        result = float(value)
        return result if result >= 0 else None
    except (ValueError, TypeError):
        return None


def _progress_fraction(value):
    number = _number(value)
    if number is None:
        return None
    return max(0.0, min(1.0, number))


def _normalise_result(data):
    """Normalize an official Ookla JSON result without inventing any value."""
    if not isinstance(data, dict):
        raise ValueError("invalid speedtest JSON response")
    download = data.get("download")
    upload = data.get("upload")
    ping = data.get("ping")
    if isinstance(download, dict):
        download_bps = _number(download.get("bandwidth"))
    else:
        download_bps = _number(download)
    if isinstance(upload, dict):
        upload_bps = _number(upload.get("bandwidth"))
    else:
        upload_bps = _number(upload)
    if isinstance(ping, dict):
        ping_ms = _number(ping.get("latency"))
        jitter_ms = _number(ping.get("jitter"))
    else:
        ping_ms = _number(ping)
        jitter_ms = None
    if download_bps is None or upload_bps is None or ping_ms is None:
        raise ValueError("speedtest JSON is missing measured download/upload/ping")
    server = data.get("server") if isinstance(data.get("server"), dict) else {}
    location = server.get("location") or ""
    country = server.get("country") or ""
    official = None
    if isinstance(data.get("result"), dict):
        candidate = data["result"].get("url")
        if isinstance(candidate, str) and _official_result_url(candidate):
            # Keep the CLI's official result URL exactly as given.
            official = candidate.strip()
    return {
        "download_mbps": download_bps * 8 / 1_000_000,
        "upload_mbps": upload_bps * 8 / 1_000_000,
        "ping_ms": ping_ms,
        "jitter_ms": jitter_ms,
        "result_url": official,
        "server_name": server.get("name"),
        "server_id": server.get("id"),
        "server_location": ", ".join(str(v) for v in (location, country) if v) or None,
        "server_host": server.get("host"),
        "isp": data.get("isp"),
        "packet_loss_pct": _number(data.get("packetLoss")),
        "timestamp": data.get("timestamp"),
        "test_id": data["result"].get("id") if isinstance(data.get("result"), dict) else None,
    }


def parse_json(output):
    """Parse one official Ookla JSON result object (format=json or jsonl line)."""
    try:
        data = json.loads(output)
    except (ValueError, TypeError) as exc:
        raise ValueError("invalid speedtest JSON response") from exc
    return _normalise_result(data)


def format_result(result):
    """Text suitable for terminal rendering and the saved plain-text report."""
    server = result.get("server_name") or "Not reported"
    location = result.get("server_location")
    if location:
        server += f" ({location})"
    lines = [
        f"Download: {_metric(result.get('download_mbps'), suffix=' Mbps')}",
        f"Upload:   {_metric(result.get('upload_mbps'), suffix=' Mbps')}",
        f"Ping:     {_metric(result.get('ping_ms'), suffix=' ms')}",
    ]
    if result.get("jitter_ms") is not None:
        lines.append(f"Jitter:   {_metric(result['jitter_ms'], suffix=' ms')}")
    if result.get("packet_loss_pct") is not None:
        lines.append(f"Loss:     {_metric(result['packet_loss_pct'], suffix='%')}")
    lines.extend([f"Server:   {server}",
                  f"Tested:   {result.get('measured_at') or _now()} (UTC)"])
    link = result_link(result)
    lines.append(f"Result:   {link}" if link else f"Result:   {NO_OFFICIAL_LINK}")
    return "\n".join(lines)


def _friendly_failure(output, returncode=None, errors=None):
    details = [str(e).strip() for e in (errors or []) if str(e).strip()]
    text = (" ".join(details) + "\n" + (output or "")).lower()
    if any(token in text for token in ("unable to reach", "no route", "network is unreachable",
                                        "name or service not known", "failed to connect",
                                        "no internet", "timed out", "timeout", "not connected",
                                        "can't connect", "could not connect", "resolution failed")):
        return "Unable to reach a Speedtest server. Check the VPS internet connection and try again."
    if details:
        return f"Speedtest server or command error: {details[-1][:180]}"
    if returncode:
        detail = (output or "").strip().splitlines()
        tail = detail[-1][:180] if detail else ""
        return f"Speedtest server or command error{': ' + tail if tail else ''}"
    return "Speedtest returned no usable result. Please try again."


def _process_line(source, line, events, raw_lines, stderr_lines, errors, on_event):
    text = line.strip()
    if not text:
        return
    raw_lines.append(text)
    try:
        obj = json.loads(text)
    except (ValueError, TypeError):
        if source == "err":
            stderr_lines.append(text)
        return
    if not isinstance(obj, dict):
        return
    kind = obj.get("type")
    if kind == "log":
        level = str(obj.get("level") or "").lower()
        if level in ("error", "fatal"):
            message = str(obj.get("message") or "Speedtest CLI error")
            errors.append(message)
            if on_event is not None:
                try:
                    on_event(obj)
                except Exception:
                    pass
        return
    events.append(obj)
    if on_event is not None:
        try:
            on_event(obj)
        except Exception:
            pass


def _run_cli_jsonl(binary, timeout, on_progress=None, on_event=None):
    """Run the official CLI with JSON-lines progress and a hard deadline.

    Returns (returncode, events, raw_lines, stderr_lines, errors). The
    whole child process group is killed on timeout or interrupt.
    """
    command = [binary, "--accept-license", "--accept-gdpr", "--format=jsonl",
               "--progress=yes", "--progress-update-interval=500"]
    events, raw_lines, stderr_lines, errors = [], [], [], []
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL, text=True, bufsize=1, start_new_session=True,
        )
    except OSError as exc:
        raise RuntimeError(f"Unable to start official Ookla speedtest CLI: {exc}") from exc
    lines = queue.Queue()

    def _reader(stream, source):
        try:
            for line in iter(stream.readline, ""):
                lines.put((source, line))
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass
            lines.put((source, None))

    readers = [threading.Thread(target=_reader, args=(process.stdout, "out"), daemon=True),
               threading.Thread(target=_reader, args=(process.stderr, "err"), daemon=True)]
    for reader in readers:
        reader.start()
    started = time.monotonic()
    closed = 0
    try:
        while closed < len(readers):
            try:
                source, line = lines.get(timeout=0.25)
            except queue.Empty:
                elapsed = time.monotonic() - started
                if elapsed > timeout:
                    raise subprocess.TimeoutExpired(command, timeout)
                if on_progress is not None:
                    try:
                        on_progress(elapsed)
                    except Exception:
                        pass
                continue
            if line is None:
                closed += 1
                continue
            _process_line(source, line, events, raw_lines, stderr_lines, errors, on_event)
        try:
            returncode = process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            raise subprocess.TimeoutExpired(command, timeout)
    except subprocess.TimeoutExpired as exc:
        _kill_group(process)
        raise RuntimeError(
            f"Speedtest timed out after {timeout} seconds. Check the connection and try again."
        ) from exc
    except BaseException:
        _kill_group(process)
        raise
    if returncode == 0 and on_progress is not None:
        try:
            on_progress(time.monotonic() - started)
        except Exception:
            pass
    return returncode, events, raw_lines, stderr_lines, errors


def _kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except Exception:
            pass
    try:
        process.wait(timeout=5)
    except Exception:
        pass


def run_test(timeout=None, on_progress=None, on_event=None):
    """Run the official Ookla test with a hard overall deadline.

    on_progress(elapsed_seconds) is called while the test runs.
    on_event(event_dict) receives every real JSON-lines event from the CLI
    (testStart, ping, download, upload, result), so a live page can show
    the actual measurements as they arrive.
    """
    try:
        timeout = int(timeout if timeout is not None else os.environ.get("DEIZZEN_SPEEDTEST_TIMEOUT", DEFAULT_TIMEOUT))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    timeout = max(20, min(300, timeout))
    binary = _find_bin()
    if not binary:
        binary = ensure_installed()
    if not binary:
        raise RuntimeError(
            "Official Ookla Speedtest CLI (speedtest) is not installed. "
            "Run: sudo menu speedtest install-cli"
        )
    if not _ookla_binary(binary):
        raise RuntimeError("Official Ookla Speedtest CLI is required; other speedtest tools are not used.")
    started = time.monotonic()
    returncode, events, raw_lines, stderr_lines, errors = _run_cli_jsonl(
        binary, timeout, on_progress=on_progress, on_event=on_event)
    duration = round(time.monotonic() - started, 1)
    result = None
    result_event = next((e for e in reversed(events) if e.get("type") == "result"), None)
    if result_event is not None:
        try:
            result = _normalise_result(result_event)
        except ValueError:
            result = None
    elif events:
        # Some builds emit a single untyped result object.
        for event in reversed(events):
            if isinstance(event.get("download"), (dict, int, float)):
                try:
                    result = _normalise_result(event)
                except ValueError:
                    result = None
                break
    output = "\n".join(raw_lines + stderr_lines)
    if returncode != 0 or result is None:
        raise RuntimeError(_friendly_failure(output, returncode, errors))
    result["measured_at"] = _now()
    result["duration_sec"] = duration
    return result


def _metric(value, decimals=2, suffix=""):
    if value is None:
        return "Not reported"
    return f"{value:.{decimals}f}{suffix}"


def _render_png(result, target):
    """Draw this run's actual measurements locally; never reuse a stock image."""
    from PIL import Image, ImageDraw, ImageFont

    def font(size, bold=False):
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        for base in ("/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/truetype/liberation"):
            candidate = Path(base) / (name if "dejavu" in base else name.replace("DejaVuSans", "LiberationSans"))
            if candidate.exists():
                return ImageFont.truetype(str(candidate), size)
        return ImageFont.load_default()

    width, height = 1600, 900
    image = Image.new("RGB", (width, height), "#081426")
    draw = ImageDraw.Draw(image)
    blue, cyan, muted, white = "#0088ff", "#22d3ee", "#8ca9c8", "#f1f7ff"
    draw.rectangle((0, 0, width, 9), fill=blue)
    draw.text((80, 65), "DEIZZEN STACK", font=font(38, True), fill=cyan)
    draw.text((80, 115), "SPEED TEST RESULT", font=font(64, True), fill=white)
    measured = result.get("measured_at") or _now()
    draw.text((80, 198), f"{measured.replace('T', ' ').replace('Z', '')} UTC", font=font(25), fill=muted)

    # These bars compare this test's download and upload only; they do not
    # claim a percentage of the VPS's purchased bandwidth.
    max_speed = max(1.0, result.get("download_mbps") or 0, result.get("upload_mbps") or 0)
    metrics = (("DOWNLOAD", result.get("download_mbps"), blue, "Mbps", 95),
               ("UPLOAD", result.get("upload_mbps"), cyan, "Mbps", 835))
    for label, value, color, unit, x in metrics:
        draw.rounded_rectangle((x, 280, x + 670, 590), radius=24, fill="#0d213c", outline="#19395e", width=2)
        draw.text((x + 40, 315), label, font=font(30, True), fill=color)
        number = _metric(value, suffix="")
        draw.text((x + 40, 382), number, font=font(110, True), fill=white)
        unit_x = x + 48 + draw.textlength(number, font=font(110, True))
        draw.text((unit_x, 450), unit, font=font(30), fill=muted)
        draw.rounded_rectangle((x + 40, 505, x + 630, 520), radius=7, fill="#152e4c")
        bar = round(590 * (value or 0) / max_speed)
        if bar > 0:
            draw.rounded_rectangle((x + 40, 505, x + 40 + bar, 520), radius=7, fill=color)

    server = result.get("server_name") or "Server not reported"
    location = result.get("server_location") or ""
    detail_font = font(25, True)
    server_text = server + (f" · {location}" if location else "")
    while server_text and draw.textlength(server_text, font=detail_font) > 1050:
        server_text = server_text[:-1]
    if server_text != server + (f" · {location}" if location else ""):
        server_text = server_text.rstrip(" ·") + "…"
    details = [("Ping", _metric(result.get("ping_ms"), suffix=" ms")),
               ("Jitter", _metric(result.get("jitter_ms"), suffix=" ms")),
               ("Packet loss", _metric(result.get("packet_loss_pct"), suffix="%")),
               ("Server", server_text),
               ("ISP", result.get("isp") or "Not reported")]
    y = 620
    for label, value in details:
        draw.text((95, y), label, font=font(25), fill=muted)
        draw.text((390, y), value, font=detail_font, fill=white)
        y += 38
    draw.line((80, 605, 1520, 605), fill="#19395e", width=2)
    draw.text((80, 855), "Measured on the VPS with Speedtest CLI · Generated locally by Deizzen Stack",
              font=font(20), fill=muted)
    image.save(target, format="PNG", optimize=True)


def _render_svg(result, target):
    """Dependency-free fallback for systems without Pillow."""
    from xml.sax.saxutils import escape
    values = [
        ("Download", _metric(result.get("download_mbps"), suffix=" Mbps")),
        ("Upload", _metric(result.get("upload_mbps"), suffix=" Mbps")),
        ("Ping", _metric(result.get("ping_ms"), suffix=" ms")),
        ("Server", result.get("server_name") or "Not reported"),
    ]
    measured = escape(result.get("measured_at") or _now())
    rows = "".join(f'<text x="80" y="{290 + i * 105}" fill="#8ca9c8" font-size="30">{escape(k)}</text>'
                   f'<text x="360" y="{290 + i * 105}" fill="#f1f7ff" font-size="42">{escape(v)}</text>'
                   for i, (k, v) in enumerate(values))
    target.write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                      '<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900" viewBox="0 0 1600 900">'
                      '<rect width="1600" height="900" fill="#081426"/>'
                      '<text x="80" y="95" fill="#22d3ee" font-size="38">DEIZZEN STACK</text>'
                      '<text x="80" y="190" fill="#f1f7ff" font-size="64">SPEED TEST RESULT</text>'
                      f'<text x="80" y="245" fill="#8ca9c8" font-size="24">{measured} UTC</text>{rows}'
                      '<text x="80" y="850" fill="#8ca9c8" font-size="24">Generated locally from this VPS speed test</text>'
                      '</svg>\n', encoding="utf-8")


def save_artifacts(result):
    """Persist each run's real result, even if Pillow is unavailable.

    Returns paths in result. JSON is written first; PNG/SVG is generated from
    that same dictionary, so the screenshot cannot belong to an older run.
    """
    folder = _report_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder.chmod(0o700)
    measured = result.get("measured_at") or _now()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S-%f")
    stem = f"speedtest-{stamp}"
    json_path = folder / f"{stem}.json"
    result["measured_at"] = measured
    result["saved_at"] = _now()
    result["report_format"] = None
    result["report_path"] = None
    result["json_path"] = str(json_path)
    json_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    json_path.chmod(0o600)
    try:
        report_path = folder / f"{stem}.png"
        _render_png(result, report_path)
        result["report_format"] = "png"
    except Exception as exc:
        report_path = folder / f"{stem}.svg"
        _render_svg(result, report_path)
        result["report_format"] = "svg"
        result["render_warning"] = f"PNG renderer unavailable ({exc}); saved SVG instead."
    result["report_path"] = str(report_path)
    report_path.chmod(0o600)
    result["report_folder"] = str(report_path.parent)
    result["report_filename"] = report_path.name
    result["json_filename"] = json_path.name
    # Update the snapshot with the exact saved report metadata.
    json_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (folder / f"{stem}.txt").write_text(format_result(result) + "\n", encoding="utf-8")
    (folder / f"{stem}.txt").chmod(0o600)
    return result


def save_result(result):
    result = save_artifacts(result)
    # Store only an official result page (or NULL) — never a share image.
    result["result_url"] = result_link(result)
    db = DB()
    try:
        db.conn.execute(
            "INSERT INTO speedtest_results "
            "(ts, download_mbps, upload_mbps, ping_ms, result_url, server_name, report_path, json_path) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (result.get("measured_at") or _now(), result.get("download_mbps"),
             result.get("upload_mbps"), result.get("ping_ms"), result.get("result_url"),
             result.get("server_name"), result.get("report_path"), result.get("json_path")))
        db.conn.commit()
        rid = db.conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        db.log_operation("cli", "speedtest.run", f"id={rid}", "ok",
                         f"dl={result.get('download_mbps')} ul={result.get('upload_mbps')} "
                         f"report={result.get('report_path')}")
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
