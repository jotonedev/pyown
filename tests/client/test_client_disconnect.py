import asyncio
import unittest

from pyown.client import Client, SessionType


async def _start_handshake_server(
    *,
    session_expected: bytes = b"*99*1##",
    close_during_handshake: bool = False,
) -> tuple[asyncio.Server, int, asyncio.Event, asyncio.Event]:
    """Start a loopback TCP server speaking the OpenWebNet no-auth handshake.

    Returns:
        Tuple of (server, port, handshake_done_event, allow_close_event).
    """
    handshake_done = asyncio.Event()
    allow_close = asyncio.Event()

    async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            # Initial server ACK
            writer.write(b"*#*1##")
            await writer.drain()

            # Read client session type
            data = await reader.readuntil(b"##")
            assert data == session_expected

            if close_during_handshake:
                writer.close()
                await writer.wait_closed()
                return

            # No-auth ACK
            writer.write(b"*#*1##")
            await writer.drain()
            handshake_done.set()

            await allow_close.wait()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            if not writer.is_closing():
                writer.close()
                await writer.wait_closed()

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port, handshake_done, allow_close


class ClientDisconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_client_loop_exits_on_remote_eof(self):
        server, port, handshake_done, allow_close = await _start_handshake_server()
        try:
            client = Client("127.0.0.1", port, "12345", SessionType.EventSession)
            await client.start()
            await asyncio.wait_for(handshake_done.wait(), timeout=1.5)

            loop_task = asyncio.create_task(client.loop())
            await asyncio.sleep(0.1)

            allow_close.set()

            await asyncio.wait_for(client._on_connection_end, timeout=1.5)
            await asyncio.wait_for(loop_task, timeout=1.5)
        finally:
            server.close()
            await server.wait_closed()

    async def test_client_loop_exits_on_remote_exception(self):
        server, port, handshake_done, allow_close = await _start_handshake_server()
        try:
            client = Client("127.0.0.1", port, "12345", SessionType.EventSession)
            await client.start()
            await asyncio.wait_for(handshake_done.wait(), timeout=1.5)

            loop_task = asyncio.create_task(client.loop())
            await asyncio.sleep(0.1)

            exc = ConnectionResetError("connection reset by peer")
            assert client._protocol is not None
            client._protocol.connection_lost(exc)
            allow_close.set()

            await asyncio.wait_for(loop_task, timeout=1.5)
            self.assertIs(client._on_connection_end.exception(), exc)
            await client.close()
        finally:
            server.close()
            await server.wait_closed()

    async def test_client_loop_exits_on_local_close(self):
        server, port, handshake_done, allow_close = await _start_handshake_server()
        try:
            client = Client("127.0.0.1", port, "12345", SessionType.EventSession)
            await client.start()
            await asyncio.wait_for(handshake_done.wait(), timeout=1.5)

            loop_task = asyncio.create_task(client.loop())
            await asyncio.sleep(0.1)

            await client.close()
            await asyncio.wait_for(loop_task, timeout=1.5)
            allow_close.set()
        finally:
            server.close()
            await server.wait_closed()

    async def test_read_message_raises_immediately_on_remote_disconnect(self):
        server, port, handshake_done, allow_close = await _start_handshake_server(
            session_expected=b"*99*9##"
        )
        try:
            client = Client("127.0.0.1", port, "12345", SessionType.CommandSession)
            await client.start()
            await asyncio.wait_for(handshake_done.wait(), timeout=1.5)

            read_task = asyncio.create_task(client.read_message(timeout=5))
            await asyncio.sleep(0.05)

            allow_close.set()

            with self.assertRaises(ConnectionError):
                await asyncio.wait_for(read_task, timeout=1.0)

            await client.close()
        finally:
            server.close()
            await server.wait_closed()

    async def test_start_raises_connection_error_immediately_on_handshake_disconnect(self):
        server, port, _, _ = await _start_handshake_server(
            session_expected=b"*99*9##",
            close_during_handshake=True,
        )
        try:
            client = Client("127.0.0.1", port, "12345", SessionType.CommandSession)
            with self.assertRaises(ConnectionError):
                await asyncio.wait_for(client.start(), timeout=1.0)
            await client.close()
        finally:
            server.close()
            await server.wait_closed()
