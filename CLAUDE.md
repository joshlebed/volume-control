`README.md` is the human-facing overview (what this is, setup, usage); open it when a task needs those details.

# agent notes for volume-control

## deployed on

A Raspberry Pi, as the `volume_control.service` systemd unit (runs as user `pi`). Site settings (QLC+ host, Home Assistant URL/token and entity ids) come from the gitignored `.env` via `EnvironmentFile`; `.env.example` lists them. Reads
raw input from a USB numpad/macropad in `/dev/input/`, translates each keypress
into one of three downstream actions:

1. **IR commands** via LIRC → Onkyo receiver, Roku TV
2. **WebSocket commands** → the QLC+ daemon at `QLCPLUS_HOST:9999` (consumes the
   `qlcplus` package from the sibling `qlc-config` repo)
3. **HTTP commands** → Home Assistant at `HA_BASE_URL` (e.g. disco-ball motor)

## fan-out into other repos

| Downstream     | What we send                   | Where it lives                                                                                     |
| -------------- | ------------------------------ | -------------------------------------------------------------------------------------------------- |
| QLC+           | WebSocket function start/stop  | sibling `qlc-config` repo (provides the `qlcplus` Python client; the daemon runs on `QLCPLUS_HOST`) |
| LIRC remotes   | `irsend` IR pulses             | local `remotes/*.lircd.conf`, copied to `/etc/lirc/lircd.conf.d/`                                  |
| Home Assistant | HTTP `/api/services/...` calls | sibling `home-assistant` repo (defines the entities)                                               |

If a button stops working, suspect order: input device → service → downstream
target. `make logs` first, then `make test-qlc` / `irsend` / `curl` to isolate.

## development

- **Code change**: `make restart` after editing.
- **Service file change**: `make reload && make restart`.
- **Foreground debug**: `make debug` (stops the service, runs in fg with logs to
  stdout).
- **Update qlcplus dep after qlc-config changes**: `make update-qlc` on the Pi.
  The client is installed from git, separately from this repo, so a change
  that needs a newer client lands in two steps: qlc-config first, then
  `make update-qlc`, then this repo. `make deploy` checks the installed client
  before it pulls or restarts anything.
- **Before pushing**: `make check` — lint gate plus `make test`; fails if
  either fails. `make deploy` runs it first.
- **Run tests**: `make test` runs anywhere: with no venv it runs pytest in a
  throwaway `uv` environment (qlcplus from a sibling `../qlc-config` checkout
  when present). Fake devices, a fake lirc client and local sockets stand in
  for the hardware. One test, the real-evdev/uinput integration test, is
  reported as skipped off the Pi; on the Pi `sudo make test` runs it (needs
  writable `/dev/uinput`, hence sudo). `make test-deps` installs pytest into
  the venv first if it's missing.

## key gotchas

1. **Input devices need root.** The service runs as `pi`, but reading
   `/dev/input/event*` requires either `input` group membership or running with
   appropriate capabilities. The systemd unit handles this; manual testing under
   a non-root shell will see EACCES.

2. **LIRC boot config is a foot-gun.** `/boot/config.txt` controls whether GPIO
   18 is in transmit (`gpio-ir-tx`) or receive (`gpio-ir`) mode. Recording new
   IR codes requires switching to receive mode and rebooting; forgetting to
   switch back leaves the IR blaster non-functional.

3. **QLC+ lives on a different host and may be down; the keypad must not
   notice.** Light keys only record the wanted mode and return
   (`Remote.send_spotlight_mode`); one worker task makes the blocking QLC+ call
   in a thread with a `QLC_TIMEOUT_SECONDS` bound, one call at a time, latest
   request wins, every failure logged. Never call the `qlcplus` client (or
   anything else that can block on the network) on the event loop: it freezes
   every key, including a volume key-release. If lights stop responding, check
   the QLC+ service on that host before suspecting this repo
   (`systemctl status qlcplus` there).

4. **Hold-to-repeat keys** (volume up/down) send IR synchronously inside the
   key handler, unlike the macro keys, which run as tasks. `Coordinator.holding`
   is True only between a `send_start` that succeeded and its release, and is
   cleared even when `send_stop` raises. A key pressed while a macro task is
   still sending is dropped, volume included: there is one IR transmitter.

5. **The lircd socket can desync.** If a `send_stop()` races lircd's repeat
   handling (lircd logs `busy: repeating` in `journalctl -u lircd`), the
   client's socket goes permanently out of sync — every later lirc command
   times out after 5s while a fresh connection (`irsend`) works fine. Each
   device supervisor contains whatever a key handler raises (`TimeoutError`,
   any `lirc.exceptions.LircError`) and recreates the connection via
   `fresh_lirc_client()` without dropping keypad input. If volume buttons stay
   dead anyway, `make restart` and check `/tmp/volume_controller.log` for
   repeated `key handler failed`.

6. **Each keypad is supervised independently — keep it that way.**
   `src/device_supervisor.py` runs one open→read→recover loop per device
   (`supervise_device`), so unplugging one keypad never stops another. The
   supervisors are siblings in one `asyncio.TaskGroup`, which cancels all of
   them on the first exception that escapes one: nothing a device or a key
   handler does may raise out of `supervise_device`. Don't refactor the devices
   into a shared read loop or a single up-front open. `supervise_device`
   injects its hardware/lirc pieces (imports neither evdev nor lirc), so it's
   unit-testable off-Pi; `sudo make test` on the Pi also runs a real-uinput
   unplug/recovery integration test.

## production-critical reminder

Never commit `.env` or any token: this repo is public, so everything
site-specific (hosts, tokens, entity ids) is environment-only.

This service is the primary AV interface in the home — when it's broken, nobody
can change the volume or switch inputs without finding a phone/laptop. Before pushing
changes that affect button mappings or service startup, `make debug` locally on
the Pi.
