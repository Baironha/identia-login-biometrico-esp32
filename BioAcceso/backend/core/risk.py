"""Motor de riesgo: puntúa cada retiro (0-100) con reglas explicables.

Cada regla que se cumple agrega una bandera y sus puntos. Con RISK_DUAL puntos
el retiro exige el rostro de un supervisor; con RISK_BLOCK se rechaza y alerta.
"""
import statistics
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone

RULES = {
    "fuera_de_horario": 25,
    "fin_de_semana": 10,
    "monto_atipico": 25,
    "fraccionamiento": 40,
    "rafaga": 20,
    "cerca_limite_diario": 10,
    "faltantes_previos": 15,
    "monto_redondo_repetido": 10,
}

# Explicación en lenguaje simple para el panel de alertas
EXPLANATIONS = {
    "fuera_de_horario": "Retiro hecho fuera del horario del negocio",
    "fin_de_semana": "Retiro hecho en fin de semana",
    "monto_atipico": "El monto es mucho mayor de lo que esta persona suele retirar",
    "fraccionamiento": "Partió un retiro grande en varios retiros pequeños para no pedir supervisor",
    "rafaga": "Muchos retiros seguidos en poco tiempo",
    "cerca_limite_diario": "Con este retiro casi llega a su límite diario",
    "faltantes_previos": "La caja tuvo un faltante en un arqueo reciente",
    "monto_redondo_repetido": "Repite exactamente el mismo monto varias veces hoy",
}


def level(score: int) -> str:
    if score >= settings.RISK_BLOCK:
        return "alto"
    if score >= settings.RISK_DUAL:
        return "medio"
    return "bajo"


def start_of_day(dt):
    return timezone.localtime(dt).replace(hour=0, minute=0, second=0, microsecond=0)


def _owner_filter(person):
    """Retiros de un empleado (terminal) o de una cuenta del panel (retiro pedido desde la web)."""
    from .models import Employee

    return {"requester": person} if isinstance(person, Employee) else {"created_by_user": person,
                                                                        "requester__isnull": True}


def daily_limit(person) -> Decimal:
    limit = getattr(person, "daily_limit", None)
    return Decimal(limit if limit is not None else settings.WITHDRAW_DAILY_LIMIT)


def approved_withdrawals(person):
    from .models import CashMovement

    return CashMovement.objects.filter(
        kind=CashMovement.Kind.WITHDRAWAL, status=CashMovement.Status.APPROVED, **_owner_filter(person)
    )


def withdrawn_today(person, at=None) -> Decimal:
    at = at or timezone.now()
    total = approved_withdrawals(person).filter(decided_at__gte=start_of_day(at)).aggregate(s=Sum("amount"))["s"]
    return total or Decimal("0")


def score(movement, employee):
    """Devuelve (puntaje 0-100, lista de banderas) para un retiro y su solicitante.

    `employee` es un Employee (retiro en la terminal) o un usuario del panel (retiro pedido desde la web).
    """
    from .models import CashCount

    at = movement.created_at
    local = timezone.localtime(at)
    amount = Decimal(movement.amount)
    threshold = movement.cash_box.dual_threshold
    history = approved_withdrawals(employee).exclude(pk=movement.pk)
    flags = []

    open_h, close_h = settings.BUSINESS_HOURS
    if not (open_h <= local.hour < close_h):
        flags.append("fuera_de_horario")
    if local.weekday() in settings.WEEKEND_DAYS:
        flags.append("fin_de_semana")

    previous = [float(a) for a in history.filter(created_at__lt=at).values_list("amount", flat=True)]
    if len(previous) >= 5:
        mean, std = statistics.mean(previous), statistics.pstdev(previous)
        if float(amount) > mean + 2 * std:
            flags.append("monto_atipico")

    last_hour = history.filter(created_at__gte=at - timedelta(minutes=60), created_at__lte=at)
    low, high = threshold * Decimal("0.7"), threshold
    if low <= amount < high:
        near = last_hour.filter(amount__gte=low, amount__lt=high).count()
        if near + 1 >= 3:
            flags.append("fraccionamiento")

    if history.filter(created_at__gte=at - timedelta(minutes=30), created_at__lte=at).count() + 1 >= 4:
        flags.append("rafaga")

    if withdrawn_today(employee, at) + amount > daily_limit(employee) * Decimal("0.9"):
        flags.append("cerca_limite_diario")

    if CashCount.objects.filter(
        cash_box_id=movement.cash_box_id, difference__lt=0, created_at__gte=at - timedelta(days=7)
    ).exists():
        flags.append("faltantes_previos")

    if history.filter(amount=amount, created_at__gte=start_of_day(at)).count() + 1 >= 3:
        flags.append("monto_redondo_repetido")

    return min(100, sum(RULES[f] for f in flags)), flags
