# Deizzen Stack — Quickstart

Get your first client online in 5 minutes from a fresh Ubuntu VPS.

## Prerequisites

- Fresh Ubuntu 22.04 or 24.04 VPS with root access
- A domain you control with DNS A record pointing at the VPS IP

## Step 1 — Verify DNS

    dig +short your.domain

Must return the VPS public IP before proceeding.

## Step 2 — Run the installer

    curl -fsSL https://raw.githubusercontent.com/deizzenmacklein-del/deizzen-stack/main/install.sh | sudo bash -s -- --domain your.domain --email you@example.com

Takes ~3 min. 14 steps, all OK.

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
