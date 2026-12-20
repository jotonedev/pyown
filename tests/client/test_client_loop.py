import asyncio
import logging

import pytest

from pyown.client import Client, SessionType
from pyown.items.lighting import Light
from pyown.items.lighting.base import LightEvents


async def test_client_loop_skips_invalid_energy_where_tags(
    caplog: pytest.LogCaptureFixture,
) -> None:
    callback_called = asyncio.Event()
    received_events: list[tuple[str, bool]] = []

    async def on_light_change(item: Light, status: bool) -> None:
        received_events.append((item.where.string, status))
        callback_called.set()

    async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            writer.write(b"*#*1##")
            await writer.drain()

            session_msg = await reader.readuntil(b"##")
            assert session_msg == b"*99*1##"

            writer.write(b"*#*1##")
            await writer.drain()

            # Send malformed/unrecognized WHO=18 frames followed by a valid light frame.
            writer.write(b"*18*1*99##*18*1*7##*1*1*11##")
            await writer.drain()

            await asyncio.wait_for(callback_called.wait(), timeout=5.0)
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    original_callbacks = list(Light._event_callbacks.get(LightEvents.STATUS_CHANGE, []))
    Light.on_status_change(on_light_change)

    client = Client("127.0.0.1", port, "12345", SessionType.EventSession)
    loop_task: asyncio.Task[None] | None = None

    try:
        with caplog.at_level(logging.WARNING, logger="pyown.client"):
            await client.start()
            loop_task = asyncio.create_task(client.loop())

            await asyncio.wait_for(callback_called.wait(), timeout=5.0)
            assert not loop_task.done()
            assert received_events == [("11", True)]

            warning_messages = [
                record.getMessage()
                for record in caplog.records
                if record.levelno == logging.WARNING
            ]
            assert any("WHO=18" in msg and "WHERE=99" in msg for msg in warning_messages)
            assert any("WHO=18" in msg and "WHERE=7" in msg for msg in warning_messages)
    finally:
        Light._event_callbacks[LightEvents.STATUS_CHANGE] = original_callbacks
        await client.close()
        if loop_task is not None:
            loop_task.cancel()
            try:
                await loop_task
            except asyncio.CancelledError:
                pass
        server.close()
        await server.wait_closed()
