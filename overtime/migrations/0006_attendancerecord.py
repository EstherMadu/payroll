from django.conf import settings
from django.db import migrations, models


def backfill_attendance_from_overtime(apps, schema_editor):
    AttendanceRecord = apps.get_model("overtime", "AttendanceRecord")
    OvertimeEntry = apps.get_model("overtime", "OvertimeEntry")
    rows = [
        AttendanceRecord(
            employee_id=item["employee_id"],
            work_date=item["work_date"],
            is_present=True,
        )
        for item in OvertimeEntry.objects.values("employee_id", "work_date")
    ]
    AttendanceRecord.objects.bulk_create(rows, ignore_conflicts=True)


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("overtime", "0005_overtimeentry_manager_finalization_fields"),
    ]

    operations = [
        migrations.CreateModel(
            name="AttendanceRecord",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("work_date", models.DateField()),
                ("is_present", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "employee",
                    models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="attendance_records", to=settings.AUTH_USER_MODEL),
                ),
                (
                    "recorded_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=models.deletion.SET_NULL,
                        related_name="recorded_attendance_entries",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ("-work_date", "-updated_at"),
            },
        ),
        migrations.AddIndex(
            model_name="attendancerecord",
            index=models.Index(fields=["work_date"], name="overtime_at_work_da_f1cf82_idx"),
        ),
        migrations.AddIndex(
            model_name="attendancerecord",
            index=models.Index(fields=["is_present"], name="overtime_at_is_pres_d0d2fd_idx"),
        ),
        migrations.AddConstraint(
            model_name="attendancerecord",
            constraint=models.UniqueConstraint(fields=("employee", "work_date"), name="unique_attendance_day_per_employee"),
        ),
        migrations.RunPython(backfill_attendance_from_overtime, migrations.RunPython.noop),
    ]
