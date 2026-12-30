"""Exercise connection settings and credential stores across a process replacement."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from serafima_bridge_stackchan.connection import ManagedVoiceConnectionStore
from serafima_confluence.connection import ManagedConfluenceConnectionStore
from serafima_gitlab.connection import ManagedConnectionStore
from serafima_jira.connection import ManagedJiraConnectionStore
from serafima_mail_calendar.connection import ManagedMailCalendarConnectionStore
from serafima_sentry.connection import ManagedSentryConnectionStore
from serafima_telegram.connection import ManagedTelegramConnectionStore


def connection_snapshots(state: Path, *, configure: bool) -> dict[str, dict]:
    gitlab = ManagedConnectionStore(state / "gitlab-conn")
    if configure:
        gitlab.replace(
            {
                "base_url": "https://gitlab.example.org",
                "expected_resource_revision": "g1",
                "request_id": "setup-gitlab",
                "token": "sample-gitlab-token",
            }
        )
    snapshot = gitlab.snapshot()
    assert snapshot is not None
    result = {"gitlab": asdict(snapshot)}
    cases = (
        (
            "jira",
            ManagedJiraConnectionStore,
            {"base_url": "https://jira.example.org", "poll_jql": "project = APP"},
        ),
        (
            "confluence",
            ManagedConfluenceConnectionStore,
            {"base_url": "https://wiki.example.org", "default_space": "TEAM"},
        ),
        (
            "sentry",
            ManagedSentryConnectionStore,
            {
                "base_url": "https://sentry.example.org",
                "organization": "demo",
                "projects": ["api", "web"],
            },
        ),
        (
            "mail-calendar",
            ManagedMailCalendarConnectionStore,
            {
                "caldav_enabled": True,
                "caldav_username": "sample-calendar-user",
                "caldav_url": "https://calendar.example.org/team",
                "imap_enabled": True,
                "imap_host": "mail.example.org",
                "imap_username": "sample-mail-user",
                "important_senders": ["team@example.org"],
            },
        ),
        (
            "telegram",
            ManagedTelegramConnectionStore,
            {
                "api_id": 12345,
                "allowed_chats": [{"chat_id": -100123, "mode": "urgent"}],
            },
        ),
        (
            "voice",
            ManagedVoiceConnectionStore,
            {"stt_url": "https://voice.example.org/stt", "ws_enabled": False},
        ),
    )
    secrets = {
        "telegram": json.dumps(
            {"api_hash": "sample-api-hash", "session_string": "sample-session"}
        ),
        "mail-calendar": json.dumps(
            {"imap_password": "sample-imap", "caldav_password": "sample-calendar"}
        ),
    }
    for name, factory, settings in cases:
        store = factory(state / f"{name}-conn")
        if configure:
            before = store.snapshot()
            store.update_settings(
                {
                    **settings,
                    "request_id": f"setup-{name}",
                    "expected_resource_revision": before.settings_revision,
                }
            )
            store.mutate_token(
                instance_id=name,
                capability_sha256="a" * 64,
                request_id=f"token-{name}",
                expected_revision=before.token_revision,
                operation="replace",
                secret=secrets.get(name, f"sample-{name}-credential"),
            )
        if name in secrets:
            assert store.public_status()["configured"], name
        result[name] = asdict(store.snapshot())
    return result


def test_reopen_all_connection_settings_and_credentials(tmp_path: Path) -> None:
    expected = connection_snapshots(tmp_path, configure=True)
    for name, values in expected.items():
        assert any(
            isinstance(value, str) and "sample-" in value for value in values.values()
        ), name
    assert connection_snapshots(tmp_path, configure=False) == expected
