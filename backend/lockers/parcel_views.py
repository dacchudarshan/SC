import base64
import hashlib
import hmac
import ipaddress
import json
import math
import os
import secrets
import uuid
from datetime import timedelta
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .locker_views import _active_locker_ids, _eligible
from .models import (
    AuditEvent,
    FIVE_LOCKER_CODES,
    Locker,
    Parcel,
    ParcelOtp,
    ProximityVerification,
    StudentNotification,
    UserAccount,
)
from .passwords import hash_password, verify_password


ACTIVE_STATUSES = (
    Parcel.Status.ALLOCATED,
    Parcel.Status.READY,
    Parcel.Status.COLLECTION_PENDING_DOOR_CLOSURE,
)


def _admin_error(request):
    if not request.user.is_authenticated:
        return Response({"message": "Authentication required"}, status=401)
    if request.user.role != UserAccount.Role.ADMIN:
        return Response({"message": "Admin access required"}, status=403)
    return None


def _student_error(request):
    if not request.user.is_authenticated:
        return Response({"message": "Authentication required"}, status=401)
    if request.user.role != UserAccount.Role.STUDENT:
        return Response({"message": "Student access required"}, status=403)
    return None


def _tracking_code():
    return "PCL-" + uuid.uuid4().hex[:12].upper()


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


def _safe_audit_header(request, name, limit):
    value = request.META.get(name)
    if not isinstance(value, str):
        return None
    value = "".join(character for character in value if character.isprintable()).strip()
    return value[:limit] or None


def _audit_request_origin(request):
    value = _safe_audit_header(request, "HTTP_ORIGIN", 512)
    if value is None:
        return None
    try:
        origin = urlsplit(value)
        if (
            origin.scheme.lower() not in ("http", "https")
            or not origin.netloc
            or origin.username is not None
            or origin.password is not None
            or origin.path not in ("", "/")
            or origin.query
            or origin.fragment
        ):
            return None
        hostname = origin.hostname
        port = origin.port
    except ValueError:
        return None
    if hostname is None:
        return None
    if ":" in hostname:
        hostname = "[{}]".format(hostname)
    if port is not None:
        hostname = "{}:{}".format(hostname, port)
    return "{}://{}".format(origin.scheme.lower(), hostname.lower())


def _audit_request_metadata(request, request_timestamp):
    request_id = _safe_audit_header(request, "HTTP_X_REQUEST_ID", 36)
    try:
        request_id = str(uuid.UUID(request_id))
    except (AttributeError, TypeError, ValueError):
        request_id = str(uuid.uuid4())

    try:
        client_ip = str(ipaddress.ip_address(request.META.get("REMOTE_ADDR", "")))
    except (TypeError, ValueError):
        client_ip = None

    return {
        "admin_user_id": request.user.pk,
        "request_timestamp": request_timestamp.isoformat(),
        "request_id": request_id,
        "client_ip": client_ip,
        "user_agent": _safe_audit_header(request, "HTTP_USER_AGENT", 512),
        "origin": _audit_request_origin(request),
    }


def _audit(action, actor, details, at=None, parcel_id=None, locker_id=None, request=None):
    if request is not None:
        request_timestamp = at or timezone.now()
        details = "{}\nAudit metadata: {}".format(
            details,
            json.dumps(
                _audit_request_metadata(request, request_timestamp),
                sort_keys=True,
            ),
        )
    AuditEvent.objects.create(
        action=action,
        actor=actor,
        details=details,
        created_at=at or timezone.now(),
        parcel_id=parcel_id,
        locker_id=locker_id,
    )


def _otp_lifetime():
    return int(os.getenv("APP_OTP_LIFETIME_SECONDS", "300"))


def _otp_cooldown():
    return int(os.getenv("APP_OTP_COOLDOWN_SECONDS", "1800"))


def _otp_attempts():
    return int(os.getenv("APP_OTP_MAX_ATTEMPTS", "3"))


def _collection_window():
    return int(os.getenv("APP_COLLECTION_WINDOW_SECONDS", "1800"))


def _fernet():
    secret = (
        os.getenv("APP_OTP_ENCRYPTION_KEY")
        or os.getenv("APP_OTP_ENCRYPTION_SECRET")
        or settings.SECRET_KEY
    )
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    return Fernet(key)


def _encrypt_otp(code):
    return _fernet().encrypt(code.encode("ascii")).decode("ascii")


def _decrypt_otp(value):
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("ascii")
    except (InvalidToken, UnicodeDecodeError):
        return None


def _fingerprint(code):
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def _captcha_digest(code):
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def _collection_challenge_key(challenge_id):
    return "scdls:collection-captcha:" + challenge_id


def _proof_key(token):
    return "scdls:collection-proof:" + token


def _configured_simulator(locker):
    codes = {
        item.strip().upper()
        for item in os.getenv("APP_IOT_SIMULATED_LOCKER_CODES", "").split(",")
        if item.strip()
    }
    return locker.last_telemetry_simulation or locker.code.upper() in codes


def _physical_online(locker, now):
    timeout = int(os.getenv("APP_LOCKER_ONLINE_TIMEOUT_SECONDS", "15"))
    return (
        locker.last_telemetry_at is not None
        and locker.last_telemetry_at >= now - timedelta(seconds=timeout)
        and not locker.last_telemetry_simulation
        and not _configured_simulator(locker)
    )


def _locker_summary(locker, now):
    if locker is None:
        return None
    return {
        "id": locker.pk,
        "code": locker.code,
        "location": locker.location,
        "status": locker.status,
        "doorStatus": locker.door_status,
        "sensorHealth": locker.sensor_health,
        "online": _physical_online(locker, now),
        "telemetrySimulation": locker.last_telemetry_simulation,
        "deviceType": "SIMULATED" if _configured_simulator(locker) else "PHYSICAL",
        "lastTelemetryAt": locker.last_telemetry_at,
        "ultrasonicHealthy": locker.ultrasonic_healthy,
        "reedSwitchHealthy": locker.reed_switch_healthy,
    }


