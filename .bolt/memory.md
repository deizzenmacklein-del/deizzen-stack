# Project memory

## Product intent & audience

- Deizzen Stack: Android app (React Native + Expo, repo `deizzenmacklein-del/deizzen-stack-android`, branch `preview`) for managing VPN accounts (SSH, Trojan, VLESS, VMess) via a Python backend (`deizzenmacklein-del/deizzen-stack`, branch `main`), API at `panel.deizzen.net/api`.
- Audience: existing users plus new users via a public download page (still missing, GitHub Pages 404). Test device: TECNO Camon 19 (Android 13, arm64). Deadline: Sat 2 Jan 2027.
- Existing: signup/login, App ID import, OTA updates, releases through 1.0.4 (build 23) and 1.1.0.
- New: a browser extension (Chrome/Edge, load-unpacked) that signs in with the usual account, lists VPN accounts with status/data usage, and copies connection details one-click. Hits `/app/login`, `/me`, `/app/accounts`, `/app/accounts/{id}` endpoints; token stored in `chrome.storage.local`.

## Brand personality & voice

- Premium, original digital identity; never fake results, never ship half-features — hide unfinished features and disclose instead.

## Visual design & UX direction

- Target 9.5/10 polish; "Ember" layered animated background: deep plum-black with coral, magenta, violet, amber, lime accents; palette applied to app icon, splash, native config.
- One design system: unified colours, type, spacing, icons, buttons, cards, fields; no default or hand-drawn-looking controls.
- Signature: living status orb, animated multicolour focus border, smooth transitions, press feedback, loading skeletons.
- Navigation: Home, Accounts, Create, Community, Me; Pulse at top of Community (full-screen overlay); Admin opens from Me.
- Auth forms: scrolling card, eye toggles, Next-key chain, multicolour focus border.
- Extension mirrors the Ember aesthetic (coral-tinted panels, pill badges, toast confirmations, copy buttons with "Copied" feedback); must work in a narrow popup.
- Must work on small screens and large fonts; keyboard never hides fields; no dead buttons, blank screens, "Coming soon", or sample values.

## Decisions, constraints & rationale

- Server at `/opt/deizzen-stack`; DB at `/var/lib/deizzen-stack/deizzen.db`; config `/etc/deizzen-stack/`; nginx → 127.0.0.1:8443; service `deizzen-app-api`. User has root SSH on the VPS (`vps-lbof`).
- Hard constraints: never modify `ssh_http.py`, ports 80/443, tunnelling, `deizzen-hostintel`, `deizzen-ssh-http`, neverbandits site. Only additive DB changes with backup + rollback.
- Same package name + signing key (verified against pinned cert in CI); raise version/build; one consolidated arm64 APK first, then OTA; old APKs get "Update available" button to a public download page (no GitHub login).
- Auth solid (PBKDF2, hashed tokens); account CRUD, admin surface, DMs exist.
- Pulse complete end-to-end: photo uploads (type/size limits, 5 MB cap, dangerous files blocked, storage off web root at `/var/lib/deizzen-stack/media`), photo posts, delete-own-post, report, admin queue, `/app/pulse` feed never exposing one user's data to another.
- VPS deploy COMPLETE (1 Jan 2027): stage2 applied, code `c69d568`, `ssh_http.py` untouched, services healthy; rollback at `/var/backups/deizzen-stage2/20270101-211227/rollback.sh`; all 29 tests pass.
- "No internet" login error RESOLVED — not an app bug (user's VPN loops the request back). Guidance: manage accounts with VPN off; improved error message ready in handoff folder.
- Optional future: server tweak so the app works with the Deizzen VPN on — needs careful additive planning. Default posture: VPN-off management.
- Remaining gaps: chat lacks photos/files/replies/typing/view-once/report/block/mute/ban; no public download page; no per-device trial enforcement (server decision needed).
- Trial: one 2-day trial per phone/Telegram user; no access requests. Community must never show one user's account details to another.
- Handoff model: user pastes prepared prompts into an external assistant with file/GitHub write access; pushes and CI succeeded previously. Workspace blockers remain: no GitHub push access, no Android/Java toolchain here.
- Extension delivery FAILURES (recurring friction): the exported `public` folder contained only images — the promised `deizzen-stack-extension.zip` was not there. The user is frustrated at token waste. Fallback used: all extension files delivered inline as copy-paste instructions (manifest.json, popup.html/css/js, background.js; icon optional/removable). Lesson: workspace export reliability is poor — always prefer inline single-file deliverables or verify public-folder contents before promising them; never claim a file exists without confirmation.
- Extension detail view handles share link, payloads, links, credential rows with per-row copy; friendly error mapping (VPN-on guidance, trial ended, blocked, rate limited, timeout).

## Open questions & assumptions

- Is the device checklist done on the TECNO Camon 19 (Pulse posting, photos, keyboard, update check)?
- Does the user want the optional server tweak so the app works with the Deizzen VPN on?
- How to enforce per-device trial (server-side device fingerprint decision needed).
- Public download page hosting still unresolved (GitHub Pages 404).
- Did the user successfully load the extension from the inline file instructions? Icon file still unresolved (optional or manifest `"icons": {}`).
- How to re-deliver a reliable extension zip given the export failures — possibly a direct download link or pasted-in-assistant creation.