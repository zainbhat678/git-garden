"""Allow `python -m git_garden` -- zero-friction when the console
script is not on PATH (fresh venv, locked-down machine, CI)."""
import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
