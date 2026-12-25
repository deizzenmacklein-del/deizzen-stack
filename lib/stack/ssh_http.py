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

async def _relay(src, dst):
    """Copy src -> dst until EOF, then half-close dst's write side.

    Half-close (not full close) is essential: when the client pauses
    during SSH key exchange, the reverse direction must stay alive.
    Cancelling both directions on first EOF caused the
    'Premature connection close' failures.
    """
    try:
        while True:
            chunk = await src.read(65536)
            if not chunk:
                break
            dst.write(chunk)
            await dst.drain()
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

async def _relay_guarded(src, dst):
    """Client->sshd pump that swallows stray HTTP payload blocks.

    Chained-payload apps may flush a second HTTP block at ANY time
    after our response (mobile RTTs make any fixed wait window wrong).
    Until the client's first real SSH bytes (`SSH-2.0-...`) are seen,
    HTTP-looking chunks are consumed instead of forwarded — one stray
    GET is enough for sshd to kill the session. Once genuine SSH data
    flows, this becomes a plain copy. WebSocket tunnels never use
    this guard, so the known-good 101 path stays byte-for-byte raw.
    Incoming bytes are buffered until decidable: a complete HTTP
    block is dropped whole (fragmentation-safe), while anything
    starting with `SSH-` (or undecidable short prefixes that grow
    into it) is forwarded untouched.
    """
    seen_ssh = False
    pending = b""
    try:
        while True:
            chunk = await src.read(65536)
            if not chunk:
                break
            if seen_ssh:
                dst.write(chunk)
                await dst.drain()
                continue
            data = pending + chunk
            pending = b""
            # Consume every complete leading HTTP block in `data`.
            while data and _is_extra_http_block(data):
                _h, rest = _header_end(data)
                if _h is None:
                    break  # incomplete block: wait for more fragments
                data = rest or b""
            if not data:
                continue
            if _is_extra_http_block(data):
                # Partial HTTP block (no terminator yet): buffer it
                # whole instead of leaking a tail into sshd. Bounded
                # by CAP; anything larger is dropped, never forwarded.
                if len(data) >= CAP:
                    continue
                pending = data
                continue
            if data.startswith(b"SSH-") or not _looks_partial_http(data):
                seen_ssh = True
                dst.write(data)
                await dst.drain()
                continue
            # Short undecidable prefix (e.g. b"SS", b"GET" split across
            # packets): buffer until the next chunk decides it.
            if len(data) < 16:
                pending = data
                continue
            seen_ssh = True
            dst.write(data)
            await dst.drain()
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

async def _pump(cr, cw, br, bw):
    """Run both directions independently until BOTH finish."""
    t1 = asyncio.create_task(_relay(cr, bw))
    t2 = asyncio.create_task(_relay(br, cw))
    try:
        await asyncio.gather(t1, t2, return_exceptions=True)
    finally:
        for t in (t1, t2):
            if not t.done(): t.cancel()

async def _pump_guarded(cr, cw, br, bw):
    """Both directions, with the client->sshd side HTTP-guarded."""
    t1 = asyncio.create_task(_relay_guarded(cr, bw))
    t2 = asyncio.create_task(_relay(br, cw))
    try:
        await asyncio.gather(t1, t2, return_exceptions=True)
    finally:
        for t in (t1, t2):
            if not t.done(): t.cancel()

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
            if extra:
                bw.write(extra); await bw.drain()
        else:
            bw.write(buf); await bw.drain()
        _stage = "pump"
        if _t0 is not None:
            import time as _time2
            log.info("tunnel open peer=%s verb=%s handshake_ms=%d ws=%s",
                     _peer, _verb, int((_time2.monotonic() - _t0) * 1000),
                     _is_websocket_upgrade(headers) if http else False)
        # Non-WebSocket tunnels use the HTTP-guarded pump so a late
        # second payload block can never poison sshd, whenever it
        # arrives. WebSocket tunnels keep the plain raw pump.
        if http and not _is_websocket_upgrade(headers):
            await _pump_guarded(cr, cw, br, bw)
        else:
            await _pump(cr, cw, br, bw)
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
    hosts = [host]
    if host in ("0.0.0.0", ""):
        hosts = ["0.0.0.0", "::"]
    srv = None
    last_err = None
    for h in hosts:
        try:
            srv = await asyncio.start_server(on_c, h, port, limit=CAP + 1)
            break
        except Exception as exc:
            last_err = exc
            srv = None
    if srv is None:
        raise last_err
    # Best effort: also listen on the other family if available.
    for h in hosts:
        if srv is not None:
            try:
                addrs = {s.getsockname()[0] for s in srv.sockets or []}
                if h not in addrs and not (h == "::" and "0.0.0.0" in addrs and len(addrs) > 1):
                    extra_srv = await asyncio.start_server(on_c, h, port, limit=CAP + 1)
                    # Merge sockets so wait_closed/close cover both.
                    srv._sockets = list(srv.sockets or []) + list(extra_srv.sockets or [])
            except Exception:
                pass
    addrs = ", ".join(str(s.getsockname()) for s in srv.sockets or [])
    log.info("listening %s -> %s:%d", addrs, th, tp)
    async with srv:
        await srv.serve_forever()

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
