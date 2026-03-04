import csv
import io
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.tokens import default_token_generator
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode

from accounts.forms import (
    EmployeeDocumentUploadForm,
    EmployeeProfileUpdateForm,
    EmployeeSignUpForm,
    RoleAwareAuthenticationForm,
    SuperuserHrCreateForm,
    SuperuserHrCsvImportForm,
    SuperuserManagerCreateForm,
    SuperuserManagerCsvImportForm,
)
from accounts.models import (
    EmployeeDocument,
    EmployeeRole,
    NotificationCategory,
    create_staff_notification,
    record_site_assignment,
)
from accounts.services.employee_csv_importer import EmployeeCsvImporter
from accounts.services.invite_email import send_password_setup_email
from accounts.services.payroll_support import payroll_period_for, transport_snapshot_for_period
from overtime.models import AttendanceRecord, OvertimeEntry

User = get_user_model()


def _can_manage_employee_records(user):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, "profile", None)
    return bool(profile and profile.role == EmployeeRole.HR)


def _allowed_staff_roles():
    return [EmployeeRole.EMPLOYEE, EmployeeRole.MANAGER, EmployeeRole.HR]


def _apply_profile_fields(profile, cleaned_data, is_signup=False):
    profile.staff_id_number = cleaned_data["staff_id_number"]
    profile.id_card_number = cleaned_data["staff_id_number"]
    profile.department = cleaned_data["department"]
    profile.job_title = cleaned_data.get("job_title", "")
    profile.phone_number = cleaned_data.get("phone_number", "")
    profile.date_joined_company = cleaned_data.get("date_joined_company")
    profile.current_site = cleaned_data.get("current_site", "")
    profile.site_status = cleaned_data.get("site_status") or profile.site_status
    profile.site_transfer_notes = cleaned_data.get("site_transfer_notes", "")
    profile.residential_address = cleaned_data.get("residential_address", "")
    profile.next_of_kin_name = cleaned_data.get("next_of_kin_name", "")
    profile.next_of_kin_phone = cleaned_data.get("next_of_kin_phone", "")
    if "basic_salary" in cleaned_data:
        profile.basic_salary = cleaned_data.get("basic_salary") or 0
    if is_signup:
        profile.is_active_employee = True


def _create_onboarding_document(user, cleaned_data):
    uploaded_file = cleaned_data.get("onboarding_document")
    if not uploaded_file:
        return
    EmployeeDocument.objects.create(
        employee=user,
        title=cleaned_data.get("onboarding_document_title") or "Onboarding Document",
        document_type=cleaned_data.get("onboarding_document_type") or EmployeeDocument.DocumentType.OTHER,
        file=uploaded_file,
    )


def _notify_hr_staff(title, message, link="", exclude_user_id=None):
    hr_users = User.objects.filter(profile__role=EmployeeRole.HR)
    if exclude_user_id:
        hr_users = hr_users.exclude(id=exclude_user_id)
    for hr_user in hr_users:
        create_staff_notification(
            hr_user,
            title=title,
            message=message,
            category=NotificationCategory.PROFILE,
            link=link,
        )


def _employee_directory_queryset(search_text="", role_filter=""):
    qs = (
        User.objects.filter(profile__role__in=_allowed_staff_roles())
        .select_related("profile", "profile__manager")
        .prefetch_related("documents")
        .annotate(document_total=Count("documents"))
        .order_by("profile__role", "first_name", "last_name", "username")
    )
    if role_filter in _allowed_staff_roles():
        qs = qs.filter(profile__role=role_filter)
    if search_text:
        qs = qs.filter(
            Q(first_name__icontains=search_text)
            | Q(last_name__icontains=search_text)
            | Q(username__icontains=search_text)
            | Q(email__icontains=search_text)
            | Q(profile__staff_id_number__icontains=search_text)
            | Q(profile__department__icontains=search_text)
            | Q(profile__current_site__icontains=search_text)
        )
    return qs


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")

    form = RoleAwareAuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        return redirect("dashboard")
    return render(request, "accounts/login.html", {"form": form})


