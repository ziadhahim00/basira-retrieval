"""Single entry point: python launch.py [--data DIR] <command> ...  (see `python launch.py -h`)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))   # works with `python -I`

from basira.cli import main  # noqa: E402

if __name__ == '__main__':
    main()
