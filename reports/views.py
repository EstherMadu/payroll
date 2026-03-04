import csv
import io
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from urllib.parse import quote_plus

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.db.utils import OperationalError, ProgrammingError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from accounts.models import Department, EmployeeRole, Site, SiteAssignmentHistory
from accounts.permissions import role_required
from accounts.services.employee_csv_importer import EmployeeCsvImporter
from overtime.models import AttendanceRecord, OvertimeEntry
from reports.forms import EmployeeCsvImportForm, PayrollDeductionForm
from reports.models import PayrollDeduction

User = get_user_model()

APPROVED_OVERTIME_STATUSES = [
    OvertimeEntry.Status.MANAGER_APPROVED,
    OvertimeEntry.Status.HR_APPROVED,
    OvertimeEntry.Status.PAID,
]
PAYROLL_ROLE_CHOICES = [
    ("ALL", "Employees + HR"),
    (EmployeeRole.EMPLOYEE, "Employees"),
    (EmployeeRole.HR, "HR"),
]


def _month_range(year, month):
    # Reports use the payroll cycle: previous month 21st through selected month 20th.
    if month == 1:
        start = timezone.datetime(year=year - 1, month=12, day=21).date()
    else:
        start = timezone.datetime(year=year, month=month - 1, day=21).date()
    end = timezone.datetime(year=year, month=month, day=21).date()
    return start, end


def _safe_period(request):
    today = timezone.localdate()
    try:
        year = int(request.GET.get("year", today.year))
    except (TypeError, ValueError):
        year = today.year
    try:
        month = int(request.GET.get("month", today.month))
    except (TypeError, ValueError):
        month = today.month
    month = max(1, min(12, month))
    return year, month


def _safe_role_filter(request):
    role_filter = (request.GET.get("staff_role") or "ALL").strip().upper()
    if role_filter not in {"ALL", EmployeeRole.EMPLOYEE, EmployeeRole.HR}:
        return "ALL"
    return role_filter


def _payroll_roles(role_filter="ALL"):
    if role_filter in {EmployeeRole.EMPLOYEE, EmployeeRole.HR}:
        return [role_filter]
    return [EmployeeRole.EMPLOYEE, EmployeeRole.HR]


def _employee_base_queryset(department=None, role_filter="ALL"):
    qs = (
        User.objects.filter(profile__role__in=_payroll_roles(role_filter))
        .select_related("profile", "profile__manager")
        .order_by("profile__department", "profile__role", "first_name", "last_name", "username")
    )
    if department:
        qs = qs.filter(profile__department=department)
    return qs


def _site_lookup_for_rows(rows):
    site_names = {row["current_site"] for row in rows if row["current_site"] and row["current_site"] != "-"}
    try:
        return {
            site.name: site
            for site in Site.objects.filter(name__in=site_names).only("name", "state", "daily_transport_rate")
        }
    except (OperationalError, ProgrammingError):
        return {}


def _effective_assignment_for_day(assignments, work_date):
    for assignment in assignments:
        if assignment.effective_from <= work_date and (assignment.effective_to is None or assignment.effective_to >= work_date):
            return assignment
    return None


def _transport_snapshot_for_period(employee, start_date, end_date, attendance_rows, assignments=None, fallback_site=None):
    if assignments is None:
        try:
            assignments = list(
                SiteAssignmentHistory.objects.filter(
                    employee=employee,
                    effective_from__lte=end_date - timedelta(days=1),
                ).order_by("-effective_from", "-id")
            )
        except (OperationalError, ProgrammingError):
            assignments = []

    if assignments is None:
        assignments = []

    if fallback_site is None and not assignments:
        current_site = (employee.profile.current_site or "").strip()
        if current_site:
            try:
                fallback_site = Site.objects.filter(name=current_site).only("name", "state", "daily_transport_rate").first()
            except (OperationalError, ProgrammingError):
                fallback_site = None

    present_days = 0
    absent_days = 0
    transport_amount = Decimal("0.00")
    last_assignment = None
    for attendance in attendance_rows:
        if attendance.is_present:
            present_days += 1
            assignment = _effective_assignment_for_day(assignments, attendance.work_date)
            if assignment is None and fallback_site:
                transport_amount += fallback_site.daily_transport_rate or Decimal("0.00")
                last_assignment = fallback_site
            elif assignment is not None:
                transport_amount += assignment.daily_transport_rate or Decimal("0.00")
                last_assignment = assignment
        else:
            absent_days += 1

    if last_assignment is None and assignments:
        last_assignment = assignments[0]
    if last_assignment is None and fallback_site:
        last_assignment = fallback_site

    site_state = getattr(last_assignment, "state", "") or "-"
    daily_transport_rate = getattr(last_assignment, "daily_transport_rate", Decimal("0.00")) or Decimal("0.00")

    return {
        "present_days": present_days,
        "absent_days": absent_days,
        "transport_amount": transport_amount.quantize(Decimal("0.01")),
        "site_state": site_state,
        "daily_transport_rate": daily_transport_rate.quantize(Decimal("0.01")),
    }


