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

**Fix:** remove the conflicting `listen 80` server block, or stop the
other process. The installer's certbot runs `--standalone` and needs
port 80 to itself for ~10 seconds.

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
