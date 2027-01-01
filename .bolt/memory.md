# Project memory

## Product intent & audience

- Deizzen Stack: Android app (React Native + Expo, branch `preview`) for managing VPN accounts (SSH, Trojan, VLESS, VMess) via a Python backend/bot (`deizzen-stack`, branch `main`), API at `panel.deizzen.net/api`.
- Audience: existing app users plus brand-new users downloading via a public page; Android 13 test device (TECNO Camon 19, arm64). Deadline: Sat 2 Jan 2027.
- Existing features at seed: signup/login, App ID import, OTA updates, APK releases through 1.0.4 (build 23).

## Brand personality & voice

- Premium, original digital identity competing with TikTok/Instagram polish without copying; no fake results or shipped half-features — hide unfinished features and disclose instead.

## Visual design & UX direction

- Target 9.5/10 polish. Signature identity: layered animated background in deep plum-black with coral, magenta, violet, amber, lime light accents (current app is navy/space — needs replacing).
- Design system required: unified colours, type, spacing, icons, buttons, cards, fields; no default or hand-drawn-looking controls.
- Signature elements: living status orb, animated multicolour focus border, smooth transitions, press feedback, loading skeletons.
- Navigation: Home, Accounts, Create, Community, Me; Pulse at top of Community; Admin opens from Me. Current nav (Home/Discover/Pulse/Messages/My Stack) must change.
- Forms must scroll above keyboard; Confirm-password field never hidden; eye toggles; Next key moves through fields. No dead buttons, blank screens, or placeholder/sample values; must work on small screens and large fonts.

## Decisions, constraints & rationale

- Server is at `/opt/deizzen-stack` (copied install, not git); DB at `/var/lib/deizzen-stack/deizzen.db`; config `/etc/deizzen-stack/`; nginx → 127.0.0.1:8443; service `deizzen-app-api`.
- Hard constraints: never modify `ssh_http.py`, ports 80/443, tunnelling, `deizzen-hostintel`, `deizzen-ssh-http`, or neverbandits site. Only additive DB changes, with backup + rollback provided.
- Same package name + signing key for updates; raise version/build numbers; one consolidated arm64 APK first, then OTA. Old APKs need an "Update available" button linking to download page (public, no GitHub login).
- Verified at seed (seed session): server auth solid (PBKDF2, hashed tokens), tests 10/10 pass; account CRUD, admin surface, basic chat/post/like/comment, DMs exist; update script has `--check`/backup/rollback and avoids protected components.
- Known gaps at seed: Pulse is "Coming soon"; chat lacks photos/files/replies/typing/view-once/report/block/mute/ban; no server upload pipeline; no per-device trial enforcement (only per account/Telegram ID — server decision needed); no public download page (GitHub Pages 404).
- Seed-session environment blocker: no GitHub push access and no Android device/emulator — nothing was shipped or device-tested; everything must be re-verified once push access exists.
- Trial: one 2-day trial per phone/Telegram user; no access requests. Community must protect other users' account details; file uploads need type/size limits, storage outside web root, auto-delete, disk protection.

## Open questions & assumptions

- Can the session gain GitHub push access (token with write to both repos), or must changes be handed off for manual push? (Freebuff identity reportedly could push app repo but not server repo.)
- How to enforce per-device trial (server-side device fingerprint decision needed).
- Device testing availability — all items currently Untested; screenshots/proof pending a device or emulator.