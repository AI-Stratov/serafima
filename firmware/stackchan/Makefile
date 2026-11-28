# Прошивка тела Симы: кадры лица, тесты и сборка.

PIO ?= $(shell command -v pio || echo $(HOME)/.platformio/penv/bin/pio)

.PHONY: frames test build

frames:
	node tools/face.mjs

test:
	$(PIO) test -e native

build:
	$(PIO) run -e cores3
