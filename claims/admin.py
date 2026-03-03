from django.contrib import admin

from claims.models import ClaimApprovalLog, ExpenseClaim, PettyCashClaim


@admin.register(ExpenseClaim)
class ExpenseClaimAdmin(admin.ModelAdmin):
    list_display = ("employee", "date", "category", "amount", "status", "submitted_at")
    list_filter = ("status", "category", "date")
    search_fields = ("employee__username", "employee__first_name", "employee__last_name")


@admin.register(PettyCashClaim)
class PettyCashClaimAdmin(admin.ModelAdmin):
    list_display = ("employee", "request_date", "amount", "status", "submitted_at")
    list_filter = ("status", "request_date")
    search_fields = ("employee__username", "employee__first_name", "employee__last_name")


@admin.register(ClaimApprovalLog)
class ClaimApprovalLogAdmin(admin.ModelAdmin):
    list_display = ("claim_type", "claim_id", "actor", "action", "timestamp")
    list_filter = ("claim_type", "action")
