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
from stack import trial
from stack.ssh_accounts import _now as _now_ts

def handle_auto_renew(db, default_days=30):
    now = _now_ts()
    due = db.conn.execute(
        "SELECT id, username, protocol FROM accounts "
        "WHERE status='active' AND auto_renew=1 AND expires_at IS NOT NULL "
        "AND expires_at <= ?", (now,)).fetchall()
    results = []
    for row in due:
        try:
            if row["protocol"] == "ssh":
                ssh_accounts.renew_ssh_account(db, row["username"], days=default_days)
            else:
                xray_accounts.renew_xray_account(db, row["protocol"], row["username"], days=default_days)
            db.log_operation("worker", f"{row['protocol']}.auto_renew",
                             row["username"], "ok", f"days={default_days}")
            results.append({"username": row["username"], "protocol": row["protocol"], "ok": True})
        except Exception as e:
            db.log_operation("worker", f"{row['protocol']}.auto_renew",
                             row["username"], "fail", str(e))
            results.append({"username": row["username"], "protocol": row["protocol"],
                            "ok": False, "detail": str(e)})
    return results


def main():
    db = DB()
    total = 0
    failed = 0
    try:
        try:
            auto_res = handle_auto_renew(db)
        except Exception as e:
            print(f"auto-renew error: {e}", file=sys.stderr)
            auto_res = []
        for r in auto_res:
            total += 1
            if r.get("ok"):
                print(f"auto-renewed {r['protocol']}/{r['username']}")
            else:
                failed += 1
                print(f"FAILED auto-renew {r['protocol']}/{r['username']}: {r.get('detail','')}", file=sys.stderr)

        try:
            trial_ended = trial.end_due_trials(db)
            for t in trial_ended:
                total += 1
                print(f"ended trial for tg:{t['tg_id']} ({len(t['accounts'])} account(s))")
        except Exception as e:
            print(f"trial expiry error: {e}", file=sys.stderr)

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
        try:
            from stack import app_push
            push_sent = app_push.run_expiry_alerts(db)
            for p in push_sent:
                print(f"push expiry alert {p['kind']} -> app account {p['app_account_id']}")
        except Exception as e:
            print(f"push expiry alert error: {e}", file=sys.stderr)
    finally:
        db.close()

    if total == 0:
        return 0
    print(f"expiry worker: {total - failed} expired, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
