# Deizzen Stack — Troubleshooting

Symptom → diagnosis → fix for every failure mode encountered in real use.

| Symptom | Section |
|---|---|
| Installer fails at STEP 1 — DNS | 1 |
| Certbot: cannot bind port 80 | 2 |
| Xray fails to start (permission) | 3 |
| Nginx returns 400/502 on WebSocket | 4 |
| Account "already exists" on re-create | 5 |
| SSH renew doesn't unlock the user | 6 |
| SSH resets during handshake | 7 |
| git push fails (identity / auth) | 8 |

## 1. Installer fails at STEP 1 — DNS

    FAIL DNS: your.domain does not resolve — create an A record to <ip>

**Diagnose:**
    dig +short your.domain

**Fix:** in your DNS panel add `A @ → <VPS IP>` (or `A sub → <IP>` for a subdomain).
Wait 1–2 min (TTL), then re-run the installer.

## 2. Certbot — could not bind TCP port 80

Something other than the installer is on port 80.

**Diagnose:**
    sudo ss -tlnp | grep ':80 '
    sudo nginx -T 2>/dev/null | grep 'listen 80'

**Fix:** the installer detects nginx `listen 80` configs in both
`/etc/nginx/sites-enabled` and `/etc/nginx/conf.d` and disables them before
Certbot; ordinary files are preserved with `.disabled-by-deizzen-<timestamp>` (files
from `sites-enabled` are moved into `/etc/nginx/deizzen-disabled/` so nginx
does not load the backup) and symlinks are unlinked. Port 80 belongs to `deizzen-ssh-http` after install.
Restore a saved ordinary vhost from `/etc/nginx/deizzen-disabled/` or its `conf.d` backup by moving it back to its original name/location,
reviewing its port binding, running `sudo nginx -t`, and restarting nginx. Do
not restore another port-80 server while the relay owns port 80.

## 3. Xray fails to start — permission denied

    open /usr/local/etc/xray/config.json: permission denied

Xray runs as user `xray` (not root). If the config file or its directory
is owned by root with mode 600, xray cannot read it.

**Fix:**
    sudo chown -R xray:xray /usr/local/etc/xray
    sudo chmod 750 /usr/local/etc/xray
    sudo chmod 640 /usr/local/etc/xray/config.json
    sudo systemctl restart xray

## 4. Nginx returns 400 or 502 on WebSocket paths

**400 Bad Request** — usually `listen 443 ssl http2;` is enabled.
HTTP/2 forbids the `Upgrade` header, so WebSocket handshakes fail.
Fix: remove `http2` from `listen 443` in the site file, reload nginx.

**502 Bad Gateway** — nginx reached the upstream but the backend
did not respond. Check the target port is listening:
    sudo ss -tlnp | grep ':10001'      # VLESS
    sudo systemctl status xray

## 5. "account already exists" after delete + re-create

Deleting an account sets `status='deleted'` (keeps the audit row).
Re-creating the same username should work — the code detects the
deleted row and updates it in place.

If it fails with `UNIQUE constraint failed`, the DB is on migration 1.
Check: `SELECT MAX(version) FROM schema_migrations;` → must be ≥ 2.
Open a new `DB()` in Python to auto-apply pending migrations.

## 6. SSH renew does not unlock a locked account

After an account expires, `usermod -L` locks it. A later
`menu ssh renew alice --days 30` extends `chage -E` and updates the DB —
but if the account stays locked, run:

    sudo usermod -U alice

**Diagnose:** `sudo passwd -S alice` — the status column `L` = locked,
`P` = usable password.

## 7. SSH connects, then "connection reset by peer"

TCP works but the SSH handshake is reset — usually fail2ban or a
provider firewall has banned your IP.

**Diagnose (from the VPS console):**
    sudo fail2ban-client status sshd
    sudo iptables -L INPUT -n | grep <your-ip>

**Fix (from VPS console):**
    sudo fail2ban-client set sshd unbanip <your-ip>

## 8. git push fails / gh login fails / paste truncation

**git push — "Author identity unknown"**
    git config --global user.email "you@users.noreply.github.com"
    git config --global user.name "your-username"

**gh auth login — "unknown flag: --no-expiring"**
Older gh versions don't have this flag. Just drop it:
    gh auth login --hostname github.com --git-protocol https --web

**Long heredoc pastes get truncated** (stuck at `>` prompt)
Press Ctrl+C, split the block into <200-char chunks, verify with `wc -l`.

## 9. Install prompt, local verification, and NAT/router forwarding

The one-command installer prompts for `Server domain` and `Email for Let's Encrypt`. For non-interactive runs, pass `--domain your.domain --email you@example.com` or set `DEIZZEN_DOMAIN` and `DEIZZEN_EMAIL`. Local verification binds the domain to `127.0.0.1` for TLS/WebSocket checks; external reachability is informational and may fail behind NAT without hairpin NAT.

If this VPS is behind a home router/NAT, forward TCP 80 and TCP 443 from the router public IP to this host's LAN IP, and allow those ports in the provider firewall. From a phone on mobile data, check `curl -I http://your.domain` and `curl -sI https://your.domain`; the WS paths should return `101 Switching Protocols`. Installer output shows LOCAL verification separately from EXTERNAL reachability warnings.

## 10. No-domain test install and self-signed TLS

For a fresh test host without public DNS, run `sudo bash install.sh --self-signed --domain vps.local` (an email is optional). This skips DNS and Let's Encrypt and writes a one-year self-signed certificate with DNS and IP SANs. The installer runs its tunnel checks with insecure TLS enabled only for this mode. This certificate is for testing only; clients must enable `allowInsecure` / skip certificate verification. Never use that option as a substitute for a valid production certificate. Use a real domain and normal Certbot install before production use.

## 11. `menu selftest` reports FAIL

Run `sudo menu selftest --protocol all` (add `--insecure` only for the self-signed test certificate; `--json` prints structured diagnostics). The test checks `xray`, `nginx`, and `deizzen-ssh-http` status and ports 443, 80, 10001-10003, and 10085; validates each local TLS/WebSocket route; starts a temporary Xray client and fetches an external IP through its SOCKS tunnel; and checks for HTTP 101 plus the upstream SSH-2.0 banner. A public egress IP should match the VPS public IP. Failures include actionable service/port details and return exit code 1; all selected protocols plus the SSH relay must pass for exit 0.

If local tests pass but external clients cannot connect, NAT/router deployments must forward TCP 80 and TCP 443 from the router public IP to the VPS LAN IP and permit both ports in the provider firewall. Verify from a phone on mobile data with `curl -I http://your.domain` and `curl -sI https://your.domain`.
