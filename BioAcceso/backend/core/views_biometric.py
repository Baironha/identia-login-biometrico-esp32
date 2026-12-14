"""Rutas del registro y login biométrico del panel (navegador) y del ESP32 que guía las capturas."""
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import biometric_flow as flow
from .authentication import AUDITOR_GROUP, TERMINAL_GROUP, IsAdmin
from .models import BiometricLoginRequest, BiometricTemplate, CloudSyncTask, UserProfile
from .security import audit, client_ip, is_locked, register_failure
from .serializers import AccountSerializer
from .views import TerminalAPIView, issue_tokens_or_mfa

Req = BiometricLoginRequest
LOCKED = {"detail": "Cuenta bloqueada temporalmente por intentos fallidos. Intente en 15 minutos."}
NO_TERMINAL = {"detail": "No hay una terminal Identia en línea. Abra el simulador de Wokwi y presione ▶."}
TERMINAL_OFFLINE = {
    "code": "terminal_offline",
    "detail": "La terminal Identia no está conectada. Abra Wokwi y presione ▶.",
}


def _email(value):
    email = str(value or "").strip().lower()[:254]
    try:
        validate_email(email)
    except ValidationError:
        return None
    return email


class PublicBiometricView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "biometric"

    def get_request(self, request, pk):
        """La solicitud solo se ve con su poll_token; sin él, 404 (no se confirma que exista)."""
        req = Req.objects.select_related("user", "terminal").filter(pk=pk).first()
        if not req or not flow.check_poll_token(req, request.headers.get("X-Poll-Token", "")):
            return None
        return req.expire_if_needed()


# --------------------------------------------------------------------------
# Navegador
# --------------------------------------------------------------------------
class BiometricStartView(PublicBiometricView):
    """Login con el rostro: responde igual exista o no el correo (no revela cuentas)."""

    throttle_scope = "login"

    def post(self, request):
        email = _email(request.data.get("email"))
        if not email:
            return Response({"detail": "Ingrese un correo válido"}, status=400)
        ip = client_ip(request)
        if is_locked(email, ip):
            audit(request, "auth.locked", target=email, actor_label=email)
            return Response(LOCKED, status=429)
        matches = list(get_user_model().objects.filter(email__iexact=email, is_active=True)[:2])
        try:
            req, token, code = flow.start_request(Req.Purpose.LOGIN, email, matches[0] if len(matches) == 1 else None, ip)
        except flow.NoTerminal:
            return Response(NO_TERMINAL, status=409)
        except flow.TerminalOffline:
            return Response(TERMINAL_OFFLINE, status=409)
        audit(request, "auth.biometric_start", target=email, actor_label=email, request_id=str(req.id),
              terminal=req.terminal.name)
        return Response(flow.start_payload(req, token, code), status=201)


