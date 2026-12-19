#!/usr/bin/env python3
"""Deizzen Stack expiry worker — run by systemd timer or `menu expiry run`."""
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
from stack import ssh_accounts, xray_accounts


def main():
    db = DB()
    total = 0
    failed = 0
    try:
        try:
            ssh_res = ssh_accounts.expire_due_accounts(db)
        except Exception as e:
            print(f"ssh expiry error: {e}", file=sys.stderr)
            ssh_res = []
        for r in ssh_res:
            total += 1
            if r.get("ok"):
                print(f"expired ssh/{r['username']}")
            else:
                failed += 1
                print(f"FAILED ssh/{r['username']}: {r.get('detail','')}", file=sys.stderr)

        try:
            xray_res = xray_accounts.expire_due_accounts_xray(db)
        except Exception as e:
            print(f"xray expiry error: {e}", file=sys.stderr)
            xray_res = []
        for r in xray_res:
            total += 1
            if r.get("ok"):
                print(f"expired {r['protocol']}/{r['username']}")
            else:
                failed += 1
                print(f"FAILED {r['protocol']}/{r['username']}: {r.get('detail','')}", file=sys.stderr)
    finally:
        db.close()

    if total == 0:
        return 0
    print(f"expiry worker: {total - failed} expired, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
