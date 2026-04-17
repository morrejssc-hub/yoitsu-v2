"""ArtifactsYaml — large-file S3 reference manifest for yoitsu-v2 bundles.

The Agent writes new files to /volumes/artifacts and updates this YAML.
The Coordinator reads it at prepare time (S3 download) and finalize time
(S3 upload for changed artifacts).
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel


class ArtifactEntry(BaseModel):
    s3_uri: str
    content_hash: str
    updated_by: str = ""
    updated_at: str = ""
    size_bytes: int = 0

    model_config = {"extra": "ignore"}


class ArtifactsYaml(BaseModel):
    artifacts: dict[str, ArtifactEntry] = {}

    model_config = {"extra": "ignore"}


def load_artifacts_yaml(path: Path) -> ArtifactsYaml:
    """Load artifacts.yaml. Returns empty model if file doesn't exist."""
    import yaml
    if not path.exists():
        return ArtifactsYaml()
    with open(path) as f:
        raw = yaml.safe_load(f) or {}
    return ArtifactsYaml.model_validate(raw)


def save_artifacts_yaml(path: Path, model: ArtifactsYaml) -> None:
    """Write artifacts.yaml."""
    import yaml
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        yaml.safe_dump(model.model_dump(), f, default_flow_style=False, sort_keys=True)


def diff_artifacts(old: ArtifactsYaml, new: ArtifactsYaml) -> list[str]:
    """Return names of artifacts that are new or have a changed content_hash."""
    changed = []
    for name, entry in new.artifacts.items():
        old_entry = old.artifacts.get(name)
        if old_entry is None or old_entry.content_hash != entry.content_hash:
            changed.append(name)
    return changed
