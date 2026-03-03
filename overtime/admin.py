from django.contrib import admin

from overtime.models import OvertimeApprovalLog, OvertimeEntry, OvertimeRate, PublicHoliday


@admin.register(PublicHoliday)
class PublicHolidayAdmin(admin.ModelAdmin):
    list_display = ("date", "name")
    search_fields = ("name",)


@admin.register(OvertimeRate)
class OvertimeRateAdmin(admin.ModelAdmin):
    list_display = ("employee", "proposed_rate", "approved_rate", "status", "effective_from", "created_by", "approved_by")
    list_filter = ("status", "effective_from")
    search_fields = ("employee__username", "employee__first_name", "employee__last_name")


@admin.register(OvertimeEntry)
class OvertimeEntryAdmin(admin.ModelAdmin):
    list_display = ("employee", "work_date", "overtime_type", "calculated_hours", "status", "reason", "approved_rate_used", "total_amount")
    list_filter = ("status", "overtime_type", "work_date")
    search_fields = ("employee__username", "employee__first_name", "employee__last_name")


@admin.register(OvertimeApprovalLog)
class OvertimeApprovalLogAdmin(admin.ModelAdmin):
    list_display = ("overtime", "actor", "action", "timestamp")
    list_filter = ("action", "timestamp")
