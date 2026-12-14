"""Solicitudes biométricas del panel: login, registro, re-enrolamiento y autorización de retiros,
guiados por el ESP32.

Estado durable en BiometricLoginRequest / CaptureOrder (base de datos). Las muestras en curso
(vectores normalizados, nunca imágenes) viven en la caché compartida con TTL de 5 minutos.
"""
import hashlib
import hmac
import logging
import secrets
import time
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from . import biometrics
from .models import BiometricLoginRequest, BiometricTemplate, CaptureOrder, CloudSyncTask, Terminal, UserProfile
from .security import audit, register_failure

Req = BiometricLoginRequest
log = logging.getLogger(__name__)
PROGRESS_TTL = 300
FRAME_REPLAY_TTL = 24 * 3600
NEAR_DUPLICATE = 0.995

GENERIC_LOGIN_FAIL = "No se pudo verificar. Use su contraseña."
PANEL_REASONS = {
    "no_match": GENERIC_LOGIN_FAIL,
    "denied": "La solicitud se rechazó en la terminal.",
    "wrong_code": "Código incorrecto demasiadas veces.",
    "camera_unavailable": "La terminal no recibió imágenes de la cámara.",
    "face_already_registered": "Este rostro ya tiene una cuenta registrada. Inicie sesión con ella.",
    "email_taken": "Ya existe una cuenta con este correo. Inicie sesión con ella.",
    "replay_suspected": "Se detectó una imagen repetida. Intente de nuevo.",
    "cancelled": "Solicitud cancelada.",
    "timeout": "La solicitud venció. Intente de nuevo.",
    "unavailable": "El análisis facial no está disponible. Use su contraseña.",
    "high_risk": "Retiro bloqueado por riesgo alto. Se generó una alerta.",
    "insufficient": "Saldo insuficiente en la caja.",
    "kms_unavailable": "No se pudo conectar con la llave de cifrado en AWS. Intente de nuevo en un momento.",
}
WITHDRAW_FAIL = "Su rostro no coincidió. El retiro no se hizo."
TERMINAL_REASONS = {
    "no_match": "No se pudo verificar",
    "denied": "Solicitud rechazada",
    "wrong_code": "Demasiados intentos",
    "camera_unavailable": "Camara no disponible",
    "face_already_registered": "Rostro ya registrado",
    "email_taken": "Registro no valido",
    "replay_suspected": "Imagen repetida",
    "cancelled": "Cancelado en el panel",
    "timeout": "Tiempo agotado",
    "unavailable": "Servicio no disponible",
    "high_risk": "Bloqueado por riesgo",
    "insufficient": "Saldo insuficiente",
    "kms_unavailable": "Nube no disponible",
}


class NoTerminal(Exception):
    pass


class TerminalOffline(Exception):
    """Hay una terminal asignada, pero no envió heartbeat en los últimos 2 minutos."""


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def status_terminal():
    """Terminal de la que habla el indicador público. No lanza error si está apagada."""
    qs = Terminal.objects.filter(is_active=True, cash_box__is_active=True)
    if settings.BIOMETRIC_LOGIN_TERMINAL_ID:
        return qs.filter(pk=settings.BIOMETRIC_LOGIN_TERMINAL_ID).first()
    recent = timezone.now() - timedelta(seconds=settings.BIOMETRIC_TERMINAL_ONLINE_SECONDS)
    online = qs.filter(last_seen__gte=recent).order_by("-last_seen").first()
    if online:
        return online
    seen = qs.exclude(last_seen=None).order_by("-last_seen").first()
    if seen:
        return seen
    only = list(qs[:2])
    return only[0] if len(only) == 1 else None


def terminal_snapshot(terminal):
    """Datos públicos de la terminal: nombre y frescura del heartbeat. Sin id ni secreto."""
    if terminal is None:
        return {"name": None, "online": False, "last_seen_seconds": None}
    seconds = None
    if terminal.last_seen:
        seconds = max(0, int((timezone.now() - terminal.last_seen).total_seconds()))
    return {"name": terminal.name, "online": bool(terminal.is_online), "last_seen_seconds": seconds}


