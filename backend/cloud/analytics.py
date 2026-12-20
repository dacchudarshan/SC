import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.db import DatabaseError

from local_service.analysis import summarize_sensor_readings
from lockers.models import Locker, LockerSensorReading


logger = logging.getLogger(__name__)


def cloud_sensor_history(now: datetime) -> dict[str, object]:
    alias = settings.CLOUD_DATABASE_ALIAS
    if not alias or alias not in settings.DATABASES:
        return {
            "status": "NOT_CONFIGURED",
            "summary": None,
        }

    try:
        locker_codes = list(
            Locker.objects.using(alias).values_list("code", flat=True)
        )
        readings = list(
            LockerSensorReading.objects.using(alias)
            .filter(received_at__gte=now - timedelta(hours=24))
            .values(
                "locker__code",
                "source",
                "received_at",
                "ultrasonic_status",
                "magnetic_status",
            )
        )
    except DatabaseError:
        logger.exception("Cloud observer history query failed for alias %s.", alias)
        return {
            "status": "UNAVAILABLE",
            "summary": None,
        }

    normalized_readings = [
        {
            "locker_code": reading["locker__code"],
            "source": reading["source"],
            "timestamp": reading["received_at"],
            "ultrasonic_status": reading["ultrasonic_status"],
            "magnetic_status": reading["magnetic_status"],
        }
        for reading in readings
    ]
    return {
        "status": "HEALTHY",
        "summary": summarize_sensor_readings(
            normalized_readings,
            locker_codes,
            now,
        ),
    }
