#!/usr/bin/env bash
# Deizzen Stack Stage 2 code update (safe to run again on an installed server).
#
#   sudo bash vps-update-stage2.sh --check   # change nothing; print the plan
#   sudo bash vps-update-stage2.sh           # apply
#
# Copies code from a temporary clone of main into /opt/deizzen-stack (overlay;
# extra installed files are kept). lib/stack/ssh_http.py is NEVER copied or
# changed: the installed copy stays as it is. Never edits nginx, systemd units
# or /etc/deizzen-stack configs. Never touches neverbandits, deizzen-hostintel
# or deizzen-ssh-http. Backs up first and rolls back on error.
set -euo pipefail

APP_DIR=${STAGE2_APP_DIR:-/opt/deizzen-stack}
DB_PATH=${STAGE2_DB_PATH:-/var/lib/deizzen-stack/deizzen.db}
BACKUP_ROOT=${STAGE2_BACKUP_ROOT:-/var/backups/deizzen-stage2}
REPO_URL=${STAGE2_REPO_URL:-https://github.com/deizzenmacklein-del/deizzen-stack.git}
BRANCH=${STAGE2_BRANCH:-main}
PORT=${STAGE2_PORT:-8443}
LOCAL_URL=${STAGE2_LOCAL_URL:-http://127.0.0.1:$PORT/api/health}
PUBLIC_URL=${STAGE2_PUBLIC_URL:-https://panel.deizzen.net/api/health}
APP_SERVICE=deizzen-app-api.service
BOT_SERVICE=deizzen-stack-bot.service
TEST_MODE=${STAGE2_TEST:-0}
PY=/usr/bin/python3
[ -x "$PY" ] || PY=$(command -v python3 || true)

CHECK_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK_ONLY=1 ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "[stage2-update] unknown option: $arg" >&2; exit 2 ;;
  esac
done

log()  { echo "[stage2-update] $*"; }
fail() { echo "[stage2-update] ERROR: $*" >&2; exit 1; }

[ -n "$PY" ] || fail "python3 not found"
command -v git >/dev/null || fail "git is required to clone main to a temporary folder"
command -v curl >/dev/null || fail "curl not installed"
if [ "$TEST_MODE" != "1" ]; then
  [ "$(id -u)" = "0" ] || fail "run as root: sudo bash $0"
  command -v systemctl >/dev/null || fail "systemd not available"
fi

[ -d "$APP_DIR" ] || fail "$APP_DIR not found"
[ -d "$APP_DIR/lib/stack" ] || fail "$APP_DIR/lib/stack not found; not a deizzen-stack install"
[ -f "$DB_PATH" ] || fail "database not found: $DB_PATH"

WORK=$(mktemp -d "${TMPDIR:-/tmp}/deizzen-update.XXXXXX")
chmod 700 "$WORK"
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

cat > "$WORK/tools.py" <<'PY_EOF'
"""Helpers for vps-update-stage2.sh: file diff/copy (ssh_http.py skipped), DB backup."""
import json
import os
import shutil
import sqlite3
import sys

COPY_DIRS = ("lib", "bin", "tests", "docs", "systemd")
COPY_FILES = ("README.md", "LICENSE", ".gitignore")
SKIP_NAMES = {"__pycache__", ".git"}
# Never copied: the installed copy stays as it is on the server.
SKIP_FILES = {"lib/stack/ssh_http.py"}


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
    for rel in sorted(SKIP_FILES):
        if os.path.isfile(os.path.join(repo, rel)):
            dst = os.path.join(app, rel)
            same = os.path.isfile(dst) and open(os.path.join(repo, rel), "rb").read() == open(dst, "rb").read()
            note = "kept as installed, never replaced" if os.path.isfile(dst) else "not installed and left absent"
            out.append({"kind": "SKIP", "path": rel, "note": note})
    for rel in iter_repo_files(repo):
        src = os.path.join(repo, rel)
        dst = os.path.join(app, rel)
        if not os.path.isfile(dst):
            out.append({"kind": "NEW", "path": rel})
        elif open(src, "rb").read() != open(dst, "rb").read():
            out.append({"kind": "DIFF", "path": rel})
    print(json.dumps(out))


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


def cmd_db_backup(src, dst):
    source = sqlite3.connect(src, timeout=30)
    target = sqlite3.connect(dst)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def cmd_db_restore(src, dst):
    source = sqlite3.connect(src)
    target = sqlite3.connect(dst, timeout=30)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "diff":
        cmd_diff(sys.argv[2], sys.argv[3])
    elif cmd == "sync":
        cmd_sync(sys.argv[2], sys.argv[3])
    elif cmd == "db-backup":
        cmd_db_backup(sys.argv[2], sys.argv[3])
    elif cmd == "db-restore":
        cmd_db_restore(sys.argv[2], sys.argv[3])
    else:
        sys.exit("tools.py: unknown command %s" % cmd)
PY_EOF
TOOLS="$WORK/tools.py"
run_py() { "$PY" "$TOOLS" "$@"; }

# ------------------------------------------------------- clone main to temp --
log "cloning $REPO_URL ($BRANCH) to a temporary folder"
git clone --quiet --depth 1 --branch "$BRANCH" "$REPO_URL" "$WORK/repo" \
  || fail "git clone of $BRANCH failed. Nothing was changed."
REPO="$WORK/repo"
REPO_SHA=$(git -C "$REPO" rev-parse HEAD)
[ -d "$REPO/lib/stack" ] || fail "cloned repo does not look like deizzen-stack. Nothing was changed."
grep -q 'def create_pairing_request' "$REPO/lib/stack/app_api.py" 2>/dev/null \
  || fail "cloned $BRANCH has no Stage 2 app_api.py; nothing was changed."

# ------------------------------------------------ list what will change -----
DIFF_JSON=$(run_py diff "$REPO" "$APP_DIR")
show_kind() { printf '%s' "$DIFF_JSON" | "$PY" -c "import sys,json; d=json.load(sys.stdin); print('\n'.join(x['path'] for x in d if x['kind']=='$1'))"; }
CHANGED=$(show_kind DIFF)
NEW=$(show_kind NEW)
SKIP_NOTE=$(printf '%s' "$DIFF_JSON" | "$PY" -c "import sys,json; d=json.load(sys.stdin); print('\n'.join(x['note']+': '+x['path'] for x in d if x['kind']=='SKIP'))")

echo "---------------------------------------------------------------"
echo " app dir (copied install, not git) : $APP_DIR"
echo " database                          : $DB_PATH"
echo " repo $BRANCH (temp clone)          : $REPO_SHA"
echo " files that will be updated:"
if [ -n "$CHANGED" ]; then printf '%s\n' "$CHANGED" | sed 's/^/   CHANGE /'; else echo "   none"; fi
echo " new files from repo:"
if [ -n "$NEW" ]; then printf '%s\n' "$NEW" | sed 's/^/   NEW    /'; else echo "   none"; fi
echo " kept as installed (never copied):"
if [ -n "$SKIP_NOTE" ]; then printf '%s\n' "$SKIP_NOTE" | sed 's/^/   SKIP   /'; fi
echo " not touched                       : nginx, systemd units, /etc/deizzen-stack configs, neverbandits, deizzen-hostintel, deizzen-ssh-http"
echo " services restarted after copy     : $APP_SERVICE, $BOT_SERVICE"
echo " checks                            : $LOCAL_URL and $PUBLIC_URL must return 200"
echo " backup + rollback                 : $BACKUP_ROOT/<utc-time>/rollback.sh"
echo "---------------------------------------------------------------"

if [ "$CHECK_ONLY" = "1" ]; then
  echo "[stage2-update] CHECK ONLY - no changes were made"
  exit 0
fi

# ------------------------------------------------------------------ backup --
TS=$(date -u +%Y%m%d-%H%M%S)
BK=$BACKUP_ROOT/$TS
mkdir -p "$BK"
chmod 700 "$BK"
log "backing up $APP_DIR and the database to $BK"
cp -a "$APP_DIR" "$BK/opt"
run_py db-backup "$DB_PATH" "$BK/deizzen.db" || fail "database backup failed; nothing was changed"
[ -s "$BK/deizzen.db" ] || fail "database backup is empty; nothing was changed"
if [ -f "$APP_DIR/lib/stack/ssh_http.py" ]; then
  sha256sum "$APP_DIR/lib/stack/ssh_http.py" > "$BK/ssh_http.py.sha256"
  cp -p "$APP_DIR/lib/stack/ssh_http.py" "$BK/ssh_http.py"
fi
printf '%s\n' "$REPO_SHA" > "$BK/REPO_SHA"

cat > "$BK/rollback.sh" <<ROLLBACK
#!/usr/bin/env bash
# Roll back this code update to the backup in this folder.
set -euo pipefail
BK="$BK"; APP_DIR="$APP_DIR"; DB_PATH="$DB_PATH"; TEST_MODE="$TEST_MODE"
APP_SERVICE="$APP_SERVICE"; BOT_SERVICE="$BOT_SERVICE"
if [ "\$TEST_MODE" != "1" ]; then
  systemctl stop "\$APP_SERVICE" "\$BOT_SERVICE" 2>/dev/null || true
fi
rm -rf "\$APP_DIR"
cp -a "\$BK/opt" "\$APP_DIR"
if [ -f "\$BK/ssh_http.py.sha256" ]; then
  sha256sum -c --status "\$BK/ssh_http.py.sha256" || { echo "[rollback] ssh_http.py checksum mismatch" >&2; exit 1; }
fi
if [ "\$TEST_MODE" != "1" ]; then
  systemctl start "\$APP_SERVICE" "\$BOT_SERVICE" 2>/dev/null || true
fi
echo "[rollback] files are back to the backup. The database was not changed."
ROLLBACK
chmod 700 "$BK/rollback.sh"

on_exit() {
  rc=$?
  trap - EXIT
  cleanup
  if [ "$rc" -ne 0 ]; then
    echo "[stage2-update] FAILED (exit $rc). Running rollback..." >&2
    bash "$BK/rollback.sh" || true
  fi
  exit "$rc"
}
trap on_exit EXIT

# --------------------------------------------------------- copy repo files --
log "updating files in $APP_DIR from $REPO_SHA (overlay; extra installed files are kept)"
run_py sync "$REPO" "$APP_DIR" >/dev/null

if [ -f "$BK/ssh_http.py.sha256" ]; then
  sha256sum -c --status "$BK/ssh_http.py.sha256" || fail "installed lib/stack/ssh_http.py changed unexpectedly"
  log "installed lib/stack/ssh_http.py is unchanged (never copied from repo)"
fi

log "checking imports"
PYTHONPATH="$APP_DIR/lib" "$PY" -c "import stack.app_api, stack.telegram_bot, stack.updater, stack.health, stack.online, stack.state, stack.paid_flow, sqlite3; print('[stage2-update] imports OK')"

# ---------------------------------------------------------------- restart ---
if [ "$TEST_MODE" != "1" ]; then
  log "restarting $APP_SERVICE and $BOT_SERVICE"
  systemctl restart "$APP_SERVICE"
  systemctl restart "$BOT_SERVICE"
  sleep 2
  systemctl is-active --quiet "$APP_SERVICE" || fail "$APP_SERVICE is not active after restart"
  systemctl is-active --quiet "$BOT_SERVICE" || fail "$BOT_SERVICE is not active after restart"
  log "checking the app API"
  local_code=$(curl -sS -m 5 -o /dev/null -w '%{http_code}' "$LOCAL_URL" || true)
  [ "$local_code" = "200" ] || fail "local API check failed: HTTP $local_code ($LOCAL_URL)"
  public_code=$(curl -sS -m 10 -o /dev/null -w '%{http_code}' "$PUBLIC_URL" || true)
  [ "$public_code" = "200" ] || fail "public API check failed: HTTP $public_code ($PUBLIC_URL)"
fi

log "OK: code updated to $REPO_SHA"
log "OK: lib/stack/ssh_http.py was not touched"
if [ "$TEST_MODE" != "1" ]; then
  log "backup and rollback: sudo bash $BK/rollback.sh"
fi
trap - EXIT
cleanup