def pick_terminal():
    qs = Terminal.objects.filter(is_active=True, cash_box__is_active=True)
    if settings.BIOMETRIC_LOGIN_TERMINAL_ID:
        t = qs.filter(pk=settings.BIOMETRIC_LOGIN_TERMINAL_ID).first()
        if t:
            return t
        raise NoTerminal()
    recent = timezone.now() - timedelta(seconds=settings.BIOMETRIC_TERMINAL_ONLINE_SECONDS)
    t = qs.filter(last_seen__gte=recent).order_by("-last_seen").first()
    if t:
        return t
    only = list(qs[:2])
    if len(only) == 1:
        return only[0]
    raise NoTerminal()


def required_for(req) -> int:
    return settings.BIOMETRIC_SAMPLES[req.purpose]


def start_request(purpose, email, user, ip, pending_data=None, employee=None):
    """Crea la solicitud. Devuelve (req, poll_token, code); el token y el código solo existen aquí."""
    terminal = pick_terminal()
    if not terminal.is_online:
        raise TerminalOffline()
    if purpose in (Req.Purpose.LOGIN, Req.Purpose.WITHDRAW):
        steps = ["front", secrets.choice(["left_profile", "right_profile"])]
    else:
        steps = list(settings.BIOMETRIC_REGISTER_STEPS)
    code = f"{secrets.randbelow(100):02d}"
    poll_token = secrets.token_urlsafe(32)
    now = timezone.now()
    previous = Req.objects.filter(email=email, status__in=Req.ACTIVE)
    stale_movements = [r.movement for r in previous.exclude(movement=None).select_related("movement")]
    previous.update(status=Req.Status.EXPIRED, reason="superseded", pending_data={})
    if stale_movements:
        from .services import fail_panel_withdrawal
        for movement in stale_movements:
            fail_panel_withdrawal(movement, "superseded")
    req = Req.objects.create(
        purpose=purpose, user=user, employee=employee, email=email, terminal=terminal,
        code_hash=digest(f"{purpose}:{code}"), poll_token_hash=digest(poll_token), steps=steps,
        pending_data=pending_data or {}, ip=ip,
        expires_at=now + timedelta(seconds=settings.BIOMETRIC_REQUEST_SECONDS),
    )
    return req, poll_token, code


def start_payload(req, poll_token, code):
    return {"request_id": str(req.id), "poll_token": poll_token, "code": code, "steps": req.steps,
            "code_required": settings.BIOMETRIC_REQUIRE_CODE,
            "expires_in": settings.BIOMETRIC_REQUEST_SECONDS, "terminal": req.terminal.name}


def check_poll_token(req, token) -> bool:
    return bool(token) and hmac.compare_digest(req.poll_token_hash, digest(token))


# --------------------------------------------------------------------------
# Progreso (caché)
# --------------------------------------------------------------------------
def _pkey(req):
    return f"bio:{req.id}:progress"


def load_progress(req):
    return cache.get(_pkey(req)) or {"index": 0, "filled": 0, "vectors": {}, "message": "", "stages_done": [],
                                     "last": None}


def save_progress(req, progress):
    cache.set(_pkey(req), progress, PROGRESS_TTL)


def reject(req, reason, request=None):
    req.status, req.reason = Req.Status.REJECTED, reason
    req.decided_at = timezone.now()
    if req.purpose == Req.Purpose.REGISTER:
        req.pending_data = {"full_name": req.pending_data.get("full_name", "")}
    req.save(update_fields=["status", "reason", "similarity", "pending_data", "decided_at"])
    cache.delete(_pkey(req))
    if req.movement_id:
        from .services import fail_panel_withdrawal
        fail_panel_withdrawal(req.movement, reason, request)
    if reason in ("no_match", "wrong_code", "denied"):
        register_failure(req.email, req.ip)
    action = "auth.biometric_denied" if reason == "denied" else "auth.biometric_failed"
    audit(request, action, target=req.email, actor_label=req.email, purpose=req.purpose, reason=reason,
          request_id=str(req.id))


