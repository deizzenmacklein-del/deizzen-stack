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
- `deizzen-stack-usage.service` — single usage collector (Xray + SSH + quotas), every 5 seconds; the old bandwidth and SSH-usage minute timers are retired and stay off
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

## Install networking and nginx ownership

The installer prompts for the domain and Let's Encrypt email (or accepts `--domain` / `--email`, and `DEIZZEN_DOMAIN` / `DEIZZEN_EMAIL`). During certificate issuance nginx is stopped and TCP 80 is freed. Existing nginx configs with `listen 80` in `sites-enabled` or `conf.d` are disabled; regular files receive a `.disabled-by-deizzen-<timestamp>` suffix; `sites-enabled` files are moved to `/etc/nginx/deizzen-disabled/` because nginx commonly includes every filename there. Conflicting symlinks are unlinked. Port 80 then belongs to `deizzen-ssh-http`. Restore a saved regular file by moving it back to its original filename and location, reviewing its port binding, and running `nginx -t` before restarting nginx.

After certificate issuance nginx is enabled and restarted (not merely reloaded), and its active state and TCP 443 listener are checked. Deployment verification uses loopback HTTP/WebSocket handshakes, avoiding false failures on routers without hairpin NAT; public reachability is reported separately. For a host behind NAT, forward TCP 80 and 443 to the host LAN address and permit both at the provider firewall.

## Self-test and test-certificate mode

`menu selftest --protocol all` validates local WS 101 handshakes, runs temporary Xray SOCKS clients to prove protocol egress reaches the internet, compares returned egress IPv4 to the VPS public IP, and tests the SSH-HTTP CONNECT relay and SSH banner. A missing prerequisite or failed selected protocol returns nonzero; `--json` emits structured results.

`install.sh --self-signed --domain vps.local` is for isolated testing only: DNS and Certbot are skipped, and a local certificate is created with DNS/IP SANs. Self-signed client configurations require `allowInsecure` / skip certificate verification. Production should use a real domain and Certbot certificate.
