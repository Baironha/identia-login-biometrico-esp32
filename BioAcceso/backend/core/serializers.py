from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import serializers

from .authentication import AUDITOR_GROUP, TERMINAL_GROUP
from .models import (AuditLog, CashBox, CashCount, CashMovement, CloudSyncTask, Employee, FaceVerification, Terminal,
                     UserProfile, account_status)
from .risk import EXPLANATIONS, withdrawn_today

BIOMETRIC_STAGES = ("left_profile", "right_profile", "front")

MONEY = dict(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))


class EmployeeSerializer(serializers.ModelSerializer):
    is_enrolled = serializers.BooleanField(read_only=True)
    role_label = serializers.CharField(source="get_role_display", read_only=True)
    withdrawn_today = serializers.SerializerMethodField()

    class Meta:
        model = Employee
        fields = [
            "id", "full_name", "document_id", "role", "role_label", "can_withdraw", "can_approve",
            "single_limit", "daily_limit", "withdrawn_today", "is_active", "consent_accepted", "consent_at",
            "is_enrolled", "enrolled_at", "created_at",
        ]
        read_only_fields = ["consent_at", "enrolled_at", "created_at"]

    def get_withdrawn_today(self, obj):
        return f"{withdrawn_today(obj):.2f}"

    def validate_full_name(self, value):
        value = value.strip()
        if len(value) < 3:
            raise serializers.ValidationError("Nombre demasiado corto")
        return value

    def validate(self, data):
        single = data.get("single_limit", getattr(self.instance, "single_limit", None))
        daily = data.get("daily_limit", getattr(self.instance, "daily_limit", None))
        if single is not None and daily is not None and single > daily:
            raise serializers.ValidationError({"single_limit": "El límite por retiro no puede superar el límite diario"})
        for f in ("single_limit", "daily_limit"):
            if f in data and data[f] < 0:
                raise serializers.ValidationError({f: "No puede ser negativo"})
        return data


class TerminalBriefSerializer(serializers.ModelSerializer):
    is_online = serializers.BooleanField(read_only=True)

    class Meta:
        model = Terminal
        fields = ["id", "name", "is_active", "is_online", "last_seen"]


class CashBoxSerializer(serializers.ModelSerializer):
    terminals = TerminalBriefSerializer(many=True, read_only=True)

    class Meta:
        model = CashBox
        fields = [
            "id", "name", "branch", "currency", "balance", "max_balance", "dual_threshold",
            "is_active", "terminals", "created_at",
        ]
        # El saldo solo cambia con movimientos (reposición, retiro o ajuste)
        read_only_fields = ["balance", "created_at"]

    def validate(self, data):
        for f in ("max_balance", "dual_threshold"):
            if f in data and data[f] <= 0:
                raise serializers.ValidationError({f: "Debe ser mayor que cero"})
        return data


class TerminalSerializer(serializers.ModelSerializer):
    is_online = serializers.BooleanField(read_only=True)
    cash_box_name = serializers.CharField(source="cash_box.name", read_only=True)

    class Meta:
        model = Terminal
        fields = [
            "id", "name", "cash_box", "cash_box_name", "is_active", "key_version", "is_online", "last_seen",
            "last_ip", "last_rssi", "last_temperature", "firmware", "created_at",
        ]
        read_only_fields = [
            "key_version", "last_seen", "last_ip", "last_rssi", "last_temperature", "firmware", "created_at",
        ]


def user_display_name(user):
    profile = getattr(user, "profile", None)
    try:
        name = profile.full_name if profile else ""
    except Exception:
        name = ""
    return name or user.get_full_name() or user.get_username()


class FaceVerificationSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    step_label = serializers.CharField(source="get_step_display", read_only=True)
    reason_label = serializers.SerializerMethodField()

    class Meta:
        model = FaceVerification
        fields = [
            "id", "step", "step_label", "employee", "employee_name", "matched", "similarity", "quality",
            "reason", "reason_label", "created_at",
        ]

    def get_reason_label(self, obj):
        return dict(CashMovement.Reason.choices).get(obj.reason, obj.reason)

    def get_employee_name(self, obj):
        if obj.employee_id:
            return obj.employee.full_name
        return user_display_name(obj.user) if obj.user_id else None


