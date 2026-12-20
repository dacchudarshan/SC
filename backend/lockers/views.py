from datetime import timedelta
from functools import lru_cache, wraps
import logging

from django.db import DatabaseError, connection, transaction
from django.db.models import Count, F, Q, Window
from django.db.models.functions import RowNumber
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import IoTSensorPermission
from .models import AuditEvent, FIVE_LOCKER_CODES, Locker, LockerSensorReading, UserAccount
from .sensor_simulator import PARCEL_DISTANCE_CM
from .serializers import (
    LockerSerializer,
    ManualSensorReadingSerializer,
    SensorReadingSerializer,
)
from .websocket import publish_sensor_reading

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _sensor_reading_schema_compatible():
    with connection.cursor() as cursor:
        description = connection.introspection.get_table_description(
            cursor,
            LockerSensorReading._meta.db_table,
        )
    existing_columns = {column.name for column in description}
    required_columns = {
        field.column for field in LockerSensorReading._meta.concrete_fields
    }
    missing_columns = required_columns - existing_columns
    if missing_columns:
        logger.error(
            "Sensor readings are unavailable; database schema is missing columns: %s",
            ", ".join(sorted(missing_columns)),
        )
        return False
    return True


def _sensor_schema_unavailable_response():
    return Response(
        {"message": "Sensor readings are unavailable because the database schema is incomplete."},
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _sensor_database_errors_as_503(operation):
    def decorate(view_method):
        @wraps(view_method)
        def wrapped(self, request, *args, **kwargs):
            try:
                return view_method(self, request, *args, **kwargs)
            except DatabaseError as error:
                logger.error("%s failed; persistence was not confirmed: %s", operation, error)
                return Response(
                    {
                        "message": (
                            "Sensor database is unavailable or schema is incomplete; "
                            "persistence was not confirmed."
                        )
                    },
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

        return wrapped

    return decorate


def normalize_locker_id(value):
    value = str(value).strip().upper()
    if value.startswith("LOCKER_"):
        value = value.removeprefix("LOCKER_")
    if value.isdigit():
        value = value.zfill(3)
    return value


class SensorReadingCreateView(APIView):
    permission_classes = (IoTSensorPermission,)

    def get_permissions(self):
        if self.request.method == "GET":
            return (IsAuthenticated(),)
        return super().get_permissions()

    def get(self, request):
        try:
            if not _sensor_reading_schema_compatible():
                return _sensor_schema_unavailable_response()
            readings = LockerSensorReading.objects.select_related("locker").order_by(
                "-received_at", "-pk"
            ).filter(locker__code__in=FIVE_LOCKER_CODES)
            if request.user.role != UserAccount.Role.ADMIN:
                readings = readings.exclude(source="MANUAL")
            if request.query_params.get("latest_device_readings") == "true":
                readings = (
                    readings.filter(
                        source__in=(
                            "PHYSICAL",
                            "PICO_W",
                            "WOKWI_SIMULATED",
                            "SOFTWARE_SIMULATED",
                        )
                    )
                    .annotate(
                        device_reading_rank=Window(
                            expression=RowNumber(),
                            partition_by=(F("locker_id"),),
                            order_by=(F("received_at").desc(), F("pk").desc()),
                        )
                    )
                    .filter(device_reading_rank=1)
                    .order_by("locker__code")
                )
            locker_id = request.query_params.get("locker_id")
            if locker_id:
                readings = readings.filter(locker__code=normalize_locker_id(locker_id))
            try:
                limit = int(request.query_params.get("limit", "1000"))
            except (TypeError, ValueError):
                limit = 1000
            limit = min(max(limit, 1), 1000)
            data = [
                {
                    "locker_id": "LOCKER_" + reading.locker.code,
                    "door_status": reading.door_status,
                    "ultrasonic_status": reading.ultrasonic_status,
                    "distance_cm": reading.distance_cm,
                    "magnetic_status": reading.magnetic_status,
                    "magnetic_contact_status": reading.magnetic_contact_status,
                    "availability": reading.availability,
                    "overall_health": reading.overall_health,
                    "source": reading.source,
                    "created_by": reading.created_by_id,
                    "timestamp": reading.observed_at or reading.received_at,
                    "received_at": reading.received_at,
                }
                for reading in readings[:limit]
            ]
        except DatabaseError as error:
            logger.error("Sensor readings database query failed: %s", error)
            return Response(
                {"message": "Sensor database is unavailable or schema is incomplete."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(data)

    @_sensor_database_errors_as_503("Sensor reading creation")
    def post(self, request):
        serializer = SensorReadingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        locker_code = normalize_locker_id(request.data.get("locker_id"))
        if locker_code not in FIVE_LOCKER_CODES:
            return Response({"message": "Only lockers 001 through 005 are supported"}, status=status.HTTP_400_BAD_REQUEST)
        if not _sensor_reading_schema_compatible():
            return Response(
                {
                    "message": (
                        "Sensor database schema is incomplete; "
                        "sensor reading was not saved."
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        locker = Locker.objects.filter(code=locker_code).first()
        if locker is None:
            return Response({"message": "Unknown locker ID"}, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        observed_at = data["timestamp"]
        with transaction.atomic():
            locker = Locker.objects.select_for_update().get(pk=locker.pk)
            previous_reading = locker.sensor_readings.order_by(
                "-received_at", "-pk"
            ).first()
            if previous_reading and previous_reading.source in (
                "PHYSICAL", "PICO_W", "WOKWI_SIMULATED", "SOFTWARE_SIMULATED"
            ):
                was_ultrasonic_healthy = (
                    previous_reading.ultrasonic_status == "HEALTHY"
                )
                was_magnetic_healthy = previous_reading.magnetic_status == "HEALTHY"
            elif locker.last_telemetry_at and not locker.last_telemetry_simulation:
                was_ultrasonic_healthy = locker.ultrasonic_healthy
                was_magnetic_healthy = locker.reed_switch_healthy
            else:
                was_ultrasonic_healthy = True
                was_magnetic_healthy = True
            _reading, created = LockerSensorReading.objects.get_or_create(
                locker=locker,
                observed_at=observed_at,
                defaults={
                    "door_status": data["door_status"],
                    "ultrasonic_status": data["ultrasonic_status"],
                    "overall_health": (
                        "HEALTHY"
                        if data["ultrasonic_status"] == "HEALTHY"
                        and data["magnetic_status"] == "HEALTHY"
                        else "FAULT"
                    ),
                    "distance_cm": data.get("distance_cm"),
                    "magnetic_status": data["magnetic_status"],
                    "magnetic_contact_status": data["magnetic_contact_status"],
                    "availability": data["availability"],
                    "source": data["source"],
                },
            )
            if created:
                transaction.on_commit(
                    lambda reading_id=_reading.pk: publish_sensor_reading(reading_id)
                )
            is_latest = (
                locker.last_telemetry_at is None
                or observed_at >= locker.last_telemetry_at
            )
            if not created and observed_at == locker.last_telemetry_at:
                is_latest = True
            if created and is_latest:
                locker.door_status = data["door_status"]
                locker.last_distance_cm = data.get("distance_cm")
                locker.last_magnetic_contact_status = data["magnetic_contact_status"]
                locker.ultrasonic_healthy = data["ultrasonic_status"] == "HEALTHY"
                locker.reed_switch_healthy = data["magnetic_status"] == "HEALTHY"
                locker.sensor_health = (
                    "HEALTHY"
                    if locker.ultrasonic_healthy and locker.reed_switch_healthy
                    else "FAULT"
                )
                if locker.status in ("AVAILABLE", "OCCUPIED"):
                    locker.status = data["availability"]
                locker.last_telemetry_at = observed_at
                locker.last_telemetry_simulation = data["source"] in (
                    "SIMULATED", "PICO_W", "WOKWI_SIMULATED", "SOFTWARE_SIMULATED"
                )
                locker.save(update_fields=(
                    "door_status", "last_distance_cm",
                    "last_magnetic_contact_status", "ultrasonic_healthy",
                    "reed_switch_healthy", "sensor_health", "status",
                    "last_telemetry_at", "last_telemetry_simulation",
                ))
                if data["source"] in (
                    "PHYSICAL",
                    "PICO_W",
                    "WOKWI_SIMULATED",
                    "SOFTWARE_SIMULATED",
                ):
                    simulation_note = (
                        " (Wokwi simulated)"
                        if data["source"] == "WOKWI_SIMULATED"
                        else " (software simulated)"
                        if data["source"] == "SOFTWARE_SIMULATED"
                        else ""
                    )
                    for sensor, was_healthy, is_healthy in (
                        (
                            "ultrasonic",
                            was_ultrasonic_healthy,
                            data["ultrasonic_status"] == "HEALTHY",
                        ),
                        (
                            "magnetic",
                            was_magnetic_healthy,
                            data["magnetic_status"] == "HEALTHY",
                        ),
                    ):
                        if was_healthy != is_healthy:
                            AuditEvent.objects.create(
                                action="SENSOR_STATUS_CHANGED",
                                actor="IOT",
                                details=(
                                    "Locker #{} ({}) {} sensor changed from {} to {}{}."
                                ).format(
                                    locker.pk,
                                    locker.code,
                                    sensor,
                                    "Available" if was_healthy else "Unavailable",
                                    "Available" if is_healthy else "Unavailable",
                                    simulation_note,
                                ),
                                locker_id=locker.pk,
                                created_at=_reading.received_at,
                            )

        response_data = {
            "locker": locker.code,
            "sensorHealth": locker.sensor_health,
            "doorStatus": locker.door_status,
            "lastTelemetryAt": locker.last_telemetry_at,
            "online": True,
            "simulation": locker.last_telemetry_simulation,
            "latest": is_latest,
        }
        if data.get("event_id") is not None:
            response_data["eventId"] = data["event_id"]
        return Response(
            response_data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ManualSensorReadingView(APIView):
    permission_classes = (IsAuthenticated,)

    @_sensor_database_errors_as_503("Manual sensor reading creation")
    def post(self, request):
        if request.user.role != UserAccount.Role.ADMIN:
            return Response({"message": "Admin access required"}, status=403)

        serializer = ManualSensorReadingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        locker_code = normalize_locker_id(data["lockerId"])
        if locker_code not in FIVE_LOCKER_CODES:
            return Response({"message": "Only lockers 001 through 005 are supported"}, status=400)
        if not _sensor_reading_schema_compatible():
            return Response(
                {
                    "message": (
                        "Sensor database schema is incomplete; "
                        "sensor reading was not saved."
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        locker = Locker.objects.filter(code=locker_code).first()
        if locker is None:
            return Response({"message": "Unknown locker ID"}, status=400)

        overall_health = (
            "HEALTHY"
            if data["ultrasonicStatus"] == "HEALTHY"
            and data["magneticStatus"] == "HEALTHY"
            else "FAULT"
        )
        availability = (
            "AVAILABLE"
            if (
                data["doorStatus"] == "CLOSED"
                and overall_health == "HEALTHY"
                and data["distanceCm"] >= PARCEL_DISTANCE_CM
            )
            else "OCCUPIED"
        )
        observed_at = timezone.now()
        reading = LockerSensorReading.objects.create(
            locker=locker,
            door_status=data["doorStatus"],
            ultrasonic_status=data["ultrasonicStatus"],
            overall_health=overall_health,
            distance_cm=data["distanceCm"],
            magnetic_status=data["magneticStatus"],
            magnetic_contact_status=data["doorStatus"],
            availability=availability,
            source="MANUAL",
            observed_at=observed_at,
            created_by=request.user,
        )
        transaction.on_commit(
            lambda reading_id=reading.pk: publish_sensor_reading(reading_id)
        )
        return Response(
            {
                "id": reading.pk,
                "locker_id": "LOCKER_" + locker.code,
                "door_status": reading.door_status,
                "ultrasonic_status": reading.ultrasonic_status,
                "magnetic_status": reading.magnetic_status,
                "overall_health": reading.overall_health,
                "distance_cm": reading.distance_cm,
                "availability": reading.availability,
                "source": reading.source,
                "timestamp": reading.observed_at,
                "created_by": reading.created_by_id,
            },
            status=201,
        )


class SensorReadingsView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        readings = LockerSensorReading.objects.select_related("locker")
        locker_id = request.query_params.get("locker_id")
        if locker_id:
            code = normalize_locker_id(locker_id)
            readings = readings.filter(locker__code=code)
        return Response([
            {
                "locker_id": "LOCKER_" + reading.locker.code,
                "door_status": reading.door_status,
                "ultrasonic_status": reading.ultrasonic_status,
                "distance_cm": reading.distance_cm,
                "magnetic_status": reading.magnetic_status,
                "magnetic_contact_status": reading.magnetic_contact_status,
                "availability": reading.availability,
                "overall_health": reading.overall_health,
                "source": reading.source,
                "created_by": reading.created_by_id,
                "timestamp": reading.observed_at or reading.received_at,
            }
            for reading in readings[:1000]
        ])


class SensorLockersView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        lockers = Locker.objects.filter(code__in=FIVE_LOCKER_CODES).order_by("code")
        return Response(LockerSerializer(lockers, many=True).data)


class SensorLockerDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, locker_id):
        code = normalize_locker_id(locker_id)
        if code not in FIVE_LOCKER_CODES:
            return Response({"message": "Only lockers 001 through 005 are supported"}, status=status.HTTP_404_NOT_FOUND)
        locker = Locker.objects.filter(code=code).first()
        if locker is None:
            return Response({"message": "Unknown locker ID"}, status=status.HTTP_404_NOT_FOUND)
        return Response(LockerSerializer(locker).data)


class SensorDashboardView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        lockers = Locker.objects.filter(code__in=FIVE_LOCKER_CODES)
        now = timezone.now()
        stale_seconds = int(request.query_params.get("stale_seconds", 60))
        stale_before = now - timedelta(seconds=stale_seconds)
        counts = lockers.aggregate(
            total=Count("pk"),
            healthy=Count("pk", filter=Q(sensor_health="HEALTHY")),
            unhealthy=Count("pk", filter=Q(sensor_health="FAULT")),
            open_doors=Count("pk", filter=Q(door_status="OPEN")),
            closed_doors=Count("pk", filter=Q(door_status="CLOSED")),
            available=Count("pk", filter=Q(status="AVAILABLE")),
            occupied=Count("pk", filter=Q(status="OCCUPIED")),
            stale=Count(
                "pk",
                filter=Q(last_telemetry_at__isnull=True)
                | Q(last_telemetry_at__lt=stale_before),
            ),
        )
        stale = counts["stale"]
        return Response({
            "total": counts["total"],
            "healthySensors": counts["healthy"],
            "unhealthySensors": counts["unhealthy"],
            "openDoors": counts["open_doors"],
            "closedDoors": counts["closed_doors"],
            "available": counts["available"],
            "occupied": counts["occupied"],
            "stale": stale,
            "disconnected": stale,
            "connection": "CONNECTED" if counts["total"] else "DISCONNECTED",
            "timestamp": now,
        })
