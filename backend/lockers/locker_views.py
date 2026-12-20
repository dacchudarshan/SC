import hmac
import os
import re
from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    AuditEvent,
    FIVE_LOCKER_CODES,
    LOCKER_LOCATIONS,
    Locker,
    Parcel,
    StudentNotification,
    UserAccount,
)
from .serializers import (
    DoorRequestSerializer,
    LockerLocationRequestSerializer,
    LockerMaintenanceRequestSerializer,
    LockerSimulationRequestSerializer,
    PhysicalTelemetrySerializer,
)

ACTIVE_PARCEL_STATUSES = (
    Parcel.Status.ALLOCATED,
    Parcel.Status.READY,
    Parcel.Status.COLLECTION_PENDING_DOOR_CLOSURE,
)
PARCEL_REFERENCE = re.compile(r"(?i)\bParcel\s+#(\d+)\b")
LOCKER_REFERENCE = re.compile(r"(?i)\bLocker\s+#(\d+)(?:\s*\(([^)]+)\))?")
LOCKER_NUMBER = re.compile(r"(?i)\bLocker\s+((?=[A-Za-z0-9-]*\d)[A-Za-z0-9-]+)\b")
STUDENT_REFERENCE = re.compile(r"(?i)\b(?:for|student)\s+(UP\d{6})\b")
SENSOR_STATUS_CHANGE = re.compile(
    r"^Locker #(\d+) \(([^)]+)\) (ultrasonic|magnetic) sensor changed from "
    r"(Available|Unavailable) to (Available|Unavailable)(?: \((?:software simulation|Wokwi simulated)\))?\.$",
    re.IGNORECASE,
)
DOOR_STATUS_CHANGE = re.compile(
    r"^Locker #(\d+) \(([^)]+)\) (?:simulated )?door status changed from "
    r"(OPEN|CLOSED) to (OPEN|CLOSED)\.?$",
    re.IGNORECASE,
)


def _admin_error(request):
    if not request.user.is_authenticated:
        return Response({"message": "Authentication required"}, status=401)
    if request.user.role != UserAccount.Role.ADMIN:
        return Response({"message": "Admin access required"}, status=403)
    return None


def _active_locker_ids():
    return set(
        Parcel.objects.filter(
            status__in=ACTIVE_PARCEL_STATUSES, locker__isnull=False
        ).values_list("locker_id", flat=True)
    )


def _online_timeout():
    try:
        return max(1, int(os.getenv("APP_LOCKER_ONLINE_TIMEOUT_SECONDS", "15")))
    except ValueError:
        return 15


def _has_recent_telemetry(locker, now):
    return bool(
        locker.last_telemetry_at
        and locker.last_telemetry_at >= now - timedelta(seconds=_online_timeout())
    )


def _configured_simulator(locker):
    codes = {
        item.strip().upper()
        for item in os.getenv("APP_IOT_SIMULATED_LOCKER_CODES", "").split(",")
        if item.strip()
    }
    return locker.last_telemetry_simulation or locker.code.upper() in codes


def _simulation_enabled():
    return os.getenv("APP_DOOR_CONTROL_MODE", "disabled").strip().lower() == "simulation"


def _fresh_simulation(locker, now):
    checked_at = locker.simulated_last_checked_at or locker.last_telemetry_at
    return (
        _simulation_enabled()
        and _configured_simulator(locker)
        and checked_at is not None
        and checked_at >= now - timedelta(seconds=_online_timeout())
    )


def _physical_online(locker, now):
    return (
        _has_recent_telemetry(locker, now)
        and not locker.last_telemetry_simulation
        and not _configured_simulator(locker)
    )


def _eligible(locker, active_ids, now):
    if (
        not locker.enabled
        or locker.status != Locker.Status.AVAILABLE
        or locker.parcel_placed
        or locker.pk in active_ids
    ):
        return False
    if _fresh_simulation(locker, now):
        return (
            locker.simulated_ultrasonic_healthy is True
            and locker.simulated_magnetic_healthy is True
            and locker.simulated_door_status == "CLOSED"
        )
    return (
        _physical_online(locker, now)
        and locker.sensor_health == "HEALTHY"
        and locker.ultrasonic_healthy
        and locker.reed_switch_healthy
        and locker.door_status == "CLOSED"
    )


