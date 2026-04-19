from __future__ import annotations

import sys
from pathlib import Path

# contracts/tests → contracts/src (same level)
_TESTS_DIR = Path(__file__).resolve().parent
_CONTRACTS_DIR = _TESTS_DIR.parent
_SRC = str(_CONTRACTS_DIR / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
