# Project memory

## Product intent & audience

- Deizzen Stack: Android app (React Native + Expo, repo `deizzenmacklein-del/deizzen-stack-android`, branch `preview`) for managing VPN accounts (SSH, Trojan, VLESS, VMess) via a Python backend (`deizzenmacklein-del/deizzen-stack`, branch `main`), API at `panel.deizzen.net/api`.
- Audience: existing users plus new users via a public download page (still missing, GitHub Pages 404). Test device: TECNO Camon 19 (Android 13, arm64). Deadline: Sat 2 Jan 2027.
- Existing: signup/login, App ID import, OTA updates, releases through 1.0.4 (build 23).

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

- Server at `/opt/deizzen-stack` (copied install, not git); DB at `/var/lib/deizzen-stack/deizzen.db`; config `/etc/deizzen-stack/`; nginx → 127.0.0.1:8443; service `deizzen-app-api`; update script `scripts/vps-update-stage2.sh`.
- Hard constraints: never modify `ssh_http.py`, ports 80/443, tunnelling, `deizzen-hostintel`, `deizzen-ssh-http`, neverbandits site. Only additive DB changes with backup + rollback.
- Same package name + signing key (verified against pinned cert in CI); raise version/build; one consolidated arm64 APK first, then OTA; old APKs get "Update available" button to a public download page (no GitHub login).
- Auth solid (PBKDF2, hashed tokens); account CRUD, admin surface, DMs exist; update script has `--check`/backup/rollback and avoids protected components.
- Pulse built end-to-end: server photo uploads (image types only, 5 MB cap, dangerous files blocked, storage off web root at `/var/lib/deizzen-stack/media`), photo posts, delete-own-post, report, admin queue, `/app/pulse` feed that never exposes one user's data to another; oversized uploads drain request body before erroring. App: full-screen PulseScreen with composer, likes, comments, delete w/ confirm, report w/ reason, infinite scroll. 29 server tests pass; app type-checks clean; production bundle ~3 MB. Only `app_features.py` + one test file changed on the server.
- Release 1.1.0 (build 13): version bumped, Ember icon/splash/native config, runbook at `docs/RELEASE-1.1.0.md`.
- Handoff executed: user pasted a prepared prompt into an external assistant ("Free Buff") with file access and GitHub write access; both pushes done per spec; GitHub Actions Build APK (triggers on push to `preview`) ran green — APK built, signing key verified, Release published automatically. **Status: push + build complete; awaiting device testing and VPS server deploy.**
- Next steps agreed: (1) install APK from GitHub Releases over 1.0.4 on test device and run checklist (sign-in, nav, Pulse post/photo/like/comment/delete, keyboard behaviour, update check, Ember colours); (2) run `vps-update-stage2.sh --check` then apply on VPS, run the 29-test suite, confirm `/var/lib/deizzen-stack/media` exists.
- Remaining gaps: chat lacks photos/files/replies/typing/view-once/report/block/mute/ban; no public download page; no per-device trial enforcement (server decision needed).
- Trial: one 2-day trial per phone/Telegram user; no access requests. Community must never show one user's account details to another; uploads need type/size limits, off-web-root storage, auto-delete, disk protection.
- Workspace blockers: no GitHub push access, no SSH to VPS, no Android/Java toolchain here — hardware items remain Untested until user-side testing and deploy complete.

## Open questions & assumptions

- Did the release APK install and pass the device checklist on the TECNO Camon 19?
- Will the user run the VPS update script (`--check` first, then apply, `deizzen-app-api` restart) and confirm the 29 tests pass plus `/var/lib/deizzen-stack/media` exists before the APK is promoted to other users?
- How to enforce per-device trial (server-side device fingerprint decision needed).
- Public download page hosting still unresolved (GitHub Pages currently 404).