import os
from types import SimpleNamespace
from unittest.mock import patch

from django.db import OperationalError
from django.test import SimpleTestCase
from rest_framework.test import APIClient, APIRequestFactory

from lockers.authentication import (
    AuthenticationDatabaseUnavailable,
    CampusJWTAuthentication,
)
from lockers.models import UserAccount


class CampusJWTAuthenticationRecoveryTests(SimpleTestCase):
    def setUp(self):
        self.claims = {
            "sub": "admin@example.invalid",
            "role": UserAccount.Role.ADMIN,
            "authTokenVersion": 1,
        }
        self.user = SimpleNamespace(
            role=UserAccount.Role.ADMIN,
            auth_token_version=1,
            must_change_password=False,
            must_change_security_code=False,
        )
        self.request = APIRequestFactory().get(
            "/api/lockers",
            HTTP_AUTHORIZATION="Bearer test-token",
        )

    def authenticate_with_lookup(self, lookup):
        with (
            patch("lockers.authentication.os.getenv", return_value="x" * 32),
            patch("lockers.authentication.jwt.decode", return_value=self.claims),
            patch("lockers.authentication.UserAccount.objects.get", lookup),
        ):
            return CampusJWTAuthentication().authenticate(self.request)

    def test_retries_transient_connection_error_once(self):
        with patch(
            "lockers.authentication._discard_failed_connection"
        ) as discard_connection:
            with patch(
                "lockers.authentication.UserAccount.objects.get",
                side_effect=[OperationalError(2005, "name lookup failed"), self.user],
            ) as lookup:
                result = self.authenticate_with_lookup(lookup)

        self.assertEqual(result, (self.user, self.claims))
        self.assertEqual(lookup.call_count, 2)
        discard_connection.assert_called_once_with(2005)

    def test_returns_503_after_one_transient_retry_fails(self):
        with patch(
            "lockers.authentication._discard_failed_connection"
        ) as discard_connection:
            with patch(
                "lockers.authentication.UserAccount.objects.get",
                side_effect=[
                    OperationalError(2013, "connection lost"),
                    OperationalError(2005, "name lookup failed"),
                ],
            ) as lookup:
                with self.assertRaises(AuthenticationDatabaseUnavailable) as raised:
                    self.authenticate_with_lookup(lookup)

        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(lookup.call_count, 2)
        self.assertEqual(discard_connection.call_count, 2)

    def test_does_not_retry_non_connection_operational_errors(self):
        with patch(
            "lockers.authentication._discard_failed_connection"
        ) as discard_connection:
            with patch(
                "lockers.authentication.UserAccount.objects.get",
                side_effect=OperationalError(1054, "unknown column"),
            ) as lookup:
                with self.assertRaises(OperationalError):
                    self.authenticate_with_lookup(lookup)

        lookup.assert_called_once()
        discard_connection.assert_not_called()


class SensorSchemaCompatibilityTests(SimpleTestCase):
    sensor_payload = {
        "locker_id": "001",
        "door_status": "CLOSED",
        "ultrasonic_status": "HEALTHY",
        "distance_cm": 20.0,
        "magnetic_status": "HEALTHY",
        "magnetic_contact_status": "CLOSED",
        "availability": "AVAILABLE",
        "source": "PHYSICAL",
        "timestamp": "2026-12-18T08:30:00Z",
    }

    def setUp(self):
        self.admin = SimpleNamespace(
            is_authenticated=True,
            role=UserAccount.Role.ADMIN,
        )
        self.client = APIClient()

    def test_sensor_readings_get_reports_incomplete_schema(self):
        self.client.force_authenticate(user=self.admin)
        with (
            patch("lockers.views._sensor_reading_schema_compatible", return_value=False),
            patch("lockers.views.LockerSensorReading.objects.select_related") as query,
        ):
            response = self.client.get(
                "/api/sensors/readings/",
                HTTP_HOST="127.0.0.1",
            )

        self.assertEqual(response.status_code, 503)
        query.assert_not_called()

    def test_sensor_post_does_not_claim_success_when_schema_is_incomplete(self):
        secret = "test-iot-secret-" + "x" * 32
        with (
            patch.dict(os.environ, {"APP_IOT_SHARED_SECRET": secret}),
            patch("lockers.views._sensor_reading_schema_compatible", return_value=False),
            patch("lockers.views.Locker.objects.filter") as query,
        ):
            response = self.client.post(
                "/api/sensors/readings/",
                self.sensor_payload,
                format="json",
                HTTP_HOST="127.0.0.1",
                HTTP_X_IOT_TOKEN=secret,
            )

        self.assertEqual(response.status_code, 503)
        self.assertIn("was not saved", response.data["message"])
        query.assert_not_called()

    def test_sensor_post_maps_connection_errors_to_503(self):
        secret = "test-iot-secret-" + "x" * 32
        with (
            patch.dict(os.environ, {"APP_IOT_SHARED_SECRET": secret}),
            patch("lockers.views._sensor_reading_schema_compatible", return_value=True),
            patch(
                "lockers.views.Locker.objects.filter",
                side_effect=OperationalError(2005, "name lookup failed"),
            ),
        ):
            response = self.client.post(
                "/api/sensors/readings/",
                self.sensor_payload,
                format="json",
                HTTP_HOST="127.0.0.1",
                HTTP_X_IOT_TOKEN=secret,
            )

        self.assertEqual(response.status_code, 503)
        self.assertIn("persistence was not confirmed", response.data["message"])

    def test_manual_sensor_post_reports_schema_mismatch_without_writing(self):
        self.client.force_authenticate(user=self.admin)
        payload = {
            "lockerId": "001",
            "distanceCm": 20.0,
            "doorStatus": "CLOSED",
            "ultrasonicStatus": "HEALTHY",
            "magneticStatus": "HEALTHY",
        }
        with (
            patch("lockers.views._sensor_reading_schema_compatible", return_value=False),
            patch("lockers.views.Locker.objects.filter") as locker_query,
            patch("lockers.views.LockerSensorReading.objects.create") as reading_create,
        ):
            response = self.client.post(
                "/api/sensors/manual-readings/",
                payload,
                format="json",
                HTTP_HOST="127.0.0.1",
            )

        self.assertEqual(response.status_code, 503)
        locker_query.assert_not_called()
        reading_create.assert_not_called()
