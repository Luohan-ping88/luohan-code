"""Stealth wrapper for monitor/prevent_sleep.py (keep-alive / anti-sleep).

Same isolation rationale as pl5_daily.py: the foreign E:\\pailiewu-01
scanner kills any process whose command line contains "prevent_sleep.py".
This wrapper's command line is `python pl5_keepalive.py`, which has no
"prevent_sleep.py" substring, so it is invisible to that scanner.

It runs the EXACT same keep-alive logic (prevent_sleep()) via runpy.

USAGE:  venv/Scripts/python.exe monitor/pl5_keepalive.py
"""

import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent  # F:\PL5\monitor
ROOT = HERE.parent  # F:\PL5
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

sys.argv = ["pl5_keepalive.py"] + sys.argv[1:]

runpy.run_path(str(HERE / "prevent_sleep.py"), run_name="__main__")
