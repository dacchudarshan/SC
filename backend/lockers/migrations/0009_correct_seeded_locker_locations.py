from django.db import migrations


LOCATION_CORRECTIONS = (
    ("096", "North Block * Zone 17", "Research Wing • Zone 16"),
    ("097", "South Block * Zone 17", "North Block • Zone 17"),
    ("098", "Library * Zone 17", "South Block • Zone 17"),
    ("099", "Student Center * Zone 17", "Library • Zone 17"),
    ("100", "Academic Black * Zone 17", "Student Centre • Zone 17"),
)


def update_locations(apps, corrections):
    Locker = apps.get_model("lockers", "Locker")
    for code, old_location, new_location in corrections:
        Locker.objects.filter(code=code, location=old_location).update(
            location=new_location
        )


def correct_locations(apps, schema_editor):
    update_locations(apps, LOCATION_CORRECTIONS)


def reverse_locations(apps, schema_editor):
    update_locations(
        apps,
        tuple(
            (code, new_location, old_location)
            for code, old_location, new_location in LOCATION_CORRECTIONS
        ),
    )


class Migration(migrations.Migration):
    dependencies = [
        ("lockers", "0008_alter_lockersensorreading_source"),
    ]

    operations = [
        migrations.RunPython(correct_locations, reverse_locations),
    ]
