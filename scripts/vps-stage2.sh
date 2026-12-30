#!/usr/bin/env bash
# Deizzen Stack Stage 2 deploy (app API behind https://panel.deizzen.net/api).
#
#   sudo bash vps-stage2.sh
#
# What it does:
#   1. Checks the port 8443 is free, then backs up the database, the nginx
#      site config and the current git commit.
#   2. Updates /opt/deizzen-stack to origin/main.
#   3. Creates /etc/deizzen-stack/app-api.env (mode 600) with fresh secrets
#      (never printed) and runs migration v15.
#   4. Starts deizzen-app-api.service on 127.0.0.1:8443 only.
#   5. Adds ONLY a /api location to the panel.deizzen.net server block,
#      runs nginx -t, then reloads nginx. Nothing else on 443 is changed.
#   6. Checks http://127.0.0.1:8443/api/health and
#      https://panel.deizzen.net/api/health, and that the bot is still active.
#   7. Writes /var/backups/deizzen-stage2/<time>/rollback.sh.
#      Any failure after the backup runs the rollback automatically.
set -euo pipefail

APP=/opt/deizzen-stack
ETC=/etc/deizzen-stack
DB=/var/lib/deizzen-stack/deizzen.db
APP_ENV=$ETC/app-api.env
SITE=/etc/nginx/sites-available/deizzen-stack.conf
UNIT=/etc/systemd/system/deizzen-app-api.service
PORT=8443
BOT_SERVICE=deizzen-stack-bot.service
TS=$(date -u +%Y%m%d-%H%M%S)
BK=/var/backups/deizzen-stage2/$TS

log() { echo "[stage2] $*"; }
fail() { echo "[stage2] ERROR: $*" >&2; exit 1; }

[ "$(id -u)" = "0" ] || fail "run as root: sudo bash $0"
[ -d "$APP/.git" ] || fail "$APP is not a git checkout"
[ -f "$DB" ] || fail "database not found: $DB"
[ -f "$SITE" ] || fail "nginx site not found: $SITE"
command -v nginx >/dev/null || fail "nginx not installed"
command -v systemctl >/dev/null || fail "systemd not available"
command -v curl >/dev/null || fail "curl not installed"
command -v openssl >/dev/null || fail "openssl not installed"

if ss -ltn "sport = :$PORT" 2>/dev/null | grep -q LISTEN; then
  fail "port $PORT is already in use; nothing was changed"
fi
if [ -f "$UNIT" ]; then
  fail "deizzen-app-api.service already exists; nothing was changed"
fi
if grep -Eq 'location[[:space:]]+/api' "$SITE"; then
  fail "nginx already has a /api location; nothing was changed"
fi

mkdir -p "$BK"
chmod 700 "$BK"

# ---------------------------------------------------------------- backup ----
log "backing up database, nginx config and git state to $BK"
if command -v sqlite3 >/dev/null; then
  sqlite3 "$DB" ".backup '$BK/deizzen.db'"
else
  cp -a "$DB" "$BK/deizzen.db"
fi
[ -s "$BK/deizzen.db" ] || fail "database backup is empty; nothing was changed"
cp -a "$SITE" "$BK/deizzen-stack.conf"
cp -a "$ETC/bot.env" "$BK/bot.env" 2>/dev/null || true
PREV_SHA=$(git -C "$APP" rev-parse HEAD)
echo "$PREV_SHA" > "$BK/PREV_SHA"
git -C "$APP" status --porcelain > "$BK/git-status.txt" || true
git -C "$APP" diff > "$BK/local-changes.patch" || true

cat > "$BK/rollback.sh" <<ROLLBACK
#!/usr/bin/env bash
set -euo pipefail
systemctl disable --now deizzen-app-api.service 2>/dev/null || true
rm -f "$UNIT"
systemctl daemon-reload || true
cp -a "$BK/deizzen-stack.conf" "$SITE"
nginx -t && systemctl reload nginx || true
if ! systemctl is-active --quiet nginx; then systemctl start nginx || true; fi
if command -v sqlite3 >/dev/null; then
  sqlite3 "$DB" ".restore '$BK/deizzen.db'" 2>/dev/null || true
else
  cp -a "$BK/deizzen.db" "$DB"
fi
git -C "$APP" reset --hard "$PREV_SHA"
systemctl restart "$BOT_SERVICE" 2>/dev/null || true
echo "[stage2] rolled back to $PREV_SHA. nginx, database and code are back to the backup."
ROLLBACK
chmod 700 "$BK/rollback.sh"

on_exit() {
  rc=$?
  trap - EXIT
  if [ "$rc" -ne 0 ]; then
    echo "[stage2] FAILED (exit $rc). Running rollback..." >&2
    bash "$BK/rollback.sh" || true
  fi
  exit "$rc"
}
trap on_exit EXIT

