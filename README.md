# volume-control

Python service that translates keyboard/numpad input into IR commands (via LIRC)
and lighting control (via QLC+) for home AV equipment.

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  Raspberry Pi (this service)                                                │
│                                                                             │
│  USB Numpad/Macropad  ──▶  volume_control.py  ──┬──▶  LIRC  ──▶  IR Blaster │
│                                                 │                           │
│                                                 ├──▶  QLC+ (WebSocket:9999) │
│                                                 │                           │
│                                                 └──▶  Home Assistant (HTTP) │
└─────────────────────────────────────────────────────────────────────────────┘
                                                            │
                              ┌─────────────────────────────┘
                              ▼
┌──────────────────┐  ┌──────────────────┐  ┌──────────────────┐
│  Onkyo Receiver  │  │  Roku TV         │  │  QLC+ Server     │
│  (IR)            │  │  (IR)            │  │  (QLCPLUS_HOST)  │
│                  │  │                  │  │  ↓               │
│  Volume, Input,  │  │  Navigation,     │  │  ADJ Pinspot     │
│  Surround Mode   │  │  Power           │  │  Spotlight       │
└──────────────────┘  └──────────────────┘  └──────────────────┘
```

## Operations (Quick Reference)

All common operations are available via `make`. Run `make help` to see all
commands.

### Service Management

```bash
make status      # Check if service is running
make restart     # Restart after code changes
make logs        # Tail application logs
make logs-service # Tail systemd journal logs
```

### Development

```bash
make debug       # Stop service and run in foreground
make run         # Run in foreground (without stopping service)
make check       # Lint gate + the test suite
make test        # Run the test suite (sudo make test also runs the uinput integration test)
make test-qlc    # Test QLC+ WebSocket connection
make update-qlc  # Update qlcplus library from git (use after changes to qlc-config repo)
```

## Initial Setup

### 1. Create virtual environment and install dependencies

```bash
python3 -m venv .venv
make install
```

### 2. Configure

```bash
cp .env.example .env && chmod 600 .env   # QLC+ host, Home Assistant URL + token
```

### 3. Install the systemd service

```bash
make install-systemd   # Copies service file, enables on boot
make start             # Start the service
```

### 4. (Optional) Shell aliases

Add to `~/.zshrc` or `~/.bashrc`:

```bash
export PATH_TO_VOLUME_CONTROL_REPO="/path/to/volume-control"
source "${PATH_TO_VOLUME_CONTROL_REPO}/src/shell-aliases.sh"
```

This provides `vc` as a shorthand for running make commands from anywhere:

- `vc help` - Show available commands
- `vc start-bg` - Start in background
- `vc logs` - Tail logs
- `vc kill` - Stop running processes

## Deployment

The service runs as a systemd unit (`volume_control.service`).

| File               | Location                                     |
| ------------------ | -------------------------------------------- |
| Service definition | `src/volume_control.service`                 |
| Installed location | `/etc/systemd/system/volume_control.service` |
| Python venv        | `.venv/`                                     |
| Application logs   | `/tmp/volume_controller.log`                 |

### Deployment workflow

From a development checkout (target host in a gitignored `deploy.local.mk`,
see `deploy.local.mk.example`):

```bash
make deploy      # check, push, pull on the Pi, restart, verify active
```

On the Pi itself:

```bash
make restart                  # after a code change
make reload && make restart   # after a service file change
make update-qlc               # after a qlcplus client change in qlc-config
```

### Service configuration

The service is configured to:

- Run as user `pi`
- Auto-restart on failure
- Start on boot (via `WantedBy=multi-user.target`)

## Button Mappings

### Wireless Numpad

```
ESC| X |TAB| =         Function:
---┼---┼---┼---
NUM| / | * |<-         TAB = Spotify dark mode
---┼---┼---┼---        =   = TV power toggle
 7 | 8 | 9 | -         *   = Disco light rainbow FADE
---┼---┼---┼---        <-  = Disco light WHITE
 4 | 5 | 6 | +         7   = Kitchen speakers OFF
---┼---┼---┼---        8   = Kitchen speakers ON
 1 | 2 | 3 |           9   = Active listening (MIDI reactive)
