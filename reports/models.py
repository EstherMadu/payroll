from decimal import Decimal

from django.conf import settings
from django.db import models


class PayrollDeduction(models.Model):
    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="payroll_deductions")
    year = models.PositiveIntegerField()
    month = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=120)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_payroll_deductions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-year", "-month", "-created_at")
        indexes = [
            models.Index(fields=("employee", "year", "month")),
            models.Index(fields=("year", "month")),
        ]

    def __str__(self):
        return f"{self.employee} deduction {self.year}-{self.month:02d} ({self.amount})"
