# Brendan's "default job location" and Thomas's "home location" were the same thing, added
# separately. This joins the two migration branches and keeps one field, home_location.

from django.db import migrations


def keep_one_location(apps, schema_editor):
    """A location saved only as the default location moves to home_location, with "Any"
    distance so searches still show every job, nearby ones first."""
    CustomUser = apps.get_model("accounts", "CustomUser")
    for user in CustomUser.objects.filter(home_location="").exclude(default_location=""):
        user.home_location = user.default_location
        user.search_radius = "any"
        user.save(update_fields=["home_location", "search_radius"])


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0003_customuser_default_location_location_weight"),
        ("accounts", "0004_customuser_default_arrangements_and_more"),
    ]

    operations = [
        migrations.RunPython(keep_one_location, migrations.RunPython.noop),
        migrations.RemoveField(model_name="customuser", name="default_location"),
    ]