def panel_status(req):
    progress = load_progress(req)
    stage = req.steps[min(progress["index"], len(req.steps) - 1)] if req.steps else ""
    S = Req.Status
    if req.status == S.WAITING_TERMINAL:
        message = "Digite el código en la terminal y presione #" if settings.BIOMETRIC_REQUIRE_CODE \
            else "Conectando con la terminal…"
    elif req.status in (S.CONFIRMED, S.CAPTURING):
        message = progress["message"] or ""
    elif req.status in (S.APPROVED, S.COMPLETED):
        message = {Req.Purpose.LOGIN: "Identidad verificada", Req.Purpose.REGISTER: "Registro completo",
                   Req.Purpose.WITHDRAW: "Retiro autorizado. Retire el efectivo de la gaveta."}.get(
            req.purpose, "Rostro registrado")
    elif req.status == S.REGISTERED_PENDING:
        message = "Su cuenta está pendiente de aprobación"
    else:
        message = PANEL_REASONS.get(req.reason, "No se pudo verificar")
        if req.purpose == Req.Purpose.LOGIN and req.reason in ("no_match", "unavailable"):
            message = GENERIC_LOGIN_FAIL
        elif req.purpose == Req.Purpose.WITHDRAW and req.reason == "no_match":
            message = WITHDRAW_FAIL
    done = req.status in (S.APPROVED, S.COMPLETED, S.REGISTERED_PENDING)
    if req.status == S.WAITING_TERMINAL:
        phase = "waiting_code" if req.terminal_seen_at else "waiting_terminal"
    elif req.status in (S.CONFIRMED, S.CAPTURING):
        phase = "verifying" if progress["index"] >= len(req.steps or []) else "capturing"
    else:
        phase = "done"
    data = {
        "status": req.status, "reason": req.reason, "phase": phase,
        "stage": stage, "filled": required_for(req) if done else progress["filled"],
        "required": required_for(req), "message": message,
        "stages_done": list(req.steps) if done else progress["stages_done"],
        "terminal": terminal_snapshot(req.terminal),
        "seconds_left": max(0, int((req.expires_at - timezone.now()).total_seconds())),
    }
    if req.movement_id:
        data["movement"] = movement_summary(req.movement)
    return data


def movement_summary(m):
    return {"id": str(m.id), "amount": str(m.amount), "category": m.category,
            "category_label": m.get_category_display(), "status": m.status, "reason": m.reason,
            "risk_score": m.risk_score, "balance_after": str(m.balance_after) if m.balance_after is not None else None,
            "sequence": m.sequence, "cash_box": m.cash_box.name}


def terminal_status(req):
    S = Req.Status
    name = ""
    if req.status == S.APPROVED:
        message = {Req.Purpose.LOGIN: "Acceso concedido", Req.Purpose.REGISTER: "Registro completo",
                   Req.Purpose.WITHDRAW: "Retire el efectivo"}.get(req.purpose, "Rostro guardado")
        if req.employee_id:
            name = req.employee.first_name
        elif req.user:
            name = req.user.first_name or (getattr(getattr(req.user, "profile", None), "full_name", "") or "").split(" ")[0]
    elif req.status == S.REGISTERED_PENDING:
        message, name = "Espere aprobacion", (req.pending_data.get("full_name") or "").split(" ")[0]
    elif req.status in Req.ACTIVE:
        message = "Verificando"
    else:
        message = TERMINAL_REASONS.get(req.reason, "No verificado")
    body = {"status": req.status, "message": biometrics.to_terminal_text(message),
            "name": biometrics.to_terminal_text(name)}
    if req.purpose == Req.Purpose.WITHDRAW and req.movement_id:
        body["amount"] = f"{req.movement.amount:.0f}"
        body["open_drawer"] = req.status == S.APPROVED  # el relé abre la gaveta solo con el retiro aprobado
    return body


