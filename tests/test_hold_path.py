"""The volume hold path with a failing IR send.

A fake lirc client raises the library's real exception classes. Two things
must hold: the coordinator's ``holding`` flag never sticks, and a failure on
one keypad never stops the other keypad's supervisor.
"""

import asyncio

import pytest
from lirc.exceptions import LircdCommandFailureError, LircdSocketError

import coordinator as keys
from coordinator import Coordinator
from device_supervisor import supervise_device
from remote import Remote
from test_device_supervisor import (
    EV_KEY,
    Ev,
    FakeDevice,
    _is_key,
    _noop_sleep,
    bounded,
    make_opener,
)

PRESS, RELEASE = 1, 0
VOL_UP = keys.NUMPAD_VOLUME_UP_TRIGGER
VOL_DOWN = keys.MACROPAD_VOLUME_DOWN_TRIGGER


class FakeLirc:
    """Records IR sends; raises whatever is queued for a method, once."""

    def __init__(self):
        self.calls = []
        self.failures = {}

    def fail_next(self, method, exc):
        self.failures.setdefault(method, []).append(exc)

    def _call(self, method, *args):
        self.calls.append((method, *(str(a) for a in args)))
        if self.failures.get(method):
            raise self.failures[method].pop(0)

    def send_start(self, remote, key):
        self._call("send_start", key)

    def send_stop(self, remote="", key=""):
        self._call("send_stop")

    def send_once(self, remote, key, repeat_count=0):
        self._call("send_once", key)


def key(code, value):
    return Ev(EV_KEY, code, value)


@pytest.mark.parametrize(
    "error",
    [
        LircdCommandFailureError("not repeating"),
        LircdSocketError("broken pipe"),
        TimeoutError("lircd socket timed out"),
    ],
)
def test_failing_send_stop_does_not_leave_holding_stuck(error):
    lirc = FakeLirc()
    coordinator = Coordinator(Remote(lirc))

    coordinator.handle_keyboard_event(key(VOL_UP, PRESS))
    assert coordinator.holding

    lirc.fail_next("send_stop", error)
    with pytest.raises(type(error)):
        coordinator.handle_keyboard_event(key(VOL_UP, RELEASE))
    assert not coordinator.holding

    # The volume keys still work: the next press starts a new hold.
    coordinator.handle_keyboard_event(key(VOL_DOWN, PRESS))
    assert coordinator.holding
    assert lirc.calls == [
        ("send_start", "KEY_VOLUMEUP"),
        ("send_stop",),
        ("send_start", "KEY_VOLUMEDOWN"),
    ]


def test_failing_send_start_is_not_a_hold():
    lirc = FakeLirc()
    coordinator = Coordinator(Remote(lirc))

    lirc.fail_next("send_start", LircdCommandFailureError("busy: repeating"))
    with pytest.raises(LircdCommandFailureError):
        coordinator.handle_keyboard_event(key(VOL_UP, PRESS))
    assert not coordinator.holding

    # Its release has nothing to stop; the next press is accepted.
    coordinator.handle_keyboard_event(key(VOL_UP, RELEASE))
    coordinator.handle_keyboard_event(key(VOL_UP, PRESS))
    assert coordinator.holding
    assert [c[0] for c in lirc.calls] == ["send_start", "send_start"]


def test_a_second_press_while_holding_sends_nothing():
    lirc = FakeLirc()
    coordinator = Coordinator(Remote(lirc))

    coordinator.handle_keyboard_event(key(VOL_UP, PRESS))
    coordinator.handle_keyboard_event(key(VOL_DOWN, PRESS))
    coordinator.handle_keyboard_event(key(VOL_DOWN, RELEASE))

    assert lirc.calls == [("send_start", "KEY_VOLUMEUP"), ("send_stop",)]
    assert not coordinator.holding


@pytest.mark.parametrize(
    "error",
    [LircdCommandFailureError("busy: repeating"), LircdSocketError("broken pipe")],
)
def test_ir_failure_on_one_keypad_does_not_stop_the_other(error):
    """Both supervisors share a TaskGroup, as in production. Every IR send from
    keypad A's first hold fails with a lirc error; A keeps reading, B is never
    cancelled, and the lirc client is recreated for each failure."""
    lirc = FakeLirc()
    lirc.fail_next("send_start", error)
    coordinator = Coordinator(Remote(lirc))
    recreated = []
    handled = {"A": [], "B": []}

    def handler_for(name):
        def handle(event):
            handled[name].append((event.code, event.value))
            coordinator.handle_keyboard_event(event)

        return handle

    numpad = FakeDevice(
        [key(VOL_UP, PRESS), key(VOL_UP, RELEASE), key(VOL_UP, PRESS), key(VOL_UP, RELEASE)]
    )
    macropad = FakeDevice([key(VOL_DOWN, PRESS), key(VOL_DOWN, RELEASE)])

    async def run():
        async with asyncio.TaskGroup() as tg:
            for name, device in (("A", numpad), ("B", macropad)):
                tg.create_task(
                    supervise_device(
                        name,
                        make_opener(device),
                        handler_for(name),
                        is_key_event=_is_key,
                        on_lirc_desync=lambda: recreated.append(True),
                        retry_seconds=1,
                        sleep=_noop_sleep,
                        running=bounded(1),
                    )
                )

    asyncio.run(run())  # an escaped exception would surface here as ExceptionGroup

    assert len(handled["A"]) == 4 and len(handled["B"]) == 2  # nothing dropped
    assert recreated == [True]
    assert not coordinator.holding
    # A's failed press sent nothing more; every later hold started and stopped.
    assert [c[0] for c in lirc.calls].count("send_start") == 3
    assert [c[0] for c in lirc.calls].count("send_stop") == 2


def test_failing_lirc_recovery_is_contained():
    """lircd being down makes the recovery callback itself raise. That must not
    escape the supervisor either; the next failing key retries the recovery."""
    attempts = []

    def handler(event):
        raise LircdSocketError("broken pipe")

    def recover():
        attempts.append(True)
        raise ConnectionError("lircd is down")

    device = FakeDevice([key(VOL_UP, PRESS), key(VOL_UP, RELEASE)])
    asyncio.run(
        supervise_device(
            "kbdA",
            make_opener(device),
            handler,
            is_key_event=_is_key,
            on_lirc_desync=recover,
            retry_seconds=1,
            sleep=_noop_sleep,
            running=bounded(1),
        )
    )

    assert attempts == [True, True]
    assert device.closed


def test_presses_are_dropped_while_a_macro_runs_but_releases_are_not():
    """One IR transmitter: a press during a macro is dropped, volume included.
    The release of a hold that began before the macro still stops it."""
    lirc = FakeLirc()
    coordinator = Coordinator(Remote(lirc))

    async def run():
        coordinator.handle_keyboard_event(key(VOL_UP, PRESS))
        coordinator.handle_keyboard_event(key(keys.NUMPAD_TV_POWER_TRIGGER, PRESS))
        assert not coordinator.current_task.done()

        coordinator.handle_keyboard_event(key(VOL_DOWN, PRESS))  # dropped
        coordinator.handle_keyboard_event(key(VOL_UP, RELEASE))  # honoured
        await coordinator.current_task

    asyncio.run(run())

    assert lirc.calls == [
        ("send_start", "KEY_VOLUMEUP"),
        ("send_stop",),
        ("send_once", "POWER"),
    ]
    assert not coordinator.holding
