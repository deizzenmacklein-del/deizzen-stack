"""CLI + interactive for backup/restore."""
import argparse
import sys
from . import backup_manager as bm
from . import ui

def _cmd_create(a):
    r = bm.create_backup(notes=a.notes or "")
    print(f"✅ backup created: {r['filename']}")
    print(f"  path    : {r['path']}")
    print(f"  size    : {r['size_bytes']} bytes")
    print(f"  sources : {len(r['sources'])} files")
    for s in r["sources"][:20]:
        print(f"    • {s}")
    if len(r["sources"]) > 20:
        print(f"    … and {len(r['sources'])-20} more")
    return 0

def _cmd_list(a):
    rows = bm.list_backups()
    if not rows:
        print("  (no backups yet)"); return 0
    print(f"  {'FILENAME':<40} {'SIZE':>10} {'MODIFIED':<22} NOTES")
    print(f"  {'-'*40} {'-'*10} {'-'*22} {'-'*30}")
    for r in rows:
        notes = ""
        if r["manifest"]:
            notes = (r["manifest"].get("notes") or "")[:30]
        print(f"  {r['filename']:<40} {r['size_bytes']:>10} {r['modified_at']:<22} {notes}")
    print(f"  total: {len(rows)}")
    return 0

def _cmd_inspect(a):
    r = bm.inspect_backup(a.filename)
    print(f"  filename  : {r['filename']}")
    print(f"  size      : {r['size_bytes']} bytes")
    if r["manifest"]:
        for k in ("version", "kind", "created_at", "hostname", "notes"):
            print(f"  {k:<10}: {r['manifest'].get(k)}")
        print(f"  sources   : {len(r['manifest'].get('sources', []))} files")
    print(f"  members   : {len(r['members'])} files in tar")
    for m in r["members"][:25]:
        print(f"    {m['size']:>10}  {m['name']}")
    if len(r["members"]) > 25:
        print(f"    … and {len(r['members'])-25} more")
    return 0

def _cmd_restore(a):
    print(f"  restoring {a.filename} ...")
    r = bm.restore_backup(a.filename)
    print(f"✅ restore complete")
    print(f"  safety_backup : {r['safety_backup']}")
    print(f"  files_ok      : {len(r['restored_files'])}")
    if r["failed_files"]:
        print(f"  failed:")
        for f in r["failed_files"]:
            print(f"    • {f}")
    if r["reloaded_services"]:
        print(f"  reloaded      : {', '.join(r['reloaded_services'])}")
    return 0 if not r["failed_files"] else 1

def _cmd_delete(a):
    r = bm.delete_backup(a.filename)
    print(f"✅ deleted: {r['filename']}")
    return 0

def dispatch_cli(argv):
    p = argparse.ArgumentParser(prog="menu backup",
                                description="Backup and restore")
    sub = p.add_subparsers(dest="subcommand", required=True)

    pc = sub.add_parser("create", help="create a backup now")
    pc.add_argument("--notes", default=""); pc.set_defaults(func=_cmd_create)

    pl = sub.add_parser("list", help="list backups"); pl.set_defaults(func=_cmd_list)

    pi = sub.add_parser("inspect", help="inspect a backup")
    pi.add_argument("filename"); pi.set_defaults(func=_cmd_inspect)

    pr = sub.add_parser("restore", help="restore from a backup")
    pr.add_argument("filename"); pr.set_defaults(func=_cmd_restore)

    pd = sub.add_parser("delete", help="delete a backup")
    pd.add_argument("filename"); pd.set_defaults(func=_cmd_delete)

    args = p.parse_args(argv)
    return args.func(args) or 0

CLEAR = "\033[2J\033[H"

def _clear():
    sys.stdout.write(CLEAR); sys.stdout.flush()

def _print(lines):
    for l in lines: print(l)

def _wait(msg="Press Enter to return..."):
    try: input(f"  {ui.C}{msg}{ui.R}")
    except (KeyboardInterrupt, EOFError): print()

def _header(w, title):
    return [
        ui.box_top(w),
        ui.row(f"{ui.H}🚀 DEIZZEN STACK  ┃ {title}{ui.R}", w),
        ui.box_bot(w),
    ]

def show_main():
    _clear()
    w = ui.box_w()
    lines = _header(w, "📦 BACKUP & RESTORE")
    lines.extend(ui.section("📦 BACKUP ACTIONS", w))
    rows = bm.list_backups()
    total = sum(r["size_bytes"] for r in rows)
    lines.append(ui.row(
        f"{ui.L}Backups {ui.C}{len(rows)}{ui.L}   "
        f"Total {ui.C}{total}{ui.L} bytes{ui.R}", w))
    lines.append(ui.divider(w))
    for num, label in [("01", "💾 Create backup now"),
                       ("02", "📋 List backups"),
                       ("03", "🔍 Inspect backup"),
                       ("04", "♻️ Restore from backup"),
                       ("05", "🗑️ Delete backup"),
                       ("06", "🔙 Back to dashboard")]:
        lines.append(ui.row(f"{ui.K}{num}{ui.R} {ui.V}{label}{ui.R}", w))
    lines.append(ui.box_bot(w))
    _print(lines)

def _create():
    _clear(); w = ui.box_w()
    _print(_header(w, "💾 CREATE BACKUP")); print()
    try: notes = input(f"  {ui.C}Notes (optional): {ui.R}").strip()
    except (KeyboardInterrupt, EOFError): print(); return
    try:
        r = bm.create_backup(notes=notes)
        _clear()
        lines = [ui.box_top(w),
                 ui.row(f"{ui.G}✅ BACKUP CREATED{ui.R}", w), ui.divider(w)]
        lines.append(ui.kv("📦", "Filename", r["filename"], w, 12, ui.V))
        lines.append(ui.kv("📊", "Size", f"{r['size_bytes']} bytes", w, 12, ui.C))
        lines.append(ui.kv("📁", "Path", r["path"], w, 12, ui.C))
        lines.append(ui.box_bot(w)); _print(lines)
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    _wait()