# --------------------------------------------------------------------------
# Lado ESP32
# --------------------------------------------------------------------------
def confirm_code(req, code, request):
    if req.status != Req.Status.WAITING_TERMINAL:
        return {"ok": False, "message": "Solicitud no vigente", "status": req.status}
    if hmac.compare_digest(req.code_hash, digest(f"{req.purpose}:{code}")):
        req.status = Req.Status.CONFIRMED
        req.save(update_fields=["status"])
        return {"ok": True}
    req.code_attempts += 1
    req.save(update_fields=["code_attempts"])
    if req.code_attempts >= settings.BIOMETRIC_CODE_MAX_ATTEMPTS:
        reject(req, "wrong_code", request)
        return {"ok": False, "message": "Demasiados intentos", "status": "rejected"}
    register_failure(req.email, req.ip)
    left = settings.BIOMETRIC_CODE_MAX_ATTEMPTS - req.code_attempts
    return {"ok": False, "message": f"Le quedan {left} intento{'s' if left > 1 else ''}"}


def _camera_key(req):
    return f"bio:{req.id}:camera_failures"


def wait_for_frame(order, timeout):
    """Espera a que el navegador responda la orden. Se reemplaza en las pruebas."""
    deadline = time.monotonic() + timeout
    while True:
        order.refresh_from_db(fields=["status", "result"])
        if order.status in (CaptureOrder.Status.DONE, CaptureOrder.Status.EXPIRED):
            return order
        now = time.monotonic()
        if order.status == CaptureOrder.Status.PROCESSING:
            if now >= deadline + 2:  # el análisis no terminó a tiempo para el timeout de 6 s del ESP32
                return order
            time.sleep(0.05)
            continue
        if now >= deadline:
            CaptureOrder.objects.filter(pk=order.pk, status=CaptureOrder.Status.WAITING_FRAME).update(
                status=CaptureOrder.Status.EXPIRED)
            continue
        time.sleep(0.1)


def trigger_capture(req, stage, seq, request, rtt_ms=None):
    """El ESP32 ordena una captura. Devuelve (http_status, body) para la terminal."""
    required = required_for(req)
    req.expire_if_needed()
    progress = load_progress(req)
    current = req.steps[progress["index"]] if progress["index"] < len(req.steps) else None
    if req.status not in (Req.Status.CONFIRMED, Req.Status.CAPTURING) or stage != current:
        # Solicitud terminada o etapa ya cerrada: la terminal cierra la etapa y consulta el resultado.
        msg = terminal_status(req)["message"] if not req.is_active else ""
        return 200, {"valid": False, "filled": required, "required": required, "stage_done": True,
                     "message": msg, "yaw": None}
    if req.status == Req.Status.CONFIRMED:
        req.status = Req.Status.CAPTURING
        req.save(update_fields=["status"])

    CaptureOrder.objects.filter(biometric_request=req, status=CaptureOrder.Status.WAITING_FRAME).update(
        status=CaptureOrder.Status.EXPIRED)
    order = CaptureOrder.objects.create(
        terminal=req.terminal, biometric_request=req, stage=stage, seq=max(0, min(int(seq), 32000)),
        terminal_rtt_ms=rtt_ms, expires_at=timezone.now() + timedelta(seconds=settings.BIOMETRIC_CAPTURE_WAIT_SECONDS),
    )
    order = wait_for_frame(order, settings.BIOMETRIC_CAPTURE_WAIT_SECONDS)
    if order.status != CaptureOrder.Status.DONE:
        failures = cache.get(_camera_key(req), 0) + 1
        cache.set(_camera_key(req), failures, PROGRESS_TTL)
        if failures >= settings.BIOMETRIC_CAMERA_MAX_FAILURES:
            req.refresh_from_db()
            if req.is_active:
                reject(req, "camera_unavailable", request)
        return 504, {"valid": False, "filled": progress["filled"], "required": required, "stage_done": False,
                     "message": "Camara no disponible", "yaw": None}
    cache.delete(_camera_key(req))
    body = dict(order.result)
    body["message"] = biometrics.to_terminal_text(body.get("message", ""))
    return 200, body


