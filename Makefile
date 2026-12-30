.PHONY: hygiene invariants eval-offline test-pkg check-fast check

hygiene:
	product/.venv/bin/python product/ops/check-public-hygiene.py

invariants:
	bash product/ops/dev-check.sh --invariants

eval-offline:
	product/.venv/bin/python -m evals.run_all

test-pkg:
	@if [ -z "$(PKG)" ]; then echo "Использование: make test-pkg PKG=<имя-плагина|platform/sdk|platform/host|product>" >&2; exit 2; fi
	bash product/ops/dev-check.sh --pkg "$(PKG)"

check-fast:
	bash product/ops/dev-check.sh --fast

check:
	bash product/ops/dev-check.sh
