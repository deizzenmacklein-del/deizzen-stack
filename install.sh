#!/bin/bash
set -euo pipefail

# Preserve interactive prompts when invoked as: curl ... | sudo bash.
if [ ! -t 0 ] && [ -r /dev/tty ]; then
    exec </dev/tty
fi

REPO="deizzenmacklein-del/deizzen-stack"
BRANCH="main"

# Case 1: running from a checked-out clone
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    if [ -f "$SCRIPT_DIR/lib/stack/installer.py" ]; then
        exec python3 "$SCRIPT_DIR/lib/stack/installer.py" --source "$SCRIPT_DIR" "$@"
    fi
fi

# Case 2: piped from curl | bash
if [ "$(id -u)" -ne 0 ]; then
    echo "must run as root (use sudo)" >&2
    exit 1
fi

TMP="$(mktemp -d /tmp/deizzen-stack-XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

echo "downloading $REPO@$BRANCH..."
curl -fsSL "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" \
    | tar xz -C "$TMP" --strip-components=1

cd "$TMP"
python3 lib/stack/installer.py --source "$TMP" "$@"
