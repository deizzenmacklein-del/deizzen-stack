# Project memory

## Product intent & audience

- Deizzen Stack: Android app (React Native + Expo, repo `deizzenmacklein-del/deizzen-stack-android`, branch `preview`) for managing VPN accounts (SSH, Trojan, VLESS, VMess) via a Python backend (`deizzenmacklein-del/deizzen-stack`, branch `main`), API at `panel.deizzen.net/api`.
- Audience: existing users plus new users via a public download page (still missing, GitHub Pages 404). Test device: TECNO Camon 19 (Android 13, arm64). Deadline: Sat 2 Jan 2027.
- Existing: signup/login, App ID import, OTA updates, releases through 1.0.4 (build 23) and 1.1.0 (build 13).

## Brand personality & voice

- Premium, original digital identity; never fake results, never ship half-features — hide unfinished features and disclose instead.

## Visual design & UX direction

- Target 9.5/10 polish; "Ember" layered animated background: deep plum-black with coral, magenta, violet, amber, lime accents; palette applied to app icon, splash, native config.
- One design system: unified colours, type, spacing, icons, buttons, cards, fields; no default or hand-drawn-looking controls.
- Signature: living status orb, animated multicolour focus border, smooth transitions, press feedback, loading skeletons.
- Navigation: Home, Accounts, Create, Community, Me; Pulse at top of Community (full-screen overlay); Admin opens from Me.
- Auth forms: scrolling card, eye toggles, Next-key chain, multicolour focus border.
- Must work on small screens and large fonts; keyboard never hides fields; no dead buttons, blank screens, "Coming soon", or sample values.

## Decisions, constraints & rationale

- Server at `/opt/deizzen-stack`; DB at `/var/lib/deizzen-stack/deizzen.db`; config `/etc/deizzen-stack/`; nginx → 127.0.0.1:8443; service `deizzen-app-api`. User has root SSH on the VPS (`vps-lbof`), so that workspace blocker is resolved.
- Hard constraints: never modify `ssh_http.py`, ports 80/443, tunnelling, `deizzen-hostintel`, `deizzen-ssh-http`, neverbandits site. Only additive DB changes with backup + rollback.
- Same package name + signing key (verified against pinned cert in CI); raise version/build; one consolidated arm64 APK first, then OTA; old APKs get "Update available" button to a public download page (no GitHub login).
- Auth solid (PBKDF2, hashed tokens); account CRUD, admin surface, DMs exist; update script has `--check`/backup/rollback and avoids protected components.
- Pulse built end-to-end: server photo uploads (image types only, 5 MB cap, dangerous files blocked, storage off web root at `/var/lib/deizzen-stack/media`), photo posts, delete-own-post, report, admin queue, `/app/pulse` feed that never exposes one user's data to another; oversized uploads drain request body before erroring. App: full-screen PulseScreen with composer, likes, comments, delete w/ confirm, report w/ reason, infinite scroll. App type-checks clean; production bundle ~3 MB. Only `app_features.py` + one test file changed on the server.
- Handoff executed: user pasted a prepared prompt into an external assistant ("Free Buff") with file access and GitHub write access; both pushes done; GitHub Actions Build APK ran green — APK built, signing key verified, Release published automatically.
- VPS deploy status (first attempt failed): `vps-update-stage2.sh` not found on server (must be fetched, e.g. curl from raw.githubusercontent to `/tmp`); test run showed old code still deployed (`test_app_pulse` import error, 24 tests ran, 1 error); `deizzen-app-api` running since 30 Dec — restart required for new code. ResourceWarnings from `sysinfo.py` during tests are harmless. Corrected runbook given: fetch script → `--check` (verify `ssh_http.py` untouched) → apply → rerun tests expecting `Ran 29 tests ... OK` → confirm `/var/lib/deizzen-stack/media` exists.
- Phone symptom under investigation: "No internet" on login; expected to resolve after deploy/restart; fallback checks are `/api/health` in Chrome, VPN off, automatic date/time.
- Remaining gaps: chat lacks photos/files/replies/typing/view-once/report/block/mute/ban; no public download page; no per-device trial enforcement (server decision needed).
- Trial: one 2-day trial per phone/Telegram user; no access requests. Community must never show one user's account details to another; uploads need type/size limits, off-web-root storage, auto-delete, disk protection.
- Workspace blockers remaining: no GitHub push access, no Android/Java toolchain here — device checklist still Untested until user-side testing completes.

## Open questions & assumptions

- Did the release APK install and pass the device checklist on the TECNO Camon 19?
- Will the corrected VPS update flow succeed (fetch script, `--check`, apply, `deizzen-app-api` restart) and confirm 29 tests pass plus `/var/lib/deizzen-stack/media` exists before the APK is promoted to other users?
- Will the "No internet" login error clear after the deploy/restart, or is a device-side issue (VPN, clock) also involved?
- How to enforce per-device trial (server-side device fingerprint decision needed).
- Public download page hosting still unresolved (GitHub Pages currently 404).