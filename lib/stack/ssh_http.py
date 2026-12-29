#!/usr/bin/env python3
"""Deizzen Stack SSH-over-HTTP relay with flexible payload support."""
import argparse, asyncio, base64, hashlib, logging, os, socket
from pathlib import Path

WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
BAD = b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n"
FORBIDDEN = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n"
DEFAULT_VERBS = (b"CONNECT ", b"GET ", b"POST ", b"HEAD ", b"PUT ",
                 b"DELETE ", b"OPTIONS ", b"PATCH ", b"TRACE ")
VERBS = DEFAULT_VERBS  # backward-compat name
CAP = 16384

log = logging.getLogger("deizzen.ssh_http")

# --- Per-tunnel traffic ledger (Phase 2 item 5) -------------------------
# The relay counts the exact bytes it pumps for every tunnel. On close it
# appends one row to ssh_tunnel_ledger keyed by the backend connection's
# peer port (the ephemeral port sshd sees). The root collector maps that
# port to the account that owned the sshd-session socket and applies the
# bytes exactly once — so tunnels that open and close between socket
# samples are still counted, and upload/download are counted once each.
# Ledger writes are best-effort: accounting must never break a tunnel.
_LEDGER_DB = None

def _ledger_db_path():
    return (os.environ.get("DEIZZEN_DB_PATH")
            or "/var/lib/deizzen-stack/deizzen.db")

def _ledger_record(peer_port, uplink, downlink):
    global _LEDGER_DB
    if not peer_port or (not uplink and not downlink):
        return
    try:
        import sqlite3
        if _LEDGER_DB is None:
            _LEDGER_DB = sqlite3.connect(_ledger_db_path(), timeout=5)
            _LEDGER_DB.execute("PRAGMA journal_mode=WAL")
        _LEDGER_DB.execute(
            "INSERT INTO ssh_tunnel_ledger(peer_port,uplink_bytes,downlink_bytes) "
            "VALUES(?,?,?)", (int(peer_port), int(uplink), int(downlink)))
        _LEDGER_DB.commit()
    except Exception:
        pass

def _backend_peer_port(bw):
    try:
        info = bw.get_extra_info("sockname") if bw is not None else None
        # Our own local (ephemeral) port on the backend connection is the
        # peer port sshd reports for its side of the same connection.
        return int(info[1]) if info else None
    except Exception:
        return None

# --- Per-connection speed limit (Phase 3) --------------------------------
# Each tunnel gets its OWN token bucket, so a speed limit is per
# device/connection and never shared between devices on the account.
# The account is unknown at connect time (sshd authenticates later), so
# the limit is looked up by the backend peer port -> account mapping the
# collector maintains in ssh_tunnel_seen, refreshed from the DB. The
# lookup is cached briefly and re-read when it changes, so edits apply
# to live tunnels. No mapping / no limit = unlimited, exactly as before.
_SPEED_CACHE = {"at": 0.0, "map": {}, "last_error": "", "last_error_at": 0.0}
_SPEED_MAP_DEFAULT = "/run/deizzen-stack/ssh_speed_map.json"

def _speed_map_path():
    return os.environ.get("DEIZZEN_SPEED_MAP_PATH") or _SPEED_MAP_DEFAULT

def _read_runtime_speed_map():
    """Read the root-published port->kbps map; None when the file is absent."""
    import json as _json
    path = _speed_map_path()
    if not path or not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        raw = _json.load(fh)
    if not isinstance(raw, dict):
        raise ValueError("speed map is not a JSON object")
    return {int(port): int(kbps or 0) for port, kbps in raw.items()}

def _read_db_speed_map():
    import sqlite3
    fresh = {}
    conn = sqlite3.connect(f"file:{_ledger_db_path()}?mode=ro", uri=True, timeout=3)
    try:
        for port, kbps in conn.execute(
                "SELECT s.peer_port, a.rate_limit_kbps FROM ssh_tunnel_seen s "
                "JOIN accounts a ON a.id=s.account_id "
                "WHERE a.protocol='ssh' AND a.status='active' "
                "AND a.rate_limit_kbps>0"):
            fresh[int(port)] = int(kbps or 0)
    finally:
        conn.close()
    return fresh

