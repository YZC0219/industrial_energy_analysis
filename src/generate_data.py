"""Compatibility entry point for pipelines.ingestion.generate_data."""

import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipelines.ingestion import generate_data as _module

if __name__ == "__main__":
    _module.main()
else:
    sys.modules[__name__] = _module
