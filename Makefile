export PATH := /opt/homebrew/bin:/usr/local/bin:$(PATH)
SERVER      := $(CURDIR)/magpie_server.py
MAGPIE_LOG  := $(HOME)/Library/Logs/Magpie/magpie.log
DATA_DIR    := $(HOME)/Library/Application Support/Magpie
# Magpie's own Python, with the packages in requirements.txt. The server runs
# on it.
VENV        := $(DATA_DIR)/venv
VENV_PY     := $(VENV)/bin/python
BASE_PY     := $(firstword $(foreach p,python3.13 python3.12 python3.11,$(shell command -v $(p) 2>/dev/null)))
# server-command.json makes the app run the server from this checkout, so a
# Python edit takes effect on `make restart`.
APP_BUILT   := $(CURDIR)/desktop/src-tauri/target/release/bundle/macos/Magpie.app
APP_STAMP   := $(CURDIR)/build/app.built
APP_SOURCES := $(wildcard magpie*.py) stash_form.js magpie.user.js requirements.txt \
               $(shell find desktop/src desktop/src-tauri/src desktop/src-tauri/capabilities -type f ! -name '*.test.ts' 2>/dev/null) \
               desktop/package.json desktop/src-tauri/Cargo.toml desktop/src-tauri/tauri.conf.json
APP         := /Applications/Magpie.app
SERVER_CMD  := $(DATA_DIR)/server-command.json
# A separate LaunchAgent for the server would start a second copy on the same
# port as the app's, so install removes this one if it is present.
OLD_AGENT   := $(HOME)/Library/LaunchAgents/com.magpie.stash-server.plist
# A shell that sends its traffic through a proxy hands those settings to an
# app it opens, and the server could then not reach iBroadcast.
OPEN_APP    := env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY -u all_proxy -u NO_PROXY -u no_proxy open "$(APP)"

.PHONY: install uninstall reinstall start stop restart status check deps app dmg release extension safari-extension logs help \
        ibroadcast-login ibroadcast-status ibroadcast-test-login test test-fast test-ui test-live test-one test-mac userscript quit-app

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
		--add-data "$(CURDIR)/magpie.user.js:." --add-data "$(CURDIR)/stash_form.js:." --collect-all beets --collect-all mediafile --collect-all confuse --collect-data certifi \
		--hidden-import watchdog.observers.fsevents --hidden-import send2trash.mac magpie_server.py
	@cd "$(CURDIR)/desktop" && npm install --no-audit --no-fund --silent && npx tauri build --bundles app --config '{"bundle":{"createUpdaterArtifacts":false}}'
	@mkdir -p "$(dir $(APP_STAMP))" && touch "$(APP_STAMP)"
	@echo "Built: $(APP_BUILT)"

dmg: deps extension ## Build a locally signed Magpie.app (with Safari extension) and Magpie.dmg with Hardened Runtime
	@"$(VENV_PY)" -m pip install --quiet --disable-pip-version-check pyinstaller
	@cd "$(CURDIR)" && "$(VENV)/bin/pyinstaller" --noconfirm --log-level WARN --onedir --name magpie-server \
		--distpath build/server --workpath build/pyinstaller --specpath build \
		--add-data "$(CURDIR)/magpie.user.js:." --add-data "$(CURDIR)/stash_form.js:." --collect-all beets --collect-all mediafile --collect-all confuse --collect-data certifi \
		--hidden-import watchdog.observers.fsevents --hidden-import send2trash.mac magpie_server.py
	@NOTARIZE=0 bash "$(CURDIR)/scripts/release_macos.sh"
	@mkdir -p "$(dir $(APP_STAMP))" && touch "$(APP_STAMP)"

release: deps extension ## Build a Developer ID signed + Apple notarized Magpie.dmg (with Safari extension) and Chrome extension zip
	@"$(VENV_PY)" -m pip install --quiet --disable-pip-version-check pyinstaller
	@cd "$(CURDIR)" && "$(VENV)/bin/pyinstaller" --noconfirm --log-level WARN --onedir --name magpie-server \
		--distpath build/server --workpath build/pyinstaller --specpath build \
		--add-data "$(CURDIR)/magpie.user.js:." --add-data "$(CURDIR)/stash_form.js:." --collect-all beets --collect-all mediafile --collect-all confuse --collect-data certifi \
		--hidden-import watchdog.observers.fsevents --hidden-import send2trash.mac magpie_server.py
	@NOTARIZE=1 bash "$(CURDIR)/scripts/release_macos.sh"
	@mkdir -p "$(dir $(APP_STAMP))" && touch "$(APP_STAMP)"

install: check app ## Install Magpie.app, make it run this checkout's server, and start it
	@launchctl bootout gui/$$(id -u) "$(OLD_AGENT)" 2>/dev/null || true
	@rm -f "$(OLD_AGENT)"
	@$(MAKE) --no-print-directory quit-app
	@rm -rf "$(APP)" && cp -R "$(APP_BUILT)" "$(APP)"
	@printf '["%s", "%s"]\n' "$(VENV_PY)" "$(SERVER)" > "$(SERVER_CMD)"
	@$(OPEN_APP)
	@$(MAKE) --no-print-directory wait-for-server
	@echo "Installed: $(APP) (server: $(SERVER))"

