from __future__ import annotations

import json
import keyword
import math
import re
import tomllib
from pathlib import Path

from serafima_plugin_api import ConfigError, JsonObject, json_copy

from domain.runtime.profile import (
    PROFILE_VERSION,
    FailureArea,
    FailureAreas,
    HostSettings,
    PluginSpec,
    Profile,
)

_ID_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_DISTRIBUTION_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,63}")
_PLUGIN_KEYS = {"id", "distribution", "factory", "config", "bindings"}
_HOST_DEFAULTS = {"grace_seconds": 30.0, "cancel_seconds": 5.0, "close_seconds": 5.0}
_TOP_KEYS = {
    "profile_version",
    "host",
    "plugins",
    "entry_plugin",
    "entry_contract",
    "failure_areas",
}


def parse_profile(path: Path) -> Profile:
    try:
        with Path(path).open("rb") as file:
            raw = tomllib.load(file)
    except OSError as exc:
        raise ConfigError(f"профиль не читается: {path}") from exc
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"профиль не является корректным TOML: {exc}") from exc
    return build_profile(raw)


def load_profile_file(path: Path) -> Profile:

    path = Path(path)
    if path.suffix == ".json":
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConfigError(f"профиль не читается: {path}: {exc}") from exc
        return build_profile(raw)
    return parse_profile(path)


def build_profile(raw: object) -> Profile:
    if not isinstance(raw, dict):
        raise ConfigError("профиль должен быть таблицей")
    unknown = set(raw) - _TOP_KEYS
    if unknown:
        raise ConfigError(f"неизвестные поля профиля: {sorted(unknown)}")
    version = raw.get("profile_version")
    if type(version) is not int or version != PROFILE_VERSION:
        raise ConfigError(f"profile_version должен быть {PROFILE_VERSION}")
    host = _parse_host(raw.get("host", {}))
    plugins_raw = raw.get("plugins", [])
    if not isinstance(plugins_raw, list):
        raise ConfigError("plugins должен быть массивом таблиц")
    plugins = tuple(
        _parse_plugin(item, index) for index, item in enumerate(plugins_raw)
    )
    seen: set[str] = set()
    for spec in plugins:
        if spec.id in seen:
            raise ConfigError(f"повтор id плагина: {spec.id}")
        seen.add(spec.id)
    known_ids = seen
    for spec in plugins:
        for alias, target in spec.bindings.items():
            if target not in known_ids:
                raise ConfigError(
                    f"bindings.{alias} плагина {spec.id} указывает на"
                    f" неизвестный экземпляр: {target}"
                )
    entry_plugin = raw.get("entry_plugin")
    entry_contract = raw.get("entry_contract")
    if (entry_plugin is None) != (entry_contract is None):
        raise ConfigError("entry_plugin и entry_contract задаются вместе")
    if entry_plugin is not None:
        if not isinstance(entry_plugin, str) or entry_plugin not in known_ids:
            raise ConfigError(f"entry_plugin не найден: {entry_plugin!r}")
        if not isinstance(entry_contract, str) or not entry_contract:
            raise ConfigError("entry_contract должен быть непустой строкой")
    return Profile(
        host=host,
        plugins=plugins,
        entry_plugin=entry_plugin,
        entry_contract=entry_contract,
        failure_areas=(
            None
            if "failure_areas" not in raw
            else _parse_failure_areas(raw["failure_areas"], known_ids)
        ),
    )


def _ids(value: object, where: str) -> tuple[str, ...]:
    if (
        not isinstance(value, list)
        or not value
        or any(
            not isinstance(item, str) or not _ID_PATTERN.fullmatch(item)
            for item in value
        )
        or len(set(value)) != len(value)
    ):
        raise ConfigError(f"{where}: требуются разные непустые instance IDs")
    return tuple(value)


