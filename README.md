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

    curl -fsSL https://raw.githubusercontent.com/deizzenmacklein-del/deizzen-stack/main/install.sh | sudo bash -s -- --domain your.domain --email you@example.com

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
