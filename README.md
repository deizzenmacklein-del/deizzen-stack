# Deizzen Stack

One-command installer for a clean Ubuntu / Debian VPS. Sets up:

- **Nginx** on port 443 with a Let's Encrypt TLS certificate
- **Xray** serving VLESS, VMess and Trojan over WebSocket (`/vless`, `/vmess`, `/trojan-ws`)
- **Deizzen SSH-HTTP service** on port 80 for the `CONNECT host:port` payload
- **Certbot auto-renewal** with bridge pause hooks
- **`dstack` CLI** to manage users and print share links

## Install

curl -fsSL https://raw.githubusercontent.com/deizzenmacklein-del/deizzen-stack/main/install.sh \
  | sudo bash -s -- --domain your.domain --email you@example.com

## Status

Scaffold in progress.
