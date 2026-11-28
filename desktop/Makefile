APP = $(or $(CARGO_TARGET_DIR),target)/release/bundle/macos/Серафима.app
ID = dev.serafima

.PHONY: check tray-check ui-test front-test install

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

install: node_modules
	cargo tauri build
	codesign --force --deep --sign - --identifier $(ID) -r='designated => identifier "$(ID)"' "$(APP)"
	codesign --verify --strict "$(APP)"
	-pkill -x serafima-desktop && sleep 2
	rm -rf "/Applications/Серафима.app"
	cp -R "$(APP)" /Applications/
	open -a "/Applications/Серафима.app"
