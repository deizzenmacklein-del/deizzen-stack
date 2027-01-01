# Project memory

## Product intent & audience

- Deizzen Stack: Android app (React Native + Expo, branch `preview`) for managing VPN accounts (SSH, Trojan, VLESS, VMess) via a Python backend/bot (`deizzen-stack`, branch `main`), API at `panel.deizzen.net/api`.
- Audience: existing app users plus brand-new users via a public download page; Android 13 test device (TECNO Camon 19, arm64). Deadline: Sat 2 Jan 2027.
- Existing: signup/login, App ID import, OTA updates, APK releases through 1.0.4 (build 23).

## Brand personality & voice

- Premium, original digital identity competing with TikTok/Instagram polish without copying; never fake results, never ship half-features — hide unfinished features and disclose instead.

## Visual design & UX direction

- Target 9.5/10 polish; "Ember" layered animated background in deep plum-black with coral, magenta, violet, amber, lime accents (navy/space look replaced); Ember palette also applied to app icon, splash, and native config.
- One design system: unified colours, type, spacing, icons, buttons, cards, fields; no default or hand-drawn-looking controls.
- Signature elements: living status orb, animated multicolour focus border, smooth transitions, press feedback, loading skeletons.
- Navigation: Home, Accounts, Create, Community, Me; Pulse at top of Community (opens full-screen overlay); Admin opens from Me. Old nav (Home/Discover/Pulse/Messages/My Stack) must change.
- Auth forms already meet Priority 1: scrolling card, eye toggles, Next-key chain, multicolour focus border.
- Must work on small screens and large fonts; keyboard must never hide fields (Confirm-password always visible); no dead buttons, blank screens, "Coming soon", or sample values.

## Decisions, constraints & rationale

- Server at `/opt/deizzen-stack` (copied install, not git); DB at `/var/lib/deizzen-stack/deizzen.db`; config `/etc/deizzen-stack/`; nginx → 127.0.0.1:8443; service `deizzen-app-api`; update script `scripts/vps-update-stage2.sh`.
- Hard constraints: never modify `ssh_http.py`, ports 80/443, tunnelling, `deizzen-hostintel`, `deizzen-ssh-http`, neverbandits site. Only additive DB changes with backup + rollback.
- Same package name + signing key; raise version/build; one consolidated arm64 APK first, then OTA; old APKs get an "Update available" button to a public download page (no GitHub login).
- Server auth solid (PBKDF2, hashed tokens); account CRUD, admin surface, DMs exist; update script has `--check`/backup/rollback and avoids protected components.
- Pulse built end-to-end. Server: photo uploads (image types only, 5 MB cap, dangerous files blocked, storage outside web root), photo posts, delete-own-post, report, admin report queue (delete/dismiss), `/app/pulse` feed endpoint that never exposes one user's data to another; oversized uploads drain the request body before erroring. App: full-screen PulseScreen feed with composer (photo attach), likes, comments, delete with confirm, report with reason, infinite scroll; wired into Community. 29 server tests pass (6 new); app type-checks clean; production Android bundle builds cleanly (~3 MB). Only `app_features.py` + one test file changed on the server — protected files untouched.
- Release 1.1.0 prep (this session): version raised to 1.1.0 (build number 13), Ember colors applied to icon/splash/native config, all local verification passed, release runbook written to `docs/RELEASE-1.1.0.md`.
- Release pipeline: GitHub Actions Build APK workflow triggers on push to `preview`, verifies the signing key against a pinned certificate, and publishes the Release automatically; VPS update script clones from GitHub. Therefore a manual push gates deploy + APK build.
- Remaining gaps: chat still lacks photos/files/replies/typing/view-once/report/block/mute/ban; no public download page (GitHub Pages 404); no per-device trial enforcement (server decision needed).
- Trial: one 2-day trial per phone/Telegram user; no access requests. Community must never show one user's account details to another; uploads need type/size limits, off-web-root storage, auto-delete, disk protection (upload pipeline largely done via Pulse media work).
- Workspace blockers: no GitHub push access, no SSH to the VPS, no Android/Java toolchain in this workspace — deploy and APK build must run via user's push + VPS runbook + GitHub Actions; all items Untested on hardware until then.

## Open questions & assumptions

- Can the session gain GitHub push access (token with write to both repos), or must changes be handed off for manual push?
- How to enforce per-device trial (server-side device fingerprint decision needed).
- Will the user actually run the VPS update script (check mode, then apply, requires `deizzen-app-api` restart) and confirm the new Pulse endpoints work there before the APK ships?
- Will the Build APK workflow succeed end-to-end (signing key verification against pinned cert) once `preview` is pushed?