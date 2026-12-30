#!/usr/bin/env python3
"""Systemd entrypoint: bandwidth collection + quota enforcement."""
import os
import sys

for p in (
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."),
    "/opt/deizzen-stack/lib",
):
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)
        break

from stack.db import DB
from stack import bandwidth

def main():
    db = DB()
    try:
        result = bandwidth.collect_and_update(db)
        if "error" in result:
            print(f"bandwidth collect error: {result['error']}", file=sys.stderr)
        else:
            updated = result.get("updated", [])
            if updated:
                print(f"bandwidth: {len(updated)} account(s) updated "
                      f"(up={result['total_uplink']} dn={result['total_downlink']})")
            if result.get("unmatched"):
                print(f"  unmatched emails: {result['unmatched'][:10]}",
                      file=sys.stderr)
        quota_results = bandwidth.check_quotas(db)
        for r in quota_results:
            mark = "SUSPENDED" if r["ok"] else "FAIL"
            print(f"{mark} {r['protocol']}/{r['username']}: "
                  f"used={r['used']} quota={r['quota']}")
        try:
            from stack import app_push
            for p in app_push.run_data_alerts(db):
                print(f"push data alert {p['kind']} -> app account {p['app_account_id']}")
        except Exception as e:
            print(f"push data alert error: {e}", file=sys.stderr)
        return 0
    except Exception as e:
        print(f"worker error: {e}", file=sys.stderr)
        return 1
    finally:
        db.close()

if __name__ == "__main__":
    sys.exit(main())