def _signup(request, role, form_class):
    if request.user.is_authenticated:
        return redirect("dashboard")

    form = form_class(request.POST or None, request.FILES or None)
    role_label = dict(EmployeeRole.choices).get(role, role)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        user.first_name = form.cleaned_data["first_name"]
        user.last_name = form.cleaned_data["last_name"]
        user.email = form.cleaned_data["email"]
        user.save(update_fields=["first_name", "last_name", "email"])

        profile = user.profile
        profile.role = role
        _apply_profile_fields(profile, form.cleaned_data, is_signup=True)
        if role in {EmployeeRole.EMPLOYEE, EmployeeRole.HR}:
            profile.manager = form.cleaned_data["manager"]
        else:
            profile.manager = None
        profile.save()
        record_site_assignment(profile, changed_by=user)
        _create_onboarding_document(user, form.cleaned_data)
        create_staff_notification(
            user,
            title="Account created",
            message="Your staff account is ready. Keep your profile and site details up to date.",
            category=NotificationCategory.INFO,
            link=reverse("my_profile"),
        )
        messages.success(request, f"{role_label} account created. Please log in.")
        return redirect("login")

    return render(
        request,
        "accounts/signup.html",
        {
            "form": form,
            "role": role,
            "role_label": role_label,
        },
    )


def employee_signup_view(request):
    if not EmployeeSignUpForm().managers_available:
        messages.error(
            request,
            "Manager accounts must be onboarded first. Please ask admin/HR to create manager accounts.",
        )
        return redirect("login")
    return _signup(request, EmployeeRole.EMPLOYEE, EmployeeSignUpForm)


def manager_signup_view(request):
    messages.error(request, "Manager account creation is restricted to admin onboarding.")
    return redirect("login")


def hr_signup_view(request):
    messages.error(request, "HR account creation is restricted to superuser onboarding.")
    return redirect("login")


@login_required
def _superuser_role_onboarding(
    request,
    role,
    role_label,
    manual_form_class,
    csv_form_class,
    redirect_name,
):
    if not request.user.is_superuser:
        messages.error(request, f"Only superuser can onboard {role_label} accounts.")
        return redirect("dashboard")

    manual_form = manual_form_class(prefix="manual")
    csv_form = csv_form_class(prefix="csv")
    result = None
    invite_links = []

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "manual_create":
            manual_form = manual_form_class(request.POST, prefix="manual")
            if manual_form.is_valid():
                data = manual_form.cleaned_data
                importer = EmployeeCsvImporter()
                rows = [
                    {
                        "staff_id_number": data["staff_id_number"],
                        "first_name": data["first_name"],
                        "last_name": data["last_name"],
                        "department": data["department"],
                        "role": role,
                        "username": data.get("username") or "",
                        "email": data["email"],
                        "phone_number": data.get("phone_number") or "",
                        "job_title": data.get("job_title") or "",
                        "date_joined_company": data["date_joined_company"].isoformat() if data.get("date_joined_company") else "",
                        "is_active_employee": "yes" if data.get("is_active_employee", True) else "no",
                        "basic_salary": str(data.get("basic_salary") or "0"),
                        "current_site": data.get("current_site") or "",
                        "site_status": data.get("site_status") or "",
                        "site_transfer_notes": data.get("site_transfer_notes") or "",
                        "manager_staff_id": (
                            (
                                data["manager"].profile.staff_id_number
                                or data["manager"].profile.id_card_number
                                or ""
                            )
                            if role == EmployeeRole.HR and data.get("manager")
                            else ""
                        ),
                    }
                ]
                result = importer.import_rows(
                    rows=rows,
                    update_existing=data.get("update_existing", False),
                    dry_run=False,
                    allowed_roles={role},
                    set_unusable_password=True,
                )
                for user_id in result["created_user_ids"]:
                    user = User.objects.get(pk=user_id)
                    if user.email:
                        try:
                            link = send_password_setup_email(user, request)
                            invite_links.append((user.email, link))
                        except Exception as exc:  # noqa: BLE001
                            result["errors"].append(f"Failed to send invite email to {user.email}: {exc}")
                if result["errors"]:
                    messages.warning(request, f"{role_label} onboarding completed with {len(result['errors'])} issue(s).")
                else:
                    if result["created"] > 0 and result["updated"] > 0:
                        messages.success(
                            request,
                            f"{role_label} onboarding successful. created={result['created']}, updated={result['updated']}.",
                        )
                    elif result["created"] > 0:
                        messages.success(request, f"{role_label} account created and password setup email sent.")
                    elif result["updated"] > 0:
                        messages.success(
                            request,
                            f"Existing {role_label} account updated successfully.",
                        )
                    elif result["skipped"] > 0:
                        messages.info(
                            request,
                            f"No new {role_label} account was created because the staff ID already exists. "
                            "Tick 'update existing' to modify that record.",
                        )
                    else:
                        messages.info(request, f"No new {role_label} account was created.")
                manual_form = manual_form_class(prefix="manual")
        elif action == "csv_import":
            csv_form = csv_form_class(request.POST, request.FILES, prefix="csv")
            if csv_form.is_valid():
                uploaded = csv_form.cleaned_data["csv_file"]
                send_invites = csv_form.cleaned_data.get("send_invites", False)
                try:
                    content = uploaded.read().decode("utf-8-sig")
                    rows = list(csv.DictReader(io.StringIO(content)))
                except UnicodeDecodeError:
                    messages.error(request, "CSV file must be UTF-8 encoded.")
                    return redirect(redirect_name)

                if not rows:
                    messages.error(request, "CSV file is empty.")
                    return redirect(redirect_name)

                result = EmployeeCsvImporter().import_rows(
                    rows=rows,
                    update_existing=csv_form.cleaned_data["update_existing"],
                    dry_run=csv_form.cleaned_data["dry_run"],
                    allowed_roles={role},
                    set_unusable_password=True,
                )
                if not csv_form.cleaned_data["dry_run"] and send_invites:
                    for user_id in result["created_user_ids"]:
                        user = User.objects.get(pk=user_id)
                        if user.email:
                            try:
                                link = send_password_setup_email(user, request)
                                invite_links.append((user.email, link))
                            except Exception as exc:  # noqa: BLE001
                                result["errors"].append(f"Failed to send invite email to {user.email}: {exc}")
                if result["errors"]:
                    messages.warning(request, f"CSV import completed with {len(result['errors'])} issue(s).")
                else:
                    messages.success(
                        request,
                        f"CSV import successful. created={result['created']}, updated={result['updated']}, skipped={result['skipped']}.",
                    )
                if csv_form.cleaned_data["dry_run"]:
                    messages.info(request, f"Dry run enabled. No {role_label} records were saved.")
                elif not send_invites and result["created"] > 0:
                    messages.info(
                        request,
                        f"{result['created']} {role_label} account(s) were created without sending password setup emails.",
                    )

    return render(
        request,
        "accounts/superuser_role_onboarding.html",
        {
            "role_label": role_label,
            "manual_form": manual_form,
            "csv_form": csv_form,
            "result": result,
            "invite_links": invite_links,
            "expected_columns": [
                "staff_id_number",
                "first_name",
                "last_name",
                "department",
                f"role (must be {role})",
                *(
                    ["manager_staff_id"]
                    if role == EmployeeRole.HR
                    else []
                ),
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
            ],
        },
    )


