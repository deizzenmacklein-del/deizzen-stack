#!/usr/bin/env bash
set -Eeuo pipefail

# Deizzen Stack one-command bootstrap.
# Hardened against the "hangs with nothing happening" failure:
#  - every step prints immediately (no silent buffered waits)
#  - downloads retry with connect timeouts and visible progress
#  - Python runs unbuffered (-u) so prompts/output appear instantly
#  - when piped (curl | sudo bash), stdin is reopened from /dev/tty
#    ONLY for the installer prompts phase, via a saved fd — the
#    script body itself is read from the pipe, never from the tty.

REPO="deizzenmacklein-del/deizzen-stack"
BRANCH="main"
MIN_PYTHON="3.8"

log() { printf '[deizzen] %s\n' "$*"; }
error() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

read_os_release() {
    local file="${OS_RELEASE_FILE:-/etc/os-release}" line key value
    [[ -r "$file" ]] || error "Cannot read OS release information at $file."
    OS_ID=""; OS_VERSION=""
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" == *=* ]] || continue
        key=${line%%=*}; value=${line#*=}
        value=${value#\"}; value=${value%\"}
        value=${value#\'}; value=${value%\'}
        case "$key" in
            ID) OS_ID=$value ;;
            VERSION_ID) OS_VERSION=$value ;;
        esac
    done < "$file"
}

check_host() {
    log "Checking host..."
    [[ "$(id -u)" -eq 0 ]] || error "Run as root (for example: sudo bash install.sh)."
    read_os_release
    [[ "$OS_ID" == "ubuntu" || "$OS_ID" == "debian" ]] || error "This bootstrap supports Ubuntu 22/24/26 and Debian; detected ${OS_ID:-unknown} ${OS_VERSION:-unknown}."
    command -v python3 >/dev/null 2>&1 || error "python3 is required. Install it with: apt-get update && apt-get install -y python3"
    command -v curl >/dev/null 2>&1 || error "curl is required to fetch the project. Install it with: apt-get update && apt-get install -y curl"
    command -v tar >/dev/null 2>&1 || error "tar is required to unpack the project. Install it with: apt-get update && apt-get install -y tar"
    python3 - "$MIN_PYTHON" <<'PY' || error "Python ${MIN_PYTHON} or newer is required."
import sys
minimum = tuple(map(int, sys.argv[1].split('.')))
if sys.version_info[:2] < minimum:
    raise SystemExit(1)
PY
    log "Detected ${OS_ID} ${OS_VERSION} with Python $(python3 --version 2>&1 | awk '{print $2}')."
}

run_installer() {
    local src="$1"; shift
    # If stdin is not a terminal (curl pipe), point the installer's
    # stdin at /dev/tty so its prompts work — children still get
    # stdin=/dev/null inside the installer, so nothing can block.
    if [[ ! -t 0 && -r /dev/tty ]]; then
        log "Starting installer (interactive prompts on this terminal)..."
        python3 -u "$src/lib/stack/installer.py" --source "$src" "$@" </dev/tty
    else
        log "Starting installer..."
        python3 -u "$src/lib/stack/installer.py" --source "$src" "$@"
    fi
}

# Case 1: running from a checked-out clone.
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    if [[ -f "$SCRIPT_DIR/lib/stack/installer.py" ]]; then
        check_host
        run_installer "$SCRIPT_DIR" "$@"
        exit $?
    fi
fi

# Case 2: piped from curl | sudo bash.
check_host
TMP="$(mktemp -d /tmp/deizzen-stack-XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

log "Downloading $REPO@$BRANCH (with retries)..."
curl --fail --show-error --location --retry 3 --retry-delay 2 --connect-timeout 20 --max-time 300 \
    "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" \
    | tar -xz -C "$TMP" --strip-components=1 \
    || error "Download failed. Check internet/DNS on this VPS, then re-run the command."

[[ -f "$TMP/lib/stack/installer.py" ]] || error "Downloaded archive is incomplete (installer.py missing)."
log "Download OK. Starting Deizzen Stack installer..."
run_installer "$TMP" "$@"
