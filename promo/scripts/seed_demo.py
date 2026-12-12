"""Kept for the promo scripts and older notes: the demo data now lives in ``app/demo_seed.py``.

    APP_DATA_DIR=promo/.demo-data python promo/scripts/seed_demo.py
"""

import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
runpy.run_module("app.demo_seed", run_name="__main__")
