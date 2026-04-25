from pathlib import Path

from yoitsu_contracts.bundle import load_bundle_yaml


def test_role_scoped_capabilities_are_loaded_from_roles_section(tmp_path: Path) -> None:
    (tmp_path / "bundle.yaml").write_text(
        """
name: test-bundle
roles:
  names: [worker, auditor, implementer]
  default_entry: worker
  default_exit: worker
  capabilities:
    worker:
      - factorio_server
    auditor:
      - name: factorio_server
    implementer:
      - git
""",
        encoding="utf-8",
    )

    bundle = load_bundle_yaml(tmp_path)

    assert bundle.capabilities_for_role("worker") == ["factorio_server"]
    assert bundle.capabilities_for_role("auditor") == ["factorio_server"]
    assert bundle.capabilities_for_role("implementer") == ["git"]
    assert bundle.capabilities_for_role("optimizer") == []
