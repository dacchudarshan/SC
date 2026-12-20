from datetime import datetime
from typing import Any

from .analysis import summarize_sensor_readings


def build_local_observer_report(
    locker_codes: list[str],
    readings: list[dict[str, Any]],
    observed_at: datetime,
    *,
    api_status: str,
    database_status: str,
    stale_after_seconds: int = 15,
) -> dict[str, object]:
    summary = summarize_sensor_readings(
        readings,
        locker_codes,
        observed_at,
        stale_after_seconds=stale_after_seconds,
    )
    status = (
        "HEALTHY"
        if api_status == "HEALTHY"
        and database_status == "HEALTHY"
        and summary["staleLockers"] == 0
        and summary["latestSensorFaults"] == 0
        else "DEGRADED"
    )
    return {
        "status": status,
        "api": api_status,
        "database": database_status,
        "observedAt": observed_at.isoformat(),
        **summary,
    }
