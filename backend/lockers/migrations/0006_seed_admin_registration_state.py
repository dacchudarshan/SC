from django.db import migrations


def seed_admin_registration_state(apps, schema_editor):
    UserAccount = apps.get_model("lockers", "UserAccount")
    AdminRegistrationState = apps.get_model("lockers", "AdminRegistrationState")
    has_admin = UserAccount.objects.filter(role="ADMIN").exists()
    state, _ = AdminRegistrationState.objects.get_or_create(
        id=1,
        defaults={"closed": has_admin},
    )
    if has_admin and not state.closed:
        state.closed = True
        state.save(update_fields=("closed",))


class Migration(migrations.Migration):
    dependencies = [
        ("lockers", "0005_adminregistrationstate_auditevent_parcel_parcelotp_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_admin_registration_state, migrations.RunPython.noop),
    ]
