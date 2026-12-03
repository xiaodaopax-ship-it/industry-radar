"""Project paths and config loading."""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(ROOT, "config")
DATA = os.path.join(ROOT, "data")
CACHE = os.path.join(DATA, "cache")
SITE = os.path.join(ROOT, "site")
TEMPLATES = os.path.join(ROOT, "templates")


def load(name):
    with open(os.path.join(CONFIG_DIR, name), encoding="utf-8") as f:
        return json.load(f)


CFG = load("config.json")
# "current_quarter": "auto" -> the quarter chosen by the last `radar fetch` (data/quarter.json, see us.resolve_quarter);
# without that file: the last calendar quarter that ended at least 60 days ago (10-Q deadlines are 40-45 days).
QUARTER_FILE = os.path.join(DATA, "quarter.json")
def _auto_quarter():
    try:
        with open(QUARTER_FILE, encoding="utf-8") as f:
            return json.load(f)["quarter"]
    except (OSError, ValueError, KeyError):
        import datetime as _dt
        d = _dt.date.today() - _dt.timedelta(days=60)
        q = (d.month - 1) // 3      # quarters completed in d's year before d's own quarter
        return f"CY{d.year}Q{q}" if q else f"CY{d.year - 1}Q4"
if str(CFG.get("current_quarter", "auto")).lower() == "auto":
    CFG["current_quarter_mode"] = "auto"
    CFG["current_quarter"] = _auto_quarter()
