import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("registration_access", "0009_registration_waitlist_offer_expires_at_and_more"),
    ]

    operations = [
        migrations.RenameField(
            model_name="attendance",
            old_name="access_point",
            new_name="entry_point",
        ),
        migrations.RemoveField(
            model_name="accesspoint",
            name="capacity",
        ),
        migrations.AddField(
            model_name="accesspoint",
            name="direction",
            field=models.CharField(
                choices=[
                    ("entry", "Entrée uniquement"),
                    ("exit", "Sortie uniquement"),
                    ("both", "Entrée et sortie"),
                ],
                default="both",
                max_length=5,
                verbose_name="Sens autorisé",
            ),
        ),
        migrations.AlterField(
            model_name="attendance",
            name="entry_point",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="entry_attendances",
                to="registration_access.accesspoint",
                verbose_name="Point d’entrée",
            ),
        ),
        migrations.AddField(
            model_name="attendance",
            name="exit_point",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="exit_attendances",
                to="registration_access.accesspoint",
                verbose_name="Point de sortie",
            ),
        ),
        migrations.AddConstraint(
            model_name="attendance",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("check_in__isnull", False),
                    ("check_out__isnull", True),
                ),
                fields=("ticket",),
                name="one_active_attendance_per_ticket",
            ),
        ),
    ]
