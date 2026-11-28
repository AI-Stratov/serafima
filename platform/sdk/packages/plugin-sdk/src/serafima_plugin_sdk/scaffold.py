from __future__ import annotations

import importlib.metadata
import json
import re
import shutil
import sys
from pathlib import Path

from serafima_plugin_api import ConfigError

from .check import check_project

_DISTRIBUTION = re.compile(r"[a-z][a-z0-9-]{0,63}")
_PACKAGE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_PLUGIN_ID = re.compile(r"[a-z][a-z0-9_.-]{0,127}")
_METADATA_FILE = ".serafima-template.json"


def init_plugin(
    *,
    name: str,
    package: str,
    plugin_id: str,
    title: str,
    template: str,
    source: str,
    output_dir: str,
) -> Path:
    _validate_args(name, package, plugin_id, title, template)
    source_dir = Path(source)
    if not source_dir.is_dir():
        raise ConfigError(f"каталог шаблона не найден: {source_dir}")
    _read_template_metadata(source_dir, template)
    parent = Path(output_dir)
    if not parent.is_dir():
        raise ConfigError(f"родительский каталог не найден: {parent}")
    target = parent / name
    if target.exists():
        raise ConfigError(f"каталог уже существует: {target}")
    _generate(
        source_dir,
        parent,
        {
            "project_name": name,
            "package_name": package,
            "plugin_id": plugin_id,
            "description": title,
            "ui": "yes" if template == "managed-ui" else "no",
        },
    )
    if template != "managed-ui":

        shutil.rmtree(target / "frontend", ignore_errors=True)
    _check_generated(target)
    return target


def _validate_args(
    name: str, package: str, plugin_id: str, title: str, template: str
) -> None:
    if not _DISTRIBUTION.fullmatch(name):
        raise ConfigError(
            "имя distribution: [a-z][a-z0-9-]{0,63}, без нормализации: " + name
        )
    if not _PACKAGE.fullmatch(package):
        raise ConfigError("имя пакета: [a-z][a-z0-9_]{0,63}: " + package)
    if not _PLUGIN_ID.fullmatch(plugin_id):
        raise ConfigError("plugin_id: [a-z][a-z0-9_.-]{0,127}: " + plugin_id)
    if not isinstance(title, str) or not title.strip():
        raise ConfigError("title должен быть непустым")
    if template not in ("service", "managed-ui"):
        raise ConfigError(f"поддерживаются шаблоны service и managed-ui: {template!r}")


def _read_template_metadata(source: Path, template: str) -> dict[str, object]:
    path = source / _METADATA_FILE
    if not path.is_file():
        raise ConfigError(f"в шаблоне нет {_METADATA_FILE}: {source}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{_METADATA_FILE} шаблона не читается: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{_METADATA_FILE} шаблона должен быть объектом")
    kinds = data.get("kinds")
    if kinds is None:
        kinds = [data.get("kind")]
    if not isinstance(kinds, list) or template not in kinds:
        raise ConfigError(f"шаблон не поддерживает вариант: {template!r}")
    _check_compatibility("api_version", "serafima-plugin-api", data)
    _check_compatibility("sdk_version", "serafima-plugin-sdk", data)
    return data


def _check_compatibility(key: str, distribution: str, data: dict[str, object]) -> None:
    spec = data.get(key)
    if not isinstance(spec, str) or not spec:
        raise ConfigError(f"в {_METADATA_FILE} шаблона нет {key}")
    try:
        installed = importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError as exc:
        raise ConfigError(f"{distribution} не установлена") from exc
    if not _version_matches(installed, spec):
        raise ConfigError(f"{distribution} {installed} не удовлетворяет {key}: {spec}")


_VERSION_RELEASE_RE = re.compile(r"\A(\d+(?:\.\d+)*)")


def _parse_release_tuple(raw: str, where: str) -> tuple[int, ...]:
    match = _VERSION_RELEASE_RE.match(raw.strip())
    if match is None:
        raise ConfigError(f"некорректная версия {where}: {raw!r}")
    return tuple(int(item) for item in match.group(1).split("."))


def _version_matches(installed: str, spec: str) -> bool:
    parts = _parse_release_tuple(installed, "установленного пакета")
    for constraint in spec.split(","):
        constraint = constraint.strip()
        for operator in (">=", "<=", "==", ">", "<"):
            if constraint.startswith(operator):
                bound = _parse_release_tuple(constraint[len(operator) :], spec)
                if not _compare(parts, bound, operator):
                    return False
                break
        else:
            raise ConfigError(f"неизвестное ограничение версии: {constraint}")
    return True


def _compare(left: tuple[int, ...], right: tuple[int, ...], operator: str) -> bool:
    size = max(len(left), len(right))
    left = left + (0,) * (size - len(left))
    right = right + (0,) * (size - len(right))
    match operator:
        case ">=":
            return left >= right
        case "<=":
            return left <= right
        case "==":
            return left == right
        case ">":
            return left > right
        case "<":
            return left < right
    raise ConfigError(f"неизвестный оператор: {operator}")


def _generate(source: Path, output_dir: Path, extra: dict[str, str]) -> None:
    try:
        from cookiecutter.main import cookiecutter
    except ImportError as exc:
        raise ConfigError(
            "cookiecutter не установлен: pip install 'serafima-plugin-sdk[scaffold]'"
        ) from exc
    cookiecutter(
        str(source),
        no_input=True,
        extra_context=extra,
        output_dir=str(output_dir),
    )


def _check_generated(target: Path) -> None:
    try:
        check_project(target)
    except ConfigError as exc:
        if "distribution не установлена" in str(exc):
            print(
                f"check пропущен: {exc}. Соберите wheel и установите его,"
                " затем запустите serafima-plugin check",
                file=sys.stderr,
                flush=True,
            )
            return
        raise
