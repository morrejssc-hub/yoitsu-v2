from __future__ import annotations

import sys
from pathlib import Path


# Always insert worktree paths at position 0 to take precedence over parent project
_ROOT = Path(__file__).resolve().parent
for _rel in ("contracts/src", "coordinator/src", "ingress/src", "trenni/src", "pasloe/src", "runner/src"):
    _p = str(_ROOT / _rel)
    if _p in sys.path:
        sys.path.remove(_p)
    sys.path.insert(0, _p)