@login_required
def superuser_hr_onboarding_view(request):
    return _superuser_role_onboarding(
        request=request,
        role=EmployeeRole.HR,
        role_label="HR",
        manual_form_class=SuperuserHrCreateForm,
        csv_form_class=SuperuserHrCsvImportForm,
        redirect_name="superuser_hr_onboarding",
    )


@login_required
def superuser_manager_onboarding_view(request):
    return _superuser_role_onboarding(
        request=request,
        role=EmployeeRole.MANAGER,
        role_label="Manager",
        manual_form_class=SuperuserManagerCreateForm,
        csv_form_class=SuperuserManagerCsvImportForm,
        redirect_name="superuser_manager_onboarding",
    )


def set_password_invite_view(request, uidb64, token):
    user = None
    try:
        user_id = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=user_id)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if user is None or not default_token_generator.check_token(user, token):
        messages.error(request, "Password setup link is invalid or expired.")
        return redirect("login")

    form = SetPasswordForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Password set successfully. You can now log in.")
        return redirect("login")
    return render(request, "accounts/set_password_invite.html", {"form": form})


@login_required
def logout_view(request):
    logout(request)
    return redirect("login")


@login_required
def my_profile_view(request):
    profile = request.user.profile
    profile_initial = {
        "manager": profile.manager_id,
        "department": profile.department,
        "phone_number": profile.phone_number,
        "current_site": profile.current_site,
        "site_status": profile.site_status,
        "site_transfer_notes": profile.site_transfer_notes,
        "residential_address": profile.residential_address,
        "next_of_kin_name": profile.next_of_kin_name,
        "next_of_kin_phone": profile.next_of_kin_phone,
    }
    profile_form = EmployeeProfileUpdateForm(prefix="profile", initial=profile_initial, profile=profile)
    document_form = EmployeeDocumentUploadForm(prefix="doc")

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "update_profile":
            profile_form = EmployeeProfileUpdateForm(request.POST, prefix="profile", profile=profile)
            if profile_form.is_valid():
                previous_manager = profile.manager
                previous_department = profile.department
                previous_site = profile.current_site
                previous_status = profile.site_status
                previous_transfer_notes = profile.site_transfer_notes
                cleaned = profile_form.cleaned_data
                if profile.role in {EmployeeRole.EMPLOYEE, EmployeeRole.HR} and "manager" in cleaned:
                    profile.manager = cleaned.get("manager")
                profile.department = cleaned.get("department", profile.department)
                profile.phone_number = cleaned.get("phone_number", "")
                profile.current_site = cleaned.get("current_site", "")
                profile.site_status = cleaned.get("site_status")
                profile.site_transfer_notes = cleaned.get("site_transfer_notes", "")
                profile.residential_address = cleaned.get("residential_address", "")
                profile.next_of_kin_name = cleaned.get("next_of_kin_name", "")
                profile.next_of_kin_phone = cleaned.get("next_of_kin_phone", "")
                profile.save()
                record_site_assignment(profile, changed_by=request.user)
                if (
                    previous_manager != profile.manager
                    or
                    previous_department != profile.department
                    or previous_site != profile.current_site
                    or previous_status != profile.site_status
                    or previous_transfer_notes != profile.site_transfer_notes
                ):
                    change_summary = (
                        f"Manager: "
                        f"{(previous_manager.get_full_name().strip() or previous_manager.username) if previous_manager else '-'} -> "
                        f"{(profile.manager.get_full_name().strip() or profile.manager.username) if profile.manager else '-'} | "
                        f"Department: {previous_department or '-'} -> {profile.department or '-'} | "
                        f"Site: {previous_site or '-'} -> {profile.current_site or '-'} | "
                        f"Status: {previous_status} -> {profile.site_status}"
                    )
                    create_staff_notification(
                        request.user,
                        title="Profile details updated",
                        message=change_summary,
                        category=NotificationCategory.PROFILE,
                        link=reverse("my_profile"),
                    )
                    _notify_hr_staff(
                        title=f"Profile update: {request.user.get_full_name().strip() or request.user.username}",
                        message=change_summary,
                        link=reverse("employee_directory_detail", args=[request.user.id]),
                        exclude_user_id=request.user.id,
                    )
                messages.success(request, "Profile updated successfully.")
                return redirect("my_profile")
        elif action == "upload_document":
            profile_form = EmployeeProfileUpdateForm(prefix="profile", initial=profile_initial, profile=profile)
            document_form = EmployeeDocumentUploadForm(request.POST, request.FILES, prefix="doc")
            if document_form.is_valid():
                employee_document = document_form.save(commit=False)
                employee_document.employee = request.user
                employee_document.save()
                messages.success(request, "Document uploaded.")
                return redirect("my_profile")

    documents = request.user.documents.all()
    site_history = request.user.site_assignments.all()[:8]
    recent_notifications = request.user.staff_notifications.all()[:8]
    return render(
        request,
        "accounts/my_profile.html",
        {
            "profile_form": profile_form,
            "document_form": document_form,
            "documents": documents,
            "site_history": site_history,
            "recent_notifications": recent_notifications,
        },
    )