def _log_speed_lookup_error(source, exc):
    """Log lookup failures without flooding the journal every 2 seconds."""
    import time as _t
    now = _t.monotonic()
    message = f"{type(exc).__name__}: {exc}"
    if (message != _SPEED_CACHE.get("last_error")
            or now - float(_SPEED_CACHE.get("last_error_at") or 0.0) > 60.0):
        log.warning("speed limit lookup failed (%s): %s; using last known map",
                    source, message)
        _SPEED_CACHE["last_error"] = message
        _SPEED_CACHE["last_error_at"] = now

def _speed_kbps_for_port(peer_port):
    """rate_limit_kbps for the account owning this backend port (0 = none).

    Reads the root-published runtime map first (the relay service user
    cannot read the 0700 database directory), then falls back to a
    read-only DB query. Errors are logged and keep the last known map.
    """
    if not peer_port:
        return 0
    import time as _t
    now = _t.monotonic()
    if now - _SPEED_CACHE["at"] > 2.0:
        fresh = None
        error = None
        source = ""
        try:
            fresh = _read_runtime_speed_map()
            source = "map"
        except Exception as exc:
            error = exc
            source = "map"
        if fresh is None:
            try:
                fresh = _read_db_speed_map()
                source = "database"
                error = None
            except Exception as exc:
                error = exc
                source = "database"
        if error is not None:
            _log_speed_lookup_error(source, error)
        if fresh is None:
            fresh = _SPEED_CACHE["map"]  # keep last known on lookup failure
        _SPEED_CACHE["map"] = fresh
        _SPEED_CACHE["at"] = now
    return _SPEED_CACHE["map"].get(int(peer_port), 0)

class _TokenBucket:
    """One bucket per tunnel direction: full limit per connection."""
    __slots__ = ("rate", "tokens", "last", "peer_port")
    def __init__(self, kbps=0, peer_port=None):
        self.peer_port = peer_port
        self.rate = kbps * 1024.0 / 8.0  # bytes per second
        self.tokens = self.rate  # start with a 1-second burst allowance
        import time as _t
        self.last = _t.monotonic()
    def _refresh(self):
        # Account becomes known only after sshd authenticates and the
        # collector maps the port; re-read so the limit starts applying
        # to this live tunnel and edits take effect without reconnect.
        if self.peer_port:
            kbps = _speed_kbps_for_port(self.peer_port)
            new_rate = kbps * 1024.0 / 8.0
            if new_rate != self.rate:
                self.rate = new_rate
                self.tokens = min(self.tokens, self.rate) if self.rate else 0.0
    async def take(self, n):
        self._refresh()
        if self.rate <= 0:
            return
        import time as _t
        now = _t.monotonic()
        self.tokens = min(self.rate, self.tokens + (now - self.last) * self.rate)
        self.last = now
        if n > self.tokens:
            await asyncio.sleep((n - self.tokens) / self.rate)
            self.tokens = 0.0
            self.last = _t.monotonic()
        else:
            self.tokens -= n

def _load_payload_config():
    extra_verbs, allowed_hosts = [], []
    try:
        conf_path = Path(os.environ.get("DEIZZEN_CONFIG_PATH")
                         or "/etc/deizzen-stack/stack.conf")
        if conf_path.exists():
            for line in conf_path.read_text().splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip(); v = v.strip()
                if k == "PAYLOAD_EXTRA_VERBS" and v:
                    extra_verbs = [x.strip().upper().encode() + b" "
                                   for x in v.split(",") if x.strip()]
                elif k == "PAYLOAD_ALLOWED_HOSTS" and v:
                    allowed_hosts = [x.strip().lower()
                                     for x in v.split(",") if x.strip()]
    except Exception:
        pass
    return extra_verbs, allowed_hosts

def _verbs():
    extra, _ = _load_payload_config()
    return tuple(list(DEFAULT_VERBS) + list(extra))

def _allowed_hosts():
    _, allowed = _load_payload_config()
    return allowed

def _is_http(b):
    u = b[:CAP].upper()
    for v in _verbs():
        if u.startswith(v): return True
    return b"HTTP/" in u or b"UPGRADE:" in u

def _partial(b):
    u = b.upper()
    for v in _verbs():
        if v.startswith(u) and len(u) < len(v):
            return True
    return False

