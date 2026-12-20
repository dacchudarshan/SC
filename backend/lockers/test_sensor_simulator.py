from datetime import datetime, timezone
from types import SimpleNamespace

from django.test import SimpleTestCase

from .sensor_simulator import build_sensor_payload


class SoftwareSensorPayloadTests(SimpleTestCase):
    observed_at = datetime(2026, 12, 17, 1, 0, tzinfo=timezone.utc)

    @staticmethod
    def locker(
        code,
        *,
        door="CLOSED",
        distance=35.0,
        ultrasonic_healthy=True,
        magnetic_healthy=True,
    ):
        return SimpleNamespace(
            code=code,
            simulated_door_status=door,
            simulated_distance_cm=distance,
            simulated_ultrasonic_healthy=ultrasonic_healthy,
            simulated_magnetic_healthy=magnetic_healthy,
        )

    def test_each_locker_payload_uses_its_own_inputs_and_identity(self):
        readings = [
            build_sensor_payload(
                self.locker("001", door="OPEN"),
                self.observed_at,
            ),
            build_sensor_payload(
                self.locker("002", distance=12, ultrasonic_healthy=False),
                self.observed_at,
            ),
            build_sensor_payload(
                self.locker("003", magnetic_healthy=False),
                self.observed_at,
            ),
        ]

        self.assertEqual(
            [reading["locker_id"] for reading in readings],
            ["LOCKER_001", "LOCKER_002", "LOCKER_003"],
        )
        self.assertEqual([reading["source"] for reading in readings], ["SOFTWARE_SIMULATED"] * 3)
        self.assertEqual([reading["door_status"] for reading in readings], ["OPEN", "CLOSED", "CLOSED"])
        self.assertEqual([reading["ultrasonic_status"] for reading in readings], ["HEALTHY", "UNHEALTHY", "HEALTHY"])
        self.assertEqual([reading["magnetic_status"] for reading in readings], ["HEALTHY", "HEALTHY", "UNHEALTHY"])
        self.assertEqual([reading["availability"] for reading in readings], ["OCCUPIED"] * 3)

    def test_only_closed_healthy_unoccupied_inputs_are_available(self):
        reading = build_sensor_payload(self.locker("001"), self.observed_at)

        self.assertEqual(reading["availability"], "AVAILABLE")

    def test_invalid_ultrasonic_distance_fails_closed(self):
        reading = build_sensor_payload(
            self.locker("001", distance=1.0),
            self.observed_at,
        )

        self.assertEqual(reading["ultrasonic_status"], "UNHEALTHY")
        self.assertEqual(reading["availability"], "OCCUPIED")
