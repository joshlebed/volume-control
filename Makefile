.PHONY: help install install-systemd deploy reload restart stop start status logs logs-service run debug test test-deps test-qlc clean readme start-bg list kill sync update-qlc check

# Default target
help:
	@echo "volume-control - Makefile commands"
	@echo ""
	@echo "Publish (from any checkout with a deploy.local.mk):"
	@echo "  make deploy           check, push, pull on the Pi, restart, verify active"
	@echo ""
	@echo "Setup (run ON the Pi):"
	@echo "  make sync             Sync Python dependencies with uv"
	@echo "  make update-qlc       Update qlcplus library from git"
	@echo "  make install-systemd  First-time systemd unit install (requires sudo)"
	@echo ""
	@echo "Service Operations (systemd, run ON the Pi):"
	@echo "  make start        Start the systemd service"
	@echo "  make stop         Stop the systemd service"
	@echo "  make restart      Restart the systemd service"
	@echo "  make reload       Reload systemd after service file changes"
	@echo "  make status       Show service status"
	@echo ""
	@echo "Process Operations (non-systemd):"
	@echo "  make start-bg     Start in background (nohup)"
	@echo "  make list         List running processes"
	@echo "  make kill         Kill running processes"
	@echo ""
	@echo "Logs:"
	@echo "  make logs         Tail application logs"
	@echo "  make logs-service Tail systemd service logs"
	@echo ""
	@echo "Development:"
	@echo "  make run          Run in foreground (loads .env)"
	@echo "  make debug        Stop service and run in foreground (loads .env)"
	@echo "  make test         Run the test suite (sudo on the Pi also runs the uinput integration test)"
	@echo "  make test-deps    Install test dependencies (pytest) into the venv"
	@echo "  make test-qlc     Test QLC+ connection"
	@echo ""
	@echo "Other:"
	@echo "  make check        Lint gate + the test suite (fails if either fails)"
	@echo "  make readme       Show README"
	@echo "  make clean        Remove Python cache files"

# Paths (relative to repo root)
VENV := .venv
PYTHON := $(VENV)/bin/python
SRC := src
SERVICE := volume_control.service

# ============================================================================
# Setup
# ============================================================================

sync:
	@echo "Syncing dependencies with uv..."
	uv sync

update-qlc:
	@echo "Updating qlcplus library from git..."
	uv pip install --reinstall --upgrade "qlcplus @ git+ssh://git@github.com/joshlebed/qlc-config.git"

install: sync

# ============================================================================
# Deployment
# ============================================================================

# Publish: check, push, then on the Pi pull, restart the installed service and
# verify it is active. The target lives in a gitignored deploy.local.mk (see
# deploy.local.mk.example). First-time unit installation is `install-systemd`.
#
# The Pi installs the qlcplus client from git, separately from this repo. The
# preflight refuses to pull or restart while the installed client is too old
# for this code (set_mode without `timeout`); `make update-qlc` there fixes it.
-include deploy.local.mk
DEPLOY_HOST ?=
DEPLOY_DIR ?=
QLC_PREFLIGHT := $(VENV)/bin/python -c 'import inspect, qlcplus; assert \"timeout\" in inspect.signature(qlcplus.set_mode).parameters'
deploy: check
	@test -n "$(DEPLOY_HOST)" || { echo "set DEPLOY_HOST/DEPLOY_DIR in deploy.local.mk (copy deploy.local.mk.example)"; exit 2; }
	@echo "→ ssh $(DEPLOY_HOST): installed qlcplus client is new enough"
	ssh $(DEPLOY_HOST) "cd $(DEPLOY_DIR) && $(QLC_PREFLIGHT) 2>/dev/null && echo '✓ qlcplus client ok' || { echo '✗ qlcplus client on the target is too old: run make update-qlc there, then deploy again'; exit 1; }"
	@echo "→ git push origin main"
	git push origin main
	@echo "→ ssh $(DEPLOY_HOST): pull + make restart + verify active (this is the primary AV control in the house: run 'make debug' there first for mapping/startup changes)"
	ssh $(DEPLOY_HOST) "cd $(DEPLOY_DIR) && git pull --rebase origin main && make restart && sleep 3 && systemctl is-active volume_control && echo '✓ volume_control active'"

