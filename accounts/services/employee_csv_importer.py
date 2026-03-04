import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.db import transaction
from django.db.utils import OperationalError, ProgrammingError

from accounts.models import Department, EmployeeProfile, EmployeeRole, Site, SiteStatus, record_site_assignment

User = get_user_model()


class EmployeeCsvImporter:
    def import_rows(
        self,
        rows,
        default_password="Welcome123!",
        update_existing=False,
        dry_run=False,
        allowed_roles=None,
        set_unusable_password=False,
    ):
        created_count = 0
        updated_count = 0
        skipped_count = 0
        errors = []
        pending_manager_links = []
        created_user_ids = []

        with transaction.atomic():
            for index, raw_row in enumerate(rows, start=2):
                row = {k.strip().lower(): (v.strip() if isinstance(v, str) else v) for k, v in raw_row.items() if k}
                try:
                    normalized = self._normalize_row(row, index, allowed_roles=allowed_roles)
                except ValueError as exc:
                    errors.append(str(exc))
                    continue

                try:
                    profile, action = self._upsert_user_and_profile(
                        normalized=normalized,
                        default_password=default_password,
                        update_existing=update_existing,
                        set_unusable_password=set_unusable_password,
                    )
                except ValueError as exc:
                    errors.append(f"Row {index}: {exc}")
                    continue

                if action == "created":
                    created_count += 1
                    created_user_ids.append(profile.user_id)
                elif action == "updated":
                    updated_count += 1
                else:
                    skipped_count += 1

                pending_manager_links.append(
                    {
                        "line": index,
                        "profile": profile,
                        "manager_staff_id": normalized["manager_staff_id"],
                        "role": normalized["role"],
                    }
                )

            manager_lookup = {
                (profile.staff_id_number or profile.id_card_number or "").upper(): profile.user
                for profile in EmployeeProfile.objects.select_related("user").filter(role=EmployeeRole.MANAGER)
            }

            for link in pending_manager_links:
                profile = link["profile"]
                role = link["role"]
                manager_staff_id = link["manager_staff_id"]
                if role not in {EmployeeRole.EMPLOYEE, EmployeeRole.HR}:
                    if profile.manager_id is not None:
                        profile.manager = None
                        profile.save(update_fields=["manager"])
                    continue

                if not manager_staff_id:
                    errors.append(f"Row {link['line']}: {role.title()} rows require manager_staff_id.")
                    continue

                manager_user = manager_lookup.get(manager_staff_id.upper())
                if not manager_user:
                    errors.append(f"Row {link['line']}: Manager with staff ID '{manager_staff_id}' not found.")
                    continue

                if profile.manager_id != manager_user.id:
                    profile.manager = manager_user
                    profile.save(update_fields=["manager"])

            if dry_run:
                transaction.set_rollback(True)

        return {
            "created": created_count,
            "updated": updated_count,
            "skipped": skipped_count,
            "errors": errors,
            "created_user_ids": created_user_ids,
        }

    def _normalize_row(self, row, line, allowed_roles=None):
        staff_id_number = (
            row.get("staff_id_number")
            or row.get("staff_id")
            or row.get("employee_id_card_no")
            or row.get("id_card_number")
            or row.get("id_card_no")
        )
        if not staff_id_number:
            raise ValueError(f"Row {line}: staff_id_number is required.")
        id_card_number = staff_id_number

        full_name = row.get("full_name") or row.get("employee_name")
        first_name = row.get("first_name")
        last_name = row.get("last_name")
        if full_name and (not first_name or not last_name):
            parts = full_name.split()
            if len(parts) == 1:
                first_name = first_name or parts[0]
                last_name = last_name or "Staff"
            else:
                first_name = first_name or parts[0]
                last_name = last_name or " ".join(parts[1:])
        if not first_name or not last_name:
            raise ValueError(f"Row {line}: first_name/last_name (or full_name) is required.")

        department = self._normalize_department(row.get("department"), line)
        if not department:
            raise ValueError(f"Row {line}: department is required.")

        role_raw = (row.get("role") or "EMPLOYEE").strip().upper()
        if role_raw not in {EmployeeRole.EMPLOYEE, EmployeeRole.MANAGER, EmployeeRole.HR}:
            raise ValueError(f"Row {line}: invalid role '{role_raw}'.")
        if allowed_roles is not None and role_raw not in allowed_roles:
            allowed_text = ", ".join(sorted(allowed_roles))
            raise ValueError(f"Row {line}: role '{role_raw}' not allowed in this import. Allowed: {allowed_text}.")

        username = row.get("username")
        if not username:
            username = self._username_from_staff_id(staff_id_number)

        email = row.get("email") or f"{username}@example.com"
        manager_staff_id = row.get("manager_staff_id") or row.get("manager_id_card") or row.get("manager_id_card_no") or row.get("manager")
        date_joined_company = self._parse_date(row.get("date_joined_company") or row.get("hire_date"), line)
        is_active_employee = self._parse_bool(row.get("is_active_employee"), default=True)
        site_status = (row.get("site_status") or SiteStatus.UNASSIGNED).strip().upper()
        if site_status not in {choice for choice, _ in SiteStatus.choices}:
            raise ValueError(f"Row {line}: invalid site_status '{site_status}'.")

        return {
            "staff_id_number": staff_id_number,
            "id_card_number": id_card_number,
            "first_name": first_name,
            "last_name": last_name,
            "department": department,
            "role": role_raw,
            "username": username,
            "email": email,
            "phone_number": row.get("phone_number") or row.get("phone") or "",
            "job_title": row.get("job_title") or row.get("position") or "",
            "date_joined_company": date_joined_company,
            "is_active_employee": is_active_employee,
            "manager_staff_id": (manager_staff_id or "").strip(),
            "basic_salary": self._parse_decimal(
                row.get("full_salary_expectation") or row.get("basic_salary"),
                default=Decimal("0.00"),
                line=line,
                field_name="full_salary_expectation",
            ),
            "current_site": self._normalize_site(
                row.get("current_site") or row.get("site") or "",
                line=line,
            ),
            "site_status": site_status,
            "site_transfer_notes": row.get("site_transfer_notes") or row.get("transfer_notes") or "",
            "residential_address": row.get("residential_address") or row.get("address") or "",
            "next_of_kin_name": row.get("next_of_kin_name") or "",
            "next_of_kin_phone": row.get("next_of_kin_phone") or "",
        }

    def _upsert_user_and_profile(self, normalized, default_password, update_existing, set_unusable_password=False):
        staff_id_number = normalized["staff_id_number"]
        username = normalized["username"]

        profile = (
            EmployeeProfile.objects.select_related("user")
            .filter(Q(staff_id_number__iexact=staff_id_number) | Q(id_card_number__iexact=staff_id_number))
            .first()
        )
        if profile and not update_existing:
            return profile, "skipped"

        user = profile.user if profile else None
        if user is None:
            user = User.objects.filter(username=username).first()

        if user and hasattr(user, "profile"):
            existing_staff_id = user.profile.staff_id_number or user.profile.id_card_number
            if existing_staff_id and existing_staff_id.upper() != staff_id_number.upper():
                raise ValueError(
                    f"Username '{username}' already belongs to a different staff ID ({existing_staff_id})."
                )

        staff_profile = (
            EmployeeProfile.objects.select_related("user")
            .filter(staff_id_number__iexact=staff_id_number)
            .exclude(user=user)
            .first()
        )
        if staff_profile:
            raise ValueError(f"Staff ID '{staff_id_number}' already belongs to another employee.")

        if user is None:
            user = User.objects.create_user(
                username=username,
                email=normalized["email"],
                password=default_password,
                first_name=normalized["first_name"],
                last_name=normalized["last_name"],
            )
            if set_unusable_password:
                user.set_unusable_password()
                user.save(update_fields=["password"])
            if user.is_active != normalized["is_active_employee"]:
                user.is_active = normalized["is_active_employee"]
                user.save(update_fields=["is_active"])
            action = "created"
        else:
            user.first_name = normalized["first_name"]
            user.last_name = normalized["last_name"]
            user.email = normalized["email"]
            user.is_active = normalized["is_active_employee"]
            user.save(update_fields=["first_name", "last_name", "email", "is_active"])
            action = "updated"

        profile = user.profile
        profile.staff_id_number = normalized["staff_id_number"]
        profile.id_card_number = normalized["staff_id_number"]
        profile.department = normalized["department"]
        profile.role = normalized["role"]
        profile.job_title = normalized["job_title"]
        profile.phone_number = normalized["phone_number"]
        profile.date_joined_company = normalized["date_joined_company"]
        profile.is_active_employee = normalized["is_active_employee"]
        profile.basic_salary = normalized["basic_salary"]
        profile.current_site = normalized["current_site"]
        profile.site_status = normalized["site_status"]
        profile.site_transfer_notes = normalized["site_transfer_notes"]
        profile.residential_address = normalized["residential_address"]
        profile.next_of_kin_name = normalized["next_of_kin_name"]
        profile.next_of_kin_phone = normalized["next_of_kin_phone"]
        if profile.role not in {EmployeeRole.EMPLOYEE, EmployeeRole.HR}:
            profile.manager = None
        profile.save()
        record_site_assignment(profile)
        return profile, action

    @staticmethod
    def _username_from_staff_id(staff_id):
        clean = re.sub(r"[^a-zA-Z0-9]+", "_", staff_id).strip("_").lower()
        return clean or "staff_user"

    @staticmethod
    def _parse_date(value, line):
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError(f"Row {line}: date must be YYYY-MM-DD.") from exc

    @staticmethod
    def _parse_bool(value, default=True):
        if value is None or value == "":
            return default
        text = str(value).strip().lower()
        if text in {"1", "true", "yes", "y"}:
            return True
        if text in {"0", "false", "no", "n"}:
            return False
        return default

    @staticmethod
    def _parse_decimal(value, default, line, field_name):
        if value is None or str(value).strip() == "":
            return default
        try:
            return Decimal(str(value).strip())
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Row {line}: {field_name} must be a valid number.") from exc

    @staticmethod
    def _normalize_site(value, line):
        if value is None:
            return ""
        site_text = str(value).strip()
        if not site_text:
            return ""
        try:
            site = (
                Site.objects.filter(
                    is_active=True,
                )
                .filter(
                    Q(name__iexact=site_text) | Q(display_name__iexact=site_text)
                )
                .order_by("name")
                .first()
            )
        except (OperationalError, ProgrammingError):
            return site_text

        if not site:
            raise ValueError(
                f"Row {line}: current_site '{site_text}' is not in the approved site list. "
                "Use a site name or display label from the Site master list."
            )
        return site.name

    @staticmethod
    def _normalize_department(value, line):
        if value is None:
            return ""
        department_text = str(value).strip()
        if not department_text:
            return ""
        try:
            department = Department.objects.filter(is_active=True, name__iexact=department_text).order_by("name").first()
        except (OperationalError, ProgrammingError):
            return department_text

        if not department:
            raise ValueError(
                f"Row {line}: department '{department_text}' is not in the approved department list."
            )
        return department.name
