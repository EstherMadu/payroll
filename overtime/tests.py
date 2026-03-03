from datetime import date, time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import EmployeeRole
from overtime.models import OvertimeEntry, OvertimeRate, OvertimeRateStatus, PublicHoliday
from overtime.views import _payroll_period_for

User = get_user_model()


class OvertimeCalculationTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user(username="manager", password="pass123")
        self.employee = User.objects.create_user(username="employee", password="pass123")
        self.manager.profile.role = EmployeeRole.MANAGER
        self.manager.profile.department = "Ops"
        self.manager.profile.save()
        self.employee.profile.role = EmployeeRole.EMPLOYEE
        self.employee.profile.manager = self.manager
        self.employee.profile.department = "Ops"
        self.employee.profile.save()

    def test_weekday_overtime_hours_after_five_pm(self):
        entry = OvertimeEntry.objects.create(
            employee=self.employee,
            work_date=date(2026, 2, 23),
            start_time=time(8, 0),
            end_time=time(19, 0),
            status=OvertimeEntry.Status.SUBMITTED,
        )
        self.assertEqual(entry.fixed_hours, Decimal("1.00"))
        self.assertEqual(entry.additional_hours, Decimal("2.00"))
        self.assertEqual(entry.calculated_hours, Decimal("3.00"))

    def test_weekday_at_five_pm_gets_fixed_one_hour(self):
        entry = OvertimeEntry.objects.create(
            employee=self.employee,
            work_date=date(2026, 2, 24),
            start_time=time(8, 0),
            end_time=time(17, 0),
            status=OvertimeEntry.Status.SUBMITTED,
        )
        self.assertEqual(entry.fixed_hours, Decimal("1.00"))
        self.assertEqual(entry.additional_hours, Decimal("0.00"))
        self.assertEqual(entry.calculated_hours, Decimal("1.00"))

    def test_weekend_always_12_hours(self):
        entry = OvertimeEntry.objects.create(
            employee=self.employee,
            work_date=date(2026, 2, 22),
            start_time=time(8, 0),
            end_time=time(13, 0),
            status=OvertimeEntry.Status.SUBMITTED,
        )
        self.assertEqual(entry.calculated_hours, Decimal("12.00"))

    def test_public_holiday_always_12_hours(self):
        PublicHoliday.objects.create(date=date(2026, 12, 12), name="Jamhuri Day")
        entry = OvertimeEntry.objects.create(
            employee=self.employee,
            work_date=date(2026, 12, 12),
            start_time=time(8, 0),
            end_time=time(9, 0),
            status=OvertimeEntry.Status.SUBMITTED,
        )
        self.assertEqual(entry.calculated_hours, Decimal("12.00"))

    def test_approved_rate_frozen_on_hr_approval(self):
        OvertimeRate.objects.create(
            employee=self.employee,
            proposed_rate=Decimal("10.00"),
            approved_rate=Decimal("10.00"),
            status=OvertimeRateStatus.APPROVED,
            effective_from=date(2026, 1, 1),
            created_by=self.manager,
            approved_by=self.manager,
        )
        entry = OvertimeEntry.objects.create(
            employee=self.employee,
            work_date=date(2026, 2, 23),
            start_time=time(8, 0),
            end_time=time(19, 0),
            status=OvertimeEntry.Status.HR_APPROVED,
        )
        self.assertEqual(entry.approved_rate_used, Decimal("10.00"))
        self.assertEqual(entry.total_amount, Decimal("30.00"))

        OvertimeRate.objects.create(
            employee=self.employee,
            proposed_rate=Decimal("99.00"),
            approved_rate=Decimal("99.00"),
            status=OvertimeRateStatus.APPROVED,
            effective_from=date(2026, 3, 1),
            created_by=self.manager,
            approved_by=self.manager,
        )
        entry.refresh_from_db()
        self.assertEqual(entry.approved_rate_used, Decimal("10.00"))
        self.assertEqual(entry.total_amount, Decimal("30.00"))


class PayrollPeriodTests(TestCase):
    def test_period_starts_21_for_dates_after_or_on_21(self):
        start, end = _payroll_period_for(date(2026, 2, 21))
        self.assertEqual(start, date(2026, 2, 21))
        self.assertEqual(end, date(2026, 3, 20))

    def test_period_starts_previous_month_when_before_21(self):
        start, end = _payroll_period_for(date(2026, 2, 20))
        self.assertEqual(start, date(2026, 1, 21))
        self.assertEqual(end, date(2026, 2, 20))