@login_required
def employee_directory_view(request):
    if not _can_manage_employee_records(request.user):
        messages.error(request, "You do not have permission to view employee records.")
        return redirect("dashboard")

    q = (request.GET.get("q") or "").strip()
    role_filter = (request.GET.get("role") or "").strip().upper()
    employees = _employee_directory_queryset(q, role_filter)
    return render(
        request,
        "accounts/employee_directory.html",
        {
            "employees": employees,
            "q": q,
            "role_filter": role_filter,
            "role_choices": EmployeeRole.choices,
        },
    )


@login_required
def employee_directory_detail_view(request, user_id):
    if not _can_manage_employee_records(request.user):
        messages.error(request, "You do not have permission to view employee records.")
        return redirect("dashboard")

    employee_user = get_object_or_404(
        User.objects.select_related("profile", "profile__manager"),
        pk=user_id,
        profile__role__in=_allowed_staff_roles(),
    )
    profile = employee_user.profile
    documents = employee_user.documents.all()
    site_assignments = employee_user.site_assignments.all()[:12]
    approved_overtime = OvertimeEntry.objects.filter(
        employee=employee_user,
        status__in=[OvertimeEntry.Status.HR_APPROVED, OvertimeEntry.Status.PAID],
    ).aggregate(hours=Sum("manager_final_hours"), amount=Sum("total_amount"))
    manager_name = "-"
    if profile.manager:
        manager_name = profile.manager.get_full_name().strip() or profile.manager.username

    return render(
        request,
        "accounts/employee_directory_detail.html",
        {
            "employee_user": employee_user,
            "manager_name": manager_name,
            "documents": documents,
            "site_assignments": site_assignments,
            "approved_overtime_hours": approved_overtime["hours"] or 0,
            "approved_overtime_amount": approved_overtime["amount"] or 0,
        },
    )


