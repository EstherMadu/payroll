from datetime import time, timedelta
from decimal import Decimal
from time import perf_counter

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import EmployeeProfile, EmployeeRole
from claims.models import ClaimStatus, ExpenseCategory, ExpenseClaim, PettyCashClaim
from overtime.models import OvertimeEntry, OvertimeType

User = get_user_model()


class Command(BaseCommand):
    help = "Seed benchmark data and test app responsiveness at scale."

    def add_arguments(self, parser):
        parser.add_argument("--employees", type=int, default=10000)
        parser.add_argument("--managers", type=int, default=20)
        parser.add_argument("--entries-per-employee", type=int, default=1)
        parser.add_argument("--claims-per-employee", type=int, default=1)
        parser.add_argument("--batch-size", type=int, default=1000)
        parser.add_argument("--keep-data", action="store_true")

    def handle(self, *args, **options):
        employees = max(1, options["employees"])
        managers = max(1, options["managers"])
        entries_per_employee = max(0, options["entries_per_employee"])
        claims_per_employee = max(0, options["claims_per_employee"])
        batch_size = max(100, options["batch_size"])
        keep_data = options["keep_data"]

        self.stdout.write(self.style.NOTICE("Starting benchmark setup..."))
        seed_start = perf_counter()
        self._reset_data()
        hr_user, manager_users, employee_users = self._seed_users_and_profiles(
            employees=employees,
            managers=managers,
            batch_size=batch_size,
        )
        if entries_per_employee:
            self._seed_overtime_entries(
                employee_users=employee_users,
                entries_per_employee=entries_per_employee,
                batch_size=batch_size,
            )
        if claims_per_employee:
            self._seed_claims(
                employee_users=employee_users,
                claims_per_employee=claims_per_employee,
                batch_size=batch_size,
            )
        seed_seconds = perf_counter() - seed_start
        self.stdout.write(self.style.SUCCESS(f"Seed complete in {seed_seconds:.2f}s"))

        self.stdout.write(self.style.NOTICE("Running request benchmarks..."))
        results = []
        hr_client = Client(HTTP_HOST="127.0.0.1")
        self._login(hr_client, hr_user.username, "HR")
        results.extend(
            [
                self._benchmark_get(hr_client, "/", "HR Dashboard"),
                self._benchmark_get(hr_client, "/overtime/", "HR Overtime List"),
                self._benchmark_get(hr_client, "/claims/expenses/", "HR Expense List"),
                self._benchmark_get(hr_client, "/claims/petty-cash/", "HR Petty Cash List"),
                self._benchmark_get(hr_client, f"/reports/monthly-summary/?year={timezone.localdate().year}&month={timezone.localdate().month}", "HR Monthly Report"),
            ]
        )

        manager_client = Client(HTTP_HOST="127.0.0.1")
        manager_user = manager_users[0]
        self._login(manager_client, manager_user.username, "MANAGER")
        results.extend(
            [
                self._benchmark_get(manager_client, "/", "Manager Dashboard"),
                self._benchmark_get(manager_client, "/overtime/", "Manager Overtime List"),
            ]
        )

        employee_client = Client(HTTP_HOST="127.0.0.1")
        employee_user = employee_users[0]
        self._login(employee_client, employee_user.username, "EMPLOYEE")
        results.extend(
            [
                self._benchmark_get(employee_client, "/", "Employee Dashboard"),
                self._benchmark_get(employee_client, "/overtime/timesheet/", "Employee Timesheet"),
            ]
        )

        self.stdout.write("")
        self.stdout.write(self.style.NOTICE("Benchmark results:"))
        for item in results:
            self.stdout.write(
                f"{item['label']:<24} status={item['status']} "
                f"time={item['ms']:.1f}ms queries={item['queries']:<4} size={item['bytes']} bytes"
            )

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                f"Dataset: employees={employees}, managers={managers}, "
                f"overtime_entries={employees * entries_per_employee}, "
                f"expense_claims={employees * claims_per_employee}, "
                f"petty_cash_claims={employees * claims_per_employee}"
            )
        )
        if not keep_data:
            self._reset_data()
            self.stdout.write(self.style.WARNING("Benchmark data removed."))
        else:
            self.stdout.write(self.style.WARNING("Benchmark data retained (--keep-data)."))

    def _reset_data(self):
        User.objects.filter(username__startswith="bench_").delete()

    def _seed_users_and_profiles(self, employees, managers, batch_size):
        password_hash = make_password("benchpass123")
        user_rows = [User(username="bench_hr", password=password_hash, first_name="Bench", last_name="HR")]
        user_rows.extend(
            User(
                username=f"bench_mgr_{idx:03d}",
                password=password_hash,
                first_name="Manager",
                last_name=str(idx),
            )
            for idx in range(managers)
        )
        user_rows.extend(
            User(
                username=f"bench_emp_{idx:05d}",
                password=password_hash,
                first_name="Employee",
                last_name=str(idx),
            )
            for idx in range(employees)
        )
        User.objects.bulk_create(user_rows, batch_size=batch_size)

        hr_user = User.objects.get(username="bench_hr")
        manager_users = list(User.objects.filter(username__startswith="bench_mgr_").order_by("id"))
        employee_users = list(User.objects.filter(username__startswith="bench_emp_").order_by("id"))

        profile_rows = [EmployeeProfile(user=hr_user, department="HR", role=EmployeeRole.HR)]
        profile_rows.extend(
            EmployeeProfile(user=user, department="Operations", role=EmployeeRole.MANAGER)
            for user in manager_users
        )
        for idx, user in enumerate(employee_users):
            profile_rows.append(
                EmployeeProfile(
                    user=user,
                    department="Operations",
                    manager=manager_users[idx % len(manager_users)],
                    role=EmployeeRole.EMPLOYEE,
                )
            )
        EmployeeProfile.objects.bulk_create(profile_rows, batch_size=batch_size)
        return hr_user, manager_users, employee_users

    def _seed_overtime_entries(self, employee_users, entries_per_employee, batch_size):
        today = timezone.localdate()
        day_cursor = today
        candidate_days = []
        while len(candidate_days) < entries_per_employee:
            if day_cursor.weekday() < 5:
                candidate_days.append(day_cursor)
            day_cursor -= timedelta(days=1)

        rows = []
        now = timezone.now()
        for user in employee_users:
            for idx, work_day in enumerate(candidate_days):
                is_submitted = idx % 2 == 0
                rows.append(
                    OvertimeEntry(
                        employee=user,
                        work_date=work_day,
                        start_time=time(8, 0),
                        end_time=time(19, 0),
                        reason="Project support",
                        fixed_hours=Decimal("1.00"),
                        additional_hours=Decimal("1.00"),
                        calculated_hours=Decimal("2.00"),
                        overtime_type=OvertimeType.WEEKDAY,
                        status=OvertimeEntry.Status.SUBMITTED if is_submitted else OvertimeEntry.Status.DRAFT,
                        submitted_at=now if is_submitted else None,
                    )
                )
        OvertimeEntry.objects.bulk_create(rows, batch_size=batch_size)

    def _seed_claims(self, employee_users, claims_per_employee, batch_size):
        today = timezone.localdate()
        day_cursor = today
        claim_days = []
        while len(claim_days) < claims_per_employee:
            claim_days.append(day_cursor)
            day_cursor -= timedelta(days=1)

        expense_rows = []
        petty_rows = []
        now = timezone.now()
        for user in employee_users:
            for idx, claim_day in enumerate(claim_days):
                submitted = idx % 2 == 0
                status = ClaimStatus.SUBMITTED if submitted else ClaimStatus.DRAFT
                expense_rows.append(
                    ExpenseClaim(
                        employee=user,
                        date=claim_day,
                        category=ExpenseCategory.TRANSPORT,
                        amount=Decimal("25.00"),
                        description="Benchmark expense claim",
                        receipt="receipts/expense/benchmark.pdf",
                        project_site="Site A",
                        status=status,
                        submitted_at=now if submitted else None,
                    )
                )
                petty_rows.append(
                    PettyCashClaim(
                        employee=user,
                        request_date=claim_day,
                        purpose="Benchmark petty cash",
                        amount=Decimal("15.00"),
                        description="Benchmark petty cash claim",
                        status=status,
                        submitted_at=now if submitted else None,
                    )
                )
        ExpenseClaim.objects.bulk_create(expense_rows, batch_size=batch_size)
        PettyCashClaim.objects.bulk_create(petty_rows, batch_size=batch_size)

    def _login(self, client, username, role):
        response = client.post(
            "/login/",
            {"username": username, "password": "benchpass123", "role": role},
            follow=True,
        )
        if response.status_code != 200:
            raise RuntimeError(f"Login failed for {username} ({role}).")
        if not response.wsgi_request.user.is_authenticated:
            raise RuntimeError(f"Authentication failed for {username} ({role}).")

    def _benchmark_get(self, client, path, label):
        start = perf_counter()
        with CaptureQueriesContext(connection) as query_ctx:
            response = client.get(path)
        elapsed_ms = (perf_counter() - start) * 1000
        return {
            "label": label,
            "status": response.status_code,
            "ms": elapsed_ms,
            "queries": len(query_ctx),
            "bytes": len(response.content),
        }
