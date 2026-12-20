from django.db import migrations


def seed_lockers(apps, schema_editor):
    Locker = apps.get_model("lockers", "Locker")
    locations = (
        "GJB Block",
        "SJCE Block",
        "Central Library Block",
        "Laboratory Block",
        "Administrative Block",
    )
    for index in range(1, 6):
        code = f"{index:03d}"
        Locker.objects.get_or_create(
            code=code,
            defaults={
                "location": locations[index - 1],
                "status": "AVAILABLE",
                "door_status": "CLOSED",
                "sensor_health": "UNKNOWN",
                "enabled": True,
                "ultrasonic_healthy": False,
                "reed_switch_healthy": False,
                "last_distance_cm": None,
                "last_telemetry_simulation": False,
            },
        )


def reverse_seed(apps, schema_editor):
    Locker = apps.get_model("lockers", "Locker")
    Locker.objects.filter(code__regex=r"^([0-9]{3})$").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("lockers", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_lockers, reverse_seed),
    ]
