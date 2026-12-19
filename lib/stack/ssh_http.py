#!/usr/bin/env python3
"""Deizzen Stack Deizzen SSH-HTTP service."""
import argparse, asyncio, logging

SWITCH = (b"HTTP/1.1 101 Switching Protocols\r\n"
          b"Upgrade: websocket\r\n"
          b"Connection: Upgrade\r\n\r\n")
BAD = b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n"
VERBS = (b"CONNECT ", b"GET ", b"POST ", b"HEAD ", b"PUT ",
         b"DELETE ", b"OPTIONS ", b"PATCH ", b"TRACE ")
CAP = 16384

log = logging.getLogger("deizzen.ssh_http")

def _is_http(b):
    u = b[:CAP].upper()
    return any(u.startswith(v) for v in VERBS) or b"HTTP/" in u or b"UPGRADE:" in u

def _partial(b):
    u = b.upper()
    return any(v.startswith(u) for v in VERBS if len(u) < len(v))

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
        if http:
            while b"\r\n\r\n" not in buf:
                if len(buf) >= CAP: return
                try:
                    more = await asyncio.wait_for(cr.read(8192), 8.0)
                except asyncio.TimeoutError:
                    return
                if not more: return
                buf += more
            _, _, extra = buf.partition(b"\r\n\r\n")
        try:
            br, bw = await asyncio.wait_for(
                asyncio.open_connection(th, tp), 5.0)
        except Exception:
            if http:
                cw.write(BAD); await cw.drain()
            return
        if http:
            cw.write(SWITCH); await cw.drain()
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
    p = argparse.ArgumentParser(description="Deizzen Stack Deizzen SSH-HTTP service")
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