# --------------------------------------------------------------------------
# Lado navegador: un cuadro por orden
# --------------------------------------------------------------------------
def open_order(req):
    return CaptureOrder.objects.filter(biometric_request=req, status=CaptureOrder.Status.WAITING_FRAME,
                                       expires_at__gt=timezone.now()).order_by("created_at").first()


def claim_order(req, order_id):
    """Reserva la orden de un solo uso. None si no existe, ya se usó o venció."""
    n = CaptureOrder.objects.filter(pk=order_id, biometric_request=req, status=CaptureOrder.Status.WAITING_FRAME,
                                    expires_at__gt=timezone.now()).update(status=CaptureOrder.Status.PROCESSING)
    return CaptureOrder.objects.get(pk=order_id) if n else None


def empty_progress():
    return {"index": 0, "filled": 0, "vectors": {}, "message": "", "stages_done": [], "last": None}


def apply_sample(progress, steps, required, stage, image):
    """Analiza un cuadro y avanza el anillo. Devuelve (result, sha, progress, fatal).

    fatal: "" | "replay" | "unavailable". La imagen no se conserva.
    """
    result = {"valid": False, "filled": progress["filled"], "required": required, "stage_done": False,
              "message": biometrics.MSG_INVALID, "yaw": None}
    sha = ""
    try:
        jpeg = biometrics.decode_frame(image)
        analysis = biometrics.analyze_frame(jpeg, stage)
        sha = analysis.sha256
        del jpeg
    except biometrics.FaceValidationError as exc:
        result["message"] = exc.message[:21]
        progress["message"] = result["message"]
        return result, sha, progress, ""
    except biometrics.BiometricUnavailable:
        result.update(stage_done=True, filled=required, message="Servicio no disponible")
        return result, sha, progress, "unavailable"

    result.update(message=analysis.message, yaw=analysis.yaw)
    fatal = ""
    if analysis.valid and not cache.add(f"bio:frame:{sha}", 1, FRAME_REPLAY_TTL):
        result.update(stage_done=True, filled=required, message=biometrics.MSG_REPLAY)
        fatal = "replay"
    elif analysis.valid and progress["last"] is not None and \
            biometrics.cosine(analysis.vector, progress["last"]) > NEAR_DUPLICATE:
        result["message"] = biometrics.MSG_REPLAY
    elif analysis.valid:
        vec = [round(float(x), 7) for x in analysis.vector]
        progress["vectors"].setdefault(stage, []).append(vec)
        progress["last"] = vec
        progress["filled"] += 1
        result.update(valid=True, filled=progress["filled"], message="")
        if progress["filled"] >= required:
            result["stage_done"] = True
            progress["stages_done"].append(stage)
            progress["index"] += 1
            progress["filled"] = 0
    progress["message"] = result["message"]
    return result, sha, progress, fatal


def finish_order(order, result, sha):
    order.result = result
    order.frame_sha256 = sha
    order.status = CaptureOrder.Status.DONE
    order.answered_at = timezone.now()
    order.save(update_fields=["result", "frame_sha256", "status", "answered_at"])


def submit_frame(req, order, image, request):
    """Analiza el cuadro (en memoria) y deja el resultado en la orden para el ESP32."""
    progress = load_progress(req)
    result, sha, progress, fatal = apply_sample(progress, req.steps, required_for(req), order.stage, image)
    if fatal == "replay":
        reject(req, "replay_suspected", request)
    elif fatal == "unavailable":
        reject(req, "unavailable", request)
    else:
        req.refresh_from_db(fields=["status"])
        if req.is_active:
            save_progress(req, progress)
            if progress["index"] >= len(req.steps):
                _finalize_safely(req, progress, request)
    finish_order(order, result, sha)
    return result


