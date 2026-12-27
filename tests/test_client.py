"""Client tests against the in-memory FitShow/FTMS simulator."""

from __future__ import annotations

import asyncio

import pytest

from fitshow_treadmill.client import (
    CONTROLLER_FITSHOW,
    NotConnectedError,
    NotRunningError,
    TreadmillClient,
)
from fitshow_treadmill.models import (
    STEPS_SOURCE_ESTIMATED,
    STEPS_SOURCE_TREADMILL,
    TreadmillStatus,
)
from fitshow_treadmill.simulator import SimulatedTransport


async def wait_for(predicate, timeout: float = 2.0) -> None:
    end = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < end:
        if predicate():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("condition not met before timeout")


def make_client(transport: SimulatedTransport, **kwargs) -> TreadmillClient:
    return TreadmillClient(
        transport=transport,
        poll_interval=0.01,
        command_timeout=1.0,
        **kwargs,
    )


async def test_connect_and_idle() -> None:
    transport = SimulatedTransport()
    client = make_client(transport)
    await client.connect()
    try:
        await wait_for(lambda: client.state.status == TreadmillStatus.IDLE)
        assert client.controller == CONTROLLER_FITSHOW
        assert client.state.speed_range == (1.0, 12.0)
        assert client.state.speed_kmh == 0.0
    finally:
        await client.disconnect()
    assert not client.connected


async def test_start_speed_distance_steps_stop() -> None:
    transport = SimulatedTransport(time_step=5.0)
    client = make_client(transport, stride_length_m=0.70)
    await client.connect()
    await wait_for(lambda: client.state.status == TreadmillStatus.IDLE)
    await client.start()
    await wait_for(lambda: client.state.status == TreadmillStatus.RUNNING)
    await client.set_speed(2.0)
    assert client.state.target_speed_kmh == 2.0
    await wait_for(lambda: (client.state.distance_m or 0) >= 2.0)
    assert client.state.speed_kmh == 2.0
    assert client.state.steps_source == STEPS_SOURCE_ESTIMATED
    assert client.state.steps == round((client.state.distance_m or 0) / 0.70)
    await client.stop()
    await wait_for(lambda: client.state.status == TreadmillStatus.IDLE)
    assert client.state.speed_kmh == 0.0
    await client.disconnect()


async def test_safety_key_blocks_start() -> None:
    transport = SimulatedTransport(safety_key=False)
    client = make_client(transport)
    await client.connect()
    await wait_for(lambda: client.state.status == TreadmillStatus.SAFETY_KEY)
    await client.start()
    await asyncio.sleep(0.05)
    assert client.state.status == TreadmillStatus.SAFETY_KEY
    assert client.state.speed_kmh == 0.0
    await client.stop()
    assert client.state.status == TreadmillStatus.SAFETY_KEY
    await client.disconnect()


async def test_speed_requires_running_and_clamps() -> None:
    transport = SimulatedTransport(time_step=1.0)
    client = make_client(transport)
    await client.connect()
    await wait_for(lambda: client.state.status == TreadmillStatus.IDLE)
    with pytest.raises(NotRunningError):
        await client.set_speed(2.0)
    await client.start()
    await wait_for(lambda: client.state.status == TreadmillStatus.RUNNING)
    await client.set_speed(99.0)
    assert client.state.target_speed_kmh == 12.0
    await wait_for(lambda: client.state.speed_kmh == 12.0)
    await client.set_speed(0.1)
    assert client.state.target_speed_kmh == 1.0
    await client.stop()
    await client.disconnect()


async def test_pause_and_commands_require_connection() -> None:
    transport = SimulatedTransport(time_step=1.0)
    client = make_client(transport)
    with pytest.raises(NotConnectedError):
        await client.start()
    await client.connect()
    await wait_for(lambda: client.state.status == TreadmillStatus.IDLE)
    await client.start()
    await wait_for(lambda: client.state.status == TreadmillStatus.RUNNING)
    await client.pause()
    await wait_for(lambda: client.state.status == TreadmillStatus.PAUSED)
    assert client.state.speed_kmh == 0.0
    await client.disconnect()
    with pytest.raises(NotConnectedError):
        await client.stop()


async def test_reported_steps_take_precedence() -> None:
    transport = SimulatedTransport(time_step=5.0, steps_reported=True)
    client = make_client(transport)
    await client.connect()
    await wait_for(lambda: client.state.status == TreadmillStatus.IDLE)
    await client.start()
    await wait_for(lambda: client.state.status == TreadmillStatus.RUNNING)
    await client.set_speed(2.0)
    await wait_for(lambda: (client.state.steps or 0) > 0)
    assert client.state.steps_source == STEPS_SOURCE_TREADMILL
    await client.stop()
    await client.disconnect()


async def test_state_listener_and_query_status() -> None:
    transport = SimulatedTransport()
    client = make_client(transport)
    seen: list[TreadmillStatus] = []
    unsubscribe = client.add_listener(lambda state: seen.append(state.status))
    await client.connect()
    await wait_for(lambda: client.state.status == TreadmillStatus.IDLE)
    await client.query_status()
    await asyncio.sleep(0.05)
    assert TreadmillStatus.IDLE in seen
    unsubscribe()
    await client.disconnect()
