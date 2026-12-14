"""Retiros y arqueos con el mismo protocolo de captura que el login.

El ESP32 ordena cada cuadro (long-poll de 3 s). La página /terminal-camara responde.
La caja identifica 1:N contra los empleados activos: el frente elige y el perfil confirma.
Si los dos mejores frentes quedan a menos de BIOMETRIC_AMBIGUITY_MARGIN, el resultado es ambiguous.
"""
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from . import biometrics, risk
from .biometric_flow import PROGRESS_TTL, apply_sample, empty_progress, finish_order, wait_for_frame
from .models import BiometricTemplate, CaptureOrder, CashMovement, CountSession, FaceVerification
from .security import audit

SAMPLES = 4
SHORT = {
    "no_match": "Rostro no reconocido",
    "ambiguous": "Rostro ambiguo",
    "insufficient": "Saldo insuficiente",
    "single_limit": "Excede su limite",
    "daily_limit": "Excede limite diario",
    "same_person": "No puede ser el mismo",
    "not_approver": "No puede aprobar",
    "not_allowed": "Sin permiso",
    "inactive": "Empleado inactivo",
    "high_risk": "Bloqueado por riesgo",
    "camera_unavailable": "Camara no disponible",
    "timeout": "Tiempo agotado",
    "cancelled": "Cancelado",
    "replay_suspected": "Imagen repetida",
}


def verification_stages():
    import secrets

    return ["front", secrets.choice(["left_profile", "right_profile"])]


def terminal_message(reason):
    return biometrics.to_terminal_text(SHORT.get(reason, "No autorizado"))


def _key(kind, pk, step=""):
    return f"cap:{kind}:{pk}:{step}"


def _load(key):
    return cache.get(key) or empty_progress()


def _save(key, progress):
    cache.set(key, progress, PROGRESS_TTL)


def identify(centroids):
    """Mejor frente entre empleados activos, confirmado con el perfil pedido."""
    front = centroids["front"][0]
    profile_stage = next(stage for stage in centroids if stage != "front")
    scored = []
    templates = BiometricTemplate.objects.filter(stage="front", employee__is_active=True).select_related("employee")
    for template in templates:
        score = biometrics.match_score(template, front)
        if score >= settings.BIOMETRIC_MATCH_THRESHOLD:
            scored.append((template.employee, score))
    scored.sort(key=lambda item: -item[1])
    if not scored:
        return None, {}, CashMovement.Reason.NO_MATCH
    if len(scored) > 1 and scored[0][1] - scored[1][1] < settings.BIOMETRIC_AMBIGUITY_MARGIN:
        return None, {"front": [round(scored[0][1], 4), round(scored[1][1], 4)]}, CashMovement.Reason.AMBIGUOUS
    employee, front_score = scored[0]
    profile = BiometricTemplate.objects.filter(employee=employee, stage=profile_stage).first()
    scores = {"front": round(front_score, 4)}
    if profile is None:
        return None, scores, CashMovement.Reason.NO_MATCH
    profile_score = biometrics.match_score(profile, centroids[profile_stage][0])
    scores[profile_stage] = round(profile_score, 4)
    if profile_score < settings.BIOMETRIC_MATCH_THRESHOLD:
        return None, scores, CashMovement.Reason.NO_MATCH
    return employee, scores, ""


def _centroids(steps, progress):
    return {stage: biometrics.build_template(progress["vectors"][stage]) for stage in steps}


def _trigger(steps, stage, seq, active, progress, make_order, camera_key, on_camera_exhausted):
    required = SAMPLES
    current = steps[progress["index"]] if progress["index"] < len(steps) else None
    if not active or stage != current:
        return 200, {"valid": False, "filled": required, "required": required, "stage_done": True,
                     "message": "", "yaw": None}
    order = make_order(stage, max(0, min(int(seq), 32000)))
    order = wait_for_frame(order, settings.BIOMETRIC_CAPTURE_WAIT_SECONDS)
    if order.status != CaptureOrder.Status.DONE:
        failures = cache.get(camera_key, 0) + 1
        cache.set(camera_key, failures, PROGRESS_TTL)
        if failures >= settings.BIOMETRIC_CAMERA_MAX_FAILURES:
            on_camera_exhausted()
        return 504, {"valid": False, "filled": progress["filled"], "required": required, "stage_done": False,
                     "message": "Camara no disponible", "yaw": None}
    cache.delete(camera_key)
    body = dict(order.result)
    body["message"] = biometrics.to_terminal_text(body.get("message", ""))
    return 200, body


def _new_order(terminal, stage, seq, **owner):
    CaptureOrder.objects.filter(terminal=terminal, status=CaptureOrder.Status.WAITING_FRAME).update(
        status=CaptureOrder.Status.EXPIRED)
    return CaptureOrder.objects.create(
        terminal=terminal, stage=stage, seq=seq, **owner,
        expires_at=timezone.now() + timedelta(seconds=settings.BIOMETRIC_CAPTURE_WAIT_SECONDS),
    )


