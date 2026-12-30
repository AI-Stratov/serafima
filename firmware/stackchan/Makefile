# Прошивка тела Симы: тесты и сборка.

PIO ?= $(shell command -v pio || echo $(HOME)/.platformio/penv/bin/pio)

.PHONY: test build

test:
	$(PIO) test -e native

build:
	$(PIO) run -e cores3
