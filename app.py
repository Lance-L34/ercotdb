"""
ERCOT Real-Time Price Dashboard — FastAPI application.

Endpoints
─────────
GET  /                       → dashboard UI
GET  /api/prices/current     → latest price per settlement point
GET  /api/prices/history     → price history (default 24 h)
GET  /api/stats              → 24 h market statistics
GET  /api/alerts             → list configured alerts
POST /api/alerts             → create alert
PUT  /api/alerts/{id}        → update alert
DEL  /api/alerts/{id}        → delete alert
GET  /api/alert-events       → recent alert event log
WS   /ws                     → real-time price + alert stream
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import database as db
from alerts import AlertEngine
from config import (
    DEMO_MODE, FETCH_INTERVAL_SECONDS, PRICE_HISTORY_HOURS,
    HOST, PORT,
)
from ercot_client import fetch_current_prices, generate_history

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
)
log = logging.getLogger(__name__)

alert_engine = AlertEngine()


# ── WebSocket connection manager ──────────────────────────────────────────────

class ConnectionManager:
    def __init__(self) -> None:
        self._connections: list[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._connections.append(ws)
        log.info("WS client connected  (total: %d)", len(self._connections))

    def disconnect(self, ws: WebSocket) -> None:
        self._connections.discard(ws) if hasattr(self._connections, "discard") \
            else self._connections.remove(ws) if ws in self._connections else None
        log.info("WS client disconnected (total: %d)", len(self._connections))

    async def broadcast(self, payload: dict) -> None:
        dead: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            if ws in self._connections:
                self._connections.remove(ws)


manager = ConnectionManager()


# ── Background fetch loop ─────────────────────────────────────────────────────

async def fetch_loop() -> None:
    log.info(
        "Price fetch loop started (interval=%ds  demo=%s)",
        FETCH_INTERVAL_SECONDS, DEMO_MODE,
    )
    while True:
        try:
            await _fetch_and_broadcast()
        except Exception:
            log.exception("Error in fetch loop")
        await asyncio.sleep(FETCH_INTERVAL_SECONDS)


async def _fetch_and_broadcast() -> None:
    prices = await fetch_current_prices()
    await db.upsert_prices(prices, replace=DEMO_MODE)

    current = await db.get_current_prices()
    stats   = await db.get_stats()
    events  = await alert_engine.check(prices)

    await manager.broadcast({
        "type": "price_update",
        "prices": current,
        "stats": stats,
        "new_points": prices,
    })

    for event in events:
        await manager.broadcast({"type": "alert_triggered", "event": event})


# ── Application lifespan ──────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(application: FastAPI):
    await db.init_db()
    log.info("Backfilling %d h of price history…", PRICE_HISTORY_HOURS)
    history = generate_history(PRICE_HISTORY_HOURS)
    n = await db.upsert_prices(history, replace=False)
    log.info("Inserted %d historical price records", n)

    task = asyncio.create_task(fetch_loop())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


# ── FastAPI app ───────────────────────────────────────────────────────────────

app = FastAPI(title="ERCOT Real-Time Price Dashboard", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/", include_in_schema=False)
async def root():
    return FileResponse("static/index.html")


# ── Price endpoints ───────────────────────────────────────────────────────────

@app.get("/api/prices/current")
async def get_current():
    return await db.get_current_prices()


@app.get("/api/prices/history")
async def get_history(hours: int = 24):
    return await db.get_recent_prices(min(max(hours, 1), 168))


@app.get("/api/stats")
async def get_stats(hours: int = 24):
    return await db.get_stats(hours)


# ── Alert endpoints ───────────────────────────────────────────────────────────

@app.get("/api/alerts")
async def list_alerts():
    return await db.get_alerts()


@app.post("/api/alerts", status_code=201)
async def create_alert(body: dict):
    required = {"name", "settlement_point", "condition", "threshold"}
    missing = required - body.keys()
    if missing:
        raise HTTPException(400, f"Missing fields: {missing}")
    if body["condition"] not in ("above", "below"):
        raise HTTPException(400, "condition must be 'above' or 'below'")
    body.setdefault("enabled", 1)
    body.setdefault("cooldown_minutes", 15)
    return await db.create_alert(body)


@app.put("/api/alerts/{alert_id}")
async def update_alert(alert_id: int, body: dict):
    result = await db.update_alert(alert_id, body)
    if result is None:
        raise HTTPException(404, "Alert not found")
    return result


@app.delete("/api/alerts/{alert_id}")
async def delete_alert(alert_id: int):
    if not await db.delete_alert(alert_id):
        raise HTTPException(404, "Alert not found")
    return {"deleted": alert_id}


@app.get("/api/alert-events")
async def get_alert_events(limit: int = 100):
    return await db.get_alert_events(min(max(limit, 1), 500))


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await manager.connect(ws)
    try:
        # Hydrate new client with current state
        await ws.send_json({
            "type": "initial_data",
            "history":      await db.get_recent_prices(PRICE_HISTORY_HOURS),
            "current":      await db.get_current_prices(),
            "stats":        await db.get_stats(),
            "alerts":       await db.get_alerts(),
            "alert_events": await db.get_alert_events(50),
            "demo_mode":    DEMO_MODE,
            "fetch_interval": FETCH_INTERVAL_SECONDS,
        })

        # Keep connection alive; handle client → server messages
        while True:
            try:
                msg = await asyncio.wait_for(ws.receive_json(), timeout=30)
                if msg.get("type") == "ping":
                    await ws.send_json({"type": "pong"})
            except asyncio.TimeoutError:
                await ws.send_json({
                    "type": "heartbeat",
                    "ts": datetime.now(timezone.utc).isoformat(),
                })

    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("WebSocket error")
    finally:
        manager.disconnect(ws)


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host=HOST, port=PORT, reload=True)
