import argparse
from . import speedtest_ui as st

def _cmd_run(a):
    print("  Running speed test (~30s)...")
    try:
        r = st.run_test()
    except Exception as e:
        print(f"❌ {e}"); return 1
    rid = st.save_result(r)
    print()
    print(f"  download : {r['download_mbps']} Mbps")
    print(f"  upload   : {r['upload_mbps']} Mbps")
    print(f"  ping     : {r['ping_ms']} ms")
    if r.get("result_url"):
        print(f"  results  : {r['result_url']}")
    print(f"  saved    : id={rid}")
    return 0

def _cmd_history(a):
    rows = st.history(a.limit)
    if not rows: print("  (no results yet)"); return 0
    print(f"  {'ID':<5} {'TIME':<22} {'DL':<8} {'UL':<8} {'PING':<8} URL")
    print(f"  {'-'*5} {'-'*22} {'-'*8} {'-'*8} {'-'*8} {'-'*40}")
    for r in rows:
        dl = f"{r['download_mbps']:.1f}" if r["download_mbps"] else "—"
        ul = f"{r['upload_mbps']:.1f}" if r["upload_mbps"] else "—"
        pg = f"{r['ping_ms']:.1f}" if r["ping_ms"] else "—"
        print(f"  {r['id']:<5} {r['ts']:<22} {dl:<8} {ul:<8} {pg:<8} {(r.get('result_url') or '—')[:45]}")
    return 0

def dispatch(argv):
    p = argparse.ArgumentParser(prog="menu speedtest")
    sub = p.add_subparsers(dest="subcommand", required=True)
    sub.add_parser("run").set_defaults(func=_cmd_run)
    ph = sub.add_parser("history"); ph.add_argument("--limit", type=int, default=10); ph.set_defaults(func=_cmd_history)
    args = p.parse_args(argv)
    return args.func(args) or 0
