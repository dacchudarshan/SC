import logging
import threading
import time

from django.contrib import admin
from django.db import DatabaseError, connections
from django.urls import include, path
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import template_views

logger = logging.getLogger(__name__)

_HEALTH_PROBE_CACHE_SECONDS = 5
_health_probe_lock = threading.Lock()
_health_probe_success_expires_at = 0.0


class HealthView(APIView):
    permission_classes = (AllowAny,)

    def get(self, request):
        global _health_probe_success_expires_at

        with _health_probe_lock:
            if time.monotonic() < _health_probe_success_expires_at:
                return Response({"status": "ok"})
            try:
                with connections["default"].cursor() as cursor:
                    cursor.execute("SELECT 1")
                    cursor.fetchone()
            except DatabaseError:
                _health_probe_success_expires_at = 0.0
                logger.exception("Health check database query failed")
                return Response(
                    {"status": "unhealthy", "database": "unavailable"},
                    status=503,
                )
            _health_probe_success_expires_at = (
                time.monotonic() + _HEALTH_PROBE_CACHE_SECONDS
            )
        return Response({"status": "ok"})


class PingView(APIView):
    permission_classes = (AllowAny,)

    def get(self, request):
        return Response({"status": "ok"})

urlpatterns = [
    path("", template_views.home),
    path("login", template_views.login, name="login"),
    path("register/admin", template_views.admin_registration_redirect),
    path("register/student", template_views.student_registration),
    path("forgot/<str:role>", template_views.password_recovery),
    path("access-denied", template_views.access_denied),
    path("access-expired/<str:role>", template_views.access_expired),
    path("admin/dashboard", template_views.admin_dashboard),
    path("admin/students", template_views.admin_students),
    path("admin/lockers", template_views.admin_lockers),
    path("admin/3d-view", template_views.admin_3d_view),
    path("admin/settings", template_views.admin_settings),
    path("admin/live-sensors", template_views.admin_live_sensors),
    path("admin/parcels", template_views.admin_parcels),
    path("admin/sensors", template_views.admin_sensors_redirect),
    path("admin/alerts", template_views.admin_alerts),
    path("admin/analytics", template_views.admin_analytics),
    path("admin/history", template_views.admin_history),
    path("admin/activity", template_views.admin_activity),
    path("student/dashboard", template_views.student_dashboard),
    path("student/parcels", template_views.student_parcels),
    path("student/collection", template_views.student_collection),
    path("student/history", template_views.student_history),
    path("student/settings", template_views.student_settings),
    path("api/", include("lockers.urls")),
    path("api/ping/", PingView.as_view()),
    path("api/health/", HealthView.as_view()),
    path("admin/", admin.site.urls),
]
