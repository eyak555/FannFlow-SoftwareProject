import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("events_program", "0005_event_venue"),
        (
            "registration_access",
            "0014_paymentattempt_ai_analyzed_at_and_more",
        ),
    ]

    operations = [
        migrations.RenameField(
            model_name="accesspoint",
            old_name="event_id",
            new_name="event",
        ),
        migrations.AlterField(
            model_name="accesspoint",
            name="event",
            field=models.ForeignKey(
                db_column="event_id",
                on_delete=django.db.models.deletion.CASCADE,
                related_name="access_points",
                to="events_program.event",
                verbose_name="Événement",
            ),
        ),
        migrations.AlterField(
            model_name="accesspoint",
            name="location",
            field=models.CharField(
                blank=True,
                default="",
                help_text=(
                    "Repère interne facultatif, par exemple « Porte Nord ». "
                    "L’adresse vient de l’événement."
                ),
                max_length=255,
                verbose_name="Repère sur le site",
            ),
        ),
    ]
