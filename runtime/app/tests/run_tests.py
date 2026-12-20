"""Run the Sprint 2 test suite: python -I tests/run_tests.py [pattern]  (absolute paths; no cwd reliance)."""
import sys
if sys.platform == 'win32':
    from pathlib import Path
    sys.path.append(str(Path(__file__).resolve().parents[1] / 'windows'))
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

if __name__ == '__main__':
    pattern = sys.argv[1] if len(sys.argv) > 1 else 'test_*.py'
    suite = unittest.defaultTestLoader.discover(str(HERE), pattern=pattern, top_level_dir=str(HERE))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