@login_required
def employee_directory_export_csv(request):
    if not _can_manage_employee_records(request.user):
        messages.error(request, "You do not have permission to export employee records.")
        return redirect("dashboard")

    q = (request.GET.get("q") or "").strip()
    role_filter = (request.GET.get("role") or "").strip().upper()
    employees = _employee_directory_queryset(q, role_filter)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="employee_directory.csv"'
    writer = csv.writer(response)
    writer.writerow(
        [
            "Staff ID",
            "Full Name",
            "Username",
            "Email",
            "Role",
            "Department",
            "Job Title",
            "Phone Number",
            "Current Site",
            "Site Status",
            "Transfer Notes",
            "Manager",
            "Date Joined",
            "Residential Address",
            "Next of Kin",
            "Next of Kin Phone",
            "Documents Uploaded",
        ]
    )
    for employee_user in employees:
        profile = employee_user.profile
        manager_name = "-"
        if profile.manager:
            manager_name = profile.manager.get_full_name().strip() or profile.manager.username
        writer.writerow(
            [
                profile.staff_id_number or profile.id_card_number or "",
                employee_user.get_full_name().strip() or employee_user.username,
                employee_user.username,
                employee_user.email,
                profile.get_role_display(),
                profile.department,
                profile.job_title,
                profile.phone_number,
                profile.current_site,
                profile.get_site_status_display(),
                profile.site_transfer_notes,
                manager_name,
                profile.date_joined_company or "",
                profile.residential_address,
                profile.next_of_kin_name,
                profile.next_of_kin_phone,
                employee_user.document_total,
            ]
        )
    return response


@login_required
def notifications_view(request):
    if request.method == "POST" and request.POST.get("action") == "mark_all_read":
        unread_qs = request.user.staff_notifications.filter(is_read=False)
        now = timezone.now()
        unread_qs.update(is_read=True, read_at=now)
        messages.success(request, "All notifications marked as read.")
        return redirect("notifications")

    notifications = request.user.staff_notifications.all()[:50]
    unread_count = request.user.staff_notifications.filter(is_read=False).count()
    return render(
        request,
        "accounts/notifications.html",
        {
            "notifications": notifications,
            "unread_count": unread_count,
        },
    )