def _finalize_safely(req, progress, request):
    """Si el cierre falla (KMS, base de datos), la solicitud se rechaza con un motivo claro
    en vez de quedar "verificando" hasta vencer y hacer que la terminal repita las etapas."""
    try:
        finalize(req, progress, request)
        Req.objects.filter(pk=req.pk, decided_at__isnull=True).exclude(status__in=Req.ACTIVE).update(
            decided_at=timezone.now())
    except biometrics.KeyServiceUnavailable:
        log.exception("KMS no disponible al cerrar la solicitud %s", req.id)
        req.refresh_from_db()
        if req.is_active:
            reject(req, "kms_unavailable", request)
    except Exception:
        log.exception("Error al cerrar la solicitud biométrica %s", req.id)
        req.refresh_from_db()
        if req.is_active:
            reject(req, "unavailable", request)


# --------------------------------------------------------------------------
# Cierre
# --------------------------------------------------------------------------
def _centroids(req, progress):
    return {stage: biometrics.build_template(progress["vectors"][stage]) for stage in req.steps}


def _save_templates(owner, centroids):
    from .models import Employee

    is_employee = isinstance(owner, Employee)
    owner_type = "employee" if is_employee else "user"
    filt = {owner_type: owner}
    nonce = biometrics.new_projection_nonce()
    old = list(BiometricTemplate.objects.filter(**filt))
    for t in old:
        CloudSyncTask.objects.create(user=None if is_employee else owner, object_key=t.object_key,
                                     action=CloudSyncTask.Action.DELETE)
    BiometricTemplate.objects.filter(**filt).delete()
    for stage, (centroid, dispersion) in centroids.items():
        samples = settings.BIOMETRIC_SAMPLES["register"]
        fields = biometrics.seal_template(owner_type, str(owner.pk), stage, centroid, dispersion, samples, nonce)
        tpl = BiometricTemplate.objects.create(**filt, **fields)
        CloudSyncTask.objects.create(template=tpl, user=None if is_employee else owner, object_key=tpl.object_key)
    from .cloud_sync import sync_soon
    sync_soon()


def _grant_role(user, role):
    """Rol con el que entra al panel una cuenta auto-registrada (admin | auditor)."""
    from django.contrib.auth.models import Group
    from .authentication import AUDITOR_GROUP
    if role == "admin":
        user.is_staff = True
        user.save(update_fields=["is_staff"])
    else:
        user.groups.add(Group.objects.get_or_create(name=AUDITOR_GROUP)[0])


def _verify_owner(req, centroids):
    """Comparación 1:1 contra las plantillas de la cuenta. Devuelve (scores, ok)."""
    templates = {t.stage: t for t in BiometricTemplate.objects.filter(user=req.user)} if req.user else {}
    scores = {}
    for stage in req.steps:
        t = templates.get(stage)
        scores[stage] = round(biometrics.match_score(t, centroids[stage][0]), 4) if t else None
    ok = all(s is not None and s >= settings.BIOMETRIC_MATCH_THRESHOLD for s in scores.values())
    return scores, ok


def _finalize_withdrawal(req, centroids, request):
    from . import services
    from .models import FaceVerification

    scores, ok = _verify_owner(req, centroids)
    req.similarity = scores
    req.save(update_fields=["similarity"])
    valid = [s for s in scores.values() if s is not None]
    FaceVerification.objects.create(movement=req.movement, step=FaceVerification.Step.REQUESTER, user=req.user,
                                    matched=ok, similarity=min(valid) if valid else None,
                                    reason="ok" if ok else "no_match")
    if not ok:
        return reject(req, "no_match", request)
    movement = services.finish_panel_withdrawal(req.movement, req.user, request)
    if movement.status != movement.Status.APPROVED:
        return reject(req, movement.reason or "no_match", request)
    req.status = Req.Status.APPROVED
    req.save(update_fields=["status"])
    audit(request, "movement.face_authorized", target=f"movement:{movement.id}", actor_label=req.email,
          similarity=scores, request_id=str(req.id))


