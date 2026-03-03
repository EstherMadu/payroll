from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q, Sum, Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from accounts.models import EmployeeRole
from accounts.permissions import is_manager_of, role_required
from overtime.forms import (
    AppealCommentForm,
    ManagerHrActionForm,
    OptionalCommentForm,
    RequiredCommentForm,
    OvertimeEntryForm,
    OvertimeRateProposalForm,
    PublicHolidayForm,
)
from overtime.models import OvertimeApprovalLog, OvertimeEntry, OvertimeRate, OvertimeRateStatus, PublicHoliday

User = get_user_model()

EDITABLE_EMPLOYEE_STATUSES = {
    OvertimeEntry.Status.DRAFT,
    OvertimeEntry.Status.SUBMITTED,
}


def _add_overtime_log(entry, actor, action, comment=""):
    OvertimeApprovalLog.objects.create(
        overtime=entry,
        actor=actor,
        action=action,
        comment=comment or "",
    )


def _team_user_ids(manager):
    return manager.team_members.values_list("user_id", flat=True)


def _payroll_period_for(reference_day):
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


def _week_ranges_for_period(period_start, period_end):
    ranges = []
    cursor = period_start
    while cursor <= period_end:
        week_end = min(cursor + timedelta(days=6), period_end)
        ranges.append((cursor, week_end))
        cursor = week_end + timedelta(days=1)
    return ranges


def _daterange(start_day, end_day):
    total_days = (end_day - start_day).days + 1
    for offset in range(total_days):
        yield start_day + timedelta(days=offset)


def _safe_date(value, fallback):
    if not value:
        return fallback
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return fallback


def _safe_time(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        return None


def _timesheet_redirect(anchor_day, mode, week_index):
    query = urlencode({"anchor": anchor_day.isoformat(), "mode": mode, "week": week_index})
    return f'{reverse("overtime:timesheet")}?{query}'


def _safe_month_year(request):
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


def _month_bounds(year, month):
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1)
    else:
        end = date(year, month + 1, 1)
    return start, end


def _hr_redirect_with_filters(year, month, q):
    query = urlencode({"year": year, "month": month, "q": q or ""})
    return f'{reverse("overtime:list")}?{query}'


def _redirect_to_local(next_url, fallback):
    if next_url and next_url.startswith("/"):
        return redirect(next_url)
    return redirect(fallback)


def _manager_queue_url(anchor_day, queue_mode, week_index=None):
    query = {"anchor": anchor_day.isoformat(), "queue": queue_mode}
    if week_index is not None:
        query["week"] = week_index
    return f'{reverse("overtime:list")}?{urlencode(query)}'


def _hours_worked_display(entry):
    if not entry or not entry.start_time or not entry.end_time:
        return "-"
    start_dt = datetime.combine(entry.work_date, entry.start_time)
    end_dt = datetime.combine(entry.work_date, entry.end_time)
    diff_hours = max((end_dt - start_dt).total_seconds() / 3600, 0)
    return f"{diff_hours:.2f}"


def _build_timesheet_rows(employee, start_day, end_day):
    existing = {
        item.work_date: item
        for item in OvertimeEntry.objects.filter(
            employee=employee,
            work_date__gte=start_day,
            work_date__lte=end_day,
        )
    }
    today = timezone.localdate()
    rows = []
    for day in _daterange(start_day, end_day):
        entry = existing.get(day)
        is_future = day > today
        locked = is_future or bool(entry and entry.status not in EDITABLE_EMPLOYEE_STATUSES)
        if is_future:
            hod_signature = "Not Yet"
        elif entry and entry.status in {OvertimeEntry.Status.MANAGER_APPROVED, OvertimeEntry.Status.HR_APPROVED, OvertimeEntry.Status.PAID}:
            hod_signature = "Approved"
        elif entry and entry.status == OvertimeEntry.Status.MANAGER_REJECTED:
            hod_signature = "Rejected"
        elif entry and entry.status == OvertimeEntry.Status.HR_REJECTED:
            hod_signature = "Contested"
        elif entry and entry.status == OvertimeEntry.Status.APPEALED:
            hod_signature = "Appealed"
        else:
            hod_signature = "-"

        rows.append(
            {
                "date": day,
                "entry": entry,
                "worked": bool(entry),
                "end_time_value": entry.end_time.strftime("%H:%M") if entry and entry.end_time else "",
                "hours_worked_display": _hours_worked_display(entry),
                "overtime_hours": entry.calculated_hours if entry else Decimal("0.00"),
                "reason": entry.reason if entry else "",
                "locked": locked,
                "is_future": is_future,
                "hod_signature": hod_signature,
            }
        )
    return rows