def _build_payroll_rows(year, month, department=None, role_filter="ALL"):
    start_date, end_date = _month_range(year, month)
    employees = list(_employee_base_queryset(department=department, role_filter=role_filter))
    employee_ids = [employee.id for employee in employees]

    rows = []
    row_map = {}
    for employee in employees:
        manager = employee.profile.manager
        manager_name = "-"
        if manager:
            manager_name = manager.get_full_name().strip() or manager.username

        full_name = employee.get_full_name().strip() or employee.username
        row = {
            "employee_id": employee.id,
            "employee": full_name,
            "role": employee.profile.get_role_display(),
            "staff_id_number": employee.profile.staff_id_number or employee.profile.id_card_number or "-",
            "department": employee.profile.department or "Unassigned",
            "current_site": employee.profile.current_site or "-",
            "site_state": "-",
            "manager_name": manager_name,
            "basic_salary": employee.profile.basic_salary or Decimal("0.00"),
            "daily_transport_rate": Decimal("0.00"),
            "present_days": 0,
            "absent_days": 0,
            "transport_amount": Decimal("0.00"),
            "overtime_hours": Decimal("0.00"),
            "overtime_amount": Decimal("0.00"),
            "additions_total": Decimal("0.00"),
            "deductions_total": Decimal("0.00"),
            "gross_pay": Decimal("0.00"),
            "net_payable": Decimal("0.00"),
        }
        rows.append(row)
        row_map[employee.id] = row

    site_lookup = _site_lookup_for_rows(rows)
    for row in rows:
        site = site_lookup.get(row["current_site"])
        if not site:
            continue
        row["site_state"] = site.state or "-"
        row["daily_transport_rate"] = site.daily_transport_rate or Decimal("0.00")

    attendance_rows_by_employee = defaultdict(list)
    assignments_by_employee = defaultdict(list)
    if employee_ids:
        attendance_qs = AttendanceRecord.objects.filter(
            employee_id__in=employee_ids,
            work_date__gte=start_date,
            work_date__lt=end_date,
        ).order_by("work_date")
        for attendance in attendance_qs:
            attendance_rows_by_employee[attendance.employee_id].append(attendance)

        overtime_qs = OvertimeEntry.objects.filter(
            employee_id__in=employee_ids,
            work_date__gte=start_date,
            work_date__lt=end_date,
            status__in=APPROVED_OVERTIME_STATUSES,
        )
        for item in overtime_qs.values("employee_id").annotate(hours=Sum("manager_final_hours"), amount=Sum("total_amount")):
            row_map[item["employee_id"]]["overtime_hours"] = item["hours"] or Decimal("0.00")
            row_map[item["employee_id"]]["overtime_amount"] = item["amount"] or Decimal("0.00")

        deduction_qs = PayrollDeduction.objects.filter(employee_id__in=employee_ids, year=year, month=month)
        for item in deduction_qs.values("employee_id").annotate(amount=Sum("amount")):
            row_map[item["employee_id"]]["deductions_total"] = item["amount"] or Decimal("0.00")

        try:
            assignment_qs = SiteAssignmentHistory.objects.filter(
                employee_id__in=employee_ids,
                effective_from__lte=end_date - timedelta(days=1),
            ).order_by("employee_id", "-effective_from", "-id")
            for assignment in assignment_qs:
                assignments_by_employee[assignment.employee_id].append(assignment)
        except (OperationalError, ProgrammingError):
            assignments_by_employee = defaultdict(list)

    for employee in employees:
        row = row_map[employee.id]
        fallback_site = site_lookup.get(row["current_site"])
        transport_snapshot = _transport_snapshot_for_period(
            employee,
            start_date,
            end_date,
            attendance_rows_by_employee.get(employee.id, []),
            assignments=assignments_by_employee.get(employee.id, []),
            fallback_site=fallback_site,
        )
        row["present_days"] = transport_snapshot["present_days"]
        row["absent_days"] = transport_snapshot["absent_days"]
        row["transport_amount"] = transport_snapshot["transport_amount"]
        if row["site_state"] == "-" and transport_snapshot["site_state"] != "-":
            row["site_state"] = transport_snapshot["site_state"]
        if row["daily_transport_rate"] == Decimal("0.00") and transport_snapshot["daily_transport_rate"] != Decimal("0.00"):
            row["daily_transport_rate"] = transport_snapshot["daily_transport_rate"]
        row["additions_total"] = row["overtime_amount"] + row["transport_amount"]
        row["gross_pay"] = row["basic_salary"] + row["additions_total"]
        row["net_payable"] = row["gross_pay"] - row["deductions_total"]

    rows.sort(key=lambda item: (item["department"], item["employee"]))

    department_map = defaultdict(
        lambda: {
            "department": "",
            "employees_count": 0,
            "managers": set(),
            "basic_total": Decimal("0.00"),
            "transport_total": Decimal("0.00"),
            "present_days_total": 0,
            "absent_days_total": 0,
            "additions_total": Decimal("0.00"),
            "deductions_total": Decimal("0.00"),
            "net_total": Decimal("0.00"),
        }
    )
    totals = {
        "employees_count": len(rows),
        "basic_total": Decimal("0.00"),
        "transport_total": Decimal("0.00"),
        "present_days_total": 0,
        "absent_days_total": 0,
        "additions_total": Decimal("0.00"),
        "deductions_total": Decimal("0.00"),
        "net_total": Decimal("0.00"),
    }

    for row in rows:
        department = row["department"] or "Unassigned"
        card = department_map[department]
        card["department"] = department
        card["employees_count"] += 1
        if row["manager_name"] and row["manager_name"] != "-":
            card["managers"].add(row["manager_name"])
        card["basic_total"] += row["basic_salary"]
        card["transport_total"] += row["transport_amount"]
        card["present_days_total"] += row["present_days"]
        card["absent_days_total"] += row["absent_days"]
        card["additions_total"] += row["additions_total"]
        card["deductions_total"] += row["deductions_total"]
        card["net_total"] += row["net_payable"]

        totals["basic_total"] += row["basic_salary"]
        totals["transport_total"] += row["transport_amount"]
        totals["present_days_total"] += row["present_days"]
        totals["absent_days_total"] += row["absent_days"]
        totals["additions_total"] += row["additions_total"]
        totals["deductions_total"] += row["deductions_total"]
        totals["net_total"] += row["net_payable"]

    department_cards = []
    for department in sorted(department_map):
        card = department_map[department]
        card["managers_count"] = len(card["managers"])
        card["managers"] = sorted(card["managers"])
        department_cards.append(card)

    return {
        "rows": rows,
        "department_cards": department_cards,
        "totals": totals,
    }