@login_required
def dashboard_view(request):
    role = request.user.profile.role
    today = timezone.localdate()
    month_start = today.replace(day=1)
    context = {
        "role": role,
        "recent_notifications": request.user.staff_notifications.all()[:5],
        "unread_notifications": request.user.staff_notifications.filter(is_read=False).count(),
    }

    if role in {EmployeeRole.EMPLOYEE, EmployeeRole.HR}:
        period_start, period_end = payroll_period_for(today)
        # Manager approval is the final approval state for overtime.
        visible_overtime_qs = OvertimeEntry.objects.filter(
            employee=request.user,
            work_date__gte=period_start,
            work_date__lte=period_end,
            status__in=[
                OvertimeEntry.Status.MANAGER_APPROVED,
                OvertimeEntry.Status.HR_APPROVED,
                OvertimeEntry.Status.PAID,
            ],
        )
        payable_overtime_qs = OvertimeEntry.objects.filter(
            employee=request.user,
            work_date__gte=period_start,
            work_date__lte=period_end,
            status__in=[
                OvertimeEntry.Status.MANAGER_APPROVED,
                OvertimeEntry.Status.HR_APPROVED,
                OvertimeEntry.Status.PAID,
            ],
        )
        manager = request.user.profile.manager
        manager_name = "-"
        if manager:
            manager_name = manager.get_full_name().strip() or manager.username
        transport_snapshot = transport_snapshot_for_period(request.user, period_start, period_end)
        personal_dashboard = {
            "month_overtime_hours": visible_overtime_qs.aggregate(total=Sum("manager_final_hours"))["total"] or 0,
            "month_overtime_amount": payable_overtime_qs.aggregate(total=Sum("total_amount"))["total"] or 0,
            "recent_overtime": visible_overtime_qs.order_by("-work_date")[:5],
            "manager_name": manager_name,
            "current_site_name": request.user.profile.current_site or "-",
            "site_state": transport_snapshot["site_state"],
            "present_days": transport_snapshot["present_days"],
            "absent_days": transport_snapshot["absent_days"],
            "daily_transport_rate": transport_snapshot["daily_transport_rate"],
            "transport_amount": transport_snapshot["transport_amount"],
            "dashboard_period_label": f"{period_start.strftime('%d %b %Y')} - {period_end.strftime('%d %b %Y')}",
        }
        context.update(personal_dashboard)
        if role == EmployeeRole.HR:
            context["hr_personal_dashboard"] = True
    if role == EmployeeRole.MANAGER:
        team_user_ids = list(request.user.team_members.values_list("user_id", flat=True))
        period_start, period_end = payroll_period_for(today)
        pending_map = {
            item["employee_id"]: item["rows"]
            for item in OvertimeEntry.objects.filter(
                employee_id__in=team_user_ids,
                status__in=[OvertimeEntry.Status.SUBMITTED, OvertimeEntry.Status.APPEALED],
            )
            .values("employee_id")
            .annotate(rows=Count("id"))
        }
        activity_map = {
            item["employee_id"]: item["days"]
            for item in AttendanceRecord.objects.filter(
                employee_id__in=team_user_ids,
                work_date__gte=period_start,
                work_date__lte=period_end,
            )
            .values("employee_id")
            .annotate(days=Count("id"))
        }
        team_profiles = (
            request.user.team_members.select_related("user")
            .order_by("department", "user__first_name", "user__last_name", "user__username")
        )
        manager_team_rows = []
        for profile in team_profiles:
            team_user = profile.user
            manager_team_rows.append(
                {
                    "user_id": team_user.id,
                    "name": team_user.get_full_name().strip() or team_user.username,
                    "staff_id_number": profile.staff_id_number or profile.id_card_number or "-",
                    "department": profile.department or "-",
                    "current_site": profile.current_site or "-",
                    "timesheet_days": activity_map.get(team_user.id, 0),
                    "pending_rows": pending_map.get(team_user.id, 0),
                }
            )
        context.update(
            {
                "pending_overtime": OvertimeEntry.objects.filter(
                    employee_id__in=team_user_ids,
                    status__in=[
                        OvertimeEntry.Status.SUBMITTED,
                        OvertimeEntry.Status.APPEALED,
                    ],
                ).count(),
                "manager_team_rows": manager_team_rows,
                "manager_period_label": f"{period_start.strftime('%d %b %Y')} - {period_end.strftime('%d %b %Y')}",
            }
        )
    if role == EmployeeRole.HR:
        hr_period_start, hr_period_end = payroll_period_for(today)
        pending_final_entries = list(
            OvertimeEntry.objects.filter(
                status__in=[
                    OvertimeEntry.Status.MANAGER_APPROVED,
                    OvertimeEntry.Status.HR_APPROVED,
                    OvertimeEntry.Status.PAID,
                ],
                work_date__gte=hr_period_start,
                work_date__lte=hr_period_end,
            ).only("manager_final_hours", "calculated_hours")
        )
        context.update(
            {
                "employee_records": User.objects.filter(profile__role=EmployeeRole.EMPLOYEE).count(),
                "manager_records": User.objects.filter(profile__role=EmployeeRole.MANAGER).count(),
                "hr_records": User.objects.filter(profile__role=EmployeeRole.HR).count(),
                "pending_final_overtime": sum(
                    (
                        item.manager_final_hours
                        if item.manager_final_hours is not None
                        else item.calculated_hours
                        for item in pending_final_entries
                    ),
                    Decimal("0.00"),
                ),
                "hr_overtime_period_label": f"{hr_period_start.strftime('%d %b %Y')} - {hr_period_end.strftime('%d %b %Y')}",
            }
        )

    context["is_superuser"] = request.user.is_superuser
    if request.user.is_superuser:
        context.update(
            {
                "superuser_employee_records": User.objects.filter(profile__role=EmployeeRole.EMPLOYEE).count(),
                "superuser_manager_records": User.objects.filter(profile__role=EmployeeRole.MANAGER).count(),
                "superuser_hr_records": User.objects.filter(profile__role=EmployeeRole.HR).count(),
            }
        )
    return render(request, "accounts/dashboard.html", context)
