from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Locker",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=20, unique=True)),
                ("location", models.CharField(blank=True, max_length=255)),
                ("status", models.CharField(
                    choices=[
                        ("AVAILABLE", "Available"),
                        ("RESERVED", "Reserved"),
                        ("OCCUPIED", "Occupied"),
                        ("ALLOCATED", "Allocated"),
                        ("MAINTENANCE", "Maintenance"),
                        ("DISABLED", "Disabled"),
                        ("FAULTY", "Faulty"),
                    ],
                    default="AVAILABLE",
                    max_length=20,
                )),
                ("door_status", models.CharField(
                    choices=[("OPEN", "Open"), ("CLOSED", "Closed")],
                    default="CLOSED",
                    max_length=10,
                )),
                ("sensor_health", models.CharField(
                    choices=[
                        ("HEALTHY", "Healthy"),
                        ("FAULT", "Fault"),
                        ("UNKNOWN", "Unknown"),
                    ],
                    default="UNKNOWN",
                    max_length=10,
                )),
                ("enabled", models.BooleanField(default=True)),
                ("ultrasonic_healthy", models.BooleanField(default=False)),
                ("reed_switch_healthy", models.BooleanField(default=False)),
                ("last_distance_cm", models.FloatField(blank=True, null=True)),
                ("last_telemetry_at", models.DateTimeField(blank=True, null=True)),
                ("last_telemetry_simulation", models.BooleanField(default=False)),
                ("latitude", models.FloatField(blank=True, null=True)),
                ("longitude", models.FloatField(blank=True, null=True)),
                ("geofence_radius_meters", models.FloatField(blank=True, null=True)),
            ],
            options={"db_table": "lockers"},
        ),
        migrations.CreateModel(
            name="LockerSensorReading",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("door_status", models.CharField(max_length=10)),
                ("ultrasonic_status", models.CharField(max_length=10)),
                ("distance_cm", models.FloatField(blank=True, null=True)),
                ("magnetic_status", models.CharField(max_length=10)),
                ("availability", models.CharField(max_length=10)),
                ("source", models.CharField(max_length=10)),
                ("received_at", models.DateTimeField(auto_now_add=True)),
                ("locker", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="sensor_readings",
                    to="lockers.locker",
                )),
            ],
            options={
                "db_table": "locker_sensor_readings",
                "ordering": ("-received_at",),
                "indexes": [
                    models.Index(
                        fields=["locker", "-received_at"],
                        name="locker_sens_locker__c2dd48_idx",
                    )
                ],
            },
        ),
    ]