def _totals_for_rows(rows):
    totals = {
        "employees_count": len(rows),
        "basic_total": Decimal("0.00"),
        "transport_total": Decimal("0.00"),
        "present_days_total": 0,
        "absent_days_total": 0,
        "additions_total": Decimal("0.00"),
        "deductions_total": Decimal("0.00"),
        "net_total": Decimal("0.00"),
    }
    for row in rows:
        totals["basic_total"] += row["basic_salary"]
        totals["transport_total"] += row["transport_amount"]
        totals["present_days_total"] += row["present_days"]
        totals["absent_days_total"] += row["absent_days"]
        totals["additions_total"] += row["additions_total"]
        totals["deductions_total"] += row["deductions_total"]
        totals["net_total"] += row["net_payable"]
    return totals


def _build_employee_detail(employee, year, month):
    start_date, end_date = _month_range(year, month)
    overtime_qs = (
        OvertimeEntry.objects.filter(employee=employee, work_date__gte=start_date, work_date__lt=end_date)
        .order_by("-work_date", "-created_at")
    )
    attendance_qs = AttendanceRecord.objects.filter(employee=employee, work_date__gte=start_date, work_date__lt=end_date).order_by("-work_date")
    overtime_list = list(overtime_qs)
    attendance_list = list(attendance_qs)
    deductions = PayrollDeduction.objects.filter(employee=employee, year=year, month=month).order_by("-created_at")

    approved_overtime_totals = overtime_qs.filter(status__in=APPROVED_OVERTIME_STATUSES).aggregate(
        hours=Sum("manager_final_hours"),
        amount=Sum("total_amount"),
    )
    manager_approved_overtime = overtime_qs.filter(
        status__in=[
            OvertimeEntry.Status.MANAGER_APPROVED,
            OvertimeEntry.Status.HR_APPROVED,
            OvertimeEntry.Status.HR_REJECTED,
            OvertimeEntry.Status.PAID,
        ]
    ).aggregate(hours=Sum("manager_final_hours"))
    hr_contested_overtime = overtime_qs.filter(status=OvertimeEntry.Status.HR_REJECTED).aggregate(hours=Sum("manager_final_hours"))
    transport_snapshot = _transport_snapshot_for_period(employee, start_date, end_date, attendance_list)
    deductions_total = deductions.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

    basic_salary = employee.profile.basic_salary or Decimal("0.00")
    additions_total = (
        (approved_overtime_totals["amount"] or Decimal("0.00"))
        + transport_snapshot["transport_amount"]
    )
    gross_pay = basic_salary + additions_total
    net_payable = gross_pay - deductions_total

    return {
        "summary": {
            "basic_salary": basic_salary,
            "site_state": transport_snapshot["site_state"],
            "daily_transport_rate": transport_snapshot["daily_transport_rate"],
            "present_days": transport_snapshot["present_days"],
            "absent_days": transport_snapshot["absent_days"],
            "transport_amount": transport_snapshot["transport_amount"],
            "manager_approved_overtime_hours": manager_approved_overtime["hours"] or Decimal("0.00"),
            "approved_overtime_hours": approved_overtime_totals["hours"] or Decimal("0.00"),
            "approved_overtime_amount": approved_overtime_totals["amount"] or Decimal("0.00"),
            "contested_overtime_hours": hr_contested_overtime["hours"] or Decimal("0.00"),
            "additions_total": additions_total,
            "deductions_total": deductions_total,
            "gross_pay": gross_pay,
            "net_payable": net_payable,
        },
        "attendance_rows": attendance_list,
        "overtime_rows": overtime_list,
        "deductions": deductions,
        "period_start": start_date,
        "period_end": end_date - timedelta(days=1),
    }


