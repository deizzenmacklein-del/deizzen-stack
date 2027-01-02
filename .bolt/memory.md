# Project memory

## Product intent & audience

- Deizzen Stack: Android app (React Native + Expo, repo `deizzenmacklein-del/deizzen-stack-android`, branch `preview`) managing VPN accounts (SSH, Trojan, VLESS, VMess) via Python backend (`deizzenmacklein-del/deizzen-stack`, branch `main`), API at `panel.deizzen.net/api`.
- Audience: existing users plus new users via a public download page (still missing, GitHub Pages 404). Test device: TECNO Camon 19 (Android 13, arm64). Deadline: Sat 2 Jan 2027.
- Existing: signup/login, App ID import, OTA updates, releases through 1.0.4, 1.1.0, and v1.1.1 (Ember redesign, delivered as `public/deizzen-stack-1.1.1-update.zip`, 71 files incl. folder `2-ANDROID-REPO` = full app source + README).
- Browser extension (Chrome/Edge, load-unpacked): sign-in, account list with status/usage, one-click copy; token in `chrome.storage.local`; Ember styling in narrow popup.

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

- Server at `/opt/deizzen-stack`; DB at `/var/lib/deizzen-stack/deizzen.db`; config `/etc/deizzen-stack/`; nginx → 127.0.0.1:8443; service `deizzen-app-api`. User has root SSH on the VPS (`vps-lbof`).
- Hard constraints: never modify `ssh_http.py`, ports 80/443, tunnelling, `deizzen-hostintel`, `deizzen-ssh-http`, neverbandits site. Only additive DB changes with backup + rollback.
- Same package name + signing key (verified against pinned cert in CI); raise version/build; one consolidated arm64 APK first, then OTA.
- Auth solid (PBKDF2, hashed tokens); account CRUD, admin surface, DMs exist.
- Pulse complete end-to-end: photo uploads (5 MB cap, dangerous files blocked, storage at `/var/lib/deizzen-stack/media`), delete-own-post, report, admin queue; feed never exposes one user's data to another.
- VPS deploy complete (1 Jan 2027), code `c69d568`, services healthy, 29 tests pass; rollback script at `/var/backups/deizzen-stage2/20270101-211227/rollback.sh`.
- "No internet" login error resolved — user's VPN loops requests; guidance: manage accounts with VPN off; improved error message ready.
- Trial: one 2-day trial per phone/Telegram user; no access requests; per-device trial enforcement needs a server-side decision.
- Handoff model: user pastes prepared prompts into an external assistant with file/GitHub write access. Workspace blockers: no GitHub push access, no Android/Java toolchain here.
- Delivery lesson: workspace export reliability is poor — prefer inline single-file deliverables or verify `public` folder contents; never claim a file exists without confirmation. v1.1.1 applied via paste-in "Free Buff" prompt (copy all files, preserve structure, `.github` at top level, commit "Ember redesign v1.1.1…"), OTA picks up on second app open; fallback: pasted file batches.
- **v1.1.1 review feedback (user, after review):** user says the app shows "little change" vs before and that earlier mockup images didn't match what shipped; regretful about paying for Pro. Root cause unknown — could be OTA/update not landing (phone still on 1.1.0) or design genuinely falling short.
- **New process decision (user demand, accepted):** always show the expected result first — mockup of every screen (Home, Accounts, Create, Community, Me, sign-in) for user approval before any code is written. "Change everything" was the expectation; no more building on assumptions.

## Open questions & assumptions

- Which version does the phone show (1.1.0 vs 1.1.1)? This decides whether the problem is delivery or design quality.
- If delivery: what did the external assistant report when given the v1.1.1 prompt/zip? Did the push and OTA land?
- If design: mockups must be approved screen-by-screen before any rebuild.
- Device checklist status on the TECNO Camon 19 (Pulse posting, photos, keyboard, update check)?
- Does the user want the optional server tweak so the app works with the Deizzen VPN on?
- How to enforce per-device trial (server-side device fingerprint decision needed).
- Public download page hosting still unresolved (GitHub Pages 404).
- Extension delivery: did the user load it from the inline file instructions? Icon file still unresolved (optional or manifest `"icons": {}`).