def _parcel_response(parcel, can_delete=False):
    now = timezone.now()
    if hasattr(parcel, "_otp_cache"):
        otp = parcel._otp_cache
    else:
        otp = ParcelOtp.objects.filter(parcel=parcel).first()

    otp_state = "NOT_ISSUED"
    otp_attempts_used = 0
    otp_locked = False
    otp_generated = otp_expires = otp_cooldown = None
    if otp:
        otp_attempts_used = otp.attempts_in_window
        otp_locked = (
            otp.attempts_in_window >= _otp_attempts()
            or otp.locked_until is not None and otp.locked_until > now
        )
        otp_generated = otp.generated_at
        otp_expires = otp.expires_at
        otp_cooldown = otp.cooldown_until
        if otp.used_at is not None:
            otp_state = "USED"
        elif otp.expires_at <= now:
            otp_state = "EXPIRED"
        else:
            otp_state = "ACTIVE"

    collection_active = parcel.status in (
        Parcel.Status.READY,
        Parcel.Status.COLLECTION_PENDING_DOOR_CLOSURE,
    )
    collection_expires = (
        parcel.collection_session_expires_at if collection_active else None
    )
    if collection_active and collection_expires is None and otp and otp.used_at is None:
        collection_expires = otp.expires_at + timedelta(seconds=_collection_window())

    return {
        "id": parcel.pk,
        "trackingCode": parcel.tracking_code,
        "parcelName": parcel.parcel_name or parcel.tracking_code,
        "recipientName": parcel.recipient_name,
        "studentEmail": parcel.student.email,
        "studentSrNumber": parcel.student.sr_number,
        "status": parcel.status,
        "allocationMode": parcel.allocation_mode,
        "locker": _locker_summary(parcel.locker, now),
        "createdAt": parcel.created_at,
        "allocatedAt": parcel.allocated_at,
        "readyAt": parcel.ready_at,
        "collectionOpenedAt": parcel.collection_opened_at,
        "doorClosedAt": parcel.door_closed_at,
        "collectedAt": parcel.collected_at,
        "otpGeneratedAt": otp_generated,
        "otpExpiresAt": otp_expires,
        "otpCooldownUntil": otp_cooldown,
        "otpState": otp_state,
        "collectionMode": parcel.collection_mode,
        "simulatedDoorOpen": parcel.simulated_door_open,
        "collectionExpiresAt": collection_expires,
        "otpAttemptsUsed": otp_attempts_used,
        "remainingOtpAttempts": max(0, _otp_attempts() - otp_attempts_used),
        "otpLocked": otp_locked,
        "canDelete": can_delete,
        "cancelledAt": parcel.cancelled_at,
        "cancellationReason": parcel.cancellation_reason,
        "collectionReadinessMessage": None,
    }


def _owned_parcel(parcel_id, student):
    return Parcel.objects.filter(pk=parcel_id, student=student).first()


def _collection_window_failure(parcel, now):
    if parcel.collection_session_expires_at is not None:
        if parcel.collection_session_expires_at <= now:
            return "The 30-minute collection session expired; this parcel is pending locker reallocation."
        return None
    otp = ParcelOtp.objects.filter(parcel=parcel).first()
    if otp is None or otp.used_at is not None or otp.expires_at > now:
        return None
    if otp.expires_at + timedelta(seconds=_collection_window()) <= now:
        return "The 30-minute collection hold expired; this parcel is pending locker reallocation."
    return None


def _find_student(identifier):
    identifier = identifier.strip()
    if identifier.upper().startswith("UP") and len(identifier) == 8:
        return UserAccount.objects.filter(sr_number__iexact=identifier, role=UserAccount.Role.STUDENT).first()
    return UserAccount.objects.filter(email__iexact=identifier, role=UserAccount.Role.STUDENT).first()


def _release_locker(locker, changed_parcel_id, actor, at):
    previous = locker.status
    other_active = Parcel.objects.filter(
        locker=locker,
        status__in=ACTIVE_STATUSES,
    ).exclude(pk=changed_parcel_id).exists()
    if other_active:
        return
    locker.status = Locker.Status.AVAILABLE
    locker.parcel_placed = False
    locker.save(update_fields=("status", "parcel_placed"))
    parcel = Parcel.objects.filter(pk=changed_parcel_id).first()
    detail = (
        "Parcel #{} ({}) \"{}\"".format(parcel.pk, parcel.tracking_code, parcel.parcel_name)
        if parcel
        else "Parcel #{}".format(changed_parcel_id)
    )
    _audit(
        "LOCKER_RELEASED",
        actor,
        "Locker #{} ({}) released for {} after parcel collection; status changed from {} to {}.".format(
            locker.pk, locker.code, detail, previous, locker.status
        ),
        at,
        parcel_id=changed_parcel_id,
        locker_id=locker.pk,
    )


class ParcelListCreateView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        denied = _admin_error(request)
        if denied:
            return denied
        parcels = (
            Parcel.objects.select_related("student", "locker")
            .prefetch_related(Prefetch("otp", to_attr="_otp_cache"))
            .order_by("-created_at", "-pk")
        )
        return Response([
            _parcel_response(parcel, parcel.status == Parcel.Status.PENDING and parcel.locker is None)
            for parcel in parcels
        ])

    def post(self, request):
        denied = _admin_error(request)
        if denied:
            return denied
        identifier = str(request.data.get("studentIdentifier", "")).strip()
        name = str(request.data.get("parcelName", "")).strip()
        request_id = str(request.data.get("requestId", "")).strip()
        if not identifier or not name or not request_id:
            return Response({"message": "Student, parcel name, and request ID are required"}, status=400)
        if len(name) > 120 or len(request_id) > 64:
            return Response({"message": "Parcel name or request ID is too long"}, status=400)
        student = _find_student(identifier)
        if student is None or not student.active:
            code = 404 if student is None else 409
            message = "Student account not found" if student is None else "Student account is inactive"
            return Response({"message": message}, status=code)

        prior = Parcel.objects.filter(registration_request_id=request_id).first()
        if prior:
            if prior.student_id == student.pk and prior.parcel_name == name:
                return Response(_parcel_response(prior))
            return Response(
                {"message": "Request ID was already used for a different parcel"},
                status=409,
            )

        tracking = _tracking_code()
        while Parcel.objects.filter(tracking_code=tracking).exists():
            tracking = _tracking_code()
        parcel = Parcel.objects.create(
            tracking_code=tracking,
            parcel_name=name,
            registration_request_id=request_id,
            recipient_name=student.name,
            student=student,
        )
        _notify_once(
            parcel,
            "parcel:{}:registered".format(parcel.pk),
            "PARCEL_REGISTERED",
            "Parcel registered successfully. Awaiting Admin locker allocation.",
        )
        _audit(
            "PARCEL_CREATED",
            request.user.email,
            "Parcel #{} ({}) registered for {}".format(
                parcel.pk, parcel.tracking_code, student.sr_number
            ),
            parcel_id=parcel.pk,
        )
        _audit(
            "LOCKER_ALLOCATION_PENDING",
            request.user.email,
            "Parcel #{} ({}) remains unallocated until an Admin selects it for locker allocation.".format(
                parcel.pk, parcel.tracking_code
            ),
            parcel_id=parcel.pk,
        )
        return Response(_parcel_response(parcel), status=201)


