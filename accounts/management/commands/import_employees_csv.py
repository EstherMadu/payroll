import csv

from django.core.management.base import BaseCommand, CommandError

from accounts.services.employee_csv_importer import EmployeeCsvImporter


class Command(BaseCommand):
    help = "Import employees/managers/HR users from CSV. current_site must match the approved Site master list."

    def add_arguments(self, parser):
        parser.add_argument("--file", required=True, help="Path to CSV file.")
        parser.add_argument(
            "--default-password",
            default="Welcome123!",
            help="Default password for newly created users.",
        )
        parser.add_argument(
            "--update-existing",
            action="store_true",
            help="Update existing records when ID card already exists.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate import without persisting database changes.",
        )

    def handle(self, *args, **options):
        csv_path = options["file"]
        default_password = options["default_password"]
        update_existing = options["update_existing"]
        dry_run = options["dry_run"]

        try:
            with open(csv_path, newline="", encoding="utf-8-sig") as handle:
                reader = csv.DictReader(handle)
                rows = list(reader)
        except FileNotFoundError as exc:
            raise CommandError(f"CSV file not found: {csv_path}") from exc

        if not rows:
            raise CommandError("CSV file is empty.")

        result = EmployeeCsvImporter().import_rows(
            rows=rows,
            default_password=default_password,
            update_existing=update_existing,
            dry_run=dry_run,
        )

        self.stdout.write(
            self.style.SUCCESS(
                f"Import complete. created={result['created']}, updated={result['updated']}, "
                f"skipped={result['skipped']}, errors={len(result['errors'])}"
            )
        )
        if dry_run:
            self.stdout.write(self.style.WARNING("Dry run enabled: no data was saved."))
        if result["errors"]:
            self.stdout.write(self.style.WARNING("Import errors:"))
            for error in result["errors"][:30]:
                self.stdout.write(f"- {error}")
