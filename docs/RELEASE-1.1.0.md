# Deizzen Stack — deploy and release runbook (1.1.0, build 13)

Everything is verified locally (29/29 server tests, typecheck, production
bundle). Three steps below need credentials this workspace does not have:
GitHub push, VPS SSH, and the EAS build (which runs from GitHub).

## 1. Push (needed first — the VPS update script clones from GitHub)

Server repo (`deizzen-stack`, branch `main`): copy
`lib/stack/app_features.py` and `lib/stack/test_api/test_app_pulse.py` from
this project, commit, push.

App repo (`deizzen-stack-android`, branch `preview`): copy the whole
`android-src/` tree, commit, push. The push touches `app.json`, so the
Build APK workflow starts by itself.

## 2. Deploy + test on the VPS (one safe command, with check/backup/rollback)

```bash
# a) dry run — shows exactly which files would change, changes nothing
sudo bash vps-update-stage2.sh --check

# b) apply — backs up code + database, copies, restarts, health-checks
sudo bash vps-update-stage2.sh
```

Rollback (if ever needed):

```bash
sudo bash /var/backups/deizzen-stage2/<utc-timestamp>/rollback.sh
```

The script never copies `lib/stack/ssh_http.py` and never touches nginx,
systemd units, `/etc/deizzen-stack`, ports 80/443, tunnelling,
`deizzen-hostintel`, `deizzen-ssh-http` or the neverbandits site.

Then run the tests on the server:

```bash
cd /opt/deizzen-stack && PYTHONPATH=lib python3 -m unittest \
  stack.test_api.test_app_pulse stack.test_api.test_app_features \
  stack.test_api.test_app_chat_admin stack.test_api.test_app_push
```

Expected: `Ran 29 tests ... OK`.

One manual step on the VPS (disk protection for uploads): the media folder is
created automatically at `/var/lib/deizzen-stack/media` (mode 750). Confirm it
exists after deploy; if you want automatic cleanup of very old files, that is
a follow-up — nothing deletes media yet, so keep an eye on the folder size.

## 3. APK (starts automatically after the push)

1. The push to `preview` triggers **Build APK** (arm64 `preview` profile).
2. It runs typecheck + a bundle smoke test, builds with EAS, verifies the
   signing certificate against the pinned SHA-256, and publishes a GitHub
   Release tagged `apk-r1.1.0-<run_number>`.
3. Needs `EXPO_TOKEN` repo secret to exist (it did for past releases).
4. Result: Deizzen Stack 1.1.0, versionCode 13, arm64-only APK, same package
   (`com.deizzen.stack`) and signing key — installs over 1.0.4 (build 23 is
   the release numbering; versionCode goes 12 → 13).

Download link after the workflow finishes:
`https://github.com/deizzenmacklein-del/deizzen-stack-android/releases/latest`
(still requires GitHub for now — the public no-login download page is a
remaining gap, tracked separately).

## What changed in 1.1.0

- Pulse: photo posts (server-enforced 5 MB, image types only, dangerous
  extensions blocked, storage outside the web root), delete own post, report,
  admin report queue (delete/dismiss), full-screen Pulse feed in the app.
- Ember redesign completed: last navy surfaces (chat, profile, server health,
  toasts, code boxes) moved to the coral/magenta/violet system, dark + light.
- Forms: scrolling auth card, eye toggles, Next-key chain, animated
  multicolour focus border (verified in code; device test still pending).
- Old APKs: Profile → Check for updates already shows update availability;
  1.0.4 users get the OTA or the new APK via the releases page.

## Honest status

- All items remain **Untested on real hardware** (no device/emulator here);
  the TECNO Camon 19 pass (fresh install, update over 1.0.4, keyboard,
  two-user chat, offline) still needs to happen after the APK is built.
- Chat still lacks photos/files/replies/typing/view-once/block — not in this
  release; hidden rather than half-shipped.
- No public no-login download page yet.
- Per-device trial enforcement is a server decision, still open.