def _list():
    _clear(); w = ui.box_w()
    rows = bm.list_backups()
    lines = [ui.box_top(w),
             ui.row(f"{ui.H}📋 BACKUPS ({len(rows)}){ui.R}", w), ui.divider(w)]
    if not rows:
        lines.append(ui.row(f"{ui.L}No backups yet — press 01 to create one.{ui.R}", w))
    else:
        for r in rows[:20]:
            notes = ""
            if r["manifest"]:
                notes = (r["manifest"].get("notes") or "")[:20]
            prefix = "♻️" if r["filename"].startswith("pre-restore-") else "📦"
            lines.append(ui.row(
                f"  {prefix} {ui.V}{r['filename']:<36}{ui.R} "
                f"{ui.C}{r['size_bytes']:>8} B{ui.R} {ui.L}{notes}{ui.R}", w))
    lines.append(ui.box_bot(w)); _print(lines); _wait()

def _inspect():
    _clear(); w = ui.box_w()
    _print(_header(w, "🔍 INSPECT BACKUP")); print()
    try: fn = input(f"  {ui.C}Filename: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError): print(); return
    if not fn: return
    try:
        r = bm.inspect_backup(fn)
        _clear()
        lines = [ui.box_top(w), ui.row(f"{ui.H}🔍 {fn}{ui.R}", w), ui.divider(w)]
        lines.append(ui.kv("📊", "Size", f"{r['size_bytes']} bytes", w, 12, ui.C))
        if r["manifest"]:
            for k in ("created_at", "hostname", "notes"):
                lines.append(ui.kv("•", k, str(r["manifest"].get(k) or "—"), w, 12, ui.V))
            lines.append(ui.kv("•", "files", str(len(r["manifest"].get("sources", []))), w, 12, ui.C))
        lines.append(ui.divider(w))
        lines.append(ui.row(f"{ui.H}Contents:{ui.R}", w))
        for m in r["members"][:15]:
            lines.append(ui.row(f"  {ui.L}{m['size']:>8}  {m['name']}{ui.R}", w))
        if len(r["members"]) > 15:
            lines.append(ui.row(f"  {ui.L}… and {len(r['members'])-15} more{ui.R}", w))
        lines.append(ui.box_bot(w)); _print(lines)
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    _wait()

def _restore():
    _clear(); w = ui.box_w()
    _print(_header(w, "♻️ RESTORE FROM BACKUP")); print()
    try: fn = input(f"  {ui.C}Filename: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError): print(); return
    if not fn: return
    try:
        confirm = input(f"  {ui.L}Restore from '{fn}'? [y/N]: {ui.R}").strip().lower()
    except (KeyboardInterrupt, EOFError): print(); return
    if confirm not in ("y", "yes"): print(f"  {ui.L}cancelled{ui.R}"); return
    try:
        r = bm.restore_backup(fn)
        _clear()
        lines = [ui.box_top(w),
                 ui.row(f"{ui.G}✅ RESTORE COMPLETE{ui.R}", w), ui.divider(w)]
        lines.append(ui.kv("📦", "Restored", fn, w, 12, ui.V))
        lines.append(ui.kv("💾", "Safety bk", r["safety_backup"], w, 12, ui.C))
        lines.append(ui.kv("📁", "Files ok", str(len(r["restored_files"])), w, 12, ui.G))
        if r["failed_files"]:
            lines.append(ui.kv("⚠️", "Failed", str(len(r["failed_files"])), w, 12, ui.L))
            for f in r["failed_files"][:5]:
                lines.append(ui.row(f"  {ui.L}• {f}{ui.R}", w))
        if r["reloaded_services"]:
            lines.append(ui.kv("⚙️", "Reloaded", ", ".join(r["reloaded_services"]), w, 12, ui.C))
        lines.append(ui.box_bot(w)); _print(lines)
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    _wait()

def _delete():
    _clear(); w = ui.box_w()
    _print(_header(w, "🗑️ DELETE BACKUP")); print()
    try: fn = input(f"  {ui.C}Filename: {ui.R}").strip()
    except (KeyboardInterrupt, EOFError): print(); return
    if not fn: return
    try:
        confirm = input(f"  {ui.L}Really delete '{fn}'? [y/N]: {ui.R}").strip().lower()
    except (KeyboardInterrupt, EOFError): print(); return
    if confirm not in ("y", "yes"): print(f"  {ui.L}cancelled{ui.R}"); return
    try:
        bm.delete_backup(fn); print(f"  {ui.G}✅ deleted {fn}{ui.R}")
    except Exception as e:
        print(f"  {ui.L}❌ {e}{ui.R}")
    _wait()

def interactive_backup():
    while True:
        show_main()
        try: choice = input(f"\n  {ui.C}Select option (06 = back): {ui.R}").strip().lower()
        except (KeyboardInterrupt, EOFError): print(); break
        if not choice: continue
        if choice in ("6", "06", "b", "back", "q"): break
        if choice in ("1", "01"): _create()
        elif choice in ("2", "02"): _list()
        elif choice in ("3", "03"): _inspect()
        elif choice in ("4", "04"): _restore()
        elif choice in ("5", "05"): _delete()
        else:
            print(f"  {ui.L}Unknown option{ui.R}"); _wait()
