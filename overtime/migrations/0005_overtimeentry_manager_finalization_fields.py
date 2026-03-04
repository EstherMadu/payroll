from django.db import migrations, models


def backfill_manager_final_hours(apps, schema_editor):
    OvertimeEntry = apps.get_model("overtime", "OvertimeEntry")
    for entry in OvertimeEntry.objects.filter(manager_final_hours__isnull=True):
        entry.manager_final_hours = entry.calculated_hours
        entry.save(update_fields=["manager_final_hours"])


class Migration(migrations.Migration):
    dependencies = [
        ("overtime", "0004_alter_overtimeapprovallog_action_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="overtimeentry",
            name="manager_adjusted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="overtimeentry",
            name="manager_adjustment_comment",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="overtimeentry",
            name="manager_final_hours",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True),
        ),
        migrations.RunPython(backfill_manager_final_hours, migrations.RunPython.noop),
    ]
