#!/usr/bin/env bash
# Deizzen Stack Stage 2 deploy (app API behind https://panel.deizzen.net/api).
#
#   sudo bash vps-stage2.sh --check    # change nothing; print what would happen
#   sudo bash vps-stage2.sh            # apply
#
# /opt/deizzen-stack is a copied install (not a git checkout). This script
# clones main to a temporary folder and copies files over /opt using the same
# layout as lib/stack/updater.py (lib, bin, tests, docs, systemd, README.md,
# LICENSE, .gitignore; /usr/local/bin/menu; /usr/local/bin/deizzen-users-sync;
# units in /etc/systemd/system). It never runs git in /opt, never deletes
# extra installed files, and never touches /etc/deizzen-stack configs or the
# database except an additive migration (v15) and /etc/deizzen-stack/app-api.env.
# lib/stack/ssh_http.py is NOT installed from the repo: the installed copy stays
# untouched (the ssh_http change is reviewed and deployed separately).
#
# It never touches deizzen-hostintel or deizzen-ssh-http.
set -euo pipefail

APP_DIR=${STAGE2_APP_DIR:-/opt/deizzen-stack}
ETC_DIR=${STAGE2_ETC_DIR:-/etc/deizzen-stack}
VAR_DIR=${STAGE2_VAR_DIR:-/var/lib/deizzen-stack}
DB_PATH=${STAGE2_DB_PATH:-$VAR_DIR/deizzen.db}
APP_ENV=$ETC_DIR/app-api.env
NGINX_AVAIL=${STAGE2_NGINX_AVAIL:-/etc/nginx/sites-available}
NGINX_ENABLED=${STAGE2_NGINX_ENABLED:-/etc/nginx/sites-enabled}
NGINX_CONFD=${STAGE2_NGINX_CONFD:-/etc/nginx/conf.d}
SYSTEMD_DIR=${STAGE2_SYSTEMD_DIR:-/etc/systemd/system}
LOCAL_BIN=${STAGE2_LOCAL_BIN:-/usr/local/bin}
BACKUP_ROOT=${STAGE2_BACKUP_ROOT:-/var/backups/deizzen-stage2}
PORT=${STAGE2_PORT:-8443}
PUBLIC_URL=${STAGE2_PUBLIC_URL:-https://panel.deizzen.net/api/health}
LOCAL_URL=${STAGE2_LOCAL_URL:-http://127.0.0.1:$PORT/api/health}
REPO_URL=${STAGE2_REPO_URL:-https://github.com/deizzenmacklein-del/deizzen-stack.git}
BRANCH=${STAGE2_BRANCH:-main}
SITE_NAME=deizzen-stack.conf
BOT_SERVICE=deizzen-stack-bot.service
APP_SERVICE=deizzen-app-api.service
UNIT=$SYSTEMD_DIR/$APP_SERVICE
USERS_SYNC_BIN=$LOCAL_BIN/deizzen-users-sync
MENU_LINK=$LOCAL_BIN/menu
PY=/usr/bin/python3
[ -x "$PY" ] || PY=$(command -v python3 || true)

CHECK_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=1 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "[stage2] unknown option: $arg" >&2; exit 2 ;;
  esac
done

log()  { echo "[stage2] $*"; }
fail() { echo "[stage2] ERROR: $*" >&2; exit 1; }

[ -n "$PY" ] || fail "python3 not found"
command -v git >/dev/null || fail "git is required to clone main to a temporary folder"
command -v nginx >/dev/null || fail "nginx not installed"
command -v systemctl >/dev/null || fail "systemd not available"
command -v openssl >/dev/null || fail "openssl not installed"
command -v curl >/dev/null || fail "curl not installed"
if [ "${STAGE2_TEST:-0}" != "1" ]; then
  [ "$(id -u)" = "0" ] || fail "run as root: sudo bash $0"
fi

WORK=$(mktemp -d "${TMPDIR:-/tmp}/deizzen-stage2.XXXXXX")
chmod 700 "$WORK"
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

cat > "$WORK/tools.py" <<'PY_EOF'
"""Helpers for vps-stage2.sh: nginx block detection, file diff/copy, DB copy."""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys

COPY_DIRS = ("lib", "bin", "tests", "docs", "systemd")
COPY_FILES = ("README.md", "LICENSE", ".gitignore")
SKIP_NAMES = {"__pycache__", ".git"}
# Never copied: the installed copy stays as it is on the server.
SKIP_FILES = {"lib/stack/ssh_http.py"}


def _strip_comments(text):
    out = []
    i, n = 0, len(text)
    quote = None
    while i < n:
        c = text[i]
        if quote:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in "\"'":
            quote = c
            out.append(c)
            i += 1
            continue
        if c == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def server_blocks(text):
    clean = _strip_comments(text)
    blocks = []
    for m in re.finditer(r"\bserver\s*\{", clean):
        i = m.end()
        depth = 1
        while i < len(clean) and depth:
            if clean[i] == "{":
                depth += 1
            elif clean[i] == "}":
                depth -= 1
            i += 1
        blocks.append((m.start(), i, clean[m.start():i]))
    return blocks


def block_is_443_panel(block):
    listen = re.findall(r"\blisten\s+([^;]+);", block)
    listens_443 = any(re.search(r"(^|:|\s)443(\s|$)", tok) for tok in listen)
    if not listens_443:
        return False
    names = []
    for sn in re.findall(r"\bserver_name\s+([^;]+);", block):
        names.extend(sn.split())
    return "panel.deizzen.net" in names


def parse_dump(dump_text):
    """Return matching server blocks in nginx load order from nginx -T output."""
    sections = []
    cur_file = None
    for line in dump_text.splitlines():
        m = re.match(r"^#\s*configuration file\s+(.+?):\s*$", line)
        if m:
            cur_file = m.group(1)
            sections.append((cur_file, []))
        elif sections:
            sections[-1][1].append(line)
    matches = []
    for fname, lines in sections:
        for _st, _en, block in server_blocks("\n".join(lines)):
            if block_is_443_panel(block):
                matches.append({"file": fname})
    return matches


def cmd_nginx_serving(nginx_enabled, nginx_confd, nginx_bin="nginx", avail=""):
    res = {"mode": None, "matches": [], "note": ""}
    dump = None
    try:
        p = subprocess.run([nginx_bin, "-T"], capture_output=True, text=True, timeout=30)
        if p.returncode == 0 and "server" in (p.stdout or ""):
            dump = p.stdout
    except Exception as exc:
        res["note"] = "nginx -T unavailable: %s" % exc
    if dump is not None:
        res["mode"] = "nginx -T"
        for m in parse_dump(dump):
            res["matches"].append({"file": os.path.realpath(m["file"]), "enabled": os.path.basename(m["file"])})
    else:
        res["mode"] = "file scan"
        files = []
        if os.path.isdir(nginx_enabled):
            for name in sorted(os.listdir(nginx_enabled)):
                files.append(os.path.join(nginx_enabled, name))
        if os.path.isdir(nginx_confd):
            for name in sorted(os.listdir(nginx_confd)):
                if name.endswith(".conf"):
                    files.append(os.path.join(nginx_confd, name))
        for path in files:
            try:
                real = os.path.realpath(path)
                text = open(real, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            for _st, _en, block in server_blocks(text):
                if block_is_443_panel(block):
                    res["matches"].append({"file": real, "enabled": os.path.basename(path)})
    for m in res["matches"]:
        low = (m["file"] + " " + m["enabled"]).lower()
        m["neverbandits"] = "neverbandits" in low
    res["serving"] = res["matches"][0] if res["matches"] else None
    return res


def iter_repo_files(repo):
    for sub in COPY_DIRS:
        root = os.path.join(repo, sub)
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_NAMES)
            for name in sorted(filenames):
                if name.endswith(".pyc") or name in SKIP_NAMES:
                    continue
                rel = os.path.relpath(os.path.join(dirpath, name), repo)
                if rel in SKIP_FILES:
                    continue
                yield rel
    for name in COPY_FILES:
        if os.path.isfile(os.path.join(repo, name)):
            yield name


def cmd_diff(repo, app):
    out = []
    repo_files = list(iter_repo_files(repo))
    for rel in sorted(SKIP_FILES):
        if os.path.isfile(os.path.join(repo, rel)):
            dst = os.path.join(app, rel)
            same = os.path.isfile(dst) and open(os.path.join(repo, rel), "rb").read() == open(dst, "rb").read()
            note = ("installed copy kept, not replaced" if os.path.isfile(os.path.join(app, rel))
                    else "not installed and left absent")
            out.append(("SKIP", rel, note, same))
    for rel in repo_files:
        src = os.path.join(repo, rel)
        dst = os.path.join(app, rel)
        if not os.path.isfile(dst):
            out.append(("NEW", rel))
        else:
            try:
                if open(src, "rb").read() != open(dst, "rb").read():
                    out.append(("DIFF", rel))
            except OSError:
                out.append(("DIFF", rel))
    seen = set(repo_files) | set(SKIP_FILES)
    for sub in COPY_DIRS:
        root = os.path.join(app, sub)
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_NAMES)
            for name in sorted(filenames):
                if name.endswith(".pyc"):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, name), app)
                if rel not in seen:
                    out.append(("LOCAL", rel))
    rows = []
    for item in out:
        if len(item) == 2:
            rows.append({"kind": item[0], "path": item[1], "note": "", "same": False})
        else:
            rows.append({"kind": item[0], "path": item[1], "note": item[2], "same": item[3]})
    print(json.dumps(rows))