def _locker_response(locker, now, active_ids):
    simulated = _configured_simulator(locker)
    return {
        "id": locker.pk,
        "code": locker.code,
        "status": locker.status,
        "doorStatus": locker.door_status,
        "sensorHealth": locker.sensor_health,
        "parcelPlaced": locker.parcel_placed,
        "lastDistanceCm": locker.last_distance_cm,
        "location": LOCKER_LOCATIONS.get(locker.code, locker.location),
        "ultrasonicHealthy": locker.ultrasonic_healthy,
        "reedSwitchHealthy": locker.reed_switch_healthy,
        "enabled": locker.enabled,
        "sensorFaultReason": locker.sensor_fault_reason,
        "sensorFaultDetectedAt": locker.sensor_fault_detected_at,
        "sensorFaultResolvedAt": locker.sensor_fault_resolved_at,
        "lastTelemetryAt": locker.last_telemetry_at,
        "online": _physical_online(locker, now),
        "telemetrySimulation": locker.last_telemetry_simulation,
        "allocationLocked": locker.pk in active_ids,
        "allocationAvailable": _eligible(locker, active_ids, now),
        "simulatedDoorStatus": locker.simulated_door_status or "CLOSED",
        "simulatedDistanceCm": locker.simulated_distance_cm,
        "simulatedUltrasonicHealthy": locker.simulated_ultrasonic_healthy is True,
        "simulatedMagneticHealthy": locker.simulated_magnetic_healthy is True,
        "simulatedLastCheckedAt": locker.simulated_last_checked_at,
        "lastConnectionCheckAt": locker.last_connection_check_at,
        "latitude": locker.latitude,
        "longitude": locker.longitude,
        "geofenceRadiusMeters": locker.geofence_radius_meters,
        "deviceType": "SIMULATED" if simulated else "PHYSICAL",
        "demoAllocationEnabled": (
            os.getenv("APP_IOT_DEMO_ALLOCATION_ENABLED", "false").lower() == "true"
            and simulated
        ),
    }


def _audit(action, actor, details, at=None, parcel_id=None, locker_id=None):
    return AuditEvent.objects.create(
        action=action,
        actor=actor,
        details=details,
        created_at=at or timezone.now(),
        parcel_id=parcel_id,
        locker_id=locker_id,
    )


def _sensor_reason(ultrasonic_ok, reed_ok, distance):
    reasons = []
    if not ultrasonic_ok:
        reasons.append("Ultrasonic sensor unhealthy")
    if reed_ok is None:
        reasons.append("Reed switch health is not independently verified")
    elif not reed_ok:
        reasons.append("Reed switch unhealthy")
    if distance is None or distance < 2.0 or distance > 400.0:
        reasons.append("Ultrasonic recovery distance out of range")
    return "; ".join(reasons)


def _recovered_status(locker):
    if locker.parcel_placed:
        return Locker.Status.OCCUPIED
    assigned = Parcel.objects.filter(locker=locker, status__in=ACTIVE_PARCEL_STATUSES)
    if assigned.filter(
        status__in=(Parcel.Status.READY, Parcel.Status.COLLECTION_PENDING_DOOR_CLOSURE)
    ).exists():
        return Locker.Status.OCCUPIED
    if assigned.filter(status=Parcel.Status.ALLOCATED).exists():
        return Locker.Status.RESERVED
    return Locker.Status.AVAILABLE


def _notify_once(parcel, event_key, category, message):
    StudentNotification.objects.get_or_create(
        event_key=event_key,
        defaults={
            "student": parcel.student,
            "parcel": parcel,
            "category": category,
            "message": message,
        },
    )


def _update_collection_door_state(locker, reported_status, event_at):
    parcels = Parcel.objects.filter(
        locker=locker, status=Parcel.Status.COLLECTION_PENDING_DOOR_CLOSURE
    ).exclude(collection_mode="SIMULATION")
    for parcel in parcels:
        parcel_name = parcel.parcel_name or parcel.tracking_code
        if reported_status == "OPEN" and parcel.collection_opened_at is None:
            parcel.collection_opened_at = event_at
            parcel.collection_mode = "HARDWARE"
            parcel.save(update_fields=("collection_opened_at", "collection_mode"))
            _notify_once(
                parcel,
                "parcel:{}:hardware-door-open".format(parcel.pk),
                "LOCKER_OPENED",
                "Locker {} opened for {}. Close the door to complete collection.".format(
                    locker.code, parcel_name
                ),
            )
        elif (
            reported_status == "CLOSED"
            and parcel.collection_opened_at is not None
            and parcel.door_closed_at is None
        ):
            parcel.door_closed_at = event_at
            parcel.save(update_fields=("door_closed_at",))
            _notify_once(
                parcel,
                "parcel:{}:hardware-door-closed".format(parcel.pk),
                "DOOR_CLOSED",
                "Locker {} is sensor-confirmed closed. Confirm collection to finish.".format(
                    locker.code
                ),
            )


class LockerListView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        denied = _admin_error(request)
        if denied:
            return denied
        now = timezone.now()
        active_parcels = Parcel.objects.filter(
            locker_id=OuterRef("pk"),
            status__in=ACTIVE_PARCEL_STATUSES,
        )
        lockers = list(
            Locker.objects.filter(code__in=FIVE_LOCKER_CODES)
            .annotate(_allocation_locked=Exists(active_parcels))
            .order_by("code")
        )
        active_ids = {locker.pk for locker in lockers if locker._allocation_locked}
        return Response([_locker_response(item, now, active_ids) for item in lockers])


