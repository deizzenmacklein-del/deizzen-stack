#!/usr/bin/env python3
"""Deizzen Stack SSH-over-HTTP relay with flexible payload support."""
import argparse, asyncio, base64, hashlib, logging, os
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

async def _relay(src, dst):
    try:
        while True:
            chunk = await src.read(65536)
            if not chunk: return
            dst.write(chunk)
            await dst.drain()
    except Exception:
        pass

async def _pump(cr, cw, br, bw):
    ts = [asyncio.create_task(_relay(cr, bw)),
          asyncio.create_task(_relay(br, cw))]
    try:
        done, pending = await asyncio.wait(ts, return_when=asyncio.FIRST_COMPLETED)
        for t in pending: t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    finally:
        for t in ts:
            if not t.done(): t.cancel()

async def _handle(cr, cw, th, tp):
    bw = None
    try:
        try:
            buf = await asyncio.wait_for(cr.read(8192), 8.0)
        except asyncio.TimeoutError:
            return
        if not buf: return
        while _partial(buf):
            if len(buf) >= CAP: return
            try:
                more = await asyncio.wait_for(cr.read(8192), 8.0)
            except asyncio.TimeoutError:
                return
            if not more: return
            buf += more
        http = _is_http(buf)
        extra = b""
        headers = {}
        if http:
            header_bytes, extra = _header_end(buf)
            while header_bytes is None:
                if len(buf) >= CAP: return
                try:
                    more = await asyncio.wait_for(cr.read(8192), 8.0)
                except asyncio.TimeoutError:
                    return
                if not more: return
                buf += more
                header_bytes, extra = _header_end(buf)
            headers = _parse_header(header_bytes)
            allowed = _allowed_hosts()
            if allowed:
                host = headers.get("host", "").split(":")[0].lower()
                if host and host not in allowed:
                    log.warning("rejected host %s (not in allowlist)", host)
                    cw.write(FORBIDDEN); await cw.drain()
                    return
        try:
            br, bw = await asyncio.wait_for(asyncio.open_connection(th, tp), 5.0)
        except Exception:
            if http:
                cw.write(BAD); await cw.drain()
            return
        if http:
            cw.write(_switch_response(headers)); await cw.drain()
            if extra:
                bw.write(extra); await bw.drain()
        else:
            bw.write(buf); await bw.drain()
        await _pump(cr, cw, br, bw)
    except (ConnectionError, asyncio.CancelledError):
        pass
    except Exception:
        log.exception("handler error")
    finally:
        for w in (bw, cw):
            if w is not None and not w.is_closing():
                w.close()
                try: await w.wait_closed()
                except Exception: pass

async def _serve(host, port, th, tp):
    async def on_c(r, w):
        await _handle(r, w, th, tp)
    srv = await asyncio.start_server(on_c, host, port, limit=CAP + 1)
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
