import math
from datetime import datetime

from .models import Locker

SOFTWARE_SIMULATED_SOURCE = "SOFTWARE_SIMULATED"
PARCEL_DISTANCE_CM = 15.0


def build_sensor_payload(locker: Locker, observed_at: datetime) -> dict[str, object]:
    locker_id = "LOCKER_{}".format(locker.code)
    door_status = locker.simulated_door_status
    if door_status not in ("OPEN", "CLOSED"):
        raise ValueError("simulated door state is invalid")

    raw_distance = locker.simulated_distance_cm
    try:
        distance_cm = None if raw_distance is None else float(raw_distance)
    except (TypeError, ValueError) as error:
        raise ValueError("simulated distance is invalid") from error
    if distance_cm is not None and (
        not math.isfinite(distance_cm) or not 0 <= distance_cm <= 400
    ):
        raise ValueError("simulated distance must be between 0 and 400 cm")

    ultrasonic_healthy = (
        locker.simulated_ultrasonic_healthy is True
        and distance_cm is not None
        and 2 <= distance_cm <= 400
    )
    magnetic_healthy = locker.simulated_magnetic_healthy is True
    availability = (
        "AVAILABLE"
        if (
            door_status == "CLOSED"
            and ultrasonic_healthy
            and magnetic_healthy
            and distance_cm is not None
            and distance_cm >= PARCEL_DISTANCE_CM
        )
        else "OCCUPIED"
    )
    timestamp = observed_at.isoformat()

    return {
        "locker_id": locker_id,
        "door_status": door_status,
        "ultrasonic_status": "HEALTHY" if ultrasonic_healthy else "UNHEALTHY",
        "distance_cm": distance_cm,
        "magnetic_status": "HEALTHY" if magnetic_healthy else "UNHEALTHY",
        "magnetic_contact_status": door_status,
        "availability": availability,
        "source": SOFTWARE_SIMULATED_SOURCE,
        "timestamp": timestamp,
        "event_id": "SOFTWARE_SIMULATED:{}:{}".format(locker_id, timestamp),
    }