def _header_end(buf):
    i = buf.find(b"\r\n\r\n")
    if i >= 0:
        return buf[:i], buf[i+4:]
    j = buf.find(b"\n\n")
    if j >= 0:
        return buf[:j], buf[j+2:]
    return None, None

def _parse_header(header_bytes):
    out = {}
    for line in header_bytes.replace(b"\r\n", b"\n").split(b"\n")[1:]:
        if b":" in line:
            k, _, v = line.partition(b":")
            out[k.strip().lower().decode(errors="replace")] = v.strip().decode(errors="replace")
    return out

def _switch_response(headers):
    """101 response, used ONLY for real WebSocket upgrades (Upgrade: websocket)."""
    lines = [b"HTTP/1.1 101 Switching Protocols",
             b"Upgrade: websocket",
             b"Connection: Upgrade"]
    key = headers.get("sec-websocket-key", "").strip()
    if key:
        try:
            accept = base64.b64encode(
                hashlib.sha1((key + WS_MAGIC).encode()).digest()).decode()
            lines.append(b"Sec-WebSocket-Accept: " + accept.encode())
        except Exception:
            pass
    return b"\r\n".join(lines) + b"\r\n\r\n"

def _tunnel_response(headers):
    """200 response for CONNECT/GET-style tunnel payloads (HTTP Custom/Injector).

    These apps expect `HTTP/1.1 200 OK` followed immediately by the raw
    SSH stream. Sending 101 here makes them treat the handshake as
    failed, close, and retry — the 10-30s delay users see.

    Deliberately no Content-Length: this is not a finite HTTP body, it
    is an upgraded raw tunnel. `Content-Length: 0` makes strict parsers
    treat the response as complete/empty and close the socket right
    after the banner, again forcing a reconnect/retry delay.
    """
    lines = [b"HTTP/1.1 200 OK",
             b"Connection: keep-alive"]
    if headers.get("sec-websocket-key", "").strip():
        lines.append(b"Upgrade: websocket")
    return b"\r\n".join(lines) + b"\r\n\r\n"

def _is_websocket_upgrade(headers):
    return headers.get("upgrade", "").strip().lower() == "websocket"

def _is_chained_payload(header_bytes):
    """True for HTTP Custom chained CONNECT payloads (Payload 1 style).

    Payload 1 expands to TWO HTTP blocks on one connection: block 1
    `CONNECT host:GET HTTP/1.1`, then the app waits for
    `100 Continue` and sends block 2 (the GET/websocket upgrade).
    A relay that answers block 1 with the final 200 and forwards
    block 2 raw into sshd feeds sshd HTTP garbage (premature close);
    an app still waiting for its 100 stalls to timeout (connection
    lost, retry). Timing decides which failure shows — that is the
    intermittent delay. Detect the chain from the request line.
    """
    try:
        first = header_bytes.split(b"\n", 1)[0].strip().upper()
    except Exception:
        return False
    # Only the `:GET` authority form is chained. A plain
    # `CONNECT host:80` is single-block and must get its 200 at once.
    return b":GET " in first or first.endswith(b":GET")

CONTINUE_100 = b"HTTP/1.1 100 Continue\r\n\r\n"

def _is_extra_http_block(data):
    """True when bytes look like ANOTHER HTTP request block (not SSH).

    Chained-payload apps send a second HTTP block on the same socket.
    After the tunnel opens those bytes must be swallowed, never fed
    to sshd — one stray GET is enough for sshd to kill the session
    ('premature close'). SSH client bytes start with `SSH-2.0-`.
    """
    if not data:
        return False
    u = data[:CAP].upper()
    for v in _verbs():
        if u.startswith(v):
            return True
    return b"HTTP/" in u and not u.startswith(b"SSH-")

def _consume_until_ssh_banner_bytes(data):
    """Scan bytes, dropping leading HTTP blocks, return from SSH banner on."""
    buf = data or b""
    while buf:
        if buf.startswith(b"SSH-2.0-") or buf.startswith(b"SSH-1.99-"):
            return buf
        if _is_extra_http_block(buf[:CAP]):
            h_end = buf.find(b"\r\n\r\n")
            if h_end >= 0:
                buf = buf[h_end + 4:]
                continue
            # partial block: drop all (no SSH banner in partial HTTP)
            return b""
        # Not HTTP and not SSH banner: keep as-is (could be partial)
        return buf
    return b""