class LockerCountView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        denied = _admin_error(request)
        if denied:
            return denied
        all_lockers = list(Locker.objects.filter(code__in=FIVE_LOCKER_CODES))
        now = timezone.now()
        active_ids = _active_locker_ids()
        return Response(
            {
                "total": len(all_lockers),
                "available": sum(_eligible(item, active_ids, now) for item in all_lockers),
                "occupied": sum(item.status == Locker.Status.OCCUPIED for item in all_lockers),
                "allocated": len(active_ids),
                "doorOpen": sum(item.simulated_door_status == "OPEN" for item in all_lockers),
                "faulty": sum(item.sensor_health == "FAULT" for item in all_lockers),
                "disabled": sum(not item.enabled for item in all_lockers),
                "offline": sum(not _physical_online(item, now) for item in all_lockers),
            }
        )


class LockerConnectionTestView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, locker_id):
        denied = _admin_error(request)
        if denied:
            return denied
        with transaction.atomic():
            locker = Locker.objects.select_for_update().filter(pk=locker_id).first()
            if locker is None:
                return Response(status=status.HTTP_404_NOT_FOUND)
            checked_at = timezone.now()
            locker.last_connection_check_at = checked_at
            locker.save(update_fields=("last_connection_check_at",))
            recent = _has_recent_telemetry(locker, checked_at)
            simulated = _configured_simulator(locker)
            online = recent and not simulated
            if online:
                message = "Recent authenticated physical telemetry confirms device connectivity."
            elif recent and simulated:
                message = (
                    "Simulated telemetry was received; physical hardware remains offline. "
                    "Locker sensor readings are software-simulated."
                )
            elif locker.last_telemetry_at is None:
                message = (
                    "No physical hardware telemetry has been received; physical hardware is offline. "
                    "Locker sensor readings are software-simulated."
                )
            else:
                message = (
                    "Physical hardware telemetry is stale; the device is offline. "
                    "Locker sensor readings are software-simulated."
                )
            _audit(
                "LOCKER_CONNECTION_CHECKED",
                request.user.email,
                "Locker #{} ({}) connection result: {}. {}".format(
                    locker.pk, locker.code, "ONLINE" if online else "OFFLINE", message
                ),
                checked_at,
            )
        return Response(
            {
                "lockerId": locker.pk,
                "lockerCode": locker.code,
                "status": "ONLINE" if online else "OFFLINE",
                "online": online,
                "simulated": simulated,
                "lastTelemetryAt": locker.last_telemetry_at,
                "checkedAt": checked_at,
                "message": message,
                "deviceType": "SIMULATED" if simulated else "PHYSICAL",
                "demoAllocationEnabled": (
                    os.getenv("APP_IOT_DEMO_ALLOCATION_ENABLED", "false").lower() == "true"
                    and simulated
                ),
            }
        )


class LockerSimulationCheckView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, locker_id=None):
        denied = _admin_error(request)
        if denied:
            return denied
        now = timezone.now()
        active_ids = _active_locker_ids()
        if locker_id is not None:
            with transaction.atomic():
                locker = Locker.objects.select_for_update().filter(pk=locker_id).first()
                if locker is None:
                    return Response(status=status.HTTP_404_NOT_FOUND)
                if locker.pk in active_ids:
                    return Response(
                        {"message": "Locker is allocated and locked until parcel collection."},
                        status=status.HTTP_409_CONFLICT,
                    )
                locker.simulated_last_checked_at = now
                locker.last_telemetry_at = now
                locker.last_telemetry_simulation = True
                locker.save(
                    update_fields=(
                        "simulated_last_checked_at",
                        "last_telemetry_at",
                        "last_telemetry_simulation",
                    )
                )
                _audit(
                    "LOCKER_SIMULATION_CHECKED",
                    request.user.email,
                    "Locker #{} ({}) software simulation checked; physical hardware status unchanged.".format(
                        locker.pk, locker.code
                    ),
                    now,
                )
            return Response(_locker_response(locker, now, active_ids))

        with transaction.atomic():
            lockers = list(Locker.objects.filter(code__in=FIVE_LOCKER_CODES).select_for_update().order_by("code"))
            active_ids = _active_locker_ids()
            changed = []
            for locker in lockers:
                if locker.pk not in active_ids:
                    locker.simulated_last_checked_at = now
                    locker.last_telemetry_at = now
                    locker.last_telemetry_simulation = True
                    changed.append(locker)
            if changed:
                Locker.objects.bulk_update(
                    changed,
                    (
                        "simulated_last_checked_at",
                        "last_telemetry_at",
                        "last_telemetry_simulation",
                    ),
                )
                _audit(
                    "LOCKER_SIMULATION_BATCH_CHECKED",
                    request.user.email,
                    "Software simulation status checked for all {} lockers; allocated lockers were left unchanged and physical hardware status was not changed.".format(
                        len(lockers)
                    ),
                    now,
                )
        return Response([_locker_response(item, now, active_ids) for item in lockers])


