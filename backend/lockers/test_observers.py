from unittest.mock import MagicMock, patch

from django.conf import settings
from django.db.utils import OperationalError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from cloud.observer import observe_cloud_database
from local_service.analysis import summarize_sensor_readings
from lockers.models import Locker, LockerSensorReading, UserAccount


class SensorSummaryTests(TestCase):
    def test_summary_uses_latest_reading_and_reports_stale_lockers(self):
        now = timezone.now()
        readings = [
            {
                "locker_code": "001",
                "source": "PICO_W",
                "timestamp": now,
                "ultrasonic_status": "UNHEALTHY",
                "magnetic_status": "HEALTHY",
            },
            {
                "locker_code": "001",
                "source": "PICO_W",
                "timestamp": now - timezone.timedelta(minutes=1),
                "ultrasonic_status": "HEALTHY",
                "magnetic_status": "HEALTHY",
            },
            {
                "locker_code": "002",
                "source": "MANUAL",
                "timestamp": now - timezone.timedelta(minutes=5),
                "ultrasonic_status": "HEALTHY",
                "magnetic_status": "HEALTHY",
            },
            {
                "locker_code": "004",
                "source": "PICO_W",
                "timestamp": now + timezone.timedelta(seconds=1),
                "ultrasonic_status": "HEALTHY",
                "magnetic_status": "HEALTHY",
            },
        ]

        summary = summarize_sensor_readings(
            readings,
            ["001", "002", "003", "004"],
            now,
        )

        self.assertEqual(summary["staleLockerCodes"], ["002", "003", "004"])
        self.assertEqual(summary["latestSensorFaults"], 1)
        self.assertEqual(summary["recentReadings24h"], 3)
        self.assertEqual(summary["sourceCounts24h"], {"MANUAL": 1, "PICO_W": 2})


class CloudObserverTests(TestCase):
    def test_cloud_is_not_reported_as_connected_when_unconfigured(self):
        with patch.object(settings, "CLOUD_DATABASE_ALIAS", ""):
            result = observe_cloud_database()

        self.assertEqual(result, {"status": "NOT_CONFIGURED", "database": "not configured"})

    @patch("cloud.observer.connections")
    def test_cloud_database_probe_reports_available(self, connections):
        cursor = MagicMock()
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        connections.__getitem__.return_value = connection

        cloud_databases = {
            "default": settings.DATABASES["default"],
            "cloud": {
                "ENGINE": "django.db.backends.mysql",
                "NAME": "observer-test",
                "USER": "observer-test",
                "PASSWORD": "test-only",
                "HOST": "observer.invalid",
            },
        }
        with (
            patch.object(settings, "CLOUD_DATABASE_ALIAS", "cloud"),
            patch.object(settings, "DATABASES", cloud_databases),
        ):
            result = observe_cloud_database()

        self.assertEqual(result, {"status": "HEALTHY", "database": "available"})
        cursor.execute.assert_called_once_with("SELECT 1")

    @patch("cloud.observer.connections")
    def test_cloud_database_probe_surfaces_unavailable_status(self, connections):
        connection = MagicMock()
        connection.cursor.side_effect = OperationalError("unavailable")
        connections.__getitem__.return_value = connection

        cloud_databases = {
            "default": settings.DATABASES["default"],
            "cloud": {
                "ENGINE": "django.db.backends.mysql",
                "NAME": "observer-test",
                "USER": "observer-test",
                "PASSWORD": "test-only",
                "HOST": "observer.invalid",
            },
        }
        with (
            patch.object(settings, "CLOUD_DATABASE_ALIAS", "cloud"),
            patch.object(settings, "DATABASES", cloud_databases),
            self.assertLogs("cloud.observer", level="ERROR"),
        ):
            result = observe_cloud_database()

        self.assertEqual(result, {"status": "UNAVAILABLE", "database": "unavailable"})


class ObserverStatusApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = UserAccount.objects.create(
            email="observer-admin@example.test",
            name="Observer Admin",
            role=UserAccount.Role.ADMIN,
            password_hash="unused",
        )
        self.locker = Locker.objects.create(
            code="OBS001",
            location="Test",
            sensor_health="HEALTHY",
        )
        LockerSensorReading.objects.create(
            locker=self.locker,
            door_status="CLOSED",
            ultrasonic_status="HEALTHY",
            overall_health="HEALTHY",
            distance_cm=20,
            magnetic_status="HEALTHY",
            magnetic_contact_status="CLOSED",
            availability="AVAILABLE",
            source="PICO_W",
        )

    def test_admin_can_get_local_and_explicitly_unconfigured_cloud_status(self):
        self.client.force_authenticate(user=self.admin)

        response = self.client.get("/api/observers/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["local"]["api"], "HEALTHY")
        self.assertEqual(response.data["local"]["database"], "HEALTHY")
        self.assertEqual(response.data["local"]["sourceCounts24h"]["PICO_W"], 1)
        self.assertEqual(response.data["cloud"]["database"]["status"], "NOT_CONFIGURED")
        self.assertEqual(response.data["cloud"]["history"]["status"], "NOT_CONFIGURED")

    def test_student_cannot_read_observer_status(self):
        student = UserAccount.objects.create(
            email="observer-student@example.test",
            name="Observer Student",
            role=UserAccount.Role.STUDENT,
            password_hash="unused",
        )
        self.client.force_authenticate(user=student)

        response = self.client.get("/api/observers/status")

        self.assertEqual(response.status_code, 403)
