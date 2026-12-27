#!/usr/bin/env python3
"""Read-only live speed-test page for https://<DOMAIN>/speed/<id>.

The Nginx site forwards only `location ^~ /speed/` to this small local
server (127.0.0.1:10086). The page shows the real test as it happens,
using the official Ookla CLI's JSON-lines progress. It never accepts
input, never lists anything, and exposes only allow-listed fields from
speed_live.public_state(). Links expire after 24 hours.

It is labelled "DEIZZEN STACK server speed test (measured with Speedtest
by Ookla)" and does not copy Ookla's logo or page design.
"""
import argparse
import html
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import speed_live
from .speedtest_ui import NO_OFFICIAL_LINK

LABEL = "DEIZZEN STACK server speed test (measured with Speedtest by Ookla)"

NGINX_SPEED_PORT = 10086
NGINX_SITE = Path("/etc/nginx/sites-available/deizzen-stack.conf")
NGINX_BACKUP_DIR = Path("/etc/deizzen-stack/backups")
SPEED_LOCATION_MARKER = "location ^~ /speed/"
NGINX_SPEED_LOCATION = (
    "\n    location ^~ /speed/ {\n"
    f"        proxy_pass http://127.0.0.1:{NGINX_SPEED_PORT};\n"
    "        proxy_http_version 1.1;\n"
    "        proxy_set_header Host $host;\n"
    "        proxy_set_header X-Real-IP $remote_addr;\n"
    "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n"
    "        proxy_set_header X-Forwarded-Proto $scheme;\n"
    "        proxy_read_timeout 30s;\n"
    "        proxy_send_timeout 30s;\n"
    "        add_header Cache-Control \"no-store\" always;\n"
    "    }\n"
)

CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
       "connect-src 'self'; img-src 'none'; base-uri 'none'; form-action 'none'; "
       "frame-ancestors 'none'")


def _default_runner(cmd, timeout=30):
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)
        return done.returncode, (done.stdout or "").strip(), (done.stderr or "").strip()
    except FileNotFoundError:
        return 127, "", f"command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout: {' '.join(cmd)}"
    except Exception as exc:
        return 1, "", str(exc)


def ensure_nginx_speed_location(site=None, backup_dir=None, runner=None):
    """Add ONLY the /speed/ location to the Deizzen nginx site.

    Backs up the config first. If `nginx -t` fails, the previous bytes are
    restored and nginx is not reloaded. On success nginx is reloaded,
    never restarted. Idempotent: an existing /speed/ location is left
    untouched. Returns {ok, changed, detail, backup}.
    """
    site = Path(site or NGINX_SITE)
    backup_dir = Path(backup_dir or NGINX_BACKUP_DIR)
    runner = runner or _default_runner
    result = {"ok": False, "changed": False, "detail": "", "backup": None}
    if not site.is_file():
        result["detail"] = f"nginx site not found ({site}); /speed/ location not added"
        return result
    try:
        original = site.read_bytes()
        text = original.decode("utf-8", "replace")
    except OSError as exc:
        result["detail"] = f"nginx site unreadable: {exc}"
        return result
    if SPEED_LOCATION_MARKER in text or re.search(r"location\s+\^~\s+/speed/", text):
        result.update(ok=True, detail="/speed/ location already present; nginx config unchanged")
        return result
    close = text.rfind("}")
    if close < 0 or "server" not in text[:close]:
        result["detail"] = "nginx site has no server block; /speed/ location not added"
        return result
    updated = text[:close] + NGINX_SPEED_LOCATION + text[close:]
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        try:
            backup_dir.chmod(0o700)
        except OSError:
            pass
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = backup_dir / f"{site.name}.before-speed-{stamp}.bak"
        counter = 1
        while backup.exists():
            backup = backup_dir / f"{site.name}.before-speed-{stamp}-{counter}.bak"
            counter += 1
        backup.write_bytes(original)
        try:
            backup.chmod(0o600)
        except OSError:
            pass
        result["backup"] = str(backup)
        site.write_bytes(updated.encode("utf-8"))
    except OSError as exc:
        result["detail"] = f"could not write nginx config or backup: {exc}"
        try:
            site.write_bytes(original)
        except OSError:
            pass
        return result
    rc, out, err = runner(["nginx", "-t"], timeout=30)
    if rc != 0:
        try:
            site.write_bytes(original)
        except OSError:
            pass
        result["detail"] = ("nginx -t failed; previous nginx config restored: "
                            + ((err or out) or "nginx -t error")[-300:])
        return result
    rc, out, err = runner(["systemctl", "reload", "nginx"], timeout=30)
    if rc != 0:
        try:
            site.write_bytes(original)
        except OSError:
            pass
        runner(["systemctl", "reload", "nginx"], timeout=30)
        result["detail"] = ("nginx reload failed; previous nginx config restored: "
                            + ((err or out) or "systemctl reload error")[-200:])
        return result
    result.update(ok=True, changed=True,
                  detail="/speed/ location added; nginx -t passed; nginx reloaded (not restarted)")
    return result


