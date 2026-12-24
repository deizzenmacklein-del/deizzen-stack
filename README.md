# Deizzen Stack

![CI](https://github.com/deizzenmacklein-del/deizzen-stack/actions/workflows/ci.yml/badge.svg)


One-command installer and management console for a VPS.

Installs and manages:

- **SSH** accounts with real Linux users (`useradd` + `chage -E` expiry)
- **SSH-over-HTTP** relay — accepts HTTP Custom `CONNECT ...:GET` payload on port 80
- **VLESS / VMess / Trojan** accounts via Xray behind Nginx TLS
- **Let's Encrypt** certificates with auto-renewal hooks
- **Systemd timer** that revokes expired accounts every 15 min
- **Interactive dashboard** + submenus for every protocol
- **Backup & restore** (`.tar.gz` to `/var/lib/deizzen-stack/backups/`)
- **Share links** (paste into v2rayN / Clash / HTTP Injector)

## Install

Fresh Ubuntu 22.04 or 24.04 VPS, root access, DNS A record pointing at the VPS.

    curl -fsSL https://raw.githubusercontent.com/deizzenmacklein-del/deizzen-stack/main/install.sh | sudo bash

The installer prompts for **Server domain** and **Email for Let's Encrypt**. To run non-interactively, pass `--domain your.domain --email you@example.com` (or set `DEIZZEN_DOMAIN` and `DEIZZEN_EMAIL`). Ensure DNS points to the VPS first.

Port 80 is dedicated to `deizzen-ssh-http`; conflicting nginx `listen 80` sites are disabled before certificate issuance. Regular files are preserved with a `.disabled-by-deizzen-<timestamp>` suffix (files from `sites-enabled` are moved into `/etc/nginx/deizzen-disabled/` so nginx does not still load them); conflicting symlinks are unlinked. To restore a saved regular vhost, move it back to its original name/location in `sites-enabled` or `conf.d`, validate with `sudo nginx -t`, then restart nginx. Revisit port-80 ownership before restoring.

Local tunnel checks use loopback and do not depend on router hairpin NAT. External reachability can differ: if the VPS is behind a home router/NAT, forward TCP 80 and TCP 443 from the router's public IP to this host's LAN IP. Verify from a phone on mobile data with `curl -I http://your.domain` and `curl -sI https://your.domain`; WebSocket paths should return `101 Switching Protocols`. Also allow TCP 80/443 in the provider firewall.

## Menu

    menu

Dashboard shows live VPS data. Main menu: SSH, Trojan, VLESS, VMess, Accounts,
Server, Bandwidth, Online, Diagnostics, Backup, Settings, Exit.
Press L for More Actions (HTTP Custom, TLS, Nginx, Xray, Services, Security, Action Directory).

## CLI

    menu ssh create alice --days 30
    menu vless create bob --days 30
    menu backup create --notes "before upgrade"
    menu config set DOMAIN new.example.com
    menu expiry run

## Layout

    install.sh, lib/stack/, bin/menu, tests/smoke.sh, systemd/, docs/

Status: Phase 1-5 complete. Phase 3b (bandwidth via Xray stats API) deferred until a real Xray runtime is available.
