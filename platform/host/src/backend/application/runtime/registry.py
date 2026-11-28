from __future__ import annotations

from typing import Any

from domain.runtime.instance import LoadedInstance


class RuntimeRegistry:
    def __init__(self) -> None:
        self._instances: dict[str, LoadedInstance] = {}

    def install(self, instances: list[LoadedInstance]) -> None:
        for instance in instances:
            if instance.instance_id in self._instances:
                raise RuntimeError(f"экземпляр уже загружен: {instance.instance_id}")
            self._instances[instance.instance_id] = instance

    def get(self, instance_id: str) -> LoadedInstance | None:
        return self._instances.get(instance_id)

    def all(self) -> list[LoadedInstance]:
        return list(self._instances.values())

    def handler(self, instance_id: str, contract: str) -> Any | None:
        instance = self._instances.get(instance_id)
        if instance is None:
            return None
        return instance.provides.get(contract)