def _num(value, decimals=2):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"{number:.{decimals}f}"


def _utc(iso):
    if not iso:
        return "—"
    return str(iso).replace("T", " ").replace("Z", " UTC")


def _status_text(state):
    if state.get("status") == "done":
        return "Finished"
    if state.get("status") == "error":
        return "Could not finish"
    phase = state.get("phase")
    return {
        "starting": "Starting…",
        "ping": "Measuring ping and jitter…",
        "download": "Measuring download…",
        "upload": "Measuring upload…",
    }.get(phase, "Starting…")


def render_page(state):
    """Full HTML page for one live or finished run (read-only)."""
    pub = speed_live.public_state(state) or {}
    esc = html.escape
    status = pub.get("status") or "starting"
    link = pub.get("result_url")
    if status == "done":
        if link:
            result_html = (f'<a href="{esc(link, quote=True)}" target="_blank" '
                           f'rel="noopener noreferrer">{esc(link)}</a>')
        else:
            result_html = esc(NO_OFFICIAL_LINK)
    elif status == "error":
        result_html = esc(pub.get("error") or "The speed test could not be completed.")
    else:
        result_html = "Shown here when the test finishes."
    initial = json.dumps(pub, separators=(",", ":"), sort_keys=True).replace("</", "<\\/")
    phase_text = _status_text(pub)

    def bar(name, value):
        try:
            pct = max(0.0, min(1.0, float(value or 0))) * 100
        except (TypeError, ValueError):
            pct = 0.0
        return f'<i data-bar="{name}" style="width:{pct:.0f}%"></i>'

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>DEIZZEN STACK server speed test</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: #07101e; color: #eef5ff; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif; line-height: 1.45; }}
  main {{ max-width: 720px; margin: 0 auto; padding: 20px 16px 36px; }}
  .brand {{ color: #22d3ee; font-weight: 800; letter-spacing: .12em; font-size: 14px; }}
  h1 {{ margin: 6px 0 4px; font-size: 30px; line-height: 1.15; }}
  .label {{ margin: 0 0 18px; color: #a9c1db; font-size: 14px; }}
  .status {{ display: flex; align-items: center; gap: 10px; background: #0d213c; border: 1px solid #19395e; border-radius: 14px; padding: 12px 14px; font-weight: 700; }}
  .dot {{ width: 10px; height: 10px; border-radius: 50%; background: #22d3ee; flex: 0 0 auto; }}
  body[data-status="done"] .dot {{ background: #34d399; }}
  body[data-status="error"] .dot {{ background: #f87171; }}
  .cards {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin: 16px 0; }}
  .card {{ background: #0b1a30; border: 1px solid #19395e; border-radius: 16px; padding: 14px; min-height: 118px; }}
  .card.wide {{ grid-column: 1 / -1; }}
  .card h2 {{ margin: 0 0 8px; font-size: 13px; text-transform: uppercase; letter-spacing: .08em; color: #8ca9c8; }}
  .value {{ font-size: 34px; font-weight: 800; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }}
  .unit {{ font-size: 15px; color: #8ca9c8; font-weight: 600; margin-left: 4px; }}
  .meter {{ height: 8px; background: #152e4c; border-radius: 999px; margin-top: 10px; overflow: hidden; }}
  .meter i {{ display: block; height: 100%; width: 0; background: #22d3ee; border-radius: 999px; transition: width .3s linear; }}
  .times p {{ margin: 4px 0; font-size: 14px; color: #c8d8ea; }}
  .note {{ color: #8ca9c8; font-size: 13px; }}
  .result {{ background: #0d213c; border: 1px solid #19395e; border-radius: 14px; padding: 14px; margin-top: 16px; }}
  .result h2 {{ margin: 0 0 6px; font-size: 15px; }}
  #result-link {{ margin: 0; font-size: 15px; overflow-wrap: anywhere; }}
  #result-link a {{ color: #7dd3fc; }}
  footer {{ margin-top: 22px; color: #7f9ab8; font-size: 12px; }}
</style>
</head>
<body data-status="{esc(status, quote=True)}">
<main id="speed-root" data-id="{esc(pub.get('id') or '', quote=True)}">
  <header>
    <div class="brand">DEIZZEN STACK</div>
    <h1>Server speed test</h1>
    <p class="label">{esc(LABEL)}</p>
  </header>
  <section class="status" aria-live="polite">
    <span class="dot" aria-hidden="true"></span>
    <span data-field="phase">{esc(phase_text)}</span>
  </section>
  <section class="cards">
    <div class="card">
      <h2>Ping</h2>
      <div class="value"><span data-field="ping">{_num(pub.get("ping_ms"))}</span><span class="unit">ms</span></div>
      <div class="meter">{bar("ping", pub.get("ping_progress"))}</div>
    </div>
    <div class="card">
      <h2>Jitter</h2>
      <div class="value"><span data-field="jitter">{_num(pub.get("jitter_ms"))}</span><span class="unit">ms</span></div>
    </div>
    <div class="card wide">
      <h2>Download</h2>
      <div class="value"><span data-field="download">{_num(pub.get("download_mbps"))}</span><span class="unit">Mbps</span></div>
      <div class="meter">{bar("download", pub.get("download_progress"))}</div>
    </div>
    <div class="card wide">
      <h2>Upload</h2>
      <div class="value"><span data-field="upload">{_num(pub.get("upload_mbps"))}</span><span class="unit">Mbps</span></div>
      <div class="meter">{bar("upload", pub.get("upload_progress"))}</div>
    </div>
  </section>
  <section class="times">
    <p>Started: <span data-field="started">{esc(_utc(pub.get("started_at")))}</span></p>
    <p>Finished: <span data-field="finished">{esc(_utc(pub.get("finished_at")))}</span></p>
    <p class="note">Updates come from the Speedtest CLI's real progress output on this server. This page is read-only and shows no account or server details. The link expires 24 hours after the test starts.</p>
  </section>
  <section class="result">
    <h2>Official Ookla result</h2>
    <p id="result-link">{result_html}</p>
  </section>
  <p class="note" id="progress-note"></p>
  <footer>Measured on this server with Speedtest by Ookla. DEIZZEN STACK is not affiliated with or endorsed by Ookla.</footer>
</main>
<script>
(function () {{
  var initial = {initial};
  var root = document.getElementById("speed-root");
  var stateUrl = "/speed/" + encodeURIComponent(root.getAttribute("data-id") || "") + "/state.json";
  function set(key, text) {{
    var nodes = document.querySelectorAll('[data-field="' + key + '"]');
    for (var i = 0; i < nodes.length; i++) nodes[i].textContent = text;
  }}
  function num(value, decimals) {{
    return (typeof value === "number" && isFinite(value)) ? value.toFixed(decimals) : "—";
  }}
  function utc(iso) {{
    return iso ? String(iso).replace("T", " ").replace("Z", " UTC") : "—";
  }}
  function setBar(name, value) {{
    var nodes = document.querySelectorAll('[data-bar="' + name + '"]');
    var pct = Math.max(0, Math.min(1, Number(value) || 0)) * 100;
    for (var i = 0; i < nodes.length; i++) nodes[i].style.width = pct.toFixed(0) + "%";
  }}
  function render(s) {{
    document.body.setAttribute("data-status", s.status || "");
    var phase = "Starting…";
    if (s.status === "done") phase = "Finished";
    else if (s.status === "error") phase = "Could not finish";
    else if (s.phase === "ping") phase = "Measuring ping and jitter…";
    else if (s.phase === "download") phase = "Measuring download…";
    else if (s.phase === "upload") phase = "Measuring upload…";
    set("phase", phase);
    set("ping", num(s.ping_ms, 2));
    set("jitter", num(s.jitter_ms, 2));
    set("download", num(s.download_mbps, 2));
    set("upload", num(s.upload_mbps, 2));
    set("started", utc(s.started_at));
    set("finished", utc(s.finished_at));
    setBar("ping", s.ping_progress);
    setBar("download", s.download_progress);
    setBar("upload", s.upload_progress);
    var box = document.getElementById("result-link");
    box.textContent = "";
    if (s.status === "done") {{
      if (s.result_url) {{
        var a = document.createElement("a");
        a.href = s.result_url;
        a.textContent = s.result_url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        box.appendChild(a);
      }} else {{
        box.textContent = {json.dumps(NO_OFFICIAL_LINK)};
      }}
    }} else if (s.status === "error") {{
      box.textContent = s.error || "The speed test could not be completed.";
    }} else {{
      box.textContent = "Shown here when the test finishes.";
    }}
  }}
  render(initial);
  if (initial.status === "starting" || initial.status === "running") {{
    var timer = setInterval(function () {{
      fetch(stateUrl, {{cache: "no-store"}})
        .then(function (r) {{ if (!r.ok) throw new Error("state"); return r.json(); }})
        .then(function (s) {{
          render(s);
          if (s.status === "done" || s.status === "error") {{
            clearInterval(timer);
            document.getElementById("progress-note").textContent = "";
          }}
        }})
        .catch(function () {{
          document.getElementById("progress-note").textContent = "Connection lost. Reload this page to try again.";
        }});
    }}, 500);
  }}
}})();
</script>
</body>
</html>
"""


NOT_FOUND_HTML = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>Speed test link expired</title></head>
<body style="margin:0;background:#07101e;color:#eef5ff;font-family:Arial,sans-serif">
<main style="max-width:560px;margin:0 auto;padding:40px 20px">
<h1 style="font-size:24px">Speed test link not found</h1>
<p>This link is invalid or it has expired. Speed test links last 24 hours.</p>
<p><a href="/" style="color:#7dd3fc">Go to the home page</a></p>
</main>
</body>
</html>
"""


class SpeedWebHandler(BaseHTTPRequestHandler):
    server_version = "DeizzenSpeedPage/1.0"
    sys_version = ""

    def log_message(self, fmt, *args):
        # Never log client IP addresses or query strings.
        return

    def _send(self, code, body, content_type="text/html; charset=utf-8", extra=None):
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CSP)
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _not_found(self):
        self._send(404, NOT_FOUND_HTML)

    def _method_not_allowed(self):
        self._send(405, "Method not allowed. This page is read-only.\n",
                   "text/plain; charset=utf-8", {"Allow": "GET, HEAD"})

    def _route(self):
        path = urlsplit(self.path).path
        if not path.startswith("/speed/"):
            return self._not_found()
        rest = path[len("/speed/"):].strip("/")
        want_json = rest.endswith("/state.json")
        run_id = rest[:-len("/state.json")] if want_json else rest
        if "/" in run_id or not speed_live.RUN_ID_RE.match(run_id or ""):
            return self._not_found()
        state = speed_live.load_run(run_id)
        if state is None:
            return self._not_found()
        if want_json:
            body = json.dumps(speed_live.public_state(state), separators=(",", ":"))
            self._send(200, body, "application/json; charset=utf-8")
        else:
            self._send(200, render_page(state))

    def do_GET(self):
        self._route()

    def do_HEAD(self):
        self._route()

    do_POST = _method_not_allowed
    do_PUT = _method_not_allowed
    do_DELETE = _method_not_allowed
    do_PATCH = _method_not_allowed
    do_OPTIONS = _method_not_allowed


def make_server(host="127.0.0.1", port=None):
    if port is None:
        port = int(os.environ.get("DEIZZEN_SPEED_WEB_PORT", str(NGINX_SPEED_PORT)))
    server = ThreadingHTTPServer((host, int(port)), SpeedWebHandler)
    server.daemon_threads = True
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(prog="speed_web", description="Deizzen live speed-test page")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("DEIZZEN_SPEED_WEB_PORT", str(NGINX_SPEED_PORT))))
    parser.add_argument("--ensure-nginx", action="store_true",
                        help="add only the /speed/ location to nginx, validate, reload")
    parser.add_argument("--cleanup", action="store_true", help="delete expired speed test states and exit")
    args = parser.parse_args(argv)
    if args.ensure_nginx:
        result = ensure_nginx_speed_location()
        print(result["detail"])
        return 0 if result["ok"] else 1
    if args.cleanup:
        print(f"removed {speed_live.cleanup_expired()} expired speed test link(s)")
        return 0
    server = make_server(host=args.host, port=args.port)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
