import math
from datetime import datetime, time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

User = get_user_model()


class OvertimeType(models.TextChoices):
    WEEKDAY = "WEEKDAY", "Weekday"
    WEEKEND = "WEEKEND", "Weekend"
    HOLIDAY = "HOLIDAY", "Public Holiday"


class OvertimeRateStatus(models.TextChoices):
    PENDING_HR = "PENDING_HR", "Pending HR"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"


class PublicHoliday(models.Model):
    date = models.DateField(unique=True)
    name = models.CharField(max_length=120)

    class Meta:
        ordering = ("date",)

    def __str__(self):
        return f"{self.name} ({self.date})"


class OvertimeRate(models.Model):
    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name="overtime_rates")
    proposed_rate = models.DecimalField(max_digits=10, decimal_places=2)
    approved_rate = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=OvertimeRateStatus.choices,
        default=OvertimeRateStatus.PENDING_HR,
    )
    effective_from = models.DateField()
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name="rate_proposals")
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_overtime_rates",
    )
    rejection_reason = models.TextField(blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-effective_from", "-created_at")

    def __str__(self):
        return f"{self.employee} {self.proposed_rate} ({self.status})"

    @classmethod
    def active_rate_for(cls, employee, as_of_date):
        rate = (
            cls.objects.filter(
                employee=employee,
                status=OvertimeRateStatus.APPROVED,
                effective_from__lte=as_of_date,
            )
            .order_by("-effective_from", "-approved_at", "-id")
            .first()
        )
        if not rate:
            return None
        return rate.approved_rate or rate.proposed_rate


class AttendanceRecord(models.Model):
    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name="attendance_records")
    work_date = models.DateField()
    is_present = models.BooleanField(default=True)
    recorded_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recorded_attendance_entries",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-work_date", "-updated_at")
        constraints = [
            models.UniqueConstraint(fields=("employee", "work_date"), name="unique_attendance_day_per_employee")
        ]
        indexes = [
            models.Index(fields=("work_date",)),
            models.Index(fields=("is_present",)),
        ]

    def __str__(self):
        status = "Present" if self.is_present else "Absent"
        return f"{self.employee} - {self.work_date} ({status})"