class LockerSimulationUpdateView(APIView):
    permission_classes = (IsAuthenticated,)

    def put(self, request, locker_id):
        denied = _admin_error(request)
        if denied:
            return denied
        serializer = LockerSimulationRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"message": "Invalid simulation state"}, status=400)
        data = serializer.validated_data
        now = timezone.now()
        with transaction.atomic():
            locker = Locker.objects.select_for_update().filter(pk=locker_id).first()
            if locker is None:
                return Response(status=status.HTTP_404_NOT_FOUND)
            active_ids = _active_locker_ids()
            if locker.pk in active_ids:
                return Response(
                    {"message": "Locker is allocated and locked until parcel collection."},
                    status=status.HTTP_409_CONFLICT,
                )
            before_available = _eligible(locker, active_ids, now)
            old_values = (
                locker.simulated_ultrasonic_healthy,
                locker.simulated_magnetic_healthy,
                locker.simulated_door_status,
                locker.simulated_distance_cm,
            )
            locker.simulated_distance_cm = data["simulatedDistanceCm"]
            locker.simulated_ultrasonic_healthy = data["simulatedUltrasonicHealthy"]
            locker.simulated_magnetic_healthy = data["simulatedMagneticHealthy"]
            locker.simulated_door_status = data["simulatedDoorStatus"]
            locker.last_telemetry_at = now
            locker.last_telemetry_simulation = True
            locker.simulated_last_checked_at = now
            if old_values[0] != locker.simulated_ultrasonic_healthy:
                locker.simulated_ultrasonic_fault_detected_at = (
                    None if locker.simulated_ultrasonic_healthy else now
                )
            if old_values[1] != locker.simulated_magnetic_healthy:
                locker.simulated_magnetic_fault_detected_at = (
                    None if locker.simulated_magnetic_healthy else now
                )
            locker.save()
            details = "Locker #{} ({})".format(locker.pk, locker.code)
            changed = False
            for label, old, new in (
                ("ultrasonic", old_values[0], locker.simulated_ultrasonic_healthy),
                ("magnetic", old_values[1], locker.simulated_magnetic_healthy),
            ):
                if old != new:
                    _audit(
                        "SENSOR_STATUS_CHANGED",
                        request.user.email,
                        "{} {} sensor changed from {} to {} (software simulation).".format(
                            details,
                            label,
                            "Available" if old else "Unavailable",
                            "Available" if new else "Unavailable",
                        ),
                        now,
                    )
                    changed = True
            if old_values[2] != locker.simulated_door_status:
                _audit(
                    "DOOR_STATUS_CHANGED",
                    request.user.email,
                    "{} simulated door status changed from {} to {}.".format(
                        details, old_values[2], locker.simulated_door_status
                    ),
                    now,
                )
                changed = True
            after_available = _eligible(locker, active_ids, now)
            if before_available != after_available:
                _audit(
                    "LOCKER_AVAILABILITY_CHANGED",
                    request.user.email,
                    "{} allocation eligibility changed from {} to {} after a software simulation update.".format(
                        details,
                        "Available" if before_available else "Unavailable",
                        "Available" if after_available else "Unavailable",
                    ),
                    now,
                )
                changed = True
            if not changed:
                _audit(
                    "LOCKER_SIMULATION_UPDATED",
                    request.user.email,
                    "{} software simulation reading changed from {} cm to {} cm; physical telemetry was unchanged.".format(
                        details, old_values[3], locker.simulated_distance_cm
                    ),
                    now,
                )
        return Response(_locker_response(locker, now, active_ids))


class LockerLocationView(APIView):
    permission_classes = (IsAuthenticated,)

    def put(self, request, locker_id):
        denied = _admin_error(request)
        if denied:
            return denied
        serializer = LockerLocationRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"message": "Invalid locker location"}, status=400)
        data = serializer.validated_data
        with transaction.atomic():
            locker = Locker.objects.select_for_update().filter(pk=locker_id).first()
            if locker is None:
                return Response(status=status.HTTP_404_NOT_FOUND)
            locker.latitude = data["latitude"]
            locker.longitude = data["longitude"]
            locker.geofence_radius_meters = data["radiusMeters"]
            locker.save(
                update_fields=("latitude", "longitude", "geofence_radius_meters")
            )
            _audit(
                "LOCKER_LOCATION_CONFIGURED",
                request.user.email,
                "Locker #{} ({}) location verification configuration updated".format(
                    locker.pk, locker.code
                ),
            )
        return Response(_locker_response(locker, timezone.now(), _active_locker_ids()))


