"""SQLite rule store and safe markdown knowledge loader."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from serafima_plugin_api import JsonObject, ServiceError
from serafima_plugin_sdk.sqlite_store import (
    CommandReceiptStore,
    immediate_transaction,
    open_plugin_sqlite,
)

from serafima_company_context.contracts import (
    MAX_DOC_BYTES,
    ContextBlockKind,
    RuleToggleRequest,
    RuleUpsertRequest,
)


@dataclass(frozen=True)
class KnowledgeDoc:
    source_ref: str
    kind: ContextBlockKind
    text: str
    truncated: bool


class RuleStore:
    def __init__(self, state_dir: Path) -> None:
        self._db_path = Path(state_dir) / "company_context.sqlite3"
        self._conn: sqlite3.Connection | None = None
        self._receipts = CommandReceiptStore()

    def open(self) -> None:
        conn = open_plugin_sqlite(self._db_path)
        with immediate_transaction(conn):
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS owner_rules (
                    rule_id TEXT PRIMARY KEY,
                    scope_kind TEXT NOT NULL,
                    project_key TEXT,
                    task_kind TEXT,
                    text TEXT NOT NULL,
                    source TEXT NOT NULL,
                    enabled INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rule_ledger_links (
                    rule_id TEXT PRIMARY KEY,
                    unit_id TEXT NOT NULL
                )
                """
            )
            self._receipts.ensure_schema(conn)
        self._conn = conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _require(self) -> sqlite3.Connection:
        if self._conn is None:
            raise ServiceError("unavailable", "Хранилище правил не открыто", {})
        return self._conn

    @staticmethod
    def _row_to_json(row: sqlite3.Row) -> JsonObject:
        return {
            "rule_id": row["rule_id"],
            "scope_kind": row["scope_kind"],
            "project_key": row["project_key"],
            "task_kind": row["task_kind"],
            "text": row["text"],
            "source": row["source"],
            "enabled": bool(row["enabled"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def lookup_request(self, request_id: str) -> JsonObject:
        conn = self._require()
        exists, _, receipt = self._receipts.lookup(conn, request_id)
        if not exists or receipt is None:
            return {"status": "unknown", "request_id": request_id}
        return receipt

    @staticmethod
    def _fingerprint(payload: dict[str, object]) -> str:
        raw = json.dumps(
            payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def upsert(self, request: RuleUpsertRequest) -> JsonObject:
        conn = self._require()
        fp = self._fingerprint(
            {
                "op": "upsert",
                "rule_id": request.rule_id,
                "scope_kind": request.scope_kind.value,
                "project_key": request.project_key,
                "task_kind": request.task_kind,
                "text": request.text,
                "source": request.source,
                "enabled": request.enabled,
            }
        )
        with immediate_transaction(conn):
            cached = self._receipts.check(conn, request.request_id, fp)
            if cached is not None:
                return cached
            now = datetime.now(UTC).isoformat()
            rule_id = request.rule_id or f"rule-{uuid.uuid4().hex[:12]}"
            existing = conn.execute(
                "SELECT created_at FROM owner_rules WHERE rule_id = ?",
                (rule_id,),
            ).fetchone()
            created_at = existing["created_at"] if existing is not None else now
            conn.execute(
                """
                INSERT INTO owner_rules (
                    rule_id, scope_kind, project_key, task_kind,
                    text, source, enabled, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(rule_id) DO UPDATE SET
                    scope_kind = excluded.scope_kind,
                    project_key = excluded.project_key,
                    task_kind = excluded.task_kind,
                    text = excluded.text,
                    source = excluded.source,
                    enabled = excluded.enabled,
                    updated_at = excluded.updated_at
                """,
                (
                    rule_id,
                    request.scope_kind.value,
                    request.project_key,
                    request.task_kind,
                    request.text,
                    request.source,
                    1 if request.enabled else 0,
                    created_at,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM owner_rules WHERE rule_id = ?",
                (rule_id,),
            ).fetchone()
            response: JsonObject = {"status": "ok", "rule": self._row_to_json(row)}
            self._receipts.save(conn, request.request_id, response, fingerprint=fp)
            return response

    def toggle(self, request: RuleToggleRequest) -> JsonObject:
        conn = self._require()
        fp = self._fingerprint(
            {
                "op": "toggle",
                "rule_id": request.rule_id,
                "enabled": request.enabled,
            }
        )
        with immediate_transaction(conn):
            cached = self._receipts.check(conn, request.request_id, fp)
            if cached is not None:
                return cached
            now = datetime.now(UTC).isoformat()
            cursor = conn.execute(
                "UPDATE owner_rules SET enabled = ?, updated_at = ? WHERE rule_id = ?",
                (1 if request.enabled else 0, now, request.rule_id),
            )
            if cursor.rowcount == 0:
                raise ServiceError(
                    "not_found", f"Правило не найдено: {request.rule_id}", {}
                )
            row = conn.execute(
                "SELECT * FROM owner_rules WHERE rule_id = ?",
                (request.rule_id,),
            ).fetchone()
            response: JsonObject = {"status": "ok", "rule": self._row_to_json(row)}
            self._receipts.save(conn, request.request_id, response, fingerprint=fp)
            return response

    def list_rules(
        self, *, include_disabled: bool = True, project_key: str | None = None
    ) -> list[JsonObject]:
        conn = self._require()
        clauses: list[str] = []
        params: list[object] = []
        if not include_disabled:
            clauses.append("enabled = 1")
        if project_key is not None:
            clauses.append("(project_key = ? OR project_key IS NULL)")
            params.append(project_key)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM owner_rules {where} ORDER BY updated_at DESC, rule_id ASC",
            params,
        ).fetchall()
        return [self._row_to_json(row) for row in rows]

    def get_ledger_unit_id(self, rule_id: str) -> str | None:
        conn = self._require()
        row = conn.execute(
            "SELECT unit_id FROM rule_ledger_links WHERE rule_id = ?",
            (rule_id,),
        ).fetchone()
        return str(row["unit_id"]) if row is not None else None

    def set_ledger_unit_id(self, rule_id: str, unit_id: str) -> None:
        conn = self._require()
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO rule_ledger_links (rule_id, unit_id)
                VALUES (?, ?)
                ON CONFLICT(rule_id) DO UPDATE SET unit_id = excluded.unit_id
                """,
                (rule_id, unit_id),
            )

    def clear_ledger_unit_id(self, rule_id: str) -> None:
        conn = self._require()
        with immediate_transaction(conn):
            conn.execute(
                "DELETE FROM rule_ledger_links WHERE rule_id = ?",
                (rule_id,),
            )


class KnowledgeLoader:
    def __init__(self, knowledge_dir: Path | None) -> None:
        self._root = knowledge_dir

    def list_project_keys(self) -> set[str]:
        if self._root is None or not self._root.is_dir():
            return set()
        root = self._root.resolve()
        projects_root = (root / "projects").resolve()
        if not projects_root.is_relative_to(root) or not projects_root.is_dir():
            return set()
        keys: set[str] = set()
        for entry in projects_root.iterdir():
            resolved = entry.resolve()
            if (
                not resolved.is_relative_to(projects_root)
                or not entry.is_dir()
                or entry.name.startswith(".")
            ):
                continue
            keys.add(entry.name)
        return keys

    def load(self, project_key: str | None) -> list[KnowledgeDoc]:
        if self._root is None or not self._root.is_dir():
            return []
        root = self._root.resolve()
        docs: list[KnowledgeDoc] = []
        if project_key is not None:
            projects_root = (root / "projects").resolve()
            if projects_root.is_relative_to(root) and projects_root.is_dir():
                project_dir = (projects_root / project_key).resolve()
                if project_dir.is_relative_to(projects_root) and project_dir.is_dir():
                    docs.extend(
                        self._read_dir(
                            project_dir,
                            root,
                            ContextBlockKind.PROJECT_DOC,
                            f"projects/{project_key}",
                        )
                    )
        company_dir = (root / "company").resolve()
        if company_dir.is_relative_to(root) and company_dir.is_dir():
            docs.extend(
                self._read_dir(
                    company_dir,
                    root,
                    ContextBlockKind.COMPANY_DOC,
                    "company",
                )
            )
        return docs

    def _read_dir(
        self,
        directory: Path,
        root: Path,
        kind: ContextBlockKind,
        prefix: str,
    ) -> list[KnowledgeDoc]:
        items: list[KnowledgeDoc] = []
        for path in sorted(directory.glob("*.md")):
            resolved = path.resolve()
            if not resolved.is_relative_to(directory) or not resolved.is_relative_to(
                root
            ):
                continue
            if not resolved.is_file():
                continue
            try:
                raw = resolved.read_bytes()
            except OSError:
                continue
            truncated = len(raw) > MAX_DOC_BYTES
            clipped = raw[:MAX_DOC_BYTES]
            try:
                text = clipped.decode("utf-8", errors="ignore").strip()
            except UnicodeError:
                continue
            if not text:
                continue
            items.append(
                KnowledgeDoc(
                    source_ref=f"{prefix}/{path.name}",
                    kind=kind,
                    text=text,
                    truncated=truncated,
                )
            )
        return items

    def load_skills(self) -> list[JsonObject]:
        from importlib.resources import files

        by_id: dict[str, JsonObject] = {}
        try:
            bundled = files("serafima_company_context").joinpath("resources", "skills")
            for entry in sorted(bundled.iterdir(), key=lambda p: p.name):
                skill_file = entry.joinpath("SKILL.md")
                if not skill_file.is_file():
                    continue
                raw = skill_file.read_text("utf-8")
                name, description, body = _parse_skill_doc(raw, entry.name)
                by_id[entry.name] = {
                    "id": entry.name,
                    "name": name,
                    "description": description,
                    "body": body,
                }
        except (OSError, FileNotFoundError, ModuleNotFoundError):
            pass

        if self._root is not None and self._root.is_dir():
            root = self._root.resolve()
            skills_dir = (root / "skills").resolve()
            if skills_dir.is_relative_to(root) and skills_dir.is_dir():
                for entry in sorted(skills_dir.iterdir(), key=lambda p: p.name):
                    resolved = entry.resolve()
                    if not resolved.is_relative_to(skills_dir):
                        continue
                    skill_path: Path | None = None
                    skill_id = entry.name
                    if entry.is_dir():
                        cand = entry / "SKILL.md"
                        if cand.is_file():
                            skill_path = cand
                    elif entry.is_file() and entry.suffix == ".md":
                        skill_path = entry
                        skill_id = entry.stem
                    if skill_path is None:
                        continue
                    try:
                        resolved_skill = skill_path.resolve()
                        if (
                            not resolved_skill.is_relative_to(skills_dir)
                            or not resolved_skill.is_file()
                        ):
                            continue
                        raw_bytes = resolved_skill.read_bytes()
                    except OSError:
                        continue
                    if len(raw_bytes) > MAX_DOC_BYTES:
                        continue
                    try:
                        raw = raw_bytes.decode("utf-8")
                    except UnicodeDecodeError:
                        continue
                    name, description, body = _parse_skill_doc(raw, skill_id)
                    by_id[skill_id] = {
                        "id": skill_id,
                        "name": name,
                        "description": description,
                        "body": body,
                    }
        return [by_id[k] for k in sorted(by_id)]


def _parse_skill_doc(raw: str, fallback_name: str) -> tuple[str, str, str]:
    text = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text.startswith("---\n"):
        return fallback_name, "", text
    _, _, remainder = text.partition("---\n")
    front, sep, body = remainder.partition("\n---")
    if not sep:
        return fallback_name, "", text
    name = fallback_name
    description = ""
    for line in front.splitlines():
        key, colon, val = line.partition(":")
        if not colon:
            continue
        clean_key = key.strip()
        clean_val = val.strip().strip('"').strip("'")
        if clean_key == "name" and clean_val:
            name = clean_val
        elif clean_key == "description" and clean_val:
            description = clean_val
    return name, description, body.strip()
