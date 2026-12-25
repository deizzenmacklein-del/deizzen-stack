#!/usr/bin/env bash
set -Eeuo pipefail

# Preserve interactive prompts when invoked as: curl ... | sudo bash.
if [[ ! -t 0 && -r /dev/tty ]]; then
    exec </dev/tty
fi

REPO="deizzenmacklein-del/deizzen-stack"
BRANCH="main"
MIN_PYTHON="3.8"

error() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

# Read only the fields we need; do not source /etc/os-release as shell code.
read_os_release() {
    local file="${OS_RELEASE_FILE:-/etc/os-release}" line key value
    [[ -r "$file" ]] || error "Cannot read OS release information at $file."
    OS_ID=""
    OS_VERSION=""
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" == *=* ]] || continue
        key=${line%%=*}
        value=${line#*=}
        value=${value#\"}; value=${value%\"}
        value=${value#\'}; value=${value%\'}
        case "$key" in
            ID) OS_ID=$value ;;
            VERSION_ID) OS_VERSION=$value ;;
        esac
    done < "$file"
}

check_host() {
    [[ "$(id -u)" -eq 0 ]] || error "Run as root (for example: sudo bash install.sh)."
    read_os_release
    [[ "$OS_ID" == "ubuntu" ]] || error "This bootstrap supports Ubuntu 22/24/26 releases; detected ${OS_ID:-unknown} ${OS_VERSION:-unknown}."
    [[ "$OS_VERSION" =~ ^(22|24|26)\.([0-9]+)(\.[0-9]+)?$ ]] || error "Supported Ubuntu version families are 22.x, 24.x, and 26.x; detected ${OS_VERSION:-unknown}."
    local major minor
    major=${BASH_REMATCH[1]}
    minor=${BASH_REMATCH[2]}
    if (( major == 22 && minor < 4 )); then
        error "Ubuntu 22.04 or newer is required; detected Ubuntu $OS_VERSION."
    fi

    command -v python3 >/dev/null 2>&1 || error "python3 is required. Install it with: apt-get update && apt-get install -y python3"
    command -v curl >/dev/null 2>&1 || error "curl is required to fetch the project. Install it with: apt-get update && apt-get install -y curl"
    command -v tar >/dev/null 2>&1 || error "tar is required to unpack the project. Install it with: apt-get update && apt-get install -y tar"

    python3 - "$MIN_PYTHON" <<'PY' || error "Python ${MIN_PYTHON} or newer is required."
import sys
minimum = tuple(map(int, sys.argv[1].split('.')))
if sys.version_info[:2] < minimum:
    raise SystemExit(1)
PY
    printf 'Detected Ubuntu %s with Python %s.\n' "$OS_VERSION" "$(python3 --version 2>&1 | awk '{print $2}')"
}

# Case 1: running from a checked-out clone.
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    if [[ -f "$SCRIPT_DIR/lib/stack/installer.py" ]]; then
        check_host
        exec python3 "$SCRIPT_DIR/lib/stack/installer.py" --source "$SCRIPT_DIR" "$@"
    fi
fi

# Case 2: piped from curl | bash.
check_host
TMP="$(mktemp -d /tmp/deizzen-stack-XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

echo "Downloading $REPO@$BRANCH..."
curl --fail --silent --show-error --location "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" \
    | tar -xz -C "$TMP" --strip-components=1

cd "$TMP"
exec python3 lib/stack/installer.py --source "$TMP" "$@"
