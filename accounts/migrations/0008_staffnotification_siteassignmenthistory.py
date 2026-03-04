from decimal import Decimal

from django.conf import settings
from django.db import migrations, models


def backfill_site_history(apps, schema_editor):
    EmployeeProfile = apps.get_model("accounts", "EmployeeProfile")
    Site = apps.get_model("accounts", "Site")
    SiteAssignmentHistory = apps.get_model("accounts", "SiteAssignmentHistory")

    site_lookup = {
        site.name: site
        for site in Site.objects.all()
    }

    rows = []
    for profile in EmployeeProfile.objects.exclude(current_site="").select_related("user"):
        site = site_lookup.get(profile.current_site)
        rows.append(
            SiteAssignmentHistory(
                employee_id=profile.user_id,
                site_name=profile.current_site,
                state=site.state if site else "",
                daily_transport_rate=site.daily_transport_rate if site else Decimal("0.00"),
                effective_from=profile.date_joined_company or profile.user.date_joined.date(),
                site_status=profile.site_status,
                notes=profile.site_transfer_notes,
            )
        )
    SiteAssignmentHistory.objects.bulk_create(rows, ignore_conflicts=True)


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("accounts", "0007_site_transport_fields"),
    ]

    operations = [
        migrations.CreateModel(
            name="SiteAssignmentHistory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("site_name", models.CharField(max_length=150)),
                ("state", models.CharField(blank=True, max_length=120)),
                ("daily_transport_rate", models.DecimalField(decimal_places=2, default=Decimal("0.00"), max_digits=10)),
                ("effective_from", models.DateField()),
                ("effective_to", models.DateField(blank=True, null=True)),
                ("site_status", models.CharField(choices=[("ASSIGNED", "Assigned"), ("TRANSFERRED", "Transferred"), ("UNASSIGNED", "Unassigned")], default="ASSIGNED", max_length=20)),
                ("notes", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "changed_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=models.deletion.SET_NULL,
                        related_name="changed_site_assignments",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "employee",
                    models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="site_assignments", to=settings.AUTH_USER_MODEL),
                ),
            ],
            options={"ordering": ("-effective_from", "-created_at")},
        ),
        migrations.CreateModel(
            name="StaffNotification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("category", models.CharField(choices=[("INFO", "Info"), ("OVERTIME", "Overtime"), ("PROFILE", "Profile")], default="INFO", max_length=20)),
                ("title", models.CharField(max_length=160)),
                ("message", models.TextField()),
                ("link", models.CharField(blank=True, max_length=255)),
                ("is_read", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("read_at", models.DateTimeField(blank=True, null=True)),
                (
                    "user",
                    models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="staff_notifications", to=settings.AUTH_USER_MODEL),
                ),
            ],
            options={"ordering": ("-created_at",)},
        ),
        migrations.RunPython(backfill_site_history, migrations.RunPython.noop),
    ]