class StudentParcelListCreateView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        denied = _student_error(request)
        if denied:
            return denied
        parcels = Parcel.objects.select_related("student", "locker").filter(
            student=request.user
        ).prefetch_related(
            Prefetch("otp", to_attr="_otp_cache")
        ).order_by("-created_at", "-pk")
        return Response([_parcel_response(parcel) for parcel in parcels])

    def post(self, request):
        denied = _student_error(request)
        if denied:
            return denied
        name = str(request.data.get("parcelName", "")).strip()
        request_id = str(request.data.get("requestId", "")).strip()
        if not name or not request_id:
            return Response({"message": "Parcel name and request ID are required"}, status=400)
        prior = Parcel.objects.filter(registration_request_id=request_id).first()
        if prior:
            if prior.student_id == request.user.pk and prior.parcel_name == name:
                return Response(_parcel_response(prior))
            return Response(
                {"message": "Request ID was already used for a different parcel"},
                status=409,
            )
        parcel = Parcel.objects.create(
            tracking_code=_tracking_code(),
            parcel_name=name,
            registration_request_id=request_id,
            recipient_name=request.user.name,
            student=request.user,
        )
        _notify_once(
            parcel,
            "parcel:{}:registered".format(parcel.pk),
            "PARCEL_REGISTERED",
            "Parcel registered successfully. Awaiting Admin locker allocation.",
        )
        return Response(_parcel_response(parcel), status=201)


class ParcelAllocateView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, parcel_id):
        denied = _admin_error(request)
        if denied:
            return denied
        with transaction.atomic():
            parcel = Parcel.objects.select_for_update().select_related("student", "locker").filter(pk=parcel_id).first()
            if parcel is None:
                return Response(status=404)
            if parcel.status != Parcel.Status.PENDING or parcel.locker is not None:
                return Response({"message": "Parcel is already allocated or unavailable"}, status=409)
            if not parcel.student.active:
                return Response({"message": "The parcel recipient's student account is inactive."}, status=409)

            now = timezone.now()
            active_ids = _active_locker_ids()
            locker = None
            for candidate in Locker.objects.filter(code__in=FIVE_LOCKER_CODES).select_for_update().order_by("code"):
                if candidate.pk not in active_ids and _eligible(candidate, active_ids, now):
                    locker = candidate
                    break
            if locker is None:
                return Response({"message": "No eligible locker is available"}, status=409)
            previous = locker.status
            locker.status = Locker.Status.RESERVED
            locker.save(update_fields=("status",))
            parcel.locker = locker
            parcel.status = Parcel.Status.ALLOCATED
            parcel.allocation_mode = Parcel.AllocationMode.AUTOMATIC
            parcel.allocated_at = now
            parcel.save(update_fields=("locker", "status", "allocation_mode", "allocated_at"))
            _audit(
                "LOCKER_ALLOCATED",
                request.user.email,
                "Parcel #{} ({}) allocated to Locker #{} ({}) using AUTOMATIC mode; locker status changed from {} to {}.".format(
                    parcel.pk, parcel.tracking_code, locker.pk, locker.code, previous, locker.status
                ),
                now,
                parcel_id=parcel.pk,
                locker_id=locker.pk,
            )
            _notify_once(
                parcel,
                "parcel:{}:allocated".format(parcel.pk),
                "PARCEL_ALLOCATED",
                "Locker {} has been allocated for your parcel \"{}\".".format(locker.code, parcel.parcel_name),
            )
        return Response(_parcel_response(parcel))


class ParcelManualAllocateView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        denied = _admin_error(request)
        if denied:
            return denied
        parcel_id = request.data.get("parcelId")
        locker_id = request.data.get("lockerId")
        if parcel_id is None or locker_id is None:
            return Response({"message": "Parcel and locker IDs are required"}, status=400)
        mode = "DEMO" if request.path.endswith("/demo") else "MANUAL"
        with transaction.atomic():
            parcel = Parcel.objects.select_for_update().select_related("student").filter(pk=parcel_id).first()
            locker = Locker.objects.select_for_update().filter(
                pk=locker_id,
                code__in=FIVE_LOCKER_CODES,
            ).first()
            if parcel is None:
                return Response(status=404)
            if locker is None:
                return Response({"message": "Locker not found"}, status=404)
            if parcel.status != Parcel.Status.PENDING or parcel.locker is not None:
                return Response({"message": "Parcel is already allocated or unavailable"}, status=409)
            if not parcel.student.active:
                return Response({"message": "The parcel recipient's student account is inactive."}, status=409)
            if mode == "DEMO":
                if os.getenv("APP_IOT_DEMO_ALLOCATION_ENABLED", "false").lower() != "true":
                    return Response({"message": "Demo allocation is disabled."}, status=403)
                if locker.code.upper() not in {
                    item.strip().upper()
                    for item in os.getenv("APP_IOT_SIMULATED_LOCKER_CODES", "").split(",")
                    if item.strip()
                }:
                    return Response({"message": "Demo allocation is restricted to configured simulated lockers."}, status=403)
            now = timezone.now()
            active_ids = _active_locker_ids()
            if mode == "MANUAL" and not _eligible(locker, active_ids, now):
                return Response({"message": "Locker is not eligible for allocation"}, status=409)
            if mode == "DEMO" and (
                not locker.enabled
                or locker.status != Locker.Status.AVAILABLE
                or locker.pk in active_ids
            ):
                return Response({"message": "Simulated locker is not available."}, status=409)
            previous = locker.status
            locker.status = Locker.Status.RESERVED
            locker.save(update_fields=("status",))
            parcel.locker = locker
            parcel.status = Parcel.Status.ALLOCATED
            parcel.allocation_mode = mode
            parcel.allocated_at = now
            parcel.save(update_fields=("locker", "status", "allocation_mode", "allocated_at"))
            _audit(
                "LOCKER_ALLOCATED_DEMO" if mode == "DEMO" else "LOCKER_ALLOCATED",
                request.user.email,
                "Parcel #{} ({}) allocated to Locker #{} ({}) using {} mode; locker status changed from {} to {}.".format(
                    parcel.pk, parcel.tracking_code, locker.pk, locker.code, mode, previous, locker.status
                ),
                now,
                parcel_id=parcel.pk,
                locker_id=locker.pk,
            )
            if mode != "DEMO":
                _notify_once(
                    parcel,
                    "parcel:{}:allocated".format(parcel.pk),
                    "PARCEL_ALLOCATED",
                    "Locker {} has been allocated for your parcel \"{}\".".format(locker.code, parcel.parcel_name),
                )
        return Response(_parcel_response(parcel))


