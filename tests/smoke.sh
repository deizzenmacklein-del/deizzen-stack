#!/bin/bash
set -uo pipefail
PASS=0; FAIL=0
chk() {
    local label="$1"; shift
    if "$@" >/dev/null 2>&1; then
        echo "  OK   $label"; PASS=$((PASS+1))
    else
        echo "  FAIL $label"; FAIL=$((FAIL+1))
    fi
}
chk_output() {
    local label="$1"; shift
    local output rc
    output=$("$@" 2>/dev/null); rc=$?
    if (( rc == 0 )); then echo "  OK   $label"; PASS=$((PASS+1))
    else echo "  FAIL $label"; FAIL=$((FAIL+1)); fi
}
echo "=== DEIZZEN STACK SMOKE TEST ==="
chk "xray active"              systemctl is-active xray
chk "nginx active"             systemctl is-active nginx
chk "deizzen-ssh-http active"  systemctl is-active deizzen-ssh-http
for port in 80 443 10001 10002 10003 10085; do
    chk "port $port listening" bash -c "ss -tlnp | grep -q ':${port}\\>'"
done
chk "menu exists"              test -x /usr/local/bin/menu
chk "stack.conf exists"        test -f /etc/deizzen-stack/stack.conf
chk "xray config valid"        xray -test -config /usr/local/etc/xray/config.json
chk "nginx config valid"       nginx -t
chk "expiry timer active"      systemctl is-active deizzen-stack-expiry.timer
chk "bandwidth timer active"   systemctl is-active deizzen-stack-bandwidth.timer
chk "SSH usage timer active"   systemctl is-active deizzen-stack-ssh-usage.timer
chk "expiry service file"      test -f /etc/systemd/system/deizzen-stack-expiry.service
chk "bandwidth service file"   test -f /etc/systemd/system/deizzen-stack-bandwidth.service
chk "SSH usage service file"   test -f /etc/systemd/system/deizzen-stack-ssh-usage.service
chk_output "expiry worker runs" python3 /opt/deizzen-stack/lib/stack/expiry_worker.py
chk_output "bandwidth worker runs" python3 /opt/deizzen-stack/lib/stack/bandwidth_worker.py
chk_output "SSH usage worker runs" python3 /opt/deizzen-stack/lib/stack/ssh_usage_worker.py
if [[ -x /usr/local/bin/menu && -f /etc/deizzen-stack/stack.conf ]]; then
    DOMAIN=$(awk -F= '$1=="DOMAIN" {print $2; exit}' /etc/deizzen-stack/stack.conf)
    if [[ -n "$DOMAIN" ]]; then
        for path in vless vmess trojan-ws; do
            if timeout 7 curl -sk --http1.1 --resolve "${DOMAIN}:443:127.0.0.1" -o /dev/null -w '%{http_code}' \
                -H 'Connection: Upgrade' -H 'Upgrade: websocket' \
                -H 'Sec-WebSocket-Version: 13' -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==' \
                "https://${DOMAIN}/${path}" 2>/dev/null | grep -q '^101$'; then
                echo "  OK   local WS handshake /${path}"; PASS=$((PASS+1))
            else echo "  FAIL local WS handshake /${path}"; FAIL=$((FAIL+1)); fi
        done
    else echo "  FAIL local WS handshake: DOMAIN missing"; FAIL=$((FAIL+1)); fi
else echo "  FAIL local WS handshake: menu/config unavailable"; FAIL=$((FAIL+1)); fi
chk_output "SSH-HTTP CONNECT handshake" python3 - <<'PY_CONNECT'
import socket
s=socket.create_connection(("127.0.0.1",80),timeout=3); s.settimeout(3)
s.sendall(b"CONNECT [host]:GET HTTP/1.1\r\nHost: [host_port]\r\n\r\n")
data=b""
while b"101" not in data or b"SSH-2.0" not in data:
    chunk=s.recv(2048)
    if not chunk: break
    data += chunk
s.close()
if b"101" not in data or b"SSH-2.0" not in data: raise SystemExit(1)
PY_CONNECT
if [[ -x /usr/local/bin/menu ]]; then
    chk_output "all configured tunnel selftests" /usr/local/bin/menu selftest --protocol all --insecure --json
fi
if grep -RniE 'deizzen\.net|vps\.deizzen\.net|bolt\.deizzen\.net|example\.com|your\.domain' \
    /opt/deizzen-stack/lib /opt/deizzen-stack/bin /opt/deizzen-stack/install.sh /opt/deizzen-stack/systemd \
    --exclude-dir=__pycache__ >/dev/null 2>&1; then
    echo "  FAIL no hardcoded runtime domains"; FAIL=$((FAIL+1))
else echo "  OK   no hardcoded runtime domains"; PASS=$((PASS+1)); fi
echo "=== $PASS passed, $FAIL failed ==="
exit $((FAIL > 0))
