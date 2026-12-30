.PHONY: check tray-check tray-bundle tray-install install

check: tray-check

tray-check: node_modules
	npm run tray:typecheck
	npm run tray:test
	npm run tray:build
	rustfmt --edition 2024 --check src/ui/controller.rs src/ui/tray/*.rs src/bin/serafima-tray.rs
	cargo clippy --offline --bin serafima-tray --lib --tests -- -D warnings
	cargo test --offline --lib
	cargo test --offline --bin serafima-tray
	cargo test --offline -p serafima-protocol

tray-bundle: node_modules
	./scripts/install-tray-mac.sh $(TRAY_BUILD_FLAGS) --build-only "$(or $(CARGO_TARGET_DIR),target)/release/bundle/tray/Серафима.app"

tray-install: node_modules
	./scripts/install-tray-mac.sh $(TRAY_BUILD_FLAGS)

node_modules: package-lock.json
	npm ci
	touch node_modules

install: tray-install
