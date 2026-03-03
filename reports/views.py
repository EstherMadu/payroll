import csv
import io
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from urllib.parse import quote_plus

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Sum
from django.db.utils import OperationalError, ProgrammingError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from accounts.models import Department, EmployeeRole, Site
from accounts.permissions import role_required
from accounts.services.employee_csv_importer import EmployeeCsvImporter
from claims.models import ClaimApprovalLog, ClaimStatus, ExpenseClaim, PettyCashClaim
from overtime.models import OvertimeEntry
from reports.forms import EmployeeCsvImportForm, PayrollDeductionForm
from reports.models import PayrollDeduction

User = get_user_model()

APPROVED_OVERTIME_STATUSES = [OvertimeEntry.Status.HR_APPROVED, OvertimeEntry.Status.PAID]
APPROVED_CLAIM_STATUSES = [ClaimStatus.HR_APPROVED, ClaimStatus.PAID]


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


def _employee_base_queryset(department=None):
    qs = (
        User.objects.filter(profile__role=EmployeeRole.EMPLOYEE)
        .select_related("profile", "profile__manager")
        .order_by("profile__department", "first_name", "last_name", "username")
    )
    if department:
        qs = qs.filter(profile__department=department)
    return qs


def _build_payroll_rows(year, month, department=None):
    start_date, end_date = _month_range(year, month)
    employees = list(_employee_base_queryset(department=department))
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
            "staff_id_number": employee.profile.staff_id_number or employee.profile.id_card_number or "-",
            "department": employee.profile.department or "Unassigned",
            "current_site": employee.profile.current_site or "-",
            "manager_name": manager_name,
            "basic_salary": employee.profile.basic_salary or Decimal("0.00"),
            "overtime_hours": Decimal("0.00"),
            "overtime_amount": Decimal("0.00"),
            "expense_amount": Decimal("0.00"),
            "petty_cash_amount": Decimal("0.00"),
            "additions_total": Decimal("0.00"),
            "deductions_total": Decimal("0.00"),
            "gross_pay": Decimal("0.00"),
            "net_payable": Decimal("0.00"),
        }
        rows.append(row)
        row_map[employee.id] = row

    if employee_ids:
        overtime_qs = OvertimeEntry.objects.filter(
            employee_id__in=employee_ids,
            work_date__gte=start_date,
            work_date__lt=end_date,
            status__in=APPROVED_OVERTIME_STATUSES,
        )
        for item in overtime_qs.values("employee_id").annotate(hours=Sum("calculated_hours"), amount=Sum("total_amount")):
            row_map[item["employee_id"]]["overtime_hours"] = item["hours"] or Decimal("0.00")
            row_map[item["employee_id"]]["overtime_amount"] = item["amount"] or Decimal("0.00")

        expense_qs = ExpenseClaim.objects.filter(
            employee_id__in=employee_ids,
            date__gte=start_date,
            date__lt=end_date,
            status__in=APPROVED_CLAIM_STATUSES,
        )
        for item in expense_qs.values("employee_id").annotate(amount=Sum("amount")):
            row_map[item["employee_id"]]["expense_amount"] = item["amount"] or Decimal("0.00")

        petty_qs = PettyCashClaim.objects.filter(
            employee_id__in=employee_ids,
            request_date__gte=start_date,
            request_date__lt=end_date,
            status__in=APPROVED_CLAIM_STATUSES,
        )
        for item in petty_qs.values("employee_id").annotate(amount=Sum("amount")):
            row_map[item["employee_id"]]["petty_cash_amount"] = item["amount"] or Decimal("0.00")

        deduction_qs = PayrollDeduction.objects.filter(employee_id__in=employee_ids, year=year, month=month)
        for item in deduction_qs.values("employee_id").annotate(amount=Sum("amount")):
            row_map[item["employee_id"]]["deductions_total"] = item["amount"] or Decimal("0.00")

    for row in rows:
        row["additions_total"] = row["overtime_amount"] + row["expense_amount"] + row["petty_cash_amount"]
        row["gross_pay"] = row["basic_salary"] + row["additions_total"]
        row["net_payable"] = row["gross_pay"] - row["deductions_total"]

    rows.sort(key=lambda item: (item["department"], item["employee"]))

    department_map = defaultdict(
        lambda: {
            "department": "",
            "employees_count": 0,
            "managers": set(),
            "basic_total": Decimal("0.00"),
            "additions_total": Decimal("0.00"),
            "deductions_total": Decimal("0.00"),
            "net_total": Decimal("0.00"),
        }
    )
    totals = {
        "employees_count": len(rows),
        "basic_total": Decimal("0.00"),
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
        card["additions_total"] += row["additions_total"]
        card["deductions_total"] += row["deductions_total"]
        card["net_total"] += row["net_payable"]

        totals["basic_total"] += row["basic_salary"]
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
        "additions_total": Decimal("0.00"),
        "deductions_total": Decimal("0.00"),
        "net_total": Decimal("0.00"),
    }
    for row in rows:
        totals["basic_total"] += row["basic_salary"]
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
    overtime_list = list(overtime_qs)
    expense_qs = ExpenseClaim.objects.filter(employee=employee, date__gte=start_date, date__lt=end_date).order_by("-date")
    petty_qs = PettyCashClaim.objects.filter(employee=employee, request_date__gte=start_date, request_date__lt=end_date).order_by("-request_date")
    deductions = PayrollDeduction.objects.filter(employee=employee, year=year, month=month).order_by("-created_at")
    expense_list = list(expense_qs)
    petty_list = list(petty_qs)

    expense_manager_logs = {}
    petty_manager_logs = {}
    claim_logs = (
        ClaimApprovalLog.objects.filter(
            Q(claim_type=ClaimApprovalLog.ClaimType.EXPENSE, claim_id__in=[item.id for item in expense_list])
            | Q(claim_type=ClaimApprovalLog.ClaimType.PETTY_CASH, claim_id__in=[item.id for item in petty_list]),
            action__in=[ClaimApprovalLog.Action.MANAGER_APPROVED, ClaimApprovalLog.Action.MANAGER_REJECTED],
        )
        .select_related("actor")
        .order_by("claim_type", "claim_id", "-timestamp")
    )
    for log in claim_logs:
        if log.claim_type == ClaimApprovalLog.ClaimType.EXPENSE:
            expense_manager_logs.setdefault(log.claim_id, log)
        else:
            petty_manager_logs.setdefault(log.claim_id, log)

    approved_overtime_totals = overtime_qs.filter(status__in=APPROVED_OVERTIME_STATUSES).aggregate(
        hours=Sum("calculated_hours"),
        amount=Sum("total_amount"),
    )
    manager_approved_overtime = overtime_qs.filter(
        status__in=[
            OvertimeEntry.Status.MANAGER_APPROVED,
            OvertimeEntry.Status.HR_APPROVED,
            OvertimeEntry.Status.HR_REJECTED,
            OvertimeEntry.Status.PAID,
        ]
    ).aggregate(hours=Sum("calculated_hours"))
    hr_contested_overtime = overtime_qs.filter(status=OvertimeEntry.Status.HR_REJECTED).aggregate(hours=Sum("calculated_hours"))
    pending_hr_overtime = overtime_qs.filter(status=OvertimeEntry.Status.MANAGER_APPROVED).aggregate(hours=Sum("calculated_hours"))
    approved_expense_total = expense_qs.filter(status__in=APPROVED_CLAIM_STATUSES).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    approved_petty_total = petty_qs.filter(status__in=APPROVED_CLAIM_STATUSES).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    deductions_total = deductions.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")

    basic_salary = employee.profile.basic_salary or Decimal("0.00")
    additions_total = (approved_overtime_totals["amount"] or Decimal("0.00")) + approved_expense_total + approved_petty_total
    gross_pay = basic_salary + additions_total
    net_payable = gross_pay - deductions_total

    return {
        "summary": {
            "basic_salary": basic_salary,
            "manager_approved_overtime_hours": manager_approved_overtime["hours"] or Decimal("0.00"),
            "approved_overtime_hours": approved_overtime_totals["hours"] or Decimal("0.00"),
            "approved_overtime_amount": approved_overtime_totals["amount"] or Decimal("0.00"),
            "pending_hr_overtime_hours": pending_hr_overtime["hours"] or Decimal("0.00"),
            "contested_overtime_hours": hr_contested_overtime["hours"] or Decimal("0.00"),
            "approved_expense_amount": approved_expense_total,
            "approved_petty_cash_amount": approved_petty_total,
            "additions_total": additions_total,
            "deductions_total": deductions_total,
            "gross_pay": gross_pay,
            "net_payable": net_payable,
        },
        "overtime_rows": overtime_list,
        "expense_rows": [
            {
                "claim": item,
                "manager_log": expense_manager_logs.get(item.id),
            }
            for item in expense_list
        ],
        "petty_rows": [
            {
                "claim": item,
                "manager_log": petty_manager_logs.get(item.id),
            }
            for item in petty_list
        ],
        "deductions": deductions,
        "period_start": start_date,
        "period_end": end_date - timedelta(days=1),
    }


