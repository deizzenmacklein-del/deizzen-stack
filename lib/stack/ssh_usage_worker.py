#!/usr/bin/env python3
"""Systemd entrypoint: sample managed SSH account forwarding traffic."""
import os
import sys

for path in (
    os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."),
    "/opt/deizzen-stack/lib",
):
    if os.path.isdir(path) and path not in sys.path:
        sys.path.insert(0, path)
        break

from stack.db import DB
from stack import ssh_usage


def main():
    db = DB()
    try:
        result = ssh_usage.collect_ssh_usage(db)
        if "error" in result:
            print(f"SSH usage sampling error: {result['error']}", file=sys.stderr)
            return 1
        if result["updated"]:
            print(f"SSH usage: {len(result['updated'])} account(s) updated "
                  f"(up={result['total_uplink']} dn={result['total_downlink']})")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
