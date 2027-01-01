# Project memory

## Product intent & audience

- Deizzen Stack: Android app (React Native + Expo, repo `deizzenmacklein-del/deizzen-stack-android`, branch `preview`) for managing VPN accounts (SSH, Trojan, VLESS, VMess) via a Python backend (`deizzenmacklein-del/deizzen-stack`, branch `main`), API at `panel.deizzen.net/api`.
- Audience: existing users plus new users via a public download page (still missing, GitHub Pages 404). Test device: TECNO Camon 19 (Android 13, arm64). Deadline: Sat 2 Jan 2027.
- Existing: signup/login, App ID import, OTA updates, releases through 1.0.4 (build 23) and 1.1.0.

## Brand personality & voice

- Premium digital identity competing with major global apps; never fake results, never ship half-features — hide unfinished features and disclose instead.
- User pushes hard on polish and rejects anything that reads as cheap or amateur; expects world-class quality, not just "working".

## Visual design & UX direction

- **Direction shift (latest):** user rejected the earlier multicolour-scatter look ("colors were looking bad"). New philosophy: near-black canvas, ONE warm ember accent, one hero element per screen, huge type, ruthless spacing; depth/glow used sparingly instead of colour splashed everywhere. Target 9.5/10 polish.
- New mockups in `public/` prefixed `mockup2-`: signin (single cinematic ember glow, "Welcome back." headline, molten-lights gradient button), home (avatar gradient ring, dominant hero card with glowing orb and giant "100", two action tiles, raised coral orb in bottom bar), accounts (tall dark-glass cards, single left-edge glow bar per protocol, big names, thin gradient usage bars), community (oversized headline, Pulse pill, clean post cards, gradient avatar rings).
- One design system: unified colours, type, spacing, icons, buttons, cards, fields; no default or hand-drawn-looking controls.
- Signature elements retained: living status orb, smooth transitions, press feedback, loading skeletons, multicolour focus border on auth forms (Next-key chain, scrolling card, eye toggles).
- Navigation: Home, Accounts, Create, Community, Me; Pulse at top of Community (full-screen overlay); Admin opens from Me.
- Must work on small screens and large fonts; keyboard never hides fields; no dead buttons, blank screens, "Coming soon", or sample values.

## Decisions, constraints & rationale

- Server at `/opt/deizzen-stack`; DB at `/var/lib/deizzen-stack/deizzen.db`; config `/etc/deizzen-stack/`; nginx → 127.0.0.1:8443; service `deizzen-app-api`. User has root SSH on the VPS (`vps-lbof`).
- Hard constraints: never modify `ssh_http.py`, ports 80/443, tunnelling, `deizzen-hostintel`, `deizzen-ssh-http`, neverbandits site. Only additive DB changes with backup + rollback.
- Same package name + signing key (verified against pinned cert in CI); raise version/build; one consolidated arm64 APK first, then OTA; old APKs get "Update available" button to a public download page (no GitHub login).
- Auth solid (PBKDF2, hashed tokens); account CRUD, admin surface, DMs exist.
- Pulse complete end-to-end: photo uploads (image types only, 5 MB cap, dangerous files blocked, storage off web root at `/var/lib/deizzen-stack/media`), photo posts, delete-own-post, report, admin queue, `/app/pulse` feed that never exposes one user's data to another. Full-screen PulseScreen with composer, likes, comments, delete w/ confirm, report w/ reason, infinite scroll.
- VPS deploy COMPLETE (1 Jan 2027): stage2 applied, code `c69d568`, `ssh_http.py` untouched, services healthy; rollback at `/var/backups/deizzen-stage2/20270101-211227/rollback.sh`; all 29 tests pass. ResourceWarnings from `sysinfo.py` are harmless.
- "No internet" login error: RESOLVED — user's VPN hosted on same VPS loops back to its own public address. Login works on mobile data; guidance is VPN-off management. Improved error messages (real cause shown) are finished and in the handoff folder awaiting user push.
- Optional future: server tweak so app works with Deizzen VPN on (internal panel address) — near protected tunnelling, needs additive planning. Default posture: VPN-off management.
- Remaining gaps: chat lacks photos/files/replies/typing/view-once/report/block/mute/ban; no public download page; no per-device trial enforcement (server decision needed).
- Trial: one 2-day trial per phone/Telegram user; no access requests. Community must never show one user's account details to another; uploads need type/size limits, off-web-root storage, auto-delete, disk protection.
- Handoff model: user pastes prepared prompts into an external assistant with file/GitHub write access; pushes and CI (Build APK, signing-key verify, auto-release) succeeded previously.
- Workspace blockers remaining: no GitHub push access, no Android/Java toolchain here — device checklist pending user-side testing.
- Redesign workflow (in progress): mockup2- set delivered; awaiting user's go/no-go before rebuilding real screens (sign-in → home → accounts → community) as normal updates.

## Open questions & assumptions

- Does the user approve the mockup2- restrained single-accent direction, and is any screen still off?
- Is the device checklist done on the TECNO Camon 19 (Pulse posting, photos, keyboard, update check)?
- Does the user want the optional server tweak so the app works with the Deizzen VPN on?
- How to enforce per-device trial (server-side device fingerprint decision needed).
- Public download page hosting still unresolved (GitHub Pages currently 404).