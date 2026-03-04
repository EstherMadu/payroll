from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("overtime", "0006_attendancerecord"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="overtimeentry",
            index=models.Index(fields=("status", "work_date", "employee"), name="ot_stat_date_emp_idx"),
        ),
        migrations.AddIndex(
            model_name="overtimeentry",
            index=models.Index(fields=("employee", "status", "work_date"), name="ot_emp_stat_date_idx"),
        ),
    ]
