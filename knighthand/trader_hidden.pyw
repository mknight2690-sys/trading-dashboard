# Hidden Polymarket trader launcher (Windows): no console window.
import os, runpy, sys
ROOT = os.path.dirname(os.path.abspath(__file__))
TRADER = os.environ.get("KNIGHTHAND_TRADER_DIR") or os.path.join(ROOT, "..", "polymarket-trader")
TRADER = os.path.abspath(TRADER)
os.chdir(TRADER)
sys.path.insert(0, TRADER)
sys.argv = [os.path.join(TRADER, "bill_bet_hand.py")]
runpy.run_path(sys.argv[0], run_name="__main__")
