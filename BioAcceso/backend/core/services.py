"""Lógica de negocio de Identia: retiros con verificación facial, reposiciones y arqueos.

Reglas clave:
  - El saldo de una caja solo cambia dentro de transaction.atomic() con
    select_for_update(), así dos aprobaciones simultáneas no dejan saldo negativo.
  - Todo movimiento aprobado se sella en el libro inalterable.
  - Montos altos o de riesgo exigen el rostro de un supervisor distinto.
"""
import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import ledger, risk
from .models import CashBox, CashCount, CashMovement
from .security import audit

log = logging.getLogger(__name__)

M = CashMovement
Reason = CashMovement.Reason
Status = CashMovement.Status


# --------------------------------------------------------------------------
# Retiros desde la terminal
# --------------------------------------------------------------------------
def create_withdrawal(terminal, amount: Decimal, category: str, note: str = "", request=None) -> CashMovement:
    from .cash_capture import verification_stages

    now = timezone.now()
    box = terminal.cash_box
    pending = M.objects.filter(terminal=terminal, status__in=M.PENDING)
    pending.filter(expires_at__lte=now).update(status=Status.EXPIRED, reason=Reason.TIMEOUT, decided_at=now)
    # Solo un movimiento pendiente por terminal: el anterior se cancela.
    pending.update(status=Status.CANCELLED, reason=Reason.CANCELLED, decided_at=now)

    movement = M(
        cash_box=box, terminal=terminal, kind=M.Kind.WITHDRAWAL, direction=M.Direction.OUT,
        amount=amount, category=category, note=note,
        requires_dual=amount >= box.dual_threshold,
        face_stages={"requester": verification_stages()},
        created_at=now, expires_at=now + timedelta(seconds=settings.MOVEMENT_TTL_SECONDS),
    )
    if amount > box.balance:
        movement.status, movement.reason, movement.decided_at = Status.REJECTED, Reason.INSUFFICIENT, now
    movement.save()
    audit(request, "movement.create", target=f"movement:{movement.id}", amount=str(amount),
          category=category, status=movement.status)
    return movement


def cancel_movement(movement: CashMovement, request=None) -> CashMovement:
    movement.expire_if_needed()
    if movement.is_pending:
        movement.status, movement.reason, movement.decided_at = Status.CANCELLED, Reason.CANCELLED, timezone.now()
        movement.save(update_fields=["status", "reason", "decided_at"])
        audit(request, "movement.cancelled", target=f"movement:{movement.id}")
    return movement


def _reject(movement, reason, request=None, **details):
    movement.status, movement.reason, movement.decided_at = Status.REJECTED, reason, timezone.now()
    movement.save()
    audit(request, "movement.rejected", target=f"movement:{movement.id}", reason=reason, **details)
    return movement


def _check_requester(movement, employee):
    if not employee.is_active:
        return Reason.INACTIVE
    if not employee.can_withdraw:
        return Reason.NOT_ALLOWED
    if movement.amount > employee.single_limit:
        return Reason.SINGLE_LIMIT
    if risk.withdrawn_today(employee) + movement.amount > employee.daily_limit:
        return Reason.DAILY_LIMIT
    return ""


def _check_approver(movement, employee):
    if employee.pk == movement.requester_id:
        return Reason.SAME_PERSON
    if not employee.is_active:
        return Reason.INACTIVE
    if not employee.can_approve:
        return Reason.NOT_APPROVER
    return ""


def _publish_high_risk(movement):
    """Métrica personalizada en CloudWatch para la alarma por SNS (solo en AWS)."""
    if not settings.CLOUDWATCH_METRICS:
        return
    try:
        import boto3

        boto3.client("cloudwatch", region_name=settings.AWS_REGION).put_metric_data(
            Namespace="Identia", MetricData=[{"MetricName": "HighRiskMovements", "Value": 1, "Unit": "Count"}]
        )
    except Exception:
        log.exception("No se pudo publicar la métrica de riesgo")


# --------------------------------------------------------------------------
# Aprobación atómica y sellado en el libro
# --------------------------------------------------------------------------
def approve_movement(movement: CashMovement, approver=None, request=None) -> CashMovement:
    with transaction.atomic():
        box = CashBox.objects.select_for_update().get(pk=movement.cash_box_id)
        current = M.objects.select_for_update().only("status").get(pk=movement.pk)
        if current.status not in M.PENDING:
            movement.refresh_from_db()
            return movement  # otra petición ya lo resolvió
        amount = Decimal(movement.amount)
        if movement.direction == M.Direction.OUT and box.balance < amount:
            movement.status, movement.reason, movement.decided_at = Status.REJECTED, Reason.INSUFFICIENT, timezone.now()
            movement.save()
            rejected = True
        else:
            movement.balance_before = box.balance
            box.balance = box.balance - amount if movement.direction == M.Direction.OUT else box.balance + amount
            movement.balance_after = box.balance
            movement.status, movement.reason = Status.APPROVED, Reason.OK
            if approver is not None:
                movement.approver = approver
            movement.decided_at = timezone.now()
            ledger.seal(movement)
            box.save(update_fields=["balance"])
            movement.save()
            rejected = False
    if rejected:
        audit(request, "movement.rejected", target=f"movement:{movement.id}", reason=Reason.INSUFFICIENT)
    else:
        audit(request, "movement.approved", target=f"movement:{movement.id}", kind=movement.kind,
              amount=str(movement.amount), sequence=movement.sequence, balance=str(movement.balance_after),
              **({"note": movement.note} if movement.note else {}))
    return movement


