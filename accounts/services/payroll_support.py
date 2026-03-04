from datetime import date
from decimal import Decimal

from django.db.utils import OperationalError, ProgrammingError

from accounts.models import Site, SiteAssignmentHistory
from overtime.models import AttendanceRecord


def payroll_period_for(reference_day):
    if reference_day.day >= 21:
        start = reference_day.replace(day=21)
        if start.month == 12:
            end = date(start.year + 1, 1, 20)
        else:
            end = date(start.year, start.month + 1, 20)
        return start, end

    end = reference_day.replace(day=20)
    if end.month == 1:
        start = date(end.year - 1, 12, 21)
    else:
        start = date(end.year, end.month - 1, 21)
    return start, end


def current_site_transport_details(employee):
    site_name = getattr(employee.profile, "current_site", "") or ""
    if not site_name:
        return "-", Decimal("0.00")
    try:
        site = Site.objects.filter(name=site_name).only("state", "daily_transport_rate").first()
    except (OperationalError, ProgrammingError):
        return "-", Decimal("0.00")
    if not site:
        return "-", Decimal("0.00")
    return site.state or "-", site.daily_transport_rate or Decimal("0.00")


def _effective_assignment_for_day(assignments, work_date):
    for assignment in assignments:
        if assignment.effective_from <= work_date and (assignment.effective_to is None or assignment.effective_to >= work_date):
            return assignment
    return None


def transport_snapshot_for_period(employee, start_date, end_date, attendance_rows=None):
    if attendance_rows is None:
        try:
            attendance_rows = list(
                AttendanceRecord.objects.filter(
                    employee=employee,
                    work_date__gte=start_date,
                    work_date__lt=end_date,
                ).order_by("work_date")
            )
        except (OperationalError, ProgrammingError):
            attendance_rows = []

    try:
        assignments = list(
            SiteAssignmentHistory.objects.filter(
                employee=employee,
                effective_from__lte=end_date,
            ).order_by("-effective_from", "-id")
        )
    except (OperationalError, ProgrammingError):
        assignments = []

    fallback_state, fallback_rate = current_site_transport_details(employee)
    present_days = 0
    absent_days = 0
    transport_amount = Decimal("0.00")
    last_assignment = None

    for attendance in attendance_rows:
        if attendance.is_present:
            present_days += 1
            assignment = _effective_assignment_for_day(assignments, attendance.work_date)
            if assignment is not None:
                transport_amount += assignment.daily_transport_rate or Decimal("0.00")
                last_assignment = assignment
            else:
                transport_amount += fallback_rate
        else:
            absent_days += 1

    if last_assignment is None and assignments:
        last_assignment = assignments[0]

    site_state = getattr(last_assignment, "state", "") or fallback_state or "-"
    daily_transport_rate = getattr(last_assignment, "daily_transport_rate", fallback_rate) or fallback_rate

    return {
        "attendance_rows": attendance_rows,
        "present_days": present_days,
        "absent_days": absent_days,
        "transport_amount": transport_amount.quantize(Decimal("0.01")),
        "site_state": site_state,
        "daily_transport_rate": daily_transport_rate.quantize(Decimal("0.01")),
    }