class OvertimeEntry(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED = "SUBMITTED", "Submitted"
        APPEALED = "APPEALED", "Appealed (Pending Manager)"
        MANAGER_APPROVED = "MANAGER_APPROVED", "Manager Approved"
        MANAGER_REJECTED = "MANAGER_REJECTED", "Manager Rejected"
        HR_APPROVED = "HR_APPROVED", "HR Approved"
        HR_REJECTED = "HR_REJECTED", "HR Contested"
        PAID = "PAID", "Paid"

    employee = models.ForeignKey(User, on_delete=models.CASCADE, related_name="overtime_entries")
    work_date = models.DateField()
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    reason = models.CharField(max_length=255, blank=True)
    fixed_hours = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"))
    additional_hours = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"))
    calculated_hours = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0.00"))
    manager_final_hours = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    manager_adjustment_comment = models.TextField(blank=True)
    manager_adjusted_at = models.DateTimeField(null=True, blank=True)
    overtime_type = models.CharField(max_length=12, choices=OvertimeType.choices, default=OvertimeType.WEEKDAY)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    approved_rate_used = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    submitted_at = models.DateTimeField(null=True, blank=True)
    manager_approved_at = models.DateTimeField(null=True, blank=True)
    hr_approved_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-work_date", "-created_at")
        constraints = [
            models.UniqueConstraint(fields=("employee", "work_date"), name="unique_overtime_day_per_employee")
        ]
        indexes = [
            models.Index(fields=("status",)),
            models.Index(fields=("work_date",)),
            models.Index(fields=("status", "work_date", "employee")),
            models.Index(fields=("employee", "status", "work_date")),
        ]

    def __str__(self):
        return f"{self.employee} - {self.work_date} ({self.calculated_hours}h)"

    @property
    def final_hours(self):
        return self.manager_final_hours if self.manager_final_hours is not None else self.calculated_hours

    @property
    def was_adjusted_by_manager(self):
        if self.manager_final_hours is None:
            return False
        return self.manager_final_hours != self.calculated_hours

    def _is_public_holiday(self):
        return PublicHoliday.objects.filter(date=self.work_date).exists()

    def _calculate_weekday_hours(self):
        if not self.end_time or self.end_time < time(17, 0):
            return Decimal("0.00"), Decimal("0.00"), Decimal("0.00")

        if self.end_time == time(17, 0):
            return Decimal("1.00"), Decimal("0.00"), Decimal("1.00")

        five_pm = datetime.combine(self.work_date, time(17, 0))
        end_dt = datetime.combine(self.work_date, self.end_time)
        diff_minutes = int((end_dt - five_pm).total_seconds() // 60)
        if diff_minutes <= 0:
            return Decimal("1.00"), Decimal("0.00"), Decimal("1.00")

        # Additional overtime is counted in full-hour blocks above 5:00 PM.
        additional_hours_int = math.ceil(diff_minutes / 60)
        fixed = Decimal("1.00")
        additional = Decimal(str(additional_hours_int)).quantize(Decimal("0.01"))
        return fixed, additional, (fixed + additional).quantize(Decimal("0.01"))

    def calculate_hours(self):
        if self._is_public_holiday():
            self.overtime_type = OvertimeType.HOLIDAY
            self.fixed_hours = Decimal("12.00")
            self.additional_hours = Decimal("0.00")
            self.calculated_hours = Decimal("12.00")
            return
        if self.work_date.weekday() >= 5:
            self.overtime_type = OvertimeType.WEEKEND
            self.fixed_hours = Decimal("12.00")
            self.additional_hours = Decimal("0.00")
            self.calculated_hours = Decimal("12.00")
            return

        self.overtime_type = OvertimeType.WEEKDAY
        fixed, additional, total = self._calculate_weekday_hours()
        self.fixed_hours = fixed
        self.additional_hours = additional
        self.calculated_hours = total

    def apply_approved_rate(self):
        if self.status not in {self.Status.MANAGER_APPROVED, self.Status.HR_APPROVED}:
            return
        if self.approved_rate_used is not None:
            self.total_amount = (self.final_hours * self.approved_rate_used).quantize(Decimal("0.01"))
            return
        rate = OvertimeRate.active_rate_for(self.employee, self.work_date)
        self.approved_rate_used = rate or Decimal("0.00")
        self.total_amount = (self.final_hours * self.approved_rate_used).quantize(Decimal("0.01"))

    def clean(self):
        if self.status in {self.Status.SUBMITTED, self.Status.MANAGER_APPROVED, self.Status.HR_APPROVED}:
            if not self.work_date:
                raise ValidationError("Work date is required.")
            if self.work_date.weekday() < 5 and not self.end_time:
                raise ValidationError("End time is required for weekday overtime entries.")
        if self.end_time and self.start_time and self.end_time < self.start_time:
            raise ValidationError("End time cannot be earlier than start time.")

    def save(self, *args, **kwargs):
        self.calculate_hours()
        if self.status in {self.Status.MANAGER_APPROVED, self.Status.HR_APPROVED}:
            self.apply_approved_rate()
        if self.status == self.Status.HR_APPROVED:
            if not self.hr_approved_at:
                self.hr_approved_at = timezone.now()
        if self.status == self.Status.PAID and not self.paid_at:
            self.paid_at = timezone.now()
        super().save(*args, **kwargs)


class OvertimeApprovalLog(models.Model):
    class Action(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Submitted"
        APPEALED = "APPEALED", "Appealed"
        MANAGER_APPROVED = "MANAGER_APPROVED", "Manager Approved"
        MANAGER_REJECTED = "MANAGER_REJECTED", "Manager Rejected"
        HR_APPROVED = "HR_APPROVED", "HR Approved"
        HR_REJECTED = "HR_REJECTED", "HR Contested"
        PAID = "PAID", "Paid"

    overtime = models.ForeignKey(OvertimeEntry, on_delete=models.CASCADE, related_name="approval_logs")
    actor = models.ForeignKey(User, on_delete=models.CASCADE)
    action = models.CharField(max_length=30, choices=Action.choices)
    comment = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-timestamp",)

    def __str__(self):
        return f"{self.overtime} {self.action} by {self.actor}"
