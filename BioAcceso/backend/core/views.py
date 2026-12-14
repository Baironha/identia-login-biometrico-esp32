"""Vistas de la API de Identia."""
from datetime import timedelta
from decimal import Decimal, InvalidOperation

import pyotp
from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.db.models import Avg, Count, ProtectedError, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import mixins, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from . import cash_capture, ledger, risk, services
from .authentication import IsAdmin, IsAdminOrAuditorReadOnly, IsCashCamera, IsTerminal, TerminalAuthentication
from .models import (AuditLog, BiometricTemplate, CashBox, CashCount, CashMovement, CloudSyncTask, Employee,
                     FaceVerification, Terminal, TerminalTelemetry, UserMFA, UserProfile, account_status)
from .security import audit, clear_failures, client_ip, decrypt, encrypt, is_locked, register_failure, terminal_secret
from .serializers import (
    AuditLogSerializer, CashBoxSerializer, CashCountSerializer, CashMovementDetailSerializer,
    CashMovementSerializer, CountInputSerializer, EmployeeSerializer, HeartbeatSerializer,
    ReplenishSerializer, TerminalSerializer, UserSerializer, WithdrawalSerializer,
)


def _delete_employee_templates(employee):
    templates = list(BiometricTemplate.objects.filter(employee=employee))
    for template in templates:
        CloudSyncTask.objects.create(object_key=template.object_key, action=CloudSyncTask.Action.DELETE)
    BiometricTemplate.objects.filter(employee=employee).delete()
    return len(templates)

ALERT_MIN_SCORE = 60
FRAUD_REASONS = [CashMovement.Reason.HIGH_RISK, CashMovement.Reason.SAME_PERSON]


def health(request):
    """Chequeo de salud para el balanceador de AWS (sin datos sensibles)."""
    return JsonResponse({"status": "ok"})


def _money(v):
    return f"{(v or Decimal('0')):.2f}"


