"""Run Speedtest CLI, print measured results, and keep a local backup copy.

Link-first (per Deizzen requirement): the official Speedtest.net result
link is requested from the CLI (`--share` / result.id), stored in the DB,
shown on screen, and offered for one-key C/P copy. A locally rendered
PNG/SVG + JSON + text backup is still written silently on the VPS in
case the share service is unreachable — users never need the file path.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from .db import DB

DEFAULT_TIMEOUT = 120


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _report_dir():
    return Path(os.environ.get("DEIZZEN_SPEEDTEST_DIR", "/var/lib/deizzen-stack/speedtest"))


def report_parts(path):
    """Return folder/name separately to keep both visible in a narrow TUI."""
    return (str(Path(path).parent), Path(path).name) if path else ("—", "—")


def result_link(result):
    """Official Speedtest.net RESULT PAGE link for a run, or None.

    The Ubuntu/sivel `speedtest-cli --share` returns an *image* URL
    (`https://www.speedtest.net/result/<id>.png`) — opening it in a
    browser shows only the cropped result picture, not the result
    page. The same result's real page is the URL without `.png`.
    Always normalize to the page so users get the real Ookla result
    (measured download/upload/ping, server, time) when they open it.
    """
    if not result:
        return None
    url = result.get("result_url")
    if url:
        return _page_url(url)
    test_id = result.get("test_id")
    if test_id is not None:
        return f"https://www.speedtest.net/result/{test_id}"
    return None

def _page_url(url):
    """Convert a speedtest share-image URL to the result page URL."""
    if not url:
        return None
    u = str(url).strip()
    # sivel --share: .../result/<id>.png  ->  .../result/<id>
    if u.lower().endswith(".png"):
        u = u[:-4]
    # Old sivel text format: .../my-result/<id> -> .../result/<id>
    u = re.sub(r"/my-result/", "/result/", u)
    return u or None


def wrap_link(url, width=44):
    """Wrap a long URL into display chunks (never truncate the real link)."""
    text = str(url or "")
    if len(text) <= width:
        return [text]
    return [text[i:i + width] for i in range(0, len(text), width)]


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


def _ookla_binary(binary):
    """Ookla's CLI uses different flags from sivel/speedtest-cli."""
    try:
        response = subprocess.run([binary, "--version"], capture_output=True,
                                  text=True, timeout=5, check=False)
        return "ookla" in ((response.stdout or "") + (response.stderr or "")).lower()
    except (OSError, subprocess.TimeoutExpired):
        return False


def ensure_installed():
    found = _find_bin()
    if found:
        return found
    for cmd in (["apt-get", "update"],
                ["apt-get", "install", "-y", "speedtest-cli"],
                ["python3", "-m", "pip", "install", "--break-system-packages", "--user", "speedtest-cli"]):
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
        found = _find_bin()
        if found:
            return found
    return None


def _number(value):
    """Accept old numeric JSON fields and Ookla's nested latency objects."""
    if isinstance(value, dict):
        value = value.get("latency", value.get("jitter"))
    try:
        result = float(value)
        return result if result >= 0 else None
    except (ValueError, TypeError):
        return None


def parse_json(output):
    """Normalize both sivel/speedtest-cli and Ookla JSON without inventing data."""
    try:
        data = json.loads(output)
        download = _number(data["download"])
        upload = _number(data["upload"])
        ping = _number(data.get("ping"))
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ValueError("invalid speedtest JSON response") from exc
    # Ookla's download/upload objects contain bandwidth in bytes/s; the older
    # CLI's fields are also byte counters. Both convert to decimal Mbit/s.
    if isinstance(data.get("download"), dict):
        download = _number(data["download"].get("bandwidth"))
    if isinstance(data.get("upload"), dict):
        upload = _number(data["upload"].get("bandwidth"))
    if download is None or upload is None or ping is None:
        raise ValueError("speedtest JSON is missing measured download/upload/ping")
    download *= 8 / 1_000_000
    upload *= 8 / 1_000_000
    server = data.get("server") or {}
    if not isinstance(server, dict):
        server = {}
    location = server.get("location") or ""
    country = server.get("country") or ""
    result = {
        "download_mbps": download,
        "upload_mbps": upload,
        "ping_ms": ping,
        # Official result PAGE when the CLI provides one (Ookla
        # result.url; sivel share is a .png image -> normalized to page).
        "result_url": _page_url((data.get("result") or {}).get("url")) if isinstance(data.get("result"), dict) else None,
        "server_name": server.get("name"),
        "server_id": server.get("id"),
        "server_location": ", ".join(str(v) for v in (location, country) if v) or None,
        "server_host": server.get("host"),
        "isp": data.get("isp"),
        "jitter_ms": _number(data["ping"].get("jitter")) if isinstance(data.get("ping"), dict) else None,
        "packet_loss_pct": _number(data.get("packetLoss")),
        "timestamp": data.get("timestamp"),
        "test_id": data["result"].get("id") if isinstance(data.get("result"), dict) else None,
    }
    if not result["result_url"] and result.get("test_id") is not None:
        result["result_url"] = f"https://www.speedtest.net/result/{result['test_id']}"
    if not result["result_url"] and data.get("share"):
        result["result_url"] = _page_url(data["share"])
    return result


