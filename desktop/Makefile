APP = $(or $(CARGO_TARGET_DIR),target)/release/bundle/macos/Серафима.app
ID = dev.serafima

.PHONY: check tray-check ui-test front-test install tray-bundle tray-install install-legacy

check: ui-test front-test
	cargo fmt --check
	cargo clippy --all-targets -- -D warnings
	cargo test

tray-check: node_modules
	npm run tray:typecheck
	npm run tray:test
	npm run tray:build
	rustfmt --edition 2024 --check src/ui/controller.rs src/ui/tray/*.rs src/bin/serafima-tray.rs
	cargo clippy --offline --bin serafima-tray --lib --tests -- -D warnings
	cargo test --offline --lib ui::tray
	cargo test --offline --bin serafima-tray

tray-bundle: node_modules
	./scripts/install-tray-mac.sh $(TRAY_BUILD_FLAGS) --build-only "$(or $(CARGO_TARGET_DIR),target)/release/bundle/tray/Серафима.app"

tray-install: node_modules
	./scripts/install-tray-mac.sh $(TRAY_BUILD_FLAGS)

ui-test:
	for f in ui/*.js; do node --check $$f || exit 1; done
	node --test tests/ui/*.test.mjs

node_modules: package-lock.json
	npm ci
	touch node_modules

node_modules/playwright-core/.local-browsers: node_modules
	npm run browsers
	touch $@

front-test: node_modules/playwright-core/.local-browsers
	npm run build
	npm test

install: tray-install

install-legacy: node_modules
	@if test -e "/Applications/Серафима.app" && test "$$(plutil -extract CFBundleIdentifier raw "/Applications/Серафима.app/Contents/Info.plist")" != "$(ID)"; then \
		echo "Установлена другая версия приложения. Для обновления трея используйте make install." >&2; exit 1; \
	fi
	cargo tauri build
	codesign --force --deep --sign - --identifier $(ID) -r='designated => identifier "$(ID)"' "$(APP)"
	codesign --verify --strict "$(APP)"
	@set -eu; stage=$$(mktemp -d "/Applications/.serafima-legacy.XXXXXXXX"); \
		trap 'rm -rf "$$stage"' EXIT; \
		ditto "$(APP)" "$$stage/Серафима.app"; \
		xcrun --sdk macosx swift scripts/replace-tray-bundle.swift "$$stage/Серафима.app" "/Applications/Серафима.app" install
	open -a "/Applications/Серафима.app"
