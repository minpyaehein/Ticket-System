"""Make the repository root importable during pytest collection."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
