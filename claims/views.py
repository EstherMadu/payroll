from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from accounts.models import EmployeeRole
from accounts.permissions import is_manager_of, role_required
from claims.forms import ClaimActionForm, ExpenseClaimForm, PettyCashClaimForm
from claims.models import ClaimApprovalLog, ClaimStatus, ExpenseClaim, PettyCashClaim


def _add_log(claim_type, claim_id, actor, action, comment=""):
    ClaimApprovalLog.objects.create(
        claim_type=claim_type,
        claim_id=claim_id,
        actor=actor,
        action=action,
        comment=comment or "",
    )


def _team_user_ids(manager):
    return manager.team_members.values_list("user_id", flat=True)


def _can_view_claim(user, employee):
    role = user.profile.role
    if role == EmployeeRole.HR:
        return True
    if role == EmployeeRole.EMPLOYEE:
        return user.id == employee.id
    return is_manager_of(user, employee)


@login_required
def expense_list(request):
    role = request.user.profile.role
    if role == EmployeeRole.EMPLOYEE:
        claims_qs = ExpenseClaim.objects.filter(employee=request.user)
    elif role == EmployeeRole.MANAGER:
        claims_qs = ExpenseClaim.objects.filter(employee_id__in=_team_user_ids(request.user))
    else:
        claims_qs = ExpenseClaim.objects.all()
    claims_qs = claims_qs.select_related("employee").order_by("-date", "-created_at")
    paginator = Paginator(claims_qs, 50)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(request, "claims/expense_list.html", {"claims": page_obj.object_list, "page_obj": page_obj})


@login_required
def expense_detail(request, pk):
    claim = get_object_or_404(ExpenseClaim, pk=pk)
    if not _can_view_claim(request.user, claim.employee):
        messages.error(request, "You do not have access to this claim.")
        return redirect("claims:expense_list")
    logs = ClaimApprovalLog.objects.filter(
        claim_type=ClaimApprovalLog.ClaimType.EXPENSE,
        claim_id=claim.id,
    ).select_related("actor")
    return render(
        request,
        "claims/claim_detail.html",
        {"claim": claim, "logs": logs, "claim_kind": "Expense"},
    )


@login_required
@role_required(EmployeeRole.EMPLOYEE)
def expense_create(request):
    form = ExpenseClaimForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        claim = form.save(commit=False)
        claim.employee = request.user
        if request.POST.get("action") == "submit":
            claim.status = ClaimStatus.SUBMITTED
            claim.submitted_at = timezone.now()
        claim.save()
        if claim.status == ClaimStatus.SUBMITTED:
            _add_log(ClaimApprovalLog.ClaimType.EXPENSE, claim.id, request.user, ClaimApprovalLog.Action.SUBMITTED)
        messages.success(request, "Expense claim saved.")
        return redirect("claims:expense_list")
    return render(request, "claims/expense_form.html", {"form": form, "claim": None})


@login_required
@role_required(EmployeeRole.EMPLOYEE)
def expense_update(request, pk):
    claim = get_object_or_404(ExpenseClaim, pk=pk, employee=request.user)
    if claim.status not in {ClaimStatus.DRAFT, ClaimStatus.SUBMITTED, ClaimStatus.MANAGER_REJECTED, ClaimStatus.HR_REJECTED}:
        messages.error(request, "This claim is locked and cannot be edited.")
        return redirect("claims:expense_list")

    form = ExpenseClaimForm(request.POST or None, request.FILES or None, instance=claim)
    if request.method == "POST" and form.is_valid():
        updated_claim = form.save(commit=False)
        if request.POST.get("action") == "submit":
            updated_claim.status = ClaimStatus.SUBMITTED
            updated_claim.submitted_at = timezone.now()
        updated_claim.save()
        if updated_claim.status == ClaimStatus.SUBMITTED:
            _add_log(ClaimApprovalLog.ClaimType.EXPENSE, updated_claim.id, request.user, ClaimApprovalLog.Action.SUBMITTED)
        messages.success(request, "Expense claim updated.")
        return redirect("claims:expense_list")
    return render(request, "claims/expense_form.html", {"form": form, "claim": claim})


