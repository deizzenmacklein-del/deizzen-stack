# Deizzen Stack — Architecture

## Listening ports

| Port | Owner          | Purpose                                  |
|------|----------------|------------------------------------------|
| 22   | sshd           | Linux SSH (system-managed)               |
| 80   | deizzen-ssh-http | HTTP Custom `CONNECT ...:GET` payload  |
| 443  | nginx          | TLS — VLESS / VMess / Trojan WS paths    |
| 10001 | xray (loopback) | VLESS WS inbound                        |
| 10002 | xray (loopback) | VMess WS inbound                        |
| 10003 | xray (loopback) | Trojan WS inbound                       |
| 10085 | xray (loopback) | Stats API + handler API                 |

## Systemd services

- `xray` — protocol engine (VLESS / VMess / Trojan)
- `deizzen-ssh-http` — SSH-over-HTTP bridge on port 80
- `deizzen-stack-expiry.timer` — revoke expired accounts, every 15 min
- `deizzen-stack-bandwidth.timer` — pull Xray usage stats, every 15 min
- `nginx` — TLS reverse proxy for the WS paths
- `certbot.timer` — Let's Encrypt renewal (pre/post hooks pause the bridge)

## File layout

    /opt/deizzen-stack/          code (lib/stack/, bin/menu, systemd/, docs/)
    /etc/deizzen-stack/          stack.conf + credentials/
    /var/lib/deizzen-stack/      deizzen.db + backups/
    /var/log/deizzen-stack/      worker logs
    /usr/local/bin/menu          launcher symlink
    /etc/nginx/sites-available/deizzen-stack.conf
    /usr/local/etc/xray/config.json

## Database (SQLite at /var/lib/deizzen-stack/deizzen.db)

- `accounts` — id, username, protocol, status, created_at, expires_at, quota_bytes, used_bytes, notes
  - UNIQUE(username, protocol) after migration 2
- `ssh_account_map` — account_id → Linux uid, shell
- `protocol_credentials` — account_id → protocol credential (UUID / password)
- `operations` — audit trail: ts, actor, action, target, status, detail
- `usage_samples` — per-account traffic samples (migration 3)
- `schema_migrations` — applied migration versions

Migrations run automatically on first DB() connect — idempotent.

## Data flows

**Client → VLESS**
Client → Nginx :443 (TLS, path /vless) → 127.0.0.1:10001 (xray) → freedom outbound

**Client → SSH via HTTP Custom payload**
Client → :80 (deizzen-ssh-http) → 127.0.0.1:22 (sshd) → Linux login

**Account create (menu vless create NAME)**
DB insert → xray config JSON updated → `xray -test` validates → xray restarted → audit logged → share link printed

**Expiry worker (every 15 min)**
DB scan for `status='active' AND expires_at <= now` → SSH: `usermod -L` → Xray: remove client from config → DB status='expired' → audit