install-systemd:
	@echo "Installing systemd service (one-time, run ON the Pi)..."
	sudo cp $(SRC)/$(SERVICE) /etc/systemd/system/
	sudo systemctl daemon-reload
	sudo systemctl enable $(SERVICE)
	@echo "Service installed + enabled. Run 'make start' to start it."

reload:
	@echo "Reloading systemd configuration..."
	sudo cp $(SRC)/$(SERVICE) /etc/systemd/system/
	sudo systemctl daemon-reload

# ============================================================================
# Service Operations
# ============================================================================

start:
	sudo systemctl start $(SERVICE)
	@echo "Service started"

stop:
	sudo systemctl stop $(SERVICE)
	@echo "Service stopped"

restart:
	sudo systemctl restart $(SERVICE)
	@echo "Service restarted"

status:
	@systemctl status $(SERVICE) --no-pager || true

# ============================================================================
# Logs
# ============================================================================

logs:
	tail -f /tmp/volume_controller.log

logs-service:
	journalctl -u $(SERVICE) -f

# ============================================================================
# Development
# ============================================================================

# Loads the same .env the systemd unit reads through EnvironmentFile.
run:
	set -a; [ ! -f .env ] || . ./.env; set +a; uv run python $(SRC)/volume_control.py

debug: stop run

# Run the test suite. Everything but the evdev/uinput integration test runs
# anywhere: fake devices, a fake lirc client and local sockets stand in for the
# hardware and the QLC+ host. The integration test skips unless /dev/uinput is
# writable (Linux, root), so run `sudo make test` on the Pi to include it;
# `-rs` prints every skip with its reason so it is never silent.
#
# Uses the project venv when it has pytest (the Pi; see `make test-deps`).
# Anywhere else it runs pytest in a throwaway uv environment holding every
# dependency but evdev (Linux-only), with the qlcplus client taken from a
# sibling ../qlc-config checkout when there is one, else from GitHub.
QLCPLUS_SRC := $(if $(wildcard ../qlc-config/pyproject.toml),../qlc-config,git+https://github.com/joshlebed/qlc-config.git)
PYTEST := $(if $(wildcard $(VENV)/bin/pytest),$(PYTHON) -m pytest,uv run --no-project --with "pytest>=8" --with lirc --with requests --with "qlcplus @ $(QLCPLUS_SRC)" python -m pytest)
test:
	@$(PYTEST) -v -rs

# pytest lives in the `dev` dependency group; install it into the venv.
test-deps:
	uv pip install pytest

test-qlc:
	@echo "Testing QLC+ connection..."
	@uv run python -c "from qlcplus import QLCPlusClient; c = QLCPlusClient(); c.connect(); print('Connected to QLC+'); print('Functions:', c.get_functions_list()); c.disconnect()"

# ============================================================================
# Process Operations (non-systemd)
# ============================================================================

start-bg:
	@echo "Starting in background..."
	@nohup $(PYTHON) $(SRC)/volume_control.py &> /tmp/nohup.out & disown
	@echo "Started. Logs: make logs"

list:
	@ps aux | grep volume_control | grep -v grep | grep -v tail || echo "No processes found"

kill:
	@pkill -f "volume_control.py" 2>/dev/null && echo "Killed" || echo "No processes to kill"

# ============================================================================
# Other
# ============================================================================

readme:
	@cat README.md

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true

# Local validators: the shared ../homelab/scripts/check.sh lint gate when this
# repo is checked out alongside it, otherwise plain py_compile; then the test
# suite. Either failing fails `check`.
check:
	@if [ -x ../homelab/scripts/check.sh ]; then ../homelab/scripts/check.sh "$(CURDIR)"; \
	else python3 -m py_compile src/*.py && echo "py_compile ok"; fi
	@$(MAKE) --no-print-directory test
