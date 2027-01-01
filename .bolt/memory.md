# Project memory

## Product intent & audience

- Deizzen Stack: Android app (React Native + Expo, branch `preview`) for managing VPN accounts (SSH, Trojan, VLESS, VMess) via a Python backend/bot (`deizzen-stack`, branch `main`), API at `panel.deizzen.net/api`.
- Audience: existing app users plus new users via a public download page; Android 13 test device (TECNO Camon 19, arm64). Deadline: Sat 2 Jan 2027.
- Existing: signup/login, App ID import, OTA updates, APK releases through 1.0.4 (build 23).

## Brand personality & voice

- Premium, original digital identity competing with TikTok/Instagram polish without copying; never fake results, never ship half-features — hide unfinished features and disclose instead.

## Visual design & UX direction

- Target 9.5/10 polish; "Ember" layered animated background in deep plum-black with coral, magenta, violet, amber, lime accents; Ember palette also applied to app icon, splash, and native config.
- One design system: unified colours, type, spacing, icons, buttons, cards, fields; no default or hand-drawn-looking controls.
- Signature elements: living status orb, animated multicolour focus border, smooth transitions, press feedback, loading skeletons.
- Navigation: Home, Accounts, Create, Community, Me; Pulse at top of Community (opens full-screen overlay); Admin opens from Me.
- Auth forms meet Priority 1: scrolling card, eye toggles, Next-key chain, multicolour focus border.
- Must work on small screens and large fonts; keyboard must never hide fields; no dead buttons, blank screens, "Coming soon", or sample values.

## Decisions, constraints & rationale

- Server at `/opt/deizzen-stack` (copied install, not git); DB at `/var/lib/deizzen-stack/deizzen.db`; config `/etc/deizzen-stack/`; nginx → 127.0.0.1:8443; service `deizzen-app-api`; update script `scripts/vps-update-stage2.sh`.
- Hard constraints: never modify `ssh_http.py`, ports 80/443, tunnelling, `deizzen-hostintel`, `deizzen-ssh-http`, neverbandits site. Only additive DB changes with backup + rollback.
- Same package name + signing key; raise version/build; one consolidated arm64 APK first, then OTA; old APKs get an "Update available" button to a public download page (no GitHub login).
- Server auth solid (PBKDF2, hashed tokens); account CRUD, admin surface, DMs exist; update script has `--check`/backup/rollback and avoids protected components.
- Pulse built end-to-end. Server: photo uploads (image types only, 5 MB cap, dangerous files blocked, storage outside web root), photo posts, delete-own-post, report, admin report queue, `/app/pulse` feed that never exposes one user's data to another; oversized uploads drain request body before erroring. App: full-screen PulseScreen feed with composer (photo attach), likes, comments, delete with confirm, report with reason, infinite scroll; wired into Community. 29 server tests pass (6 new); app type-checks clean; production Android bundle builds cleanly (~3 MB). Only `app_features.py` + one test file changed on the server.
- Release 1.1.0 prep done: version 1.1.0 (build 13), Ember icon/splash/native config, release runbook at `docs/RELEASE-1.1.0.md`.
- Release pipeline: GitHub Actions Build APK workflow triggers on push to `preview`, verifies the signing key against a pinned certificate, publishes the Release automatically; VPS update script clones from GitHub. A manual push gates deploy + APK build.
- Handoff plan: session cannot push; user will paste a prepared prompt into an external assistant ("Free Buff") that has file access and GitHub write access. The prompt instructs two exact pushes: (1) repo `deizzenmacklein-del/deizzen-stack` branch `main` — replace `lib/stack/app_features.py`, add `lib/stack/test_api/test_app_pulse.py` from `push-these-files/1-SERVER-REPO/`, nothing else touched, commit "Pulse media posts, reports, admin moderation + tests"; (2) repo `deizzenmacklein-del/deizzen-stack-android` branch `preview` — copy all of `push-these-files/2-ANDROID-REPO/` to repo root (`.github/` must land at root, not nested), commit "Deizzen Stack 1.1.0 (build 13): Ember redesign, Pulse feed". External tool must report final commit IDs and the Build APK action run link. Guardrails in prompt: never touch `ssh_http.py`; abort if it can't see `push-these-files`.
- Remaining gaps: chat lacks photos/files/replies/typing/view-once/report/block/mute/ban; no public download page (GitHub Pages 404); no per-device trial enforcement (server decision needed).
- Trial: one 2-day trial per phone/Telegram user; no access requests. Community must never show one user's account details to another; uploads need type/size limits, off-web-root storage, auto-delete, disk protection.
- Workspace blockers: no GitHub push access, no SSH to VPS, no Android/Java toolchain here — all items Untested on hardware until external push + user-run VPS update + GitHub Actions build complete.

## Open questions & assumptions

- Does the external assistant (Free Buff) actually have both project-file access and GitHub write access? If not, fall back to Codespaces drag-and-drop.
- Will both pushes land exactly as specified (commit IDs + Build APK run link reported back)?
- How to enforce per-device trial (server-side device fingerprint decision needed).
- Will the user run the VPS update script (`--check` first, then apply, requires `deizzen-app-api` restart) and confirm new Pulse endpoints before the APK ships?