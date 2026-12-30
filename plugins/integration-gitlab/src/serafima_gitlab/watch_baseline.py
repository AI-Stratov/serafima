"""Project-scoped revision baselines for one complete GitLab Watch scan."""

from __future__ import annotations

from collections.abc import Callable

from .watch_contracts import WatchRelation, canonical_sha256


def baseline_key(value: dict, project: dict, iid: int) -> str:
    if project == value["project"]:
        return str(iid)
    return f"{project['project_id']}:{iid}"


def apply_scan(
    value: dict, rows: list[dict], *, pending_limit: int, finished_at: Callable[[], str]
) -> None:
    old = value["baseline"]
    initial = not value["baseline_complete"]
    if (
        initial
        and value["seed_mr_iid"] is not None
        and not any(
            row["mr_iid"] == value["seed_mr_iid"]
            and row.get("project", value["project"]) == value["project"]
            for row in rows
        )
    ):
        seed = value["seed_mr_iid"]
        project = value["project"]
        rows = [
            *rows,
            {
                "mr_iid": seed,
                "mr_url": project["instance_url"]
                + "/"
                + project["path_with_namespace"]
                + f"/-/merge_requests/{seed}",
                "title": f"MR !{seed}",
                "fingerprint": canonical_sha256({"seed": seed}),
                "seed_only": True,
                "head_sha": None,
                "diff_refs": None,
                "updated_at": None,
            },
        ]
    active = {
        baseline_key(value, row.get("project", value["project"]), row["mr_iid"]): row
        for row in rows
    }
    for key, pending in list(value["discoveries"].items()):
        if pending.get("relation") not in {
            WatchRelation.AUTHOR,
            WatchRelation.ASSIGNED,
        }:
            continue
        current = active.get(baseline_key(value, pending["project"], pending["mr_iid"]))
        if current is None or current["fingerprint"] != pending["fingerprint"]:
            del value["discoveries"][key]
    baseline = {}
    for row in rows:
        project = row.get("project", value["project"])
        iid = baseline_key(value, project, row["mr_iid"])
        previous = old.get(iid)
        pin = None if previous is None else previous.get("full_revision")
        candidate = (
            initial
            and row.get("relation") == WatchRelation.ASSIGNED
            or initial
            and project == value["project"]
            and row["mr_iid"] == value["seed_mr_iid"]
            or not initial
            and previous is None
        )
        if previous is not None:
            candidate = (
                candidate
                or previous["head_sha"] is not None
                and row["head_sha"] is not None
                and previous["head_sha"] != row["head_sha"]
                or previous["diff_refs"] is not None
                and row["diff_refs"] is not None
                and previous["diff_refs"] != row["diff_refs"]
            )
        probe = (
            pin is None
            or row["head_sha"] is None
            or previous is not None
            and previous["updated_at"] != row["updated_at"]
        )
        mode = "candidate" if candidate else "baseline" if pin is None else "probe"
        if candidate or probe:
            key = canonical_sha256(
                {
                    "project": project,
                    "iid": row["mr_iid"],
                    "fingerprint": row["fingerprint"],
                }
            )
            if value["discoveries"].get(key, {}).get("mode") == "candidate":
                mode = "candidate"
            pending = len(value["discoveries"]) + sum(
                x["status"] == "pending" for x in value["items"].values()
            )
            if key not in value["discoveries"] and pending >= pending_limit:
                removable = (
                    next(
                        (
                            k
                            for k, v in value["discoveries"].items()
                            if v["mode"] != "candidate"
                        ),
                        None,
                    )
                    if candidate
                    else None
                )
                if removable is not None:
                    del value["discoveries"][removable]
                else:
                    if previous is not None:
                        baseline[iid] = previous
                    continue
            if candidate or pending < 40 or key in value["discoveries"]:
                value["discoveries"][key] = {
                    **row,
                    "mode": mode,
                    "project": dict(project),
                    "watch_revision": value["revision"],
                }
        if not row.get("seed_only"):
            baseline[iid] = {**row, "full_revision": pin}
    for item in value["items"].values():
        if item["status"] not in {"awaiting_confirmation", "pending"} or item.get(
            "relation"
        ) not in {WatchRelation.AUTHOR, WatchRelation.ASSIGNED}:
            continue
        observed = active.get(baseline_key(value, item["project"], item["mr_iid"]))
        if observed is None or (
            observed.get("head_sha")
            and observed["head_sha"] != item["revision"]["head_sha"]
        ):
            item.update(
                status="stale",
                reason_code="revision_changed",
                finished_at=finished_at(),
            )
            value["inbox_revision"] += 1
    value.update(baseline=baseline, baseline_complete=True)
