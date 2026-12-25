"""Best-effort SSH account traffic from sockets owned by managed Linux users.

The SSH login transport belongs to sshd (root); per-account accounting therefore
samples forwarded/user-owned sockets every minute. Closed sockets retain their
last measured bytes, but bytes in the final sampling interval can be missed.
"""
import re
import subprocess

from . import bandwidth

SOCKET_RE = re.compile(r'pid=(\d+),fd=(\d+)')
BYTES_RE = re.compile(r'bytes_sent:(\d+).*?bytes_received:(\d+)')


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
        pid, fd = socket["pids"][0]
        out.append({"key": f"{pid}:{fd}:{socket['local']}:{socket['peer']}",
                    "pid": int(pid), "local": socket["local"],
                    "peer": socket["peer"], "uplink": socket["uplink"],
                    "downlink": socket["downlink"]})
    return out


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
    all_keys = {s["key"] for s in parsed}
    for socket in parsed:
        if socket["uplink"] == 0 and socket["downlink"] == 0:
            continue
        account = accounts.get(uid_lookup(socket["pid"]))
        if account:
            current[socket["key"]] = {"account_id": account["account_id"],
                                     **socket}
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
    for key, old in previous.items():
        if key not in current:
            db.conn.execute("DELETE FROM ssh_socket_samples WHERE socket_key=?", (key,))
            if key in all_keys:
                # Still present but no longer attributable to a managed account.
                continue
            deltas.setdefault(old["account_id"], [0, 0])
            deltas[old["account_id"]][0] += old["uplink_bytes"]
            deltas[old["account_id"]][1] += old["downlink_bytes"]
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