async def _consume_until_ssh_banner(reader, max_bytes=65536, timeout=5.0):
    """Read from client, discarding any leading HTTP blocks, until the
    real SSH identification banner (`SSH-2.0-` or `SSH-1.99-`) is found
    or max_bytes is consumed. Returns the banner + everything after it.
    If no SSH banner within max_bytes, returns b"" to force disconnect.
    """
    buf = b""
    while len(buf) < max_bytes:
        try:
            chunk = await asyncio.wait_for(reader.read(65536), timeout)
        except Exception:
            break
        if not chunk:
            break
        buf += chunk
        # Check if we have the SSH banner
        if buf.startswith(b"SSH-2.0-") or buf.startswith(b"SSH-1.99-"):
            return buf
        # Check if this looks like an HTTP block start
        if _is_extra_http_block(buf[:CAP]):
            # Drop this HTTP block and keep scanning
            # Find header end to discard the full block
            h_end = buf.find(b"\r\n\r\n")
            if h_end >= 0:
                buf = buf[h_end + 4:]  # past \r\n\r\n
                # Keep scanning for SSH banner
                continue
            # Partial block: wait for more data
            continue
    # No SSH banner found within limit: disconnect
    return b""

async def _swallow_extra_block(reader, first_chunk, timeout=1.0):
    """Consume one late HTTP block from the client; return SSH leftovers.

    Used after the tunnel response is sent: if the app still flushes a
    second payload block, read it (fragmentation-safe, bounded) and
    drop its headers, keeping only any non-HTTP bytes that followed.
    Returns b"" when nothing extra arrived in time.
    """
    pending = first_chunk or b""
    if not pending:
        try:
            pending = await asyncio.wait_for(reader.read(8192), timeout)
        except Exception:
            return b""
    if not pending:
        return b""
    if not _is_extra_http_block(pending):
        return pending
    # Grow until the block's header terminator (or a short stall).
    while _header_end(pending)[0] is None and len(pending) < CAP:
        try:
            more = await asyncio.wait_for(reader.read(8192), 0.5)
        except Exception:
            break
        if not more:
            break
        pending += more
    _h, rest = _header_end(pending)
    if _h is None:
        # Incomplete HTTP-looking bytes with no terminator: drop them
        # rather than poison sshd; a real SSH banner never starts
        # with an HTTP verb.
        return b""
    if rest and _is_extra_http_block(rest):
        return await _swallow_extra_block(reader, rest, timeout=0.5)
    return rest or b""

async def _relay(src, dst, counter=None, limiter=None):
    """Copy src -> dst until EOF, then half-close dst's write side.

    Half-close (not full close) is essential: when the client pauses
    during SSH key exchange, the reverse direction must stay alive.
    Cancelling both directions on first EOF caused the
    'Premature connection close' failures.

    When ``counter`` (a one-element list) is given, the exact bytes
    written to ``dst`` are added to it — one direction per _relay call.
    When ``limiter`` (a _TokenBucket for THIS tunnel/direction) is
    given, bytes are throttled to the account's per-connection speed.
    """
    try:
        while True:
            chunk = await src.read(65536)
            if not chunk:
                break
            if limiter is not None:
                await limiter.take(len(chunk))
            dst.write(chunk)
            await dst.drain()
            if counter is not None:
                counter[0] += len(chunk)
    except (ConnectionError, asyncio.CancelledError):
        pass
    except Exception:
        pass
    finally:
        try:
            if dst.can_write_eof():
                dst.write_eof()
        except Exception:
            pass

def _starts_http(data, verbs=None):
    """True when `data` STARTS with an HTTP request verb or `HTTP/`.

    Start-of-buffer only — never a substring search. A genuine SSH
    packet at a boundary starts with its 4-byte length (<= 35000, so
    first byte 0x00) and can never match an ASCII verb.
    """
    if not data:
        return False
    u = data[:CAP].upper()
    for v in (verbs if verbs is not None else _verbs()):
        if u.startswith(v):
            return True
    return u.startswith(b"HTTP/")