---┴---┼---┤RET        -   = Disco light YELLOW
   0   | . |           4   = TV mode
                       5   = DJ mode
                       +   = Disco light RED
                       1   = Volume DOWN (hold)
                       2   = Volume UP (hold)
                       3   = Disco light OFF
                       0   = Toggle stereo/direct
                       .   = Pause (TV + HA media player)
                       RET = Disco ball motor toggle
```

### 6-Button Wired Macropad

```
 1 | 2 | 3             1 = Volume UP (hold)
---┼---┼---            2 = Toggle stereo/direct
 4 | 5 | 6             4 = Volume DOWN (hold)
                       3, 5, 6 = unassigned
```

The bindings live in `src/coordinator.py`.

## External Dependencies

### QLC+ (Lighting Control)

- **Host:** `QLCPLUS_HOST` from `.env`
- **Port:** 9999 (WebSocket)
- **Functions:** off(0), white(1), red(2), yellow(3)
- **Test:** `make test-qlc`

A light key never waits on QLC+: if that host is down the key press is logged
and dropped after a 1.5 s attempt in the background, and every other key keeps
working.

### Home Assistant (Disco Ball Motor, Pause)

- **Host:** `HA_BASE_URL` from `.env` (token in `HA_TOKEN`)
- **Entities:** `HA_DISCO_ENTITY` (disco-ball key) and `HA_PAUSE_ENTITY`
  (pause key) from `.env`

### LIRC (IR Blaster)

Remote configurations in `remotes/`:

- `onkyo.lircd.conf` - Onkyo receiver
- `roku.lircd.conf` - Roku TV
- `ADJ-REMOTE.lircd.conf` - ADJ disco light's own IR remote (not used by the
  service; the light is driven over DMX by QLC+)

## Development

### Run in foreground for debugging

```bash
make debug    # Stops service and runs in foreground
```

Or manually:

```bash
make stop
.venv/bin/python src/volume_control.py
```

### Debugging input devices

List available input devices:

```bash
ls /dev/input/by-id/
```

Monitor raw input:

```bash
sudo cat /dev/input/event*
```

### Project structure

```
volume-control/
├── src/
│   ├── volume_control.py      # Main entry point, event loop
│   ├── device_supervisor.py   # Per-keypad open → read → recover loop
│   ├── coordinator.py         # Key bindings, hold state
│   ├── remote.py              # IR/QLC+/HTTP command sender
│   ├── logger.py              # Logging configuration
│   └── volume_control.service # Systemd service definition
├── tests/                     # Run anywhere with `make test`
├── remotes/                   # LIRC remote configurations
├── pyproject.toml             # Python dependencies
├── Makefile                   # Common operations
└── README.md
```

## LIRC Configuration

### Test IR commands

```bash
irsend SEND_ONCE onkyo KEY_VOLUMEUP
irsend SEND_ONCE onkyo KEY_VOLUMEDOWN
```

### Boot configuration

Edit `/boot/config.txt`:

```conf
# Receiver (for recording new codes)
dtoverlay=gpio-ir,gpio_pin=17

# Transmitter (normal operation)
dtoverlay=gpio-ir-tx,gpio_pin=18
```

### Recording new IR codes

1. Stop LIRC and switch to receive mode:

   ```bash
   sudo systemctl stop lircd.service
   # Edit /boot/config.txt to enable receiver
   sudo reboot
   ```

2. Record codes:

   ```bash
   sudo irrecord -u -n -d /dev/lirc0 ~/new_remote.lircd.conf
   ```

3. Install the new remote config:

   ```bash
   sudo cp ~/new_remote.lircd.conf /etc/lirc/lircd.conf.d/
   sudo systemctl restart lircd.service
   ```

4. Switch back to transmit mode in `/boot/config.txt` and reboot.

### IR hardware pinout

| Pin | Connection |
| --- | ---------- |
| VCC | 5V power   |
| DAT | GPIO 18    |
| GND | Ground     |

## Troubleshooting

### Service won't start

```bash
make status           # Check service status
make logs-service     # Check systemd logs
make debug            # Run in foreground to see errors
```

### QLC+ connection fails

```bash
make test-qlc         # Test connection
ping $QLCPLUS_HOST    # Check network
```

Verify QLC+ is running with WebSocket enabled (`-w` flag).

### Input device not found

```bash
ls /dev/input/by-id/  # List devices
# Update device path in src/volume_control.py if needed
```
