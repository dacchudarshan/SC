import uuid

from django.db import models
from django.utils import timezone

FIVE_LOCKER_CODES = tuple(f"{index:03d}" for index in range(1, 6))
LOCKER_LOCATIONS = {
    "001": "GJB Block",
    "002": "SJCE Block",
    "003": "Central Library Block",
    "004": "Laboratory Block",
    "005": "Administrative Block",
}


class UserAccount(models.Model):
    class Role(models.TextChoices):
        STUDENT = "STUDENT", "Student"
        ADMIN = "ADMIN", "Admin"

    email = models.EmailField(max_length=255, unique=True)
    password_hash = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    role = models.CharField(max_length=7, choices=Role.choices)
    sr_number = models.CharField(max_length=8, unique=True, null=True, blank=True)
    security_code_hash = models.CharField(max_length=255, null=True, blank=True)
    active = models.BooleanField(default=True)
    must_change_password = models.BooleanField(default=False)
    must_change_security_code = models.BooleanField(default=False)
    branch = models.CharField(max_length=255, null=True, blank=True)
    registration_date = models.DateTimeField(default=timezone.now)
    auth_token_version = models.CharField(max_length=36, default=uuid.uuid4)

    class Meta:
        db_table = "users"

    @property
    def is_authenticated(self):
        return True

    @property
    def is_anonymous(self):
        return False

    def __str__(self):
        return self.email


class AdminRegistrationState(models.Model):
    id = models.BigIntegerField(primary_key=True, default=1)
    closed = models.BooleanField(default=False)

    class Meta:
        db_table = "admin_registration_state"


class Locker(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "AVAILABLE", "Available"
        RESERVED = "RESERVED", "Reserved"
        OCCUPIED = "OCCUPIED", "Occupied"
        ALLOCATED = "ALLOCATED", "Allocated"
        MAINTENANCE = "MAINTENANCE", "Maintenance"
        DISABLED = "DISABLED", "Disabled"
        FAULTY = "FAULTY", "Faulty"

    code = models.CharField(max_length=255, unique=True)
    location = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=255, choices=Status.choices, default=Status.AVAILABLE)
    door_status = models.CharField(
        max_length=255,
        choices=(("OPEN", "Open"), ("CLOSED", "Closed")),
        default="CLOSED",
    )
    sensor_health = models.CharField(
        max_length=255,
        choices=(("HEALTHY", "Healthy"), ("FAULT", "Fault"), ("UNKNOWN", "Unknown")),
        default="UNKNOWN",
    )
    enabled = models.BooleanField(default=True)
    ultrasonic_healthy = models.BooleanField(default=False)
    reed_switch_healthy = models.BooleanField(default=False)
    last_distance_cm = models.FloatField(null=True, blank=True)
    last_magnetic_contact_status = models.CharField(max_length=10, default="CLOSED")
    last_telemetry_at = models.DateTimeField(null=True, blank=True)
    last_telemetry_simulation = models.BooleanField(default=False)
    simulated_door_status = models.CharField(
        max_length=10,
        choices=(("OPEN", "Open"), ("CLOSED", "Closed")),
        default="CLOSED",
        null=True,
    )
    simulated_distance_cm = models.FloatField(default=35.0, null=True)
    simulated_ultrasonic_healthy = models.BooleanField(default=True, null=True)
    simulated_magnetic_healthy = models.BooleanField(default=True, null=True)
    simulated_last_checked_at = models.DateTimeField(null=True, blank=True)
    simulated_ultrasonic_fault_detected_at = models.DateTimeField(null=True, blank=True)
    simulated_magnetic_fault_detected_at = models.DateTimeField(null=True, blank=True)
    parcel_placed = models.BooleanField(default=False)
    sensor_fault_detected_at = models.DateTimeField(null=True, blank=True)
    sensor_fault_resolved_at = models.DateTimeField(null=True, blank=True)
    ultrasonic_fault_detected_at = models.DateTimeField(null=True, blank=True)
    magnetic_fault_detected_at = models.DateTimeField(null=True, blank=True)
    last_connection_check_at = models.DateTimeField(null=True, blank=True)
    sensor_fault_reason = models.CharField(max_length=500, null=True, blank=True)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    geofence_radius_meters = models.FloatField(null=True, blank=True)

    class Meta:
        db_table = "lockers"
        indexes = [models.Index(fields=("status",), name="idx_locker_status")]

    def __str__(self):
        return self.code


