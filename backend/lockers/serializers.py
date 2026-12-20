from rest_framework import serializers

from .models import LOCKER_LOCATIONS, Locker, LockerSensorReading


class LockerSerializer(serializers.ModelSerializer):
    deviceType = serializers.SerializerMethodField()
    lastTelemetryAt = serializers.DateTimeField(source="last_telemetry_at")
    telemetrySimulation = serializers.BooleanField(source="last_telemetry_simulation")
    ultrasonicHealthy = serializers.BooleanField(source="ultrasonic_healthy")
    reedSwitchHealthy = serializers.BooleanField(source="reed_switch_healthy")
    lastDistanceCm = serializers.FloatField(source="last_distance_cm")
    location = serializers.SerializerMethodField()

    class Meta:
        model = Locker
        fields = (
            "id", "code", "location", "status", "door_status",
            "sensor_health", "enabled", "ultrasonicHealthy",
            "reedSwitchHealthy", "lastDistanceCm", "lastTelemetryAt",
            "telemetrySimulation", "deviceType",
        )
        read_only_fields = fields

    def get_deviceType(self, obj):
        return "SIMULATED" if obj.last_telemetry_simulation else "PHYSICAL"

    def get_location(self, obj):
        return LOCKER_LOCATIONS.get(obj.code, obj.location)


class SensorReadingSerializer(serializers.ModelSerializer):
    locker_id = serializers.CharField(write_only=True)
    event_id = serializers.CharField(required=False, max_length=80, write_only=True)
    door_status = serializers.ChoiceField(choices=("OPEN", "CLOSED"))
    ultrasonic_status = serializers.ChoiceField(choices=("HEALTHY", "UNHEALTHY"))
    distance_cm = serializers.FloatField(required=False, allow_null=True, min_value=0.0, max_value=999.0)
    magnetic_status = serializers.ChoiceField(choices=("HEALTHY", "UNHEALTHY"))
    magnetic_contact_status = serializers.ChoiceField(choices=("OPEN", "CLOSED"))
    availability = serializers.ChoiceField(choices=("AVAILABLE", "OCCUPIED"))
    source = serializers.ChoiceField(
        choices=(
            "SIMULATED",
            "PHYSICAL",
            "PICO_W",
            "WOKWI_SIMULATED",
            "SOFTWARE_SIMULATED",
        )
    )
    timestamp = serializers.DateTimeField(write_only=True)

    class Meta:
        model = LockerSensorReading
        fields = (
            "locker_id", "event_id", "door_status", "ultrasonic_status", "distance_cm",
            "magnetic_status", "magnetic_contact_status", "availability",
            "source", "timestamp", "received_at",
        )
        read_only_fields = ("received_at",)

    def validate(self, attrs):
        if attrs["ultrasonic_status"] == "HEALTHY":
            distance = attrs.get("distance_cm")
            if distance is None or distance < 2.0 or distance > 400.0:
                raise serializers.ValidationError(
                    {"distance_cm": "Healthy ultrasonic readings must be between 2 and 400 cm."}
                )
        return attrs


class ManualSensorReadingSerializer(serializers.Serializer):
    lockerId = serializers.CharField(max_length=255)
    distanceCm = serializers.FloatField(min_value=0.0, max_value=400.0)
    doorStatus = serializers.ChoiceField(choices=("OPEN", "CLOSED"))
    ultrasonicStatus = serializers.ChoiceField(choices=("HEALTHY", "UNHEALTHY"))
    magneticStatus = serializers.ChoiceField(choices=("HEALTHY", "UNHEALTHY"))

    def validate(self, attrs):
        if attrs["ultrasonicStatus"] == "HEALTHY" and not 2.0 <= attrs["distanceCm"] <= 400.0:
            raise serializers.ValidationError(
                {"distanceCm": "Healthy ultrasonic readings must be between 2 and 400 cm."}
            )
        return attrs


class LockerSimulationRequestSerializer(serializers.Serializer):
    simulatedDistanceCm = serializers.FloatField(min_value=0.0, max_value=400.0)
    simulatedUltrasonicHealthy = serializers.BooleanField()
    simulatedMagneticHealthy = serializers.BooleanField()
    simulatedDoorStatus = serializers.ChoiceField(choices=("OPEN", "CLOSED"))


class LockerMaintenanceRequestSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=("MAINTENANCE", "RESTORE"))


class LockerLocationRequestSerializer(serializers.Serializer):
    latitude = serializers.FloatField(min_value=-90.0, max_value=90.0)
    longitude = serializers.FloatField(min_value=-180.0, max_value=180.0)
    radiusMeters = serializers.FloatField(min_value=5.0, max_value=500.0)


class DoorRequestSerializer(serializers.Serializer):
    action = serializers.CharField(max_length=10)


class PhysicalTelemetrySerializer(serializers.Serializer):
    distanceCm = serializers.FloatField(min_value=0.0, max_value=999.0)
    reedClosed = serializers.BooleanField()
    ultrasonicOk = serializers.BooleanField()
    reedOk = serializers.BooleanField(required=False, allow_null=True)

    def validate(self, attrs):
        if attrs["ultrasonicOk"] and not 2.0 <= attrs["distanceCm"] <= 400.0:
            raise serializers.ValidationError(
                {"distanceCm": "Healthy ultrasonic readings must be between 2 and 400 cm"}
            )
        return attrs