def replenish(cash_box: CashBox, amount: Decimal, note: str = "", user=None, request=None,
              source="panel") -> CashMovement:
    now = timezone.now()
    movement = M.objects.create(
        cash_box=cash_box, kind=M.Kind.REPLENISHMENT, direction=M.Direction.IN, amount=amount,
        category=M.Category.OTHER, note=note, status=Status.PENDING_REQUESTER, created_by_user=user,
        created_at=now, expires_at=now + timedelta(seconds=settings.MOVEMENT_TTL_SECONDS), capture_source=source,
    )
    return approve_movement(movement, request=request)


def register_count(cash_box: CashBox, counted: Decimal, note: str = "", user=None, employee=None,
                   request=None, source=None) -> CashCount:
    """Arqueo: compara el efectivo contado con el saldo y genera un ajuste si hay diferencia."""
    with transaction.atomic():
        box = CashBox.objects.select_for_update().get(pk=cash_box.pk)
        count = CashCount.objects.create(
            cash_box=box, expected=box.balance, counted=counted, difference=counted - box.balance,
            counted_by=employee, registered_by=user, note=note,
        )
        if count.difference:
            now = timezone.now()
            adjustment = M.objects.create(
                cash_box=box, kind=M.Kind.ADJUSTMENT,
                direction=M.Direction.IN if count.difference > 0 else M.Direction.OUT,
                amount=abs(count.difference), category=M.Category.OTHER,
                note=f"Arqueo: {'sobrante' if count.difference > 0 else 'faltante'}",
                status=Status.PENDING_REQUESTER, requester=employee, created_by_user=user,
                created_at=now, expires_at=now + timedelta(seconds=settings.MOVEMENT_TTL_SECONDS),
                capture_source=source or ("panel" if user else "terminal"),
            )
            approve_movement(adjustment, request=request)
            count.adjustment = adjustment
            count.save(update_fields=["adjustment"])
    audit(request, "cashbox.count", target=f"cashbox:{cash_box.pk}", expected=str(count.expected),
          counted=str(counted), difference=str(count.difference))
    return count


# --------------------------------------------------------------------------
# Retiros pedidos desde el panel web (verificación facial 1:1 en la terminal)
# --------------------------------------------------------------------------
# Motivo de la solicitud biométrica -> motivo del movimiento
REQUEST_TO_MOVEMENT_REASON = {
    "no_match": Reason.NO_MATCH,
    "camera_unavailable": Reason.CAMERA,
    "unavailable": Reason.CAMERA,
    "timeout": Reason.TIMEOUT,
    "cancelled": Reason.CANCELLED,
    "denied": Reason.CANCELLED,
    "superseded": Reason.CANCELLED,
    "replay_suspected": "replay_suspected",
}


def check_panel_withdrawal(user, box: CashBox, amount: Decimal) -> str:
    """Validaciones previas (antes de pedir el rostro). Devuelve un motivo o ""."""
    if amount > box.balance:
        return Reason.INSUFFICIENT
    if amount > Decimal(settings.WITHDRAW_SINGLE_LIMIT):
        return Reason.SINGLE_LIMIT
    if risk.withdrawn_today(user) + amount > risk.daily_limit(user):
        return Reason.DAILY_LIMIT
    return ""


def start_panel_withdrawal(user, terminal, amount: Decimal, category: str, note: str, stages, expires_at,
                           request=None) -> CashMovement:
    """Abre el retiro en espera del rostro de quien lo pidió. Sin rostro válido, no se descuenta nada."""
    now = timezone.now()
    box = terminal.cash_box
    movement = M.objects.create(
        cash_box=box, terminal=terminal, kind=M.Kind.WITHDRAWAL, direction=M.Direction.OUT,
        amount=amount, category=category, note=note, created_by_user=user,
        requires_dual=False, face_stages={"requester": list(stages)},
        created_at=now, expires_at=expires_at, capture_source="panel",
    )
    audit(request, "movement.create", target=f"movement:{movement.id}", amount=str(amount),
          category=category, status=movement.status, source="panel")
    return movement


def fail_panel_withdrawal(movement: CashMovement, request_reason: str, request=None):
    movement.refresh_from_db()
    if movement.is_pending:
        _reject(movement, REQUEST_TO_MOVEMENT_REASON.get(request_reason, request_reason)[:20], request,
                source="panel")


def finish_panel_withdrawal(movement: CashMovement, user, request=None) -> CashMovement:
    """El rostro ya coincidió: motor de riesgo y aprobación atómica (saldo + libro)."""
    movement.refresh_from_db()
    if not movement.is_pending:
        return movement
    movement.capture_source = "terminal"
    movement.risk_score, movement.risk_flags = risk.score(movement, user)
    movement.save(update_fields=["capture_source", "risk_score", "risk_flags"])
    if movement.risk_score >= settings.RISK_DUAL:
        audit(request, "risk.alert", target=f"movement:{movement.id}", score=movement.risk_score,
              flags=movement.risk_flags)
    if movement.risk_score >= settings.RISK_BLOCK:
        _publish_high_risk(movement)
        return _reject(movement, Reason.HIGH_RISK, request, score=movement.risk_score)
    return approve_movement(movement, request=request)