# ==========================================================================
# Autenticación de personas (panel)
# ==========================================================================
class LoginView(APIView):
    """Login con correo y contraseña, bloqueo tras 5 fallos y segundo factor TOTP opcional."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        username = str(request.data.get("email", "")).strip().lower()[:254]
        password = str(request.data.get("password", ""))
        otp = str(request.data.get("otp", "")).strip()
        ip = client_ip(request)

        if not username or not password:
            return Response({"detail": "Correo y contraseña son obligatorios"}, status=400)
        if is_locked(username, ip):
            audit(request, "auth.locked", target=username, actor_label=username)
            return Response(
                {"detail": "Cuenta bloqueada temporalmente por intentos fallidos. Intente en 15 minutos."},
                status=429,
            )

        matches = list(get_user_model().objects.filter(email__iexact=username)[:2])
        user = None
        if len(matches) == 1:
            user = authenticate(request, username=matches[0].get_username(), password=password)
        if user is None or not user.is_active:
            n = register_failure(username, ip)
            audit(request, "auth.failed", target=username, actor_label=username, failures=n)
            return Response({"detail": "Credenciales inválidas"}, status=401)
        return issue_tokens_or_mfa(request, user, otp, login_key=username)


def issue_tokens_or_mfa(request, user, otp, *, login_key, action="auth.login", consume=None, **details):
    """Último paso común del login con contraseña y del biométrico: estado de la cuenta, MFA y tokens.

    `consume` (opcional) marca la credencial como usada justo antes de emitir tokens; si devuelve
    False la credencial ya se había usado y se responde 409.
    """
    ip = client_ip(request)
    status_ = account_status(user)
    if status_ != UserProfile.Status.ACTIVE:
        audit(request, "auth.inactive_account", target=login_key, actor_label=login_key, status=status_)
        detail = ("Su cuenta está pendiente de aprobación" if status_ == UserProfile.Status.PENDING
                  else "Su cuenta no está habilitada. Contacte al administrador.")
        return Response({"detail": detail, "account_status": status_}, status=403)

    mfa = getattr(user, "mfa", None)
    if mfa and mfa.enabled:
        if not otp:
            return Response({"mfa_required": True, "detail": "Ingrese el código de su app autenticadora"}, status=200)
        if not pyotp.TOTP(decrypt(mfa.secret)).verify(otp, valid_window=1):
            n = register_failure(login_key, ip)
            audit(request, "auth.mfa_failed", target=login_key, actor_label=login_key, failures=n)
            return Response({"detail": "Código MFA inválido"}, status=401)

    if consume is not None and not consume():
        return Response({"detail": "Esta solicitud ya se usó"}, status=409)
    clear_failures(login_key, ip)
    refresh = RefreshToken.for_user(user)
    request.user = user
    audit(request, action, target=login_key, **details)
    user.last_login = timezone.now()
    user.save(update_fields=["last_login"])
    return Response({"access": str(refresh.access_token), "refresh": str(refresh), "user": UserSerializer(user).data})


class LogoutView(APIView):
    def post(self, request):
        try:
            RefreshToken(request.data.get("refresh")).blacklist()
        except Exception:
            pass
        audit(request, "auth.logout", target=request.user.get_username())
        return Response(status=204)


class MeView(APIView):
    def get(self, request):
        return Response(UserSerializer(request.user).data)


class MFASetupView(APIView):
    """Genera la semilla TOTP (se guarda cifrada) y devuelve el URI para el QR."""

    permission_classes = [IsAdmin]

    def post(self, request):
        secret = pyotp.random_base32()
        UserMFA.objects.update_or_create(user=request.user, defaults={"secret": encrypt(secret), "enabled": False})
        uri = pyotp.TOTP(secret).provisioning_uri(name=request.user.username, issuer_name="Identia")
        audit(request, "mfa.setup", target=request.user.username)
        return Response({"otpauth_uri": uri, "secret": secret})


class MFAVerifyView(APIView):
    permission_classes = [IsAdmin]

    def post(self, request):
        mfa = get_object_or_404(UserMFA, user=request.user)
        if not pyotp.TOTP(decrypt(mfa.secret)).verify(str(request.data.get("otp", "")), valid_window=1):
            return Response({"detail": "Código inválido"}, status=400)
        mfa.enabled = True
        mfa.save(update_fields=["enabled"])
        audit(request, "mfa.enabled", target=request.user.username)
        return Response({"mfa_enabled": True})


# ==========================================================================
# Panel administrativo
# ==========================================================================
class AuditedModelViewSet(viewsets.ModelViewSet):
    audit_name = "objeto"

    def perform_create(self, serializer):
        obj = serializer.save()
        audit(self.request, f"{self.audit_name}.create", target=f"{self.audit_name}:{obj.pk}")

    def perform_update(self, serializer):
        obj = serializer.save()
        audit(self.request, f"{self.audit_name}.update", target=f"{self.audit_name}:{obj.pk}",
              fields=sorted(serializer.validated_data.keys()))

    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response({"detail": "No se puede borrar: tiene movimientos o terminales asociadas. Desactívelo."},
                            status=409)


class EmployeeViewSet(AuditedModelViewSet):
    serializer_class = EmployeeSerializer
    permission_classes = [IsAdmin]
    audit_name = "employee"
    throttle_scope = "user"

    def get_queryset(self):
        qs = Employee.objects.all()
        p = self.request.query_params
        if p.get("q"):
            qs = qs.filter(Q(full_name__icontains=p["q"]) | Q(document_id__icontains=p["q"]))
        if p.get("role"):
            qs = qs.filter(role=p["role"])
        return qs

    def perform_create(self, serializer):
        extra = {"created_by": self.request.user}
        if serializer.validated_data.get("consent_accepted"):
            extra["consent_at"] = timezone.now()
        obj = serializer.save(**extra)
        audit(self.request, "employee.create", target=f"employee:{obj.pk}")

    def perform_update(self, serializer):
        extra = {}
        if serializer.validated_data.get("consent_accepted") and not serializer.instance.consent_at:
            extra["consent_at"] = timezone.now()
        obj = serializer.save(**extra)
        audit(self.request, "employee.update", target=f"employee:{obj.pk}", fields=sorted(serializer.validated_data.keys()))

    def perform_destroy(self, instance):
        """Derecho al olvido: se borran las plantillas cifradas (y su respaldo en S3).
        Los movimientos se conservan en el libro, con el solicitante en blanco."""
        _delete_employee_templates(instance)
        audit(self.request, "employee.delete", target=f"employee:{instance.pk}")
        instance.delete()

    @action(detail=True, methods=["post"], url_path="enroll/start", throttle_classes=[ScopedRateThrottle])
    def enroll_start(self, request, pk=None):
        """Pide a la terminal las 3 etapas (perfil izquierdo, derecho y frente)."""
        from . import biometric_flow as flow

        employee = self.get_object()
        if not employee.consent_accepted:
            return Response({"detail": "El empleado debe aceptar el consentimiento biométrico antes de enrolarse"}, status=400)
        email = f"empleado+{employee.pk.hex[:16]}@identia.local"
        try:
            req, token, code = flow.start_request(
                "enroll", email, request.user, client_ip(request), employee=employee)
        except flow.NoTerminal:
            return Response({"detail": "No hay una terminal Identia en línea. Abra el simulador de Wokwi y presione ▶."},
                            status=409)
        except flow.TerminalOffline:
            return Response({
                "code": "terminal_offline",
                "detail": "La terminal Identia no está conectada. Abra Wokwi y presione ▶.",
            }, status=409)
        audit(request, "employee.enroll_start", target=f"employee:{employee.pk}", request_id=str(req.id))
        return Response(flow.start_payload(req, token, code), status=201)

    @action(detail=True, methods=["post"])
    def unenroll(self, request, pk=None):
        employee = self.get_object()
        removed = _delete_employee_templates(employee)
        employee.enrolled_at = None
        employee.save(update_fields=["enrolled_at"])
        audit(request, "employee.unenroll", target=f"employee:{employee.pk}", templates=removed)
        return Response(EmployeeSerializer(employee).data)


class CashBoxViewSet(AuditedModelViewSet):
    serializer_class = CashBoxSerializer
    permission_classes = [IsAdminOrAuditorReadOnly]
    queryset = CashBox.objects.prefetch_related("terminals")
    audit_name = "cashbox"

    @action(detail=True, methods=["post"], permission_classes=[IsAdmin])
    def replenish(self, request, pk=None):
        box = self.get_object()
        s = ReplenishSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        movement = services.replenish(box, s.validated_data["amount"], s.validated_data["note"], request.user, request)
        return Response(CashMovementSerializer(movement).data, status=201)

    @action(detail=True, methods=["get", "post"])
    def counts(self, request, pk=None):
        box = self.get_object()
        if request.method == "GET":
            page = self.paginate_queryset(box.counts.select_related("counted_by", "registered_by"))
            return self.get_paginated_response(CashCountSerializer(page, many=True).data)
        if not IsAdmin().has_permission(request, self):
            return Response({"detail": "Solo un administrador puede registrar arqueos"}, status=403)
        s = CountInputSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        count = services.register_count(box, s.validated_data["counted"], s.validated_data["note"],
                                        user=request.user, request=request)
        return Response(CashCountSerializer(count).data, status=201)


class TerminalViewSet(AuditedModelViewSet):
    serializer_class = TerminalSerializer
    queryset = Terminal.objects.select_related("cash_box")
    audit_name = "terminal"

    def get_permissions(self):
        if self.action in ("list", "retrieve"):
            return [IsCashCamera()]
        return [IsAdmin()]

    def create(self, request, *args, **kwargs):
        response = super().create(request, *args, **kwargs)
        terminal = Terminal.objects.get(pk=response.data["id"])
        # El secreto se muestra UNA sola vez para grabarlo en el firmware
        response.data["device_secret"] = terminal_secret(terminal)
        return response

    def perform_destroy(self, instance):
        audit(self.request, "terminal.delete", target=f"terminal:{instance.pk}")
        instance.delete()

    @action(detail=True, methods=["post"], url_path="rotate-secret")
    def rotate_secret(self, request, pk=None):
        terminal = self.get_object()
        terminal.key_version += 1
        terminal.save(update_fields=["key_version"])
        audit(request, "terminal.rotate_secret", target=f"terminal:{terminal.pk}", key_version=terminal.key_version)
        data = TerminalSerializer(terminal).data
        data["device_secret"] = terminal_secret(terminal)
        return Response(data)


class CashMovementViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [IsAdminOrAuditorReadOnly]

    def get_serializer_class(self):
        return CashMovementDetailSerializer if self.action == "retrieve" else CashMovementSerializer

    def get_queryset(self):
        qs = CashMovement.objects.select_related("cash_box", "terminal", "requester", "approver", "created_by_user")
        if self.action == "retrieve":
            qs = qs.prefetch_related("verifications__employee")
        p = self.request.query_params
        for f in ("status", "kind", "category", "cash_box", "requester"):
            if p.get(f):
                qs = qs.filter(**{f: p[f]})
        if p.get("employee"):
            qs = qs.filter(Q(requester=p["employee"]) | Q(approver=p["employee"]))
        try:
            if p.get("min_amount"):
                qs = qs.filter(amount__gte=Decimal(p["min_amount"]))
            if p.get("max_amount"):
                qs = qs.filter(amount__lte=Decimal(p["max_amount"]))
        except InvalidOperation:
            pass
        if p.get("since"):
            qs = qs.filter(created_at__date__gte=p["since"])
        if p.get("until"):
            qs = qs.filter(created_at__date__lte=p["until"])
        if p.get("risk_min", "").isdigit():
            qs = qs.filter(risk_score__gte=int(p["risk_min"]))
        return qs


class CashCountViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CashCountSerializer
    permission_classes = [IsAdminOrAuditorReadOnly]

    def get_queryset(self):
        qs = CashCount.objects.select_related("cash_box", "counted_by", "registered_by")
        if self.request.query_params.get("cash_box"):
            qs = qs.filter(cash_box=self.request.query_params["cash_box"])
        return qs


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AuditLogSerializer
    permission_classes = [IsAdminOrAuditorReadOnly]

    def get_queryset(self):
        qs = AuditLog.objects.all()
        if self.request.query_params.get("action"):
            qs = qs.filter(action__startswith=self.request.query_params["action"])
        return qs


class AlertViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Movimientos de riesgo alto o rechazados por posible fraude."""

    serializer_class = CashMovementDetailSerializer
    permission_classes = [IsAdminOrAuditorReadOnly]

    def get_queryset(self):
        return alerts_queryset().select_related("cash_box", "terminal", "requester", "approver") \
            .prefetch_related("verifications__employee")