@login_required
@role_required(EmployeeRole.HR)
def monthly_summary(request):
    year, month = _safe_period(request)
    department = (request.GET.get("department") or "").strip()
    department = department or None
    q = (request.GET.get("q") or "").strip()

    payroll = _build_payroll_rows(year, month, department=None)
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
            User.objects.filter(profile__role=EmployeeRole.EMPLOYEE)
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
            "q": q,
        },
    )


@login_required
@role_required(EmployeeRole.HR)
def payroll_employee_detail(request, employee_id):
    year, month = _safe_period(request)
    employee = get_object_or_404(User.objects.select_related("profile", "profile__manager"), pk=employee_id, profile__role=EmployeeRole.EMPLOYEE)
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
    department = (request.GET.get("department") or "").strip()
    department = department or None
    q = (request.GET.get("q") or "").strip()
    rows = _build_payroll_rows(year, month, department=department)["rows"]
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
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="payroll_{year}_{month:02d}{department_suffix}.csv"'
    writer = csv.writer(response)
    writer.writerow(["Payroll Month", f"{year}-{month:02d}"])
    writer.writerow(["Payroll Period Start", _month_range(year, month)[0]])
    writer.writerow(["Payroll Period End", _month_range(year, month)[1] - timedelta(days=1)])
    writer.writerow([])

    section_header = [
        "Staff ID",
        "Employee",
        "Department",
        "Site",
        "Manager",
        "Full Salary Expectation",
        "Approved Overtime Hours",
        "Approved Overtime Amount",
        "Approved Expense Claims",
        "Approved Petty Cash Claims",
        "Total Additions",
        "Deductions",
        "Net Payable",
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
                    row["department"],
                    row["current_site"],
                    row["manager_name"],
                    row["basic_salary"],
                    row["overtime_hours"],
                    row["overtime_amount"],
                    row["expense_amount"],
                    row["petty_cash_amount"],
                    row["additions_total"],
                    row["deductions_total"],
                    row["net_payable"],
                ]
            )
        writer.writerow(
            [
                "",
                "Department Total",
                department_name,
                "",
                "",
                sum((row["basic_salary"] for row in department_rows), Decimal("0.00")),
                sum((row["overtime_hours"] for row in department_rows), Decimal("0.00")),
                sum((row["overtime_amount"] for row in department_rows), Decimal("0.00")),
                sum((row["expense_amount"] for row in department_rows), Decimal("0.00")),
                sum((row["petty_cash_amount"] for row in department_rows), Decimal("0.00")),
                sum((row["additions_total"] for row in department_rows), Decimal("0.00")),
                sum((row["deductions_total"] for row in department_rows), Decimal("0.00")),
                sum((row["net_payable"] for row in department_rows), Decimal("0.00")),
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
    writer.writerow(["Site Name", "Display Label", "Active"])
    for site in Site.objects.order_by("name"):
        writer.writerow([site.name, site.display_name, "Yes" if site.is_active else "No"])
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
