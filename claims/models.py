from django.contrib.auth import get_user_model
from django.db import models
from django.utils import timezone

User = get_user_model()


class ClaimStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted"
    MANAGER_APPROVED = "MANAGER_APPROVED", "Manager Approved"
    MANAGER_REJECTED = "MANAGER_REJECTED", "Manager Rejected"
    HR_APPROVED = "HR_APPROVED", "HR Approved"
    HR_REJECTED = "HR_REJECTED", "HR Rejected"
    PAID = "PAID", "Paid"


class ExpenseCategory(models.TextChoices):
    TRANSPORT = "TRANSPORT", "Transport"
    SITE = "SITE", "Site Expense"
    OTHER = "OTHER", "Other"


class ExpenseClaim(models.Model):
    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name="expense_claims")
    date = models.DateField()
    category = models.CharField(max_length=20, choices=ExpenseCategory.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    description = models.TextField()
    receipt = models.FileField(upload_to="receipts/expense/")
    project_site = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=20, choices=ClaimStatus.choices, default=ClaimStatus.DRAFT)
    submitted_at = models.DateTimeField(null=True, blank=True)
    manager_approved_at = models.DateTimeField(null=True, blank=True)
    hr_approved_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-date", "-created_at")
        indexes = [
            models.Index(fields=("status",)),
            models.Index(fields=("date",)),
        ]

    def __str__(self):
        return f"Expense {self.employee} {self.amount} ({self.status})"

    def save(self, *args, **kwargs):
        if self.status == ClaimStatus.HR_APPROVED and not self.hr_approved_at:
            self.hr_approved_at = timezone.now()
        if self.status == ClaimStatus.PAID and not self.paid_at:
            self.paid_at = timezone.now()
        super().save(*args, **kwargs)


class PettyCashClaim(models.Model):
    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name="petty_cash_claims")
    request_date = models.DateField()
    purpose = models.CharField(max_length=255)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    receipt = models.FileField(upload_to="receipts/petty_cash/", blank=True, null=True)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=ClaimStatus.choices, default=ClaimStatus.DRAFT)
    submitted_at = models.DateTimeField(null=True, blank=True)
    manager_approved_at = models.DateTimeField(null=True, blank=True)
    hr_approved_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-request_date", "-created_at")
        indexes = [
            models.Index(fields=("status",)),
            models.Index(fields=("request_date",)),
        ]

    def __str__(self):
        return f"Petty Cash {self.employee} {self.amount} ({self.status})"

    def save(self, *args, **kwargs):
        if self.status == ClaimStatus.HR_APPROVED and not self.hr_approved_at:
            self.hr_approved_at = timezone.now()
        if self.status == ClaimStatus.PAID and not self.paid_at:
            self.paid_at = timezone.now()
        super().save(*args, **kwargs)


class ClaimApprovalLog(models.Model):
    class ClaimType(models.TextChoices):
        EXPENSE = "EXPENSE", "Expense"
        PETTY_CASH = "PETTY_CASH", "Petty Cash"

    class Action(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Submitted"
        MANAGER_APPROVED = "MANAGER_APPROVED", "Manager Approved"
        MANAGER_REJECTED = "MANAGER_REJECTED", "Manager Rejected"
        HR_APPROVED = "HR_APPROVED", "HR Approved"
        HR_REJECTED = "HR_REJECTED", "HR Rejected"
        PAID = "PAID", "Paid"

    claim_type = models.CharField(max_length=20, choices=ClaimType.choices)
    claim_id = models.PositiveIntegerField()
    actor = models.ForeignKey(User, on_delete=models.CASCADE)
    action = models.CharField(max_length=30, choices=Action.choices)
    comment = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-timestamp",)
        indexes = [models.Index(fields=("claim_type", "claim_id"))]

    def __str__(self):
        return f"{self.claim_type}#{self.claim_id} {self.action}"