def alerts_queryset():
    return CashMovement.objects.filter(
        Q(risk_score__gte=ALERT_MIN_SCORE) | Q(status=CashMovement.Status.REJECTED, reason__in=FRAUD_REASONS)
    )


@api_view(["GET"])
@permission_classes([IsAdminOrAuditorReadOnly])
def analysis_view(request):
    """Página Análisis: datos que recolectó el ESP32 (intentos, tiempos, capturas y telemetría)."""
    from . import analysis

    try:
        days = max(7, min(int(request.query_params.get("days", 60)), 365))
    except ValueError:
        days = 60
    return Response(analysis.build_esp32(days))


@api_view(["GET"])
@permission_classes([IsAdminOrAuditorReadOnly])
def ledger_verify(request):
    result = ledger.verify()
    audit(request, "ledger.verify", target="ledger", ok=result["ok"], checked=result["checked"],
          broken_at=result["broken_at"])
    return Response(result)


@api_view(["GET"])
@permission_classes([IsAdminOrAuditorReadOnly])
def stats(request):
    """Métricas para el panel y el análisis de datos del proyecto."""
    try:
        days = max(1, min(int(request.query_params.get("days", 30)), 365))
    except ValueError:
        days = 30
    since = timezone.now() - timedelta(days=days)
    M = CashMovement
    qs = M.objects.filter(created_at__gte=since)
    withdrawals = qs.filter(kind=M.Kind.WITHDRAWAL)
    approved_w = withdrawals.filter(status=M.Status.APPROVED)

    totals = {s: withdrawals.filter(status=s).count() for s in ["approved", "rejected", "expired", "cancelled"]}
    n_approved = totals["approved"]

    # La hora local se calcula en Python (no en SQL): así funciona en cualquier MySQL,
    # aunque el servidor no tenga cargadas las tablas de zonas horarias.
    by_hour = {h: {"hour": h, "amount": Decimal("0"), "count": 0, "rejected": 0} for h in range(24)}
    days_map = {}
    for created, status, amount in withdrawals.exclude(status__in=M.PENDING).values_list("created_at", "status", "amount"):
        local = timezone.localtime(created)
        slot = by_hour[local.hour]
        if status == M.Status.APPROVED:
            slot["amount"] += amount
            slot["count"] += 1
            day = days_map.setdefault(local.date(), {"day": local.date(), "amount": Decimal("0"), "count": 0})
            day["amount"] += amount
            day["count"] += 1
        elif status == M.Status.REJECTED:
            slot["rejected"] += 1
    for slot in by_hour.values():
        slot["amount"] = _money(slot["amount"])
    by_day = [{**days_map[d], "amount": _money(days_map[d]["amount"])} for d in sorted(days_map)]

    cat_labels = dict(M.Category.choices)
    by_category = [
        {"category": r["category"], "label": cat_labels.get(r["category"], r["category"]),
         "amount": _money(r["amount"]), "count": r["count"]}
        for r in approved_w.values("category").annotate(amount=Sum("amount"), count=Count("id")).order_by("-amount")
    ]
    by_employee = [
        {"employee": r["requester__full_name"], "employee_id": r["requester"], "amount": _money(r["amount"]),
         "count": r["count"], "avg_risk": round(r["avg_risk"] or 0, 1)}
        for r in approved_w.exclude(requester=None).values("requester", "requester__full_name")
        .annotate(amount=Sum("amount"), count=Count("id"), avg_risk=Avg("risk_score")).order_by("-amount")[:10]
    ]
    reason_labels = dict(M.Reason.choices)
    reasons = [
        {"reason": r["reason"], "label": reason_labels.get(r["reason"], r["reason"] or "—"), "n": r["n"]}
        for r in withdrawals.filter(status=M.Status.REJECTED).values("reason").annotate(n=Count("id")).order_by("-n")
    ]
    flag_counts = {}
    for flags in withdrawals.exclude(risk_score=0).values_list("risk_flags", flat=True):
        for f in flags or []:
            flag_counts[f] = flag_counts.get(f, 0) + 1
    risk_flags = [{"flag": f, "label": risk.EXPLANATIONS.get(f, f), "n": n}
                  for f, n in sorted(flag_counts.items(), key=lambda kv: -kv[1])]

    shortages = CashCount.objects.filter(created_at__gte=since, difference__lt=0)
    alerts = [
        {"id": str(m.id), "at": m.created_at, "employee": m.requester.full_name if m.requester else None,
         "cash_box": m.cash_box.name, "amount": _money(m.amount), "risk_score": m.risk_score,
         "flags": m.risk_flags, "status": m.status}
        for m in alerts_queryset().filter(created_at__gte=since).select_related("requester", "cash_box")[:20]
    ]

    return Response({
        "days": days,
        "currency": settings.CURRENCY,
        "totals": totals,
        "withdrawn_amount": _money(approved_w.aggregate(s=Sum("amount"))["s"]),
        "replenished_amount": _money(qs.filter(kind=M.Kind.REPLENISHMENT, status=M.Status.APPROVED)
                                     .aggregate(s=Sum("amount"))["s"]),
        "dual_rate": round(approved_w.exclude(approver=None).count() * 100 / n_approved, 1) if n_approved else 0.0,
        "avg_latency_ms": round(withdrawals.aggregate(v=Avg("latency_ms"))["v"] or 0),
        "employees": Employee.objects.filter(is_active=True).count(),
        "terminals": Terminal.objects.count(),
        "terminals_online": sum(1 for t in Terminal.objects.all() if t.is_online),
        "cash_boxes": [
            {"id": str(b.id), "name": b.name, "branch": b.branch, "balance": _money(b.balance),
             "max_balance": _money(b.max_balance), "dual_threshold": _money(b.dual_threshold)}
            for b in CashBox.objects.filter(is_active=True)
        ],
        "by_hour": list(by_hour.values()),
        "by_day": by_day,
        "by_category": by_category,
        "by_employee": by_employee,
        "reasons": reasons,
        "risk_flags": risk_flags,
        "shortages": {"count": shortages.count(),
                      "total": _money(-(shortages.aggregate(s=Sum("difference"))["s"] or Decimal("0")))},
        "alerts": alerts,
    })