@login_required
@role_required(EmployeeRole.HR)
def monthly_summary(request):
    year, month = _safe_period(request)
    staff_role = _safe_role_filter(request)
    department = (request.GET.get("department") or "").strip()
    department = department or None
    q = (request.GET.get("q") or "").strip()

    payroll = _build_payroll_rows(year, month, department=None, role_filter=staff_role)
    rows = payroll["rows"]
    if department:
        rows = [row for row in rows if row["department"] == department]
    if q:
        q_lower = q.lower()
        rows = [
            row
            for row in rows
            if q_lower in (row["employee"] or "").lower()
            or q_lower in (row["staff_id_number"] or "").lower()
            or q_lower in (row["manager_name"] or "").lower()
        ]
    totals = _totals_for_rows(rows) if (department or q) else payroll["totals"]
    try:
        available_departments = list(Department.objects.filter(is_active=True).values_list("name", flat=True).order_by("name"))
    except (OperationalError, ProgrammingError):
        available_departments = list(
            User.objects.filter(profile__role__in=_payroll_roles(staff_role))
            .values_list("profile__department", flat=True)
            .distinct()
            .order_by("profile__department")
        )

    return render(
        request,
        "reports/monthly_summary.html",
        {
            "rows": rows,
            "department_cards": payroll["department_cards"],
            "totals": totals,
            "year": year,
            "month": month,
            "departments": [department_name for department_name in available_departments if department_name],
            "selected_department": department or "",
            "staff_role": staff_role,
            "staff_role_choices": PAYROLL_ROLE_CHOICES,
            "q": q,
        },
    )


