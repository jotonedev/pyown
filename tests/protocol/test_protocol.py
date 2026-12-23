import asyncio
import time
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

    async def test_send_message_immediate_when_unpaused(self):
        transport = unittest.mock.MagicMock(spec=asyncio.Transport)
        self.protocol.connection_made(transport)

        msg = ACK()
        await asyncio.wait_for(self.protocol.send_message(msg), timeout=1.0)
        transport.write.assert_called_once_with(msg.bytes)

        # Verify optional delay parameter remains supported for backwards compatibility
        await asyncio.wait_for(self.protocol.send_message(msg, delay=0.05), timeout=1.0)
        self.assertEqual(transport.write.call_count, 2)

    async def test_send_message_resumes_immediately_on_resume_writing(self):
        transport = unittest.mock.MagicMock(spec=asyncio.Transport)
        self.protocol.connection_made(transport)

        self.protocol.pause_writing()
        msg = ACK()
        start = time.perf_counter()
        send_task = asyncio.create_task(self.protocol.send_message(msg))
        await asyncio.sleep(0.002)
        transport.write.assert_not_called()

        self.protocol.resume_writing()
        await asyncio.wait_for(send_task, timeout=1.0)
        elapsed_ms = (time.perf_counter() - start) * 1000

        transport.write.assert_called_once_with(msg.bytes)
        self.assertLess(elapsed_ms, 25.0)

    async def test_pause_and_resume_writing_idempotent(self):
        transport = unittest.mock.MagicMock(spec=asyncio.Transport)
        self.protocol.connection_made(transport)

        # Calling resume_writing when not paused must not raise RuntimeError
        self.protocol.resume_writing()
        self.protocol.resume_writing()

        # Calling pause_writing multiple times must not deadlock
        self.protocol.pause_writing()
        self.protocol.pause_writing()

        msg = ACK()
        send_task = asyncio.create_task(self.protocol.send_message(msg))
        await asyncio.sleep(0)
        self.assertFalse(send_task.done())
        transport.write.assert_not_called()

        # Single resume_writing unblocks even after repeated pause_writing calls
        self.protocol.resume_writing()
        self.protocol.resume_writing()
        await asyncio.wait_for(send_task, timeout=1.0)
        transport.write.assert_called_once_with(msg.bytes)

    async def test_send_message_raises_on_connection_lost_while_paused(self):
        transport = unittest.mock.MagicMock(spec=asyncio.Transport)
        self.protocol.connection_made(transport)

        self.protocol.pause_writing()
        task1 = asyncio.create_task(self.protocol.send_message(ACK()))
        task2 = asyncio.create_task(self.protocol.send_message(NACK()))
        await asyncio.sleep(0)

        self.assertFalse(task1.done())
        self.assertFalse(task2.done())

        self.protocol.connection_lost(None)

        for task in (task1, task2):
            with self.assertRaises(ConnectionResetError):
                await asyncio.wait_for(task, timeout=1.0)

        transport.write.assert_not_called()

    async def test_send_message_raises_when_already_disconnected(self):
        transport = unittest.mock.MagicMock(spec=asyncio.Transport)
        self.protocol.connection_made(transport)

        self.protocol.connection_lost(None)

        with self.assertRaises(ConnectionResetError):
            await asyncio.wait_for(self.protocol.send_message(ACK()), timeout=1.0)

        transport.write.assert_not_called()