@login_required
@role_required(EmployeeRole.MANAGER)
def expense_manager_review(request, pk):
    claim = get_object_or_404(ExpenseClaim, pk=pk)
    if not is_manager_of(request.user, claim.employee):
        messages.error(request, "You can only review claims for your direct reports.")
        return redirect("claims:expense_list")
    if claim.status != ClaimStatus.SUBMITTED:
        messages.error(request, "Only submitted claims can be reviewed.")
        return redirect("claims:expense_list")

    form = ClaimActionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        decision = form.cleaned_data["decision"]
        comment = form.cleaned_data["comment"]
        if decision == "approve":
            claim.status = ClaimStatus.MANAGER_APPROVED
            claim.manager_approved_at = timezone.now()
            action = ClaimApprovalLog.Action.MANAGER_APPROVED
        else:
            claim.status = ClaimStatus.MANAGER_REJECTED
            action = ClaimApprovalLog.Action.MANAGER_REJECTED
        claim.save()
        _add_log(ClaimApprovalLog.ClaimType.EXPENSE, claim.id, request.user, action, comment)
        messages.success(request, "Decision recorded.")
        return redirect("claims:expense_list")
    return render(request, "claims/claim_review.html", {"form": form, "claim": claim, "review_type": "Manager", "claim_kind": "Expense"})


@login_required
@role_required(EmployeeRole.HR)
def expense_hr_review(request, pk):
    claim = get_object_or_404(ExpenseClaim, pk=pk, status=ClaimStatus.MANAGER_APPROVED)
    form = ClaimActionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        decision = form.cleaned_data["decision"]
        comment = form.cleaned_data["comment"]
        if decision == "approve":
            claim.status = ClaimStatus.HR_APPROVED
            action = ClaimApprovalLog.Action.HR_APPROVED
        else:
            claim.status = ClaimStatus.HR_REJECTED
            action = ClaimApprovalLog.Action.HR_REJECTED
        claim.save()
        _add_log(ClaimApprovalLog.ClaimType.EXPENSE, claim.id, request.user, action, comment)
        messages.success(request, "HR decision saved.")
        return redirect("claims:expense_list")
    return render(request, "claims/claim_review.html", {"form": form, "claim": claim, "review_type": "HR", "claim_kind": "Expense"})


@login_required
@role_required(EmployeeRole.HR)
def expense_mark_paid(request, pk):
    claim = get_object_or_404(ExpenseClaim, pk=pk, status=ClaimStatus.HR_APPROVED)
    claim.status = ClaimStatus.PAID
    claim.save()
    _add_log(ClaimApprovalLog.ClaimType.EXPENSE, claim.id, request.user, ClaimApprovalLog.Action.PAID)
    messages.success(request, "Expense claim marked as paid.")
    return redirect("claims:expense_list")


@login_required
def petty_cash_list(request):
    role = request.user.profile.role
    if role == EmployeeRole.EMPLOYEE:
        claims_qs = PettyCashClaim.objects.filter(employee=request.user)
    elif role == EmployeeRole.MANAGER:
        claims_qs = PettyCashClaim.objects.filter(employee_id__in=_team_user_ids(request.user))
    else:
        claims_qs = PettyCashClaim.objects.all()
    claims_qs = claims_qs.select_related("employee").order_by("-request_date", "-created_at")
    paginator = Paginator(claims_qs, 50)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(request, "claims/petty_cash_list.html", {"claims": page_obj.object_list, "page_obj": page_obj})


@login_required
def petty_cash_detail(request, pk):
    claim = get_object_or_404(PettyCashClaim, pk=pk)
    if not _can_view_claim(request.user, claim.employee):
        messages.error(request, "You do not have access to this claim.")
        return redirect("claims:petty_cash_list")
    logs = ClaimApprovalLog.objects.filter(
        claim_type=ClaimApprovalLog.ClaimType.PETTY_CASH,
        claim_id=claim.id,
    ).select_related("actor")
    return render(
        request,
        "claims/claim_detail.html",
        {"claim": claim, "logs": logs, "claim_kind": "Petty Cash"},
    )


@login_required
@role_required(EmployeeRole.EMPLOYEE)
def petty_cash_create(request):
    form = PettyCashClaimForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        claim = form.save(commit=False)
        claim.employee = request.user
        if request.POST.get("action") == "submit":
            claim.status = ClaimStatus.SUBMITTED
            claim.submitted_at = timezone.now()
        claim.save()
        if claim.status == ClaimStatus.SUBMITTED:
            _add_log(ClaimApprovalLog.ClaimType.PETTY_CASH, claim.id, request.user, ClaimApprovalLog.Action.SUBMITTED)
        messages.success(request, "Petty cash claim saved.")
        return redirect("claims:petty_cash_list")
    return render(request, "claims/petty_cash_form.html", {"form": form, "claim": None})


