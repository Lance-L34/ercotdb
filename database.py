"""SQLite database layer for ERCOT price data, alerts, and alert events."""

import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path

import aiosqlite

from config import DATABASE_PATH

DB_PATH = Path(DATABASE_PATH)

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS prices (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    settlement_point TEXT    NOT NULL,
    price            REAL    NOT NULL,
    interval_ending  TEXT    NOT NULL,
    timestamp        TEXT    NOT NULL,
    UNIQUE(settlement_point, interval_ending)
);

CREATE INDEX IF NOT EXISTS idx_prices_sp_interval
    ON prices(settlement_point, interval_ending DESC);

CREATE TABLE IF NOT EXISTS alerts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT    NOT NULL,
    settlement_point TEXT    NOT NULL,
    condition        TEXT    NOT NULL CHECK(condition IN ('above', 'below')),
    threshold        REAL    NOT NULL,
    enabled          INTEGER NOT NULL DEFAULT 1,
    cooldown_minutes INTEGER NOT NULL DEFAULT 15,
    last_triggered   TEXT,
    created_at       TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS alert_events (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id         INTEGER REFERENCES alerts(id) ON DELETE SET NULL,
    alert_name       TEXT    NOT NULL,
    settlement_point TEXT    NOT NULL,
    price            REAL    NOT NULL,
    threshold        REAL    NOT NULL,
    condition        TEXT    NOT NULL,
    triggered_at     TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_alert_events_ts
    ON alert_events(triggered_at DESC);
"""


async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(SCHEMA)
        await db.commit()


async def upsert_prices(prices: list[dict], replace: bool = False) -> int:
    """Insert prices; replace=True for demo mode (overwrites same interval)."""
    if not prices:
        return 0
    verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.executemany(
            f"{verb} INTO prices (settlement_point, price, interval_ending, timestamp)"
            " VALUES (:settlement_point, :price, :interval_ending, :timestamp)",
            prices,
        )
        await db.commit()
        return cur.rowcount


async def get_recent_prices(hours: int = 24) -> list[dict]:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = sqlite3.Row
        async with db.execute(
            "SELECT settlement_point, price, interval_ending, timestamp"
            " FROM prices"
            " WHERE interval_ending >= ?"
            " ORDER BY interval_ending ASC",
            (cutoff,),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def get_current_prices() -> list[dict]:
    """Latest price for each settlement point."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = sqlite3.Row
        async with db.execute(
            """
            SELECT p.settlement_point, p.price, p.interval_ending, p.timestamp
            FROM prices p
            JOIN (
                SELECT settlement_point, MAX(interval_ending) AS max_ie
                FROM prices
                GROUP BY settlement_point
            ) latest
              ON p.settlement_point = latest.settlement_point
             AND p.interval_ending  = latest.max_ie
            ORDER BY p.settlement_point
            """
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def get_stats(hours: int = 24) -> dict:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = sqlite3.Row

        async with db.execute(
            """
            SELECT MIN(price) AS min_price,
                   MAX(price) AS max_price,
                   AVG(price) AS avg_price
            FROM prices
            WHERE interval_ending >= ? AND settlement_point = 'HB_HUBAVG'
            """,
            (cutoff,),
        ) as cur:
            row = await cur.fetchone()
            stats: dict = dict(row) if row else {"min_price": None, "max_price": None, "avg_price": None}

        async with db.execute(
            """
            SELECT settlement_point,
                   MIN(price) AS min_price,
                   MAX(price) AS max_price,
                   AVG(price) AS avg_price
            FROM prices
            WHERE interval_ending >= ?
            GROUP BY settlement_point
            """,
            (cutoff,),
        ) as cur:
            stats["by_sp"] = [dict(r) for r in await cur.fetchall()]

        return stats


# ── Alerts ────────────────────────────────────────────────────────────────────

async def create_alert(data: dict) -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            """
            INSERT INTO alerts (name, settlement_point, condition, threshold,
                                enabled, cooldown_minutes)
            VALUES (:name, :settlement_point, :condition, :threshold,
                    :enabled, :cooldown_minutes)
            """,
            data,
        ) as cur:
            aid = cur.lastrowid
        await db.commit()
        db.row_factory = sqlite3.Row
        async with db.execute("SELECT * FROM alerts WHERE id = ?", (aid,)) as cur:
            return dict(await cur.fetchone())


async def get_alerts() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = sqlite3.Row
        async with db.execute(
            "SELECT * FROM alerts ORDER BY created_at DESC"
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def update_alert(alert_id: int, data: dict) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            UPDATE alerts
            SET name=:name, settlement_point=:settlement_point,
                condition=:condition, threshold=:threshold,
                enabled=:enabled, cooldown_minutes=:cooldown_minutes
            WHERE id=:id
            """,
            {**data, "id": alert_id},
        )
        await db.commit()
        db.row_factory = sqlite3.Row
        async with db.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def delete_alert(alert_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("DELETE FROM alerts WHERE id = ?", (alert_id,))
        await db.commit()
        return cur.rowcount > 0


async def set_alert_last_triggered(alert_id: int, ts: str) -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE alerts SET last_triggered = ? WHERE id = ?", (ts, alert_id)
        )
        await db.commit()


# ── Alert events ──────────────────────────────────────────────────────────────

async def log_alert_event(event: dict) -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            """
            INSERT INTO alert_events
                (alert_id, alert_name, settlement_point, price, threshold, condition)
            VALUES (:alert_id, :alert_name, :settlement_point, :price, :threshold, :condition)
            """,
            event,
        ) as cur:
            eid = cur.lastrowid
        await db.commit()
        db.row_factory = sqlite3.Row
        async with db.execute(
            "SELECT * FROM alert_events WHERE id = ?", (eid,)
        ) as cur:
            return dict(await cur.fetchone())


async def get_alert_events(limit: int = 100) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = sqlite3.Row
        async with db.execute(
            "SELECT * FROM alert_events ORDER BY triggered_at DESC LIMIT ?",
            (limit,),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]