# ==========================================================================
# Terminales ESP32 (autenticación HMAC)
# ==========================================================================
def _movement_public(m: CashMovement):
    """Respuesta para la terminal. `stages` son las del supervisor cuando espera su rostro."""
    S = CashMovement.Status
    step = {S.PENDING_REQUESTER: "requester", S.PENDING_APPROVER: "approver"}.get(m.status)
    if m.status == S.APPROVED:
        message = "Retire el efectivo"
    elif m.status == S.PENDING_APPROVER:
        message = "Supervisor mire la camara"
    elif m.status == S.PENDING_REQUESTER:
        message = "Mire a la camara"
    else:
        message = cash_capture.terminal_message(m.reason)
    return {
        "id": str(m.id),
        "status": m.status,
        "reason": m.reason,
        "message": biometrics_text(message),
        "name": m.requester.first_name if (m.requester and m.status == S.APPROVED) else None,
        "next_step": step,
        "stages": list(m.face_stages.get(step, [])) if step else [],
        "risk_level": risk.level(m.risk_score),
        "amount": _money(m.amount),
        "expires_in": max(0, int((m.expires_at - timezone.now()).total_seconds())) if step else 0,
    }


def biometrics_text(message):
    from .biometrics import to_terminal_text
    return to_terminal_text(message)