def _could_be_http_start(data, verbs=None):
    """True when `data` is a strict prefix of an HTTP verb/`HTTP/`.

    Used to buffer fragmented block starts (b"G", b"GE", b"GET")
    until the next chunk decides whether a block is really starting.
    """
    if not data:
        return False
    u = data.upper()
    for v in (verbs if verbs is not None else _verbs()):
        if v.startswith(u) and len(u) < len(v):
            return True
    return len(u) < 5 and b"HTTP/".startswith(u)

async def _relay_guarded(src, dst, counter=None, limiter=None):
    """Client->sshd pump that swallows stray HTTP payload blocks.

    Chained-payload apps (HTTP Custom Payload 1) may flush their
    second HTTP block at ANY moment during tunnel setup — before the
    SSH banner, between the banner and KEXINIT, or mid-handshake.
    The previous guard disarmed itself as soon as it saw the client
    banner, so a block arriving after the banner reached sshd raw:
    sshd read `GET ` (0x47455420 = 1195725856) as a packet length,
    killed the session ("Bad packet length"), and the app reported
    connection lost and retried — forever. That is the users'
    freeze-after-KEX symptom (reproduced against a real sshd).

    This guard tracks SSH packet boundaries and swallows stray HTTP
    blocks at those boundaries, from the banner until NEWKEYS:
      * Banner phase: forward the client's `SSH-...` line, dropping
        any complete HTTP blocks before it (fragmentation-safe: a
        partial block is buffered whole until its terminator).
      * Packet phase: at every packet boundary, if the upcoming
        bytes START an HTTP block, swallow it whole and re-check.
        Genuine SSH packets can never match: their first four bytes
        are a length <= 35000 (00 00 88 B8 max), while an HTTP block
        starts with an ASCII verb. The check is start-of-buffer
        only (never substring), and packet payloads are forwarded
        byte-for-byte, so `GET /` or `HTTP/` inside packet data is
        never mistaken for a stray block.
      * Disarm at SSH_MSG_NEWKEYS (msg 21): after NEWKEYS the
        negotiated cipher (e.g. chacha20-poly1305) encrypts the
        packet length field itself, so boundaries become invisible
        — verified by capturing a real OpenSSH handshake. Payload
        blocks are flushed at tunnel-setup time, long before auth,
        so guarding through NEWKEYS covers every real arrival; from
        NEWKEYS onward the pump forwards raw, byte-for-byte.
    WebSocket tunnels never use this guard (known-good 101 path
    stays raw).
    """
    verbs = _verbs()
    buf = b""
    banner_done = False
    want = None  # bytes remaining in the current SSH packet (incl. length)
    armed = True  # False once NEWKEYS passed: raw forwarding

    async def _forward(data):
        if limiter is not None and data:
            await limiter.take(len(data))
        dst.write(data)
        await dst.drain()
        if counter is not None:
            counter[0] += len(data)

    try:
        while True:
            if armed:
                # Pre-NEWKEYS deadline: a bad/stalled client must not
                # hold the connection (and its backend slot) open.
                # Once disarmed at NEWKEYS the session runs free —
                # long-lived SSH sessions are legitimate by then.
                try:
                    chunk = await asyncio.wait_for(src.read(65536), 20.0)
                except asyncio.TimeoutError:
                    break
            else:
                chunk = await src.read(65536)
            if not chunk:
                break
            if not armed:
                await _forward(chunk)
                continue
            buf += chunk
            while buf:
                if want is not None:
                    # Inside an SSH packet: forward verbatim.
                    take = buf[:want]
                    await _forward(take)
                    buf = buf[len(take):]
                    want -= len(take)
                    if want == 0:
                        want = None
                        if not armed and buf:
                            await _forward(buf)
                            buf = b""
                    continue
                if not banner_done:
                    if _starts_http(buf, verbs):
                        _h, rest = _header_end(buf)
                        if _h is None:
                            if len(buf) >= CAP:
                                buf = b""  # oversized garbage: drop, stay armed
                                continue
                            break  # partial block: wait for fragments
                        buf = rest or b""
                        continue
                    if _could_be_http_start(buf, verbs):
                        break  # undecidable prefix: wait for more bytes
                    nl = buf.find(b"\n")
                    if nl < 0:
                        # Banner fragment (e.g. split `SS|H-2.0-...`):
                        # forward as-is; sshd buffers partial lines.
                        await _forward(buf)
                        buf = b""
                        continue
                    await _forward(buf[:nl + 1])
                    buf = buf[nl + 1:]
                    banner_done = True
                    continue
                # Packet boundary: swallow stray HTTP blocks first.
                if _starts_http(buf, verbs):
                    _h, rest = _header_end(buf)
                    if _h is None:
                        if len(buf) >= CAP:
                            buf = b""
                            continue
                        break  # partial block: wait for fragments
                    buf = rest or b""
                    continue
                if _could_be_http_start(buf, verbs):
                    break  # split verb start: wait until decidable
                if len(buf) < 4:
                    break  # need the full length prefix
                plen = int.from_bytes(buf[:4], "big")
                if plen == 0 or plen > 35000:
                    # Not a plausible SSH packet start (lost sync):
                    # drop one byte and resync at the next candidate.
                    buf = buf[1:]
                    continue
                # Peek the message type (offset 5: len+padlen) once
                # available: SSH_MSG_NEWKEYS (21) ends the plaintext
                # handshake — after it, lengths are encrypted.
                if plen >= 2 and len(buf) >= 6 and buf[5] == 21:
                    armed = False
                    await _forward(buf)
                    buf = b""
                    want = None
                    break
                want = 4 + plen
        # EOF: flush any remainder that is not a stray HTTP block.
        if buf:
            if want is not None or not armed:
                await _forward(buf)
            elif banner_done:
                if not _starts_http(buf, verbs):
                    await _forward(buf)
            elif not _starts_http(buf, verbs):
                await _forward(buf)
    except (ConnectionError, asyncio.CancelledError):
        pass
    except Exception:
        pass
    finally:
        try:
            if dst.can_write_eof():
                dst.write_eof()
        except Exception:
            pass


