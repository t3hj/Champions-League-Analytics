#!/usr/bin/env python3
"""Entry point: run the CLI from the repository root.

    python run.py refresh
    python run.py table
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from ucl.cli import main

if __name__ == "__main__":
    sys.exit(main())
