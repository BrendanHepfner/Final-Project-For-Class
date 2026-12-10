# Default job search location and how much it counts (see jobfinder/location.py).

from django.db import migrations, models


def location_from_home(apps, schema_editor):
    """Existing users start with the city and state on their profile, if they gave one."""
    CustomUser = apps.get_model("accounts", "CustomUser")
    for user in CustomUser.objects.exclude(city="").only("pk", "city", "state"):
        parts = [part.strip() for part in (user.city, user.state) if part.strip()]
        user.default_location = ", ".join(parts)[:100]
        user.save(update_fields=["default_location"])


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0002_customuser_city_customuser_current_job_title_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='customuser',
            name='default_location',
            field=models.CharField(blank=True, help_text='A city and state, like Missoula, MT. Jobs there show up first in search.', max_length=100, verbose_name='Default job location'),
        ),
        migrations.AddField(
            model_name='customuser',
            name='location_weight',
            field=models.CharField(choices=[('high', 'Top priority: nearby jobs first'), ('medium', 'A lot: nearby jobs rank much higher'), ('low', 'A little: nearby jobs rank a bit higher'), ('off', "Don't use my location")], default='high', max_length=10, verbose_name='How much location counts'),
        ),
        migrations.RunPython(location_from_home, migrations.RunPython.noop),
    ]
