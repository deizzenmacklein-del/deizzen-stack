"""Free trial lifecycle: 12-hour reminders and exact-time trial end.

Trial accounts stay in the database as records. When the trial ends their
status becomes ``expired`` and live sessions are ended/disabled. The
15-minute expiry worker and the bot background tick both call
``end_due_trials`` so a trial closes within a few minutes of its exact
end time and never closes twice.
"""
from datetime import datetime, timezone

from . import bot_store as bs


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def trial_end_text(first_name="there"):
    name = str(first_name or "there")
    return (f"⌛ {name}, your free trial has ended.\n"
            "Your trial accounts are now off.\n"
            "Subscribe to Standard to continue.")


def end_trial_account(db, account, ends_at):
    """Disable one trial account and end its live sessions; keep the record."""
    from . import account_limits as al
    from . import ssh_accounts as ssh

    aid = int(account["id"])
    protocol = account["protocol"]
    username = account["username"]
    status = (account.get("status") or "").lower()
    result = {"account_id": aid, "username": username, "protocol": protocol}
    if status == "deleted":
        result["skipped"] = "deleted"
        return result
    if protocol == "ssh":
        try:
            linux = al._linux_username(db, username)
            killed = al._kill_user_sessions(linux)
            ssh._run(ssh._sudo(["usermod", "-L", linux]))
            result["sessions_ended"] = killed
        except Exception as exc:
            result["error"] = str(exc)
        try:
            from . import limits as lm
            lm.clear_ssh_limit(al._linux_username(db, username))
        except Exception:
            pass
        db.conn.execute(
            "UPDATE accounts SET status='expired', expires_at=? "
            "WHERE id=? AND status!='deleted'", (ends_at, aid))
        db.conn.execute(
            "UPDATE ssh_account_map SET shell='/usr/sbin/nologin' WHERE account_id=?", (aid,))
        db.conn.execute(
            "UPDATE protocol_credentials SET active=0 WHERE account_id=?", (aid,))
    else:
        try:
            res = al.set_xray_account_enabled(db, protocol, username, False)
            result["disabled"] = True
            result["api_ok"] = res.get("api_ok")
        except Exception as exc:
            # Keep the record and still mark it expired even if the Xray
            # config/API is unavailable; the expiry worker retries cleanup.
            result["error"] = str(exc)
        db.conn.execute(
            "UPDATE accounts SET status='expired', expires_at=? "
            "WHERE id=? AND status!='deleted'", (ends_at, aid))
        db.conn.execute(
            "UPDATE protocol_credentials SET active=0 WHERE account_id=?", (aid,))
    db.conn.commit()
    db.log_operation("worker", f"{protocol}.trial_end", username, "ok",
                     f"expires_at={ends_at} sessions={result.get('sessions_ended', 0)}")
    return result


def end_due_trials(db, now_iso=None):
    """End every trial whose exact end time has passed. Idempotent."""
    now_iso = now_iso or _now_iso()
    ended = []
    for user in bs.due_trial_ends(db, now_iso):
        tg = int(user["tg_id"])
        ends_at = user["trial_ends_at"]
        accounts = bs.trial_accounts(db, tg)
        results = [end_trial_account(db, a, ends_at) for a in accounts]
        bs.mark_trial_ended(db, tg)
        text = trial_end_text(user.get("first_name") or "there")
        kind = f"trial_ended:{tg}"
        if not bs.has_notification(db, tg, kind):
            bs.notify(db, tg, kind, text)
        bs.log_activity(db, f"tg:{tg}", "trial.end",
                        f"accounts={len(accounts)} ends_at={ends_at}")
        ended.append({"tg_id": tg, "ends_at": ends_at, "accounts": results,
                      "text": text})
    return ended