class CashMovementSerializer(serializers.ModelSerializer):
    cash_box_name = serializers.CharField(source="cash_box.name", read_only=True)
    terminal_name = serializers.CharField(source="terminal.name", read_only=True, default=None)
    requester_name = serializers.SerializerMethodField()
    approver_name = serializers.CharField(source="approver.full_name", read_only=True, default=None)
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    category_label = serializers.CharField(source="get_category_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    reason_label = serializers.CharField(source="get_reason_display", read_only=True)

    class Meta:
        model = CashMovement
        fields = [
            "id", "cash_box", "cash_box_name", "terminal", "terminal_name", "kind", "kind_label", "direction",
            "amount", "category", "category_label", "note", "status", "status_label", "reason", "reason_label",
            "requester", "requester_name", "approver", "approver_name", "requires_dual", "risk_score",
            "risk_flags", "balance_before", "balance_after", "sequence", "hash", "created_at", "decided_at",
            "latency_ms", "capture_source",
        ]

    def get_requester_name(self, obj):
        """Empleado identificado en la terminal o, si el retiro se pidió en el panel, la cuenta verificada."""
        if obj.requester_id:
            return obj.requester.full_name
        if obj.kind == CashMovement.Kind.WITHDRAWAL and obj.created_by_user_id:
            return user_display_name(obj.created_by_user)
        return None


class CashMovementDetailSerializer(CashMovementSerializer):
    verifications = FaceVerificationSerializer(many=True, read_only=True)
    prev_hash = serializers.CharField(read_only=True)
    risk_explanations = serializers.SerializerMethodField()
    created_by = serializers.CharField(source="created_by_user.username", read_only=True, default=None)

    class Meta(CashMovementSerializer.Meta):
        fields = CashMovementSerializer.Meta.fields + [
            "prev_hash", "verifications", "risk_explanations", "created_by", "expires_at",
        ]

    def get_risk_explanations(self, obj):
        return [{"flag": f, "text": EXPLANATIONS.get(f, f)} for f in obj.risk_flags]


class CashCountSerializer(serializers.ModelSerializer):
    cash_box_name = serializers.CharField(source="cash_box.name", read_only=True)
    counted_by_name = serializers.CharField(source="counted_by.full_name", read_only=True, default=None)
    registered_by_name = serializers.CharField(source="registered_by.username", read_only=True, default=None)

    class Meta:
        model = CashCount
        fields = [
            "id", "cash_box", "cash_box_name", "expected", "counted", "difference", "counted_by",
            "counted_by_name", "registered_by_name", "note", "adjustment", "created_at",
        ]


class AuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = ["id", "created_at", "actor_label", "action", "target", "ip", "user_agent", "details"]


# --------------------------------------------------------------------------
# Entradas de acciones
# --------------------------------------------------------------------------
class ImageSerializer(serializers.Serializer):
    image = serializers.CharField(help_text="Imagen JPEG/PNG en base64")


class HeartbeatSerializer(serializers.Serializer):
    rssi = serializers.IntegerField(required=False, min_value=-120, max_value=0)
    temperature = serializers.FloatField(required=False, min_value=-40, max_value=125)
    firmware = serializers.CharField(required=False, max_length=40)
    free_heap = serializers.IntegerField(required=False, min_value=0, max_value=16_000_000)
    uptime_s = serializers.IntegerField(required=False, min_value=0, max_value=2_000_000_000)
    rtt_ms = serializers.IntegerField(required=False, min_value=0, max_value=600_000)


class WithdrawalSerializer(serializers.Serializer):
    amount = serializers.DecimalField(**MONEY)
    category = serializers.ChoiceField(choices=CashMovement.Category.choices, default=CashMovement.Category.PETTY)
    note = serializers.CharField(required=False, allow_blank=True, max_length=200, default="")


class ReplenishSerializer(serializers.Serializer):
    amount = serializers.DecimalField(**MONEY)
    note = serializers.CharField(required=False, allow_blank=True, max_length=200, default="")


class CountInputSerializer(serializers.Serializer):
    counted = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0"))
    note = serializers.CharField(required=False, allow_blank=True, max_length=200, default="")


class UserSerializer(serializers.ModelSerializer):
    mfa_enabled = serializers.SerializerMethodField()
    role = serializers.SerializerMethodField()
    face_login_enabled = serializers.SerializerMethodField()

    class Meta:
        model = get_user_model()
        fields = ["id", "username", "first_name", "last_name", "email", "is_staff", "role", "mfa_enabled",
                  "face_login_enabled", "last_login"]

    def get_mfa_enabled(self, user):
        return bool(getattr(user, "mfa", None) and user.mfa.enabled)

    def get_face_login_enabled(self, user):
        return user.biometric_templates.filter(stage__in=BIOMETRIC_STAGES).count() == len(BIOMETRIC_STAGES)

    def get_role(self, user):
        if account_status(user) != UserProfile.Status.ACTIVE:
            return "pending"
        if user.is_staff:
            return "admin"
        if user.groups.filter(name=TERMINAL_GROUP).exists():
            return "terminal"
        return "auditor" if user.groups.filter(name=AUDITOR_GROUP).exists() else "viewer"


class AccountSerializer(serializers.ModelSerializer):
    """Cuenta del panel vista por un administrador (página Usuarios)."""

    full_name = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    role = serializers.SerializerMethodField()
    registered_via = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField(source="date_joined", read_only=True)
    templates = serializers.SerializerMethodField()
    cloud = serializers.SerializerMethodField()
    rejection_reason = serializers.SerializerMethodField()

    class Meta:
        model = get_user_model()
        fields = ["id", "email", "full_name", "status", "role", "registered_via", "created_at", "last_login",
                  "templates", "cloud", "rejection_reason"]

    def _profile(self, user):
        try:
            return user.profile
        except UserProfile.DoesNotExist:
            return None

    def get_full_name(self, user):
        p = self._profile(user)
        return p.full_name if p else (user.get_full_name() or user.get_username())

    def get_status(self, user):
        return account_status(user)

    def get_role(self, user):
        if user.is_staff:
            return "admin"
        if user.groups.filter(name=TERMINAL_GROUP).exists():
            return "terminal"
        return "auditor" if user.groups.filter(name=AUDITOR_GROUP).exists() else None

    def get_registered_via(self, user):
        p = self._profile(user)
        return p.registered_via if p else "admin"

    def get_rejection_reason(self, user):
        p = self._profile(user)
        return p.rejection_reason if p else ""

    def get_templates(self, user):
        return sorted(t.stage for t in user.biometric_templates.all())

    def get_cloud(self, user):
        tasks = CloudSyncTask.objects.filter(user=user, action=CloudSyncTask.Action.UPSERT, template__isnull=False)
        states = set(tasks.values_list("status", flat=True))
        if not states:
            return "none"
        if CloudSyncTask.Status.FAILED in states:
            return "failed"
        return "pending" if CloudSyncTask.Status.PENDING in states else "done"