def _timesheet_summary(employee, period_start, period_end):
    entries = list(
        OvertimeEntry.objects.filter(
            employee=employee,
            work_date__gte=period_start,
            work_date__lte=period_end,
            status__in=[
                OvertimeEntry.Status.DRAFT,
                OvertimeEntry.Status.SUBMITTED,
                OvertimeEntry.Status.MANAGER_APPROVED,
                OvertimeEntry.Status.HR_APPROVED,
                OvertimeEntry.Status.PAID,
            ],
        )
    )
    normal = sum((item.calculated_hours for item in entries if item.overtime_type == "WEEKDAY"), Decimal("0.00"))
    saturday = sum(
        (item.calculated_hours for item in entries if item.overtime_type == "WEEKEND" and item.work_date.weekday() == 5),
        Decimal("0.00"),
    )
    sunday = sum(
        (item.calculated_hours for item in entries if item.overtime_type == "WEEKEND" and item.work_date.weekday() == 6),
        Decimal("0.00"),
    )
    holidays = sum((item.calculated_hours for item in entries if item.overtime_type == "HOLIDAY"), Decimal("0.00"))
    total = normal + saturday + sunday + holidays
    rate = OvertimeRate.active_rate_for(employee, period_end) or Decimal("0.00")
    amount = (total * rate).quantize(Decimal("0.01"))
    return {
        "normal": normal.quantize(Decimal("0.01")),
        "saturday": saturday.quantize(Decimal("0.01")),
        "sunday": sunday.quantize(Decimal("0.01")),
        "holidays": holidays.quantize(Decimal("0.01")),
        "total": total.quantize(Decimal("0.01")),
        "rate": rate.quantize(Decimal("0.01")),
        "amount": amount,
    }


def _save_timesheet_rows(request, employee, start_day, end_day, submit=False):
    existing = {
        item.work_date: item
        for item in OvertimeEntry.objects.filter(
            employee=employee,
            work_date__gte=start_day,
            work_date__lte=end_day,
        )
    }
    now = timezone.now()
    today = timezone.localdate()
    saved_count = 0
    submitted_count = 0
    removed_count = 0
    locked_count = 0
    errors = []

    for day in _daterange(start_day, end_day):
        key = day.isoformat()
        worked = request.POST.get(f"presence_{key}", "absent") == "present"
        end_time_raw = (request.POST.get(f"end_time_{key}") or "").strip()
        reason = (request.POST.get(f"reason_{key}") or "").strip()

        entry = existing.get(day)
        if day > today:
            locked_count += 1
            continue
        if entry and entry.status not in EDITABLE_EMPLOYEE_STATUSES:
            locked_count += 1
            continue

        if not worked:
            if entry:
                entry.delete()
                removed_count += 1
            continue

        parsed_end_time = _safe_time(end_time_raw)
        if end_time_raw and parsed_end_time is None:
            errors.append(f"{day}: Invalid end time format.")
            continue

        is_holiday = PublicHoliday.objects.filter(date=day).exists()
        is_weekday = day.weekday() < 5 and not is_holiday
        if submit and is_weekday and parsed_end_time is None:
            errors.append(f"{day}: End time is required for weekday submission.")
            continue

        previous_status = entry.status if entry else None
        if not entry:
            entry = OvertimeEntry(employee=employee, work_date=day)

        entry.end_time = parsed_end_time
        entry.reason = reason
        if submit:
            entry.status = OvertimeEntry.Status.SUBMITTED
            entry.submitted_at = now
        else:
            entry.status = OvertimeEntry.Status.DRAFT

        try:
            entry.full_clean()
        except ValidationError as exc:
            for field_errors in exc.message_dict.values():
                for error in field_errors:
                    errors.append(f"{day}: {error}")
            if not exc.message_dict:
                for error in exc.messages:
                    errors.append(f"{day}: {error}")
            continue

        entry.save()
        saved_count += 1
        if submit and previous_status != OvertimeEntry.Status.SUBMITTED:
            _add_overtime_log(entry, request.user, OvertimeApprovalLog.Action.SUBMITTED)
            submitted_count += 1

    return {
        "saved": saved_count,
        "submitted": submitted_count,
        "removed": removed_count,
        "locked": locked_count,
        "errors": errors,
    }


def _end_time_options():
    options = []
    for hour in range(17, 24):
        options.append({"value": f"{hour:02d}:00", "label": f"{hour:02d}:00"})
    return options