class TerminalPresenceView(APIView):
    """Indicador público de la terminal configurada. No revela id ni secreto."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "terminal_status"

    def get(self, request):
        return Response(flow.terminal_snapshot(flow.status_terminal()))


class BiometricStatusView(PublicBiometricView):
    def get(self, request, pk):
        req = self.get_request(request, pk)
        if not req:
            return Response({"detail": "No encontrado"}, status=404)
        return Response(flow.panel_status(req))


class BiometricCaptureOrdersView(PublicBiometricView):
    def get(self, request, pk):
        req = self.get_request(request, pk)
        if not req:
            return Response({"detail": "No encontrado"}, status=404)
        order = flow.open_order(req) if req.status == Req.Status.CAPTURING else None
        if not order:
            return Response(status=204)
        return Response({"order_id": str(order.id), "stage": order.stage})


class BiometricFramesView(PublicBiometricView):
    MAX_B64 = settings.BIOMETRIC_MAX_FRAME_BYTES * 4 // 3 + 64  # 400 KB de JPEG en base64 (+ prefijo data:)

    def post(self, request, pk):
        req = self.get_request(request, pk)
        if not req:
            return Response({"detail": "No encontrado"}, status=404)
        image = request.data.get("image")
        if not isinstance(image, str) or not image:
            return Response({"detail": "Falta la imagen"}, status=400)
        if len(image) > self.MAX_B64:
            return Response({"detail": "La imagen supera 400 KB"}, status=413)
        order = flow.claim_order(req, request.data.get("order_id")) if req.is_active else None
        if not order:
            return Response({"detail": "No hay una orden de captura abierta"}, status=409)
        flow.submit_frame(req, order, image, request)
        return Response({"ok": True})


class BiometricCompleteView(PublicBiometricView):
    """Entrega los tokens una sola vez, con la misma respuesta que /api/auth/login/."""

    throttle_scope = "login"

    def post(self, request, pk):
        req = self.get_request(request, pk)
        if not req:
            return Response({"detail": "No encontrado"}, status=404)
        if req.purpose != Req.Purpose.LOGIN or req.status != Req.Status.APPROVED or not req.user:
            return Response({"detail": "La solicitud no está aprobada o ya se usó"}, status=409)
        if timezone.now() > req.expires_at + timedelta(seconds=60):
            return Response({"detail": "La solicitud venció"}, status=409)
        ip = client_ip(request)
        if is_locked(req.email, ip):
            return Response(LOCKED, status=429)

        def consume():
            return Req.objects.filter(pk=req.pk, status=Req.Status.APPROVED).update(status=Req.Status.COMPLETED) == 1

        return issue_tokens_or_mfa(request, req.user, str(request.data.get("otp", "")).strip(), login_key=req.email,
                                   action="auth.biometric_login", consume=consume, request_id=str(req.id),
                                   similarity=req.similarity, method="biometric")


class BiometricCancelView(PublicBiometricView):
    def post(self, request, pk):
        req = self.get_request(request, pk)
        if not req:
            return Response({"detail": "No encontrado"}, status=404)
        if req.is_active:
            flow.reject(req, "cancelled", request)
        return Response({"status": req.status})


class BiometricEnrollStartView(APIView):
    """Registrar (o reemplazar) el rostro de la cuenta con sesión: pide la contraseña y el consentimiento."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        user = request.user
        ip = client_ip(request)
        email = (user.email or user.get_username()).lower()
        if is_locked(email, ip):
            return Response(LOCKED, status=429)
        if request.data.get("consent") is not True:
            return Response({"detail": "Debe aceptar el consentimiento biométrico"}, status=400)
        if not user.check_password(str(request.data.get("password", ""))):
            register_failure(email, ip)
            audit(request, "auth.biometric_enroll_failed", target=email)
            return Response({"detail": "Contraseña incorrecta"}, status=400)
        try:
            req, token, code = flow.start_request(Req.Purpose.ENROLL, email, user, ip)
        except flow.NoTerminal:
            return Response(NO_TERMINAL, status=409)
        except flow.TerminalOffline:
            return Response(TERMINAL_OFFLINE, status=409)
        audit(request, "auth.biometric_start", target=email, purpose="enroll", request_id=str(req.id))
        return Response(flow.start_payload(req, token, code), status=201)


class WithdrawalStartView(APIView):
    """Retiro de caja chica pedido desde el panel. No se ejecuta hasta que la terminal verifique
    el rostro de quien lo pidió (1:1, frente + un perfil al azar). Ahí se descuenta el saldo,
    se sella en el libro y el relé abre la gaveta."""

    permission_classes = [IsAdmin]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        from decimal import Decimal, InvalidOperation

        from . import services
        from .models import CashMovement

        user = request.user
        email = (user.email or user.get_username()).lower()
        ip = client_ip(request)
        if is_locked(email, ip):
            return Response(LOCKED, status=429)
        try:
            amount = Decimal(str(request.data.get("amount", ""))).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            amount = None
        if amount is None or not amount.is_finite() or amount <= 0 or amount > Decimal("9999999999"):
            return Response({"amount": ["Ingrese un monto mayor a cero"]}, status=400)
        category = str(request.data.get("category", ""))
        if category not in CashMovement.Category.values:
            return Response({"category": ["Elija un concepto"]}, status=400)
        note = " ".join(str(request.data.get("note", "")).split())[:200]
        stages = set(BiometricTemplate.objects.filter(user=user).values_list("stage", flat=True))
        if not {"front", "left_profile", "right_profile"} <= stages:
            return Response({"code": "no_face", "detail": "Primero registre su rostro en Seguridad."}, status=400)
        try:
            terminal = flow.pick_terminal()
        except flow.NoTerminal:
            return Response(NO_TERMINAL, status=409)
        if not terminal.is_online:
            return Response(TERMINAL_OFFLINE, status=409)
        box = terminal.cash_box
        block = services.check_panel_withdrawal(user, box, amount)
        if block:
            audit(request, "movement.precheck_failed", target=f"cashbox:{box.pk}", amount=str(amount), reason=block)
            return Response({"code": block, "detail": CashMovement.Reason(block).label}, status=400)
        req, token, code = flow.start_request(Req.Purpose.WITHDRAW, email, user, ip)
        movement = services.start_panel_withdrawal(user, req.terminal, amount, category, note, req.steps,
                                                   req.expires_at, request)
        req.movement = movement
        req.save(update_fields=["movement"])
        audit(request, "auth.biometric_start", target=email, purpose="withdraw", request_id=str(req.id),
              movement=str(movement.id))
        payload = flow.start_payload(req, token, code)
        payload["movement"] = flow.movement_summary(movement)
        return Response(payload, status=201)


