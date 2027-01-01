# Deizzen Stack — Laptop Extension

A Chrome/Edge browser extension for managing your Deizzen VPN accounts from a laptop, using the same account as the phone app.

## What it does

- Sign in with your Deizzen username and password
- See all your VPN accounts (SSH, Trojan, VLESS, VMess) with live status, days left, and data usage
- Open an account to copy its share link, payloads, and connection details
- Stays signed in on your laptop until you sign out

## Install on Chrome or Edge

1. Open the extensions page:
   - Chrome: type `chrome://extensions` in the address bar
   - Edge: type `edge://extensions` in the address bar
2. Turn on **Developer mode** (toggle, usually top-right).
3. Click **Load unpacked** and select the `extension` folder (the one containing `manifest.json`).
4. Pin "Deizzen Stack" to the toolbar (puzzle icon > pin) and click it to sign in.

## Notes

- The extension talks directly to `https://panel.deizzen.net/api` — no server changes needed.
- Create accounts and manage renewals in the phone app; the extension is for viewing and copying connection details.
- If sign-in says the panel cannot be reached and your Deizzen VPN is running on this laptop, turn it off and try again.