@login_required
@role_required(EmployeeRole.EMPLOYEE)
def petty_cash_update(request, pk):
    claim = get_object_or_404(PettyCashClaim, pk=pk, employee=request.user)
    if claim.status not in {ClaimStatus.DRAFT, ClaimStatus.SUBMITTED, ClaimStatus.MANAGER_REJECTED, ClaimStatus.HR_REJECTED}:
        messages.error(request, "This petty cash claim is locked and cannot be edited.")
        return redirect("claims:petty_cash_list")

    form = PettyCashClaimForm(request.POST or None, request.FILES or None, instance=claim)
    if request.method == "POST" and form.is_valid():
        updated_claim = form.save(commit=False)
        if request.POST.get("action") == "submit":
            updated_claim.status = ClaimStatus.SUBMITTED
            updated_claim.submitted_at = timezone.now()
        updated_claim.save()
        if updated_claim.status == ClaimStatus.SUBMITTED:
            _add_log(ClaimApprovalLog.ClaimType.PETTY_CASH, updated_claim.id, request.user, ClaimApprovalLog.Action.SUBMITTED)
        messages.success(request, "Petty cash claim updated.")
        return redirect("claims:petty_cash_list")
    return render(request, "claims/petty_cash_form.html", {"form": form, "claim": claim})


@login_required
@role_required(EmployeeRole.MANAGER)
def petty_cash_manager_review(request, pk):
    claim = get_object_or_404(PettyCashClaim, pk=pk)
    if not is_manager_of(request.user, claim.employee):
        messages.error(request, "You can only review claims for your direct reports.")
        return redirect("claims:petty_cash_list")
    if claim.status != ClaimStatus.SUBMITTED:
        messages.error(request, "Only submitted claims can be reviewed.")
        return redirect("claims:petty_cash_list")

    form = ClaimActionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        decision = form.cleaned_data["decision"]
        comment = form.cleaned_data["comment"]
        if decision == "approve":
            claim.status = ClaimStatus.MANAGER_APPROVED
            claim.manager_approved_at = timezone.now()
            action = ClaimApprovalLog.Action.MANAGER_APPROVED
        else:
            claim.status = ClaimStatus.MANAGER_REJECTED
            action = ClaimApprovalLog.Action.MANAGER_REJECTED
        claim.save()
        _add_log(ClaimApprovalLog.ClaimType.PETTY_CASH, claim.id, request.user, action, comment)
        messages.success(request, "Decision recorded.")
        return redirect("claims:petty_cash_list")
    return render(request, "claims/claim_review.html", {"form": form, "claim": claim, "review_type": "Manager", "claim_kind": "Petty Cash"})


@login_required
@role_required(EmployeeRole.HR)
def petty_cash_hr_review(request, pk):
    claim = get_object_or_404(PettyCashClaim, pk=pk, status=ClaimStatus.MANAGER_APPROVED)
    form = ClaimActionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        decision = form.cleaned_data["decision"]
        comment = form.cleaned_data["comment"]
        if decision == "approve":
            claim.status = ClaimStatus.HR_APPROVED
            action = ClaimApprovalLog.Action.HR_APPROVED
        else:
            claim.status = ClaimStatus.HR_REJECTED
            action = ClaimApprovalLog.Action.HR_REJECTED
        claim.save()
        _add_log(ClaimApprovalLog.ClaimType.PETTY_CASH, claim.id, request.user, action, comment)
        messages.success(request, "HR decision saved.")
        return redirect("claims:petty_cash_list")
    return render(request, "claims/claim_review.html", {"form": form, "claim": claim, "review_type": "HR", "claim_kind": "Petty Cash"})


@login_required
@role_required(EmployeeRole.HR)
def petty_cash_mark_paid(request, pk):
    claim = get_object_or_404(PettyCashClaim, pk=pk, status=ClaimStatus.HR_APPROVED)
    claim.status = ClaimStatus.PAID
    claim.save()
    _add_log(ClaimApprovalLog.ClaimType.PETTY_CASH, claim.id, request.user, ClaimApprovalLog.Action.PAID)
    messages.success(request, "Petty cash claim marked as paid.")
    return redirect("claims:petty_cash_list")
