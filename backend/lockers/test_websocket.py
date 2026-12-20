import json
import os
import time
from unittest.mock import patch

import jwt
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from config.asgi import application
from .models import Locker, LockerSensorReading, UserAccount
from .websocket import ADMIN_SENSOR_GROUP


@override_settings(
    CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
)
class SensorReadingBroadcastTests(TestCase):
    def setUp(self):
        self.api = APIClient()
        self.layer = get_channel_layer()
        self.channel = async_to_sync(self.layer.new_channel)()
        async_to_sync(self.layer.group_add)(ADMIN_SENSOR_GROUP, self.channel)

    def tearDown(self):
        async_to_sync(self.layer.group_discard)(ADMIN_SENSOR_GROUP, self.channel)

    def post_device_reading(self, timestamp):
        payload = {
            "locker_id": "LOCKER_001",
            "door_status": "CLOSED",
            "ultrasonic_status": "HEALTHY",
            "distance_cm": 42.5,
            "magnetic_status": "HEALTHY",
            "magnetic_contact_status": "CLOSED",
            "availability": "AVAILABLE",
            "source": "PHYSICAL",
            "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
        }
        with patch.dict(os.environ, {"APP_IOT_SHARED_SECRET": "websocket-test-secret-" + "x" * 24}):
            return self.api.post(
                "/api/sensors/readings/",
                payload,
                format="json",
                HTTP_X_IOT_TOKEN="websocket-test-secret-" + "x" * 24,
            )

    def test_device_reading_is_broadcast_after_its_database_commit(self):
        observed_at = timezone.now().replace(microsecond=0)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post_device_reading(observed_at)

        self.assertEqual(response.status_code, 201)
        persisted = LockerSensorReading.objects.get(locker__code="001")
        message = async_to_sync(self.layer.receive)(self.channel)
        self.assertEqual(message["type"], "sensor.reading")
        self.assertEqual(message["reading"]["id"], persisted.pk)
        self.assertEqual(message["reading"]["locker_id"], "LOCKER_001")
        self.assertEqual(message["reading"]["source"], "PHYSICAL")

    def test_manual_reading_is_broadcast_after_persistence(self):
        admin = UserAccount.objects.create(
            email="sensor-ws-admin@example.test",
            name="Sensor WebSocket Admin",
            role=UserAccount.Role.ADMIN,
            password_hash="unused",
        )
        self.api.force_authenticate(user=admin)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.api.post(
                "/api/sensors/manual-readings/",
                {
                    "lockerId": "LOCKER_001",
                    "distanceCm": 42.5,
                    "doorStatus": "CLOSED",
                    "ultrasonicStatus": "HEALTHY",
                    "magneticStatus": "HEALTHY",
                },
                format="json",
            )

        self.assertEqual(response.status_code, 201)
        persisted = LockerSensorReading.objects.get(source="MANUAL")
        message = async_to_sync(self.layer.receive)(self.channel)
        self.assertEqual(message["reading"]["id"], persisted.pk)
        self.assertEqual(message["reading"]["source"], "MANUAL")

    def test_duplicate_device_reading_does_not_publish_twice(self):
        observed_at = timezone.now().replace(microsecond=0)
        with (
            patch("lockers.views.publish_sensor_reading") as publish,
            self.captureOnCommitCallbacks(execute=True),
        ):
            first = self.post_device_reading(observed_at)
            second = self.post_device_reading(observed_at)

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        publish.assert_called_once()


class AdminSensorSocketAuthorizationTests(TransactionTestCase):
    jwt_secret = "admin-sensor-websocket-test-secret-long-enough"

    def setUp(self):
        self.client = Client()
        self.environment = patch.dict(os.environ, {"APP_JWT_SECRET": self.jwt_secret})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def make_user(self, role, **overrides):
        return UserAccount.objects.create(
            email=f"{role.lower()}-sensor-socket@example.test",
            name=f"{role.title()} Sensor Socket",
            role=role,
            password_hash="unused",
            auth_token_version=f"socket-version-{role}",
            **overrides,
        )

    def session_cookie(self, user):
        now = int(time.time())
        token = jwt.encode(
            {
                "sub": user.email,
                "role": user.role,
                "authTokenVersion": user.auth_token_version,
                "iat": now,
                "exp": now + 3600,
            },
            self.jwt_secret,
            algorithm="HS256",
        )
        response = self.client.post(
            "/api/auth/web-session",
            data=json.dumps({}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        )
        self.assertEqual(response.status_code, 200)
        cookie = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        return f"{settings.SESSION_COOKIE_NAME}={cookie}".encode()

    def expired_session_cookie(self, cookie):
        session = SessionStore(session_key=cookie.split(b"=", 1)[1].decode())
        session_data = session.load()
        session_data["expires_at"] = int(time.time()) - 1
        session.update(session_data)
        session.save()
        return f"{settings.SESSION_COOKIE_NAME}={session.session_key}".encode()

    @staticmethod
    async def connect(cookie=None):
        headers = [
            (b"host", b"localhost"),
            (b"origin", b"http://localhost"),
        ]
        if cookie:
            headers.append((b"cookie", cookie))
        communicator = WebsocketCommunicator(
            application,
            "/ws/admin/sensors/",
            headers=headers,
        )
        result = await communicator.connect()
        if result[0]:
            await communicator.disconnect()
        return result

    def test_active_admin_session_can_connect(self):
        admin = self.make_user(UserAccount.Role.ADMIN)
        cookie = self.session_cookie(admin)

        result = async_to_sync(self.connect)(cookie)

        self.assertTrue(result[0])

    def test_anonymous_and_student_sessions_are_rejected(self):
        anonymous = async_to_sync(self.connect)()
        student = self.make_user(UserAccount.Role.STUDENT)
        student_result = async_to_sync(self.connect)(self.session_cookie(student))

        self.assertFalse(anonymous[0])
        self.assertFalse(student_result[0])

    def test_revoked_admin_session_is_rejected(self):
        admin = self.make_user(UserAccount.Role.ADMIN)
        cookie = self.session_cookie(admin)
        admin.auth_token_version = "revoked-version"
        admin.save(update_fields=("auth_token_version",))

        result = async_to_sync(self.connect)(cookie)

        self.assertFalse(result[0])

    def test_expired_admin_session_is_rejected(self):
        admin = self.make_user(UserAccount.Role.ADMIN)
        cookie = self.expired_session_cookie(self.session_cookie(admin))

        result = async_to_sync(self.connect)(cookie)

        self.assertFalse(result[0])

    def test_admin_forced_credential_change_is_rejected(self):
        admin = self.make_user(
            UserAccount.Role.ADMIN,
            must_change_password=True,
        )
        cookie = self.session_cookie(admin)

        result = async_to_sync(self.connect)(cookie)

        self.assertFalse(result[0])
