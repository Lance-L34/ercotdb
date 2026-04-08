"""
ERCOT price data client.

Priority:
  1. Real ERCOT API (when ERCOT_API_KEY is set)
  2. Realistic simulation (demo / no credentials)

The simulation models:
  - Time-of-day demand curves (morning/evening peaks)
  - Day-of-week patterns (weekend discount)
  - Seasonal adjustment (summer AC load, winter heating)
  - Per-settlement-point basis spreads
  - Correlated noise (shared market shock + SP-specific noise)
  - Occasional price spikes (ERCOT is famous for these)
  - Demo-mode micro-variation between fetches
"""

import random
import logging
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import httpx

from config import (
    ERCOT_API_BASE, ERCOT_API_KEY,
    SETTLEMENT_POINTS, DEMO_MODE, PRICE_HCAP,
)

log = logging.getLogger(__name__)
CST = ZoneInfo("America/Chicago")

# ── Price model constants ─────────────────────────────────────────────────────

BASE_PRICE = 33.0  # $/MWh typical Texas base load price

# Additive hourly pattern (index = hour in CST, 0 = midnight)
HOURLY_DELTA = [
    -14, -17, -20, -22, -20, -12,  # 0–5  overnight valley (high wind)
     18,  45,  55,  42,  32,  26,  # 6–11 morning ramp + business hours
     22,  24,  28,  35,  60,  82,  # 12–17 peak building (AC loads)
     75,  60,  45,  32,  20,  10,  # 18–23 evening decline
]

# $/MWh spread added to each SP on top of HB_HUBAVG
SP_SPREAD = {
    "HB_HUBAVG":   0.0,
    "HB_NORTH":    2.5,
    "HB_SOUTH":    5.5,
    "HB_WEST":    -9.0,   # Wind-heavy; often the cheapest hub
    "HB_HOUSTON":  8.5,
    "HB_PAN":    -16.0,   # Panhandle: massive wind, frequent negative prices
    "LZ_NORTH":    3.2,
    "LZ_SOUTH":    6.0,
    "LZ_WEST":    -7.5,
    "LZ_HOUSTON":  9.5,
}

# Spike config: (probability, low $/MWh, high $/MWh)
SPIKE_TIERS = [
    (0.004, 500,  2000),   # rare big spike
    (0.012, 150,   500),   # occasional medium spike
    (0.030,  60,   150),   # common small spike
]


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _hourly_factor(hour_float: float) -> float:
    h = int(hour_float) % 24
    h2 = (h + 1) % 24
    frac = hour_float - int(hour_float)
    return _lerp(HOURLY_DELTA[h], HOURLY_DELTA[h2], frac)


def _simulate_price(sp: str, ts: datetime, seed_extra: int = 0) -> float:
    ts_cst = ts.astimezone(CST)
    hour_float = ts_cst.hour + ts_cst.minute / 60

    # ── deterministic seed per 5-min interval ────────────────────────────────
    interval_seed = int(ts.timestamp() // 300) + seed_extra
    market_rng = random.Random(interval_seed)
    sp_rng = random.Random(interval_seed ^ (hash(sp) & 0xFFFFFF))

    # ── components ───────────────────────────────────────────────────────────
    time_delta = _hourly_factor(hour_float)

    month = ts_cst.month
    if month in (6, 7, 8):
        seasonal = 28.0
    elif month in (12, 1, 2):
        seasonal = 18.0
    else:
        seasonal = 0.0

    weekend = 0.82 if ts_cst.weekday() >= 5 else 1.0
    spread = SP_SPREAD.get(sp, 0.0)

    common_noise = market_rng.gauss(0, 4.0)
    sp_noise = sp_rng.gauss(0, 2.5)

    # ── spike logic ──────────────────────────────────────────────────────────
    spike = 0.0
    r = market_rng.random()
    cumulative = 0.0
    for prob, lo, hi in SPIKE_TIERS:
        cumulative += prob
        if r < cumulative:
            spike = market_rng.uniform(lo, hi)
            break

    price = (BASE_PRICE + time_delta + seasonal + spread + common_noise + sp_noise + spike) * weekend
    return max(-55.0, min(float(PRICE_HCAP), round(price, 2)))


# ── Public API ────────────────────────────────────────────────────────────────

def _current_interval() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(minute=(now.minute // 5) * 5, second=0, microsecond=0)


async def fetch_current_prices() -> list[dict]:
    """Return current prices for all settlement points."""
    if ERCOT_API_KEY:
        try:
            return await _fetch_from_api()
        except Exception as exc:
            log.warning("ERCOT API unavailable, falling back to simulation: %s", exc)

    return _simulate_current(demo_noise=DEMO_MODE)


def _simulate_current(demo_noise: bool = False) -> list[dict]:
    interval = _current_interval()
    now = datetime.now(timezone.utc)
    # Demo: add a small extra seed derived from the actual second so each
    # 20-second fetch looks slightly different within the same 5-min window.
    extra = int(now.timestamp() // 20) if demo_noise else 0

    return [
        {
            "settlement_point": sp,
            "price": _simulate_price(sp, interval, seed_extra=extra),
            "interval_ending": interval.isoformat(),
            "timestamp": now.isoformat(),
        }
        for sp in SETTLEMENT_POINTS
    ]


async def _fetch_from_api() -> list[dict]:
    headers = {"Ocp-Apim-Subscription-Key": ERCOT_API_KEY}
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.get(
            f"{ERCOT_API_BASE}/np6-905-cd/rtd_ind_lmp_elbas",
            headers=headers,
        )
        r.raise_for_status()
        now = datetime.now(timezone.utc)
        return [
            {
                "settlement_point": rec["settlement_point"],
                "price": float(rec["price"]),
                "interval_ending": rec["interval_ending"],
                "timestamp": now.isoformat(),
            }
            for rec in r.json().get("data", [])
            if rec.get("settlement_point") in SETTLEMENT_POINTS
        ]


def generate_history(hours: int = 24) -> list[dict]:
    """Generate simulated price history for DB backfill on startup."""
    now = datetime.now(timezone.utc)
    start = (now - timedelta(hours=hours)).replace(
        minute=((now - timedelta(hours=hours)).minute // 5) * 5,
        second=0, microsecond=0,
    )
    records: list[dict] = []
    ts = start
    while ts <= now:
        for sp in SETTLEMENT_POINTS:
            records.append(
                {
                    "settlement_point": sp,
                    "price": _simulate_price(sp, ts),
                    "interval_ending": ts.isoformat(),
                    "timestamp": ts.isoformat(),
                }
            )
        ts += timedelta(minutes=5)
    return records
