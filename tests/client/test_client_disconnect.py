import asyncio
import unittest
from unittest.mock import MagicMock, patch

from pyown.client import Client, SessionType
from pyown.exceptions import InvalidAuthentication, InvalidSession
from pyown.messages import ACK
from pyown.protocol import OWNProtocol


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


class ClientFailedStartCleanupTests(unittest.IsolatedAsyncioTestCase):
    async def _assert_session_closed(
        self,
        client: Client,
        transport: asyncio.Transport,
        *,
        check_loop: bool = False,
    ) -> None:
        self.assertIsNone(client._transport)
        self.assertIsNone(client._protocol)
        self.assertTrue(transport.is_closing())

        if client.is_cmd_session():
            with self.assertRaises(InvalidSession):
                await client.send_message(ACK())
        else:
            with self.assertRaises(InvalidSession):
                await client.send_message(ACK(), force=True)

        with self.assertRaises(InvalidSession):
            await client.read_message(timeout=1)

        if check_loop:
            with self.assertRaises(InvalidSession):
                await client.loop()

    async def _start_capturing_transport(
        self, client: Client
    ) -> tuple[list[asyncio.Transport], asyncio.AbstractEventLoop]:
        loop = asyncio.get_running_loop()
        orig_create_connection = loop.create_connection
        transports: list[asyncio.Transport] = []

        async def tracking_create_connection(*args, **kwargs):
            transport, protocol = await orig_create_connection(*args, **kwargs)
            transports.append(transport)
            return transport, protocol

        self._patcher = patch.object(
            loop, "create_connection", side_effect=tracking_create_connection
        )
        self._patcher.start()
        return transports, loop

    def tearDown(self) -> None:
        patcher = getattr(self, "_patcher", None)
        if patcher is not None:
            patcher.stop()
            self._patcher = None

    async def test_start_cleans_up_on_initial_banner_nack(self):
        client_eof = asyncio.Event()

        async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                writer.write(b"*#*0##")
                await writer.drain()
                data = await reader.read(1024)
                if data == b"":
                    client_eof.set()
            finally:
                if not writer.is_closing():
                    writer.close()
                    await writer.wait_closed()

        server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            for session_type in (SessionType.CommandSession, SessionType.EventSession):
                client_eof.clear()
                client = Client("127.0.0.1", port, "12345", session_type)
                transports, _ = await self._start_capturing_transport(client)
                try:
                    with self.assertRaises(InvalidAuthentication):
                        await asyncio.wait_for(client.start(), timeout=3.0)
                finally:
                    self._patcher.stop()
                    self._patcher = None

                self.assertEqual(len(transports), 1)
                await self._assert_session_closed(
                    client,
                    transports[0],
                    check_loop=(session_type == SessionType.EventSession),
                )
                await asyncio.wait_for(client_eof.wait(), timeout=1.5)
        finally:
            server.close()
            await server.wait_closed()

    async def test_start_cleans_up_on_unsupported_hmac_algorithm(self):
        received_nack = asyncio.Event()
        client_eof = asyncio.Event()

        async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                writer.write(b"*#*1##")
                await writer.drain()

                session_msg = await reader.readuntil(b"##")
                assert session_msg == b"*99*9##"

                writer.write(b"*98*99##")
                await writer.drain()

                nack_msg = await reader.readuntil(b"##")
                if nack_msg == b"*#*0##":
                    received_nack.set()

                if await reader.read(1024) == b"":
                    client_eof.set()
            finally:
                if not writer.is_closing():
                    writer.close()
                    await writer.wait_closed()

        server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            client = Client("127.0.0.1", port, "12345", SessionType.CommandSession)
            transports, _ = await self._start_capturing_transport(client)
            with self.assertRaises(InvalidAuthentication):
                await asyncio.wait_for(client.start(), timeout=3.0)

            self.assertEqual(len(transports), 1)
            await self._assert_session_closed(client, transports[0])
            await asyncio.wait_for(received_nack.wait(), timeout=1.5)
            await asyncio.wait_for(client_eof.wait(), timeout=1.5)
        finally:
            server.close()
            await server.wait_closed()

    async def test_start_cleans_up_on_open_password_failure(self):
        client_eof = asyncio.Event()

        async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                writer.write(b"*#*1##")
                await writer.drain()

                session_msg = await reader.readuntil(b"##")
                assert session_msg == b"*99*1##"

                writer.write(b"*844308954##")
                await writer.drain()

                auth_msg = await reader.readuntil(b"##")
                assert auth_msg == b"*#4294506975##"

                writer.write(b"*#*0##")
                await writer.drain()

                if await reader.read(1024) == b"":
                    client_eof.set()
            finally:
                if not writer.is_closing():
                    writer.close()
                    await writer.wait_closed()

        server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            client = Client("127.0.0.1", port, "12345", SessionType.EventSession)
            transports, _ = await self._start_capturing_transport(client)
            with self.assertRaises(InvalidAuthentication):
                await asyncio.wait_for(client.start(), timeout=3.0)

            self.assertEqual(len(transports), 1)
            await self._assert_session_closed(client, transports[0], check_loop=True)
            await asyncio.wait_for(client_eof.wait(), timeout=1.5)
        finally:
            server.close()
            await server.wait_closed()

    async def test_start_cleans_up_on_handshake_timeout(self):
        client_eof = asyncio.Event()

        async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                if await reader.read(1024) == b"":
                    client_eof.set()
            finally:
                if not writer.is_closing():
                    writer.close()
                    await writer.wait_closed()

        server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        real_timeout = asyncio.timeout
        try:
            client = Client("127.0.0.1", port, "12345", SessionType.EventSession)
            transports, _ = await self._start_capturing_transport(client)
            with (
                patch(
                    "pyown.client.base.asyncio.timeout",
                    side_effect=lambda _delay: real_timeout(0.05),
                ),
                self.assertRaises(TimeoutError),
            ):
                await client.start()

            self.assertEqual(len(transports), 1)
            await self._assert_session_closed(client, transports[0], check_loop=True)
            await asyncio.wait_for(client_eof.wait(), timeout=1.5)
        finally:
            server.close()
            await server.wait_closed()

    async def test_start_cleans_up_on_cancellation_during_handshake(self):
        connected = asyncio.Event()
        client_eof = asyncio.Event()

        async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            connected.set()
            try:
                if await reader.read(1024) == b"":
                    client_eof.set()
            finally:
                if not writer.is_closing():
                    writer.close()
                    await writer.wait_closed()

        server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            client = Client("127.0.0.1", port, "12345", SessionType.CommandSession)
            transports, _ = await self._start_capturing_transport(client)
            start_task = asyncio.create_task(client.start())

            await asyncio.wait_for(connected.wait(), timeout=1.5)
            await asyncio.sleep(0.05)

            start_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await start_task

            self.assertEqual(len(transports), 1)
            await self._assert_session_closed(client, transports[0])
            await asyncio.wait_for(client_eof.wait(), timeout=1.5)
        finally:
            server.close()
            await server.wait_closed()

    async def test_start_cleans_up_when_cancelled_before_connection_made(self):
        client = Client("127.0.0.1", 20000, "12345", SessionType.CommandSession)
        running_loop = asyncio.get_running_loop()
        created_transport = MagicMock(spec=asyncio.Transport)
        created_transport.is_closing.return_value = False
        created_protocols: list[OWNProtocol] = []

        async def fake_create_connection(protocol_factory, host, port):
            protocol = protocol_factory()
            created_protocols.append(protocol)
            return created_transport, protocol

        with patch.object(running_loop, "create_connection", side_effect=fake_create_connection):
            start_task = asyncio.create_task(client.start())
            await asyncio.sleep(0)

            start_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await start_task

        created_transport.close.assert_called_once()
        self.assertIsNone(client._transport)
        self.assertIsNone(client._protocol)
        self.assertIsNone(client._on_connection_start)
        self.assertIsNone(client._on_connection_end)

        # Late connection_made after cancellation must not raise InvalidStateError.
        self.assertEqual(len(created_protocols), 1)
        created_protocols[0].connection_made(created_transport)

    async def test_duplicate_start_closes_existing_transport(self):
        server, port, _, allow_close = await _start_handshake_server(session_expected=b"*99*9##")
        try:
            client = Client("127.0.0.1", port, "12345", SessionType.CommandSession)
            await client.start()
            first_transport = client._transport
            assert first_transport is not None
            self.assertFalse(first_transport.is_closing())

            await client.start()
            second_transport = client._transport
            assert second_transport is not None

            self.assertTrue(first_transport.is_closing())
            self.assertIsNot(second_transport, first_transport)
            self.assertFalse(second_transport.is_closing())

            await client.close()
            allow_close.set()
        finally:
            server.close()
            await server.wait_closed()
