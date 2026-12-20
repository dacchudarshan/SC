import logging
import time
from http.cookies import CookieError, SimpleCookie

from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.layers import get_channel_layer
from django.conf import settings
from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.core.exceptions import SuspiciousOperation
from django.core.signing import BadSignature
from django.db import DatabaseError
from redis.exceptions import RedisError

from .models import LockerSensorReading, UserAccount


logger = logging.getLogger(__name__)
ADMIN_SENSOR_GROUP = "admin.sensor.updates"


class CampusPortalSessionMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        headers = dict(scope.get("headers", ()))
        raw_cookie = headers.get(b"cookie", b"").decode("latin-1")
        cookies = SimpleCookie()
        try:
            cookies.load(raw_cookie)
        except CookieError:
            cookies = SimpleCookie()
        session_cookie = cookies.get(settings.SESSION_COOKIE_NAME)
        user = await load_portal_user(session_cookie.value if session_cookie else None)
        await self.app({**scope, "portal_user": user}, receive, send)


@database_sync_to_async
def load_portal_user(session_key):
    if not session_key:
        return None
    try:
        session_data = SessionStore(session_key=session_key).load()
    except (BadSignature, SuspiciousOperation, ValueError, TypeError):
        return None

    user_id = session_data.get("user_id")
    role = session_data.get("role")
    expiry = session_data.get("expires_at")
    if (
        not user_id
        or role not in UserAccount.Role.values
        or isinstance(expiry, bool)
        or not isinstance(expiry, int)
        or expiry <= int(time.time())
    ):
        return None
    try:
        user = UserAccount.objects.get(pk=user_id, active=True)
    except UserAccount.DoesNotExist:
        return None
    if (
        user.role != role
        or session_data.get("auth_token_version") != user.auth_token_version
    ):
        return None
    return user


def publish_sensor_reading(reading_id):
    try:
        reading = LockerSensorReading.objects.select_related("locker").get(pk=reading_id)
        layer = get_channel_layer()
        if layer is None:
            logger.error("Sensor reading %s persisted without a configured channel layer.", reading_id)
            return
        async_to_sync(layer.group_send)(
            ADMIN_SENSOR_GROUP,
            {
                "type": "sensor.reading",
                "reading": {
                    "id": reading.pk,
                    "locker_id": "LOCKER_" + reading.locker.code,
                    "door_status": reading.door_status,
                    "ultrasonic_status": reading.ultrasonic_status,
                    "magnetic_status": reading.magnetic_status,
                    "magnetic_contact_status": reading.magnetic_contact_status,
                    "overall_health": reading.overall_health,
                    "distance_cm": reading.distance_cm,
                    "availability": reading.availability,
                    "source": reading.source,
                    "timestamp": (reading.observed_at or reading.received_at).isoformat(),
                    "received_at": reading.received_at.isoformat(),
                },
            },
        )
    except LockerSensorReading.DoesNotExist:
        logger.exception("Could not publish missing persisted sensor reading %s.", reading_id)
    except (DatabaseError, OSError, RedisError):
        logger.exception("Could not publish persisted sensor reading %s.", reading_id)