@login_required
def overtime_list(request):
    role = request.user.profile.role
    q = (request.GET.get("q") or "").strip()

    if role == EmployeeRole.HR:
        year, month = _safe_month_year(request)
        month_start, month_end = _month_bounds(year, month)
        queue_qs = OvertimeEntry.objects.filter(
            status=OvertimeEntry.Status.MANAGER_APPROVED,
            work_date__gte=month_start,
            work_date__lt=month_end,
        )
        if q:
            queue_qs = queue_qs.filter(
                Q(employee__first_name__icontains=q)
                | Q(employee__last_name__icontains=q)
                | Q(employee__username__icontains=q)
                | Q(employee__profile__staff_id_number__icontains=q)
                | Q(employee__profile__department__icontains=q)
            )

        queue_rows = list(
            queue_qs.values(
                "employee_id",
                "employee__first_name",
                "employee__last_name",
                "employee__username",
                "employee__profile__staff_id_number",
                "employee__profile__department",
            ).annotate(
                total_hours=Sum("calculated_hours"),
                entries_count=Count("id"),
            ).order_by("employee__first_name", "employee__last_name", "employee__username")
        )
        for row in queue_rows:
            full_name = f'{row["employee__first_name"]} {row["employee__last_name"]}'.strip()
            row["employee_name"] = full_name or row["employee__username"]

        totals = {
            "employee_count": len(queue_rows),
            "entry_count": sum(item["entries_count"] for item in queue_rows),
            "hours_total": sum((item["total_hours"] or Decimal("0.00") for item in queue_rows), Decimal("0.00")),
        }
        return render(
            request,
            "overtime/overtime_list.html",
            {
                "hr_queue_mode": True,
                "queue_rows": queue_rows,
                "year": year,
                "month": month,
                "q": q,
                "totals": totals,
            },
        )

    if role == EmployeeRole.MANAGER:
        today = timezone.localdate()
        anchor_day = _safe_date(request.GET.get("anchor"), today)
        period_start, period_end = _payroll_period_for(anchor_day)
        week_ranges = _week_ranges_for_period(period_start, period_end)
        try:
            week_index = int(request.GET.get("week", ""))
        except (TypeError, ValueError):
            week_index = None
        if week_index is not None:
            week_index = max(0, min(week_index, len(week_ranges) - 1))

        queue_mode = (request.GET.get("queue") or "all").strip().lower()
        if queue_mode == "hr_contested":
            queue_statuses = [OvertimeEntry.Status.HR_REJECTED]
            queue_title = "HR Contested"
            empty_message = "No HR-contested overtime rows are waiting for your review."
        else:
            queue_mode = "all"
            queue_statuses = [
                OvertimeEntry.Status.SUBMITTED,
                OvertimeEntry.Status.APPEALED,
                OvertimeEntry.Status.HR_REJECTED,
            ]
            queue_title = "All Pending"
            empty_message = "No submitted overtime rows are waiting for approval."

        queue_qs = OvertimeEntry.objects.filter(
            employee_id__in=_team_user_ids(request.user),
            status__in=queue_statuses,
        )
        if week_index is not None:
            week_start, week_end = week_ranges[week_index]
            queue_qs = queue_qs.filter(work_date__gte=week_start, work_date__lte=week_end)
        if q:
            queue_qs = queue_qs.filter(
                Q(employee__first_name__icontains=q)
                | Q(employee__last_name__icontains=q)
                | Q(employee__username__icontains=q)
                | Q(employee__profile__staff_id_number__icontains=q)
                | Q(employee__profile__department__icontains=q)
            )

        queue_rows = list(
            queue_qs.values(
                "employee_id",
                "employee__first_name",
                "employee__last_name",
                "employee__username",
                "employee__profile__staff_id_number",
                "employee__profile__department",
            ).annotate(
                total_hours=Sum("calculated_hours"),
                entries_count=Count("id"),
            ).order_by("employee__first_name", "employee__last_name", "employee__username")
        )
        for row in queue_rows:
            full_name = f'{row["employee__first_name"]} {row["employee__last_name"]}'.strip()
            row["employee_name"] = full_name or row["employee__username"]

        totals = {
            "employee_count": len(queue_rows),
            "entry_count": sum(item["entries_count"] for item in queue_rows),
            "hours_total": sum((item["total_hours"] or Decimal("0.00") for item in queue_rows), Decimal("0.00")),
        }
        return render(
            request,
            "overtime/overtime_list.html",
            {
                "manager_queue_mode": True,
                "queue_rows": queue_rows,
                "q": q,
                "totals": totals,
                "queue_mode": queue_mode,
                "queue_title": queue_title,
                "empty_message": empty_message,
                "anchor_day": anchor_day,
                "period_label": f"{period_start.strftime('%d %b %Y')} - {period_end.strftime('%d %b %Y')}",
                "week_options": [
                    {
                        "index": idx,
                        "label": f"Week {idx + 1}: {start.strftime('%d %b')} - {end.strftime('%d %b')}",
                    }
                    for idx, (start, end) in enumerate(week_ranges)
                ],
                "selected_week": week_index,
            },
        )

    if role == EmployeeRole.EMPLOYEE:
        entries_qs = OvertimeEntry.objects.filter(employee=request.user)
    else:
        entries_qs = OvertimeEntry.objects.filter(employee_id__in=_team_user_ids(request.user))

    if q:
        entries_qs = entries_qs.filter(
            Q(work_date__icontains=q)
            | Q(status__icontains=q)
            | Q(reason__icontains=q)
            | Q(employee__first_name__icontains=q)
            | Q(employee__last_name__icontains=q)
            | Q(employee__username__icontains=q)
            | Q(employee__profile__staff_id_number__icontains=q)
        )

    entries_qs = entries_qs.select_related("employee").order_by("-work_date", "-created_at")
    paginator = Paginator(entries_qs, 50)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "overtime/overtime_list.html",
        {"entries": page_obj.object_list, "page_obj": page_obj, "q": q, "hr_queue_mode": False},
    )


