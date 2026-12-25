# Deizzen Stack — Quickstart

Get your first client online in 5 minutes from a fresh Ubuntu VPS.

## Prerequisites

- Fresh Ubuntu 22.04, 24.04, or 26.04 VPS with root access
- Production: a domain you control with DNS A record pointing at the VPS IP
- Test mode: public domain/DNS is not required; use a local name such as `vps.local`

## Step 1 — Verify DNS

    dig +short your.domain

Must return the VPS public IP before proceeding.

## Step 2 — Run the installer

    curl -fsSL https://raw.githubusercontent.com/deizzenmacklein-del/deizzen-stack/main/install.sh | sudo bash

Takes ~3 min. The installer prompts for domain and email. For non-interactive production install, pass `--domain your.domain --email you@example.com` (or set `DEIZZEN_DOMAIN` / `DEIZZEN_EMAIL`).

The installer prompts for **Server domain** and **Email for Let's Encrypt**. To run non-interactively, pass `--domain your.domain --email you@example.com` (or set `DEIZZEN_DOMAIN` and `DEIZZEN_EMAIL`). Ensure DNS points to the VPS first.

Port 80 is dedicated to `deizzen-ssh-http`; conflicting nginx `listen 80` sites are disabled before certificate issuance. Regular files are preserved with a `.disabled-by-deizzen-<timestamp>` suffix (files from `sites-enabled` are moved into `/etc/nginx/deizzen-disabled/` so nginx does not still load them); conflicting symlinks are unlinked. To restore a saved regular vhost, move it back to its original name/location in `sites-enabled` or `conf.d`, validate with `sudo nginx -t`, then restart nginx. Revisit port-80 ownership before restoring.

Local tunnel checks use loopback and do not depend on router hairpin NAT. External reachability can differ: if the VPS is behind a home router/NAT, forward TCP 80 and TCP 443 from the router's public IP to this host's LAN IP. Verify from a phone on mobile data with `curl -I http://your.domain` and `curl -sI https://your.domain`; WebSocket paths should return `101 Switching Protocols`. Also allow TCP 80/443 in the provider firewall.

## No-domain self-signed test mode

On a fresh host without a public domain, install a test-only TLS certificate:

    sudo bash install.sh --self-signed --domain vps.local

You can also pass `--email test@example.com`; it is not used for Certbot in self-signed mode. The installer skips DNS and Certbot, generates a certificate with DNS/IP SANs, and warns that this is test-only. In V2RayN/V2RayNG or other clients, enable `allowInsecure` / “allow insecure” / “skip certificate verification” for this test server. Turn that setting off and use a valid Let's Encrypt certificate in production.

## Self-test tunnels

After install, run:

    sudo menu selftest --protocol all

For a self-signed test certificate, use:

    sudo menu selftest --protocol all --insecure

Each protocol should show PASS for the local WebSocket upgrade and the real proxy egress test (the reported internet IP should equal the VPS public IP). The SSH-HTTP relay check expects HTTP 101 plus an SSH-2.0 banner. Inactive services, missing listeners, failed TLS/WS, missing credentials, or egress mismatch show FAIL and exit 1; a full pass exits 0. Use `--json` for machine-readable results.

## Step 3 — Verify + create accounts

    sudo bash /opt/deizzen-stack/tests/smoke.sh
    menu vless create alice --days 30
    menu ssh create alice --days 30

Each prints credential + share link. Copy the link.

## Step 4 — Connect

Paste the link into v2rayN / v2rayNG / Clash → set active → browse to ifconfig.me — IP must match your VPS.

## Next

    menu                 dashboard
    menu vless list      all accounts
    menu backup create   snapshot
