from django.contrib import admin

from overtime.models import OvertimeApprovalLog, OvertimeEntry, PublicHoliday


@admin.register(PublicHoliday)
class PublicHolidayAdmin(admin.ModelAdmin):
    list_display = ("date", "name")
    search_fields = ("name",)


@admin.register(OvertimeEntry)
class OvertimeEntryAdmin(admin.ModelAdmin):
    list_display = ("employee", "work_date", "overtime_type", "calculated_hours", "status", "reason", "approved_rate_used", "total_amount")
    list_filter = ("status", "overtime_type", "work_date")
    search_fields = ("employee__username", "employee__first_name", "employee__last_name")


@admin.register(OvertimeApprovalLog)
class OvertimeApprovalLogAdmin(admin.ModelAdmin):
    list_display = ("overtime", "actor", "action", "timestamp")
    list_filter = ("action", "timestamp")