def _looks_partial_http(data):
    """True when `data` could still grow into an HTTP request line."""
    if not data:
        return False
    u = data.upper()
    for v in _verbs():
        if v.startswith(u) or u.startswith(v):
            return True
    return b"HTTP/" in u or b"UPGRADE:" in u

async def _pump(cr, cw, br, bw, counters=None, peer_port=None):
    """Run both directions independently until BOTH finish."""
    up = counters[0] if counters else None
    down = counters[1] if counters else None
    # One bucket per direction PER TUNNEL: the full account speed limit
    # applies to this connection alone, in both directions.
    lim_up = _TokenBucket(peer_port=peer_port)
    lim_down = _TokenBucket(peer_port=peer_port)
    t1 = asyncio.create_task(_relay(cr, bw, up, lim_up))
    t2 = asyncio.create_task(_relay(br, cw, down, lim_down))
    try:
        await asyncio.gather(t1, t2, return_exceptions=True)
    finally:
        for t in (t1, t2):
            if not t.done(): t.cancel()

async def _pump_guarded(cr, cw, br, bw, counters=None, peer_port=None):
    """Both directions, with the client->sshd side HTTP-guarded."""
    up = counters[0] if counters else None
    lim_up = _TokenBucket(peer_port=peer_port)
    lim_down = _TokenBucket(peer_port=peer_port)
    t1 = asyncio.create_task(_relay_guarded(cr, bw, up, lim_up))
    t2 = asyncio.create_task(_relay(br, cw, counters[1] if counters else None, lim_down))
    try:
        await asyncio.gather(t1, t2, return_exceptions=True)
    finally:
        for t in (t1, t2):
            if not t.done(): t.cancel()

