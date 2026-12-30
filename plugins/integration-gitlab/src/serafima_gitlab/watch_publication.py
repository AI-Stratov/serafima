"""Publish one reviewed revision under an explicit Watch policy."""

from __future__ import annotations

from collections.abc import Callable

from serafima_plugin_api import ServiceError

from .domain.ports import SnapshotError
from .infrastructure.reader import GitLabSnapshotReader
from .watch_contracts import PublicationState, identifier
from .watch_reader import WatchReader
from .watch_store import WatchStore


async def publish_review(
    reader: GitLabSnapshotReader,
    store: WatchStore,
    item: dict,
    policy: dict,
    report: dict,
    check_current: Callable[[], None],
) -> None:
    body = report.get("markdown")
    if not isinstance(body, str) or not body.strip():
        return
    await WatchReader(reader).verify_target(item, policy)
    check_current()
    # An interrupted POST has an unknown external outcome and is never replayed.
    if not store.reserve_publication(item["inbox_id"]):
        return
    pin = item["revision"]
    revision_link = f"{item['mr_url']}/diffs?diff_id={pin['version_id']}"
    note = f"### Автоматическое ревью Серафимы\n\nРевизия [`{pin['head_sha'][:12]}`]({revision_link})\n\n{body}"
    try:
        reply = await reader.http.post_json(
            f"/projects/{item['project']['project_id']}/merge_requests/{item['mr_iid']}/notes",
            {"body": note},
        )
        identifier(reply.get("id"))
    except (SnapshotError, ServiceError) as exc:
        rejected = exc.code in {
            "access_denied",
            "unauthorized",
            "not_found",
            "rate_limited",
        }
        state = PublicationState.REJECTED if rejected else PublicationState.UNKNOWN
        store.publication(item["inbox_id"], state, exc.code)
        return
    store.publication(item["inbox_id"], PublicationState.PUBLISHED)