class Parcel(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        ALLOCATED = "ALLOCATED", "Allocated"
        READY = "READY", "Ready"
        COLLECTION_PENDING_DOOR_CLOSURE = (
            "COLLECTION_PENDING_DOOR_CLOSURE",
            "Collection pending door closure",
        )
        COLLECTED = "COLLECTED", "Collected"
        CANCELLED = "CANCELLED", "Cancelled"

    class AllocationMode(models.TextChoices):
        AUTOMATIC = "AUTOMATIC", "Automatic"
        MANUAL = "MANUAL", "Manual"
        DEMO = "DEMO", "Demo"

    tracking_code = models.CharField(max_length=255, unique=True)
    parcel_name = models.CharField(max_length=120, null=True, blank=True)
    registration_request_id = models.CharField(
        max_length=64, unique=True, null=True, blank=True
    )
    recipient_name = models.CharField(max_length=255)
    student = models.ForeignKey(
        UserAccount,
        db_column="student_id",
        related_name="parcels",
        on_delete=models.PROTECT,
    )
    locker = models.ForeignKey(
        Locker,
        db_column="locker_id",
        related_name="parcels",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    status = models.CharField(
        max_length=255, choices=Status.choices, default=Status.PENDING
    )
    allocation_mode = models.CharField(
        max_length=255, choices=AllocationMode.choices, null=True, blank=True
    )
    collection_mode = models.CharField(max_length=20, null=True, blank=True)
    legacy_pickup_code = models.CharField(
        max_length=6, db_column="pickup_code", null=True, blank=True
    )
    simulated_door_open = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now, null=True, blank=True)
    allocated_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    collection_session_expires_at = models.DateTimeField(null=True, blank=True)
    collection_opened_at = models.DateTimeField(null=True, blank=True)
    door_closed_at = models.DateTimeField(null=True, blank=True)
    collected_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.CharField(max_length=160, null=True, blank=True)

    class Meta:
        db_table = "parcels"
        indexes = [
            models.Index(fields=("status",), name="idx_parcel_status"),
            models.Index(fields=("student",), name="idx_parcel_student"),
        ]


class ParcelOtp(models.Model):
    parcel = models.OneToOneField(
        Parcel, db_column="parcel_id", related_name="otp", on_delete=models.CASCADE
    )
    student = models.ForeignKey(
        UserAccount, db_column="student_id", on_delete=models.CASCADE
    )
    locker = models.ForeignKey(Locker, db_column="locker_id", on_delete=models.CASCADE)
    code_hash = models.CharField(max_length=60)
    encrypted_code = models.CharField(max_length=1024)
    initialization_vector = models.CharField(max_length=32)
    fingerprint = models.CharField(max_length=64, unique=True)
    generated_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    cooldown_until = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    attempt_window_started_at = models.DateTimeField(null=True, blank=True)
    locked_until = models.DateTimeField(null=True, blank=True)
    attempts_in_window = models.IntegerField(default=0)
    expiry_notification_sent = models.BooleanField(default=False)

    class Meta:
        db_table = "parcel_otps"
        indexes = [
            models.Index(fields=("expires_at",), name="idx_parcel_otp_expiry"),
            models.Index(fields=("student",), name="idx_parcel_otp_student"),
        ]


class ProximityVerification(models.Model):
    token_hash = models.CharField(max_length=64, unique=True)
    parcel = models.ForeignKey(Parcel, db_column="parcel_id", on_delete=models.CASCADE)
    student = models.ForeignKey(
        UserAccount, db_column="student_id", on_delete=models.CASCADE
    )
    locker = models.ForeignKey(Locker, db_column="locker_id", on_delete=models.CASCADE)
    mode = models.CharField(max_length=20)
    verified_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "proximity_verifications"
        indexes = [models.Index(fields=("expires_at",), name="idx_proximity_expiry")]


class StudentNotification(models.Model):
    student = models.ForeignKey(
        UserAccount,
        db_column="student_id",
        related_name="notifications",
        on_delete=models.CASCADE,
    )
    parcel = models.ForeignKey(
        Parcel,
        db_column="parcel_id",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    event_key = models.CharField(max_length=160, unique=True)
    category = models.CharField(max_length=40)
    message = models.CharField(max_length=500)
    created_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "student_notifications"
        indexes = [
            models.Index(
                fields=("student", "created_at"),
                name="idx_stnotif_student_created",
            )
        ]


class AuditEvent(models.Model):
    action = models.CharField(max_length=255)
    actor = models.CharField(max_length=255, null=True, blank=True)
    details = models.TextField(null=True, blank=True)
    parcel_id = models.BigIntegerField(null=True, blank=True)
    locker_id = models.BigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "audit_events"


class LockerSensorReading(models.Model):
    locker = models.ForeignKey(Locker, related_name="sensor_readings", on_delete=models.CASCADE)
    door_status = models.CharField(max_length=10)
    ultrasonic_status = models.CharField(max_length=10)
    overall_health = models.CharField(
        max_length=10,
        choices=(("HEALTHY", "Healthy"), ("FAULT", "Fault"), ("UNKNOWN", "Unknown")),
        default="UNKNOWN",
        db_default="UNKNOWN",
    )
    distance_cm = models.FloatField(null=True, blank=True)
    magnetic_status = models.CharField(max_length=10)
    magnetic_contact_status = models.CharField(max_length=10, default="CLOSED")
    availability = models.CharField(max_length=10)
    source = models.CharField(max_length=20)
    observed_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        UserAccount,
        related_name="created_sensor_readings",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )

    class Meta:
        db_table = "locker_sensor_readings"
        ordering = ("-received_at",)
        indexes = [models.Index(fields=("locker", "-received_at"))]
        constraints = [
            models.UniqueConstraint(
                fields=("locker", "observed_at"),
                name="unique_locker_sensor_observation",
            )
        ]

