import os

from asgiref.sync import ThreadSensitiveContext
from django.core.asgi import get_asgi_application

from config.asgi_executor_pool import BoundedThreadSensitiveExecutorPool

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

django_asgi_application = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.urls import path
from lockers.consumers import AdminSensorConsumer
from lockers.websocket import CampusPortalSessionMiddleware

protocol_application = ProtocolTypeRouter(
    {
        "http": django_asgi_application,
        "websocket": AllowedHostsOriginValidator(
            CampusPortalSessionMiddleware(
                URLRouter(
                    [
                        path("ws/admin/sensors/", AdminSensorConsumer.as_asgi()),
                    ]
                )
            )
        ),
    }
)
http_executor_pool = BoundedThreadSensitiveExecutorPool(
    size=4,
    thread_name_prefix="django-http",
)


async def application(scope, receive, send):
    if scope["type"] != "http":
        await protocol_application(scope, receive, send)
        return

    path = scope.get("path", "")
    has_authorization = any(
        name.lower() == b"authorization"
        for name, _value in scope.get("headers", ())
    )
    if path.startswith("/static/") or (
        path == "/api/ping/" and not has_authorization
    ):
        await django_asgi_application(scope, receive, send)
        return

    async with http_executor_pool.lease() as executor:
        async with ThreadSensitiveContext(executor=executor):
            await django_asgi_application(scope, receive, send)