@login_required
@role_required(EmployeeRole.HR)
def payroll_employee_detail(request, employee_id):
    year, month = _safe_period(request)
    employee = get_object_or_404(
        User.objects.select_related("profile", "profile__manager"),
        pk=employee_id,
        profile__role__in=_payroll_roles("ALL"),
    )
    detail = _build_employee_detail(employee, year, month)
    manager = employee.profile.manager
    manager_name = manager.get_full_name().strip() or manager.username if manager else "-"
    back_to = request.GET.get("next") or f'{reverse("reports:monthly_summary")}?year={year}&month={month}'
    deduction_url = (
        f'{reverse("reports:deduction_create")}?employee={employee.id}&year={year}&month={month}'
        f"&next={quote_plus(back_to)}"
    )

    return render(
        request,
        "reports/payroll_employee_detail.html",
        {
            "employee_record": employee,
            "manager_name": manager_name,
            "year": year,
            "month": month,
            "back_to": back_to,
            "deduction_url": deduction_url,
            **detail,
        },
    )


@login_required
@role_required(EmployeeRole.HR)
def payroll_deduction_create(request):
    current_year, current_month = _safe_period(request)
    initial = {
        "year": request.GET.get("year") or current_year,
        "month": request.GET.get("month") or current_month,
    }
    employee_id = request.GET.get("employee")
    if employee_id:
        initial["employee"] = employee_id

    form = PayrollDeductionForm(request.POST or None, initial=initial)
    next_url = request.POST.get("next") or request.GET.get("next", "")

    if request.method == "POST" and form.is_valid():
        deduction = form.save(commit=False)
        deduction.created_by = request.user
        deduction.save()
        messages.success(request, "Payroll deduction saved.")
        if next_url and next_url.startswith("/"):
            return redirect(next_url)
        return redirect(f'{reverse("reports:monthly_summary")}?year={deduction.year}&month={deduction.month}')

    return render(
        request,
        "reports/deduction_form.html",
        {
            "form": form,
            "next_url": next_url,
        },
    )


@login_required
@role_required(EmployeeRole.HR)
def export_payroll_csv(request):
    year, month = _safe_period(request)
    staff_role = _safe_role_filter(request)
    department = (request.GET.get("department") or "").strip()
    department = department or None
    q = (request.GET.get("q") or "").strip()
    rows = _build_payroll_rows(year, month, department=department, role_filter=staff_role)["rows"]
    if q:
        q_lower = q.lower()
        rows = [
            row
            for row in rows
            if q_lower in (row["employee"] or "").lower()
            or q_lower in (row["staff_id_number"] or "").lower()
            or q_lower in (row["manager_name"] or "").lower()
        ]
    rows = sorted(rows, key=lambda item: ((item["department"] or "Unassigned"), (item["employee"] or "")))

    department_suffix = f"_{department.replace(' ', '_')}" if department else ""
    role_suffix = f"_{staff_role.lower()}" if staff_role != "ALL" else "_all_staff"
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="payroll_{year}_{month:02d}{role_suffix}{department_suffix}.csv"'
    writer = csv.writer(response)
    writer.writerow(["Payroll Month", f"{year}-{month:02d}"])
    writer.writerow(["Payroll Period Start", _month_range(year, month)[0]])
    writer.writerow(["Payroll Period End", _month_range(year, month)[1] - timedelta(days=1)])
    writer.writerow([])

    section_header = [
        "Staff ID",
        "Employee",
        "Role",
        "Department",
        "Site",
        "State",
        "Manager",
        "Daily Transport Rate",
        "Present Days",
        "Absent Days",
        "Transport Amount",
        "Approved Overtime Hours",
    ]

    grouped_rows = defaultdict(list)
    for row in rows:
        grouped_rows[row["department"] or "Unassigned"].append(row)

    for department_name in sorted(grouped_rows):
        department_rows = grouped_rows[department_name]
        writer.writerow(["Department", department_name])
        writer.writerow(section_header)
        for row in department_rows:
            writer.writerow(
                [
                    row["staff_id_number"],
                    row["employee"],
                    row["role"],
                    row["department"],
                    row["current_site"],
                    row["site_state"],
                    row["manager_name"],
                    row["daily_transport_rate"],
                    row["present_days"],
                    row["absent_days"],
                    row["transport_amount"],
                    row["overtime_hours"],
                ]
            )
        writer.writerow(
            [
                "",
                "Department Total",
                "",
                "",
                department_name,
                "",
                "",
                "",
                sum((row["present_days"] for row in department_rows), 0),
                sum((row["absent_days"] for row in department_rows), 0),
                sum((row["transport_amount"] for row in department_rows), Decimal("0.00")),
                sum((row["overtime_hours"] for row in department_rows), Decimal("0.00")),
            ]
        )
        writer.writerow([])
    return response


