# Changelog

All notable changes to Deizzen Stack. Version numbers match the phase
delivered in this repo's history.

## Phase 10 — Test suite + CI
- `tests/test_suite.py` — 8 self-contained tests (migrations, config, share
  links, CRUD, multi-protocol usernames, backup roundtrip, audit, customer view)
- `.github/workflows/ci.yml` — runs `py_compile`, `bash -n`, test suite on push
- Fix: backup filename collision (microsecond timestamps + guard)

## Phase 9 — Customer view
- `menu users` — list / info / stats / renew-all / delete-all grouped by username
- Upgraded `05 ACCOUNT ENGAGEMENT SUMMARY` in the interactive menu

## Phase 8 — Audit log
- `menu audit` — list with filters (actor/action/target/status/since), show,
  stats, export (CSV/JSON), clear (older-than / all --yes)
- Fixed migration dedupe: duplicate migration-3 decorator broke `sorted(MIGRATIONS)`

## Phase 7 — Documentation
- `docs/QUICKSTART.md` — VPS to first client in 5 min
- `docs/ARCHITECTURE.md` — ports, services, files, DB schema, data flow
- `docs/TROUBLESHOOTING.md` — 8 failure modes with diagnosis + fix

## Phase 6 — README rewrite
- Full feature overview, install one-liner, menu + CLI examples, layout

## Phase 5 — Settings editor
- `menu config` — show / get / set / edit with per-key validation
- `11 SETTINGS` interactive submenu

## Phase 4 — Backup & restore
- `menu backup` — create / list / inspect / restore / delete
- Full-manager submenu under `10 BACKUP & RESTORE`
- Auto safety backup before restore

## Phase 3b — Bandwidth + quota
- `xray_stats.py` — reads Xray stats API per-user counters
- `bandwidth.py` — collect, quota enforce, set-quota, reset
- `menu bandwidth` + `07 BANDWIDTH` interactive submenu
- Timer `deizzen-stack-bandwidth.timer` (15 min)
- Fix: `renew_ssh_account` now unlocks with `usermod -U`

## Phase 3a — Expiry worker
- `expiry_worker.py` — revokes expired SSH + Xray accounts
- `deizzen-stack-expiry.timer` (15 min cadence)
- `menu expiry run | status`

## Phase 1 — Foundation
- `install.sh` one-command deploy (nginx, xray, certbot, ssh-http relay, ufw)
- `lib/stack/ui.py` — heavy-border dashboard, 12 + 7 menu items
- `lib/stack/sysinfo.py` — real `/proc`, `df`, `systemctl` collectors
- `lib/stack/ssh_http.py` — SSH-over-HTTP bridge (port 80)
- `lib/stack/installer.py` — 14-step orchestrator with --force-if-manual
- Branded `deizzen-ssh-http` service, credentials reuse on re-install
