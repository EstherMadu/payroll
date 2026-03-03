import csv
import io
from datetime import date

from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.tokens import default_token_generator
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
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
from accounts.models import EmployeeDocument, EmployeeRole
from accounts.services.employee_csv_importer import EmployeeCsvImporter
from accounts.services.invite_email import send_password_setup_email
from claims.models import ClaimStatus, ExpenseClaim, PettyCashClaim
from overtime.models import OvertimeEntry, OvertimeRate, OvertimeRateStatus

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
        if role == EmployeeRole.EMPLOYEE:
            profile.manager = form.cleaned_data["manager"]
        else:
            profile.manager = None
        profile.save()
        _create_onboarding_document(user, form.cleaned_data)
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
        "department": profile.department,
        "phone_number": profile.phone_number,
        "current_site": profile.current_site,
        "site_status": profile.site_status,
        "site_transfer_notes": profile.site_transfer_notes,
        "residential_address": profile.residential_address,
        "next_of_kin_name": profile.next_of_kin_name,
        "next_of_kin_phone": profile.next_of_kin_phone,
    }
    profile_form = EmployeeProfileUpdateForm(prefix="profile", initial=profile_initial)
    document_form = EmployeeDocumentUploadForm(prefix="doc")

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "update_profile":
            profile_form = EmployeeProfileUpdateForm(request.POST, prefix="profile")
            if profile_form.is_valid():
                cleaned = profile_form.cleaned_data
                profile.department = cleaned.get("department", profile.department)
                profile.phone_number = cleaned.get("phone_number", "")
                profile.current_site = cleaned.get("current_site", "")
                profile.site_status = cleaned.get("site_status")
                profile.site_transfer_notes = cleaned.get("site_transfer_notes", "")
                profile.residential_address = cleaned.get("residential_address", "")
                profile.next_of_kin_name = cleaned.get("next_of_kin_name", "")
                profile.next_of_kin_phone = cleaned.get("next_of_kin_phone", "")
                profile.save()
                messages.success(request, "Profile updated successfully.")
                return redirect("my_profile")
        elif action == "upload_document":
            profile_form = EmployeeProfileUpdateForm(prefix="profile", initial=profile_initial)
            document_form = EmployeeDocumentUploadForm(request.POST, request.FILES, prefix="doc")
            if document_form.is_valid():
                employee_document = document_form.save(commit=False)
                employee_document.employee = request.user
                employee_document.save()
                messages.success(request, "Document uploaded.")
                return redirect("my_profile")

    documents = request.user.documents.all()
    return render(
        request,
        "accounts/my_profile.html",
        {
            "profile_form": profile_form,
            "document_form": document_form,
            "documents": documents,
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
    approved_overtime = OvertimeEntry.objects.filter(
        employee=employee_user,
        status__in=[OvertimeEntry.Status.HR_APPROVED, OvertimeEntry.Status.PAID],
    ).aggregate(hours=Sum("calculated_hours"), amount=Sum("total_amount"))
    approved_expense = ExpenseClaim.objects.filter(
        employee=employee_user,
        status__in=[ClaimStatus.HR_APPROVED, ClaimStatus.PAID],
    ).aggregate(total=Sum("amount"))
    approved_petty_cash = PettyCashClaim.objects.filter(
        employee=employee_user,
        status__in=[ClaimStatus.HR_APPROVED, ClaimStatus.PAID],
    ).aggregate(total=Sum("amount"))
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
            "approved_overtime_hours": approved_overtime["hours"] or 0,
            "approved_overtime_amount": approved_overtime["amount"] or 0,
            "approved_expense_total": approved_expense["total"] or 0,
            "approved_petty_cash_total": approved_petty_cash["total"] or 0,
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
            "Full Salary Expectation",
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
                profile.basic_salary,
                profile.residential_address,
                profile.next_of_kin_name,
                profile.next_of_kin_phone,
                employee_user.document_total,
            ]
        )
    return response