class AutomaticAllocationView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        denied = _admin_error(request)
        if denied:
            return denied
        return Response(
            {"message": "Select a parcel before automatic allocation. Use POST /api/parcels/{id}/allocate."},
            status=409,
        )


class ParcelDeleteView(APIView):
    permission_classes = (IsAuthenticated,)

    def delete(self, request, parcel_id):
        denied = _admin_error(request)
        if denied:
            return denied
        request_received_at = timezone.now()
        with transaction.atomic():
            parcel = Parcel.objects.select_for_update().filter(pk=parcel_id).first()
            if parcel is None:
                return Response(status=404)
            has_allocation_history = (
                parcel.allocated_at is not None
                or parcel.allocation_mode is not None
                or parcel.collected_at is not None
                or AuditEvent.objects.filter(
                    parcel_id=parcel.pk,
                    action__in=("LOCKER_ALLOCATED", "LOCKER_ALLOCATED_DEMO"),
                ).exists()
            )
            if (
                parcel.status != Parcel.Status.PENDING
                or parcel.locker_id is not None
                or has_allocation_history
            ):
                return Response(
                    {"message": "Only registered parcels that have never been allocated to a locker can be deleted."},
                    status=409,
                )
            parcel_id = parcel.pk
            tracking = parcel.tracking_code
            ProximityVerification.objects.filter(parcel=parcel).delete()
            ParcelOtp.objects.filter(parcel=parcel).delete()
            StudentNotification.objects.filter(parcel=parcel).delete()
            parcel.delete()
            _audit(
                "PARCEL_DELETED",
                request.user.email,
                "Parcel #{} ({}) deleted".format(parcel_id, tracking),
                at=request_received_at,
                parcel_id=parcel_id,
                request=request,
            )
        return Response({"message": "Parcel deleted successfully"})


class ParcelConfirmPlacementView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, parcel_id):
        denied = _admin_error(request)
        if denied:
            return denied
        with transaction.atomic():
            parcel = Parcel.objects.select_for_update().select_related("student", "locker").filter(pk=parcel_id).first()
            if parcel is None:
                return Response(status=404)
            if parcel.allocation_mode == Parcel.AllocationMode.DEMO:
                return Response(
                    {"message": "Demo/Test allocations cannot be placement-confirmed or used for parcel collection."},
                    status=409,
                )
            if parcel.status != Parcel.Status.ALLOCATED or parcel.locker is None:
                return Response({"message": "Only an allocated parcel can be placement-confirmed"}, status=409)
            locker = Locker.objects.select_for_update().filter(pk=parcel.locker_id).first()
            now = timezone.now()
            if not locker.enabled:
                return Response({"message": "Locker is disabled"}, status=409)
            if locker.status != Locker.Status.RESERVED:
                return Response({"message": "Assigned locker is not reserved for this parcel"}, status=409)
            if _configured_simulator(locker):
                if (
                    locker.simulated_ultrasonic_healthy is not True
                    or locker.simulated_magnetic_healthy is not True
                    or locker.simulated_door_status != "CLOSED"
                    or locker.simulated_distance_cm is None
                    or locker.simulated_distance_cm < 2
                    or locker.simulated_distance_cm > 400
                ):
                    return Response({"message": "Locker software sensors are not healthy."}, status=409)
            elif not _physical_online(locker, now) or locker.sensor_health != "HEALTHY":
                return Response(
                    {"message": "Locker is offline or sensors are not healthy"},
                    status=409,
                )
            if locker.parcel_placed:
                return Response({"message": "Locker has a parcel placed"}, status=409)
            previous = locker.status
            parcel.status = Parcel.Status.READY
            parcel.ready_at = now
            parcel.save(update_fields=("status", "ready_at"))
            locker.parcel_placed = True
            locker.status = Locker.Status.OCCUPIED
            locker.save(update_fields=("parcel_placed", "status"))
            _audit(
                "PARCEL_READY",
                request.user.email,
                "Parcel #{} ({}) placement confirmed in Locker #{} ({}); locker status changed from {} to {}.".format(
                    parcel.pk, parcel.tracking_code, locker.pk, locker.code, previous, locker.status
                ),
                now,
                parcel_id=parcel.pk,
                locker_id=locker.pk,
            )
            _notify_once(
                parcel,
                "parcel:{}:ready".format(parcel.pk),
                "PARCEL_READY",
                "Your parcel {} is ready at Locker {}{}. Verify your location to request a pickup code.".format(
                    parcel.parcel_name,
                    locker.code,
                    " (" + locker.location + ")" if locker.location else "",
                ),
            )
        return Response(_parcel_response(parcel))


