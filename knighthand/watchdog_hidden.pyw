# Hidden watchdog launcher (Windows): no console window.
import os, runpy, sys
ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
sys.argv = [os.path.join(ROOT, "trader_watchdog.py")]
runpy.run_path(sys.argv[0], run_name="__main__")