@login_required
@role_required(EmployeeRole.HR)
def export_site_list_csv(request):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="approved_site_list.csv"'
    writer = csv.writer(response)
    writer.writerow(["Site Name", "Display Label", "State", "Daily Transport Rate", "Active"])
    for site in Site.objects.order_by("name"):
        writer.writerow([site.name, site.display_name, site.state, site.daily_transport_rate, "Yes" if site.is_active else "No"])
    return response


@login_required
@role_required(EmployeeRole.HR)
def export_department_list_csv(request):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="approved_department_list.csv"'
    writer = csv.writer(response)
    writer.writerow(["Department", "Active"])
    for department in Department.objects.order_by("name"):
        writer.writerow([department.name, "Yes" if department.is_active else "No"])
    return response


@login_required
@role_required(EmployeeRole.HR)
def employee_import_view(request):
    form = EmployeeCsvImportForm(request.POST or None, request.FILES or None)
    result = None

    if request.method == "POST" and form.is_valid():
        uploaded = form.cleaned_data["csv_file"]
        default_password = form.cleaned_data["default_password"] or "Welcome123!"
        update_existing = form.cleaned_data["update_existing"]
        dry_run = form.cleaned_data["dry_run"]

        try:
            content = uploaded.read().decode("utf-8-sig")
            rows = list(csv.DictReader(io.StringIO(content)))
        except UnicodeDecodeError:
            messages.error(request, "CSV file must be UTF-8 encoded.")
            return redirect("reports:employee_import")

        if not rows:
            messages.error(request, "CSV file is empty.")
            return redirect("reports:employee_import")

        result = EmployeeCsvImporter().import_rows(
            rows=rows,
            default_password=default_password,
            update_existing=update_existing,
            dry_run=dry_run,
            allowed_roles={EmployeeRole.EMPLOYEE, EmployeeRole.MANAGER},
        )
        if result["errors"]:
            messages.warning(
                request,
                f"Import completed with {len(result['errors'])} error(s). Review details below.",
            )
        else:
            messages.success(
                request,
                f"Import successful. created={result['created']}, updated={result['updated']}, skipped={result['skipped']}.",
            )
        if dry_run:
            messages.info(request, "Dry run was enabled. No records were saved.")

    return render(
        request,
        "reports/employee_import.html",
        {
            "form": form,
            "result": result,
            "expected_columns": [
                "staff_id_number",
                "first_name",
                "last_name",
                "department",
                "role (EMPLOYEE or MANAGER)",
                "manager_staff_id",
                "username",
                "email",
                "phone_number",
                "job_title",
                "date_joined_company",
                "is_active_employee",
                "full_salary_expectation",
                "current_site",
                "site_status",
                "site_transfer_notes",
                "residential_address",
                "next_of_kin_name",
                "next_of_kin_phone",
            ],
        },
    )