uninstall: ## Quit Magpie and stop it starting at login (the app and your files stay)
	@$(MAKE) --no-print-directory quit-app
	@rm -f "$(HOME)/Library/LaunchAgents/Magpie.plist" "$(OLD_AGENT)"
	@echo "Magpie no longer starts at login. Delete $(APP) to remove it."

reinstall: uninstall install ## Uninstall then install fresh

start: ## Start Magpie, which starts the server
	@$(OPEN_APP)
	@$(MAKE) --no-print-directory wait-for-server

stop: ## Quit Magpie, which stops the server
	@$(MAKE) --no-print-directory quit-app
	@echo "Stopped."

# A quit that doesn't take fails here, instead of leaving the old app running.
quit-app:
	@osascript -e 'quit app "Magpie"' 2>/dev/null || true
	@for i in $$(seq 1 20); do pgrep -qx magpie || exit 0; sleep 0.5; done; \
		echo "Magpie didn't quit."; exit 1

restart: ## Restart the server; Magpie starts it again within seconds
	@pkill -TERM -f "$(SERVER)" 2>/dev/null || pkill -TERM -f "Magpie.app/Contents/Resources/server" 2>/dev/null || true
	@sleep 1
	@pgrep -qx magpie || $(OPEN_APP)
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

$(APP_STAMP): $(APP_SOURCES)
	@$(MAKE) --no-print-directory app

# The functional test's clean Mac (tests/click_test_mac.py): Tart and the macOS
# image, downloaded once. The test boots a fresh copy and installs the
# Magpie.app built from this checkout.
test-mac: deps $(APP_STAMP)
	@test -d "$(APP_BUILT)" || $(MAKE) --no-print-directory app
	@"$(VENV_PY)" "$(CURDIR)/tests/click_test_mac.py"

test-fast: deps ## Run offline unit and local-server tests (no internet, no iBroadcast, no VM)
	@"$(VENV_PY)" "$(CURDIR)/tests/run.py" --suite fast

test-ui: ## Run front-end UI unit tests and TypeScript type check
	@cd "$(CURDIR)/desktop" && npm install --no-audit --no-fund --silent
	@"$(VENV_PY)" "$(CURDIR)/tests/run.py" --suite ui

test-live: check deps test-mac ## Run live YouTube, iBroadcast, and clean-Mac functional tests
	@"$(VENV_PY)" "$(CURDIR)/tests/run.py" --suite live

test: check deps test-mac ## Run every test: offline, UI, live YouTube/iBroadcast, and clean Mac
	@cd "$(CURDIR)/desktop" && npm install --no-audit --no-fund --silent
	@"$(VENV_PY)" "$(CURDIR)/tests/run.py"

test-one: deps ## Run one test, class, or file with only its required prerequisites: make test-one TEST=...
	@test -n "$(TEST)" || { echo "  Name the test: make test-one TEST=<module>[.<Class>[.<test>]]"; exit 1; }
	@case "$(TEST)" in test_functional*) $(MAKE) --no-print-directory check test-mac ;; esac
	@"$(VENV_PY)" "$(CURDIR)/tests/run.py" "$(TEST)"

userscript: deps ## Put Magpie's buttons on YouTube: install magpie.user.js in the browser's Tampermonkey, delete any other Magpie script
	@"$(VENV_PY)" "$(CURDIR)/tests/tampermonkey.py"

extension: ## Build the Chrome/Brave/Edge/Safari MV3 browser extension into build/extension and build/magpie-extension.zip
	@rm -rf "$(CURDIR)/build/extension" "$(CURDIR)/build/magpie-extension.zip"
	@mkdir -p "$(CURDIR)/build/extension/icons"
	@cp "$(CURDIR)/extension/manifest.json" "$(CURDIR)/extension/background.js" "$(CURDIR)/extension/gm_bridge.js" "$(CURDIR)/build/extension/"
	@cp "$(CURDIR)/stash_form.js" "$(CURDIR)/magpie.user.js" "$(CURDIR)/build/extension/"
	@cp "$(CURDIR)/desktop/src-tauri/icons/32x32.png" "$(CURDIR)/desktop/src-tauri/icons/128x128.png" "$(CURDIR)/build/extension/icons/"
	@cd "$(CURDIR)/build/extension" && zip -qr "$(CURDIR)/build/magpie-extension.zip" .
	@echo "Built: $(CURDIR)/build/extension and $(CURDIR)/build/magpie-extension.zip"

safari-extension: extension ## Build and sign the native macOS Safari Web Extension (.appex) into build/safari/
	@bash "$(CURDIR)/scripts/build_safari_extension.sh"

ibroadcast-login: ## Authorize iBroadcast backup (one time, opens a code prompt)
	@python3 -u "$(CURDIR)/magpie_ibroadcast.py" login

ibroadcast-test-login: ## Give the live tests a test account's iBroadcast login (writes .env.test)
	@python3 -u "$(CURDIR)/tests/ibroadcast_login.py"

ibroadcast-status: ## Check whether iBroadcast backup is connected
	@python3 "$(CURDIR)/magpie_ibroadcast.py" status || true
