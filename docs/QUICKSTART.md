# Deizzen Stack — Quickstart

Get your first client online in 5 minutes from a fresh Ubuntu VPS.

## Prerequisites

- Fresh Ubuntu 22.04 or 24.04 VPS with root access
- A domain you control with DNS A record pointing at the VPS IP

## Step 1 — Verify DNS

    dig +short your.domain

Must return the VPS public IP before proceeding.

## Step 2 — Run the installer

    curl -fsSL https://raw.githubusercontent.com/deizzenmacklein-del/deizzen-stack/main/install.sh | sudo bash

Takes ~3 min. 14 steps, all OK.

The installer prompts for **Server domain** and **Email for Let's Encrypt**. To run non-interactively, pass `--domain your.domain --email you@example.com` (or set `DEIZZEN_DOMAIN` and `DEIZZEN_EMAIL`). Ensure DNS points to the VPS first.

Port 80 is dedicated to `deizzen-ssh-http`; conflicting nginx `listen 80` sites are disabled before certificate issuance. Regular files are preserved with a `.disabled-by-deizzen-<timestamp>` suffix (files from `sites-enabled` are moved into `/etc/nginx/deizzen-disabled/` so nginx does not still load them); conflicting symlinks are unlinked. To restore a saved regular vhost, move it back to its original name/location in `sites-enabled` or `conf.d`, validate with `sudo nginx -t`, then restart nginx. Revisit port-80 ownership before restoring.

Local tunnel checks use loopback and do not depend on router hairpin NAT. External reachability can differ: if the VPS is behind a home router/NAT, forward TCP 80 and TCP 443 from the router's public IP to this host's LAN IP. Verify from a phone on mobile data with `curl -I http://your.domain` and `curl -sI https://your.domain`; WebSocket paths should return `101 Switching Protocols`. Also allow TCP 80/443 in the provider firewall.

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
