from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

User = get_user_model()


class EmployeeRole(models.TextChoices):
    EMPLOYEE = "EMPLOYEE", "Employee"
    MANAGER = "MANAGER", "Manager"
    HR = "HR", "HR"


class SiteStatus(models.TextChoices):
    ASSIGNED = "ASSIGNED", "Assigned"
    TRANSFERRED = "TRANSFERRED", "Transferred"
    UNASSIGNED = "UNASSIGNED", "Unassigned"


class NotificationCategory(models.TextChoices):
    INFO = "INFO", "Info"
    OVERTIME = "OVERTIME", "Overtime"
    PROFILE = "PROFILE", "Profile"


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
    state = models.CharField(max_length=120, default="Unassigned")
    daily_transport_rate = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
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

    class Meta:
        indexes = [
            models.Index(fields=("role", "is_active_employee")),
            models.Index(fields=("manager", "role")),
            models.Index(fields=("department",)),
            models.Index(fields=("current_site",)),
        ]

    def clean(self):
        if self.role in {EmployeeRole.EMPLOYEE, EmployeeRole.HR} and self.manager is None:
            raise ValidationError("Employees and HR staff must have a manager.")
        if self.role in {EmployeeRole.EMPLOYEE, EmployeeRole.HR} and not self.staff_id_number:
            raise ValidationError("Employees and HR staff must have a staff ID number.")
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


class SiteAssignmentHistory(models.Model):
    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name="site_assignments")
    site_name = models.CharField(max_length=150)
    state = models.CharField(max_length=120, blank=True)
    daily_transport_rate = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    site_status = models.CharField(max_length=20, choices=SiteStatus.choices, default=SiteStatus.ASSIGNED)
    notes = models.TextField(blank=True)
    changed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="changed_site_assignments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-effective_from", "-created_at")
        indexes = [
            models.Index(fields=("employee", "effective_from")),
            models.Index(fields=("employee", "effective_to")),
            models.Index(fields=("employee", "site_status", "effective_to")),
        ]

    def __str__(self):
        return f"{self.employee} - {self.site_name} ({self.effective_from})"


class StaffNotification(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="staff_notifications")
    category = models.CharField(max_length=20, choices=NotificationCategory.choices, default=NotificationCategory.INFO)
    title = models.CharField(max_length=160)
    message = models.TextField()
    link = models.CharField(max_length=255, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("user", "is_read", "created_at")),
            models.Index(fields=("user", "created_at")),
        ]

    def mark_read(self):
        if not self.is_read:
            self.is_read = True
            self.read_at = timezone.now()
            self.save(update_fields=["is_read", "read_at"])

    def __str__(self):
        return f"{self.user} - {self.title}"


def create_staff_notification(user, title, message, category=NotificationCategory.INFO, link=""):
    if not user:
        return None
    return StaffNotification.objects.create(
        user=user,
        category=category,
        title=title,
        message=message,
        link=link or "",
    )


def record_site_assignment(profile, changed_by=None):
    today = timezone.localdate()
    current_site = (profile.current_site or "").strip()
    open_assignment = (
        SiteAssignmentHistory.objects.filter(employee=profile.user, effective_to__isnull=True)
        .order_by("-effective_from", "-id")
        .first()
    )

    if not current_site:
        if open_assignment:
            open_assignment.effective_to = today
            open_assignment.save(update_fields=["effective_to"])
        return None

    site = Site.objects.filter(name=current_site).only("state", "daily_transport_rate").first()
    state = site.state if site else ""
    daily_transport_rate = site.daily_transport_rate if site else Decimal("0.00")
    notes = (profile.site_transfer_notes or "").strip()

    if open_assignment and open_assignment.site_name == current_site:
        changed_fields = []
        if open_assignment.state != state:
            open_assignment.state = state
            changed_fields.append("state")
        if open_assignment.daily_transport_rate != daily_transport_rate:
            open_assignment.daily_transport_rate = daily_transport_rate
            changed_fields.append("daily_transport_rate")
        if open_assignment.site_status != profile.site_status:
            open_assignment.site_status = profile.site_status
            changed_fields.append("site_status")
        if open_assignment.notes != notes:
            open_assignment.notes = notes
            changed_fields.append("notes")
        if changed_by and open_assignment.changed_by_id != changed_by.id:
            open_assignment.changed_by = changed_by
            changed_fields.append("changed_by")
        if changed_fields:
            open_assignment.save(update_fields=changed_fields)
        return open_assignment

    if open_assignment:
        open_assignment.effective_to = today
        open_assignment.save(update_fields=["effective_to"])

    return SiteAssignmentHistory.objects.create(
        employee=profile.user,
        site_name=current_site,
        state=state,
        daily_transport_rate=daily_transport_rate,
        effective_from=today,
        site_status=profile.site_status,
        notes=notes,
        changed_by=changed_by,
    )
