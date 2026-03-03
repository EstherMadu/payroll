from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import models

User = get_user_model()


class EmployeeRole(models.TextChoices):
    EMPLOYEE = "EMPLOYEE", "Employee"
    MANAGER = "MANAGER", "Manager"
    HR = "HR", "HR"


class SiteStatus(models.TextChoices):
    ASSIGNED = "ASSIGNED", "Assigned"
    TRANSFERRED = "TRANSFERRED", "Transferred"
    UNASSIGNED = "UNASSIGNED", "Unassigned"


class Department(models.Model):
    name = models.CharField(max_length=120, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name


class Site(models.Model):
    name = models.CharField(max_length=150, unique=True)
    display_name = models.CharField(max_length=200)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.display_name or self.name


class EmployeeProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    staff_id_number = models.CharField(max_length=50, unique=True, null=True, blank=True)
    id_card_number = models.CharField(max_length=50, unique=True, null=True, blank=True)
    department = models.CharField(max_length=120)
    job_title = models.CharField(max_length=120, blank=True)
    phone_number = models.CharField(max_length=30, blank=True)
    date_joined_company = models.DateField(null=True, blank=True)
    is_active_employee = models.BooleanField(default=True)
    basic_salary = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    current_site = models.CharField(max_length=150, blank=True)
    site_status = models.CharField(max_length=20, choices=SiteStatus.choices, default=SiteStatus.UNASSIGNED)
    site_transfer_notes = models.TextField(blank=True)
    residential_address = models.TextField(blank=True)
    next_of_kin_name = models.CharField(max_length=150, blank=True)
    next_of_kin_phone = models.CharField(max_length=30, blank=True)
    manager = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="team_members",
    )
    role = models.CharField(
        max_length=20,
        choices=EmployeeRole.choices,
        default=EmployeeRole.EMPLOYEE,
    )

    def clean(self):
        if self.role == EmployeeRole.EMPLOYEE and self.manager is None:
            raise ValidationError("Employees must have a manager.")
        if self.role == EmployeeRole.EMPLOYEE and not self.staff_id_number:
            raise ValidationError("Employees must have a staff ID number.")
        if self.manager and not hasattr(self.manager, "profile"):
            raise ValidationError("Selected manager must have a profile.")
        if self.manager and self.manager == self.user:
            raise ValidationError("User cannot be their own manager.")
        if self.site_status == SiteStatus.TRANSFERRED and not self.site_transfer_notes.strip():
            raise ValidationError("Transfer notes are required when site status is transferred.")

    @property
    def is_employee(self):
        return self.role == EmployeeRole.EMPLOYEE

    @property
    def is_manager(self):
        return self.role == EmployeeRole.MANAGER

    @property
    def is_hr(self):
        return self.role == EmployeeRole.HR

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} ({self.role})"


class EmployeeDocument(models.Model):
    class DocumentType(models.TextChoices):
        ID = "ID", "ID Document"
        CONTRACT = "CONTRACT", "Contract / Offer Letter"
        CERTIFICATE = "CERTIFICATE", "Certificate"
        CV = "CV", "CV / Resume"
        OTHER = "OTHER", "Other"

    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name="documents")
    title = models.CharField(max_length=150)
    document_type = models.CharField(max_length=20, choices=DocumentType.choices, default=DocumentType.OTHER)
    file = models.FileField(upload_to="employee_documents/")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-uploaded_at",)

    def __str__(self):
        return f"{self.employee} - {self.title}"