def _parse_failure_areas(raw: object, known_ids: set[str]) -> FailureAreas:
    if not isinstance(raw, dict) or set(raw) != {"primary_area_id", "areas"}:
        raise ConfigError("Некорректная политика областей отказа")
    primary = raw["primary_area_id"]
    areas = raw["areas"]
    if not isinstance(primary, str) or not _ID_PATTERN.fullmatch(primary):
        raise ConfigError("Не указана основная область")
    if not isinstance(areas, list) or not 1 <= len(areas) <= 64:
        raise ConfigError("Требуется от 1 до 64 областей отказа")
    parsed: list[FailureArea] = []
    assigned: set[str] = set()
    names: set[str] = set()
    for area in areas:
        if not isinstance(area, dict) or set(area) != {
            "area_id",
            "instance_ids",
            "critical_instance_ids",
        }:
            raise ConfigError("Некорректная область отказа")
        name = area["area_id"]
        if (
            not isinstance(name, str)
            or not _ID_PATTERN.fullmatch(name)
            or name in names
        ):
            raise ConfigError("Некорректное имя области отказа")
        members = _ids(area["instance_ids"], "instance_ids")
        critical = _ids(area["critical_instance_ids"], "critical_instance_ids")
        if (
            not set(critical) <= set(members)
            or not set(members) <= known_ids
            or assigned.intersection(members)
        ):
            raise ConfigError("Неоднозначная принадлежность экземпляра области")
        assigned.update(members)
        names.add(name)
        parsed.append(FailureArea(name, members, critical))
    if assigned != known_ids or primary not in names:
        raise ConfigError("Не все экземпляры распределены по областям")
    return FailureAreas(primary, tuple(parsed))


def _parse_host(raw: object) -> HostSettings:
    if not isinstance(raw, dict):
        raise ConfigError("[host] должен быть таблицей")
    unknown = set(raw) - set(_HOST_DEFAULTS)
    if unknown:
        raise ConfigError(f"неизвестные поля [host]: {sorted(unknown)}")
    values: dict[str, float] = {}
    for name, default in _HOST_DEFAULTS.items():
        value = raw.get(name, default)
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ConfigError(f"host.{name} должен быть конечным числом")
        values[name] = float(value)
    if values["grace_seconds"] < 0:
        raise ConfigError("host.grace_seconds должен быть >= 0")
    if values["cancel_seconds"] <= 0:
        raise ConfigError("host.cancel_seconds должен быть > 0")
    if values["close_seconds"] <= 0:
        raise ConfigError("host.close_seconds должен быть > 0")
    return HostSettings(**values)


def _parse_plugin(raw: object, index: int) -> PluginSpec:
    where = f"plugins[{index}]"
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} должен быть таблицей")
    missing = _PLUGIN_KEYS - set(raw)
    if missing:
        raise ConfigError(f"{where}: отсутствуют поля {sorted(missing)}")
    unknown = set(raw) - _PLUGIN_KEYS
    if unknown:
        raise ConfigError(f"{where}: неизвестные поля {sorted(unknown)}")
    plugin_id = raw["id"]
    if not isinstance(plugin_id, str) or not _ID_PATTERN.fullmatch(plugin_id):
        raise ConfigError(
            f"{where}.id не соответствует [a-z][a-z0-9_-]{{0,63}}: {plugin_id!r}"
        )
    distribution = raw["distribution"]
    if not isinstance(distribution, str) or not _DISTRIBUTION_PATTERN.fullmatch(
        distribution
    ):
        raise ConfigError(f"{where}.distribution недопустим: {distribution!r}")
    factory = _parse_factory(raw["factory"], where)
    config = _parse_json_object(raw["config"], f"{where}.config")
    bindings = _parse_bindings(raw["bindings"], f"{where}.bindings")
    return PluginSpec(
        id=plugin_id,
        distribution=distribution,
        factory=factory,
        config=config,
        bindings=bindings,
    )


def _parse_factory(value: object, where: str) -> str:
    if not isinstance(value, str) or value.count(":") != 1:
        raise ConfigError(f"{where}.factory должен быть module:attribute")
    module, attribute = value.split(":")
    if not module or not attribute:
        raise ConfigError(f"{where}.factory должен быть module:attribute")
    for part in [*module.split("."), attribute]:
        if not part.isidentifier() or keyword.iskeyword(part):
            raise ConfigError(f"{where}.factory содержит не идентификатор: {part!r}")
    return value


def _parse_json_object(value: object, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть таблицей")
    try:
        return json_copy(value)
    except ValueError as exc:
        raise ConfigError(f"{where} не совместим с JSON: {exc}") from exc


def _parse_bindings(value: object, where: str) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} должен быть таблицей")
    bindings: dict[str, str] = {}
    for alias, target in value.items():
        if not isinstance(target, str):
            raise ConfigError(f"{where}.{alias} должен быть id экземпляра")
        bindings[alias] = target
    return bindings