class TerminalAPIView(APIView):
    authentication_classes = [TerminalAuthentication]
    permission_classes = [IsTerminal]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "terminal"


class TerminalHeartbeatView(TerminalAPIView):
    def post(self, request):
        s = HeartbeatSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        t = request.terminal
        t.last_rssi = s.validated_data.get("rssi", t.last_rssi)
        t.last_temperature = s.validated_data.get("temperature", t.last_temperature)
        t.firmware = s.validated_data.get("firmware", t.firmware)
        t.save(update_fields=["last_rssi", "last_temperature", "firmware"])
        d = s.validated_data
        TerminalTelemetry.objects.create(terminal=t, rssi=d.get("rssi"), temperature=d.get("temperature"),
                                         free_heap=d.get("free_heap"), uptime_s=d.get("uptime_s"),
                                         rtt_ms=d.get("rtt_ms"))
        box = t.cash_box
        return Response({"ok": True, "server_time": int(timezone.now().timestamp()),
                         "cash_box": {"name": box.name, "balance": _money(box.balance)}})


class TerminalMovementCreateView(TerminalAPIView):
    """El cajero tecleó monto y concepto: se abre un retiro que espera su rostro."""

    def post(self, request):
        s = WithdrawalSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        if not request.terminal.cash_box.is_active:
            return Response({"detail": "La caja está desactivada"}, status=409)
        m = services.create_withdrawal(request.terminal, s.validated_data["amount"], s.validated_data["category"],
                                       s.validated_data["note"], request)
        body = _movement_public(m)
        body["requires_dual_hint"] = m.requires_dual
        return Response(body, status=201)