def cmd_sync(repo, app):
    copied = 0
    for rel in iter_repo_files(repo):
        src = os.path.join(repo, rel)
        dst = os.path.join(app, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
    menu = os.path.join(app, "bin", "menu")
    if os.path.isfile(menu):
        os.chmod(menu, 0o755)
    print(json.dumps({"copied": copied}))


def cmd_add_api_location(path, port):
    s = open(path, encoding="utf-8").read()
    if re.search(r"location\s+=?\s*/api\b", _strip_comments(s)):
        print("present")
        return
    blocks = server_blocks(s)
    chosen = None
    for st, en, block in blocks:
        if block_is_443_panel(block):
            chosen = (st, en)
            break
    if chosen is None:
        for st, en, block in blocks:
            listen = re.findall(r"\blisten\s+([^;]+);", block)
            if any(re.search(r"(^|:|\s)443(\s|$)", tok) for tok in listen):
                chosen = (st, en)
                break
    if chosen is None:
        print("notfound")
        sys.exit(3)
    snippet = (
        "\n    # Stage 2 app API: only this location was added.\n"
        "    location = /api { return 301 /api/; }\n"
        "    location /api/ {\n"
        "        proxy_pass http://127.0.0.1:%s;\n"
        "        proxy_http_version 1.1;\n"
        "        proxy_set_header Host $host;\n"
        "        proxy_set_header X-Real-IP $remote_addr;\n"
        "        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n"
        "        proxy_set_header X-Forwarded-Proto $scheme;\n"
        "    }\n" % port
    )
    st, en = chosen
    close = en - 1
    open(path, "w", encoding="utf-8").write(s[:close] + snippet + s[close:])
    print("added")


def cmd_db_backup(src, dst):
    s = sqlite3.connect("file:%s?mode=ro" % src, uri=True)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def cmd_db_restore(bak, live):
    s = sqlite3.connect(bak)
    d = sqlite3.connect(live)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def cmd_port_free(port):
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", int(port)))
    except OSError:
        print("busy")
        return
    finally:
        s.close()
    print("free")


def main(argv):
    if not argv:
        sys.exit("tools.py: missing command")
    cmd = argv[0]
    if cmd == "nginx-serving":
        enabled, confd, avail = argv[1], argv[2], argv[3]
        nginx_bin = argv[4] if len(argv) > 4 else "nginx"
        print(json.dumps(cmd_nginx_serving(enabled, confd, nginx_bin, avail)))
    elif cmd == "diff":
        cmd_diff(argv[1], argv[2])
    elif cmd == "sync":
        cmd_sync(argv[1], argv[2])
    elif cmd == "add-api-location":
        cmd_add_api_location(argv[1], argv[2])
    elif cmd == "db-backup":
        cmd_db_backup(argv[1], argv[2])
    elif cmd == "db-restore":
        cmd_db_restore(argv[1], argv[2])
    elif cmd == "port-free":
        cmd_port_free(argv[1])
    else:
        sys.exit("tools.py: unknown command %s" % cmd)


if __name__ == "__main__":
    main(sys.argv[1:])
PY_EOF
TOOLS="$WORK/tools.py"
run_py() { "$PY" "$TOOLS" "$@"; }

# ------------------------------------------------------------------ checks --
[ -d "$APP_DIR" ] || fail "$APP_DIR not found"
[ -d "$APP_DIR/lib/stack" ] || fail "$APP_DIR/lib/stack not found; not a deizzen-stack install"
[ -f "$DB_PATH" ] || fail "database not found: $DB_PATH"
[ -d "$SYSTEMD_DIR" ] || fail "systemd dir not found: $SYSTEMD_DIR"

port_state=$(run_py port-free "$PORT")
[ "$port_state" = "free" ] || fail "port $PORT is already in use; nothing was changed"

NGINX_JSON=$(run_py nginx-serving "$NGINX_ENABLED" "$NGINX_CONFD" "$NGINX_AVAIL" "nginx")
json_get() { printf '%s' "$NGINX_JSON" | "$PY" -c "import sys,json; d=json.load(sys.stdin); print($1)"; }
SERVING_FILE=$(json_get '(d.get("serving") or {}).get("file","")')
SERVING_ENABLED=$(json_get '(d.get("serving") or {}).get("enabled","")')
SERVING_MODE=$(json_get 'd.get("mode") or ""')
SERVING_ALL=$(json_get '", ".join(sorted({(m.get("enabled") or m.get("file","")) for m in d.get("matches",[])}))')
NGINX_NOTE=$(json_get 'd.get("note") or ""')

if [ -z "$SERVING_FILE" ]; then
  fail "no enabled nginx server block for panel.deizzen.net on port 443 found (checked with: $SERVING_MODE). Nothing was changed."
fi
if printf '%s' "$SERVING_FILE $SERVING_ENABLED" | grep -qi neverbandits; then
  fail "neverbandits serves https://panel.deizzen.net on 443 ($SERVING_FILE). This script will not edit neverbandits. Nothing was changed."
fi
if [ "$SERVING_ENABLED" != "$SITE_NAME" ] && [ "$(basename "$SERVING_FILE")" != "$SITE_NAME" ]; then
  fail "unexpected site serves panel.deizzen.net on 443: $SERVING_FILE. Expected $SITE_NAME. Nothing was changed."
fi
if grep -Eq 'location[[:space:]]+=?[[:space:]]*/api([^a-zA-Z0-9_]|$)' "$SERVING_FILE"; then
  fail "$SERVING_FILE already has a /api location. Nothing was changed."
fi
if [ -f "$UNIT" ]; then
  fail "$APP_SERVICE already exists ($UNIT). Nothing was changed."
fi

# ------------------------------------------------------- clone main to temp --
log "cloning $REPO_URL ($BRANCH) to a temporary folder"
git clone --quiet --depth 1 --branch "$BRANCH" "$REPO_URL" "$WORK/repo" \
  || fail "git clone of $BRANCH failed. Nothing was changed."
REPO="$WORK/repo"
REPO_SHA=$(git -C "$REPO" rev-parse HEAD)
[ -d "$REPO/lib/stack" ] || fail "cloned repo does not look like deizzen-stack. Nothing was changed."
grep -q 'def create_pairing_request' "$REPO/lib/stack/app_api.py" 2>/dev/null \
  || fail "cloned $BRANCH has no Stage 2 app_api.py; nothing was changed."

# ------------------------------------------- diff installed files vs repo ---
DIFF_JSON=$(run_py diff "$REPO" "$APP_DIR")
diff_kind() { printf '%s' "$DIFF_JSON" | "$PY" -c "import sys,json; d=json.load(sys.stdin); print('\n'.join(x['path'] for x in d if x['kind']=='$1'))"; }
DIFF_DIFF=$(diff_kind DIFF)
DIFF_NEW=$(diff_kind NEW)
DIFF_LOCAL=$(diff_kind LOCAL)
DIFF_SKIP=$(printf '%s' "$DIFF_JSON" | "$PY" -c "import sys,json; d=json.load(sys.stdin); print('\n'.join(('same as repo' if x['same'] else 'differs from repo')+': '+x['path'] for x in d if x['kind']=='SKIP'))")
count_lines() { if [ -z "$1" ]; then echo 0; else printf '%s\n' "$1" | wc -l | tr -d ' '; fi; }
N_DIFF=$(count_lines "$DIFF_DIFF")
N_NEW=$(count_lines "$DIFF_NEW")
N_LOCAL=$(count_lines "$DIFF_LOCAL")

# systemd units + helper files that differ (repo layout, outside /opt)
UNITS_TO_INSTALL=""
UNITS_NEW=""
for f in "$REPO"/systemd/*.service "$REPO"/systemd/*.timer; do
  [ -f "$f" ] || continue
  name=$(basename "$f")
  case "$name" in
    deizzen-stack-usage.service|deizzen-stack-bandwidth.service|deizzen-stack-bandwidth.timer|\
    deizzen-stack-ssh-usage.service|deizzen-stack-ssh-usage.timer|deizzen-stack-expiry.service|\
    deizzen-stack-expiry.timer|deizzen-stack-bot.service|deizzen-users-sync.service|\
    deizzen-users-sync.timer|deizzen-speed-web.service) ;;
    *) continue ;;
  esac
  if [ ! -f "$SYSTEMD_DIR/$name" ]; then
    UNITS_TO_INSTALL="$UNITS_TO_INSTALL $name"
    UNITS_NEW="$UNITS_NEW $name"
  elif ! cmp -s "$f" "$SYSTEMD_DIR/$name"; then
    UNITS_TO_INSTALL="$UNITS_TO_INSTALL $name"
  fi
done
USERS_SYNC_CHANGED=0
if [ -f "$REPO/lib/stack/users_sync.py" ]; then
  if [ ! -f "$USERS_SYNC_BIN" ] || ! cmp -s "$REPO/lib/stack/users_sync.py" "$USERS_SYNC_BIN"; then
    USERS_SYNC_CHANGED=1
  fi
fi
MENU_CHANGED=0
if [ -f "$REPO/bin/menu" ]; then
  if [ ! -L "$MENU_LINK" ] || [ "$(readlink "$MENU_LINK" 2>/dev/null || true)" != "$APP_DIR/bin/menu" ]; then
    MENU_CHANGED=1
  fi
fi

REQ_LINE="none (app_api.py and the bot use the Python standard library only)"
if [ -f "$REPO/requirements.txt" ] && [ -s "$REPO/requirements.txt" ]; then
  REQ_LINE="pip install -r $REPO/requirements.txt"
fi

print_plan() {
  echo "---------------------------------------------------------------"
  echo " app dir (copied install, not git) : $APP_DIR"
  echo " database                          : $DB_PATH"
  echo " port $PORT                         : $port_state (127.0.0.1 only)"
  echo " nginx 443 site for panel.deizzen.net: $SERVING_FILE (enabled: $SERVING_ENABLED)"
  echo "   detected by                     : $SERVING_MODE${NGINX_NOTE:+ ($NGINX_NOTE)}"
  [ -n "$SERVING_ALL" ] && echo "   all matching sites              : $SERVING_ALL"
  echo " repo $BRANCH (temp clone)          : $REPO_SHA"
  echo " installed files that differ from repo ($N_DIFF):"
  if [ -n "$DIFF_DIFF" ]; then printf '%s\n' "$DIFF_DIFF" | sed 's/^/   CHANGE /'; fi
  echo " new files from repo ($N_NEW):"
  if [ -n "$DIFF_NEW" ]; then printf '%s\n' "$DIFF_NEW" | sed 's/^/   NEW    /'; fi
  echo " installed-only files ($N_LOCAL) - kept untouched:"
  if [ -n "$DIFF_LOCAL" ]; then printf '%s\n' "$DIFF_LOCAL" | sed 's/^/   LOCAL  /'; fi
  echo " kept as installed (not installed from repo):"
  if [ -n "$DIFF_SKIP" ]; then printf '%s\n' "$DIFF_SKIP" | sed 's/^/   SKIP   /'; fi
  echo " systemd units to install/refresh  :${UNITS_TO_INSTALL:- none}"
  echo " /usr/local/bin/deizzen-users-sync : $([ "$USERS_SYNC_CHANGED" = 1 ] && echo 'will be refreshed' || echo 'unchanged')"
  echo " /usr/local/bin/menu symlink       : $([ "$MENU_CHANGED" = 1 ] && echo "will point to $APP_DIR/bin/menu" || echo 'unchanged')"
  echo " dependencies for new code         : $REQ_LINE"
  echo " new config (mode 600, secrets)    : $APP_ENV"
  echo " database migration                : v15 (adds app_pairings, app_tokens; additive only)"
  echo " new unit                          : $UNIT (runs $APP_DIR/lib/stack/app_api.py)"
  echo " nginx change                      : add /api location to $SERVING_FILE only, then nginx -t and reload"
  echo " bot                               : $BOT_SERVICE restore users, restart, check active"
  echo " not touched                       : neverbandits, deizzen-hostintel, deizzen-ssh-http, installed lib/stack/ssh_http.py, other nginx locations"
  echo " checks                            : $LOCAL_URL and $PUBLIC_URL must return 200"
  echo " backups                           : $BACKUP_ROOT/<utc-time>/ (opt, database, units, nginx site, env)"
  echo " rollback                          : $BACKUP_ROOT/<utc-time>/rollback.sh (runs automatically on error)"
  echo "---------------------------------------------------------------"
}

if [ "$CHECK_ONLY" = "1" ]; then
  echo "[stage2] CHECK ONLY - no changes will be made"
  print_plan
  echo "[stage2] CHECK OK - install can proceed"
  exit 0
fi

echo "[stage2] install plan"
print_plan

# ------------------------------------------------------------------ backup --
TS=$(date -u +%Y%m%d-%H%M%S)
BK=$BACKUP_ROOT/$TS
mkdir -p "$BK/units"
chmod 700 "$BK" "$BK/units"

log "backing up /opt install, database, units, nginx site and env to $BK"
cp -a "$APP_DIR" "$BK/opt"
run_py db-backup "$DB_PATH" "$BK/deizzen.db" || fail "database backup failed; nothing was changed"
[ -s "$BK/deizzen.db" ] || fail "database backup is empty; nothing was changed"
shopt -s nullglob
for u in "$SYSTEMD_DIR"/deizzen*.service "$SYSTEMD_DIR"/deizzen*.timer; do
  cp -a "$u" "$BK/units/"
done
shopt -u nullglob
cp -a "$SERVING_FILE" "$BK/nginx-site"
printf '%s\n' "$SERVING_FILE" > "$BK/nginx-file"
printf '%s\n' "$SERVING_ENABLED" > "$BK/nginx-enabled"
printf '%s\n' "$REPO_SHA" > "$BK/REPO_SHA"
if [ -n "$UNITS_NEW" ]; then printf '%s\n' $UNITS_NEW > "$BK/new-units.txt"; else : > "$BK/new-units.txt"; fi
if [ -f "$USERS_SYNC_BIN" ]; then cp -a "$USERS_SYNC_BIN" "$BK/users-sync-bin"; fi
if [ -L "$MENU_LINK" ]; then readlink "$MENU_LINK" > "$BK/menu-link"; elif [ -e "$MENU_LINK" ]; then cp -a "$MENU_LINK" "$BK/menu-file"; fi
if [ -f "$APP_ENV" ]; then cp -a "$APP_ENV" "$BK/app-api.env"; touch "$BK/had-app-env"; fi
printf '%s\n' "$DIFF_DIFF" > "$BK/differing-files.txt"
cp "$WORK/tools.py" "$BK/tools.py"
if [ -f "$APP_DIR/lib/stack/ssh_http.py" ]; then
  mkdir -p "$BK/kept"
  cp -p "$APP_DIR/lib/stack/ssh_http.py" "$BK/kept/ssh_http.py"
  sha256sum "$APP_DIR/lib/stack/ssh_http.py" > "$BK/ssh_http.py.sha256"
fi

cat > "$BK/rollback.sh" <<ROLLBACK
#!/usr/bin/env bash
# Roll back the Stage 2 install to the backup in this folder.
set -euo pipefail
BK="$BK"; APP_DIR="$APP_DIR"; DB_PATH="$DB_PATH"; SYSTEMD_DIR="$SYSTEMD_DIR"
USERS_SYNC_BIN="$USERS_SYNC_BIN"; MENU_LINK="$MENU_LINK"
APP_ENV="$APP_ENV"; BOT_SERVICE="$BOT_SERVICE"; APP_SERVICE="$APP_SERVICE"; PY="$PY"
say() { echo "[rollback] \$*"; }

say "stopping app API"
systemctl disable --now "\$APP_SERVICE" 2>/dev/null || true
rm -f "\$SYSTEMD_DIR/\$APP_SERVICE"

say "stopping bot for the database restore"
systemctl stop "\$BOT_SERVICE" 2>/dev/null || true

say "restoring /opt install (this also puts back the installed lib/stack/ssh_http.py)"
rm -rf "\$APP_DIR"
cp -a "\$BK/opt" "\$APP_DIR"

say "restoring systemd units"
shopt -s nullglob
for u in "\$BK/units"/*; do cp -a "\$u" "\$SYSTEMD_DIR/"; done
shopt -u nullglob
if [ -f "\$BK/new-units.txt" ]; then
  while IFS= read -r name; do
    [ -n "\$name" ] || continue
    if [ ! -e "\$BK/units/\$name" ]; then rm -f "\$SYSTEMD_DIR/\$name"; fi
  done < "\$BK/new-units.txt"
fi
if [ -f "\$BK/users-sync-bin" ]; then cp -a "\$BK/users-sync-bin" "\$USERS_SYNC_BIN"; else rm -f "\$USERS_SYNC_BIN"; fi
if [ -f "\$BK/menu-link" ]; then
  rm -f "\$MENU_LINK"; ln -s "\$(cat "\$BK/menu-link")" "\$MENU_LINK"
elif [ -f "\$BK/menu-file" ]; then rm -f "\$MENU_LINK"; cp -a "\$BK/menu-file" "\$MENU_LINK"; else rm -f "\$MENU_LINK"; fi
if [ -f "\$BK/had-app-env" ]; then cp -a "\$BK/app-api.env" "\$APP_ENV"; else rm -f "\$APP_ENV"; fi
systemctl daemon-reload || true

say "restoring nginx site and reloading"
cp -a "\$BK/nginx-site" "\$(cat "\$BK/nginx-file")"
if nginx -t; then systemctl reload nginx || true; else say "nginx -t failed after restore"; fi

say "restoring database"
"\$PY" "\$BK/tools.py" db-restore "\$BK/deizzen.db" "\$DB_PATH" || {
  say "sqlite restore failed; copying the backup file"
  cp -a "\$BK/deizzen.db" "\$DB_PATH"
}

say "restarting bot"
systemctl start "\$BOT_SERVICE" 2>/dev/null || true
systemctl is-active --quiet "\$BOT_SERVICE" && say "bot active" || say "bot not active - check: journalctl -u \$BOT_SERVICE -n 30"
say "rollback done. The install, units, nginx site, env and database are back to the backup."
ROLLBACK
chmod 700 "$BK/rollback.sh"

on_exit() {
  rc=$?
  trap - EXIT
  cleanup
  if [ "$rc" -ne 0 ]; then
    echo "[stage2] FAILED (exit $rc). Running rollback..." >&2
    bash "$BK/rollback.sh" || true
  fi
  exit "$rc"
}
trap on_exit EXIT

# ------------------------------------------------------- copy repo to /opt --
log "listing installed files that differ from repo (also saved to $BK/differing-files.txt)"
[ -n "$DIFF_DIFF" ] && printf '%s\n' "$DIFF_DIFF" | sed 's/^/[stage2]   CHANGE /' || true
[ -n "$DIFF_NEW" ] && printf '%s\n' "$DIFF_NEW" | sed 's/^/[stage2]   NEW    /' || true
log "copying $REPO_SHA into $APP_DIR (overlay; extra installed files are kept)"
run_py sync "$REPO" "$APP_DIR" >/dev/null

# ----------------------------------------- outside-/opt files (updater layout)
log "installing files outside $APP_DIR (updater layout)"
if [ -f "$APP_DIR/bin/menu" ]; then
  mkdir -p "$LOCAL_BIN"
  rm -f "$MENU_LINK"
  ln -s "$APP_DIR/bin/menu" "$MENU_LINK"
fi
if [ "$USERS_SYNC_CHANGED" = "1" ] && [ -f "$REPO/lib/stack/users_sync.py" ]; then
  mkdir -p "$LOCAL_BIN"
  tmp="$USERS_SYNC_BIN.tmp.$$"
  cp "$REPO/lib/stack/users_sync.py" "$tmp"
  chmod 700 "$tmp"
  mv -f "$tmp" "$USERS_SYNC_BIN"
fi
UNITS_CHANGED=0
for name in $UNITS_TO_INSTALL; do
  src="$REPO/systemd/$name"
  [ -f "$src" ] || continue
  tmp="$SYSTEMD_DIR/.$name.tmp.$$"
  cp "$src" "$tmp"
  chmod 644 "$tmp"
  mv -f "$tmp" "$SYSTEMD_DIR/$name"
  UNITS_CHANGED=1
done
[ "$UNITS_CHANGED" = "1" ] && systemctl daemon-reload

# ------------------------------------------------------- dependency check ----
if [ -f "$REPO/requirements.txt" ] && [ -s "$REPO/requirements.txt" ]; then
  log "installing Python requirements for new code"
  "$PY" -m pip install --quiet -r "$REPO/requirements.txt" || fail "pip install failed"
fi
log "checking imports for new code (no new third-party packages; stdlib only)"
PYTHONPATH="$APP_DIR/lib" "$PY" -c "import stack.app_api, stack.telegram_bot, stack.updater, stack.health, stack.online, stack.state, stack.paid_flow, sqlite3; print('[stage2] imports OK')"
if [ -f "$BK/ssh_http.py.sha256" ]; then
  sha256sum -c --status "$BK/ssh_http.py.sha256" || fail "installed lib/stack/ssh_http.py changed unexpectedly"
  log "installed lib/stack/ssh_http.py is unchanged (not installed from repo)"
fi

# ----------------------------------------------------------- env + migrate ---
log "writing $APP_ENV (mode 600; secrets are generated once and never printed)"
read_env() {
  key="$1"; file="$2"
  [ -f "$file" ] || { echo ""; return 0; }
  grep -E "^${key}=" "$file" 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d '\r' | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//" || true
}
PAIRING_SECRET=""
TOKEN_SECRET=""
BOT_USERNAME=""
if [ -f "$APP_ENV" ]; then
  PAIRING_SECRET=$(read_env DEIZZEN_PAIRING_SECRET "$APP_ENV")
  TOKEN_SECRET=$(read_env DEIZZEN_TOKEN_SECRET "$APP_ENV")
  BOT_USERNAME=$(read_env DEIZZEN_BOT_USERNAME "$APP_ENV")
fi
if [ -z "$PAIRING_SECRET" ] || [ -z "$TOKEN_SECRET" ]; then
  PAIRING_SECRET=$(openssl rand -hex 32)
  TOKEN_SECRET=$(openssl rand -hex 32)
fi
mkdir -p "$ETC_DIR"
old_umask=$(umask)
umask 077
cat > "$APP_ENV" <<ENV
DEIZZEN_APP_API_HOST=127.0.0.1
DEIZZEN_APP_API_PORT=$PORT
DEIZZEN_DB_PATH=$DB_PATH
DEIZZEN_PAIRING_SECRET=$PAIRING_SECRET
DEIZZEN_TOKEN_SECRET=$TOKEN_SECRET
DEIZZEN_BOT_USERNAME=$BOT_USERNAME
ENV
chmod 600 "$APP_ENV"
umask "$old_umask"
unset PAIRING_SECRET TOKEN_SECRET

log "applying migration v15 (adds app_pairings and app_tokens only)"
set -a
. "$APP_ENV"
set +a
PYTHONPATH="$APP_DIR/lib" "$PY" -c "import stack.app_api, stack.db; d = stack.db.DB(); d.close()"

# --------------------------------------------------------------- app unit ---
log "installing and starting $APP_SERVICE on 127.0.0.1:$PORT"
cat > "$UNIT" <<UNITFILE
[Unit]
Description=Deizzen Stack app API (panel.deizzen.net/api)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_ENV
Environment=PYTHONPATH=$APP_DIR/lib
ExecStart=$PY $APP_DIR/lib/stack/app_api.py
Restart=on-failure
RestartSec=5s
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
UNITFILE
chmod 644 "$UNIT"
systemctl daemon-reload
systemctl enable --now "$APP_SERVICE"

# ------------------------------------------------------------------ nginx ---
log "adding only the /api location to $SERVING_FILE"
added=$(run_py add-api-location "$SERVING_FILE" "$PORT") || { cp -a "$BK/nginx-site" "$SERVING_FILE"; fail "could not find the 443 server block in $SERVING_FILE"; }
if [ "$added" != "added" ]; then
  cp -a "$BK/nginx-site" "$SERVING_FILE"
  fail "nginx site already had /api or block not found ($added); restored the site file"
fi
if ! nginx -t; then
  cp -a "$BK/nginx-site" "$SERVING_FILE"
  fail "nginx -t failed; restored the nginx site file"
fi
systemctl reload nginx

# -------------------------------------------------------------------- bot ---
log "restarting $BOT_SERVICE using the repo's users-sync gate"
BOT_CONFIGURED=0
if [ -f "$ETC_DIR/bot.env" ] && grep -Eq '^BOT_TOKEN=.+' "$ETC_DIR/bot.env" && grep -Eq '^ADMIN_ID=.+' "$ETC_DIR/bot.env"; then
  BOT_CONFIGURED=1
fi
if [ "$BOT_CONFIGURED" = "1" ] && [ -x "$USERS_SYNC_BIN" ]; then
  "$PY" "$USERS_SYNC_BIN" --restore-only || fail "users sync restore failed; bot was not restarted"
  "$PY" "$USERS_SYNC_BIN" || log "users sync save failed; the timer will retry"
  systemctl enable --now deizzen-users-sync.timer 2>/dev/null || true
fi
systemctl enable "$BOT_SERVICE" 2>/dev/null || true
systemctl restart "$BOT_SERVICE"
sleep 1
systemctl is-active --quiet "$BOT_SERVICE" || fail "$BOT_SERVICE is not active after restart"
log "$BOT_SERVICE is active"

# ----------------------------------------------------------------- checks ---
log "checking the app API"
systemctl is-active --quiet "$APP_SERVICE" || fail "$APP_SERVICE is not active"
sleep 1
local_code=$(curl -sS -m 5 -o /dev/null -w '%{http_code}' "$LOCAL_URL" || true)
[ "$local_code" = "200" ] || fail "local API check failed: HTTP $local_code ($LOCAL_URL)"
public_code=$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "$PUBLIC_URL" || true)
[ "$public_code" = "200" ] || fail "public API check failed: HTTP $public_code ($PUBLIC_URL)"

log "OK: API is live on https://panel.deizzen.net/api (127.0.0.1:$PORT)"
log "OK: $BOT_SERVICE is active"
log "backup and rollback: sudo bash $BK/rollback.sh"
trap - EXIT
cleanup

