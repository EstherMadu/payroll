from django.contrib import admin

from reports.models import PayrollDeduction


@admin.register(PayrollDeduction)
class PayrollDeductionAdmin(admin.ModelAdmin):
    list_display = ("employee", "year", "month", "title", "amount", "created_by", "created_at")
    list_filter = ("year", "month", "employee__profile__department")
    search_fields = ("employee__username", "employee__first_name", "employee__last_name", "title", "notes")
