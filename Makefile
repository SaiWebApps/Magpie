SERVER      := $(CURDIR)/magpie_server.py
MAGPIE_LOG  := $(HOME)/Library/Logs/Magpie/magpie.log
DATA_DIR    := $(HOME)/Library/Application Support/Magpie
# Magpie's own Python, with the packages in requirements.txt. The server runs
# on it; `make deps` creates it from the newest Python 3.11+ on this Mac.
VENV        := $(DATA_DIR)/venv
VENV_PY     := $(VENV)/bin/python
BASE_PY     := $(firstword $(foreach p,python3.13 python3.12 python3.11,$(shell command -v $(p) 2>/dev/null)))
# The desktop app. It keeps the server running on 127.0.0.1:7865 and starts
# at login. server-command.json makes it run the server from this checkout,
# so a Python edit takes effect on `make restart`.
APP_BUILT   := $(CURDIR)/desktop/src-tauri/target/release/bundle/macos/Magpie.app
APP         := /Applications/Magpie.app
SERVER_CMD  := $(DATA_DIR)/server-command.json
# A separate LaunchAgent for the server would start a second copy on the same
# port as the app's, so install removes this one if it is present.
OLD_AGENT   := $(HOME)/Library/LaunchAgents/com.magpie.stash-server.plist

.PHONY: install uninstall reinstall start stop restart status check deps app logs help \
        ibroadcast-login ibroadcast-status test

help: ## Show available targets
	@grep -E '^[a-z].*:.*##' $(MAKEFILE_LIST) | sed 's/:.*## /\t/' | column -t -s '	'

check: ## Install any missing bundled tool (yt-dlp, ffmpeg, ffprobe, deno) and check each runs
	@command -v python3 >/dev/null || { echo "  MISSING: python3"; exit 1; }
	@python3 "$(CURDIR)/magpie_tools.py" install

deps: ## Create Magpie's Python venv and install requirements.txt into it
	@test -x "$(VENV_PY)" || { test -n "$(BASE_PY)" || { echo "  MISSING: Python 3.11 or later"; exit 1; }; "$(BASE_PY)" -m venv "$(VENV)"; }
	@"$(VENV_PY)" -m pip install --quiet --disable-pip-version-check -r "$(CURDIR)/requirements.txt"
	@"$(VENV_PY)" -c "import beets, watchdog, send2trash; print('song index packages: ready (' + __import__('sys').version.split()[0] + ')')"

app: deps ## Build Magpie.app with the server bundled inside it
	@"$(VENV_PY)" -m pip install --quiet --disable-pip-version-check pyinstaller
	@cd "$(CURDIR)" && "$(VENV)/bin/pyinstaller" --noconfirm --log-level WARN --onedir --name magpie-server \
		--distpath build/server --workpath build/pyinstaller --specpath build \
		--add-data "$(CURDIR)/magpie.user.js:." --collect-all beets --collect-all mediafile --collect-all confuse \
		--hidden-import watchdog.observers.fsevents --hidden-import send2trash.mac magpie_server.py
	@cd "$(CURDIR)/desktop" && npm install --no-audit --no-fund --silent && npx tauri build --bundles app
	@echo "Built: $(APP_BUILT)"

install: check app ## Install Magpie.app, make it run this checkout's server, and start it
	@launchctl bootout gui/$$(id -u) "$(OLD_AGENT)" 2>/dev/null || true
	@rm -f "$(OLD_AGENT)"
	@osascript -e 'quit app "Magpie"' 2>/dev/null || true
	@rm -rf "$(APP)" && cp -R "$(APP_BUILT)" "$(APP)"
	@printf '["%s", "%s"]\n' "$(VENV_PY)" "$(SERVER)" > "$(SERVER_CMD)"
	@open "$(APP)"
	@$(MAKE) --no-print-directory wait-for-server
	@echo "Installed: $(APP) (server: $(SERVER))"

uninstall: ## Quit Magpie and stop it starting at login (the app and your files stay)
	@osascript -e 'quit app "Magpie"' 2>/dev/null || true
	@rm -f "$(HOME)/Library/LaunchAgents/Magpie.plist" "$(OLD_AGENT)"
	@echo "Magpie no longer starts at login. Delete $(APP) to remove it."

reinstall: uninstall install ## Uninstall then install fresh

start: ## Start Magpie, which starts the server
	@open "$(APP)"
	@$(MAKE) --no-print-directory wait-for-server

stop: ## Quit Magpie, which stops the server
	@osascript -e 'quit app "Magpie"' 2>/dev/null || true
	@echo "Stopped."

restart: ## Restart the server; Magpie starts it again within seconds
	@pkill -TERM -f "$(SERVER)" 2>/dev/null || pkill -TERM -f "Magpie.app/Contents/Resources/server" 2>/dev/null || true
	@sleep 1
	@pgrep -qx magpie || open "$(APP)"
	@$(MAKE) --no-print-directory wait-for-server

wait-for-server:
	@for i in $$(seq 1 30); do curl -sf http://127.0.0.1:7865/health >/dev/null 2>&1 && { echo "Server is running (port 7865)."; exit 0; }; sleep 0.5; done; \
		echo "Server is NOT responding. See $(MAGPIE_LOG)"; exit 1

status: ## Check if the server is running
	@if curl -sf http://127.0.0.1:7865/health >/dev/null 2>&1; then \
		echo "Server is running (port 7865)."; \
	else \
		echo "Server is NOT responding."; \
		pgrep -qx magpie && echo "Magpie is running; it starts the server again within seconds." || echo "Magpie is not running: make start"; \
	fi

logs: ## Tail the server log
	@tail -f "$(MAGPIE_LOG)"

test: ## Run the server tests (no network; never touches the live server)
	@"$(VENV_PY)" -m unittest discover -s "$(CURDIR)/tests" -v

ibroadcast-login: ## Authorize iBroadcast backup (one time, opens a code prompt)
	@python3 -u "$(CURDIR)/magpie_ibroadcast.py" login

ibroadcast-status: ## Check whether iBroadcast backup is connected
	@python3 "$(CURDIR)/magpie_ibroadcast.py" status || true