class StudentCollectView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        denied = _student_error(request)
        if denied:
            return denied
        parcel = _owned_parcel(request.data.get("parcelId"), request.user)
        if parcel is None:
            return Response(status=404)
        if parcel.allocation_mode == Parcel.AllocationMode.DEMO:
            return Response(
                {"message": "Demo/Test allocations cannot be used for parcel collection."},
                status=409,
            )
        return Response(
            {"message": "Direct code collection is disabled. Use the location-verified locker workflow."},
            status=410,
        )


class LocationVerificationModeView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request, parcel_id):
        denied = _student_error(request)
        if denied:
            return denied
        parcel = _owned_parcel(parcel_id, request.user)
        if parcel is None:
            return Response(status=404)
        if parcel.allocation_mode == Parcel.AllocationMode.DEMO:
            return Response(
                {"message": "Demo/Test allocations cannot be placement-confirmed or used for parcel collection."},
                status=409,
            )
        failure = _collection_window_failure(parcel, timezone.now())
        if failure:
            return Response({"message": failure}, status=410)
        if parcel.status != Parcel.Status.READY or parcel.locker is None:
            return Response({"message": "Parcel is not ready for pickup"}, status=409)
        mode = os.getenv("APP_LOCATION_VERIFICATION_MODE", "disabled").strip().lower()
        if mode == "simulation":
            return Response({
                "mode": "SIMULATION",
                "configured": True,
                "message": "Testing simulation only; this does not verify physical presence.",
            })
        if mode in ("geofence", "real"):
            configured = (
                parcel.locker.latitude is not None
                and parcel.locker.longitude is not None
                and parcel.locker.geofence_radius_meters is not None
            )
            return Response({
                "mode": "GEOFENCE",
                "configured": configured,
                "message": "Browser geolocation is checked against the configured locker area."
                if configured
                else "Real locker coordinates are not configured; pickup codes remain locked.",
            })
        return Response({
            "mode": "DISABLED",
            "configured": False,
            "message": "Locker proximity verification is not configured; pickup codes remain locked.",
        })


class CollectionCaptchaView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, parcel_id):
        denied = _student_error(request)
        if denied:
            return denied
        parcel = _owned_parcel(parcel_id, request.user)
        if parcel is None:
            return Response(status=404)
        failure = _collection_parcel_failure(parcel)
        if failure:
            return failure
        code = "{:06d}".format(secrets.randbelow(1_000_000))
        challenge_id = str(uuid.uuid4())
        cache.set(
            _collection_challenge_key(challenge_id),
            {
                "digest": _captcha_digest(code),
                "studentId": request.user.pk,
                "parcelId": parcel.pk,
                "attempts": 0,
            },
            timeout=30,
        )
        return Response({
            "challengeId": challenge_id,
            "challengeCode": code,
            "expiresInSeconds": 30,
        })


class CollectionCaptchaVerifyView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, parcel_id):
        denied = _student_error(request)
        if denied:
            return denied
        parcel = _owned_parcel(parcel_id, request.user)
        if parcel is None:
            return Response(status=404)
        failure = _collection_parcel_failure(parcel)
        if failure:
            return failure
        challenge_id = str(request.data.get("challengeId", ""))
        code = str(request.data.get("code", ""))
        challenge = cache.get(_collection_challenge_key(challenge_id))
        if (
            challenge is None
            or challenge["studentId"] != request.user.pk
            or challenge["parcelId"] != parcel.pk
            or challenge["attempts"] >= 5
        ):
            cache.delete(_collection_challenge_key(challenge_id))
            return Response({"message": "CAPTCHA expired or invalid"}, status=410)
        if not hmac.compare_digest(challenge["digest"], _captcha_digest(code)):
            challenge["attempts"] += 1
            cache.set(_collection_challenge_key(challenge_id), challenge, timeout=30)
            return Response({"message": "CAPTCHA expired or invalid"}, status=410)
        cache.delete(_collection_challenge_key(challenge_id))

        proof_token = uuid.uuid4().hex
        cache.set(
            _proof_key(proof_token),
            {
                "studentId": request.user.pk,
                "parcelId": parcel.pk,
                "purpose": "COLLECTION_CAPTCHA",
            },
            timeout=120,
        )
        if parcel.collection_session_expires_at is None:
            otp = ParcelOtp.objects.filter(parcel=parcel).first()
            parcel.collection_session_expires_at = (
                otp.expires_at + timedelta(seconds=_collection_window())
                if otp and otp.used_at is None
                else timezone.now() + timedelta(seconds=_collection_window())
            )
            parcel.save(update_fields=("collection_session_expires_at",))
        return Response({
            "verificationToken": proof_token,
            "expiresAt": timezone.now() + timedelta(seconds=120),
            "collectionExpiresAt": parcel.collection_session_expires_at,
        })


def _collection_parcel_failure(parcel):
    if parcel.allocation_mode == Parcel.AllocationMode.DEMO:
        return Response(
            {"message": "Demo/Test allocations cannot be placement-confirmed or used for parcel collection."},
            status=409,
        )
    if parcel.status != Parcel.Status.READY or parcel.locker is None:
        return Response({"message": "Parcel is not ready for pickup"}, status=409)
    failure = _collection_window_failure(parcel, timezone.now())
    if failure:
        return Response({"message": failure}, status=410)
    return None


