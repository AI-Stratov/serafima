
BACKEND_DIR := src/backend

POETRY ?= poetry
POETRY_PATH := --directory $(BACKEND_DIR)

export POETRY_VIRTUALENVS_IN_PROJECT := true
export POETRY_KEYRING_ENABLED := false
export POETRY_CACHE_DIR := $(CURDIR)/.cache/poetry

PYTEST := $(POETRY) $(POETRY_PATH) run python -m pytest

min := 0

.PHONY: help install check test coverage typing run pre-commit-install git-init poetry-info poetry-add poetry-remove
help:
	@echo "Available commands:"
	@echo "make install   			Install dependencies into src/backend/.venv using Poetry"
	@echo "make check     			Run pre-commit hooks on all files"
	@echo "make test      			Run pytest"
	@echo "make coverage  			Run pytest and check test coverage percentage"
	@echo "    Usage: make coverage min=80"
	@echo "make typing    			  Run a typing check mypy"
	@echo "make run       			Start the app on 127.0.0.1:5000 (single worker, no reload)"
	@echo "make poetry-add    			Add a python package in current environment"
	@echo "    Usage: make poetry-add  p=package_name v=version"
	@echo "make poetry-remove  			Remove a python package in current environment"
	@echo "    Usage: make poetry-remove  p=package_name"
	@echo "make git-init  				Initialize Git repository"
	@echo "make pre-commit-install  	Install pre-commit hooks"

poetry-info:
	$(POETRY) $(POETRY_PATH) env info

poetry-add:
	$(POETRY) $(POETRY_PATH) add $(p)==$(v)

poetry-remove:
	$(POETRY) $(POETRY_PATH) remove $(p)

install:
	@echo "Installing dependencies..."
	$(POETRY) $(POETRY_PATH) install --with dev
	@echo "Dependencies installed"

check:
	@echo "Running pre-commit hooks..."
	$(POETRY) $(POETRY_PATH) run pre-commit run --all-files
	@echo "Checks completed"

test:
	@echo "Running tests with pytest..."
	$(PYTEST) ../../tests
	@echo "Tests completed"

coverage:
	@echo "Running tests with coverage..."
	$(PYTEST) ../../tests --cov --cov-report=term-missing --cov-fail-under=$(min)
	@echo "Coverage check completed"

typing:
	@echo "Running mypy..."
	cd $(BACKEND_DIR) && $(POETRY) run mypy --config-file pyproject.toml .
	@echo "Mypy check completed"

run:
	$(POETRY) $(POETRY_PATH) run python -m infrastructure.web.server

git-init:
	git init

pre-commit-install: git-init
	@echo "Running pre commit install..."
	$(POETRY) $(POETRY_PATH) run pre-commit install
	@echo "Install completed"

.DEFAULT_GOAL := help
