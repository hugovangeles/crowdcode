"""Where CrowdCode's coding engine lives.

CrowdCode ships its agent engine (opencode, MIT, see THIRD_PARTY_NOTICES.md) pinned to a tested version:
``scripts/setup.sh`` installs it under ``.crowdcode/engine`` in the CrowdCode folder, so the product does not depend on
whatever version a developer happens to have on PATH. ``OPENCODE_BIN`` overrides the path; a globally installed
``opencode`` is the last resort (and the only one when ``CROWDCODE_ENGINE_BUNDLED=false``, as in tests).
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from app.core.config import ROOT_DIR

ENGINE_VERSION = "1.19.6"
ENGINE_DIR = ROOT_DIR / ".crowdcode" / "engine"


def engine_binary() -> str | None:
    if explicit := os.environ.get("OPENCODE_BIN", "").strip():
        return explicit if Path(explicit).exists() else None
    use_bundled = os.environ.get("CROWDCODE_ENGINE_BUNDLED", "true").lower() not in {"0", "false", "no"}
    bundled = ENGINE_DIR / "node_modules" / ".bin" / ("opencode.cmd" if os.name == "nt" else "opencode")
    if use_bundled and bundled.exists():
        return str(bundled)
    return shutil.which("opencode")
