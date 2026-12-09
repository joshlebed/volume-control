"""Per-device input supervision.

Each physical keypad gets its own independent open -> read -> recover loop so
that a disconnect, or a failing key handler, on one device never disturbs
another.

Invariant: nothing a device or a key handler does may raise out of
``supervise_device``. The supervisors run as siblings in one
``asyncio.TaskGroup``, which cancels every sibling the moment one raises, so an
escaped exception takes down every keypad. Each supervisor therefore opens its
own device (a missing one is retried, never fatal to the others) and contains
every handler exception.

``supervise_device`` deliberately imports neither ``evdev`` nor ``lirc``: the
hardware- and protocol-specific pieces are injected by the caller, which keeps
this control flow unit-testable on any platform (no Linux input stack or IR
daemon required).
"""

import asyncio
import logging

# Reuse the app's configured logger without importing logger.py (which pulls in
# lirc). getLogger("root") returns the same logger instance the app configures.
logger = logging.getLogger("root")


async def supervise_device(
    name,
    open_device,
    handle_event,
    *,
    is_key_event,
    on_lirc_desync,
    retry_seconds,
    sleep=asyncio.sleep,
    running=None,
):
    """Own one input device: (re)open it, read its events, and recover from its
    own failures -- without ever disturbing another device's supervisor.

    Parameters
    ----------
    name:
        Human-readable identifier for logs (e.g. the ``/dev/input/by-id`` path).
    open_device:
        Zero-arg callable returning a freshly-opened device. The device must
        expose ``async_read_loop()`` (an async iterator of events) and
        ``close()``. Raising ``FileNotFoundError``/``OSError`` means "not
        present right now" and triggers a wait-and-retry rather than
        propagating -- this is the normal state while the keypad is unplugged.
    handle_event:
        Callable invoked with each event for which ``is_key_event`` is true.
        Whatever it raises is logged and contained here; reading continues on
        the *same* device -- a downstream IR failure must not drop keypad input.
    is_key_event:
        Predicate deciding whether an event should be passed to ``handle_event``.
    on_lirc_desync:
        Zero-arg callback invoked after ``handle_event`` raises: the handler
        sends IR synchronously, so a failure there (``TimeoutError`` from a
        desynced lircd socket, or any ``lirc.exceptions.LircError``) means the
        lircd connection is suspect. Expected to recreate it. Its own failure
        (lircd down) is logged and contained; the next failing key retries.
    retry_seconds:
        Backoff between (re)open attempts.
    sleep:
        Injectable ``asyncio.sleep`` (tests pass a no-op).
    running:
        Optional zero-arg predicate; the supervisor loops while it returns
        ``True``. Defaults to looping forever. Tests pass a bounded predicate so
        the coroutine terminates.

    Note
    ----
    The handler's ``try`` is nested *inside* the read loop's
    ``except OSError`` (device disconnect -> reopen). Do not flatten them: a
    lircd ``TimeoutError`` is an ``OSError`` and would be misread as an unplug.
    """
    while running is None or running():
        try:
            device = open_device()
        except (FileNotFoundError, OSError) as exc:
            logger.info(
                "%s not available (%s); retrying in %ss", name, exc, retry_seconds
            )
            await sleep(retry_seconds)
            continue

        logger.info("listening on %s", name)
        try:
            async for event in device.async_read_loop():
                if is_key_event(event):
                    try:
                        handle_event(event)
                    except Exception:
                        logger.exception(
                            "%s: key handler failed; recreating lirc client", name
                        )
                        _recover_lirc(on_lirc_desync, name)
        except OSError as exc:
            # Device disconnected mid-read (ENODEV). Fall through to reopen; every
            # other keypad's supervisor keeps running, untouched.
            logger.info(
                "%s disconnected (%s); will reopen when it returns", name, exc
            )
        finally:
            _safe_close(device, name)

        await sleep(retry_seconds)


def _recover_lirc(on_lirc_desync, name):
    try:
        on_lirc_desync()
    except Exception:
        logger.exception("%s: could not recreate lirc client, continuing", name)


def _safe_close(device, name):
    try:
        device.close()
    except Exception:
        logger.info("%s: error closing device, continuing", name)
