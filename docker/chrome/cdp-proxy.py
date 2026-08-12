#!/usr/bin/env python3
"""CDP proxy: 0.0.0.0:9222 -> 127.0.0.1:19223 with Host header rewrite.

Chrome M113+ CDP rejects Host headers that are not an IP or localhost.
This proxy rewrites the Host header to 127.0.0.1:19223 so containers on
the Docker network can reach Chrome CDP via hostname (e.g. http://chrome:9222).

Chrome binds CDP to 127.0.0.1:19223 (internal); cdp-fwd.py exposes the raw
CDP port as 9223 for external debug tooling. Port 9223 cannot be shared by
both: Linux forbids a wildcard bind that overlaps a bound concrete address.

Handles both regular HTTP and WebSocket upgrade connections.
"""

import asyncio
import sys

LISTEN_HOST = "0.0.0.0"
LISTEN_PORT = 9222
TARGET_HOST = "127.0.0.1"
TARGET_PORT = 19223


async def relay_websocket(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
    upstream_reader: asyncio.StreamReader, upstream_writer: asyncio.StreamWriter,
) -> None:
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


async def handle_connection(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
) -> None:
    try:
        request_head = bytearray()
        is_websocket = False
        host_rewritten = False

        while True:
            line = await reader.readline()
            if not line:
                writer.close()
                return
            request_head.extend(line)

            decoded = line.decode("latin-1", errors="replace")
            lower = decoded.lower()

            if lower.startswith("host:") and not host_rewritten:
                request_head = request_head[:len(request_head) - len(line)]
                new_host = f"Host: {TARGET_HOST}:{TARGET_PORT}\r\n"
                request_head.extend(new_host.encode("ascii"))
                host_rewritten = True
            elif lower.startswith("upgrade:") and "websocket" in lower:
                is_websocket = True
            elif decoded in ("\r\n", "\n"):
                break

        try:
            upstream_reader, upstream_writer = await asyncio.wait_for(
                asyncio.open_connection(TARGET_HOST, TARGET_PORT),
                timeout=5,
            )
        except (OSError, asyncio.TimeoutError):
            writer.close()
            return

        upstream_writer.write(bytes(request_head))
        await upstream_writer.drain()

        if is_websocket:
            try:
                response_head = bytearray()
                line = await asyncio.wait_for(upstream_reader.readline(), timeout=5)
                response_head.extend(line)
                while True:
                    line = await asyncio.wait_for(upstream_reader.readline(), timeout=5)
                    response_head.extend(line)
                    if line in (b"\r\n", b"\n"):
                        break
                writer.write(bytes(response_head))
                await writer.drain()
                await relay_websocket(reader, writer, upstream_reader, upstream_writer)
            except (asyncio.TimeoutError, OSError):
                pass
            finally:
                try:
                    writer.close()
                except OSError:
                    pass
                try:
                    upstream_writer.close()
                except OSError:
                    pass
        else:
            try:
                while True:
                    data = await asyncio.wait_for(
                        upstream_reader.read(65536), timeout=30,
                    )
                    if not data:
                        break
                    writer.write(data)
                    await writer.drain()
            except (asyncio.TimeoutError, OSError):
                pass
            finally:
                try:
                    writer.close()
                except OSError:
                    pass
                try:
                    upstream_writer.close()
                except OSError:
                    pass
    except (ConnectionResetError, BrokenPipeError, OSError):
        pass
    finally:
        try:
            writer.close()
        except OSError:
            pass


async def main() -> None:
    server = await asyncio.start_server(handle_connection, LISTEN_HOST, LISTEN_PORT)
    addrs = ", ".join(str(s.getsockname()) for s in server.sockets)
    print(f"cdp-proxy listening on {addrs} -> {TARGET_HOST}:{TARGET_PORT}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
