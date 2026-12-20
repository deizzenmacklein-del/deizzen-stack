"""CLI for operations audit log."""
import argparse
import csv
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .db import DB

def _cmd_list(a):
    db = DB()
    try:
        sql = "SELECT * FROM operations WHERE 1=1"
        params = []
        if a.actor:
            sql += " AND actor=?"; params.append(a.actor)
        if a.action:
            sql += " AND action=?"; params.append(a.action)
        if a.action_prefix:
            sql += " AND action LIKE ?"; params.append(a.action_prefix + "%")
        if a.target:
            sql += " AND target=?"; params.append(a.target)
        if a.since:
            sql += " AND ts >= ?"; params.append(a.since)
        if a.status:
            sql += " AND status=?"; params.append(a.status)
        sql += " ORDER BY id DESC LIMIT ?"; params.append(a.limit)
        rows = list(db.conn.execute(sql, params))
        if not rows:
            print("  (no matching entries)"); return 0
        print(f"  {'ID':<6} {'TIMESTAMP':<22} {'ACTOR':<10} {'ACTION':<18} {'TARGET':<16} {'STATUS':<6}")
        print(f"  {'-'*6} {'-'*22} {'-'*10} {'-'*18} {'-'*16} {'-'*6}")
        for r in rows:
            print(f"  {r['id']:<6} {r['ts']:<22} {r['actor']:<10} {r['action']:<18} {str(r['target']):<16} {r['status']:<6}")
        print(f"  shown: {len(rows)} (limit {a.limit})")
        return 0
    finally:
        db.close()

def _cmd_show(a):
    db = DB()
    try:
        r = db.conn.execute("SELECT * FROM operations WHERE id=?", (a.id,)).fetchone()
        if not r:
            print(f"  not found: id={a.id}"); return 1
        for k in ("id", "ts", "actor", "action", "target", "status", "detail"):
            print(f"  {k:<8}: {r[k]}")
        return 0
    finally:
        db.close()

def _cmd_stats(a):
    db = DB()
    try:
        print("  BY ACTOR")
        for r in db.conn.execute("SELECT actor, COUNT(*) n FROM operations GROUP BY actor ORDER BY n DESC"):
            print(f"    {r['actor']:<12} {r['n']}")
        print()
        print("  BY ACTION (top 15)")
        for r in db.conn.execute("SELECT action, COUNT(*) n FROM operations GROUP BY action ORDER BY n DESC LIMIT 15"):
            print(f"    {r['action']:<24} {r['n']}")
        print()
        print("  BY STATUS")
        for r in db.conn.execute("SELECT status, COUNT(*) n FROM operations GROUP BY status ORDER BY n DESC"):
            print(f"    {r['status']:<10} {r['n']}")
        total = db.conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
        print(f"  total entries: {total}")
        return 0
    finally:
        db.close()

def _cmd_export(a):
    db = DB()
    try:
        rows = list(db.conn.execute("SELECT * FROM operations ORDER BY id"))
        p = Path(a.file)
        if a.format == "json":
            p.write_text(json.dumps([dict(r) for r in rows], indent=2) + "\n")
        else:
            with open(p, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["id", "ts", "actor", "action", "target", "status", "detail"])
                for r in rows:
                    w.writerow([r["id"], r["ts"], r["actor"], r["action"],
                                r["target"], r["status"], r["detail"]])
        print(f"  exported {len(rows)} entries to {p}")
        return 0
    finally:
        db.close()

def _cmd_clear(a):
    db = DB()
    try:
        if a.all:
            if not a.yes:
                print("  refusing to clear ALL without --yes"); return 1
            n = db.conn.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
            db.conn.execute("DELETE FROM operations")
            db.conn.commit()
            print(f"  deleted {n} entries (all)")
        elif a.older_than_days is not None:
            cutoff = (datetime.now(timezone.utc)
                      - timedelta(days=a.older_than_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            cur = db.conn.execute("DELETE FROM operations WHERE ts < ?", (cutoff,))
            db.conn.commit()
            print(f"  deleted {cur.rowcount} entries older than {a.older_than_days} days")
        else:
            print("  must specify --older-than-days N or --all --yes"); return 1
        return 0
    finally:
        db.close()

def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu audit",
                                description="Operations audit log")
    sub = p.add_subparsers(dest="subcommand", required=True)

    pl = sub.add_parser("list", help="list recent operations")
    pl.add_argument("--limit", type=int, default=30)
    pl.add_argument("--actor")
    pl.add_argument("--action")
    pl.add_argument("--action-prefix")
    pl.add_argument("--target")
    pl.add_argument("--since", help="ISO 8601, e.g. 2026-12-01T00:00:00Z")
    pl.add_argument("--status")
    pl.set_defaults(func=_cmd_list)

    ps = sub.add_parser("show", help="one entry by id")
    ps.add_argument("id", type=int)
    ps.set_defaults(func=_cmd_show)

    pst = sub.add_parser("stats", help="aggregate counts")
    pst.set_defaults(func=_cmd_stats)

    pe = sub.add_parser("export", help="export to file")
    pe.add_argument("file")
    pe.add_argument("--format", choices=["csv", "json"], default="csv")
    pe.set_defaults(func=_cmd_export)

    pc = sub.add_parser("clear", help="prune old entries")
    pc.add_argument("--older-than-days", type=int)
    pc.add_argument("--all", action="store_true")
    pc.add_argument("--yes", action="store_true")
    pc.set_defaults(func=_cmd_clear)

    args = p.parse_args(argv)
    return args.func(args) or 0
