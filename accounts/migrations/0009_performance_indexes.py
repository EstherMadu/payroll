from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0008_staffnotification_siteassignmenthistory"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="employeeprofile",
            index=models.Index(fields=("role", "is_active_employee"), name="acc_prof_role_act_idx"),
        ),
        migrations.AddIndex(
            model_name="employeeprofile",
            index=models.Index(fields=("manager", "role"), name="acc_prof_mgr_role_idx"),
        ),
        migrations.AddIndex(
            model_name="employeeprofile",
            index=models.Index(fields=("department",), name="acc_prof_dept_idx"),
        ),
        migrations.AddIndex(
            model_name="employeeprofile",
            index=models.Index(fields=("current_site",), name="acc_prof_site_idx"),
        ),
        migrations.AddIndex(
            model_name="siteassignmenthistory",
            index=models.Index(fields=("employee", "effective_from"), name="acc_site_emp_from_idx"),
        ),
        migrations.AddIndex(
            model_name="siteassignmenthistory",
            index=models.Index(fields=("employee", "effective_to"), name="acc_site_emp_to_idx"),
        ),
        migrations.AddIndex(
            model_name="siteassignmenthistory",
            index=models.Index(fields=("employee", "site_status", "effective_to"), name="acc_site_emp_stat_idx"),
        ),
        migrations.AddIndex(
            model_name="staffnotification",
            index=models.Index(fields=("user", "is_read", "created_at"), name="acc_notif_read_idx"),
        ),
        migrations.AddIndex(
            model_name="staffnotification",
            index=models.Index(fields=("user", "created_at"), name="acc_notif_user_idx"),
        ),
    ]
