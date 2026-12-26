"""Per-tunnel SSH account traffic (Phase 2 items 4, 5, 8, 10).

Two exact-once sources feed ``accounts.used_bytes``:

1. Live-socket deltas (covers direct SSH on port 22 and long tunnels):
   this root collector samples ``ss`` for sockets owned by managed Linux
   users. While a socket is alive only the *delta* since the last sample
   is added. When a socket disappears its last total is NEVER added again
   (item 4 — re-adding it counted the whole connection twice).

2. Relay per-tunnel ledger (covers short-lived port-80 tunnels):
   ``ssh_http.py`` counts the exact bytes it pumps for each tunnel and
   appends one ledger row per closed tunnel, keyed by the backend
   connection's peer port. The collector maps that port to the live
   sshd-session socket (same peer port on the server side), resolves the
   account, applies the bytes once, and deletes the ledger row. A tunnel
   that opens and closes between samples is therefore still counted.

Mapping a ledger row needs the socket that existed during the tunnel.
For tunnels that are still closing the collector keeps a short-lived
``ssh_tunnel_seen`` memory: each sample records (peer_port -> account)
for live managed sockets, so a ledger row arriving just after close can
still be attributed. Rows that cannot be attributed are kept for a few
collector passes, then dropped with the row deleted (never guessed).
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import bandwidth

SOCKET_RE = re.compile(r'pid=(\d+),fd=(\d+)')
BYTES_RE = re.compile(r'bytes_sent:(\d+).*?bytes_received:(\d+)')
# A ledger row stays attributable for this many collector passes after
# its tunnel socket was last seen alive.
LEDGER_TTL_PASSES = 12


def normalize_xray_online_name(name):
    """``user>>>alice@vless>>>online`` -> ``alice@vless`` (plain names pass)."""
    text = str(name or "").strip()
    parts = text.split(">>>")
    if len(parts) == 3 and parts[0] == "user" and parts[2] == "online":
        return parts[1].strip()
    return text


def _ss_output():
    r = subprocess.run(["ss", "-Htnip", "state", "established"],
                       capture_output=True, text=True, timeout=8)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "ss failed").strip())
    return r.stdout or ""


def _uid_for_pid(pid):
    try:
        for line in open(f"/proc/{pid}/status", encoding="utf-8"):
            if line.startswith("Uid:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def _peer_port(peer):
    """Best-effort numeric port from an ss peer field like 127.0.0.1:51234."""
    try:
        return int(str(peer).rsplit(":", 1)[-1].strip("[]"))
    except (ValueError, IndexError):
        return None


def parse_sockets(output):
    """Parse `ss -Htnip`; return [{key,pid,local,peer,uplink,downlink}]."""
    sockets, current = [], None
    for line in output.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            fields = line.split()
            if len(fields) < 4:
                current = None
                continue
            current = {"local": fields[2], "peer": fields[3],
                       "pids": SOCKET_RE.findall(line), "uplink": 0, "downlink": 0}
            sockets.append(current)
        if current is None:
            continue
        match = BYTES_RE.search(line)
        if match:
            current["uplink"] = int(match.group(1))
            current["downlink"] = int(match.group(2))
    out = []
    for socket in sockets:
        if not socket["pids"]:
            continue
        all_pids = []
        for raw_pid, _raw_fd in socket["pids"]:
            if raw_pid.isdigit() and int(raw_pid) not in all_pids:
                all_pids.append(int(raw_pid))
        pid, fd = socket["pids"][0]
        out.append({"key": f"{pid}:{fd}:{socket['local']}:{socket['peer']}",
                    "pid": int(pid), "pids": all_pids or [int(pid)],
                    "local": socket["local"],
                    "peer": socket["peer"], "uplink": socket["uplink"],
                    "downlink": socket["downlink"]})
    return out


def speed_map_path():
    return (os.environ.get("DEIZZEN_SPEED_MAP_PATH")
            or "/run/deizzen-stack/ssh_speed_map.json")


def publish_speed_map(db):
    """Write the live port->speed map for the unprivileged relay service.

    The collector runs as root, but deizzen-ssh-http cannot read the
    0700 database directory. A small world-readable runtime file (0644)
    carries the same data, so the relay can apply limits without DB access.
    """
    try:
        rows = db.conn.execute(
            "SELECT s.peer_port, a.rate_limit_kbps FROM ssh_tunnel_seen s "
            "JOIN accounts a ON a.id=s.account_id "
            "WHERE a.protocol='ssh' AND a.status='active' "
            "AND a.rate_limit_kbps>0").fetchall()
        data = {str(int(port)): int(kbps)
                for port, kbps in rows if port is not None and int(kbps or 0) > 0}
        path = Path(speed_map_path())
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o755)
        except OSError:
            pass
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data))
        try:
            os.chmod(tmp, 0o644)
        except OSError:
            pass
        os.replace(tmp, path)
        return data
    except Exception as exc:
        print(f"ssh speed map publish error: {exc}", file=sys.stderr, flush=True)
        return None


def _table_exists(db, name):
    try:
        return db.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (name,)).fetchone() is not None
    except Exception:
        return False


def _apply_ledger(db, deltas, live_by_peer_port, socket_totals_by_port):
    """Apply relay ledger rows exactly once; return applied (up, down).

    ``socket_totals_by_port`` holds the socket totals already counted as
    deltas for tunnels seen alive. The ledger row carries the tunnel's
    final totals, so only the tail beyond what the socket samples already
    counted is added — bytes are never counted twice (item 5: "once each").
    """
    if not _table_exists(db, "ssh_tunnel_ledger"):
        return 0, 0
    applied_up = applied_down = 0
    rows = db.conn.execute(
        "SELECT id, peer_port, uplink_bytes, downlink_bytes, seen_passes "
        "FROM ssh_tunnel_ledger").fetchall()
    for row_id, peer_port, up, down, seen in rows:
        account_id = live_by_peer_port.get(peer_port)
        if account_id is None and _table_exists(db, "ssh_tunnel_seen"):
            seen_row = db.conn.execute(
                "SELECT account_id FROM ssh_tunnel_seen WHERE peer_port=?",
                (peer_port,)).fetchone()
            if seen_row:
                account_id = seen_row[0]
        if account_id is not None:
            already_up, already_down = socket_totals_by_port.get(peer_port, (0, 0))
            tail_up = max(0, int(up or 0) - int(already_up or 0))
            tail_down = max(0, int(down or 0) - int(already_down or 0))
            deltas.setdefault(account_id, [0, 0])
            deltas[account_id][0] += tail_up
            deltas[account_id][1] += tail_down
            applied_up += tail_up
            applied_down += tail_down
            db.conn.execute("DELETE FROM ssh_tunnel_ledger WHERE id=?", (row_id,))
        elif int(seen or 0) >= LEDGER_TTL_PASSES:
            # Never attributable (tunnel predates this collector or the
            # socket was never seen). Drop rather than guess an account.
            db.conn.execute("DELETE FROM ssh_tunnel_ledger WHERE id=?", (row_id,))
        else:
            db.conn.execute(
                "UPDATE ssh_tunnel_ledger SET seen_passes=seen_passes+1 WHERE id=?",
                (row_id,))
    return applied_up, applied_down


def collect_ssh_usage(db, output=None, uid_lookup=None):
    """Record deltas for managed UIDs; root/admin SSH traffic is never counted."""
    try:
        output = _ss_output() if output is None else output
        uid_lookup = uid_lookup or _uid_for_pid
        accounts = {r["uid"]: r for r in db.conn.execute(
            "SELECT m.uid, m.account_id, a.username FROM ssh_account_map m "
            "JOIN accounts a ON a.id=m.account_id WHERE a.status!='deleted'")}
    except Exception as e:
        return {"error": str(e), "updated": [], "total_uplink": 0, "total_downlink": 0}
    current = {}
    parsed = parse_sockets(output)
    live_by_peer_port = {}
    for socket in parsed:
        # A socket can be listed with several PIDs (sshd monitor/session).
        # Check every PID, not only the first: the first may be root or the
        # sshd privsep user while a later PID is the account's session.
        account = None
        for pid in socket.get("pids") or [socket["pid"]]:
            account = accounts.get(uid_lookup(pid))
            if account:
                break
        # Remember every managed socket (even with 0 bytes yet) so a relay
        # ledger row for a just-closed tunnel can be attributed by port.
        if account:
            port = _peer_port(socket["peer"])
            if port is not None:
                live_by_peer_port[port] = account["account_id"]
        if socket["uplink"] == 0 and socket["downlink"] == 0:
            continue
        if account:
            current[socket["key"]] = {"account_id": account["account_id"],
                                      **socket}
    if _table_exists(db, "ssh_tunnel_seen"):
        for port, account_id in live_by_peer_port.items():
            db.conn.execute(
                "INSERT INTO ssh_tunnel_seen(peer_port,account_id,passes) "
                "VALUES(?,?,0) ON CONFLICT(peer_port) DO UPDATE SET "
                "account_id=excluded.account_id,passes=0",
                (port, account_id))
        db.conn.execute(
            "UPDATE ssh_tunnel_seen SET passes=passes+1")
        db.conn.execute(
            "DELETE FROM ssh_tunnel_seen WHERE passes>?",
            (LEDGER_TTL_PASSES,))
        # Publish after updating the mapping so the relay sees new and
        # removed tunnels even when it runs as an unprivileged service user.
        publish_speed_map(db)
    previous = {r["socket_key"]: dict(r) for r in db.conn.execute(
        "SELECT socket_key,account_id,uplink_bytes,downlink_bytes FROM ssh_socket_samples")}
    deltas = {}
    for key, socket in current.items():
        old = previous.get(key)
        if old and old["account_id"] == socket["account_id"] and \
                old["uplink_bytes"] <= socket["uplink"] and old["downlink_bytes"] <= socket["downlink"]:
            up = socket["uplink"] - old["uplink_bytes"]
            down = socket["downlink"] - old["downlink_bytes"]
        else:
            up, down = socket["uplink"], socket["downlink"]
        deltas.setdefault(socket["account_id"], [0, 0])
        deltas[socket["account_id"]][0] += up
        deltas[socket["account_id"]][1] += down
        db.conn.execute(
            "INSERT INTO ssh_socket_samples(socket_key,account_id,uplink_bytes,downlink_bytes) "
            "VALUES(?,?,?,?) ON CONFLICT(socket_key) DO UPDATE SET "
            "account_id=excluded.account_id,uplink_bytes=excluded.uplink_bytes,"
            "downlink_bytes=excluded.downlink_bytes",
            (key, socket["account_id"], socket["uplink"], socket["downlink"]))
    for key in previous:
        if key not in current:
            db.conn.execute("DELETE FROM ssh_socket_samples WHERE socket_key=?", (key,))
            # Item 4: NEVER re-add a disappeared socket's last total. It was
            # already counted as deltas while alive; the relay ledger covers
            # bytes after the final sample. (10M -> 20M bug.)
    # Socket totals already counted per peer port: live sockets use the
    # current sample; disappeared sockets use their last stored sample.
    socket_totals_by_port = {}
    for socket in current.values():
        port = _peer_port(socket["peer"])
        if port is not None:
            prev = socket_totals_by_port.get(port, (0, 0))
            socket_totals_by_port[port] = (prev[0] + socket["uplink"],
                                           prev[1] + socket["downlink"])
    for key, old in previous.items():
        if key in current:
            continue
        port = _peer_port(key.rsplit(":", 1)[-1]) if ":" in key else None
        # socket_key ends with the peer field (host:port); take its port.
        try:
            port = int(key.rsplit(":", 1)[-1])
        except (ValueError, IndexError):
            port = None
        if port is not None:
            prev = socket_totals_by_port.get(port, (0, 0))
            socket_totals_by_port[port] = (
                max(prev[0], int(old["uplink_bytes"])),
                max(prev[1], int(old["downlink_bytes"])))
    _apply_ledger(db, deltas, live_by_peer_port, socket_totals_by_port)
    updated = []
    total_up = total_down = 0
    for account_id, (up, down) in deltas.items():
        if up == 0 and down == 0:
            continue
        row = db.conn.execute("SELECT username FROM accounts WHERE id=?", (account_id,)).fetchone()
        if not row:
            continue
        db.conn.execute("UPDATE accounts SET used_bytes=used_bytes+? WHERE id=?", (up + down, account_id))
        db.conn.execute(
            "INSERT INTO usage_samples(ts,account_id,protocol,email,uplink_bytes,downlink_bytes) "
            "VALUES(?,?,'ssh',?,?,?)", (bandwidth._now(), account_id, f"{row['username']}@ssh", up, down))
        updated.append({"username": row["username"], "protocol": "ssh", "uplink": up, "downlink": down})
        total_up += up
        total_down += down
    db.conn.commit()
    return {"updated": updated, "total_uplink": total_up, "total_downlink": total_down}
