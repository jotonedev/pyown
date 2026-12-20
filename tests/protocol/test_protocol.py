import asyncio
import unittest
import unittest.mock

# ruff: noqa: F401
from unittest.mock import MagicMock

from pyown.exceptions import ParseError
from pyown.messages import ACK, NACK
from pyown.protocol.protocol import OWNProtocol


class OWNProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.on_connection_start = asyncio.Future()
        self.on_connection_end = asyncio.Future()

        self.protocol = OWNProtocol(self.on_connection_start, self.on_connection_end)

    async def test_connection_made(self):
        transport = unittest.mock.MagicMock(spec=asyncio.Transport)
        self.protocol.connection_made(transport)
        self.assertEqual(self.on_connection_start.result(), transport)

    async def test_connection_lost(self):
        exc = Exception()
        self.protocol.connection_lost(exc)
        self.assertEqual(self.on_connection_end.exception(), exc)

    async def test_connection_lost_no_exception(self):
        self.protocol.connection_lost(None)
        self.assertIsNone(self.on_connection_end.result())

    async def test_data_received(self):
        data = b"*#*1##"  # ACK message

        self.protocol.data_received(data)
        message = await self.protocol._messages_queue.get()
        self.assertIsInstance(message, ACK)
        self.assertEqual(message.bytes, data)

    async def test_data_received_invalid(self):
        data = b"deadbeef"

        with self.assertRaises(ParseError):
            self.protocol.data_received(data)

    async def test_data_received_not_ascii(self):
        data = b"\xff\xff\xff"

        with self.assertRaises(UnicodeDecodeError):
            self.protocol.data_received(data)

    async def test_receive_messages_unblocks_on_disconnect(self):
        task = asyncio.create_task(self.protocol.receive_messages())
        await asyncio.sleep(0)

        self.protocol.connection_lost(None)

        with self.assertRaises(ConnectionError):
            await asyncio.wait_for(task, timeout=1.0)

    async def test_receive_messages_raises_connection_error_on_exception(self):
        exc = ConnectionResetError("peer reset")
        self.protocol.connection_lost(exc)

        with self.assertRaises(ConnectionResetError) as ctx:
            await asyncio.wait_for(self.protocol.receive_messages(), timeout=1.0)

        self.assertIs(ctx.exception, exc)
        self.assertIs(self.on_connection_end.exception(), exc)

    async def test_receive_messages_wraps_non_connection_error(self):
        exc = OSError("network unreachable")
        self.protocol.connection_lost(exc)

        with self.assertRaises(ConnectionError) as ctx:
            await asyncio.wait_for(self.protocol.receive_messages(), timeout=1.0)

        self.assertIs(ctx.exception.__cause__, exc)
        self.assertIs(self.on_connection_end.exception(), exc)

    async def test_receive_messages_drains_buffered_messages_before_disconnect(self):
        self.protocol.data_received(b"*#*1##*#*0##")
        self.protocol.connection_lost(None)

        first = await asyncio.wait_for(self.protocol.receive_messages(), timeout=1.0)
        second = await asyncio.wait_for(self.protocol.receive_messages(), timeout=1.0)

        self.assertIsInstance(first, ACK)
        self.assertIsInstance(second, NACK)

        with self.assertRaises(ConnectionError):
            await asyncio.wait_for(self.protocol.receive_messages(), timeout=1.0)

        # Subsequent calls after disconnect must also fail immediately rather than hang
        with self.assertRaises(ConnectionError):
            await asyncio.wait_for(self.protocol.receive_messages(), timeout=1.0)

    async def test_connection_lost_idempotent(self):
        self.protocol.connection_lost(None)
        self.protocol.connection_lost(RuntimeError("second call"))

        self.assertIsNone(self.on_connection_end.result())
        with self.assertRaises(ConnectionError):
            await asyncio.wait_for(self.protocol.receive_messages(), timeout=1.0)