class BiometricTemplatesView(APIView):
    def delete(self, request):
        user = request.user
        templates = list(BiometricTemplate.objects.filter(user=user))
        for t in templates:
            CloudSyncTask.objects.create(user=user, object_key=t.object_key, action=CloudSyncTask.Action.DELETE)
        BiometricTemplate.objects.filter(user=user).delete()
        audit(request, "auth.biometric_removed", target=user.email or user.get_username(), templates=len(templates))
        return Response(status=204)


class RegisterStartView(PublicBiometricView):
    """Registro desde el login: valida sin crear la cuenta; se crea al terminar las 3 etapas."""

    throttle_scope = "register"
    GENERIC = {"detail": "No se pudo iniciar el registro con esos datos"}

    def post(self, request):
        if not settings.REGISTRATION_ENABLED:
            return Response({"detail": "El registro está deshabilitado"}, status=403)
        full_name = " ".join(str(request.data.get("full_name", "")).split())[:120]
        email = _email(request.data.get("email"))
        password = str(request.data.get("password", ""))
        errors = {}
        if len(full_name) < 3:
            errors["full_name"] = ["Escriba su nombre completo"]
        if not email:
            errors["email"] = ["Ingrese un correo válido"]
        if request.data.get("consent") is not True:
            errors["consent"] = ["Debe aceptar el consentimiento biométrico"]
        User = get_user_model()
        try:
            validate_password(password, user=User(username=email or "", email=email or "", first_name=full_name))
        except ValidationError as exc:
            errors["password"] = list(exc.messages)
        if errors:
            return Response(errors, status=400)
        if User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists():
            audit(request, "auth.register_duplicate", target=email, actor_label=email)
            return Response(self.GENERIC, status=400)
        pending = {"full_name": full_name, "password_hash": make_password(password),
                   "consent_at": timezone.now().isoformat()}
        try:
            req, token, code = flow.start_request(Req.Purpose.REGISTER, email, None, client_ip(request), pending)
        except flow.NoTerminal:
            return Response(NO_TERMINAL, status=409)
        except flow.TerminalOffline:
            return Response(TERMINAL_OFFLINE, status=409)
        audit(request, "auth.register_start", target=email, actor_label=email, request_id=str(req.id))
        return Response(flow.start_payload(req, token, code), status=201)


# --------------------------------------------------------------------------
# ESP32 (HMAC) — contrato fijo con el firmware de Wokwi
# --------------------------------------------------------------------------
class TerminalBiometricView(TerminalAPIView):
    throttle_scope = "terminal_biometric"

    def get_request(self, request, pk):
        req = get_object_or_404(Req.objects.select_related("user"), pk=pk, terminal=request.terminal)
        return req.expire_if_needed()


class TerminalBiometricNextView(TerminalBiometricView):
    def get(self, request):
        now = timezone.now()
        req = Req.objects.filter(terminal=request.terminal, status=Req.Status.WAITING_TERMINAL,
                                 expires_at__gt=now).order_by("created_at").first()
        if not req:
            return Response(status=204)
        Req.objects.filter(pk=req.pk, terminal_seen_at__isnull=True).update(terminal_seen_at=now)
        if not settings.BIOMETRIC_REQUIRE_CODE:
            # Terminal sin teclado: al tomar la solicitud queda confirmada y empieza la captura.
            # La seguridad la dan la comparación 1:1 del rostro y el perfil elegido al azar.
            Req.objects.filter(pk=req.pk, status=Req.Status.WAITING_TERMINAL).update(status=Req.Status.CONFIRMED)
        extra = {"amount": f"{req.movement.amount:.0f}"} if req.movement_id else {}
        return Response({"request_id": str(req.id), "purpose": req.purpose, "steps": req.steps, **extra,
                         "confirmed": not settings.BIOMETRIC_REQUIRE_CODE,
                         "expires_in": max(0, int((req.expires_at - now).total_seconds()))})


class TerminalBiometricConfirmView(TerminalBiometricView):
    def post(self, request, pk):
        req = self.get_request(request, pk)
        return Response(flow.confirm_code(req, str(request.data.get("code", ""))[:2], request))


class TerminalBiometricDenyView(TerminalBiometricView):
    def post(self, request, pk):
        req = self.get_request(request, pk)
        if req.is_active:
            flow.reject(req, "denied", request)
        return Response({"status": req.status})