class LockerDoorView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, locker_id):
        denied = _admin_error(request)
        if denied:
            return denied
        serializer = DoorRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"message": "Action must be OPEN or CLOSE"}, status=400)
        action = serializer.validated_data["action"].upper()
        if action not in ("OPEN", "CLOSE"):
            return Response({"message": "Action must be OPEN or CLOSE"}, status=400)
        locker = Locker.objects.filter(pk=locker_id).first()
        if locker is None:
            return Response(status=404)
        if locker.pk in _active_locker_ids():
            return Response(
                {"message": "Locker is allocated and locked until parcel collection."},
                status=409,
            )
        if locker.sensor_health != "HEALTHY":
            return Response({"message": "Locker sensors are not healthy"}, status=409)
        if not _physical_online(locker, timezone.now()):
            return Response(
                {"message": "Locker is offline; no door command was sent"}, status=409
            )
        if not _simulation_enabled():
            return Response(
                {
                    "message": "No physical door actuator is configured; the sensor-reported door state was not changed."
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        _audit(
            "DOOR_COMMAND_SIMULATED",
            request.user.email,
            "Locker #{} ({}) {} command; sensor-reported state unchanged".format(
                locker.pk, locker.code, action
            ),
        )
        return Response(
            {
                "status": "COMMAND_ACCEPTED",
                "simulation": True,
                "message": (
                    "Simulation only: no physical locker door was actuated; "
                    "sensor-reported state is unchanged."
                ),
            },
            status=status.HTTP_202_ACCEPTED,
        )


class LockerHealthCheckView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, locker_id):
        denied = _admin_error(request)
        if denied:
            return denied
        now = timezone.now()
        with transaction.atomic():
            locker = Locker.objects.select_for_update().filter(pk=locker_id).first()
            if locker is None:
                return Response(status=404)
            active_ids = _active_locker_ids()
            if locker.pk in active_ids:
                return Response(
                    {"message": "Locker is allocated and locked until parcel collection."},
                    status=409,
                )
            if not _has_recent_telemetry(locker, now):
                return Response(
                    {
                        "message": "No recent hardware or simulated sensor readings are available"
                    },
                    status=409,
                )
            was_faulty = locker.sensor_health == "FAULT"
            unknown = locker.sensor_health == "UNKNOWN"
            recovered = (
                not unknown
                and locker.ultrasonic_healthy
                and locker.reed_switch_healthy
                and locker.last_distance_cm is not None
                and 2.0 <= locker.last_distance_cm <= 400.0
            )
            locker.sensor_health = (
                "HEALTHY" if recovered else "FAULT"
            )
            if unknown:
                locker.sensor_health = "UNKNOWN"
                locker.sensor_fault_reason = (
                    "Reed switch health is not independently verified"
                )
                locker.status = Locker.Status.MAINTENANCE
            elif recovered:
                if was_faulty and locker.status == Locker.Status.MAINTENANCE:
                    locker.status = (
                        Locker.Status.DISABLED
                        if not locker.enabled
                        else _recovered_status(locker)
                    )
                if was_faulty:
                    locker.sensor_fault_resolved_at = now
            else:
                if not was_faulty:
                    locker.sensor_fault_detected_at = now
                    locker.sensor_fault_resolved_at = None
                locker.sensor_fault_reason = _sensor_reason(
                    locker.ultrasonic_healthy,
                    locker.reed_switch_healthy,
                    locker.last_distance_cm,
                )
                locker.status = Locker.Status.MAINTENANCE
            locker.save()
            if not recovered and not unknown and not was_faulty:
                _audit(
                    "SENSOR_FAULT",
                    request.user.email,
                    "Locker #{} ({}): {}".format(
                        locker.pk, locker.code, locker.sensor_fault_reason
                    ),
                    now,
                )
            if recovered and was_faulty:
                _audit(
                    "SENSOR_RECOVERED",
                    request.user.email,
                    "Locker #{} ({})".format(locker.pk, locker.code),
                    now,
                )
        return Response(_locker_response(locker, now, _active_locker_ids()))


class LockerMaintenanceView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, locker_id):
        denied = _admin_error(request)
        if denied:
            return denied
        serializer = LockerMaintenanceRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {"message": "Action must be MAINTENANCE or RESTORE"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        action = serializer.validated_data["action"]
        now = timezone.now()
        with transaction.atomic():
            locker = Locker.objects.select_for_update().filter(pk=locker_id).first()
            if locker is None:
                return Response(status=status.HTTP_404_NOT_FOUND)
            if locker.pk in _active_locker_ids():
                return Response(
                    {"message": "Locker is allocated and locked until parcel collection."},
                    status=status.HTTP_409_CONFLICT,
                )
            previous = locker.status
            if action == "MAINTENANCE":
                if locker.status == Locker.Status.MAINTENANCE:
                    return Response(_locker_response(locker, now, set()))
                locker.status = Locker.Status.MAINTENANCE
                audit_action = "LOCKER_MAINTENANCE"
            else:
                if locker.status != Locker.Status.MAINTENANCE:
                    return Response(
                        {"message": "Locker is not in maintenance."},
                        status=status.HTTP_409_CONFLICT,
                    )
                if locker.sensor_health == "FAULT":
                    return Response(
                        {"message": "Resolve the sensor fault before restoring this locker."},
                        status=status.HTTP_409_CONFLICT,
                    )
                locker.status = (
                    Locker.Status.DISABLED
                    if not locker.enabled
                    else Locker.Status.AVAILABLE
                )
                audit_action = "LOCKER_MAINTENANCE_RESTORED"
            locker.save(update_fields=("status",))
            _audit(
                audit_action,
                request.user.email,
                "Locker #{} ({}) status changed from {} to {}.".format(
                    locker.pk, locker.code, previous, locker.status
                ),
                now,
                locker_id=locker.pk,
            )
        return Response(_locker_response(locker, now, _active_locker_ids()))


def _authenticate_iot(token, locker_code):
    secret = os.getenv("APP_IOT_SHARED_SECRET", "").strip()
    simulation_mode = os.getenv("APP_IOT_SIMULATION_MODE", "false").lower() == "true"
    allow_unauthenticated = (
        os.getenv("APP_IOT_ALLOW_UNAUTHENTICATED_SIMULATION", "false").lower() == "true"
    )
    simulated_codes = {
        item.strip().upper()
        for item in os.getenv("APP_IOT_SIMULATED_LOCKER_CODES", "").split(",")
        if item.strip()
    }
    simulated_device = locker_code.upper() in simulated_codes
    if not token and simulation_mode and allow_unauthenticated:
        if simulated_device:
            return True
        return Response(
            {"message": "Unauthenticated simulation is not enabled for this locker."},
            status=403,
        )
    if secret and len(secret.encode("utf-8")) < 32:
        return Response(
            {"message": "APP_IOT_SHARED_SECRET must be at least 32 bytes."},
            status=503,
        )
    if not secret:
        return Response(
            {"message": "Locker telemetry authentication is not configured."},
            status=503,
        )
    if not token:
        return Response({"message": "Missing locker device token."}, status=401)
    if not hmac.compare_digest(secret, token):
        return Response({"message": "Invalid locker device token."}, status=401)
    return simulation_mode and simulated_device


class LockerTelemetryView(APIView):
    permission_classes = ()
    authentication_classes = ()

    def post(self, request, code):
        normalized_code = str(code).strip().zfill(3)
        if normalized_code not in FIVE_LOCKER_CODES:
            return Response({"message": "Only lockers 001 through 005 are supported"}, status=404)
        locker = Locker.objects.filter(code__iexact=normalized_code).first()
        if locker is None:
            return Response({"message": "Locker not found"}, status=404)
        serializer = PhysicalTelemetrySerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"message": "Invalid sensor reading"}, status=400)
        simulation = _authenticate_iot(
            request.headers.get("X-IoT-Token"), locker.code
        )
        if isinstance(simulation, Response):
            return simulation
        data = serializer.validated_data
        now = timezone.now()
        with transaction.atomic():
            locker = Locker.objects.select_for_update().get(pk=locker.pk)
            previous_door = locker.door_status
            was_ultrasonic_healthy = locker.ultrasonic_healthy
            was_reed_healthy = locker.reed_switch_healthy
            previous_health = locker.sensor_health
            was_faulty = previous_health == "FAULT"
            was_unverified = (
                previous_health == "UNKNOWN"
                and locker.sensor_fault_reason
                == "Reed switch health is not independently verified"
            )
            door = "CLOSED" if data["reedClosed"] else "OPEN"
            reed_health = data.get("reedOk")
            healthy = data["ultrasonicOk"] and reed_health is True
            unknown = data["ultrasonicOk"] and reed_health is None
            locker.last_distance_cm = data["distanceCm"]
            locker.door_status = door
            locker.ultrasonic_healthy = data["ultrasonicOk"]
            locker.reed_switch_healthy = reed_health is True
            locker.sensor_health = (
                "HEALTHY"
                if healthy
                else "UNKNOWN"
                if unknown
                else "FAULT"
            )
            locker.last_telemetry_at = now
            locker.last_telemetry_simulation = simulation
            if data["ultrasonicOk"]:
                locker.ultrasonic_fault_detected_at = None
            elif was_ultrasonic_healthy or locker.ultrasonic_fault_detected_at is None:
                locker.ultrasonic_fault_detected_at = now
            if reed_health is True:
                locker.magnetic_fault_detected_at = None
            elif reed_health is False and (
                was_reed_healthy or locker.magnetic_fault_detected_at is None
            ):
                locker.magnetic_fault_detected_at = now
            active = locker.pk in _active_locker_ids()
            if not healthy:
                locker.sensor_fault_reason = _sensor_reason(
                    data["ultrasonicOk"], reed_health, data["distanceCm"]
                )
                if not was_faulty and not unknown:
                    locker.sensor_fault_detected_at = now
                    locker.sensor_fault_resolved_at = None
                    _audit(
                        "SENSOR_FAULT",
                        "IOT",
                        "Locker #{} ({}): {}".format(
                            locker.pk, locker.code, locker.sensor_fault_reason
                        ),
                        now,
                        locker_id=locker.pk,
                    )
                if not active and not unknown:
                    locker.status = Locker.Status.MAINTENANCE
            else:
                locker.sensor_fault_reason = None
                if was_faulty:
                    locker.sensor_fault_resolved_at = now
                    _audit(
                        "SENSOR_RECOVERED",
                        "IOT",
                        "Locker #{} ({})".format(locker.pk, locker.code),
                        now,
                        locker_id=locker.pk,
                    )
                if (
                    (was_faulty or was_unverified)
                    and locker.status == Locker.Status.MAINTENANCE
                ):
                    locker.status = (
                        Locker.Status.DISABLED
                        if not locker.enabled
                        else _recovered_status(locker)
                    )
            if previous_door != door:
                _audit(
                    "DOOR_" + door,
                    "IOT",
                    "Locker #{} ({}) door status changed from {} to {}".format(
                        locker.pk, locker.code, previous_door, door
                    ),
                    now,
                    locker_id=locker.pk,
                )
                _update_collection_door_state(locker, door, now)
            if was_ultrasonic_healthy != data["ultrasonicOk"]:
                simulation_note = " (software simulation)" if simulation else ""
                _audit(
                    "SENSOR_STATUS_CHANGED",
                    "IOT",
                    "Locker #{} ({}) ultrasonic sensor changed from {} to {}{}.".format(
                        locker.pk,
                        locker.code,
                        "Available" if was_ultrasonic_healthy else "Unavailable",
                        "Available" if data["ultrasonicOk"] else "Unavailable",
                        simulation_note,
                    ),
                    now,
                    locker_id=locker.pk,
                )
            if was_reed_healthy != (reed_health is True):
                simulation_note = " (software simulation)" if simulation else ""
                _audit(
                    "SENSOR_STATUS_CHANGED",
                    "IOT",
                    "Locker #{} ({}) magnetic sensor changed from {} to {}{}.".format(
                        locker.pk,
                        locker.code,
                        "Available" if was_reed_healthy else "Unavailable",
                        "Available" if reed_health is True else "Unavailable",
                        simulation_note,
                    ),
                    now,
                    locker_id=locker.pk,
                )
            locker.save()
        return Response(
            {
                "locker": locker.code,
                "sensorHealth": locker.sensor_health,
                "doorStatus": locker.door_status,
                "lastTelemetryAt": now,
                "online": True,
                "simulation": simulation,
            }
        )