@login_required
@role_required(EmployeeRole.EMPLOYEE)
def overtime_timesheet(request):
    today = timezone.localdate()
    anchor_day = _safe_date(request.GET.get("anchor"), today)
    mode = request.GET.get("mode", "monthly")
    if mode not in {"monthly", "weekly"}:
        mode = "monthly"

    period_start, period_end = _payroll_period_for(anchor_day)
    week_ranges = _week_ranges_for_period(period_start, period_end)
    try:
        week_index = int(request.GET.get("week", 0))
    except ValueError:
        week_index = 0
    week_index = max(0, min(week_index, len(week_ranges) - 1))

    if mode == "weekly":
        range_start, range_end = week_ranges[week_index]
    else:
        range_start, range_end = period_start, period_end

    if request.method == "POST":
        anchor_day = _safe_date(request.POST.get("anchor"), anchor_day)
        mode = request.POST.get("mode", mode)
        if mode not in {"monthly", "weekly"}:
            mode = "monthly"
        period_start, period_end = _payroll_period_for(anchor_day)
        week_ranges = _week_ranges_for_period(period_start, period_end)
        try:
            week_index = int(request.POST.get("week", week_index))
        except ValueError:
            week_index = 0
        week_index = max(0, min(week_index, len(week_ranges) - 1))
        if mode == "weekly":
            range_start, range_end = week_ranges[week_index]
        else:
            range_start, range_end = period_start, period_end

        action = request.POST.get("action")
        if action == "submit_period":
            target_start, target_end, submit = period_start, period_end, True
        elif action == "submit_range":
            target_start, target_end, submit = range_start, range_end, True
        else:
            target_start, target_end, submit = range_start, range_end, False

        result = _save_timesheet_rows(request, request.user, target_start, target_end, submit=submit)
        if result["errors"]:
            preview = "; ".join(result["errors"][:3])
            messages.error(request, f"Some rows could not be saved: {preview}")
        else:
            if submit:
                messages.success(
                    request,
                    f"Timesheet submitted. Submitted: {result['submitted']}, skipped locked: {result['locked']}.",
                )
            else:
                messages.success(
                    request,
                    f"Timesheet saved. Updated: {result['saved']}, removed: {result['removed']}, skipped locked: {result['locked']}.",
                )
        return redirect(_timesheet_redirect(anchor_day, mode, week_index))

    rows = _build_timesheet_rows(request.user, range_start, range_end)
    summary = _timesheet_summary(request.user, period_start, period_end)
    week_options = [
        {
            "index": idx,
            "label": f"Week {idx + 1}: {start.strftime('%d %b')} - {end.strftime('%d %b')}",
        }
        for idx, (start, end) in enumerate(week_ranges)
    ]
    context = {
        "rows": rows,
        "today": today,
        "mode": mode,
        "week_index": week_index,
        "week_options": week_options,
        "anchor_day": anchor_day,
        "period_start": period_start,
        "period_end": period_end,
        "range_start": range_start,
        "range_end": range_end,
        "period_label": f"{period_start.strftime('%d %b %Y')} - {period_end.strftime('%d %b %Y')}",
        "month_label": period_end.strftime("%B"),
        "year_label": period_end.year,
        "employee_name": request.user.get_full_name() or request.user.username,
        "department": request.user.profile.department,
        "timesheet_location": request.user.profile.current_site or "Work Location",
        "summary": summary,
        "staff_id": request.user.profile.staff_id_number or request.user.profile.id_card_number or request.user.username.upper(),
        "end_time_options": _end_time_options(),
    }
    return render(request, "overtime/timesheet.html", context)


