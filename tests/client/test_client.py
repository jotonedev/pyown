import asyncio
import unittest
import warnings
from unittest.mock import AsyncMock, MagicMock, patch

from pyown.client import Client
from pyown.items.base import BaseItem
from pyown.messages import BaseMessage
from pyown.protocol import OWNProtocol


class ClientSyncInitTests(unittest.TestCase):
    def test_sync_construction_without_running_loop_has_no_warnings(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            client = Client("127.0.0.1", 20000, "12345")

        self.assertEqual(caught, [])
        self.assertIsNone(client._loop)
        self.assertIsNone(client._on_connection_start)
        self.assertIsNone(client._on_connection_end)

    def test_explicit_loop_is_preserved(self):
        explicit_loop = asyncio.new_event_loop()
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                client = Client("127.0.0.1", 20000, "12345", loop=explicit_loop)

            self.assertEqual(caught, [])
            self.assertIs(client._loop, explicit_loop)
            self.assertIs(client._get_loop(), explicit_loop)
            self.assertIsNone(client._on_connection_start)
            self.assertIsNone(client._on_connection_end)
        finally:
            explicit_loop.close()


class ClientAsyncLoopBindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_lazily_binds_running_loop_and_creates_fresh_futures(self):
        client = Client("127.0.0.1", 20000, "12345")
        running_loop = asyncio.get_running_loop()

        created_protocols: list[OWNProtocol] = []

        async def fake_create_connection(protocol_factory, host, port):
            protocol = protocol_factory()
            created_protocols.append(protocol)
            transport = MagicMock(spec=asyncio.Transport)
            protocol.connection_made(transport)
            protocol.data_received(b"*#*1##")
            protocol.data_received(b"*#*1##")
            return transport, protocol

        with (
            patch.object(
                running_loop,
                "set_exception_handler",
                wraps=running_loop.set_exception_handler,
            ) as set_handler_mock,
            patch.object(
                running_loop,
                "create_connection",
                side_effect=fake_create_connection,
            ) as create_conn_mock,
        ):
            await client.start()

            first_start_future = client._on_connection_start
            first_end_future = client._on_connection_end

            self.assertIs(client._loop, running_loop)
            set_handler_mock.assert_called_with(client._exception_handler)
            create_conn_mock.assert_awaited_once()
            self.assertIsNotNone(first_start_future)
            self.assertIsNotNone(first_end_future)
            assert first_start_future is not None
            assert first_end_future is not None
            self.assertIs(first_start_future.get_loop(), running_loop)
            self.assertIs(first_end_future.get_loop(), running_loop)
            self.assertTrue(first_start_future.done())
            self.assertIs(created_protocols[0]._on_connection_start, first_start_future)
            self.assertIs(created_protocols[0]._on_connection_end, first_end_future)

            await client.close()
            await client.start()

            self.assertIsNot(client._on_connection_start, first_start_future)
            self.assertIsNot(client._on_connection_end, first_end_future)

    async def test_start_uses_explicit_loop(self):
        explicit_loop = MagicMock(spec=asyncio.AbstractEventLoop)
        running_loop = asyncio.get_running_loop()
        explicit_loop.create_future.side_effect = lambda: running_loop.create_future()

        async def fake_create_connection(protocol_factory, host, port):
            protocol = protocol_factory()
            transport = MagicMock(spec=asyncio.Transport)
            protocol.connection_made(transport)
            protocol.data_received(b"*#*1##")
            protocol.data_received(b"*#*1##")
            return transport, protocol

        explicit_loop.create_connection = AsyncMock(side_effect=fake_create_connection)

        client = Client("127.0.0.1", 20000, "12345", loop=explicit_loop)
        await client.start()

        self.assertIs(client._loop, explicit_loop)
        explicit_loop.set_exception_handler.assert_called_once_with(client._exception_handler)
        explicit_loop.create_connection.assert_awaited_once()

    async def test_dispatch_callbacks_lazily_binds_running_loop(self):
        client = Client("127.0.0.1", 20000, "12345")
        running_loop = asyncio.get_running_loop()

        callback_ran = asyncio.Event()

        async def dummy_callback():
            callback_ran.set()

        item_cls = BaseItem.__subclasses__()[0]
        item = MagicMock(spec=item_cls)
        message = MagicMock(spec=BaseMessage)
        message.who = item_cls.who

        task = running_loop.create_task(dummy_callback())

        with (
            patch.object(
                item_cls,
                "call_callbacks",
                new=AsyncMock(return_value=[task]),
            ),
            patch.object(
                running_loop,
                "create_task",
                wraps=running_loop.create_task,
            ) as create_task_mock,
        ):
            await client._dispatch_callbacks(item, message)
            await callback_ran.wait()
            await asyncio.sleep(0)

        self.assertIs(client._loop, running_loop)
        create_task_mock.assert_called_once()

    async def test_dispatch_callbacks_uses_explicit_loop(self):
        explicit_loop = MagicMock(spec=asyncio.AbstractEventLoop)
        running_loop = asyncio.get_running_loop()

        scheduled_tasks: list[asyncio.Task] = []

        def fake_create_task(coro):
            t = running_loop.create_task(coro)
            scheduled_tasks.append(t)
            return t

        explicit_loop.create_task.side_effect = fake_create_task

        client = Client("127.0.0.1", 20000, "12345", loop=explicit_loop)

        item_cls = BaseItem.__subclasses__()[0]
        item = MagicMock(spec=item_cls)
        message = MagicMock(spec=BaseMessage)
        message.who = item_cls.who

        with patch.object(
            item_cls,
            "call_callbacks",
            new=AsyncMock(return_value=[]),
        ):
            await client._dispatch_callbacks(item, message)

        self.assertEqual(len(scheduled_tasks), 1)
        await scheduled_tasks[0]
        explicit_loop.create_task.assert_called_once()
