from __future__ import annotations

import importlib
import inspect
import re
from collections.abc import Mapping
from dataclasses import replace
from typing import cast

from serafima_plugin_api import (
    ConfigError,
    Contribution,
    Handler,
    PackageIdentity,
    Plugin,
    canonical_json,
    identify_package,
)

from application.runtime.ports import EnvFactory
from domain.runtime.artifacts import ArtifactManifest, ManifestEntry
from domain.runtime.instance import LoadedInstance
from domain.runtime.profile import PluginSpec, Profile

API_VERSION = "0.1"
_PLUGIN_ID_PATTERN = re.compile(r"[a-z][a-z0-9_.-]{0,127}")
_MANIFEST_PACKAGE_KEYS = {
    "distribution",
    "version",
    "wheel_filename",
    "wheel_sha256",
    "code_sha256",
}


def parse_artifact_manifest(raw: object) -> ArtifactManifest | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ConfigError("artifact manifest должен быть объектом")
    unknown = set(raw) - {"manifest_version", "packages"}
    if unknown:
        raise ConfigError(f"неизвестные поля artifact manifest: {sorted(unknown)}")
    version = raw.get("manifest_version")
    if type(version) is not int or version != 1:
        raise ConfigError("manifest_version должен быть 1")
    packages_raw = raw.get("packages")
    if not isinstance(packages_raw, list):
        raise ConfigError("manifest.packages должен быть массивом")
    packages: dict[str, ManifestEntry] = {}
    for index, item in enumerate(packages_raw):
        entry = _parse_manifest_entry(item, index)
        if entry.distribution in packages:
            raise ConfigError(f"повтор distribution в manifest: {entry.distribution}")
        packages[entry.distribution] = entry
    return ArtifactManifest(packages=packages)


def _parse_manifest_entry(item: object, index: int) -> ManifestEntry:
    where = f"manifest.packages[{index}]"
    if not isinstance(item, dict):
        raise ConfigError(f"{where} должен быть объектом")
    unknown = set(item) - _MANIFEST_PACKAGE_KEYS
    missing = _MANIFEST_PACKAGE_KEYS - set(item)
    if unknown or missing:
        raise ConfigError(
            f"{where}: неизвестные поля {sorted(unknown)},"
            f" отсутствуют {sorted(missing)}"
        )
    for name, value in item.items():
        if not isinstance(value, str) or not value:
            raise ConfigError(f"{where}.{name} должен быть непустой строкой")
    return ManifestEntry(
        distribution=str(item["distribution"]),
        version=str(item["version"]),
        wheel_filename=str(item["wheel_filename"]),
        wheel_sha256=str(item["wheel_sha256"]),
        code_sha256=str(item["code_sha256"]),
    )


def load_instances(
    profile: Profile,
    env_factory: EnvFactory,
    manifest: ArtifactManifest | None = None,
) -> list[LoadedInstance]:
    loaded: list[LoadedInstance] = []
    identities: dict[str, PackageIdentity] = {}
    for spec in profile.plugins:
        module_name, _attribute = spec.factory.split(":")
        identity = identify_package(spec.distribution, module_name)
        identity = _apply_manifest(identity, spec.distribution, manifest)
        plugin = _create_plugin(spec, identity, env_factory)
        plugin_id, provides, requires, optional_requires = _validate_plugin(plugin)
        previous = identities.get(plugin_id)
        if previous is not None and previous != identity:
            raise ConfigError(
                f"plugin_id {plugin_id} занят другим пакетом:"
                f" {previous.distribution} и {identity.distribution}"
            )
        identities[plugin_id] = identity
        _validate_contributions(plugin)
        loaded.append(
            _to_instance(spec, identity, plugin, provides, requires, optional_requires)
        )
    _validate_bindings(loaded)
    return loaded


def _apply_manifest(
    identity: PackageIdentity, distribution: str, manifest: ArtifactManifest | None
) -> PackageIdentity:
    if manifest is None:
        return identity
    entry = manifest.packages.get(distribution)
    if entry is None:
        raise ConfigError(
            f"distribution отсутствует в artifact manifest: {distribution}"
        )
    if entry.version != identity.version:
        raise ConfigError(
            f"версия {distribution} не совпала с manifest:"
            f" {identity.version} != {entry.version}"
        )
    if entry.code_sha256 != identity.code_sha256:
        raise ConfigError(
            f"code digest {distribution} не совпал с manifest при версии"
            f" {identity.version}"
        )
    return replace(identity, wheel_sha256=entry.wheel_sha256)


def _create_plugin(
    spec: PluginSpec, identity: PackageIdentity, env_factory: EnvFactory
) -> Plugin:
    module_name, attribute = spec.factory.split(":")
    try:
        module = importlib.import_module(module_name)
        factory = getattr(module, attribute)
    except (ImportError, AttributeError) as exc:
        raise ConfigError(f"factory не найден: {spec.factory}") from exc
    if not callable(factory):
        raise ConfigError(f"factory не callable: {spec.factory}")
    env = env_factory(spec, identity)
    try:
        return factory(spec.config, env)
    except ConfigError:
        raise
    except Exception as exc:
        raise ConfigError(f"factory {spec.factory} завершился ошибкой: {exc}") from exc


