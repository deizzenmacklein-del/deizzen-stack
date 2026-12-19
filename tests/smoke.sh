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
