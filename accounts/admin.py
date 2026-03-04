from django.contrib import admin

from accounts.models import Department, EmployeeDocument, EmployeeProfile, Site, SiteAssignmentHistory, StaffNotification


@admin.register(EmployeeProfile)
class EmployeeProfileAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "staff_id_number",
        "role",
        "department",
        "current_site",
        "site_status",
        "manager",
        "is_active_employee",
    )
    list_filter = ("role", "department", "site_status", "is_active_employee")
    search_fields = ("staff_id_number", "id_card_number", "user__username", "user__first_name", "user__last_name")


@admin.register(EmployeeDocument)
class EmployeeDocumentAdmin(admin.ModelAdmin):
    list_display = ("employee", "title", "document_type", "uploaded_at")
    list_filter = ("document_type",)
    search_fields = ("employee__username", "employee__first_name", "employee__last_name", "title")


@admin.register(Site)
class SiteAdmin(admin.ModelAdmin):
    list_display = ("name", "display_name", "state", "daily_transport_rate", "is_active")
    list_filter = ("state", "is_active")
    search_fields = ("name", "display_name")


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name",)


@admin.register(SiteAssignmentHistory)
class SiteAssignmentHistoryAdmin(admin.ModelAdmin):
    list_display = ("employee", "site_name", "state", "daily_transport_rate", "effective_from", "effective_to", "site_status")
    list_filter = ("state", "site_status")
    search_fields = ("employee__username", "employee__first_name", "employee__last_name", "site_name")


@admin.register(StaffNotification)
class StaffNotificationAdmin(admin.ModelAdmin):
    list_display = ("user", "category", "title", "is_read", "created_at")
    list_filter = ("category", "is_read")
    search_fields = ("user__username", "user__first_name", "user__last_name", "title", "message")