class _ClientFilter:
    """Wrap a client reader so only bytes from the real SSH banner on
    are yielded. Leading HTTP blocks (any verb, any number, split across
    writes) are consumed and discarded. Bounded so a banner-less client
    cannot buffer forever.
    """
    def __init__(self, reader, prefix=b""):
        self.reader = reader
        self.buf = prefix or b""
        self.found = False
        self.closed = False
        self.cap = 65536

    async def read(self, n=65536):
        if self.closed:
            return b""
        while not self.found:
            if self.buf.startswith(b"SSH-2.0-") or self.buf.startswith(b"SSH-1.99-"):
                self.found = True
                break
            if _is_extra_http_block(self.buf[:CAP]):
                h_end = self.buf.find(b"\r\n\r\n")
                if h_end >= 0:
                    self.buf = self.buf[h_end + 4:]
                    continue
                # partial HTTP block: read more
            elif not _looks_partial_http(self.buf):
                # Not an HTTP block (and not a partial one): forward as-is.
                self.found = True
                break
            if len(self.buf) >= self.cap:
                self.closed = True
                return b""
            try:
                chunk = await asyncio.wait_for(self.reader.read(65536), 5.0)
            except Exception:
                self.closed = True
                return b""
            if not chunk:
                self.closed = True
                return b""
            self.buf += chunk
        if self.closed:
            return b""
        if not self.found:
            self.closed = True
            return b""
        if self.buf:
            out = self.buf[:n]
            self.buf = self.buf[n:]
            return out
        try:
            return await self.reader.read(n)
        except Exception:
            self.closed = True
            return b""

async def _handle(cr, cw, th, tp):
    bw = None
    _t0 = None
    _peer = "?"
    _verb = "raw"
    _stage = "accept"
    try:
        import time as _time
        _t0 = _time.monotonic()
        try:
            _peer = str(cw.get_extra_info("peername"))
        except Exception:
            pass
        # Low-latency handshake: small SSH banners/key exchanges must
        # not wait on Nagle or delayed ACKs.
        for w in (cw,):
            try:
                sock = w.get_extra_info("socket")
                if sock is not None:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except Exception:
                pass
        try:
            buf = await asyncio.wait_for(cr.read(8192), 5.0)
        except asyncio.TimeoutError:
            return
        if not buf: return
        while _partial(buf):
            if len(buf) >= CAP: return
            try:
                more = await asyncio.wait_for(cr.read(8192), 5.0)
            except asyncio.TimeoutError:
                return
            if not more: return
            buf += more
        http = _is_http(buf)
        _stage = "headers"
        extra = b""
        headers = {}
        if http:
            header_bytes, extra = _header_end(buf)
            while header_bytes is None:
                if len(buf) >= CAP: return
                try:
                    more = await asyncio.wait_for(cr.read(8192), 5.0)
                except asyncio.TimeoutError:
                    return
                if not more: return
                buf += more
                header_bytes, extra = _header_end(buf)
            headers = _parse_header(header_bytes)
            try:
                _verb = header_bytes.split(b"\n", 1)[0].split()[0].decode(errors="replace")
            except Exception:
                pass
            allowed = _allowed_hosts()
            if allowed:
                host = headers.get("host", "").split(":")[0].lower()
                if host and host not in allowed:
                    log.warning("rejected host %s (not in allowlist)", host)
                    cw.write(FORBIDDEN); await cw.drain()
                    return
            # Universal payload handling — one relay behaviour that
            # satisfies every tunnel app (HTTP Custom, HTTP Injector,
            # NetMod) without per-app trials:
            #  * WebSocket upgrades get 101 immediately (Payload 2 style).
            #  * Everything else gets the final 200 + SSH banner FIRST.
            #    Real apps accept 200 as "tunnel open" (their logs show
            #    `HTTP/1.1 200 OK` then the banner); a leading
            #    `100 Continue` is rejected/retried by strict parsers.
            #  * Extra HTTP blocks already buffered in `extra` (chained
            #    payloads sent in one write) are consumed here.
            #  * Extra blocks arriving LATER are swallowed right after
            #    the response below — never forwarded into sshd.
            _stage = "chained-check"
            if extra and _is_chained_payload(header_bytes):
                _h2, extra2 = _header_end(extra)
                if _h2 is not None:
                    extra = extra2
                elif _is_extra_http_block(extra):
                    extra = b""
            elif extra and _is_extra_http_block(extra):
                _h2, extra2 = _header_end(extra)
                if _h2 is not None:
                    extra = extra2
        try:
            _stage = "backend-connect"
            br, bw = await asyncio.wait_for(asyncio.open_connection(th, tp), 5.0)
        except Exception:
            if http:
                cw.write(BAD); await cw.drain()
            return
        try:
            sock = bw.get_extra_info("socket")
            if sock is not None:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        # Pre-read the SSH banner before answering. Tunnel apps measure
        # the connection from the 200 response: if the banner arrives in
        # a later packet (or after an sshd stall), strict apps time out,
        # report "premature close / connection lost", and retry — the
        # intermittent 10-30s delay. Flushing 200 + banner in ONE write
        # makes the banner visible the instant the tunnel opens. The
        # wait is capped: a dead sshd must fail fast with 502, not hang.
        _stage = "banner"
        banner = b""
        if http and not _is_websocket_upgrade(headers):
            try:
                banner = await asyncio.wait_for(br.read(4096), 3.0)
            except Exception:
                banner = b""
            if not banner:
                cw.write(BAD); await cw.drain()
                return
        if http:
            _stage = "respond"
            if _is_websocket_upgrade(headers):
                cw.write(_switch_response(headers))
            else:
                cw.write(_tunnel_response(headers) + banner)
            await cw.drain()
            # Do not forward `extra` to sshd here. It may contain
            # stray HTTP blocks ahead of the real SSH banner; the client
            # filter below discards them and forwards only SSH bytes.
            client_filter = _ClientFilter(cr, extra)
        else:
            bw.write(buf); await bw.drain()
        _stage = "pump"
        if _t0 is not None:
            import time as _time2
            log.info("tunnel open peer=%s verb=%s handshake_ms=%d ws=%s",
                     _peer, _verb, int((_time2.monotonic() - _t0) * 1000),
                     _is_websocket_upgrade(headers) if http else False)
        # Exact per-tunnel byte counters for the accounting ledger.
        _counters = [[0], [0]]
        _backend_port = _backend_peer_port(bw)
        # Non-WebSocket tunnels use the HTTP-guarded pump so a late
        # second payload block can never poison sshd, whenever it
        # arrives. WebSocket tunnels keep the plain raw pump.
        if http:
            src = client_filter
            if _is_websocket_upgrade(headers):
                await _pump(src, cw, br, bw, _counters, _backend_port)
            else:
                await _pump_guarded(src, cw, br, bw, _counters, _backend_port)
        else:
            await _pump(cr, cw, br, bw, _counters, _backend_port)
        _ledger_record(_backend_port, _counters[0][0], _counters[1][0])
    except (ConnectionError, asyncio.CancelledError):
        pass
    except Exception:
        log.exception("handler error")
    finally:
        if _t0 is not None:
            import time as _time3
            log.info("conn end peer=%s verb=%s last_stage=%s total_ms=%d",
                     _peer, _verb, _stage, int((_time3.monotonic() - _t0) * 1000))
        for w in (bw, cw):
            if w is not None and not w.is_closing():
                w.close()
                try: await w.wait_closed()
                except Exception: pass

