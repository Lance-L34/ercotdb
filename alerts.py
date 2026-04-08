"""Alert engine: evaluates configured alerts against incoming prices."""

import logging
from datetime import datetime, timezone, timedelta

import database as db

log = logging.getLogger(__name__)


class AlertEngine:
    async def check(self, prices: list[dict]) -> list[dict]:
        """
        Compare new prices against all enabled alerts.
        Respects per-alert cooldown windows.
        Returns list of alert_event dicts for any that fired.
        """
        alerts = await db.get_alerts()
        enabled = [a for a in alerts if a["enabled"]]
        if not enabled:
            return []

        price_map = {p["settlement_point"]: p["price"] for p in prices}
        now = datetime.now(timezone.utc)
        triggered: list[dict] = []

        for alert in enabled:
            sp = alert["settlement_point"]
            if sp not in price_map:
                continue

            current = price_map[sp]
            threshold = alert["threshold"]
            cond = alert["condition"]

            hit = (cond == "above" and current > threshold) or \
                  (cond == "below" and current < threshold)
            if not hit:
                continue

            # Cooldown check
            if alert["last_triggered"]:
                last_ts = datetime.fromisoformat(alert["last_triggered"])
                # Make timezone-aware if naive (stored without tz)
                if last_ts.tzinfo is None:
                    last_ts = last_ts.replace(tzinfo=timezone.utc)
                if now - last_ts < timedelta(minutes=alert["cooldown_minutes"]):
                    continue

            event = {
                "alert_id": alert["id"],
                "alert_name": alert["name"],
                "settlement_point": sp,
                "price": current,
                "threshold": threshold,
                "condition": cond,
            }
            saved = await db.log_alert_event(event)
            await db.set_alert_last_triggered(alert["id"], now.isoformat())
            triggered.append(saved)

            log.warning(
                "ALERT '%s': %s %.2f is %s threshold %.2f",
                alert["name"], sp, current, cond, threshold,
            )

        return triggered
