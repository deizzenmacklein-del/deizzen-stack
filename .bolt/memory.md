# Project memory

## Product intent & audience

- Deizzen Stack: Android app (React Native + Expo, repo `deizzenmacklein-del/deizzen-stack-android`, branch `preview`) for managing VPN accounts (SSH, Trojan, VLESS, VMess) via a Python backend (`deizzenmacklein-del/deizzen-stack`, branch `main`), API at `panel.deizzen.net/api`.
- Audience: existing users plus new users via a public download page (still missing, GitHub Pages 404). Test device: TECNO Camon 19 (Android 13, arm64). Deadline: Sat 2 Jan 2027.
- Existing: signup/login, App ID import, OTA updates, releases through 1.0.4 (build 23) and 1.1.0.
- New: laptop browser extension (Chrome/Edge, Manifest V3) in `extension/` folder — sign in with same credentials, view accounts with live status/days/data usage, copy share links/payloads/connection details; persists session until sign-out. View-only by design: account creation and renewals remain app-only.

## Brand personality & voice

- Premium, original digital identity; never fake results, never ship half-features — hide unfinished features and disclose instead.

## Visual design & UX direction

- Target 9.5/10 polish; "Ember" layered animated background: deep plum-black with coral, magenta, violet, amber, lime accents; palette applied to app icon, splash, native config.
- One design system: unified colours, type, spacing, icons, buttons, cards, fields; no default or hand-drawn-looking controls.
- Signature: living status orb, animated multicolour focus border, smooth transitions, press feedback, loading skeletons.
- Navigation: Home, Accounts, Create, Community, Me; Pulse at top of Community (full-screen overlay); Admin opens from Me.
- Auth forms: scrolling card, eye toggles, Next-key chain, multicolour focus border.
- Extension reuses Ember look: near-black + coral-to-amber accent, large type, glowing sign-in button, skeletons, copy toasts.
- Must work on small screens and large fonts; keyboard never hides fields; no dead buttons, blank screens, "Coming soon", or sample values.

## Decisions, constraints & rationale

- Server at `/opt/deizzen-stack`; DB at `/var/lib/deizzen-stack/deizzen.db`; config `/etc/deizzen-stack/`; nginx → 127.0.0.1:8443; service `deizzen-app-api`. User has root SSH on the VPS (`vps-lbof`).
- Hard constraints: never modify `ssh_http.py`, ports 80/443, tunnelling, `deizzen-hostintel`, `deizzen-ssh-http`, neverbandits site. Only additive DB changes with backup + rollback.
- Same package name + signing key (verified against pinned cert in CI); raise version/build; one consolidated arm64 APK first, then OTA; old APKs get "Update available" button to a public download page (no GitHub login).
- Extension hits panel API directly using extension host permissions to bypass browser CORS — no server changes needed. Install path: load unpacked via developer mode (documented in `extension/README.md`).
- Auth solid (PBKDF2, hashed tokens); account CRUD, admin surface, DMs exist.
- Pulse complete end-to-end: photo uploads (image types only, 5 MB cap, dangerous files blocked, storage off web root at `/var/lib/deizzen-stack/media`), photo posts, delete-own-post, report, admin queue, `/app/pulse` feed that never exposes one user's data to another. Full-screen PulseScreen with composer, likes, comments, delete w/ confirm, report w/ reason, infinite scroll.
- VPS deploy COMPLETE (1 Jan 2027): stage2 applied, code `c69d568`, `ssh_http.py` untouched, services healthy; rollback at `/var/backups/deizzen-stage2/20270101-211227/rollback.sh`; all 29 tests pass. ResourceWarnings from `sysinfo.py` are harmless.
- **"No internet" login error: RESOLVED — not an app bug.** User's VPN is hosted on the same VPS as the panel; with VPN on, the request loops back to the server's own public address and dies. Login/signup confirmed working on fresh mobile data. Guidance: manage accounts with VPN off. (Same limitation likely applies to the extension.)
- Error-message improvement (real cause instead of bare "No internet") finished and ready in handoff folder for user to push.
- Optional future decision: make clients work with the Deizzen VPN on (server-side internal panel address) — near protected tunnelling, needs careful additive planning.
- Remaining gaps: chat lacks photos/files/replies/typing/view-once/report/block/mute/ban; no public download page; no per-device trial enforcement (server decision needed).
- Trial: one 2-day trial per phone/Telegram user; no access requests. Community must never show one user's account details to another; uploads need type/size limits, off-web-root storage, auto-delete, disk protection.
- Handoff model: user pastes prepared prompts into an external assistant with file/GitHub write access; pushes and CI (Build APK, signing-key verify, auto-release) succeeded previously.
- Workspace blockers remaining: no GitHub push access, no Android/Java toolchain here; no browser available to test the extension locally.

## Open questions & assumptions

- Is the device checklist done on the TECNO Camon 19 (Pulse posting, photos, keyboard, update check)? Next step once user says go.
- Extension untested in a real browser — awaiting user feedback after loading it unpacked on their laptop.
- Does the user want the optional server tweak so clients work with the Deizzen VPN on (would also affect the extension)?
- How to enforce per-device trial (server-side device fingerprint decision needed).
- Public download page hosting still unresolved (GitHub Pages currently 404); extension install currently requires manual unpacked load.