class TerminalMovementStatusView(TerminalAPIView):
    def get(self, request, pk):
        m = get_object_or_404(CashMovement, pk=pk, terminal=request.terminal).expire_if_needed()
        return Response(_movement_public(m))


class TerminalMovementCancelView(TerminalAPIView):
    def post(self, request, pk):
        m = get_object_or_404(CashMovement, pk=pk, terminal=request.terminal)
        return Response(_movement_public(services.cancel_movement(m, request)))


class TerminalMovementCaptureView(TerminalAPIView):
    """El ESP32 ordena un cuadro del retiro. Misma respuesta que el capture del login."""

    throttle_scope = "terminal_biometric"

    def post(self, request, pk):
        step = str(request.data.get("step", ""))
        if step not in (FaceVerification.Step.REQUESTER, FaceVerification.Step.APPROVER):
            return Response({"detail": "step debe ser requester o approver"}, status=400)
        movement = get_object_or_404(CashMovement, pk=pk, terminal=request.terminal)
        try:
            seq = int(request.data.get("seq", 0))
        except (TypeError, ValueError):
            seq = 0
        code, body = cash_capture.trigger_movement(movement, step, str(request.data.get("stage", "")), seq, request)
        return Response(body, status=code)


class TerminalCountStartView(TerminalAPIView):
    """Abre un arqueo. El rostro del supervisor se captura con .../capture/ (la webcam de la caja responde)."""

    def post(self, request):
        s = CountInputSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        session = cash_capture.start_count(request.terminal, s.validated_data["counted"],
                                           s.validated_data.get("note", ""))
        return Response({"id": str(session.id), "status": session.status, "stages": session.stages,
                         "expires_in": settings.MOVEMENT_TTL_SECONDS}, status=201)