def _distance_meters(lat1, lon1, lat2, lon2):
    earth_radius = 6371000
    lat_delta = math.radians(lat2 - lat1)
    lon_delta = math.radians(lon2 - lon1)
    a = (
        math.sin(lat_delta / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(lon_delta / 2) ** 2
    )
    return earth_radius * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _consume_location_proof(raw_token, parcel, student, locker):
    if not raw_token:
        return False
    digest = base64.urlsafe_b64encode(
        hashlib.sha256(raw_token.encode("utf-8")).digest()
    ).decode("ascii").rstrip("=")
    proof = ProximityVerification.objects.select_for_update().filter(
        token_hash=digest
    ).first()
    now = timezone.now()
    if (
        proof is None
        or proof.consumed_at is not None
        or proof.expires_at <= now
        or proof.parcel_id != parcel.pk
        or proof.student_id != student.pk
        or proof.locker_id != locker.pk
    ):
        return False
    proof.consumed_at = now
    proof.save(update_fields=("consumed_at",))
    return True


class LocationVerifyView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, parcel_id):
        denied = _student_error(request)
        if denied:
            return denied
        parcel = _owned_parcel(parcel_id, request.user)
        if parcel is None:
            return Response(status=404)
        failure = _collection_parcel_failure(parcel)
        if failure:
            return failure
        locker = parcel.locker
        mode = os.getenv("APP_LOCATION_VERIFICATION_MODE", "disabled").strip().lower()
        if mode == "simulation":
            if request.data.get("simulationAcknowledged") is not True:
                return Response(
                    {"message": "Acknowledge the clearly labeled testing simulation to continue."},
                    status=403,
                )
            verified_mode = "SIMULATION"
        elif mode in ("geofence", "real"):
            latitude = request.data.get("latitude")
            longitude = request.data.get("longitude")
            if (
                locker.latitude is None
                or locker.longitude is None
                or locker.geofence_radius_meters is None
            ):
                return Response(
                    {"message": "This locker has no verified location configured; pickup codes remain locked."},
                    status=503,
                )
            try:
                latitude = float(latitude)
                longitude = float(longitude)
            except (TypeError, ValueError):
                return Response({"message": "Valid device coordinates are required."}, status=400)
            if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
                return Response({"message": "Valid device coordinates are required."}, status=400)
            if _distance_meters(
                locker.latitude, locker.longitude, latitude, longitude
            ) > locker.geofence_radius_meters:
                return Response(
                    {"message": "You are not within this locker's configured pickup area."},
                    status=403,
                )
            verified_mode = "GEOFENCE"
        else:
            return Response(
                {"message": "Locker proximity verification is not configured; pickup codes remain locked."},
                status=503,
            )

        raw_token = secrets.token_urlsafe(32)
        digest = base64.urlsafe_b64encode(
            hashlib.sha256(raw_token.encode("utf-8")).digest()
        ).decode("ascii").rstrip("=")
        now = timezone.now()
        lifetime = int(os.getenv("APP_LOCATION_VERIFICATION_LIFETIME_SECONDS", "120"))
        verification = ProximityVerification.objects.create(
            token_hash=digest,
            parcel=parcel,
            student=request.user,
            locker=locker,
            mode=verified_mode,
            verified_at=now,
            expires_at=now + timedelta(seconds=lifetime),
        )
        return Response({
            "verificationToken": raw_token,
            "mode": verified_mode,
            "expiresAt": verification.expires_at,
        })


class ParcelOtpView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, parcel_id):
        denied = _student_error(request)
        if denied:
            return denied
        with transaction.atomic():
            parcel = Parcel.objects.select_for_update().select_related("student", "locker").filter(pk=parcel_id).first()
            if parcel is None or parcel.student_id != request.user.pk:
                return Response(status=404)
            failure = _collection_parcel_failure(parcel)
            if failure:
                return failure

            verification_token = str(request.data.get("verificationToken", ""))
            if not _consume_location_proof(verification_token, parcel, request.user, parcel.locker):
                return Response(
                    {"message": "Location verification is missing, expired, or not valid for this parcel"},
                    status=403,
                )

            captcha_token = str(request.data.get("captchaVerificationToken", ""))
            captcha = cache.get(_proof_key(captcha_token))
            if (
                captcha is None
                or captcha.get("purpose") != "COLLECTION_CAPTCHA"
                or captcha.get("studentId") != request.user.pk
                or captcha.get("parcelId") != parcel.pk
            ):
                return Response(
                    {"message": "CAPTCHA verification is missing, expired, or not valid for this parcel"},
                    status=403,
                )
            cache.delete(_proof_key(captcha_token))

            otp = ParcelOtp.objects.select_for_update().filter(parcel=parcel).first()
            now = timezone.now()
            if otp and otp.used_at is not None:
                return Response({"message": "This pickup code has already been used.", "state": "USED"}, status=409)
            if otp and otp.attempts_in_window >= _otp_attempts():
                return Response({"message": "This parcel was cancelled after three incorrect pickup-code attempts.", "state": "CANCELLED"}, status=409)
            if otp and otp.expires_at > now:
                code = _decrypt_otp(otp.encrypted_code)
                if code is None:
                    return Response({"message": "Pickup code is unavailable"}, status=409)
                return Response({
                    "code": code,
                    "generatedAt": otp.generated_at,
                    "expiresAt": otp.expires_at,
                    "cooldownUntil": otp.cooldown_until,
                    "mode": os.getenv("APP_LOCATION_VERIFICATION_MODE", "disabled").upper(),
                })
            code = "{:06d}".format(secrets.randbelow(1_000_000))
            while ParcelOtp.objects.filter(fingerprint=_fingerprint(code)).exists():
                code = "{:06d}".format(secrets.randbelow(1_000_000))
            generated = now
            expires = now + timedelta(seconds=_otp_lifetime())
            cooldown = now + timedelta(seconds=_otp_cooldown())
            values = {
                "student": request.user,
                "locker": parcel.locker,
                "code_hash": hash_password(code),
                "encrypted_code": _encrypt_otp(code),
                "initialization_vector": "",
                "fingerprint": _fingerprint(code),
                "generated_at": generated,
                "expires_at": expires,
                "cooldown_until": cooldown,
                "used_at": None,
                "attempt_window_started_at": None,
                "locked_until": None,
                "attempts_in_window": 0,
                "expiry_notification_sent": False,
            }
            if otp:
                for key, value in values.items():
                    setattr(otp, key, value)
                otp.save()
            else:
                otp = ParcelOtp.objects.create(parcel=parcel, **values)
        return Response({
            "code": code,
            "generatedAt": otp.generated_at,
            "expiresAt": otp.expires_at,
            "cooldownUntil": otp.cooldown_until,
            "mode": os.getenv("APP_LOCATION_VERIFICATION_MODE", "disabled").upper(),
        })