# ---------------------------------------------------------------- update ----
log "updating $APP to origin/main"
git -C "$APP" fetch --quiet origin main
git -C "$APP" checkout --quiet main 2>/dev/null || git -C "$APP" checkout --quiet -B main origin/main
git -C "$APP" reset --hard --quiet origin/main
[ -f "$APP/lib/stack/app_api.py" ] || fail "app_api.py missing after update"

# --------------------------------------------------------------- secrets ----
log "writing $APP_ENV (mode 600, secrets not shown)"
read_env() {
  # Read a key from an env file, or print an empty string.
  key="$1"; file="$2"
  [ -f "$file" ] || { echo ""; return 0; }
  grep -E "^${key}=" "$file" 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d '\r' | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//" || true
}
PAIRING_SECRET=""
TOKEN_SECRET=""
if [ -f "$APP_ENV" ]; then
  PAIRING_SECRET=$(read_env DEIZZEN_PAIRING_SECRET "$APP_ENV")
  TOKEN_SECRET=$(read_env DEIZZEN_TOKEN_SECRET "$APP_ENV")
fi
if [ -z "$PAIRING_SECRET" ] || [ -z "$TOKEN_SECRET" ]; then
  PAIRING_SECRET=$(openssl rand -hex 32)
  TOKEN_SECRET=$(openssl rand -hex 32)
fi
BOT_USERNAME=$(read_env DEIZZEN_BOT_USERNAME "$APP_ENV")
old_umask=$(umask)
umask 077
cat > "$APP_ENV" <<ENV
DEIZZEN_APP_API_HOST=127.0.0.1
DEIZZEN_APP_API_PORT=$PORT
DEIZZEN_DB_PATH=$DB
DEIZZEN_PAIRING_SECRET=$PAIRING_SECRET
DEIZZEN_TOKEN_SECRET=$TOKEN_SECRET
DEIZZEN_BOT_USERNAME=$BOT_USERNAME
ENV
chmod 600 "$APP_ENV"
umask "$old_umask"
unset PAIRING_SECRET TOKEN_SECRET

# ------------------------------------------------------------- migration ----
log "applying migration v15 (adds app_pairings and app_tokens only)"
set -a
. "$APP_ENV"
set +a
PYTHONPATH="$APP/lib" /usr/bin/python3 -c "import stack.app_api, stack.db; d = stack.db.DB(); d.close()"

# --------------------------------------------------------------- service ----
log "installing deizzen-app-api.service on 127.0.0.1:$PORT"
cat > "$UNIT" <<UNITFILE
[Unit]
Description=Deizzen Stack app API (panel.deizzen.net/api)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=$APP
EnvironmentFile=$APP_ENV
Environment=PYTHONPATH=$APP/lib
ExecStart=/usr/bin/python3 $APP/lib/stack/app_api.py
Restart=on-failure
RestartSec=5s
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
UNITFILE
systemctl daemon-reload
systemctl enable --now deizzen-app-api.service

# ----------------------------------------------------------------- nginx ----
log "adding only the /api location to $SITE"
SITE="$SITE" /usr/bin/python3 - <<'PY'
import os
import re
import sys
path = os.environ["SITE"]
s = open(path, encoding="utf-8").read()
if re.search(r"location\s+=?\s*/api\b", s):
    print("api location already present")
    sys.exit(0)
blocks = []
for m in re.finditer(r"server\s*\{", s):
    i = m.end()
    depth = 1
    while i < len(s) and depth:
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
        i += 1
    blocks.append((m.start(), i))
chosen = None
for st, en in blocks:
    b = s[st:en]
    if "listen" in b and "443" in b and "panel.deizzen.net" in b:
        chosen = (st, en)
        break
if chosen is None:
    for st, en in blocks:
        b = s[st:en]
        if "listen" in b and "443" in b:
            chosen = (st, en)
            break
if chosen is None:
    sys.exit("no port 443 server block found")
snippet = """
    # Stage 2 app API: only this location was added.
    location = /api { return 301 /api/; }
    location /api/ {
        proxy_pass http://127.0.0.1:8443;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
"""
st, en = chosen
close = en - 1  # the closing brace of the server block
open(path, "w", encoding="utf-8").write(s[:close] + snippet + s[close:])
print("api location added")
PY
nginx -t
systemctl reload nginx

# ----------------------------------------------------------------- checks ---
log "restarting the bot to load the new code (config is unchanged)"
systemctl restart "$BOT_SERVICE"
sleep 1
systemctl is-active --quiet "$BOT_SERVICE" || fail "bot service is not active"

sleep 1
local_code=$(curl -sS -m 5 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/health" || true)
[ "$local_code" = "200" ] || fail "local API check failed: HTTP $local_code"

public_code=$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "https://panel.deizzen.net/api/health" || true)
[ "$public_code" = "200" ] || fail "https://panel.deizzen.net/api/health failed: HTTP $public_code"

log "OK: API is live on https://panel.deizzen.net/api (port $PORT bound to 127.0.0.1)"
log "OK: bot service is active"
log "Backup and rollback: sudo bash $BK/rollback.sh"
trap - EXIT
