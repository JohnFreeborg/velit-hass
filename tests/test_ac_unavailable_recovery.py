"""AC client recovery after the device has been marked unavailable.

Runs the real command queue with only the BLE write and the clock replaced, so
the path covered is the one a poll takes when the AC stops answering while the
BLE link stays up.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.velit import ac_client
from custom_components.velit.ac_client import VelitACClient
from custom_components.velit.const import AC_MAX_RETRIES

ADDRESS = "AA:BB:CC:DD:EE:FF"
POWER_QUERY = 0x01
RESPONSE = {"func": POWER_QUERY, "data": b"\x01", "product_code": 0x01}


class _FakeAC:
    """Stands in for the AC: answers only while responding is True."""

    def __init__(self) -> None:
        self.responding = False
        self.writes = 0

    async def write_and_wait(self, func: int, data: bytes) -> dict | None:
        self.writes += 1
        return RESPONSE if self.responding else None


@pytest.fixture
async def silent_ac():
    """Yield (client, ac, clock) with the client already marked unavailable."""
    ac = _FakeAC()
    clock = MagicMock(return_value=1000.0)
    client = VelitACClient(MagicMock(), ADDRESS)
    client._connected = True
    client._enforce_interval = AsyncMock()
    client._write_and_wait = ac.write_and_wait
    runner = asyncio.create_task(client._queue_runner())

    with patch.object(ac_client, "time", MagicMock(monotonic=clock)):
        for _ in range(AC_MAX_RETRIES):
            await client.send_command(POWER_QUERY, b"\x00")
        assert client.unavailable is True
        ac.writes = 0
        yield client, ac, clock

    client._connected = False
    runner.cancel()
    await asyncio.gather(runner, return_exceptions=True)


class TestACUnavailableRecovery:
    async def test_recovers_when_device_answers_again(self, silent_ac):
        client, ac, clock = silent_ac
        ac.responding = True
        clock.return_value += 30

        assert await client.send_command(POWER_QUERY, b"\x00") == RESPONSE
        assert client.unavailable is False
        # Normal traffic resumes straight away, without waiting for a probe slot.
        assert await client.send_command(POWER_QUERY, b"\x00") == RESPONSE

    async def test_silent_device_is_probed_once_per_interval(self, silent_ac):
        client, ac, clock = silent_ac

        for _ in range(3):
            clock.return_value += 30
            ac.writes = 0
            assert await client.send_command(POWER_QUERY, b"\x00") is None
            assert ac.writes == 2  # initial attempt + one retry
            assert client.unavailable is True

            clock.return_value += 29
            assert await client.send_command(POWER_QUERY, b"\x00") is None
            assert ac.writes == 2  # skipped, nothing sent
            clock.return_value += 1
