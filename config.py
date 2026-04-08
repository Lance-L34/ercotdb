import os
from dotenv import load_dotenv

load_dotenv()

ERCOT_API_BASE = "https://api.ercot.com/api/public-reports"
ERCOT_API_KEY = os.getenv("ERCOT_API_KEY", "")

DATABASE_PATH = os.getenv("DATABASE_PATH", "ercotdb.sqlite")

DEMO_MODE = os.getenv("DEMO_MODE", "true").lower() in ("1", "true", "yes")

_default_interval = "20" if DEMO_MODE else "300"
FETCH_INTERVAL_SECONDS = int(os.getenv("FETCH_INTERVAL_SECONDS", _default_interval))

PRICE_HISTORY_HOURS = int(os.getenv("PRICE_HISTORY_HOURS", "24"))

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))

# Settlement points to track
SETTLEMENT_POINTS = [
    "HB_HUBAVG",
    "HB_NORTH",
    "HB_SOUTH",
    "HB_WEST",
    "HB_HOUSTON",
    "HB_PAN",
    "LZ_NORTH",
    "LZ_SOUTH",
    "LZ_WEST",
    "LZ_HOUSTON",
]

# Price display thresholds ($/MWh) — used for color coding
PRICE_TIER_LOW    =    0   # below = negative (purple)
PRICE_TIER_NORMAL =   50   # below = normal (green)
PRICE_TIER_MEDIUM =  100   # below = elevated (yellow-green)
PRICE_TIER_HIGH   =  200   # below = high (amber)
PRICE_TIER_ALERT  =  500   # below = alert (orange)
PRICE_TIER_SPIKE  = 1000   # above = spike (red/flash)
PRICE_HCAP        = 9000   # ERCOT High Sustained Limit