def _parse(output):
    """Fallback parser for CLI versions without machine-readable JSON."""
    result = {"download_mbps": None, "upload_mbps": None,
              "ping_ms": None, "result_url": None, "server_name": None}
    for line in output.splitlines():
        text = line.strip()
        if text.lower().startswith("ping:"):
            match = re.search(r"([\d.]+)", text)
            if match:
                result["ping_ms"] = float(match.group(1))
        elif text.lower().startswith("download:"):
            match = re.search(r"([\d.]+)", text)
            if match:
                result["download_mbps"] = float(match.group(1))
        elif text.lower().startswith("upload:"):
            match = re.search(r"([\d.]+)", text)
            if match:
                result["upload_mbps"] = float(match.group(1))
        # Retained for legacy API parsing tests; run_test never emits this.
        match = re.search(r"https?://[^\s]+speedtest[^\s]*", text, re.IGNORECASE)
        if match:
            result["result_url"] = _page_url(match.group(0).rstrip(".,)"))
    return result


def _friendly_failure(output, returncode=None):
    text = (output or "").lower()
    if any(token in text for token in ("unable to reach", "no route", "network is unreachable",
                                        "name or service not known", "failed to connect",
                                        "no internet", "timed out", "timeout", "not connected")):
        return "Unable to reach a Speedtest server. Check the VPS internet connection and try again."
    if returncode:
        detail = (output or "").strip().splitlines()
        tail = detail[-1][:180] if detail else ""
        return f"Speedtest server or command error{': ' + tail if tail else ''}"
    return "Speedtest returned no usable result. Please try again."


def _run_process(cmd, timeout, on_progress=None):
    """Kill the entire child process group on timeout, including Ookla workers."""
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as out, \
            tempfile.TemporaryFile(mode="w+", encoding="utf-8") as err:
        try:
            process = subprocess.Popen(cmd, stdout=out, stderr=err,
                                       start_new_session=True, text=True)
        except OSError as exc:
            raise RuntimeError(f"Unable to start speedtest CLI: {exc}") from exc
        started = time.monotonic()
        try:
            # Poll so the caller can show a LIVE view (elapsed time)
            # while the test runs instead of a frozen screen.
            while True:
                try:
                    returncode = process.wait(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() - started > timeout:
                        raise
                    if on_progress is not None:
                        try:
                            on_progress(time.monotonic() - started)
                        except Exception:
                            pass
        except subprocess.TimeoutExpired as exc:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise RuntimeError(f"Speedtest timed out after {timeout} seconds. Check the connection and try again.") from exc
        out.seek(0)
        err.seek(0)
        return returncode, out.read().strip(), err.read().strip()


def run_test(timeout=None, on_progress=None):
    """Run download/upload/ping with a hard overall deadline."""
    try:
        timeout = int(timeout if timeout is not None else os.environ.get("DEIZZEN_SPEEDTEST_TIMEOUT", DEFAULT_TIMEOUT))
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    timeout = max(20, min(300, timeout))
    binary = _find_bin() or ensure_installed()
    if not binary:
        raise RuntimeError("speedtest CLI is not installed and auto-install failed")
    if _ookla_binary(binary):
        command = [binary, "--accept-license", "--accept-gdpr", "--progress=no", "-f", "json", "--share"]
    else:
        command = [binary, "--json", "--secure", "--timeout", "15", "--share"]
    started = time.monotonic()
    returncode, stdout, stderr = _run_process(command, timeout, on_progress)
    duration = round(time.monotonic() - started, 1)
    output = stdout + "\n" + stderr
    if returncode == 0:
        try:
            result = parse_json(stdout)
            result["measured_at"] = _now()
            result["duration_sec"] = duration
            return result
        except ValueError:
            pass
    # Unknown legacy builds: use text output rather than immediately running
    # another full upload test after a failed or timed-out JSON attempt.
    fallback = _run_process([binary, "--simple", "--secure", "--timeout", "15"], timeout, on_progress)
    fallback_output = fallback[1] + "\n" + fallback[2]
    if fallback[0] != 0:
        raise RuntimeError(_friendly_failure(output or fallback_output, returncode or fallback[0]))
    result = _parse(fallback[1])
    result.update(measured_at=_now(),
                  duration_sec=round(time.monotonic() - started, 1))
    if any(result[key] is None for key in ("download_mbps", "upload_mbps", "ping_ms")):
        raise RuntimeError(_friendly_failure(fallback_output))
    return result


def _metric(value, decimals=2, suffix=""):
    if value is None:
        return "Not reported"
    return f"{value:.{decimals}f}{suffix}"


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
    if link:
        lines.append(f"Result:   {link}")
    else:
        lines.append("Result:   (share link unavailable from CLI this run)")
    return "\n".join(lines)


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
    # Never store the sivel share-image URL; store the real result page.
    result["result_url"] = _page_url(result.get("result_url")) or result.get("result_url")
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