@login_required
@role_required(EmployeeRole.MANAGER)
def overtime_manager_employee_queue(request, employee_id):
    employee = get_object_or_404(User.objects.select_related("profile"), pk=employee_id, profile__role=EmployeeRole.EMPLOYEE)
    if not is_manager_of(request.user, employee):
        messages.error(request, "You can only review overtime for your direct reports.")
        return redirect("overtime:list")

    today = timezone.localdate()
    anchor_day = _safe_date(request.GET.get("anchor"), today)
    period_start, period_end = _payroll_period_for(anchor_day)
    week_ranges = _week_ranges_for_period(period_start, period_end)
    try:
        week_index = int(request.GET.get("week", ""))
    except (TypeError, ValueError):
        week_index = None
    if week_index is not None:
        week_index = max(0, min(week_index, len(week_ranges) - 1))
    queue_mode = (request.GET.get("queue") or "all").strip().lower()
    if queue_mode == "hr_contested":
        entry_statuses = [OvertimeEntry.Status.HR_REJECTED]
    else:
        queue_mode = "all"
        entry_statuses = [
            OvertimeEntry.Status.SUBMITTED,
            OvertimeEntry.Status.APPEALED,
            OvertimeEntry.Status.HR_REJECTED,
        ]

    q = (request.GET.get("q") or "").strip()
    entries_qs = OvertimeEntry.objects.filter(
        employee=employee,
        status__in=entry_statuses,
    )
    if week_index is not None:
        week_start, week_end = week_ranges[week_index]
        entries_qs = entries_qs.filter(work_date__gte=week_start, work_date__lte=week_end)
    if q:
        entries_qs = entries_qs.filter(
            Q(work_date__icontains=q)
            | Q(reason__icontains=q)
            | Q(overtime_type__icontains=q)
        )

    entries_qs = entries_qs.select_related("employee").order_by("-work_date", "-created_at")
    paginator = Paginator(entries_qs, 50)
    page_obj = paginator.get_page(request.GET.get("page"))
    employee_name = employee.get_full_name().strip() or employee.username
    return render(
        request,
        "overtime/overtime_list.html",
        {
            "entries": page_obj.object_list,
            "page_obj": page_obj,
            "q": q,
            "hr_queue_mode": False,
            "manager_employee_detail_mode": True,
            "employee_record": employee,
            "employee_name": employee_name,
            "back_to_queue_url": _manager_queue_url(anchor_day, queue_mode, week_index),
            "queue_mode": queue_mode,
            "anchor_day": anchor_day,
            "selected_week": week_index,
        },
    )


@login_required
def overtime_detail(request, pk):
    entry = get_object_or_404(OvertimeEntry, pk=pk)
    role = request.user.profile.role
    if role == EmployeeRole.EMPLOYEE and entry.employee_id != request.user.id:
        messages.error(request, "You can only view your own overtime records.")
        return redirect("overtime:list")
    if role == EmployeeRole.MANAGER and not is_manager_of(request.user, entry.employee):
        messages.error(request, "You can only view overtime for your direct reports.")
        return redirect("overtime:list")
    logs = entry.approval_logs.select_related("actor").all()
    return render(request, "overtime/overtime_detail.html", {"entry": entry, "logs": logs})


@login_required
@role_required(EmployeeRole.EMPLOYEE)
def overtime_employee_appeal(request, pk):
    entry = get_object_or_404(OvertimeEntry, pk=pk, employee=request.user)
    if entry.status != OvertimeEntry.Status.MANAGER_REJECTED:
        messages.error(request, "Only manager-rejected overtime entries can be appealed.")
        return redirect("overtime:list")

    form = AppealCommentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        comment = form.cleaned_data["comment"]
        entry.status = OvertimeEntry.Status.APPEALED
        entry.submitted_at = timezone.now()
        entry.manager_approved_at = None
        entry.hr_approved_at = None
        entry.approved_rate_used = None
        entry.total_amount = Decimal("0.00")
        entry.save()
        _add_overtime_log(entry, request.user, OvertimeApprovalLog.Action.APPEALED, comment)
        messages.success(request, "Appeal submitted. Your manager can review this overtime again.")
        return redirect("overtime:list")
    return render(request, "overtime/overtime_appeal.html", {"entry": entry, "form": form})