class ParcelOpenView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, parcel_id):
        denied = _student_error(request)
        if denied:
            return denied
        with transaction.atomic():
            parcel = Parcel.objects.select_for_update().select_related("locker", "student").filter(pk=parcel_id).first()
            if parcel is None or parcel.student_id != request.user.pk:
                return Response(status=404)
            failure = _collection_parcel_failure(parcel)
            if failure:
                return failure
            locker = parcel.locker
            verification_token = str(request.data.get("verificationToken", ""))
            if not _consume_location_proof(verification_token, parcel, request.user, locker):
                return Response(
                    {"message": "Location verification is missing, expired, or not valid for this parcel"},
                    status=403,
                )
            otp = ParcelOtp.objects.select_for_update().filter(parcel=parcel).first()
            if otp is None:
                return Response({"message": "No active pickup code is available"}, status=409)
            now = timezone.now()
            if otp.used_at is not None:
                return Response({"message": "Pickup code has already been used"}, status=409)
            if otp.expires_at <= now:
                _notify_once(parcel, "parcel:{}:otp-expired:{}".format(parcel.pk, otp.generated_at.isoformat()), "OTP_EXPIRED", "The pickup code for {} has expired.".format(parcel.parcel_name))
                return Response({"message": "Pickup code has expired"}, status=410)
            code = str(request.data.get("code", ""))
            if not verify_password(code, otp.code_hash):
                otp.attempts_in_window += 1
                if otp.attempts_in_window >= _otp_attempts():
                    otp.locked_until = now + timedelta(seconds=900)
                    otp.save(update_fields=("attempts_in_window", "locked_until"))
                    parcel.status = Parcel.Status.CANCELLED
                    parcel.cancelled_at = now
                    parcel.cancellation_reason = "Three invalid pickup-code attempts"
                    parcel.save(update_fields=("status", "cancelled_at", "cancellation_reason"))
                    locker.status = Locker.Status.AVAILABLE
                    locker.parcel_placed = False
                    locker.save(update_fields=("status", "parcel_placed"))
                    _notify_once(parcel, "parcel:{}:cancelled:otp-attempt-limit".format(parcel.pk), "PARCEL_CANCELLED", "Parcel {} was cancelled after three incorrect collection-code attempts.".format(parcel.tracking_code))
                    _audit(
                        "PARCEL_CANCELLED_OTP_ATTEMPT_LIMIT",
                        request.user.email,
                        "Parcel #{} ({}) cancelled after three invalid pickup-code attempts.".format(
                            parcel.pk,
                            parcel.tracking_code,
                        ),
                        now,
                        parcel_id=parcel.pk,
                        locker_id=locker.pk,
                    )
                    return Response(
                        {"message": "Parcel cancelled after three invalid pickup-code attempts.", "status": "CANCELLED"},
                        status=429,
                    )
                otp.save(update_fields=("attempts_in_window",))
                return Response({"message": "Invalid pickup code"}, status=400)

            otp.used_at = now
            otp.save(update_fields=("used_at",))
            door_mode = os.getenv("APP_DOOR_CONTROL_MODE", "disabled").strip().lower()
            if door_mode == "simulation":
                parcel.status = Parcel.Status.COLLECTED
                parcel.collection_mode = "SIMULATION"
                parcel.simulated_door_open = False
                parcel.collected_at = now
                parcel.save(update_fields=("status", "collection_mode", "simulated_door_open", "collected_at"))
                _release_locker(locker, parcel.pk, request.user.email, now)
                message = "Simulation only: pickup code verified and {} was recorded as collected.".format(parcel.parcel_name)
                _audit("PARCEL_COLLECTED_SIMULATED", request.user.email, "Parcel #{} ({}) {}".format(parcel.pk, parcel.tracking_code, message), now, parcel.pk, locker.pk)
                _notify_once(parcel, "parcel:{}:collected".format(parcel.pk), "PARCEL_COLLECTED", message)
                return Response({"status": "COLLECTED", "simulation": True, "message": message})

            return Response(
                {"message": "No door actuator is configured; the pickup code has not been used."},
                status=503,
            )


class ParcelConfirmCollectionView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, parcel_id):
        denied = _student_error(request)
        if denied:
            return denied
        with transaction.atomic():
            parcel = Parcel.objects.select_for_update().select_related("locker", "student").filter(pk=parcel_id).first()
            if parcel is None or parcel.student_id != request.user.pk:
                return Response(status=404)
            if parcel.status != Parcel.Status.COLLECTION_PENDING_DOOR_CLOSURE or parcel.locker is None:
                return Response({"message": "No verified pickup is pending"}, status=409)
            failure = _collection_window_failure(parcel, timezone.now())
            if failure:
                return Response({"message": failure}, status=410)
            locker = parcel.locker
            if (
                not locker.enabled
                or parcel.collection_mode == "SIMULATION"
                and (
                    not locker.simulated_ultrasonic_healthy
                    or not locker.simulated_magnetic_healthy
                    or locker.simulated_door_status != "CLOSED"
                )
            ):
                return Response({"message": "Locker sensors must be healthy and the door closed."}, status=409)
            now = timezone.now()
            parcel.status = Parcel.Status.COLLECTED
            parcel.collected_at = now
            parcel.save(update_fields=("status", "collected_at"))
            _release_locker(locker, parcel.pk, request.user.email, now)
            message = "{} was collected successfully from Locker {}.".format(parcel.parcel_name, locker.code)
            _audit("PARCEL_COLLECTED", request.user.email, "Parcel #{} ({}) {}".format(parcel.pk, parcel.tracking_code, message), now, parcel.pk, locker.pk)
            _notify_once(parcel, "parcel:{}:collected".format(parcel.pk), "PARCEL_COLLECTED", message)
        return Response(_parcel_response(parcel))


