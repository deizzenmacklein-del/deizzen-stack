#!/usr/bin/env python3
"""Single coordinated usage collector (Phase 2 item 10).

One pass = Xray usage (the ONLY place Xray stats are queried with
reset) + SSH usage (socket deltas + relay ledger) + quota enforcement.
Running this every ~5 seconds keeps dashboard/online numbers fresh
without ever double-counting: Xray counters are reset exactly once
per pass here and nowhere else.
"""
import os
import sys
import time

for p in (
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."),
    "/opt/deizzen-stack/lib",
):
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)
        break

from stack.db import DB
from stack import bandwidth, ssh_usage


def collect_once(db):
    """Run one coordinated pass; return a summary dict."""
    summary = {"xray": {}, "ssh": {}, "quotas": []}
    try:
        summary["xray"] = bandwidth.collect_and_update(db)
    except Exception as e:  # never let one source kill the pass
        summary["xray"] = {"error": str(e)}
    try:
        summary["ssh"] = ssh_usage.collect_ssh_usage(db)
    except Exception as e:
        summary["ssh"] = {"error": str(e)}
    try:
        # Phase 3: quota exhaustion disconnects live sessions (SSH) /
        # disables via Xray API (no restart), device limits refuse new
        # devices, and speed limits are re-applied from the DB so they
        # survive reboot. This replaces the old lock-password-only path.
        from . import account_limits
        enforced = account_limits.enforce_all_limits(db)
        summary["quotas"] = enforced.get("quotas", [])
        summary["devices"] = enforced.get("devices", [])
        summary["speed"] = enforced.get("speed", [])
    except Exception as e:
        summary["quotas"] = [{"error": str(e)}]
    return summary


def _run_pass(db):
    summary = collect_once(db)
    for name in ("xray", "ssh"):
        part = summary.get(name) or {}
        if part.get("error"):
            print(f"{name} collect error: {part['error']}", file=sys.stderr, flush=True)
        elif part.get("updated"):
            print(f"{name}: {len(part['updated'])} account(s) updated "
                  f"(up={part.get('total_uplink')} dn={part.get('total_downlink')})", flush=True)
    return summary


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    interval = 0
    if "--loop" in argv:
        idx = argv.index("--loop")
        try:
            interval = int(argv[idx + 1])
        except (IndexError, ValueError):
            interval = 5
    db = DB()
    try:
        if interval > 0:
            while True:
                started = time.monotonic()
                try:
                    _run_pass(db)
                except Exception as e:
                    print(f"usage pass error: {e}", file=sys.stderr, flush=True)
                elapsed = time.monotonic() - started
                time.sleep(max(0.5, interval - elapsed))
        _run_pass(db)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
