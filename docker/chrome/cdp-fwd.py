#!/usr/bin/env python3
"""CDP forwarder: 0.0.0.0:9223 -> 127.0.0.1:19223 (Chrome CDP WebSocket).

Chrome binds its CDP endpoint to container loopback (127.0.0.1:19223), so
docker -p port mappings cannot reach it. cdp-proxy.py (port 9222) handles
the HTTP+WebSocket path with Host header rewrite for Chrome M113+; this
relay exposes the raw CDP port (9223) as a plain TCP pipe for tooling
that connects to ws://host:9223 directly (e.g. Chrome DevTools, debug
clients). It mirrors the loopback-only port to all interfaces without
touching the byte stream.

Port 9223 is kept exclusively for this relay: Chrome must not listen on
the same port (Linux forbids a wildcard bind overlapping a bound address).

Usage: cdp-fwd.py [LISTEN_PORT [TARGET_PORT [LISTEN_HOST]]]
"""

import asyncio
import sys

LISTEN_HOST = "0.0.0.0"
LISTEN_PORT = 9223
TARGET_HOST = "127.0.0.1"
TARGET_PORT = 19223


async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await src.read(65536)
            if not data:
                break
            dst.write(data)
            await dst.drain()
    except (ConnectionResetError, BrokenPipeError, OSError):
        pass
    finally:
        try:
            dst.close()
        except OSError:
            pass


async def handle_connection(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
) -> None:
    try:
        upstream_reader, upstream_writer = await asyncio.open_connection(
            TARGET_HOST, TARGET_PORT,
        )
    except OSError:
        writer.transport.abort()  # release fd immediately (asyncio close is deferred)
        return

    t1 = asyncio.create_task(pipe(reader, upstream_writer))
    t2 = asyncio.create_task(pipe(upstream_reader, writer))
    done, _ = await asyncio.wait([t1, t2], return_when=asyncio.FIRST_COMPLETED)
    for t in [t1, t2]:
        if not t.done():
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass


async def main() -> None:
    listen_port = int(sys.argv[1]) if len(sys.argv) > 1 else LISTEN_PORT
    target_port = int(sys.argv[2]) if len(sys.argv) > 2 else TARGET_PORT
    listen_host = sys.argv[3] if len(sys.argv) > 3 else LISTEN_HOST
    server = await asyncio.start_server(
        handle_connection, listen_host, listen_port,
    )
    addrs = ", ".join(str(s.getsockname()) for s in server.sockets)
    print(
        f"cdp-fwd listening on {addrs} -> {TARGET_HOST}:{target_port}",
        flush=True,
    )
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