async def _serve(host, port, th, tp):
    async def on_c(r, w):
        await _handle(r, w, th, tp)
    # Dual-stack: phones on IPv6 networks must not stall on a dead
    # family. `0.0.0.0` alone serves IPv4 only; also bind `::` when the
    # host allows it (falls back gracefully where IPv6 is disabled).
    # Each family gets its own server object, all served together —
    # no private socket-list merging.
    hosts = [host]
    if host in ("0.0.0.0", ""):
        hosts = ["0.0.0.0", "::"]
    servers = []
    last_err = None
    for h in hosts:
        try:
            servers.append(await asyncio.start_server(on_c, h, port, limit=CAP + 1))
        except Exception as exc:
            last_err = exc
    if not servers:
        raise last_err
    addrs = ", ".join(str(s.getsockname()) for srv in servers for s in (srv.sockets or []))
    log.info("listening %s -> %s:%d", addrs, th, tp)
    try:
        await asyncio.gather(*(srv.serve_forever() for srv in servers))
    finally:
        for srv in servers:
            srv.close()
        for srv in servers:
            try:
                await srv.wait_closed()
            except Exception:
                pass

def main():
    p = argparse.ArgumentParser(description="Deizzen Stack SSH-over-HTTP relay")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=80)
    p.add_argument("--target-host", default="127.0.0.1")
    p.add_argument("--target-port", type=int, default=22)
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(_serve(a.host, a.port, a.target_host, a.target_port))
    except KeyboardInterrupt:
        log.info("shutdown")

if __name__ == "__main__":
    main()
