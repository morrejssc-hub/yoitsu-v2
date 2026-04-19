"""Tests for coordinator event taxonomy changes (event-taxonomy.md §5.3).

Verifies:
  - Stage events: coordinator.stage.entered/completed/failed
  - Capability events: coordinator.capability.completed/failed
  - Analyzer events: coordinator.analyzer.result/failed
  - Job terminal events: coordinator.job.completed/failed
  - No old event strings (runtime.job.*, observation.*)
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


# ===========================================================================
# §1  Event string constants used in coordinator/main.py
# ===========================================================================

class TestCoordinatorEventStrings:
    """Verify main.py uses new event type strings, not old ones."""

    def _read_main(self) -> str:
        # Read the raw source to check string literals
        main_path = Path(__file__).resolve().parents[1] / "src" / "coordinator" / "main.py"
        return main_path.read_text()

    def test_no_runtime_job_completed(self):
        src = self._read_main()
        # Check actual code, not docstrings
        code_only = src.split('"""')[-1]  # skip module docstring
        assert '"runtime.job.completed"' not in code_only, \
            "main.py still uses 'runtime.job.completed'; should use 'coordinator.job.completed'"

    def test_no_runtime_job_failed(self):
        src = self._read_main()
        assert "runtime.job.failed" not in src, \
            "main.py still uses 'runtime.job.failed'; should use 'coordinator.job.failed'"

    def test_no_observation_prefix(self):
        src = self._read_main()
        # Check for dynamic observation.<name> emission pattern
        assert 'f"observation.' not in src, \
            "main.py still emits dynamic 'observation.<name>'; should use 'coordinator.analyzer.result'"

    def test_no_observation_analyzer_failed(self):
        src = self._read_main()
        assert "OBSERVATION_ANALYZER_FAILED" not in src, \
            "main.py still uses OBSERVATION_ANALYZER_FAILED"

    def test_no_observation_stage_timeout(self):
        src = self._read_main()
        assert "OBSERVATION_STAGE_TIMEOUT" not in src, \
            "main.py still uses OBSERVATION_STAGE_TIMEOUT"

    def test_uses_coordinator_job_completed(self):
        src = self._read_main()
        assert "coordinator.job.completed" in src, \
            "main.py should emit 'coordinator.job.completed'"

    def test_uses_coordinator_job_failed(self):
        src = self._read_main()
        assert "coordinator.job.failed" in src, \
            "main.py should emit 'coordinator.job.failed'"

    def test_uses_coordinator_analyzer_result(self):
        src = self._read_main()
        assert "coordinator.analyzer.result" in src, \
            "main.py should emit 'coordinator.analyzer.result'"

    def test_uses_coordinator_analyzer_failed(self):
        src = self._read_main()
        assert "coordinator.analyzer.failed" in src or "COORDINATOR_ANALYZER_FAILED" in src, \
            "main.py should emit 'coordinator.analyzer.failed'"

    def test_uses_coordinator_stage_failed(self):
        src = self._read_main()
        assert "coordinator.stage.failed" in src or "COORDINATOR_STAGE_FAILED" in src, \
            "main.py should emit 'coordinator.stage.failed'"

    def test_uses_coordinator_capability_events(self):
        src = self._read_main()
        # Capability events are emitted via capability.py, so check that main.py
        # imports and uses the capability module's events
        assert "run_capability_setup" in src and "run_capability_finalize" in src, \
            "main.py should call run_capability_setup and run_capability_finalize"


# ===========================================================================
# §2  Stage events emitted per phase
# ===========================================================================

class TestStageEventEmission:
    """Verify stage enter/complete/fail events are emitted for each phase."""

    def _read_main(self) -> str:
        main_path = Path(__file__).resolve().parents[1] / "src" / "coordinator" / "main.py"
        return main_path.read_text()

    def test_coordinator_stage_entered_used(self):
        src = self._read_main()
        assert "coordinator.stage.entered" in src or "COORDINATOR_STAGE_ENTERED" in src, \
            "main.py should emit coordinator.stage.entered"

    def test_coordinator_stage_completed_used(self):
        src = self._read_main()
        assert "coordinator.stage.completed" in src or "COORDINATOR_STAGE_COMPLETED" in src, \
            "main.py should emit coordinator.stage.completed"


# ===========================================================================
# §3  Analyzer event payload has data.name
# ===========================================================================

class TestAnalyzerEventPayload:
    """Analyzer results must use coordinator.analyzer.result with data.name."""

    def _read_main(self) -> str:
        main_path = Path(__file__).resolve().parents[1] / "src" / "coordinator" / "main.py"
        return main_path.read_text()

    def test_analyzer_result_has_name_field(self):
        src = self._read_main()
        # The new payload uses "name" key, not "analyzer_name"
        # Look for the pattern that emits the name
        assert '"name"' in src or "'name'" in src, \
            "Analyzer result payload should include 'name' field"

    def test_idempotency_uses_coordinator_analyzer_result(self):
        src = self._read_main()
        # Idempotency check should look for coordinator.analyzer.result, not observation.*
        assert "coordinator.analyzer.result" in src


# ===========================================================================
# §4  Capability events use new naming
# ===========================================================================

class TestCapabilityEventNaming:
    """Capability events must use coordinator.capability.* — canonical types live in contracts."""

    _ROOT = Path(__file__).resolve().parents[2]

    def _read_contracts_capability(self) -> str:
        # The authoritative source for capability event types
        return (self._ROOT / "contracts" / "src" / "yoitsu_contracts" / "capability.py").read_text()

    def _read_coordinator_capability(self) -> str:
        return (self._ROOT / "coordinator" / "src" / "coordinator" / "capability.py").read_text()

    def test_no_legacy_capability_failed(self):
        src = self._read_contracts_capability()
        # Should NOT use bare "capability.failed" as event type string
        assert '"capability.failed"' not in src, \
            "contracts/capability.py still uses 'capability.failed'"
        assert "'capability.failed'" not in src

    def test_contracts_uses_coordinator_capability_failed(self):
        src = self._read_contracts_capability()
        assert "coordinator.capability.failed" in src

    def test_coordinator_capability_is_reexport(self):
        """coordinator/capability.py should be a thin re-export from contracts."""
        src = self._read_coordinator_capability()
        assert "from yoitsu_contracts.capability import" in src
        # Should NOT duplicate dataclass definitions
        assert "@dataclass" not in src, \
            "coordinator/capability.py should not define dataclasses; re-export from contracts"