class LockerAlertsView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        denied = _admin_error(request)
        if denied:
            return denied
        events = list(AuditEvent.objects.order_by("created_at", "pk"))
        lockers = {locker.pk: locker for locker in Locker.objects.filter(code__in=FIVE_LOCKER_CODES)}
        latest_status_events = {}
        for event in events:
            if event.action != "SENSOR_STATUS_CHANGED" or not event.details:
                continue
            match = SENSOR_STATUS_CHANGE.fullmatch(event.details)
            if match and match[4].lower() != match[5].lower():
                sensor = (
                    "Ultrasonic Sensor"
                    if match[3].lower() == "ultrasonic"
                    else "Magnetic Sensor"
                )
                latest_status_events["{}:{}".format(match[1], sensor)] = event.pk

        alerts = []
        active_indexes = {}
        for event in events:
            details = event.details or ""
            if event.action == "PARCEL_CANCELLED":
                locker = lockers.get(event.locker_id)
                alerts.append(
                    {
                        "id": event.pk,
                        "lockerId": event.locker_id,
                        "lockerCode": locker.code if locker else None,
                        "lockerLocation": locker.location if locker else None,
                        "sensorType": "Parcel Cancellation",
                        "status": "SOLVED",
                        "detectedAt": event.created_at,
                        "simulated": False,
                        "source": "PARCEL_CANCELLATION",
                        "active": False,
                        "resolvedAt": event.created_at,
                        "message": details,
                        "parcelId": event.parcel_id,
                    }
                )
                continue

            if event.action == "SENSOR_STATUS_CHANGED":
                match = SENSOR_STATUS_CHANGE.fullmatch(details)
                if not match or match[4].lower() == match[5].lower():
                    continue
                locker_id = int(match[1])
                locker = lockers.get(locker_id)
                sensor = (
                    "Ultrasonic Sensor"
                    if match[3].lower() == "ultrasonic"
                    else "Magnetic Sensor"
                )
                key = "{}:{}".format(locker_id, sensor)
                healthy = match[5].lower() == "available"
                software_simulated = "software simulation" in details.lower()
                wokwi_simulated = "wokwi simulated" in details.lower()
                simulated = software_simulated or wokwi_simulated
                source = (
                    "WOKWI_SIMULATED"
                    if wokwi_simulated
                    else "SOFTWARE_SIMULATION"
                    if software_simulated
                    else "PHYSICAL_TELEMETRY"
                    if event.actor and event.actor.upper() == "IOT"
                    else "ADMIN_SIMULATION"
                )
                if healthy:
                    if software_simulated and event.actor and event.actor.upper() == "IOT":
                        continue
                    if latest_status_events.get(key) == event.pk and locker:
                        field_value = (
                            locker.simulated_ultrasonic_healthy
                            if software_simulated and sensor == "Ultrasonic Sensor"
                            else locker.simulated_magnetic_healthy
                            if software_simulated
                            else locker.ultrasonic_healthy
                            if sensor == "Ultrasonic Sensor"
                            else locker.reed_switch_healthy
                        )
                        if field_value is not True:
                            continue
                    _resolve_alert(alerts, active_indexes, key, "HEALTHY", event.created_at)
                    continue
                if key in active_indexes:
                    continue
                alerts.append(
                    {
                        "id": event.pk,
                        "lockerId": locker_id,
                        "lockerCode": match[2],
                        "lockerLocation": locker.location if locker else None,
                        "sensorType": sensor,
                        "status": "UNHEALTHY",
                        "detectedAt": event.created_at,
                        "simulated": simulated,
                        "source": source,
                        "active": True,
                        "resolvedAt": None,
                    }
                )
                active_indexes[key] = len(alerts) - 1
                continue

            if event.action not in ("DOOR_STATUS_CHANGED", "DOOR_OPEN", "DOOR_CLOSED"):
                continue
            match = DOOR_STATUS_CHANGE.fullmatch(details)
            if not match or match[3].lower() == match[4].lower():
                continue
            locker_id = int(match[1])
            locker = lockers.get(locker_id)
            key = "{}:Door".format(locker_id)
            is_open = match[4].upper() == "OPEN"
            simulated = "simulated door status" in details.lower()
            source = (
                "SOFTWARE_SIMULATION"
                if simulated
                else "PHYSICAL_TELEMETRY"
                if event.actor and event.actor.upper() == "IOT"
                else "ADMIN_SIMULATION"
            )
            if not is_open:
                _resolve_alert(alerts, active_indexes, key, "CLOSED", event.created_at)
                continue
            if key in active_indexes:
                continue
            alerts.append(
                {
                    "id": event.pk,
                    "lockerId": locker_id,
                    "lockerCode": match[2],
                    "lockerLocation": locker.location if locker else None,
                    "sensorType": "Door",
                    "status": "OPEN",
                    "detectedAt": event.created_at,
                    "simulated": simulated,
                    "source": source,
                    "active": True,
                    "resolvedAt": None,
                }
            )
            active_indexes[key] = len(alerts) - 1
        alerts.sort(key=lambda item: (item["detectedAt"], item["id"]), reverse=True)
        return Response(alerts)