def finalize(req, progress, request):
    centroids = _centroids(req, progress)
    if req.purpose == Req.Purpose.WITHDRAW:
        _finalize_withdrawal(req, centroids, request)
    elif req.purpose == Req.Purpose.LOGIN:
        templates = {t.stage: t for t in BiometricTemplate.objects.filter(user=req.user)} if req.user else {}
        scores = {}
        for stage in req.steps:
            t = templates.get(stage)
            scores[stage] = round(biometrics.match_score(t, centroids[stage][0]), 4) if t else None
        req.similarity = scores
        ok = all(s is not None and s >= settings.BIOMETRIC_MATCH_THRESHOLD for s in scores.values())
        if not ok:
            return reject(req, "no_match", request)
        req.status = Req.Status.APPROVED
        req.save(update_fields=["status", "similarity"])
    elif req.purpose == Req.Purpose.ENROLL and req.employee_id:
        front = centroids["front"][0]
        for t in BiometricTemplate.objects.filter(stage="front", employee__isnull=False).exclude(employee=req.employee):
            if biometrics.match_score(t, front) >= settings.BIOMETRIC_MATCH_THRESHOLD:
                return reject(req, "face_already_registered", request)
        with transaction.atomic():
            _save_templates(req.employee, centroids)
            req.employee.enrolled_at = timezone.now()
            req.employee.save(update_fields=["enrolled_at"])
            req.status = Req.Status.APPROVED
            req.save(update_fields=["status"])
        audit(request, "employee.enroll", target=f"employee:{req.employee_id}", stages=req.steps)
    elif req.purpose == Req.Purpose.ENROLL:
        with transaction.atomic():
            _save_templates(req.user, centroids)
            req.status = Req.Status.APPROVED
            req.save(update_fields=["status"])
        audit(request, "auth.biometric_enrolled", target=req.email, actor_label=req.email, stages=req.steps)
    else:
        front = centroids["front"][0]
        for t in BiometricTemplate.objects.filter(stage="front", user__isnull=False):
            if biometrics.match_score(t, front) >= settings.BIOMETRIC_MATCH_THRESHOLD:
                return reject(req, "face_already_registered", request)
        User = get_user_model()
        data = req.pending_data
        with transaction.atomic():
            if User.objects.filter(email__iexact=req.email).exists() or \
                    User.objects.filter(username__iexact=req.email).exists():
                transaction.set_rollback(True)
                return reject(req, "email_taken", request)
            parts = data["full_name"].split(" ", 1)
            user = User(username=req.email, email=req.email, first_name=parts[0][:150],
                        last_name=(parts[1] if len(parts) > 1 else "")[:150], is_active=True)
            user.password = data["password_hash"]
            user.save()
            auto = settings.REGISTRATION_AUTO_APPROVE
            if auto:
                _grant_role(user, settings.REGISTER_DEFAULT_ROLE)
            UserProfile.objects.create(user=user, full_name=data["full_name"],
                                       status=UserProfile.Status.ACTIVE if auto else UserProfile.Status.PENDING,
                                       approved_at=timezone.now() if auto else None,
                                       registered_via="terminal", consent_at=data.get("consent_at"))
            _save_templates(user, centroids)
            req.user = user
            req.status = Req.Status.APPROVED if auto else Req.Status.REGISTERED_PENDING
            req.pending_data = {"full_name": data["full_name"]}
            req.save(update_fields=["user", "status", "pending_data"])
        audit(request, "auth.registered", target=req.email, actor_label=req.email, stages=req.steps)
    cache.delete(_pkey(req))
