"""The QLC+ (spotlight) path must never block or break the keypad loop.

The unreachable-host tests use the real ``qlcplus`` client against local
sockets that refuse or never answer, so they prove the whole chain: handler ->
worker task -> thread -> client timeout.
"""

import asyncio
import logging
import socket
import threading
import time

import pytest

import coordinator as keys
import remote as remote_module
from coordinator import Coordinator
from remote import QLC_TIMEOUT_SECONDS, Remote
from test_hold_path import PRESS, RELEASE, VOL_UP, FakeLirc, key

PROMPT = 0.1  # seconds: "the handler returned at once"
MAX_LOOP_STALL = 0.25  # seconds the loop may go without running a ready callback


@pytest.fixture
def silent_qlc(monkeypatch):
    """A QLC+ address that accepts the TCP connect and then never answers, like
    a host that has hung: only the client's timeout ends the call."""
    with socket.create_server(("127.0.0.1", 0), backlog=1) as listener:
        monkeypatch.setenv("QLCPLUS_HOST", "127.0.0.1")
        monkeypatch.setenv("QLCPLUS_WS_PORT", str(listener.getsockname()[1]))
        yield


@pytest.fixture
def refusing_qlc(monkeypatch):
    """A QLC+ address with nothing listening (daemon stopped)."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    monkeypatch.setenv("QLCPLUS_HOST", "127.0.0.1")
    monkeypatch.setenv("QLCPLUS_WS_PORT", str(port))


async def longest_stall(until: asyncio.Task) -> float:
    """Tick on the loop until `until` finishes; return the longest gap between
    ticks. A blocked loop shows up as a gap the size of the block."""
    worst, last = 0.0, time.monotonic()
    while not until.done():
        await asyncio.sleep(0.01)
        now = time.monotonic()
        worst, last = max(worst, now - last), now
    return worst


def test_light_key_returns_at_once_and_loop_stays_live_when_qlc_hangs(silent_qlc, caplog):
    remote = Remote(FakeLirc())

    async def run():
        started = time.monotonic()
        await remote.turn_disco_light_red()
        handler_seconds = time.monotonic() - started

        stall = await longest_stall(remote._spotlight_worker)
        return handler_seconds, stall, time.monotonic() - started

    with caplog.at_level(logging.ERROR):
        handler_seconds, stall, total = asyncio.run(run())

    assert handler_seconds < PROMPT
    assert stall < MAX_LOOP_STALL
    # The worker really waited on the dead host, and gave up at the bound.
    assert QLC_TIMEOUT_SECONDS * 0.9 <= total < QLC_TIMEOUT_SECONDS + 1
    assert "spotlight 'red' ignored" in caplog.text


def test_refused_connection_is_logged_not_raised(refusing_qlc, caplog):
    remote = Remote(FakeLirc())

    async def run():
        await remote.turn_disco_light_off()
        await remote._spotlight_worker  # raises here if the failure escaped

    with caplog.at_level(logging.ERROR):
        asyncio.run(run())

    assert "spotlight 'off' ignored" in caplog.text


def test_volume_keys_work_while_a_light_request_waits_on_a_dead_host(silent_qlc):
    """End to end through the coordinator: a light key with QLC+ down, then a
    volume press and release straight after. Neither is delayed or dropped."""
    lirc = FakeLirc()
    remote = Remote(lirc)
    coordinator = Coordinator(remote)

    async def run():
        started = time.monotonic()
        coordinator.handle_keyboard_event(key(keys.NUMPAD_DISCO_LIGHT_RED_TRIGGER, PRESS))
        await asyncio.sleep(0.05)  # the light handler task has run

        coordinator.handle_keyboard_event(key(VOL_UP, PRESS))
        coordinator.handle_keyboard_event(key(VOL_UP, RELEASE))
        keys_seconds = time.monotonic() - started

        assert not remote._spotlight_worker.done()  # QLC+ call still waiting
        await remote._spotlight_worker
        return keys_seconds

    keys_seconds = asyncio.run(run())

    assert lirc.calls == [("send_start", "KEY_VOLUMEUP"), ("send_stop",)]
    assert keys_seconds < 0.05 + PROMPT


def test_quick_presses_apply_in_order_and_latest_wins(monkeypatch):
    applied = []
    in_flight = threading.Lock()
    release_first = threading.Event()

    def fake_set_mode(mode, timeout):
        assert in_flight.acquire(blocking=False), "two QLC+ calls overlapped"
        try:
            if not applied:
                release_first.wait(2)
            applied.append((mode, timeout))
            return True
        finally:
            in_flight.release()

    monkeypatch.setattr(remote_module, "qlc_set_mode", fake_set_mode)
    remote = Remote(FakeLirc())

    async def run():
        await remote.turn_disco_light_red()
        await asyncio.sleep(0.05)  # "red" is now in flight
        await remote.turn_disco_light_yellow()
        await remote.turn_disco_light_white()
        await remote.turn_disco_light_off()
        release_first.set()
        await remote._spotlight_worker

    asyncio.run(run())

    # yellow and white were superseded before they were sent; off is last.
    assert applied == [("red", QLC_TIMEOUT_SECONDS), ("off", QLC_TIMEOUT_SECONDS)]


def test_a_crashing_qlc_call_does_not_stop_later_light_keys(monkeypatch, caplog):
    applied = []

    def fake_set_mode(mode, timeout):
        if mode == "red":
            raise RuntimeError("not a QLCPlusError")
        applied.append(mode)
        return True

    monkeypatch.setattr(remote_module, "qlc_set_mode", fake_set_mode)
    remote = Remote(FakeLirc())

    async def run():
        await remote.turn_disco_light_red()
        await remote._spotlight_worker
        await remote.toggle_disco_light_fade()
        await remote._spotlight_worker

    with caplog.at_level(logging.ERROR):
        asyncio.run(run())

    assert applied == ["fade"]
    assert "spotlight 'red' ignored" in caplog.text


def test_light_keys_work_again_after_the_event_loop_is_restarted(monkeypatch):
    """main() reruns asyncio.run() with the same Remote after an unexpected
    error; a worker task left over from the dead loop must not block new ones."""
    applied = []
    monkeypatch.setattr(
        remote_module, "qlc_set_mode", lambda mode, timeout: applied.append(mode) or True
    )
    remote = Remote(FakeLirc())

    async def press_and_abandon():
        await remote.turn_disco_light_red()  # loop closes before the worker runs

    async def press_and_wait():
        await remote.turn_disco_light_white()
        await remote._spotlight_worker

    asyncio.run(press_and_abandon())
    asyncio.run(press_and_wait())

    assert applied[-1] == "white"
