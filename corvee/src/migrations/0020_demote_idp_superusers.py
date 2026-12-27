from django.conf import settings
from django.db import migrations


def demote_idp_superusers(apps, schema_editor):
    app_label, model_name = settings.AUTH_USER_MODEL.split(".")
    user_model = apps.get_model(app_label, model_name)
    user_model.objects.using(schema_editor.connection.alias).filter(
        username__startswith="idp-", is_superuser=True
    ).update(is_superuser=False)


class Migration(migrations.Migration):
    dependencies = [
        ("src", "0019_alter_persoon_absent"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(demote_idp_superusers, migrations.RunPython.noop),
    ]