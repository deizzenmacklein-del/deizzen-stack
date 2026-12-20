#!/bin/bash
set -u
PASS=0; FAIL=0
chk() {
    local label="$1"; shift
    if "$@" >/dev/null 2>&1; then
        echo "  OK   $label"; PASS=$((PASS+1))
    else
        echo "  FAIL $label"; FAIL=$((FAIL+1))
    fi
}
echo "=== DEIZZEN STACK SMOKE TEST ==="
chk "xray active"              systemctl is-active xray
chk "nginx active"             systemctl is-active nginx
chk "deizzen-ssh-http active"  systemctl is-active deizzen-ssh-http
chk "port 80 listening"        bash -c "ss -tlnp | grep -q ':80 '"
chk "port 443 listening"       bash -c "ss -tlnp | grep -q ':443 '"
chk "port 10001 listening"     bash -c "ss -tlnp | grep -q ':10001'"
chk "port 10002 listening"     bash -c "ss -tlnp | grep -q ':10002'"
chk "port 10003 listening"     bash -c "ss -tlnp | grep -q ':10003'"
chk "port 10085 (api)"         bash -c "ss -tlnp | grep -q ':10085'"
chk "menu exists"              test -x /usr/local/bin/menu
chk "stack.conf exists"        test -f /etc/deizzen-stack/stack.conf
chk "xray config valid"        bash -c "xray -test -config /usr/local/etc/xray/config.json"
chk "nginx config valid"       nginx -t
chk "certbot dry-run"          certbot renew --dry-run --quiet
echo "=== $PASS passed, $FAIL failed ==="
exit $((FAIL > 0))

# --- Phase 3a additions ---
echo "=== DEIZZEN STACK SMOKE — Phase 3a checks ==="
P2=0; F2=0
chk2() {
    local label="$1"; shift
    if "$@" >/dev/null 2>&1; then
        echo "  OK   $label"; P2=$((P2+1))
    else
        echo "  FAIL $label"; F2=$((F2+1))
    fi
}
chk2 "expiry timer file"     test -f /etc/systemd/system/deizzen-stack-expiry.timer
chk2 "expiry service file"   test -f /etc/systemd/system/deizzen-stack-expiry.service
chk2 "expiry timer active"   systemctl is-active deizzen-stack-expiry.timer
chk2 "expiry worker runs"    bash -c "python3 /opt/deizzen-stack/lib/stack/expiry_worker.py"
echo "=== phase 3a: $P2 passed, $F2 failed ==="

# --- Phase 3b: bandwidth ---
echo "=== DEIZZEN STACK SMOKE — Phase 3b checks ==="
P3=0; F3=0
chk3() {
    local label="$1"; shift
    if "$@" >/dev/null 2>&1; then
        echo "  OK   $label"; P3=$((P3+1))
    else
        echo "  FAIL $label"; F3=$((F3+1))
    fi
}
chk3 "bandwidth timer file"   test -f /etc/systemd/system/deizzen-stack-bandwidth.timer
chk3 "bandwidth service file" test -f /etc/systemd/system/deizzen-stack-bandwidth.service
chk3 "bandwidth timer active" systemctl is-active deizzen-stack-bandwidth.timer
echo "=== phase 3b: $P3 passed, $F3 failed ==="
