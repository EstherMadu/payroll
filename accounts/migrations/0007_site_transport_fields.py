from decimal import Decimal

from django.db import migrations, models


LAGOS_SITES = {
    "Head Office",
    "Hitech Head Office Floor 22",
    "Hitech Head Office Floor 29",
    "Hitech Head Office Floor 30",
    "Main Warehouse",
    "Spare Part Warehouse",
    "Human Resources Warehouse",
    "Apapa",
    "Airport",
    "Ojota",
    "Oshodi",
    "VI Roads",
    "Lakowe",
    "Lekki Yard",
    "Ikorodu Agric",
    "Ikorodu Igbogbo",
    "Hitech Eko",
    "Dangote Refinery",
    "Regional Road",
    "Refinery Section 1",
    "Refinery Section 3",
    "Coastal Road",
    "Coastal Road New Yard",
    "Coastal Road Bridges",
    "Coastal Road Dredging",
    "Coastal Road Section 2 Bridge",
    "Coastal Road Section 2",
    "Coastal Road Section 4",
    "Coastal Road Section 5",
    "Coastal Road Section 9",
    "Eleko Coastal Road",
    "Coastal Road (Eko Akete)",
    "Eko Akete",
    "Crane Yard Eko Akiete",
    "Pilling Yard Eko Akiete",
    "Sirinwo Dredging Yard",
    "Maruwa Yard",
    "Iron Bending Yard",
}

OGUN_SITES = {
    "Agbara",
    "Agbara - Atan",
    "Asphalt Plant Agbara",
    "Ijebu Store",
    "Sagamu Ijebu",
    "Sapade Ode",
    "Saga Muliper",
    "Molipa",
    "Idi Aba",
    "Igbe",
    "Dangote Papalanto",
    "Maigun Bridges",
    "Sokoto Badagry (Agbara)",
}

STATE_MAP = {
    "Ibadan Asphalt": "Oyo",
    "Ibadan POL": "Oyo",
    "Hitech Kebbi": "Kebbi",
    "Sokoto Badagry (Kebbi Section)": "Kebbi",
    "Sokoto Badagry (Sokoto Section)": "Sokoto",
    "Uyo Yard": "Akwa Ibom",
    "Odukpani": "Cross River",
    "Bua Project": "Edo",
    "Abuja - Kano": "FCT / Kano",
    "Okigwe - Utu": "Imo / Abia",
    "Benin": "Edo",
    "Benin - Akure - Ilesha": "Edo / Ondo / Osun",
}


def assign_site_transport(apps, schema_editor):
    Site = apps.get_model("accounts", "Site")
    for site in Site.objects.all():
        if site.name in LAGOS_SITES:
            state = "Lagos"
            rate = Decimal("3500.00")
        elif site.name in OGUN_SITES:
            state = "Ogun"
            rate = Decimal("2500.00")
        else:
            state = STATE_MAP.get(site.name, "Other State")
            rate = Decimal("2000.00")
        site.state = state
        site.daily_transport_rate = rate
        site.save(update_fields=["state", "daily_transport_rate"])


def reset_site_transport(apps, schema_editor):
    Site = apps.get_model("accounts", "Site")
    Site.objects.update(state="Unassigned", daily_transport_rate=Decimal("0.00"))


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0006_department"),
    ]

    operations = [
        migrations.AddField(
            model_name="site",
            name="daily_transport_rate",
            field=models.DecimalField(decimal_places=2, default=Decimal("0.00"), max_digits=10),
        ),
        migrations.AddField(
            model_name="site",
            name="state",
            field=models.CharField(default="Unassigned", max_length=120),
        ),
        migrations.RunPython(assign_site_transport, reset_site_transport),
    ]