def _resolve_alert(alerts, active_indexes, key, new_status, resolved_at):
    index = active_indexes.pop(key, None)
    if index is None:
        return
    alert = alerts[index]
    alert["status"] = new_status
    alert["active"] = False
    alert["resolvedAt"] = resolved_at


class LockerHistoryView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        denied = _admin_error(request)
        if denied:
            return denied
        events = list(AuditEvent.objects.order_by("-created_at", "-pk"))
        parcel_ids = {event.parcel_id for event in events if event.parcel_id}
        locker_ids = {event.locker_id for event in events if event.locker_id}
        student_ids = set()
        for event in events:
            details = event.details or ""
            for match in PARCEL_REFERENCE.finditer(details):
                parcel_ids.add(int(match.group(1)))
            for match in LOCKER_REFERENCE.finditer(details):
                locker_ids.add(int(match.group(1)))
            student_match = STUDENT_REFERENCE.search(details)
            if student_match:
                student_ids.add(student_match.group(1).upper())
        parcels = {item.pk: item for item in Parcel.objects.filter(pk__in=parcel_ids)}
        lockers = {item.pk: item for item in Locker.objects.filter(pk__in=locker_ids)}
        students = {
            item.sr_number: item
            for item in UserAccount.objects.filter(sr_number__in=student_ids)
        }
        response = []
        for event in events:
            details = event.details or ""
            parcel_reference = PARCEL_REFERENCE.search(details)
            parcel_id = event.parcel_id or (
                int(parcel_reference.group(1)) if parcel_reference else None
            )
            parcel = parcels.get(parcel_id)
            locker_reference = LOCKER_REFERENCE.search(details)
            locker_id = event.locker_id or (
                int(locker_reference.group(1)) if locker_reference else None
            )
            locker_number = locker_reference.group(2) if locker_reference else None
            locker = lockers.get(locker_id)
            if not locker_number and locker:
                locker_number = locker.code
            if not locker_number:
                number_match = LOCKER_NUMBER.search(details)
                locker_number = number_match.group(1) if number_match else None
            student_match = STUDENT_REFERENCE.search(details)
            student_id = student_match.group(1).upper() if student_match else None
            student = parcel.student if parcel else students.get(student_id)
            response.append(
                {
                    "id": event.pk,
                    "action": event.action,
                    "actor": event.actor,
                    "details": event.details,
                    "createdAt": event.created_at,
                    "studentName": student.name if student else None,
                    "studentId": student.sr_number if student else student_id,
                    "parcelId": parcel.pk if parcel else parcel_id,
                    "parcelName": parcel.parcel_name if parcel else None,
                    "lockerNumber": locker_number,
                }
            )
        return Response(response)
