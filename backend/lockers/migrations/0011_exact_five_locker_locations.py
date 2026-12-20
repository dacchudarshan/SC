from django.db import migrations


LOCKER_LOCATIONS = {
    "001": "GJB Block",
    "002": "SJCE Block",
    "003": "Central Library Block",
    "004": "Laboratory Block",
    "005": "Administrative Block",
}


def set_locations(apps, schema_editor):
    Locker = apps.get_model("lockers", "Locker")
    for code, location in LOCKER_LOCATIONS.items():
        Locker.objects.filter(code=code).update(location=location)


class Migration(migrations.Migration):
    dependencies = [
        ("lockers", "0010_manual_sensor_reading_audit"),
    ]

    operations = [
        migrations.RunPython(set_locations, migrations.RunPython.noop),
    ]