class TerminalCountCaptureView(TerminalAPIView):
    throttle_scope = "terminal_biometric"

    def post(self, request, pk):
        from .models import CountSession

        session = get_object_or_404(CountSession, pk=pk, terminal=request.terminal)
        try:
            seq = int(request.data.get("seq", 0))
        except (TypeError, ValueError):
            seq = 0
        code, body = cash_capture.trigger_count(session, str(request.data.get("stage", "")), seq, request)
        return Response(body, status=code)


# ==========================================================================
# Webcam de la caja (página /terminal-camara)
# ==========================================================================
class CashCameraView(APIView):
    permission_classes = [IsCashCamera]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "biometric"

    def terminal(self, request):
        raw = request.query_params.get("terminal") or request.data.get("terminal")
        return get_object_or_404(Terminal, pk=raw, is_active=True)


class CameraOrdersView(CashCameraView):
    def get(self, request):
        order = cash_capture.issue_camera_order(self.terminal(request))
        if not order:
            return Response(status=204)
        return Response({"order_id": str(order.id), "stage": order.stage})


class CameraFramesView(CashCameraView):
    MAX_B64 = settings.BIOMETRIC_MAX_FRAME_BYTES * 4 // 3 + 64

    def post(self, request):
        image = request.data.get("image")
        if not isinstance(image, str) or not image:
            return Response({"detail": "Falta la imagen"}, status=400)
        if len(image) > self.MAX_B64:
            return Response({"detail": "La imagen supera 400 KB"}, status=413)
        terminal = self.terminal(request)
        order = cash_capture.claim_any(request.data.get("order_id"), terminal.id)
        if not order:
            return Response({"detail": "No hay una orden de captura abierta"}, status=409)
        if order.biometric_request_id:
            from . import biometric_flow as flow
            flow.submit_frame(order.biometric_request, order, image, request)
        elif order.movement_id:
            cash_capture.submit_movement_frame(order, image, request)
        elif order.count_session_id:
            cash_capture.submit_count_frame(order, image, request)
        else:
            return Response({"detail": "La orden no tiene destino"}, status=409)
        return Response({"ok": True})


class CameraStateView(CashCameraView):
    def get(self, request):
        state = cash_capture.camera_state(self.terminal(request))
        return Response(state or {}, status=200 if state else 204)


class CameraCountStartView(CashCameraView):
    def post(self, request):
        s = CountInputSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        session = cash_capture.start_count(self.terminal(request), s.validated_data["counted"],
                                           s.validated_data.get("note", ""))
        return Response({"id": str(session.id), "status": session.status, "stages": session.stages,
                         "expires_in": settings.MOVEMENT_TTL_SECONDS}, status=201)