@login_required
@role_required(EmployeeRole.EMPLOYEE)
def overtime_create(request):
    form = OvertimeEntryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        entry = form.save(commit=False)
        entry.employee = request.user
        if request.POST.get("action") == "submit":
            entry.status = OvertimeEntry.Status.SUBMITTED
            entry.submitted_at = timezone.now()
        try:
            entry.full_clean()
        except ValidationError as exc:
            for error in exc.messages:
                messages.error(request, error)
            return render(request, "overtime/overtime_form.html", {"form": form, "entry": None})
        entry.save()
        if entry.status == OvertimeEntry.Status.SUBMITTED:
            _add_overtime_log(entry, request.user, OvertimeApprovalLog.Action.SUBMITTED)
        messages.success(request, "Overtime entry saved.")
        return redirect("overtime:list")
    return render(request, "overtime/overtime_form.html", {"form": form, "entry": None})


@login_required
@role_required(EmployeeRole.EMPLOYEE)
def overtime_update(request, pk):
    entry = get_object_or_404(OvertimeEntry, pk=pk, employee=request.user)
    if entry.status not in EDITABLE_EMPLOYEE_STATUSES:
        messages.error(request, "This overtime entry is locked and cannot be edited.")
        return redirect("overtime:list")

    form = OvertimeEntryForm(request.POST or None, instance=entry)
    if request.method == "POST" and form.is_valid():
        updated_entry = form.save(commit=False)
        if request.POST.get("action") == "submit":
            updated_entry.status = OvertimeEntry.Status.SUBMITTED
            updated_entry.submitted_at = timezone.now()
        try:
            updated_entry.full_clean()
        except ValidationError as exc:
            for error in exc.messages:
                messages.error(request, error)
            return render(request, "overtime/overtime_form.html", {"form": form, "entry": entry})
        updated_entry.save()
        if updated_entry.status == OvertimeEntry.Status.SUBMITTED:
            _add_overtime_log(updated_entry, request.user, OvertimeApprovalLog.Action.SUBMITTED)
        messages.success(request, "Overtime entry updated.")
        return redirect("overtime:list")
    return render(request, "overtime/overtime_form.html", {"form": form, "entry": entry})


@login_required
@role_required(EmployeeRole.MANAGER)
def overtime_manager_accept(request, pk):
    next_url = request.POST.get("next")
    if request.method != "POST":
        messages.error(request, "Invalid request method.")
        return _redirect_to_local(next_url, "overtime:list")
    entry = get_object_or_404(OvertimeEntry, pk=pk)
    if not is_manager_of(request.user, entry.employee):
        messages.error(request, "You can only approve overtime for your direct reports.")
        return _redirect_to_local(next_url, "overtime:list")
    if entry.status not in {OvertimeEntry.Status.SUBMITTED, OvertimeEntry.Status.APPEALED, OvertimeEntry.Status.HR_REJECTED}:
        messages.error(request, "Only submitted, appealed, or HR-contested entries can be approved.")
        return _redirect_to_local(next_url, "overtime:list")

    entry.status = OvertimeEntry.Status.MANAGER_APPROVED
    entry.manager_approved_at = timezone.now()
    entry.save()
    _add_overtime_log(entry, request.user, OvertimeApprovalLog.Action.MANAGER_APPROVED)
    messages.success(request, "Overtime approved.")
    return _redirect_to_local(next_url, "overtime:list")


@login_required
@role_required(EmployeeRole.MANAGER)
def overtime_manager_reject(request, pk):
    next_url = request.POST.get("next") or request.GET.get("next")
    entry = get_object_or_404(OvertimeEntry, pk=pk)
    if not is_manager_of(request.user, entry.employee):
        messages.error(request, "You can only reject overtime for your direct reports.")
        return _redirect_to_local(next_url, "overtime:list")
    if entry.status not in {OvertimeEntry.Status.SUBMITTED, OvertimeEntry.Status.APPEALED, OvertimeEntry.Status.HR_REJECTED}:
        messages.error(request, "Only submitted, appealed, or HR-contested entries can be rejected.")
        return _redirect_to_local(next_url, "overtime:list")

    form = OptionalCommentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        comment = form.cleaned_data["comment"]
        entry.status = OvertimeEntry.Status.MANAGER_REJECTED
        entry.save()
        _add_overtime_log(entry, request.user, OvertimeApprovalLog.Action.MANAGER_REJECTED, comment)
        messages.success(request, "Overtime rejected.")
        return _redirect_to_local(next_url, "overtime:list")
    return render(
        request,
        "overtime/overtime_reject.html",
        {"entry": entry, "form": form, "review_type": "Manager", "next_url": next_url},
    )