class AdminParcelReleaseView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, parcel_id):
        denied = _admin_error(request)
        if denied:
            return denied
        with transaction.atomic():
            parcel = (
                Parcel.objects.select_for_update()
                .select_related("student", "locker")
                .filter(pk=parcel_id)
                .first()
            )
            if parcel is None:
                return Response(status=404)
            if parcel.status == Parcel.Status.COLLECTED:
                response = _parcel_response(parcel)
                response["message"] = "Parcel was already collected; no locker state was changed."
                return Response(response)
            if (
                parcel.status != Parcel.Status.READY
                or parcel.locker_id is None
                or parcel.allocation_mode == Parcel.AllocationMode.DEMO
            ):
                return Response(
                    {"message": "Only a placed, non-demo parcel can be confirmed as collected."},
                    status=409,
                )

            locker = Locker.objects.select_for_update().filter(pk=parcel.locker_id).first()
            if (
                locker is None
                or locker.status != Locker.Status.OCCUPIED
                or not locker.parcel_placed
            ):
                return Response(
                    {"message": "The parcel's locker is not in a releasable occupied state."},
                    status=409,
                )
            if Parcel.objects.select_for_update().filter(
                locker_id=locker.pk,
                status__in=ACTIVE_STATUSES,
            ).exclude(pk=parcel.pk).exists():
                return Response(
                    {"message": "Another active parcel is assigned to this locker."},
                    status=409,
                )

            now = timezone.now()
            parcel.status = Parcel.Status.COLLECTED
            parcel.collection_mode = "ADMIN"
            parcel.collected_at = now
            parcel.locker = locker
            parcel.save(update_fields=("status", "collection_mode", "collected_at"))
            _release_locker(locker, parcel.pk, request.user.email, now)
            message = "Admin confirmed collection of {} and released Locker {}.".format(
                parcel.parcel_name or parcel.tracking_code,
                locker.code,
            )
            _audit(
                "PARCEL_COLLECTED_ADMIN",
                request.user.email,
                message,
                now,
                parcel_id=parcel.pk,
                locker_id=locker.pk,
            )
            _notify_once(
                parcel,
                "parcel:{}:collected".format(parcel.pk),
                "PARCEL_COLLECTED",
                message,
            )

        response = _parcel_response(parcel)
        response["message"] = message
        return Response(response)


class ParcelSimulateCloseView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, parcel_id):
        denied = _student_error(request)
        if denied:
            return denied
        if os.getenv("APP_DOOR_CONTROL_MODE", "disabled").strip().lower() != "simulation":
            return Response({"message": "Simulated door closure is not enabled"}, status=403)
        with transaction.atomic():
            parcel = Parcel.objects.select_for_update().select_related("locker").filter(pk=parcel_id).first()
            if parcel is None or parcel.student_id != request.user.pk:
                return Response(status=404)
            if parcel.status != Parcel.Status.COLLECTION_PENDING_DOOR_CLOSURE or parcel.locker is None:
                return Response({"message": "There is no simulated open locker to close"}, status=409)
            failure = _collection_window_failure(parcel, timezone.now())
            if failure:
                return Response({"message": failure}, status=410)
            now = timezone.now()
            parcel.door_closed_at = now
            parcel.simulated_door_open = False
            parcel.save(update_fields=("door_closed_at", "simulated_door_open"))
            locker = parcel.locker
            locker.simulated_door_status = "CLOSED"
            locker.save(update_fields=("simulated_door_status",))
            _notify_once(
                parcel,
                "parcel:{}:simulation-door-closed".format(parcel.pk),
                "DOOR_CLOSED",
                "Simulation only: Locker {} is virtually closed. Confirm collection to finish the test.".format(
                    locker.code
                ),
            )
        return Response({
            "status": "DOOR_CLOSED",
            "simulation": True,
            "message": "Simulation only: Locker {} is virtually closed. Confirm collection to finish the test.".format(
                locker.code
            ),
        })


class StudentNotificationsView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        denied = _student_error(request)
        if denied:
            return denied
        items = StudentNotification.objects.filter(student=request.user).order_by("-created_at", "-pk")
        return Response([
            {
                "id": item.pk,
                "category": item.category,
                "message": item.message,
                "createdAt": item.created_at,
                "readAt": item.read_at,
            }
            for item in items
        ])

    def delete(self, request):
        denied = _student_error(request)
        if denied:
            return denied
        deleted, _ = StudentNotification.objects.filter(student=request.user).delete()
        return Response({"deleted": deleted})


class StudentNotificationReadView(APIView):
    permission_classes = (IsAuthenticated,)

    def patch(self, request, notification_id):
        denied = _student_error(request)
        if denied:
            return denied
        item = StudentNotification.objects.filter(
            pk=notification_id,
            student=request.user,
        ).first()
        if item is None:
            return Response({"message": "Notification not found"}, status=404)
        if item.read_at is None:
            item.read_at = timezone.now()
            item.save(update_fields=("read_at",))
        return Response({
            "id": item.pk,
            "category": item.category,
            "message": item.message,
            "createdAt": item.created_at,
            "readAt": item.read_at,
        })


class AdminHistoryCountView(APIView):
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        denied = _admin_error(request)
        if denied:
            return denied
        return Response({"count": AuditEvent.objects.count()})


class AdminHistoryDeleteView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request, audit_id):
        denied = _admin_error(request)
        if denied:
            return denied
        security_code = str(request.data.get("securityCode", ""))
        if not verify_password(security_code, request.user.security_code_hash or ""):
            return Response({"message": "Invalid Admin security code"}, status=401)
        deleted, _ = AuditEvent.objects.filter(pk=audit_id).delete()
        if not deleted:
            return Response({"message": "Audit record not found"}, status=404)
        return Response({"message": "Audit record deleted"})


class AdminHistoryClearView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        denied = _admin_error(request)
        if denied:
            return denied
        security_code = str(request.data.get("securityCode", ""))
        if not verify_password(security_code, request.user.security_code_hash or ""):
            return Response({"message": "Invalid Admin security code"}, status=401)
        deleted, _ = AuditEvent.objects.all().delete()
        return Response({
            "deleted": deleted,
            "message": "All {} Recent Activity records were permanently deleted.".format(deleted),
        })


class AdminHistorySelectedDeleteView(APIView):
    permission_classes = (IsAuthenticated,)

    def post(self, request):
        denied = _admin_error(request)
        if denied:
            return denied
        security_code = str(request.data.get("securityCode", ""))
        if not verify_password(security_code, request.user.security_code_hash or ""):
            return Response({"message": "Invalid Admin security code"}, status=401)
        ids = request.data.get("ids")
        if not isinstance(ids, list):
            return Response({"message": "Invalid audit record IDs"}, status=400)
        deleted, _ = AuditEvent.objects.filter(pk__in=ids).delete()
        return Response({"deleted": deleted})
