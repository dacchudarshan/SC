from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta


def summarize_sensor_readings(
    readings: Iterable[Mapping[str, object]],
    locker_codes: Iterable[str],
    now: datetime,
    stale_after_seconds: int = 15,
) -> dict[str, object]:
    latest_by_locker: dict[str, Mapping[str, object]] = {}
    source_counts: Counter[str] = Counter()
    recent_count = 0
    history_start = now - timedelta(hours=24)
    stale_before = now - timedelta(seconds=stale_after_seconds)

    for reading in readings:
        locker_code = reading["locker_code"]
        timestamp = reading["timestamp"]
        source = reading["source"]
        if not isinstance(locker_code, str) or not isinstance(timestamp, datetime):
            raise TypeError("Sensor readings require a locker code and datetime timestamp.")
        if not isinstance(source, str):
            raise TypeError("Sensor readings require a source label.")

        if history_start <= timestamp <= now:
            recent_count += 1
            source_counts[source] += 1
        previous = latest_by_locker.get(locker_code)
        if previous is None or timestamp > previous["timestamp"]:
            latest_by_locker[locker_code] = reading

    all_codes = sorted(set(locker_codes))
    stale_codes = [
        code
        for code in all_codes
        if (
            code not in latest_by_locker
            or latest_by_locker[code]["timestamp"] <= stale_before
            or latest_by_locker[code]["timestamp"] > now
        )
    ]
    latest_readings = list(latest_by_locker.values())
    fault_count = sum(
        reading.get("ultrasonic_status") != "HEALTHY"
        or reading.get("magnetic_status") != "HEALTHY"
        for reading in latest_readings
    )

    return {
        "totalLockers": len(all_codes),
        "staleLockers": len(stale_codes),
        "staleLockerCodes": stale_codes,
        "recentReadings24h": recent_count,
        "sourceCounts24h": dict(sorted(source_counts.items())),
        "latestSensorFaults": fault_count,
    }