@login_required
@role_required(EmployeeRole.MANAGER)
def overtime_manager_review(request, pk):
    entry = get_object_or_404(OvertimeEntry, pk=pk)
    if not is_manager_of(request.user, entry.employee):
        messages.error(request, "You can only review overtime for your direct reports.")
        return redirect("overtime:list")
    if entry.status not in {OvertimeEntry.Status.SUBMITTED, OvertimeEntry.Status.APPEALED, OvertimeEntry.Status.HR_REJECTED}:
        messages.error(request, "Only submitted, appealed, or HR-contested entries can be reviewed.")
        return redirect("overtime:list")

    form = ManagerHrActionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        decision = form.cleaned_data["decision"]
        comment = form.cleaned_data["comment"]
        if decision == "approve":
            entry.status = OvertimeEntry.Status.MANAGER_APPROVED
            entry.manager_approved_at = timezone.now()
            action = OvertimeApprovalLog.Action.MANAGER_APPROVED
        else:
            entry.status = OvertimeEntry.Status.MANAGER_REJECTED
            action = OvertimeApprovalLog.Action.MANAGER_REJECTED
        entry.save()
        _add_overtime_log(entry, request.user, action, comment)
        messages.success(request, "Decision recorded.")
        return redirect("overtime:list")
    return render(request, "overtime/overtime_review.html", {"entry": entry, "form": form, "review_type": "Manager"})


@login_required
@role_required(EmployeeRole.HR)
def overtime_hr_accept(request, pk):
    if request.method != "POST":
        messages.error(request, "Invalid request method.")
        return redirect("overtime:list")
    entry = get_object_or_404(OvertimeEntry, pk=pk)
    if entry.status != OvertimeEntry.Status.MANAGER_APPROVED:
        messages.error(request, "Only manager-approved entries can be accepted by HR.")
        return redirect("overtime:list")

    entry.status = OvertimeEntry.Status.HR_APPROVED
    entry.save()
    _add_overtime_log(entry, request.user, OvertimeApprovalLog.Action.HR_APPROVED)
    messages.success(request, "Overtime approved by HR.")
    return redirect("overtime:list")


@login_required
@role_required(EmployeeRole.HR)
def overtime_hr_reject(request, pk):
    messages.error(request, "HR contest is disabled. HR can only approve manager-approved overtime.")
    return redirect("overtime:list")


@login_required
@role_required(EmployeeRole.HR)
def overtime_hr_review(request, pk):
    entry = get_object_or_404(OvertimeEntry, pk=pk)
    if entry.status != OvertimeEntry.Status.MANAGER_APPROVED:
        messages.error(request, "Only manager-approved entries can be reviewed by HR.")
        return redirect("overtime:list")

    form = ManagerHrActionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        decision = form.cleaned_data["decision"]
        comment = (form.cleaned_data["comment"] or "").strip()
        if decision != "approve":
            messages.error(request, "HR contest is disabled. HR can only approve manager-approved overtime.")
            return redirect("overtime:list")
        entry.status = OvertimeEntry.Status.HR_APPROVED
        action = OvertimeApprovalLog.Action.HR_APPROVED
        entry.save()
        _add_overtime_log(entry, request.user, action, comment)
        messages.success(request, "HR decision recorded.")
        return redirect("overtime:list")
    return render(request, "overtime/overtime_review.html", {"entry": entry, "form": form, "review_type": "HR"})


