import dataclasses
from typing import Any

import pytest

from serafima_plugin_api import (
    ConfigError,
    PackageIdentity,
    ResourceRef,
    ServiceError,
    ServiceRef,
)


def test_service_error_envelope_without_result() -> None:
    error = ServiceError(code="failed", message="boom", details={"x": 1})
    assert (error.code, error.message, error.details) == ("failed", "boom", {"x": 1})
    assert not hasattr(error, "result")


def test_service_error_details_are_copied() -> None:
    details: dict[str, Any] = {"x": [1]}
    error = ServiceError("failed", "boom", details)
    details["x"].append(2)
    assert error.details == {"x": [1]}


def test_config_error_is_exception() -> None:
    assert isinstance(ConfigError("x"), Exception)


@pytest.mark.parametrize(
    "ref",
    [
        ResourceRef(package="p", path="a", media_type="text/plain", sha256="s"),
        ServiceRef(instance_id="i", contract="c", host_epoch="e", catalog_revision="r"),
        PackageIdentity(
            distribution="d",
            version="0.1.0",
            root_package="rp",
            source_kind="installed",
            code_sha256="h",
            wheel_sha256=None,
        ),
    ],
)
def test_refs_frozen(ref: object) -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        ref.package = "other"  # type: ignore[attr-defined]