@login_required
def dashboard_view(request):
    role = request.user.profile.role
    today = timezone.localdate()
    month_start = today.replace(day=1)
    context = {"role": role}

    if role == EmployeeRole.EMPLOYEE:
        period_start, period_end = _payroll_period_for(today)
        # Keep the employee dashboard aligned with the HR payroll detail:
        # hours = manager-approved pipeline, amount = HR-approved payable amount.
        visible_overtime_qs = OvertimeEntry.objects.filter(
            employee=request.user,
            work_date__gte=period_start,
            work_date__lte=period_end,
            status__in=[
                OvertimeEntry.Status.MANAGER_APPROVED,
                OvertimeEntry.Status.HR_REJECTED,
                OvertimeEntry.Status.HR_APPROVED,
                OvertimeEntry.Status.PAID,
            ],
        )
        payable_overtime_qs = OvertimeEntry.objects.filter(
            employee=request.user,
            work_date__gte=period_start,
            work_date__lte=period_end,
            status__in=[OvertimeEntry.Status.HR_APPROVED, OvertimeEntry.Status.PAID],
        )
        claim_filter = Q(status=ClaimStatus.HR_APPROVED) | Q(status=ClaimStatus.PAID)
        manager = request.user.profile.manager
        manager_name = "-"
        if manager:
            manager_name = manager.get_full_name().strip() or manager.username
        context.update(
            {
                "month_overtime_hours": visible_overtime_qs.aggregate(total=Sum("calculated_hours"))["total"] or 0,
                "month_overtime_amount": payable_overtime_qs.aggregate(total=Sum("total_amount"))["total"] or 0,
                "month_expense_total": ExpenseClaim.objects.filter(
                    employee=request.user,
                    date__gte=period_start,
                    date__lte=period_end,
                ).filter(claim_filter).aggregate(total=Sum("amount"))["total"] or 0,
                "month_petty_cash_total": PettyCashClaim.objects.filter(
                    employee=request.user,
                    request_date__gte=period_start,
                    request_date__lte=period_end,
                ).filter(
                    Q(status=ClaimStatus.HR_APPROVED) | Q(status=ClaimStatus.PAID)
                ).aggregate(total=Sum("amount"))["total"] or 0,
                "recent_overtime": visible_overtime_qs.order_by("-work_date")[:5],
                "recent_expenses": ExpenseClaim.objects.filter(employee=request.user).order_by("-date")[:5],
                "recent_petty_cash": PettyCashClaim.objects.filter(employee=request.user).order_by("-request_date")[:5],
                "manager_name": manager_name,
                "current_site_name": request.user.profile.current_site or "-",
                "dashboard_period_label": f"{period_start.strftime('%d %b %Y')} - {period_end.strftime('%d %b %Y')}",
            }
        )
    elif role == EmployeeRole.MANAGER:
        team_user_ids = list(request.user.team_members.values_list("user_id", flat=True))
        context.update(
            {
                "pending_overtime": OvertimeEntry.objects.filter(
                    employee_id__in=team_user_ids,
                    status__in=[
                        OvertimeEntry.Status.SUBMITTED,
                        OvertimeEntry.Status.APPEALED,
                        OvertimeEntry.Status.HR_REJECTED,
                    ],
                ).count(),
                "pending_hr_contested_overtime": OvertimeEntry.objects.filter(
                    employee_id__in=team_user_ids,
                    status=OvertimeEntry.Status.HR_REJECTED,
                ).count(),
                "pending_expenses": ExpenseClaim.objects.filter(employee_id__in=team_user_ids, status=ClaimStatus.SUBMITTED).count(),
                "pending_petty_cash": PettyCashClaim.objects.filter(employee_id__in=team_user_ids, status=ClaimStatus.SUBMITTED).count(),
                "pending_rate_requests": OvertimeRate.objects.filter(created_by=request.user, status=OvertimeRateStatus.PENDING_HR).count(),
            }
        )
    else:
        context.update(
            {
                "employee_records": User.objects.filter(profile__role=EmployeeRole.EMPLOYEE).count(),
                "manager_records": User.objects.filter(profile__role=EmployeeRole.MANAGER).count(),
                "hr_records": User.objects.filter(profile__role=EmployeeRole.HR).count(),
                "pending_final_overtime": OvertimeEntry.objects.filter(status=OvertimeEntry.Status.MANAGER_APPROVED).count(),
                "pending_final_expenses": ExpenseClaim.objects.filter(status=ClaimStatus.MANAGER_APPROVED).count(),
                "pending_final_petty_cash": PettyCashClaim.objects.filter(status=ClaimStatus.MANAGER_APPROVED).count(),
                "pending_rate_approvals": OvertimeRate.objects.filter(status=OvertimeRateStatus.PENDING_HR).count(),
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