@login_required
@role_required(EmployeeRole.HR)
def overtime_hr_accept_employee(request, employee_id):
    if request.method != "POST":
        messages.error(request, "Invalid request method.")
        return redirect("overtime:list")

    today = timezone.localdate()
    try:
        year = int(request.POST.get("year", today.year))
    except (TypeError, ValueError):
        year = today.year
    try:
        month = int(request.POST.get("month", today.month))
    except (TypeError, ValueError):
        month = today.month
    month = max(1, min(12, month))
    q = (request.POST.get("q") or "").strip()
    month_start, month_end = _month_bounds(year, month)

    employee = get_object_or_404(User, pk=employee_id, profile__role=EmployeeRole.EMPLOYEE)
    entries = list(
        OvertimeEntry.objects.filter(
            employee=employee,
            status=OvertimeEntry.Status.MANAGER_APPROVED,
            work_date__gte=month_start,
            work_date__lt=month_end,
        )
    )
    if not entries:
        messages.info(request, "No manager-approved overtime rows found for this employee in the selected month.")
        return redirect(_hr_redirect_with_filters(year, month, q))

    total_hours = sum((entry.calculated_hours for entry in entries), Decimal("0.00"))
    for entry in entries:
        entry.status = OvertimeEntry.Status.HR_APPROVED
        entry.save()
        _add_overtime_log(entry, request.user, OvertimeApprovalLog.Action.HR_APPROVED)

    messages.success(
        request,
        f"HR approved {len(entries)} overtime rows ({total_hours} hrs) for {employee.get_full_name() or employee.username}.",
    )
    return redirect(_hr_redirect_with_filters(year, month, q))


@login_required
@role_required(EmployeeRole.HR)
def overtime_hr_contest_employee(request, employee_id):
    messages.error(request, "HR contest is disabled. HR can only approve manager-approved overtime.")
    return redirect("overtime:list")


@login_required
@role_required(EmployeeRole.HR)
def overtime_mark_paid(request, pk):
    entry = get_object_or_404(OvertimeEntry, pk=pk)
    if entry.status != OvertimeEntry.Status.HR_APPROVED:
        messages.error(request, "Only HR-approved overtime can be marked as paid.")
        return redirect("overtime:list")
    entry.status = OvertimeEntry.Status.PAID
    entry.save()
    _add_overtime_log(entry, request.user, OvertimeApprovalLog.Action.PAID)
    messages.success(request, "Overtime marked as paid.")
    return redirect("overtime:list")


@login_required
@role_required(EmployeeRole.MANAGER)
def rate_list(request):
    team_ids = _team_user_ids(request.user)
    rates = OvertimeRate.objects.filter(employee_id__in=team_ids) | OvertimeRate.objects.filter(created_by=request.user)
    rates = rates.distinct().order_by("-created_at")
    return render(request, "overtime/rate_list.html", {"rates": rates})


@login_required
@role_required(EmployeeRole.MANAGER)
def rate_propose(request):
    form = OvertimeRateProposalForm(request.POST or None)
    team_ids = _team_user_ids(request.user)
    form.fields["employee"].queryset = User.objects.filter(id__in=team_ids)
    if request.method == "POST" and form.is_valid():
        rate = form.save(commit=False)
        rate.created_by = request.user
        rate.status = OvertimeRateStatus.PENDING_HR
        rate.save()
        messages.success(request, "Overtime rate proposal submitted for HR approval.")
        return redirect("overtime:rate_list")
    return render(request, "overtime/rate_form.html", {"form": form})


@login_required
@role_required(EmployeeRole.HR)
def rate_review_list(request):
    rates = OvertimeRate.objects.filter(status=OvertimeRateStatus.PENDING_HR).order_by("-created_at")
    return render(request, "overtime/rate_review_list.html", {"rates": rates})


@login_required
@role_required(EmployeeRole.HR)
def rate_review_action(request, pk):
    rate = get_object_or_404(OvertimeRate, pk=pk, status=OvertimeRateStatus.PENDING_HR)
    form = ManagerHrActionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        decision = form.cleaned_data["decision"]
        comment = form.cleaned_data["comment"]
        if decision == "approve":
            rate.status = OvertimeRateStatus.APPROVED
            rate.approved_rate = rate.proposed_rate
            rate.approved_by = request.user
            rate.approved_at = timezone.now()
            rate.rejection_reason = ""
        else:
            rate.status = OvertimeRateStatus.REJECTED
            rate.approved_by = request.user
            rate.rejection_reason = comment
        rate.save()
        messages.success(request, "Rate review saved.")
        return redirect("overtime:rate_review_list")
    return render(request, "overtime/rate_review_form.html", {"rate": rate, "form": form})


@login_required
@role_required(EmployeeRole.HR)
def holiday_list(request):
    holidays = PublicHoliday.objects.all()
    form = PublicHolidayForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Public holiday added.")
        return redirect("overtime:holiday_list")
    return render(request, "overtime/holiday_list.html", {"holidays": holidays, "form": form})
