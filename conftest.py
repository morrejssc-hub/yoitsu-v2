from __future__ import annotations

import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parent
for _rel in ("contracts/src", "coordinator/src", "trenni/src"):
    _p = str(_ROOT / _rel)
    if _p not in sys.path:
        sys.path.insert(0, _p)