class TerminalBiometricCaptureView(TerminalBiometricView):
    def post(self, request, pk):
        req = self.get_request(request, pk)
        stage = str(request.data.get("stage", ""))
        try:
            seq = int(request.data.get("seq", 0))
        except (TypeError, ValueError):
            seq = 0
        try:
            rtt = int(request.data.get("rtt_ms"))
            rtt = rtt if 0 <= rtt <= 600_000 else None
        except (TypeError, ValueError):
            rtt = None
        code, body = flow.trigger_capture(req, stage, seq, request, rtt)
        return Response(body, status=code)


class TerminalBiometricStatusView(TerminalBiometricView):
    def get(self, request, pk):
        return Response(flow.terminal_status(self.get_request(request, pk)))


# --------------------------------------------------------------------------
# Administración de cuentas (página Usuarios)
# --------------------------------------------------------------------------
class UsersView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request):
        User = get_user_model()
        qs = User.objects.select_related("profile").prefetch_related("biometric_templates", "groups") \
            .order_by("-date_joined")
        wanted = request.query_params.get("status")
        if wanted == UserProfile.Status.ACTIVE:
            qs = qs.filter(Q(profile__isnull=True) | Q(profile__status=UserProfile.Status.ACTIVE))
        elif wanted == "inactive":
            qs = qs.filter(profile__status__in=[UserProfile.Status.REJECTED, UserProfile.Status.SUSPENDED])
        elif wanted in UserProfile.Status.values:
            qs = qs.filter(profile__status=wanted)
        return Response(AccountSerializer(qs[:500], many=True).data)


class UserCountsView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request):
        counts = dict(UserProfile.objects.values_list("status").annotate(n=Count("id")))
        return Response({"pending": counts.get(UserProfile.Status.PENDING, 0)})


class UserActionView(APIView):
    permission_classes = [IsAdmin]
    action = ""

    def post(self, request, pk):
        user = get_object_or_404(get_user_model(), pk=pk)
        if user.pk == request.user.pk:
            return Response({"detail": "No puede cambiar el estado de su propia cuenta"}, status=400)
        profile, _ = UserProfile.objects.get_or_create(
            user=user, defaults={"full_name": user.get_full_name() or user.get_username(),
                                 "status": UserProfile.Status.ACTIVE, "registered_via": "admin"})
        if self.action == "approve":
            role = request.data.get("role")
            if role not in ("auditor", "admin", "terminal"):
                return Response({"detail": "role debe ser 'auditor', 'admin' o 'terminal'"}, status=400)
            auditor, _ = Group.objects.get_or_create(name=AUDITOR_GROUP)
            terminal, _ = Group.objects.get_or_create(name=TERMINAL_GROUP)
            user.is_staff = role == "admin"
            user.save(update_fields=["is_staff"])
            user.groups.remove(auditor, terminal)
            if role == "auditor":
                user.groups.add(auditor)
            elif role == "terminal":
                user.groups.add(terminal)
            profile.status, profile.approved_by, profile.approved_at = UserProfile.Status.ACTIVE, request.user, timezone.now()
            profile.rejection_reason = ""
            details = {"role": role}
        elif self.action == "reject":
            reason = str(request.data.get("reason", "")).strip()[:200]
            if not reason:
                return Response({"detail": "Indique el motivo"}, status=400)
            profile.status, profile.rejection_reason = UserProfile.Status.REJECTED, reason
            for t in BiometricTemplate.objects.filter(user=user):
                CloudSyncTask.objects.create(user=user, object_key=t.object_key, action=CloudSyncTask.Action.DELETE)
            BiometricTemplate.objects.filter(user=user).delete()
            details = {"reason": reason}
        else:
            profile.status = UserProfile.Status.SUSPENDED
            details = {}
        profile.save()
        audit(request, f"user.{self.action}", target=user.email or user.get_username(), **details)
        return Response(AccountSerializer(user).data)


class CloudSyncSummaryView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request):
        counts = dict(CloudSyncTask.objects.values_list("status").annotate(n=Count("id")))
        last = CloudSyncTask.objects.filter(status=CloudSyncTask.Status.DONE).aggregate(t=Max("done_at"))["t"]
        failed = CloudSyncTask.objects.filter(status=CloudSyncTask.Status.FAILED).order_by("-created_at")[:10]
        return Response({
            "pending": counts.get(CloudSyncTask.Status.PENDING, 0), "done": counts.get(CloudSyncTask.Status.DONE, 0),
            "failed": counts.get(CloudSyncTask.Status.FAILED, 0), "last_sync": last,
            "configured": bool(settings.BIOMETRIC_BUCKET),
            "recent_failures": [{"object_key": t.object_key, "attempts": t.attempts, "error": t.last_error}
                                for t in failed],
        })