# --------------------------------------------------------------------------
# Retiros
# --------------------------------------------------------------------------
def trigger_movement(movement, step, stage, seq, request):
    from . import services

    movement.expire_if_needed()
    needed = (CashMovement.Status.PENDING_REQUESTER if step == FaceVerification.Step.REQUESTER
              else CashMovement.Status.PENDING_APPROVER)
    steps = list(movement.face_stages.get(step) or [])
    key = _key("mov", movement.id, step)
    progress = _load(key)

    def exhausted():
        movement.refresh_from_db()
        if movement.is_pending:
            services._reject(movement, CashMovement.Reason.CAMERA, request)

    return _trigger(
        steps, stage, seq, movement.status == needed and bool(steps), progress,
        lambda st, n: _new_order(movement.terminal, st, n, movement=movement, step=step),
        f"cap:mov:{movement.id}:camera", exhausted,
    )


def submit_movement_frame(order, image, request):
    from . import services

    movement = order.movement
    step = order.step
    steps = list(movement.face_stages.get(step) or [])
    key = _key("mov", movement.id, step)
    progress = _load(key)
    result, sha, progress, fatal = apply_sample(progress, steps, SAMPLES, order.stage, image)
    if fatal == "replay":
        services._reject(movement, "replay_suspected", request)
        cache.delete(key)
    elif fatal == "unavailable":
        services._reject(movement, CashMovement.Reason.CAMERA, request)
        cache.delete(key)
    else:
        movement.refresh_from_db(fields=["status"])
        if movement.is_pending:
            _save(key, progress)
            if progress["index"] >= len(steps):
                _finish_movement(movement, step, steps, progress, request)
                cache.delete(key)
    finish_order(order, result, sha)
    return result


def _finish_movement(movement, step, steps, progress, request):
    from . import services

    employee, scores, reason = identify(_centroids(steps, progress))
    front = scores.get("front")
    FaceVerification.objects.create(
        movement=movement, step=step, employee=employee, matched=not reason,
        similarity=front if isinstance(front, float) else None, reason=reason or CashMovement.Reason.OK,
    )
    movement.capture_source = "terminal"
    if reason:
        return services._reject(movement, reason, request, step=step, similarity=scores)
    if step == FaceVerification.Step.REQUESTER:
        block = services._check_requester(movement, employee)
        movement.requester = employee
        if block:
            return services._reject(movement, block, request, step=step, employee=str(employee.id))
        movement.risk_score, movement.risk_flags = risk.score(movement, employee)
        if movement.risk_score >= settings.RISK_DUAL:
            audit(request, "risk.alert", target=f"movement:{movement.id}", score=movement.risk_score,
                  flags=movement.risk_flags)
        if movement.risk_score >= settings.RISK_BLOCK:
            services._publish_high_risk(movement)
            return services._reject(movement, CashMovement.Reason.HIGH_RISK, request, score=movement.risk_score)
        if movement.risk_score >= settings.RISK_DUAL:
            movement.requires_dual = True
        if movement.requires_dual:
            stages = dict(movement.face_stages)
            stages["approver"] = verification_stages()
            movement.face_stages = stages
            movement.status, movement.reason = CashMovement.Status.PENDING_APPROVER, ""
            movement.save()
            audit(request, "movement.dual_required", target=f"movement:{movement.id}",
                  amount=str(movement.amount), score=movement.risk_score)
            return movement
        return services.approve_movement(movement, request=request)
    block = services._check_approver(movement, employee)
    if block:
        movement.approver = employee
        return services._reject(movement, block, request, step=step, employee=str(employee.id))
    return services.approve_movement(movement, approver=employee, request=request)


# --------------------------------------------------------------------------
# Arqueos
# --------------------------------------------------------------------------
def start_count(terminal, counted, note=""):
    now = timezone.now()
    CountSession.objects.filter(terminal=terminal, status=CountSession.Status.CAPTURING).update(
        status=CountSession.Status.EXPIRED, reason="superseded")
    return CountSession.objects.create(
        terminal=terminal, cash_box=terminal.cash_box, counted=counted, note=note[:200],
        stages=verification_stages(), expires_at=now + timedelta(seconds=settings.MOVEMENT_TTL_SECONDS),
    )


def trigger_count(session, stage, seq, request):
    session.expire_if_needed()
    steps = list(session.stages)
    key = _key("count", session.id)
    progress = _load(key)

    def exhausted():
        session.refresh_from_db()
        if session.status == CountSession.Status.CAPTURING:
            session.status, session.reason = CountSession.Status.REJECTED, CashMovement.Reason.CAMERA
            session.save(update_fields=["status", "reason"])

    return _trigger(
        steps, stage, seq, session.status == CountSession.Status.CAPTURING, progress,
        lambda st, n: _new_order(session.terminal, st, n, count_session=session),
        f"cap:count:{session.id}:camera", exhausted,
    )


