import logging
from datetime import timedelta

from django.db import DatabaseError
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from cloud.analytics import cloud_sensor_history
from cloud.observer import observe_cloud_database
from local_service.observer import build_local_observer_report
from .models import Locker, LockerSensorReading, UserAccount


logger = logging.getLogger(__name__)


class ObserverStatusView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if request.user.role != UserAccount.Role.ADMIN:
            return Response(
                {"message": "Admin access required"},
                status=status.HTTP_403_FORBIDDEN,
            )

        observed_at = timezone.now()
        try:
            locker_codes = list(Locker.objects.values_list("code", flat=True))
            stored_readings = list(
                LockerSensorReading.objects.filter(
                    received_at__gte=observed_at - timedelta(hours=24)
                )
                .order_by("locker_id", "-received_at", "-pk")
                .values(
                    "locker__code",
                    "source",
                    "received_at",
                    "ultrasonic_status",
                    "magnetic_status",
                )
            )
        except DatabaseError:
            logger.exception("Local observer database query failed.")
            local = {
                "status": "UNAVAILABLE",
                "api": "HEALTHY",
                "database": "UNAVAILABLE",
                "observedAt": observed_at.isoformat(),
            }
            return Response(
                {
                    "local": local,
                    "cloud": {
                        "database": observe_cloud_database(),
                        "history": cloud_sensor_history(observed_at),
                    },
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        readings = [
            {
                "locker_code": reading["locker__code"],
                "source": reading["source"],
                "timestamp": reading["received_at"],
                "ultrasonic_status": reading["ultrasonic_status"],
                "magnetic_status": reading["magnetic_status"],
            }
            for reading in stored_readings
        ]
        local = build_local_observer_report(
            locker_codes,
            readings,
            observed_at,
            api_status="HEALTHY",
            database_status="HEALTHY",
        )
        return Response(
            {
                "local": local,
                "cloud": {
                    "database": observe_cloud_database(),
                    "history": cloud_sensor_history(observed_at),
                },
            }
        )
