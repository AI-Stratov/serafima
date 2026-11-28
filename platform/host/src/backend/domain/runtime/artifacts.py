from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ManifestEntry:
    distribution: str
    version: str
    wheel_filename: str
    wheel_sha256: str
    code_sha256: str


@dataclass(frozen=True)
class ArtifactManifest:
    packages: dict[str, ManifestEntry]