def submit_count_frame(order, image, request):
    session = order.count_session
    steps = list(session.stages)
    key = _key("count", session.id)
    progress = _load(key)
    result, sha, progress, fatal = apply_sample(progress, steps, SAMPLES, order.stage, image)
    if fatal:
        session.status, session.reason = CountSession.Status.REJECTED, "replay_suspected" if fatal == "replay" else "camera_unavailable"
        session.save(update_fields=["status", "reason"])
        cache.delete(key)
    else:
        session.refresh_from_db(fields=["status"])
        if session.status == CountSession.Status.CAPTURING:
            _save(key, progress)
            if progress["index"] >= len(steps):
                _finish_count(session, steps, progress, request)
                cache.delete(key)
    finish_order(order, result, sha)
    return result


def _finish_count(session, steps, progress, request):
    from .services import register_count

    employee, scores, reason = identify(_centroids(steps, progress))
    session.similarity = scores
    if not reason and employee and not employee.can_approve:
        reason = CashMovement.Reason.NOT_APPROVER
    if reason:
        session.status, session.reason = CountSession.Status.REJECTED, reason
        session.save(update_fields=["status", "reason", "similarity"])
        audit(request, "cashbox.count_denied", target=f"cashbox:{session.cash_box_id}", reason=reason)
        return
    count = register_count(session.cash_box, session.counted, session.note, employee=employee, request=request,
                           source="terminal")
    FaceVerification.objects.create(
        cash_count=count, step=FaceVerification.Step.COUNT, employee=employee, matched=True,
        similarity=scores.get("front"), reason=CashMovement.Reason.OK,
    )
    session.count, session.status, session.reason = count, CountSession.Status.DONE, ""
    session.save(update_fields=["count", "status", "reason", "similarity"])


def issue_camera_order(terminal):
    """Orden abierta para la webcam de la caja.

    Primero una orden que ya espera (retiro o login). Un arqueo solo abre orden nueva
    si no hay un retiro pendiente: el ESP32 es quien pide los cuadros del retiro.
    """
    now = timezone.now()
    movement_pending = CashMovement.objects.filter(
        terminal=terminal, status__in=CashMovement.PENDING, expires_at__gt=now).exists()
    waiting = CaptureOrder.objects.filter(
        terminal=terminal, status=CaptureOrder.Status.WAITING_FRAME, expires_at__gt=now,
    ).order_by("created_at")
    for order in waiting:
        if order.count_session_id and movement_pending:
            continue
        return order
    if movement_pending:
        return None
    session = CountSession.objects.filter(
        terminal=terminal, status=CountSession.Status.CAPTURING, expires_at__gt=now,
    ).order_by("created_at").first()
    if session is None:
        return None
    if CaptureOrder.objects.filter(count_session=session, status=CaptureOrder.Status.PROCESSING).exists():
        return None
    progress = _load(_key("count", session.id))
    if progress["index"] >= len(session.stages):
        return None
    return _new_order(terminal, session.stages[progress["index"]], progress["filled"] + 1, count_session=session)


def claim_any(order_id, terminal_id):
    now = timezone.now()
    updated = CaptureOrder.objects.filter(
        pk=order_id, terminal_id=terminal_id, status=CaptureOrder.Status.WAITING_FRAME, expires_at__gt=now,
    ).update(status=CaptureOrder.Status.PROCESSING)
    if not updated:
        return None
    return CaptureOrder.objects.select_related("movement", "count_session", "biometric_request").get(pk=order_id)


def camera_state(terminal):
    """Progreso que dibuja el anillo en la página de la caja."""
    now = timezone.now()
    movement = CashMovement.objects.filter(
        terminal=terminal, status__in=CashMovement.PENDING, expires_at__gt=now,
    ).order_by("created_at").first()
    if movement:
        step = (FaceVerification.Step.REQUESTER if movement.status == CashMovement.Status.PENDING_REQUESTER
                else FaceVerification.Step.APPROVER)
        steps = list(movement.face_stages.get(step) or [])
        progress = _load(_key("mov", movement.id, step))
        stage = steps[min(progress["index"], max(len(steps) - 1, 0))] if steps else ""
        return {"kind": "withdrawal", "stage": stage, "filled": progress["filled"], "required": SAMPLES,
                "message": progress["message"], "stages": steps, "stages_done": progress["stages_done"],
                "title": "Cajero" if step == FaceVerification.Step.REQUESTER else "Supervisor"}
    session = CountSession.objects.filter(
        terminal=terminal, status=CountSession.Status.CAPTURING, expires_at__gt=now,
    ).order_by("created_at").first()
    if session:
        steps = list(session.stages)
        progress = _load(_key("count", session.id))
        stage = steps[min(progress["index"], max(len(steps) - 1, 0))] if steps else ""
        return {"kind": "count", "id": str(session.id), "stage": stage, "filled": progress["filled"],
                "required": SAMPLES, "message": progress["message"], "stages": steps,
                "stages_done": progress["stages_done"], "title": "Arqueo"}
    return None
