from django.contrib import admin

from .models import AuditLog, CashBox, CashCount, CashMovement, Employee, FaceVerification, Terminal


class ReadOnlyAdmin(admin.ModelAdmin):
    """Registros de evidencia: se pueden consultar pero no crear, cambiar ni borrar."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ("full_name", "document_id", "role", "can_withdraw", "can_approve", "is_active", "enrolled_at")
    list_filter = ("role", "is_active")
    search_fields = ("full_name", "document_id")


@admin.register(CashBox)
class CashBoxAdmin(admin.ModelAdmin):
    list_display = ("name", "branch", "balance", "max_balance", "dual_threshold", "is_active")
    readonly_fields = ("balance",)


@admin.register(Terminal)
class TerminalAdmin(admin.ModelAdmin):
    list_display = ("name", "cash_box", "is_active", "last_seen", "key_version")


@admin.register(CashMovement)
class CashMovementAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "cash_box", "kind", "amount", "status", "reason", "requester", "approver", "risk_score")
    list_filter = ("status", "kind", "category", "cash_box")


@admin.register(FaceVerification)
class FaceVerificationAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "movement", "step", "employee", "matched", "similarity", "reason")
    list_filter = ("step", "matched")


@admin.register(CashCount)
class CashCountAdmin(admin.ModelAdmin):
    list_display = ("created_at", "cash_box", "expected", "counted", "difference")


@admin.register(AuditLog)
class AuditLogAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "actor_label", "action", "target", "ip")
    list_filter = ("action",)
