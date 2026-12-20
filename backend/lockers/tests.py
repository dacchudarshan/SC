import json
import os
import uuid
from datetime import datetime, timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .auth_views import ADMIN_EMAIL, _ensure_configured_admin, _student_identifier
from .models import (
    AdminRegistrationState,
    AuditEvent,
    Locker,
    LockerSensorReading,
    Parcel,
    ParcelOtp,
    StudentNotification,
    UserAccount,
)
from .parcel_views import _decrypt_otp, _encrypt_otp
from .passwords import hash_password, verify_password


DEFAULT_TIMESTAMP = object()


class SensorReadingApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.locker = Locker.objects.get(code="001")
        self.pico_tokens = {
            "{:03d}".format(index): "test-pico-device-" + uuid.uuid4().hex
            for index in range(1, 6)
        }
        self.shared_pico_token = "test-shared-device-" + uuid.uuid4().hex

    def post_reading(
        self, *, code="001", timestamp=DEFAULT_TIMESTAMP, distance=35.2,
        iot_token="test-device-token", omit_fields=(), **overrides
    ):
        if timestamp is DEFAULT_TIMESTAMP:
            timestamp = timezone.now()
        payload = {
            "locker_id": "LOCKER_" + code,
            "door_status": "CLOSED",
            "ultrasonic_status": "HEALTHY",
            "distance_cm": distance,
            "magnetic_status": "HEALTHY",
            "magnetic_contact_status": "CLOSED",
            "availability": "AVAILABLE",
            "source": "SIMULATED",
        }
        if timestamp is not None:
            payload["timestamp"] = timestamp.isoformat().replace("+00:00", "Z")
        payload.update(overrides)
        for field in omit_fields:
            payload.pop(field, None)
        with patch.dict(os.environ, {"APP_IOT_SHARED_SECRET": "test-device-token"}):
            headers = {} if iot_token is None else {"HTTP_X_IOT_TOKEN": iot_token}
            return self.client.post("/api/sensors/readings/", payload, format="json", **headers)

    def post_pico_reading(self, code, token):
        timestamp = timezone.now()
        payload = {
            "locker_id": "LOCKER_" + code,
            "door_status": "CLOSED",
            "ultrasonic_status": "HEALTHY",
            "distance_cm": 35.2,
            "magnetic_status": "HEALTHY",
            "magnetic_contact_status": "CLOSED",
            "availability": "AVAILABLE",
            "source": "PICO_W",
            "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
        }
        credentials = {
            "APP_IOT_DEVICE_TOKEN_" + locker_code: device_token
            for locker_code, device_token in self.pico_tokens.items()
        }
        credentials["APP_IOT_SHARED_SECRET"] = self.shared_pico_token
        with patch.dict(os.environ, credentials):
            return self.client.post(
                "/api/sensors/readings/",
                payload,
                format="json",
                HTTP_X_IOT_TOKEN=token,
            )

    def test_invalid_iot_token_is_rejected_without_storing_reading(self):
        response = self.post_reading(iot_token="invalid-device-token")

        self.assertEqual(response.status_code, 401)
        self.assertFalse(LockerSensorReading.objects.exists())

    def test_missing_iot_token_is_rejected(self):
        response = self.post_reading(iot_token=None)

        self.assertEqual(response.status_code, 401)
        self.assertFalse(LockerSensorReading.objects.exists())

    def test_missing_required_field_and_invalid_sensor_values_are_rejected(self):
        missing_field = self.post_reading(omit_fields=("magnetic_contact_status",))
        invalid_distance = self.post_reading(distance=1.5)
        invalid_door_state = self.post_reading(door_status="AJAR")
        invalid_source = self.post_reading(source="WOKWI_SIMULATION")

        self.assertEqual(missing_field.status_code, 400)
        self.assertEqual(invalid_distance.status_code, 400)
        self.assertEqual(invalid_door_state.status_code, 400)
        self.assertEqual(invalid_source.status_code, 400)
        self.assertFalse(LockerSensorReading.objects.exists())

    def test_ingestion_stores_timestamp_and_contact_state(self):
        observed_at = timezone.now().replace(microsecond=0)

        response = self.post_reading(
            timestamp=observed_at,
            magnetic_contact_status="OPEN",
            door_status="OPEN",
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data["latest"])
        self.locker.refresh_from_db()
        self.assertEqual(self.locker.last_magnetic_contact_status, "OPEN")
        self.assertEqual(self.locker.last_telemetry_at, observed_at)
        reading = LockerSensorReading.objects.get(locker=self.locker)
        self.assertEqual(reading.observed_at, observed_at)
        self.assertEqual(reading.magnetic_contact_status, "OPEN")

    def test_wokwi_simulated_source_is_accepted_and_echoes_event_id(self):
        observed_at = timezone.now().replace(microsecond=0)
        event_id = "LOCKER_001:" + observed_at.isoformat().replace("+00:00", "Z")

        response = self.post_reading(
            timestamp=observed_at,
            source="WOKWI_SIMULATED",
            event_id=event_id,
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["eventId"], event_id)
        self.locker.refresh_from_db()
        self.assertTrue(self.locker.last_telemetry_simulation)
        reading = LockerSensorReading.objects.get(locker=self.locker)
        self.assertEqual(reading.source, "WOKWI_SIMULATED")

    def test_software_simulated_source_is_accepted_and_marked_as_simulation(self):
        response = self.post_reading(source="SOFTWARE_SIMULATED")

        self.assertEqual(response.status_code, 201)
        self.locker.refresh_from_db()
        self.assertTrue(self.locker.last_telemetry_simulation)
        reading = LockerSensorReading.objects.get(locker=self.locker)
        self.assertEqual(reading.source, "SOFTWARE_SIMULATED")

    def test_pico_w_source_requires_its_locker_specific_token_and_persists(self):
        token = self.pico_tokens["001"]
        response = self.post_pico_reading("001", token)

        self.assertEqual(response.status_code, 201)
        reading = LockerSensorReading.objects.get(locker=self.locker)
        self.assertEqual(reading.source, "PICO_W")
        self.locker.refresh_from_db()
        self.assertTrue(self.locker.last_telemetry_simulation)

    def test_pico_w_token_cannot_publish_for_another_locker_even_with_shared_secret(self):
        token = self.pico_tokens["001"]

        shared_response = self.post_pico_reading("001", self.shared_pico_token)
        response = self.post_pico_reading("002", token)

        self.assertEqual(shared_response.status_code, 401)
        self.assertEqual(response.status_code, 401)
        self.assertFalse(LockerSensorReading.objects.exists())

    def test_each_of_five_pico_w_tokens_is_locker_specific(self):
        for code, token in self.pico_tokens.items():
            response = self.post_pico_reading(code, token)
            self.assertEqual(response.status_code, 201, code)

        cross_locker_response = self.post_pico_reading("002", self.pico_tokens["001"])

        self.assertEqual(cross_locker_response.status_code, 401)
        readings = LockerSensorReading.objects.select_related("locker")
        self.assertEqual(readings.count(), 5)
        self.assertEqual(
            set(readings.values_list("locker__code", flat=True)),
            set(self.pico_tokens),
        )

    def test_out_of_order_reading_is_historic_only(self):
        newest = timezone.now().replace(microsecond=0)
        self.assertEqual(self.post_reading(timestamp=newest).status_code, 201)

        response = self.post_reading(
            timestamp=newest - timedelta(minutes=1),
            distance=80.0,
            availability="OCCUPIED",
        )

        self.assertEqual(response.status_code, 201)
        self.assertFalse(response.data["latest"])
        self.locker.refresh_from_db()
        self.assertEqual(self.locker.last_distance_cm, 35.2)
        self.assertEqual(self.locker.status, "AVAILABLE")
        self.assertEqual(LockerSensorReading.objects.filter(locker=self.locker).count(), 2)

    def test_retrying_same_timestamp_is_idempotent(self):
        observed_at = timezone.now().replace(microsecond=0)
        event_id = "LOCKER_001:" + observed_at.isoformat().replace("+00:00", "Z")

        first = self.post_reading(timestamp=observed_at, event_id=event_id)
        retry = self.post_reading(timestamp=observed_at, event_id=event_id)

        self.assertEqual(first.status_code, 201)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(first.data["eventId"], event_id)
        self.assertEqual(retry.data["eventId"], event_id)
        self.assertEqual(LockerSensorReading.objects.filter(locker=self.locker).count(), 1)

    def test_sensor_reading_does_not_replace_reserved_locker_status(self):
        self.locker.status = Locker.Status.RESERVED
        self.locker.save(update_fields=("status",))

        response = self.post_reading()

        self.assertEqual(response.status_code, 201)
        self.locker.refresh_from_db()
        self.assertEqual(self.locker.status, Locker.Status.RESERVED)

    def test_unknown_locker_and_missing_timestamp_are_rejected(self):
        unknown = self.post_reading(code="999")
        missing_timestamp = self.post_reading(timestamp=None)

        self.assertEqual(unknown.status_code, 400)
        self.assertEqual(missing_timestamp.status_code, 400)

    def test_readings_endpoint_returns_saved_reading_for_authenticated_user(self):
        self.post_reading()
        admin = UserAccount.objects.create(
            email="dashboard.admin.test@jssstu.edu.in",
            name="Dashboard Admin",
            role=UserAccount.Role.ADMIN,
            active=True,
            password_hash=hash_password("admin-password-123"),
            security_code_hash=hash_password("735194"),
        )
        self.client.force_authenticate(user=admin)

        response = self.client.get("/api/sensors/readings/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]["locker_id"], "LOCKER_001")
        self.assertEqual(response.data[0]["magnetic_contact_status"], "CLOSED")
        self.assertIn("timestamp", response.data[0])
        self.assertIn("received_at", response.data[0])

    def test_latest_device_readings_returns_one_real_reading_per_locker(self):
        first_observed_at = timezone.now().replace(microsecond=0)
        self.post_reading(
            timestamp=first_observed_at,
            source="WOKWI_SIMULATED",
        )
        self.post_reading(
            timestamp=first_observed_at + timedelta(seconds=1),
            source="WOKWI_SIMULATED",
            distance=42.0,
        )
        self.post_reading(
            code="002",
            timestamp=first_observed_at,
            source="PHYSICAL",
        )
        self.post_reading(
            code="002",
            timestamp=first_observed_at + timedelta(seconds=2),
            source="SIMULATED",
        )
        self.post_reading(
            code="003",
            timestamp=first_observed_at,
            source="SOFTWARE_SIMULATED",
        )
        self.post_pico_reading(
            "002",
            self.pico_tokens["002"],
        )
        admin = UserAccount.objects.create(
            email="latest.sensor.readings.test@jssstu.edu.in",
            name="Latest Sensor Readings Admin",
            role=UserAccount.Role.ADMIN,
            active=True,
            password_hash=hash_password("admin-password-123"),
            security_code_hash=hash_password("735194"),
        )
        self.client.force_authenticate(user=admin)

        response = self.client.get(
            "/api/sensors/readings/",
            {"latest_device_readings": "true"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [reading["locker_id"] for reading in response.data],
            ["LOCKER_001", "LOCKER_002", "LOCKER_003"],
        )
        self.assertEqual(
            [reading["source"] for reading in response.data],
            ["WOKWI_SIMULATED", "PICO_W", "SOFTWARE_SIMULATED"],
        )
        self.assertEqual(response.data[0]["distance_cm"], 42.0)

    def test_wokwi_sensor_alerts_are_created_and_resolved_from_persisted_readings(self):
        observed_at = timezone.now().replace(microsecond=0)
        unhealthy = self.post_reading(
            timestamp=observed_at,
            distance=None,
            source="WOKWI_SIMULATED",
            ultrasonic_status="UNHEALTHY",
            magnetic_status="UNHEALTHY",
        )
        self.assertEqual(unhealthy.status_code, 201)

        admin = UserAccount.objects.create(
            email="wokwi.alerts.test@jssstu.edu.in",
            name="Wokwi Alerts Test",
            role=UserAccount.Role.ADMIN,
            active=True,
            password_hash=hash_password("admin-password-123"),
            security_code_hash=hash_password("735194"),
        )
        self.client.force_authenticate(user=admin)
        active_response = self.client.get("/api/alerts")

        self.assertEqual(active_response.status_code, 200)
        active_alerts = [
            alert
            for alert in active_response.data
            if alert["sensorType"] in ("Ultrasonic Sensor", "Magnetic Sensor")
        ]
        self.assertEqual(len(active_alerts), 2)
        self.assertTrue(all(alert["active"] for alert in active_alerts))
        self.assertTrue(all(alert["source"] == "WOKWI_SIMULATED" for alert in active_alerts))

        self.locker.simulated_ultrasonic_healthy = False
        self.locker.simulated_magnetic_healthy = False
        self.locker.save(update_fields=(
            "simulated_ultrasonic_healthy",
            "simulated_magnetic_healthy",
        ))
        self.client.force_authenticate(user=None)
        recovered = self.post_reading(
            timestamp=observed_at + timedelta(seconds=1),
            source="WOKWI_SIMULATED",
        )
        self.assertEqual(recovered.status_code, 201)

        self.client.force_authenticate(user=admin)
        resolved_response = self.client.get("/api/alerts")
        resolved_alerts = [
            alert
            for alert in resolved_response.data
            if alert["sensorType"] in ("Ultrasonic Sensor", "Magnetic Sensor")
        ]
        self.assertEqual(resolved_response.status_code, 200)
        self.assertEqual(len(resolved_alerts), 2)
        self.assertTrue(all(not alert["active"] for alert in resolved_alerts))
        self.assertTrue(all(alert["resolvedAt"] is not None for alert in resolved_alerts))

    def test_dashboard_locker_payload_reflects_latest_persisted_telemetry(self):
        observed_at = timezone.now().replace(microsecond=0)
        ingestion = self.post_reading(
            timestamp=observed_at,
            distance=35.2,
            door_status="OPEN",
            magnetic_contact_status="OPEN",
            availability="OCCUPIED",
        )
        self.assertEqual(ingestion.status_code, 201)

        admin = UserAccount.objects.create(
            email="dashboard.telemetry.test@jssstu.edu.in",
            name="Dashboard Telemetry Test",
            role=UserAccount.Role.ADMIN,
            active=True,
            password_hash=hash_password("admin-password-123"),
            security_code_hash=hash_password("735194"),
        )
        self.client.force_authenticate(user=admin)
        response = self.client.get("/api/lockers")

        self.assertEqual(response.status_code, 200)
        locker = next(item for item in response.data if item["code"] == "001")
        self.assertEqual(locker["doorStatus"], "OPEN")
        self.assertEqual(locker["status"], "OCCUPIED")
        self.assertEqual(locker["lastDistanceCm"], 35.2)
        self.assertTrue(locker["ultrasonicHealthy"])
        self.assertTrue(locker["reedSwitchHealthy"])
        self.assertTrue(locker["telemetrySimulation"])
        self.assertEqual(locker["lastTelemetryAt"], observed_at)

    def test_five_wokwi_readings_store_timestamps_and_feed_dashboard(self):
        observed_at = timezone.now().replace(microsecond=0)
        with patch.dict(os.environ, {"APP_IOT_SHARED_SECRET": "test-device-token"}):
            for index in range(1, 6):
                code = "{:03d}".format(index)
                payload = {
                    "locker_id": "LOCKER_" + code,
                    "door_status": "OPEN" if index % 2 else "CLOSED",
                    "ultrasonic_status": "UNHEALTHY" if index % 20 == 0 else "HEALTHY",
                    "distance_cm": None if index % 20 == 0 else 20.0 + index,
                    "magnetic_status": "UNHEALTHY" if index % 23 == 0 else "HEALTHY",
                    "magnetic_contact_status": "OPEN" if index % 2 else "CLOSED",
                    "availability": "OCCUPIED" if index % 9 < 5 else "AVAILABLE",
                    "source": "SIMULATED",
                    "timestamp": observed_at.isoformat().replace("+00:00", "Z"),
                }
                response = self.client.post(
                    "/api/sensors/readings/",
                    payload,
                    format="json",
                    HTTP_X_IOT_TOKEN="test-device-token",
                )
                self.assertEqual(response.status_code, 201)

        readings = LockerSensorReading.objects.select_related("locker")
        self.assertEqual(readings.count(), 5)
        self.assertEqual(
            set(readings.values_list("locker__code", flat=True)),
            {"{:03d}".format(index) for index in range(1, 6)},
        )
        self.assertTrue(all(reading.observed_at == observed_at for reading in readings))

        admin = UserAccount.objects.create(
            email="dashboard.admin.test@jssstu.edu.in",
            name="Dashboard Admin",
            role=UserAccount.Role.ADMIN,
            active=True,
            password_hash=hash_password("admin-password-123"),
            security_code_hash=hash_password("735194"),
        )
        self.client.force_authenticate(user=admin)
        dashboard = self.client.get("/api/sensors/dashboard/")
        lockers = self.client.get("/api/lockers")
        count = self.client.get("/api/lockers/count")
        recent = self.client.get("/api/sensors/readings/")

        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.data["total"], 5)
        self.assertEqual(len(lockers.data), 5)
        self.assertEqual(count.data["total"], 5)
        self.assertEqual(len(recent.data), 5)
        self.assertTrue(all(item["timestamp"] == observed_at for item in recent.data))

    def test_sensor_failure_and_recovery_updates_reading_and_dashboard(self):
        observed_at = timezone.now().replace(microsecond=0)
        admin = UserAccount.objects.create(
            email="recovery.admin.test@jssstu.edu.in",
            name="Recovery Admin",
            role=UserAccount.Role.ADMIN,
            active=True,
            password_hash=hash_password("admin-password-123"),
            security_code_hash=hash_password("735194"),
        )
        self.client.force_authenticate(user=admin)

        for status_name, distance, magnetic_status in (
            ("UNHEALTHY", None, "HEALTHY"),
            ("HEALTHY", 35.2, "HEALTHY"),
        ):
            with patch.dict(os.environ, {"APP_IOT_SHARED_SECRET": "test-device-token"}):
                response = self.client.post(
                    "/api/sensors/readings/",
                    {
                        "locker_id": "LOCKER_005",
                        "door_status": "CLOSED",
                        "ultrasonic_status": status_name,
                        "distance_cm": distance,
                        "magnetic_status": magnetic_status,
                        "magnetic_contact_status": "CLOSED",
                        "availability": "AVAILABLE",
                        "source": "SIMULATED",
                        "timestamp": (
                            observed_at
                            if status_name == "UNHEALTHY"
                            else observed_at + timedelta(seconds=1)
                        ).isoformat().replace("+00:00", "Z"),
                    },
                    format="json",
                    HTTP_X_IOT_TOKEN="test-device-token",
                )
            self.assertEqual(response.status_code, 201)

        locker = Locker.objects.get(code="005")
        locker.refresh_from_db()
        self.assertEqual(locker.sensor_health, "HEALTHY")
        self.assertTrue(locker.ultrasonic_healthy)
        self.assertEqual(locker.last_distance_cm, 35.2)

        alert_history = self.client.get("/api/history")
        self.assertEqual(alert_history.status_code, 200)


class ManualSensorReadingApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.locker = Locker.objects.get(code="001")
        self.admin = UserAccount.objects.create(
            email="manual.sensor.admin.test@jssstu.edu.in",
            name="Manual Sensor Admin",
            role=UserAccount.Role.ADMIN,
            password_hash=hash_password("admin-password-123"),
            security_code_hash=hash_password("735194"),
        )
        self.student = UserAccount.objects.create(
            email="manual.sensor.student@jssstu.edu.in",
            name="Manual Sensor Student",
            role=UserAccount.Role.STUDENT,
            sr_number="UP123456",
            password_hash=hash_password("student-password-123"),
        )

    @staticmethod
    def payload(**overrides):
        return {
            "lockerId": "LOCKER_001",
            "distanceCm": 35.2,
            "doorStatus": "CLOSED",
            "ultrasonicStatus": "HEALTHY",
            "magneticStatus": "HEALTHY",
            **overrides,
        }

    def test_admin_manual_reading_is_auditable_and_does_not_change_device_state(self):
        observed_telemetry_at = timezone.now() - timedelta(minutes=5)
        self.locker.last_telemetry_at = observed_telemetry_at
        self.locker.last_distance_cm = 92.0
        self.locker.last_telemetry_simulation = False
        self.locker.save(update_fields=(
            "last_telemetry_at",
            "last_distance_cm",
            "last_telemetry_simulation",
        ))
        self.client.force_authenticate(user=self.admin)

        response = self.client.post(
            "/api/sensors/manual-readings/",
            self.payload(),
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        reading = LockerSensorReading.objects.get(source="MANUAL")
        self.assertEqual(reading.created_by, self.admin)
        self.assertEqual(reading.overall_health, "HEALTHY")
        self.assertEqual(reading.availability, "AVAILABLE")
        self.locker.refresh_from_db()
        self.assertEqual(self.locker.last_telemetry_at, observed_telemetry_at)
        self.assertEqual(self.locker.last_distance_cm, 92.0)
        self.assertFalse(self.locker.last_telemetry_simulation)

    def test_students_cannot_create_or_view_manual_sensor_readings(self):
        self.client.force_authenticate(user=self.student)

        create_response = self.client.post(
            "/api/sensors/manual-readings/",
            self.payload(),
            format="json",
        )
        self.assertEqual(create_response.status_code, 403)

        self.client.force_authenticate(user=self.admin)
        self.client.post(
            "/api/sensors/manual-readings/",
            self.payload(),
            format="json",
        )
        self.client.force_authenticate(user=self.student)

        readings_response = self.client.get("/api/sensors/readings/")

        self.assertEqual(readings_response.status_code, 200)
        self.assertEqual(readings_response.data, [])

    def test_invalid_manual_reading_is_rejected(self):
        self.client.force_authenticate(user=self.admin)

        response = self.client.post(
            "/api/sensors/manual-readings/",
            self.payload(distanceCm=1.0),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(LockerSensorReading.objects.filter(source="MANUAL").exists())


class OtpEncryptionConfigurationTests(TestCase):
    def test_root_env_secret_name_is_supported_for_otp_encryption(self):
        with patch.dict(
            os.environ,
            {
                "APP_OTP_ENCRYPTION_KEY": "",
                "APP_OTP_ENCRYPTION_SECRET": "test-encryption-secret",
            },
        ):
            encrypted = _encrypt_otp("123456")

            self.assertEqual(_decrypt_otp(encrypted), "123456")


class AdminBootstrapTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_configured_bootstrap_does_not_replace_an_existing_admin(self):
        existing_password_hash = hash_password("Existing-Password-123!")
        existing_code_hash = hash_password("765432")
        existing_admin = UserAccount.objects.create(
            email=ADMIN_EMAIL,
            name="Existing Admin",
            role=UserAccount.Role.ADMIN,
            active=True,
            password_hash=existing_password_hash,
            security_code_hash=existing_code_hash,
        )
        bootstrap_values = {
            "APP_INITIAL_ADMIN_EMAIL": ADMIN_EMAIL,
            "APP_INITIAL_ADMIN_NAME": "Replacement Admin",
            "APP_INITIAL_ADMIN_PASSWORD": "Replacement-Password-123!",
            "APP_INITIAL_ADMIN_SECURITY_CODE": "123456",
        }

        with patch.dict(os.environ, bootstrap_values):
            self.assertIsNone(_ensure_configured_admin())

        existing_admin.refresh_from_db()
        self.assertEqual(existing_admin.name, "Existing Admin")
        self.assertEqual(existing_admin.password_hash, existing_password_hash)
        self.assertEqual(existing_admin.security_code_hash, existing_code_hash)
        self.assertEqual(
            UserAccount.objects.filter(role=UserAccount.Role.ADMIN).count(), 1
        )


    def test_bootstrap_is_idempotent_and_requires_rotation_before_production_access(self):
        bootstrap_values = {
            "APP_INITIAL_ADMIN_EMAIL": ADMIN_EMAIL,
            "APP_INITIAL_ADMIN_NAME": "Bootstrap Admin",
            "APP_INITIAL_ADMIN_PASSWORD": "Bootstrap-Password-123!",
            "APP_INITIAL_ADMIN_SECURITY_CODE": "123456",
        }
        with patch.dict(os.environ, bootstrap_values):
            self.assertIsNone(_ensure_configured_admin())
            self.assertIsNone(_ensure_configured_admin())

        admin = UserAccount.objects.get(email__iexact=ADMIN_EMAIL)
        self.assertTrue(admin.must_change_password)
        self.assertTrue(admin.must_change_security_code)
        self.assertNotEqual(
            admin.password_hash, bootstrap_values["APP_INITIAL_ADMIN_PASSWORD"]
        )
        self.assertNotEqual(
            admin.security_code_hash,
            bootstrap_values["APP_INITIAL_ADMIN_SECURITY_CODE"],
        )
        self.assertEqual(UserAccount.objects.filter(role=UserAccount.Role.ADMIN).count(), 1)
        self.assertTrue(AdminRegistrationState.objects.get(pk=1).closed)

        with (
            patch.dict(
                os.environ,
                {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"},
            ),
            override_settings(DEBUG=False),
        ):
            prepared = self.client.post(
                "/api/auth/login/prepare",
                {
                    "email": ADMIN_EMAIL,
                    "password": bootstrap_values["APP_INITIAL_ADMIN_PASSWORD"],
                    "role": "ADMIN",
                },
                format="json",
            )
            login = self.client.post(
                "/api/auth/admin/challenge",
                {
                    "challengeId": prepared.data["challengeId"],
                    "securityCode": bootstrap_values["APP_INITIAL_ADMIN_SECURITY_CODE"],
                },
                format="json",
            )
            self.assertTrue(login.data["mustChangeCredentials"])
            self.client.credentials(
                HTTP_AUTHORIZATION="Bearer " + login.data["token"]
            )
            self.assertEqual(self.client.get("/api/auth/me").data["mustChangeCredentials"], True)
            self.assertEqual(self.client.get("/api/lockers").status_code, 403)

            code_captcha = self.client.post(
                "/api/auth/login/captcha", {}, format="json"
            ).data
            changed_code = self.client.post(
                "/api/admin/security-code",
                {
                    "password": bootstrap_values["APP_INITIAL_ADMIN_PASSWORD"],
                    "currentCode": bootstrap_values["APP_INITIAL_ADMIN_SECURITY_CODE"],
                    "newCode": "654321",
                    "confirmNewCode": "654321",
                    "captchaChallengeId": code_captcha["challengeId"],
                    "captchaCode": code_captcha["challengeCode"],
                },
                format="json",
            )
            previous_login_token = login.data["token"]
            self.client.credentials(
                HTTP_AUTHORIZATION="Bearer " + previous_login_token
            )
            self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
            self.client.credentials(
                HTTP_AUTHORIZATION="Bearer " + changed_code.data["token"]
            )
            captcha = APIClient().post("/api/auth/login/captcha", {}, format="json")
            changed_password = self.client.post(
                "/api/admin/password",
                {
                    "currentPassword": bootstrap_values["APP_INITIAL_ADMIN_PASSWORD"],
                    "securityCode": "654321",
                    "newPassword": "Rotated-Password-456!",
                    "confirmPassword": "Rotated-Password-456!",
                    "captchaChallengeId": captcha.data["challengeId"],
                    "captchaCode": captcha.data["challengeCode"],
                },
                format="json",
            )

        self.assertEqual(changed_code.status_code, 200)
        self.assertTrue(changed_code.data["mustChangeCredentials"])
        self.assertEqual(changed_password.status_code, 200)
        self.assertFalse(changed_password.data["mustChangeCredentials"])
        self.client.credentials(
            HTTP_AUTHORIZATION="Bearer " + changed_password.data["token"]
        )
        with (
            patch.dict(
                os.environ,
                {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"},
            ),
            override_settings(DEBUG=False),
        ):
            self.assertEqual(self.client.get("/api/lockers").status_code, 200)


class PermanentAdminEmailTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_admin_email_is_reserved_from_student_login_and_registration(self):
        student_domain = {"APP_STUDENT_EMAIL_DOMAIN": "jssstu.edu.in"}
        with patch.dict(os.environ, student_domain):
            self.assertEqual(_student_identifier(ADMIN_EMAIL), (None, None))
            self.assertEqual(
                _student_identifier("otherstudent@jssstu.edu.in"),
                ("email", "otherstudent@jssstu.edu.in"),
            )
            response = self.client.post(
                "/api/auth/student/register",
                {
                    "fullName": "Test Student",
                    "srNumber": "UP123456",
                    "username": "jssstucampusadmin",
                    "branch": "Computer Science & Engineering",
                    "password": "student-test-password",
                    "confirmPassword": "student-test-password",
                },
                format="json",
            )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(
            UserAccount.objects.filter(email__iexact=ADMIN_EMAIL).exists()
        )


class AuthenticationApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.student = UserAccount.objects.create(
            email="student.login.test@jssstu.in",
            name="Login Test Student",
            role=UserAccount.Role.STUDENT,
            sr_number="UP900001",
            active=True,
            password_hash=hash_password("student-password-123"),
        )
        self.admin = UserAccount.objects.create(
            email=ADMIN_EMAIL,
            name="Login Test Admin",
            role=UserAccount.Role.ADMIN,
            active=True,
            password_hash=hash_password("admin-password-123"),
            security_code_hash=hash_password("735194"),
        )

    def test_existing_bcrypt_password_hashes_are_verified(self):
        self.assertTrue(verify_password("student-password-123", self.student.password_hash))
        self.assertFalse(verify_password("wrong-password", self.student.password_hash))

    def test_student_login_captcha_issues_java_compatible_role_token(self):
        parcel = Parcel.objects.create(
            tracking_code="PCL-LOGIN0001",
            parcel_name="Login persistence parcel",
            recipient_name=self.student.name,
            student=self.student,
        )
        with patch.dict(os.environ, {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"}):
            prepared = self.client.post(
                "/api/auth/login/prepare",
                {"email": self.student.sr_number, "password": "student-password-123", "role": "STUDENT"},
                format="json",
            )
            self.assertEqual(prepared.status_code, 200)
            wrong_code = "000000" if prepared.data["captchaCode"] != "000000" else "000001"
            invalid = self.client.post(
                "/api/auth/login/verify",
                {
                    "credentialChallengeId": prepared.data["credentialChallengeId"],
                    "captchaChallengeId": prepared.data["captchaChallengeId"],
                    "captchaCode": wrong_code,
                },
                format="json",
            )
            self.assertEqual(invalid.status_code, 410)

            login = self.client.post(
                "/api/auth/login/verify",
                {
                    "credentialChallengeId": prepared.data["credentialChallengeId"],
                    "captchaChallengeId": prepared.data["captchaChallengeId"],
                    "captchaCode": prepared.data["captchaCode"],
                },
                format="json",
            )
            self.assertEqual(login.status_code, 200)
            self.assertEqual(login.data["role"], "STUDENT")
            self.client.credentials(HTTP_AUTHORIZATION="Bearer " + login.data["token"])
            me = self.client.get("/api/auth/me")
            profile = self.client.get("/api/student/profile")
            self.assertEqual(me.status_code, 200)
            self.assertEqual(profile.status_code, 200)
            self.assertEqual(profile.data["srNumber"], "UP900001")
            for _ in range(2):
                parcels = self.client.get("/api/student/parcels")
                self.assertEqual(parcels.status_code, 200)
                self.assertEqual([item["id"] for item in parcels.data], [parcel.pk])
            self.assertEqual(self.client.get("/api/student/notifications").status_code, 200)
            self.assertEqual(self.client.post("/api/auth/logout").status_code, 200)
            self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
            self.assertTrue(Parcel.objects.filter(pk=parcel.pk).exists())

    def test_admin_login_requires_security_code_and_token_version(self):
        with patch.dict(os.environ, {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"}):
            prepared = self.client.post(
                "/api/auth/login/prepare",
                {"email": ADMIN_EMAIL, "password": "admin-password-123", "role": "ADMIN"},
                format="json",
            )
            self.assertEqual(prepared.status_code, 200)
            challenge_id = prepared.data["challengeId"]
            rejected = self.client.post(
                "/api/auth/admin/challenge",
                {"challengeId": challenge_id, "securityCode": "000000"},
                format="json",
            )
            self.assertEqual(rejected.status_code, 401)
            login = self.client.post(
                "/api/auth/admin/challenge",
                {"challengeId": challenge_id, "securityCode": "735194"},
                format="json",
            )
            self.assertEqual(login.status_code, 200)
            self.assertEqual(login.data["role"], "ADMIN")
            self.client.credentials(HTTP_AUTHORIZATION="Bearer " + login.data["token"])
            self.assertEqual(self.client.get("/api/auth/me").status_code, 200)

            self.admin.auth_token_version = "revoked-token-version"
            self.admin.save(update_fields=("auth_token_version",))
            self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

    def test_student_registration_validation_and_admin_registration_close(self):
        registration = self.client.post(
            "/api/auth/student/register",
            {
                "fullName": "New Student",
                "srNumber": "UP123456",
                "username": "newstudent",
                "branch": "MCA",
                "password": "student-password-456",
                "confirmPassword": "student-password-456",
                "email": ADMIN_EMAIL,
                "role": "ADMIN",
            },
            format="json",
        )
        self.assertEqual(registration.status_code, 201)
        student = UserAccount.objects.get(sr_number="UP123456")
        self.assertEqual(student.email, "newstudent@jssstu.in")
        self.assertEqual(student.role, UserAccount.Role.STUDENT)
        self.assertEqual(
            UserAccount.objects.filter(email__iexact=ADMIN_EMAIL).count(), 1
        )

        state = AdminRegistrationState.objects.get(pk=1)
        state.closed = False
        state.save(update_fields=("closed",))
        self.admin.delete()
        wrong_admin_email = self.client.post(
            "/api/auth/admin/register",
            {
                "fullName": "First Admin",
                "email": "first.admin@jssstu.edu.in",
                "password": "First-Admin-Password-123!",
                "confirmPassword": "First-Admin-Password-123!",
                "securityCode": "123456",
            },
            format="json",
            REMOTE_ADDR="127.0.0.1",
        )
        self.assertEqual(wrong_admin_email.status_code, 400)
        admin_registration = self.client.post(
            "/api/auth/admin/register",
            {
                "fullName": "First Admin",
                "email": ADMIN_EMAIL,
                "password": "First-Admin-Password-123!",
                "confirmPassword": "First-Admin-Password-123!",
                "securityCode": "123456",
            },
            format="json",
            REMOTE_ADDR="127.0.0.1",
        )
        self.assertEqual(admin_registration.status_code, 201)
        self.assertTrue(AdminRegistrationState.objects.get(pk=1).closed)
        self.assertFalse(self.client.get("/api/auth/admin/registration-status").data["available"])
        duplicate_admin = self.client.post(
            "/api/auth/admin/register",
            {
                "fullName": "Duplicate Admin",
                "email": ADMIN_EMAIL.upper(),
                "password": "Another-Admin-Password-123!",
                "confirmPassword": "Another-Admin-Password-123!",
                "securityCode": "654321",
            },
            format="json",
            REMOTE_ADDR="127.0.0.1",
        )
        self.assertEqual(duplicate_admin.status_code, 409)

    def test_student_password_recovery_and_authenticated_password_change(self):
        started = self.client.post(
            "/api/auth/password-reset/start",
            {"identifier": self.student.sr_number, "role": "STUDENT"},
            format="json",
        )
        self.assertEqual(started.status_code, 200)
        challenge_id = started.data["challengeId"]
        wrong_code = "000000" if started.data["challengeCode"] != "000000" else "000001"
        self.assertEqual(
            self.client.post(
                "/api/auth/password-reset/verify-captcha",
                {"challengeId": challenge_id, "code": wrong_code},
                format="json",
            ).status_code,
            401,
        )
        verified = self.client.post(
            "/api/auth/password-reset/verify-captcha",
            {"challengeId": challenge_id, "code": started.data["challengeCode"]},
            format="json",
        )
        self.assertEqual(verified.status_code, 200)
        reset = self.client.post(
            "/api/auth/password-reset/reset",
            {
                "challengeId": challenge_id,
                "newPassword": "student-password-reset-789",
                "confirmPassword": "student-password-reset-789",
            },
            format="json",
        )
        self.assertEqual(reset.status_code, 200)
        self.student.refresh_from_db()
        self.assertTrue(verify_password("student-password-reset-789", self.student.password_hash))

        with patch.dict(os.environ, {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"}):
            prepared = self.client.post(
                "/api/auth/login/prepare",
                {"email": self.student.email, "password": "student-password-reset-789", "role": "STUDENT"},
                format="json",
            )
            token = self.client.post(
                "/api/auth/login/verify",
                {
                    "credentialChallengeId": prepared.data["credentialChallengeId"],
                    "captchaChallengeId": prepared.data["captchaChallengeId"],
                    "captchaCode": prepared.data["captchaCode"],
                },
                format="json",
            ).data["token"]
            self.client.credentials(HTTP_AUTHORIZATION="Bearer " + token)
            captcha = self.client.post("/api/auth/login/captcha", {}, format="json").data
            changed = self.client.post(
                "/api/student/password",
                {
                    "currentPassword": "student-password-reset-789",
                    "newPassword": "student-password-final-987",
                    "confirmPassword": "student-password-final-987",
                    "captchaChallengeId": captcha["challengeId"],
                    "captchaCode": captcha["challengeCode"],
                },
                format="json",
            )
        self.assertEqual(changed.status_code, 200)

    def test_admin_password_recovery_requires_security_code(self):
        started = self.client.post(
            "/api/auth/password-reset/start",
            {"identifier": ADMIN_EMAIL, "role": "ADMIN"},
            format="json",
        )
        self.assertEqual(started.status_code, 200)
        self.assertEqual(started.data["next"], "SECURITY_CODE")
        self.assertNotIn("challengeCode", started.data)
        challenge_id = started.data["challengeId"]
        self.assertEqual(
            self.client.post(
                "/api/auth/password-reset/admin-security",
                {"challengeId": challenge_id, "securityCode": "000000"},
                format="json",
            ).status_code,
            401,
        )
        verified = self.client.post(
            "/api/auth/password-reset/admin-security",
            {"challengeId": challenge_id, "securityCode": "735194"},
            format="json",
        )
        self.assertEqual(verified.status_code, 200)
        reset = self.client.post(
            "/api/auth/password-reset/reset",
            {
                "challengeId": challenge_id,
                "newPassword": "Changed-Admin-Password-456!",
                "confirmPassword": "Changed-Admin-Password-456!",
            },
            format="json",
        )
        self.assertEqual(reset.status_code, 200)
        self.admin.refresh_from_db()
        self.assertTrue(verify_password("Changed-Admin-Password-456!", self.admin.password_hash))

    def test_admin_student_lookup_statistics_and_name_update(self):
        self.student.branch = "M.Sc — All Specializations"
        self.student.save(update_fields=("branch",))
        with patch.dict(os.environ, {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"}):
            prepared = self.client.post(
                "/api/auth/login/prepare",
                {"email": ADMIN_EMAIL, "password": "admin-password-123", "role": "ADMIN"},
                format="json",
            )
            login = self.client.post(
                "/api/auth/admin/challenge",
                {"challengeId": prepared.data["challengeId"], "securityCode": "735194"},
                format="json",
            )
            self.client.credentials(HTTP_AUTHORIZATION="Bearer " + login.data["token"])
            stats = self.client.get("/api/admin/students/statistics")
            lookup = self.client.get(
                "/api/admin/students/lookup", {"identifier": self.student.sr_number}
            )
            directory = self.client.get(
                "/api/admin/students/directory-search", {"q": self.student.email}
            )
            updated = self.client.put(
                "/api/admin/students/{}/name".format(self.student.sr_number),
                {"name": "Updated Student"},
                format="json",
            )

        self.assertEqual(stats.status_code, 200)
        self.assertEqual(stats.data["total"], 1)
        self.assertEqual(stats.data["branches"]["MSc"], 1)
        self.assertEqual(lookup.status_code, 200)
        self.assertEqual(lookup.data["branch"], "MSc")
        self.assertEqual(directory.status_code, 200)
        self.assertEqual(len(directory.data["results"]), 1)
        self.assertEqual(directory.data["results"][0]["email"], self.student.email)
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data["student"]["name"], "Updated Student")

    def test_student_cannot_access_admin_student_routes(self):
        with patch.dict(os.environ, {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"}):
            prepared = self.client.post(
                "/api/auth/login/prepare",
                {"email": self.student.email, "password": "student-password-123", "role": "STUDENT"},
                format="json",
            )
            login = self.client.post(
                "/api/auth/login/verify",
                {
                    "credentialChallengeId": prepared.data["credentialChallengeId"],
                    "captchaChallengeId": prepared.data["captchaChallengeId"],
                    "captchaCode": prepared.data["captchaCode"],
                },
                format="json",
            )
            self.client.credentials(HTTP_AUTHORIZATION="Bearer " + login.data["token"])
            response = self.client.get("/api/admin/students/statistics")
        self.assertEqual(response.status_code, 403)

    def test_admin_settings_password_and_security_code_changes(self):
        with patch.dict(os.environ, {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"}):
            prepared = self.client.post(
                "/api/auth/login/prepare",
                {"email": ADMIN_EMAIL, "password": "admin-password-123", "role": "ADMIN"},
                format="json",
            )
            login = self.client.post(
                "/api/auth/admin/challenge",
                {"challengeId": prepared.data["challengeId"], "securityCode": "735194"},
                format="json",
            )
            self.client.credentials(HTTP_AUTHORIZATION="Bearer " + login.data["token"])
            code_captcha = self.client.post(
                "/api/auth/login/captcha", {}, format="json"
            ).data
            code_change = self.client.post(
                "/api/admin/security-code",
                {
                    "password": "admin-password-123",
                    "currentCode": "735194",
                    "newCode": "829103",
                    "confirmNewCode": "829103",
                    "captchaChallengeId": code_captcha["challengeId"],
                    "captchaCode": code_captcha["challengeCode"],
                },
                format="json",
            )
            old_login_token = login.data["token"]
            self.client.credentials(
                HTTP_AUTHORIZATION="Bearer " + code_change.data["token"]
            )
            captcha = self.client.post("/api/auth/login/captcha", {}, format="json").data
            password_change = self.client.post(
                "/api/admin/password",
                {
                    "currentPassword": "admin-password-123",
                    "securityCode": "829103",
                    "newPassword": "Changed-Admin-Password-789!",
                    "confirmPassword": "Changed-Admin-Password-789!",
                    "captchaChallengeId": captcha["challengeId"],
                    "captchaCode": captcha["challengeCode"],
                },
                format="json",
            )

        self.assertEqual(code_change.status_code, 200)
        self.assertEqual(password_change.status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + old_login_token)
        with patch.dict(os.environ, {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"}):
            self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.client.credentials(
            HTTP_AUTHORIZATION="Bearer " + code_change.data["token"]
        )
        with patch.dict(os.environ, {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"}):
            self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.client.credentials(
            HTTP_AUTHORIZATION="Bearer " + password_change.data["token"]
        )
        with patch.dict(os.environ, {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"}):
            self.assertEqual(self.client.get("/api/auth/me").status_code, 200)
        self.admin.refresh_from_db()
        self.assertTrue(verify_password("829103", self.admin.security_code_hash))
        self.assertTrue(
            verify_password("Changed-Admin-Password-789!", self.admin.password_hash)
        )
        self.assertTrue(
            AuditEvent.objects.filter(action="ADMIN_SECURITY_CODE_CHANGED").exists()
        )
        self.assertTrue(
            AuditEvent.objects.filter(action="ADMIN_PASSWORD_CHANGED").exists()
        )
        self.assertNotIn("829103", AuditEvent.objects.get(
            action="ADMIN_SECURITY_CODE_CHANGED"
        ).details)
        self.assertNotIn(
            "Changed-Admin-Password-789!",
            AuditEvent.objects.get(action="ADMIN_PASSWORD_CHANGED").details,
        )

        login_client = APIClient()
        with patch.dict(os.environ, {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"}):
            old_password = login_client.post(
                "/api/auth/login/prepare",
                {"email": ADMIN_EMAIL, "password": "admin-password-123", "role": "ADMIN"},
                format="json",
            )
            self.assertEqual(old_password.status_code, 401)
            prepared = login_client.post(
                "/api/auth/login/prepare",
                {
                    "email": ADMIN_EMAIL,
                    "password": "Changed-Admin-Password-789!",
                    "role": "ADMIN",
                },
                format="json",
            )
            old_code = login_client.post(
                "/api/auth/admin/challenge",
                {"challengeId": prepared.data["challengeId"], "securityCode": "735194"},
                format="json",
            )
            new_code = login_client.post(
                "/api/auth/admin/challenge",
                {"challengeId": prepared.data["challengeId"], "securityCode": "829103"},
                format="json",
            )
        self.assertEqual(old_code.status_code, 401)
        self.assertEqual(new_code.status_code, 200)

    def test_admin_credential_changes_reject_wrong_credentials_and_mismatches(self):
        self.client.force_authenticate(user=self.admin)

        missing_code_captcha = self.client.post(
            "/api/admin/security-code",
            {
                "password": "admin-password-123",
                "currentCode": "735194",
                "newCode": "829103",
                "confirmNewCode": "829103",
            },
            format="json",
        )
        self.assertEqual(missing_code_captcha.status_code, 400)

        missing_password_captcha = self.client.post(
            "/api/admin/password",
            {
                "currentPassword": "admin-password-123",
                "securityCode": "735194",
                "newPassword": "New-Password-888!",
                "confirmPassword": "New-Password-888!",
            },
            format="json",
        )
        self.assertEqual(missing_password_captcha.status_code, 400)

        code_captcha = self.client.post(
            "/api/auth/login/captcha", {}, format="json"
        ).data
        wrong_password = self.client.post(
            "/api/admin/security-code",
            {
                "password": "wrong-admin-password",
                "currentCode": "735194",
                "newCode": "829103",
                "confirmNewCode": "829103",
                "captchaChallengeId": code_captcha["challengeId"],
                "captchaCode": code_captcha["challengeCode"],
            },
            format="json",
        )
        self.assertEqual(wrong_password.status_code, 401)
        self.admin.refresh_from_db()
        self.assertTrue(verify_password("735194", self.admin.security_code_hash))

        code_mismatch_captcha = self.client.post(
            "/api/auth/login/captcha", {}, format="json"
        ).data
        code_mismatch = self.client.post(
            "/api/admin/security-code",
            {
                "password": "admin-password-123",
                "currentCode": "735194",
                "newCode": "829103",
                "confirmNewCode": "829104",
                "captchaChallengeId": code_mismatch_captcha["challengeId"],
                "captchaCode": code_mismatch_captcha["challengeCode"],
            },
            format="json",
        )
        self.assertEqual(code_mismatch.status_code, 400)
        self.admin.refresh_from_db()
        self.assertTrue(verify_password("735194", self.admin.security_code_hash))

        password_mismatch_captcha = self.client.post(
            "/api/auth/login/captcha", {}, format="json"
        ).data
        password_mismatch = self.client.post(
            "/api/admin/password",
            {
                "currentPassword": "admin-password-123",
                "securityCode": "735194",
                "newPassword": "New-Password-888!",
                "confirmPassword": "New-Password-999!",
                "captchaChallengeId": password_mismatch_captcha["challengeId"],
                "captchaCode": password_mismatch_captcha["challengeCode"],
            },
            format="json",
        )
        self.assertEqual(password_mismatch.status_code, 400)
        self.admin.refresh_from_db()
        self.assertTrue(
            verify_password("admin-password-123", self.admin.password_hash)
        )

        wrong_password_captcha = self.client.post(
            "/api/auth/login/captcha", {}, format="json"
        ).data
        wrong_password = self.client.post(
            "/api/admin/password",
            {
                "currentPassword": "wrong-admin-password",
                "securityCode": "735194",
                "newPassword": "New-Password-888!",
                "confirmPassword": "New-Password-888!",
                "captchaChallengeId": wrong_password_captcha["challengeId"],
                "captchaCode": wrong_password_captcha["challengeCode"],
            },
            format="json",
        )
        self.assertEqual(wrong_password.status_code, 401)
        self.admin.refresh_from_db()
        self.assertTrue(
            verify_password("admin-password-123", self.admin.password_hash)
        )

        bad_code_captcha = self.client.post(
            "/api/auth/login/captcha", {}, format="json"
        ).data
        bad_code = self.client.post(
            "/api/admin/password",
            {
                "currentPassword": "admin-password-123",
                "securityCode": "000000",
                "newPassword": "New-Password-888!",
                "confirmPassword": "New-Password-888!",
                "captchaChallengeId": bad_code_captcha["challengeId"],
                "captchaCode": bad_code_captcha["challengeCode"],
            },
            format="json",
        )
        self.assertEqual(bad_code.status_code, 401)
        self.admin.refresh_from_db()
        self.assertTrue(
            verify_password("admin-password-123", self.admin.password_hash)
        )

    def test_admin_credential_changes_rate_limit_failed_verification(self):
        self.client.force_authenticate(user=self.admin)
        responses = []
        for _ in range(5):
            captcha = self.client.post(
                "/api/auth/login/captcha", {}, format="json"
            ).data
            responses.append(self.client.post(
                "/api/admin/password",
                {
                    "currentPassword": "admin-password-123",
                    "securityCode": "000000",
                    "newPassword": "New-Password-888!",
                    "confirmPassword": "New-Password-888!",
                    "captchaChallengeId": captcha["challengeId"],
                    "captchaCode": captcha["challengeCode"],
                },
                format="json",
            ))
        self.assertTrue(all(response.status_code == 401 for response in responses))
        captcha = self.client.post(
            "/api/auth/login/captcha", {}, format="json"
        ).data
        limited = self.client.post(
            "/api/admin/password",
            {
                "currentPassword": "admin-password-123",
                "securityCode": "000000",
                "newPassword": "New-Password-888!",
                "confirmPassword": "New-Password-888!",
                "captchaChallengeId": captcha["challengeId"],
                "captchaCode": captcha["challengeCode"],
            },
            format="json",
        )
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(
            AuditEvent.objects.filter(
                action="ADMIN_CREDENTIAL_CHANGE_FAILED", details="PASSWORD"
            ).count(),
            5,
        )

    def test_student_cannot_change_admin_credentials_or_identity(self):
        self.client.force_authenticate(user=self.student)
        password = self.client.post("/api/admin/password", {}, format="json")
        security_code = self.client.post(
            "/api/admin/security-code", {}, format="json"
        )
        profile_update = self.client.patch(
            "/api/auth/me", {"email": "new-admin@example.invalid"}, format="json"
        )

        self.assertEqual(password.status_code, 403)
        self.assertEqual(security_code.status_code, 403)
        self.assertEqual(profile_update.status_code, 405)
        self.assertEqual(UserAccount.objects.filter(email__iexact=ADMIN_EMAIL).count(), 1)


class LockerAdminApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.secret_patch = patch.dict(
            os.environ,
            {"APP_JWT_SECRET": "test-secret-value-of-32-bytes-minimum"},
        )
        self.secret_patch.start()
        self.addCleanup(self.secret_patch.stop)
        self.client = APIClient()
        self.admin = UserAccount.objects.create(
            email=ADMIN_EMAIL,
            name="Locker Admin",
            role=UserAccount.Role.ADMIN,
            active=True,
            password_hash=hash_password("admin-password-123"),
            security_code_hash=hash_password("735194"),
        )
        prepared = self.client.post(
            "/api/auth/login/prepare",
            {"email": self.admin.email, "password": "admin-password-123", "role": "ADMIN"},
            format="json",
        )
        login = self.client.post(
            "/api/auth/admin/challenge",
            {"challengeId": prepared.data["challengeId"], "securityCode": "735194"},
            format="json",
        )
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + login.data["token"])
        self.locker = Locker.objects.get(code="001")

    def test_locker_list_count_and_simulation_controls_preserve_response_contract(self):
        listing = self.client.get("/api/lockers")
        count = self.client.get("/api/lockers/count")

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.data), 5)
        self.assertEqual(listing.data[0]["code"], "001")
        self.assertEqual(
            [item["code"] for item in listing.data],
            ["001", "002", "003", "004", "005"],
        )
        self.assertIn("allocationAvailable", listing.data[0])
        self.assertEqual(count.status_code, 200)
        self.assertEqual(count.data["total"], 5)

        check = self.client.post(
            "/api/lockers/{}/simulation/check".format(self.locker.pk), {}, format="json"
        )
        location = self.client.put(
            "/api/lockers/{}/location".format(self.locker.pk),
            {"latitude": 12.3, "longitude": 76.6, "radiusMeters": 50},
            format="json",
        )
        self.assertEqual(check.status_code, 200)
        self.assertTrue(check.data["telemetrySimulation"])
        self.assertEqual(location.status_code, 200)
        self.assertEqual(location.data["latitude"], 12.3)

    def test_maintenance_status_can_be_set_and_restored_safely(self):
        invalid = self.client.post(
            "/api/lockers/{}/maintenance".format(self.locker.pk),
            {"action": "UNKNOWN"},
            format="json",
        )
        maintenance = self.client.post(
            "/api/lockers/{}/maintenance".format(self.locker.pk),
            {"action": "MAINTENANCE"},
            format="json",
        )
        restored = self.client.post(
            "/api/lockers/{}/maintenance".format(self.locker.pk),
            {"action": "RESTORE"},
            format="json",
        )

        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(maintenance.status_code, 200)
        self.assertEqual(maintenance.data["status"], Locker.Status.MAINTENANCE)
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.data["status"], Locker.Status.AVAILABLE)

        self.locker.sensor_health = "FAULT"
        self.locker.status = Locker.Status.MAINTENANCE
        self.locker.save(update_fields=("sensor_health", "status"))
        blocked_restore = self.client.post(
            "/api/lockers/{}/maintenance".format(self.locker.pk),
            {"action": "RESTORE"},
            format="json",
        )
        self.assertEqual(blocked_restore.status_code, 409)

    def test_iot_telemetry_authentication_and_health_state(self):
        telemetry_secret = "device-secret-value-of-32-bytes-minimum"
        with patch.dict(os.environ, {"APP_IOT_SHARED_SECRET": telemetry_secret}):
            rejected = self.client.post(
                "/api/iot/lockers/001/telemetry",
                {
                    "distanceCm": 35.2,
                    "reedClosed": True,
                    "ultrasonicOk": True,
                    "reedOk": True,
                },
                format="json",
            )
            accepted = self.client.post(
                "/api/iot/lockers/001/telemetry",
                {
                    "distanceCm": 35.2,
                    "reedClosed": True,
                    "ultrasonicOk": True,
                    "reedOk": True,
                },
                format="json",
                HTTP_X_IOT_TOKEN=telemetry_secret,
            )

        self.assertEqual(rejected.status_code, 401)
        self.assertEqual(accepted.status_code, 200)
        self.locker.refresh_from_db()
        self.assertEqual(self.locker.sensor_health, "HEALTHY")
        self.assertTrue(self.locker.ultrasonic_healthy)
        self.assertTrue(self.locker.reed_switch_healthy)

    def test_alerts_resolve_after_sensor_recovery_and_history_is_available(self):
        telemetry_secret = "device-secret-value-of-32-bytes-minimum"
        with patch.dict(os.environ, {"APP_IOT_SHARED_SECRET": telemetry_secret}):
            for ultrasonic_ok in (True, False, True):
                result = self.client.post(
                    "/api/iot/lockers/001/telemetry",
                    {
                        "distanceCm": 35.2,
                        "reedClosed": True,
                        "ultrasonicOk": ultrasonic_ok,
                        "reedOk": True,
                    },
                    format="json",
                    HTTP_X_IOT_TOKEN=telemetry_secret,
                )
                self.assertEqual(result.status_code, 200)

        alerts = self.client.get("/api/alerts")
        history = self.client.get("/api/history")
        self.assertEqual(alerts.status_code, 200)
        ultrasonic_alert = next(
            item for item in alerts.data if item["sensorType"] == "Ultrasonic Sensor"
        )
        self.assertFalse(ultrasonic_alert["active"])
        self.assertEqual(ultrasonic_alert["status"], "HEALTHY")
        self.assertEqual(history.status_code, 200)
        self.assertTrue(any(item["action"] == "SENSOR_RECOVERED" for item in history.data))


class ParcelWorkflowApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.admin = UserAccount.objects.create(
            email="jssstucampusadmin@jssstu.edu.in",
            name="Parcel Admin",
            role=UserAccount.Role.ADMIN,
            active=True,
            password_hash=hash_password("admin-password-123"),
            security_code_hash=hash_password("735194"),
        )
        self.student = UserAccount.objects.create(
            email="parcel.student@jssstu.in",
            name="Parcel Student",
            role=UserAccount.Role.STUDENT,
            sr_number="UP800001",
            active=True,
            password_hash=hash_password("student-password-123"),
        )
        self.locker = Locker.objects.get(code="001")
        self.locker.status = Locker.Status.AVAILABLE
        self.locker.enabled = True
        self.locker.parcel_placed = False
        self.locker.simulated_ultrasonic_healthy = True
        self.locker.simulated_magnetic_healthy = True
        self.locker.simulated_door_status = "CLOSED"
        self.locker.simulated_distance_cm = 35.0
        self.locker.simulated_last_checked_at = timezone.now()
        self.locker.last_telemetry_at = timezone.now()
        self.locker.last_telemetry_simulation = True
        self.locker.save()

    def authenticate_admin(self):
        self.client.force_authenticate(user=self.admin)

    def authenticate_student(self):
        self.client.force_authenticate(user=self.student)

    def test_registration_is_idempotent_and_notifications_are_created(self):
        self.authenticate_admin()
        payload = {
            "studentIdentifier": self.student.sr_number,
            "parcelName": "Test Parcel",
            "requestId": "registration-test-001",
        }
        first = self.client.post("/api/parcels", payload, format="json")
        retry = self.client.post("/api/parcels", payload, format="json")

        self.assertEqual(first.status_code, 201)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(Parcel.objects.count(), 1)
        self.assertEqual(
            StudentNotification.objects.filter(
                student=self.student,
                category="PARCEL_REGISTERED",
            ).count(),
            1,
        )

    def test_manual_allocation_and_placement_ready_workflow(self):
        parcel = Parcel.objects.create(
            tracking_code="PCL-TEST0001",
            parcel_name="Test Parcel",
            registration_request_id="registration-test-002",
            recipient_name=self.student.name,
            student=self.student,
        )
        self.authenticate_admin()
        with patch.dict(
            os.environ,
            {
                "APP_IOT_SIMULATED_LOCKER_CODES": "001",
                "APP_DOOR_CONTROL_MODE": "simulation",
            },
        ):
            allocated = self.client.post(
                "/api/allocations/manual",
                {"parcelId": parcel.pk, "lockerId": self.locker.pk},
                format="json",
            )
            placement = self.client.post(
                "/api/parcels/{}/confirm-placement".format(parcel.pk),
                {},
                format="json",
            )

        self.assertEqual(allocated.status_code, 200)
        self.assertEqual(placement.status_code, 200)
        parcel.refresh_from_db()
        self.locker.refresh_from_db()
        self.assertEqual(parcel.status, Parcel.Status.READY)
        self.assertEqual(self.locker.status, Locker.Status.OCCUPIED)
        self.assertTrue(self.locker.parcel_placed)
        maintenance = self.client.post(
            "/api/lockers/{}/maintenance".format(self.locker.pk),
            {"action": "MAINTENANCE"},
            format="json",
        )
        self.assertEqual(maintenance.status_code, 409)

    def test_admin_collection_confirmation_releases_locker_idempotently(self):
        parcel = Parcel.objects.create(
            tracking_code="PCL-TEST0008",
            parcel_name="Collected Test Parcel",
            recipient_name=self.student.name,
            student=self.student,
            locker=self.locker,
            status=Parcel.Status.READY,
            allocation_mode=Parcel.AllocationMode.MANUAL,
        )
        self.locker.status = Locker.Status.OCCUPIED
        self.locker.parcel_placed = True
        self.locker.save(update_fields=("status", "parcel_placed"))
        self.authenticate_admin()

        released = self.client.post(
            "/api/parcels/{}/admin-release".format(parcel.pk),
            {},
            format="json",
        )

        self.assertEqual(released.status_code, 200)
        parcel.refresh_from_db()
        self.locker.refresh_from_db()
        self.assertEqual(parcel.status, Parcel.Status.COLLECTED)
        self.assertEqual(parcel.collection_mode, "ADMIN")
        self.assertIsNotNone(parcel.collected_at)
        self.assertEqual(self.locker.status, Locker.Status.AVAILABLE)
        self.assertFalse(self.locker.parcel_placed)
        self.assertEqual(released.data["locker"]["status"], Locker.Status.AVAILABLE)
        self.assertEqual(
            AuditEvent.objects.filter(
                action="LOCKER_RELEASED",
                parcel_id=parcel.pk,
            ).count(),
            1,
        )

        repeated = self.client.post(
            "/api/parcels/{}/admin-release".format(parcel.pk),
            {},
            format="json",
        )

        self.assertEqual(repeated.status_code, 200)
        self.assertIn("already collected", repeated.data["message"])
        self.assertEqual(
            AuditEvent.objects.filter(
                action="LOCKER_RELEASED",
                parcel_id=parcel.pk,
            ).count(),
            1,
        )

    def test_admin_collection_confirmation_requires_admin_and_ready_parcel(self):
        parcel = Parcel.objects.create(
            tracking_code="PCL-TEST0009",
            parcel_name="Pending Test Parcel",
            recipient_name=self.student.name,
            student=self.student,
            locker=self.locker,
            status=Parcel.Status.ALLOCATED,
            allocation_mode=Parcel.AllocationMode.MANUAL,
        )
        self.locker.status = Locker.Status.RESERVED
        self.locker.save(update_fields=("status",))
        endpoint = "/api/parcels/{}/admin-release".format(parcel.pk)

        unauthenticated = self.client.post(endpoint, {}, format="json")
        self.authenticate_student()
        student_attempt = self.client.post(endpoint, {}, format="json")
        self.authenticate_admin()
        invalid_state = self.client.post(endpoint, {}, format="json")

        self.assertEqual(unauthenticated.status_code, 401)
        self.assertEqual(student_attempt.status_code, 403)
        self.assertEqual(invalid_state.status_code, 409)
        parcel.refresh_from_db()
        self.locker.refresh_from_db()
        self.assertEqual(parcel.status, Parcel.Status.ALLOCATED)
        self.assertEqual(self.locker.status, Locker.Status.RESERVED)

    def test_manual_allocation_rejects_maintenance_and_duplicate_assignments(self):
        first = Parcel.objects.create(
            tracking_code="PCL-TEST0004",
            parcel_name="First Test Parcel",
            registration_request_id="registration-test-004",
            recipient_name=self.student.name,
            student=self.student,
        )
        second = Parcel.objects.create(
            tracking_code="PCL-TEST0005",
            parcel_name="Second Test Parcel",
            registration_request_id="registration-test-005",
            recipient_name=self.student.name,
            student=self.student,
        )
        self.authenticate_admin()
        with patch.dict(
            os.environ,
            {
                "APP_IOT_SIMULATED_LOCKER_CODES": "001",
                "APP_DOOR_CONTROL_MODE": "simulation",
            },
        ):
            self.locker.status = Locker.Status.MAINTENANCE
            self.locker.save(update_fields=("status",))
            blocked = self.client.post(
                "/api/allocations/manual",
                {"parcelId": first.pk, "lockerId": self.locker.pk},
                format="json",
            )
            self.locker.status = Locker.Status.AVAILABLE
            self.locker.save(update_fields=("status",))
            allocated = self.client.post(
                "/api/allocations/manual",
                {"parcelId": first.pk, "lockerId": self.locker.pk},
                format="json",
            )
            duplicate_parcel = self.client.post(
                "/api/allocations/manual",
                {"parcelId": first.pk, "lockerId": self.locker.pk},
                format="json",
            )
            duplicate_locker = self.client.post(
                "/api/allocations/manual",
                {"parcelId": second.pk, "lockerId": self.locker.pk},
                format="json",
            )

        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(allocated.status_code, 200)
        self.assertEqual(duplicate_parcel.status_code, 409)
        self.assertEqual(duplicate_locker.status_code, 409)

    def test_three_incorrect_otp_attempts_cancel_and_audit(self):
        parcel = Parcel.objects.create(
            tracking_code="PCL-TEST-OTP-LIMIT",
            parcel_name="OTP Limit Parcel",
            registration_request_id="registration-test-otp-limit",
            recipient_name=self.student.name,
            student=self.student,
            locker=self.locker,
            status=Parcel.Status.READY,
            allocation_mode=Parcel.AllocationMode.MANUAL,
            ready_at=timezone.now(),
        )
        self.authenticate_student()
        with patch.dict(
            os.environ,
            {
                "APP_LOCATION_VERIFICATION_MODE": "simulation",
                "APP_DOOR_CONTROL_MODE": "simulation",
            },
        ):
            location = self.client.post(
                "/api/student/parcels/{}/location-verification".format(parcel.pk),
                {"simulationAcknowledged": True},
                format="json",
            )
            captcha = self.client.post(
                "/api/student/parcels/{}/captcha".format(parcel.pk),
                {},
                format="json",
            )
            captcha_verified = self.client.post(
                "/api/student/parcels/{}/captcha/verify".format(parcel.pk),
                {
                    "challengeId": captcha.data["challengeId"],
                    "code": captcha.data["challengeCode"],
                },
                format="json",
            )
            otp = self.client.post(
                "/api/student/parcels/{}/otp".format(parcel.pk),
                {
                    "verificationToken": location.data["verificationToken"],
                    "captchaVerificationToken": captcha_verified.data["verificationToken"],
                },
                format="json",
            )
            self.assertEqual(otp.status_code, 200)
            responses = []
            for index in range(3):
                code = str(100000 + index)
                if code == otp.data["code"]:
                    code = str(200000 + index)
                location = self.client.post(
                    "/api/student/parcels/{}/location-verification".format(parcel.pk),
                    {"simulationAcknowledged": True},
                    format="json",
                )
                responses.append(
                    self.client.post(
                        "/api/student/parcels/{}/open".format(parcel.pk),
                        {
                            "code": code,
                            "verificationToken": location.data["verificationToken"],
                        },
                        format="json",
                    )
                )

        self.assertEqual([r.status_code for r in responses], [400, 400, 429])
        parcel.refresh_from_db()
        otp_record = ParcelOtp.objects.get(parcel=parcel)
        self.assertEqual(parcel.status, Parcel.Status.CANCELLED)
        self.assertEqual(otp_record.attempts_in_window, 3)
        self.assertIsNotNone(otp_record.locked_until)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="PARCEL_CANCELLED_OTP_ATTEMPT_LIMIT",
                parcel_id=parcel.pk,
                locker_id=self.locker.pk,
            ).exists()
        )
        self.locker.refresh_from_db()
        self.assertEqual(self.locker.status, Locker.Status.AVAILABLE)

    def test_location_captcha_otp_and_simulated_collection(self):
        parcel = Parcel.objects.create(
            tracking_code="PCL-TEST0002",
            parcel_name="Collection Parcel",
            registration_request_id="registration-test-003",
            recipient_name=self.student.name,
            student=self.student,
            locker=self.locker,
            status=Parcel.Status.READY,
            allocation_mode=Parcel.AllocationMode.MANUAL,
            ready_at=timezone.now(),
        )
        self.authenticate_student()
        with patch.dict(
            os.environ,
            {
                "APP_LOCATION_VERIFICATION_MODE": "simulation",
                "APP_DOOR_CONTROL_MODE": "simulation",
                "APP_IOT_SIMULATED_LOCKER_CODES": "001",
            },
        ):
            location = self.client.post(
                "/api/student/parcels/{}/location-verification".format(parcel.pk),
                {"simulationAcknowledged": True},
                format="json",
            )
            captcha = self.client.post(
                "/api/student/parcels/{}/captcha".format(parcel.pk),
                {},
                format="json",
            )
            captcha_verified = self.client.post(
                "/api/student/parcels/{}/captcha/verify".format(parcel.pk),
                {
                    "challengeId": captcha.data["challengeId"],
                    "code": captcha.data["challengeCode"],
                },
                format="json",
            )
            otp = self.client.post(
                "/api/student/parcels/{}/otp".format(parcel.pk),
                {
                    "verificationToken": location.data["verificationToken"],
                    "captchaVerificationToken": captcha_verified.data["verificationToken"],
                },
                format="json",
            )
            location = self.client.post(
                "/api/student/parcels/{}/location-verification".format(parcel.pk),
                {"simulationAcknowledged": True},
                format="json",
            )
            opened = self.client.post(
                "/api/student/parcels/{}/open".format(parcel.pk),
                {
                    "code": otp.data["code"],
                    "verificationToken": location.data["verificationToken"],
                },
                format="json",
            )

        self.assertEqual(location.status_code, 200)
        self.assertEqual(otp.status_code, 200)
        self.assertEqual(opened.status_code, 200)
        parcel.refresh_from_db()
        self.assertEqual(parcel.status, Parcel.Status.COLLECTED)
        otp_record = ParcelOtp.objects.get(parcel=parcel)
        self.assertIsNotNone(otp_record.used_at)
        self.locker.refresh_from_db()
        self.assertEqual(self.locker.status, Locker.Status.AVAILABLE)
        self.assertFalse(self.locker.parcel_placed)

    def test_notification_read_and_clear_contract(self):
        parcel = Parcel.objects.create(
            tracking_code="PCL-TEST0003",
            parcel_name="Notification Parcel",
            recipient_name=self.student.name,
            student=self.student,
        )
        notification = StudentNotification.objects.create(
            student=self.student,
            parcel=parcel,
            event_key="test:notification",
            category="PARCEL_READY",
            message="Your parcel is ready",
        )
        self.authenticate_student()

        read = self.client.patch(
            "/api/student/notifications/{}/read".format(notification.pk),
            {},
            format="json",
        )
        cleared = self.client.delete("/api/student/notifications/clear")

        self.assertEqual(read.status_code, 200)
        self.assertIsNotNone(read.data["readAt"])
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.data["deleted"], 1)

    def test_student_parcel_list_contains_only_the_authenticated_students_records(self):
        other_student = UserAccount.objects.create(
            email="other.parcel.student@jssstu.in",
            name="Other Student",
            role=UserAccount.Role.STUDENT,
            sr_number="UP800002",
            active=True,
            password_hash=hash_password("student-password-456"),
        )
        own_parcel = Parcel.objects.create(
            tracking_code="PCL-TEST0006",
            parcel_name="Own Parcel",
            recipient_name=self.student.name,
            student=self.student,
        )
        Parcel.objects.create(
            tracking_code="PCL-TEST0007",
            parcel_name="Private Parcel",
            recipient_name=other_student.name,
            student=other_student,
        )
        self.authenticate_student()

        response = self.client.get("/api/student/parcels")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.data], [own_parcel.pk])

    def test_student_can_register_a_parcel_idempotently_for_admin_allocation(self):
        self.authenticate_student()
        payload = {
            "parcelName": "Student-registered parcel",
            "requestId": "student-parcel-request-001",
        }

        created = self.client.post(
            "/api/student/parcels",
            payload,
            format="json",
        )
        retry = self.client.post(
            "/api/student/parcels",
            payload,
            format="json",
        )

        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.data["status"], Parcel.Status.PENDING)
        self.assertIsNone(created.data["locker"])
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.data["id"], created.data["id"])
        self.assertEqual(Parcel.objects.filter(student=self.student).count(), 1)

    def test_admin_history_individual_delete_requires_security_code(self):
        audit = AuditEvent.objects.create(
            action="TEST_EVENT",
            actor=self.admin.email,
            details="Test audit record",
        )
        self.authenticate_admin()

        rejected = self.client.post(
            "/api/admin/history/{}/delete".format(audit.pk),
            {"securityCode": "000000"},
            format="json",
        )
        deleted = self.client.post(
            "/api/admin/history/{}/delete".format(audit.pk),
            {"securityCode": "735194"},
            format="json",
        )

        self.assertEqual(rejected.status_code, 401)
        self.assertEqual(deleted.status_code, 200)
        self.assertFalse(AuditEvent.objects.filter(pk=audit.pk).exists())

    def test_delete_registration_preserves_allocated_parcel(self):
        allocated = Parcel.objects.create(
            tracking_code="PCL-TEST0004",
            parcel_name="Allocated Parcel",
            recipient_name=self.student.name,
            student=self.student,
            locker=self.locker,
            status=Parcel.Status.ALLOCATED,
            allocation_mode=Parcel.AllocationMode.MANUAL,
        )
        self.authenticate_admin()

        rejected = self.client.delete(
            "/api/parcels/{}".format(allocated.pk),
            format="json",
        )

        self.assertEqual(rejected.status_code, 409)
        self.assertTrue(Parcel.objects.filter(pk=allocated.pk).exists())

    def test_pending_parcel_delete_is_audited_and_repeat_request_is_safe(self):
        parcel = Parcel.objects.create(
            tracking_code="PCL-TEST0008",
            parcel_name="Pending Parcel",
            recipient_name=self.student.name,
            student=self.student,
        )
        self.authenticate_student()

        rejected = self.client.delete("/api/parcels/{}".format(parcel.pk), format="json")

        self.assertEqual(rejected.status_code, 403)
        self.assertTrue(Parcel.objects.filter(pk=parcel.pk).exists())
        self.authenticate_admin()
        request_started_at = timezone.now()

        deleted = self.client.delete(
            "/api/parcels/{}".format(parcel.pk),
            format="json",
            HTTP_X_REQUEST_ID="f860cd80-9d8b-48fc-880c-5f5c5a2161c9",
            HTTP_USER_AGENT="Parcel deletion regression test",
            HTTP_ORIGIN="http://localhost:8000",
            REMOTE_ADDR="203.0.113.24",
            HTTP_AUTHORIZATION="Bearer do-not-log-this-token",
            HTTP_COOKIE="sessionid=do-not-log-this-cookie",
        )

        self.assertEqual(deleted.status_code, 200)
        self.assertFalse(Parcel.objects.filter(pk=parcel.pk).exists())
        event = AuditEvent.objects.get(action="PARCEL_DELETED", actor=self.admin.email)
        self.assertEqual(event.parcel_id, parcel.pk)
        self.assertGreaterEqual(event.created_at, request_started_at)
        message, metadata_json = event.details.split("\nAudit metadata: ", 1)
        metadata = json.loads(metadata_json)
        self.assertIn(parcel.tracking_code, message)
        self.assertEqual(metadata["admin_user_id"], self.admin.pk)
        self.assertEqual(metadata["request_id"], "f860cd80-9d8b-48fc-880c-5f5c5a2161c9")
        self.assertEqual(metadata["client_ip"], "203.0.113.24")
        self.assertEqual(metadata["user_agent"], "Parcel deletion regression test")
        self.assertEqual(metadata["origin"], "http://localhost:8000")
        self.assertGreaterEqual(
            datetime.fromisoformat(metadata["request_timestamp"]),
            request_started_at,
        )
        self.assertNotIn("do-not-log-this-token", event.details)
        self.assertNotIn("do-not-log-this-cookie", event.details)

        repeated = self.client.delete("/api/parcels/{}".format(parcel.pk), format="json")
        self.assertEqual(repeated.status_code, 404)
        self.assertEqual(AuditEvent.objects.filter(action="PARCEL_DELETED").count(), 1)

    def test_delete_rejects_pending_parcels_with_allocation_history(self):
        allocated_at = timezone.now()
        parcel_with_allocation_timestamp = Parcel.objects.create(
            tracking_code="PCL-TEST0009",
            parcel_name="Previously Allocated",
            recipient_name=self.student.name,
            student=self.student,
            status=Parcel.Status.PENDING,
            allocated_at=allocated_at,
        )
        parcel_with_allocation_event = Parcel.objects.create(
            tracking_code="PCL-TEST0010",
            parcel_name="Legacy Allocation",
            recipient_name=self.student.name,
            student=self.student,
        )
        AuditEvent.objects.create(
            action="LOCKER_ALLOCATED",
            actor=self.admin.email,
            details="Historical allocation",
            parcel_id=parcel_with_allocation_event.pk,
        )
        collected = Parcel.objects.create(
            tracking_code="PCL-TEST0011",
            parcel_name="Collected Parcel",
            recipient_name=self.student.name,
            student=self.student,
            status=Parcel.Status.COLLECTED,
            collected_at=allocated_at,
        )
        self.authenticate_admin()

        responses = [
            self.client.delete("/api/parcels/{}".format(parcel.pk), format="json")
            for parcel in (
                parcel_with_allocation_timestamp,
                parcel_with_allocation_event,
                collected,
            )
        ]

        self.assertEqual([response.status_code for response in responses], [409, 409, 409])
        self.assertEqual(Parcel.objects.count(), 3)

    def test_audit_metadata_discards_non_request_ids_and_non_origin_values(self):
        parcel = Parcel.objects.create(
            tracking_code="PCL-TEST0012",
            parcel_name="Metadata Parcel",
            recipient_name=self.student.name,
            student=self.student,
        )
        self.authenticate_admin()

        response = self.client.delete(
            "/api/parcels/{}".format(parcel.pk),
            format="json",
            HTTP_X_REQUEST_ID="Bearer do-not-store-this-secret",
            HTTP_ORIGIN="https://admin.example.test/?token=do-not-store-this-secret",
        )

        self.assertEqual(response.status_code, 200)
        event = AuditEvent.objects.get(action="PARCEL_DELETED", parcel_id=parcel.pk)
        metadata = json.loads(event.details.split("\nAudit metadata: ", 1)[1])
        self.assertEqual(str(uuid.UUID(metadata["request_id"])), metadata["request_id"])
        self.assertIsNone(metadata["origin"])
        self.assertNotIn("do-not-store-this-secret", event.details)