def _validate_plugin(
    plugin: Plugin,
) -> tuple[str, dict[str, Handler], dict[str, str], dict[str, str]]:
    if getattr(plugin, "api_version", None) != API_VERSION:
        raise ConfigError(
            f"api_version не совпал: ожидался {API_VERSION},"
            f" получен {getattr(plugin, 'api_version', None)!r}"
        )
    plugin_id = getattr(plugin, "plugin_id", None)
    if not isinstance(plugin_id, str) or not _PLUGIN_ID_PATTERN.fullmatch(plugin_id):
        raise ConfigError(f"plugin_id недопустим: {plugin_id!r}")
    provides = getattr(plugin, "provides", None)
    if not isinstance(provides, Mapping):
        raise ConfigError("provides должен быть Mapping")
    for contract, handler in provides.items():
        if not isinstance(contract, str) or not contract:
            raise ConfigError(f"имя контракта недопустимо: {contract!r}")
        if not callable(handler) or not _is_async_handler(handler):
            raise ConfigError(f"обработчик {contract} должен быть async callable")
    requires = getattr(plugin, "requires", None)
    if not isinstance(requires, Mapping):
        raise ConfigError("requires должен быть Mapping")
    for alias, contract in requires.items():
        if not isinstance(alias, str) or not isinstance(contract, str):
            raise ConfigError("requires должен быть Mapping[str, str]")
    raw_optional = getattr(plugin, "optional_requires", None)
    optional_requires: dict[str, str] = {}
    if raw_optional is not None:
        if not isinstance(raw_optional, Mapping):
            raise ConfigError("optional_requires должен быть Mapping")
        for alias, contract in raw_optional.items():
            if not isinstance(alias, str) or not isinstance(contract, str):
                raise ConfigError("optional_requires должен быть Mapping[str, str]")
        overlap = sorted(set(requires) & set(raw_optional))
        if overlap:
            raise ConfigError(
                f"optional_requires пересекается с requires: {', '.join(overlap)}"
            )
        optional_requires = dict(raw_optional)
    return (
        plugin_id,
        cast(dict[str, Handler], dict(provides)),
        dict(requires),
        optional_requires,
    )


def _is_async_handler(handler: object) -> bool:
    if inspect.iscoroutinefunction(handler):
        return True
    call = getattr(type(handler), "__call__", None)
    return call is not None and inspect.iscoroutinefunction(call)


def _validate_bindings(instances: list[LoadedInstance]) -> None:
    by_id = {instance.instance_id: instance for instance in instances}
    for instance in instances:
        allowed = {**instance.requires, **instance.optional_requires}
        for alias in instance.requires:
            if alias not in instance.bindings:
                raise ConfigError(
                    f"{instance.instance_id}: для requires alias {alias!r} нет binding"
                )
        for alias, target in instance.bindings.items():
            if alias not in allowed:
                raise ConfigError(f"{instance.instance_id}: лишний binding {alias!r}")
            provider = by_id.get(target)
            if provider is None:
                raise ConfigError(
                    f"{instance.instance_id}: binding {alias!r} указывает на"
                    f" неизвестный экземпляр {target!r}"
                )
            contract = allowed[alias]
            if contract not in provider.provides:
                raise ConfigError(
                    f"{instance.instance_id}: binding {alias!r} указывает на"
                    f" {target}, который не предоставляет {contract}"
                )


def _validate_contributions(plugin: Plugin) -> None:
    contributions = getattr(plugin, "contributions", None)
    if not isinstance(contributions, tuple):
        raise ConfigError("contributions должен быть tuple")
    provides = set(dict(plugin.provides))
    for contribution in contributions:
        _validate_contribution(contribution)
        for contract in contribution.service_contracts:
            if contract not in provides:
                raise ConfigError(
                    f"service_contracts ссылается на неопубликованный контракт:"
                    f" {contract}"
                )


def _validate_contribution(contribution: Contribution) -> None:
    for name in (
        "local_id",
        "kind",
        "contract_version",
        "payload",
        "resources",
        "service_contracts",
    ):
        if not hasattr(contribution, name):
            raise ConfigError(f"у вклада нет поля {name}")
    validate = getattr(contribution, "validate", None)
    if not callable(validate):
        raise ConfigError("у вклада нет validate()")
    try:
        validate()
    except ConfigError:
        raise
    except Exception as exc:
        raise ConfigError(f"validate() вклада завершился ошибкой: {exc}") from exc
    if not isinstance(contribution.resources, tuple):
        raise ConfigError("resources вклада должен быть tuple")
    for resource in contribution.resources:
        for name in ("package", "path", "media_type", "sha256"):
            if not hasattr(resource, name):
                raise ConfigError(f"у ресурса нет поля {name}")
    if not isinstance(contribution.service_contracts, tuple):
        raise ConfigError("service_contracts вклада должен быть tuple")
    try:
        canonical_json(contribution.payload)
    except ValueError as exc:
        raise ConfigError(f"payload вклада не совместим с JSON: {exc}") from exc


def _to_instance(
    spec: PluginSpec,
    identity: PackageIdentity,
    plugin: Plugin,
    provides: dict[str, Handler],
    requires: dict[str, str],
    optional_requires: dict[str, str],
) -> LoadedInstance:
    return LoadedInstance(
        instance_id=spec.id,
        plugin_id=plugin.plugin_id,
        factory=spec.factory,
        artifact=identity,
        plugin=plugin,
        provides=provides,
        requires=requires,
        optional_requires=optional_requires,
        bindings=dict(spec.bindings),
        contributions=tuple(plugin.contributions),
    )
