"""Collect trajectories from native benchmark tasks through the shared gym."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from experiments.RQ1.run_evaluation_suite import main

if __name__ == '__main__':
    raise SystemExit(main(training=True))
