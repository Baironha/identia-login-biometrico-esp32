"""Genera un historial SIMULADO de retiros para probar el análisis de datos.

Todo pasa por la lógica real (límites, motor de riesgo, doble autorización, aprobación atómica y
sellado en el libro); solo se simulan las personas, las fechas y el resultado de la cámara.
Los datos quedan marcados: caja "… (simulada)", empleados con identificación SIM-xxx y
capture_source = "simulacion". La página de Análisis muestra cuántos registros son simulados.

Uso:
    python manage.py simulate_movements --days 60
"""
import random
from contextlib import contextmanager
from datetime import datetime, time, timedelta
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core import risk, services
from core.models import CashBox, CashMovement, Employee, FaceVerification

M = CashMovement
SOURCE = "simulacion"
BOX_NAME = "Caja Sucursal Centro (simulada)"
PEOPLE = [  # nombre, rol, puede aprobar
    ("Laura Méndez", "cashier", False),
    ("Carlos Rojas", "cashier", False),
    ("Daniela Vargas", "cashier", False),
    ("José Araya", "cashier", False),
    ("María Solano", "supervisor", True),
    ("Andrés Quesada", "manager", True),
]
SUSPECT = "José Araya"  # patrón de fraude sembrado a propósito para que el análisis lo encuentre
CATEGORY_AMOUNTS = {  # concepto: (peso, mínimo, máximo)
    "petty": (45, 1500, 12000),
    "suppliers": (25, 8000, 45000),
    "change": (18, 5000, 20000),
    "advance": (7, 10000, 25000),
    "other": (5, 2000, 15000),
}


@contextmanager
def at(moment):
    """Hace que timezone.now() devuelva la fecha simulada (decided_at y el hash del libro quedan coherentes)."""
    with mock.patch("django.utils.timezone.now", return_value=moment):
        yield


def round_amount(value):
    return Decimal(int(round(value / 500.0)) * 500 or 500)


class Command(BaseCommand):
    help = "Genera un historial simulado de movimientos para el análisis de datos"

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=60)
        parser.add_argument("--seed", type=int, default=42)
        parser.add_argument("--force", action="store_true", help="Agregar aunque ya existan datos simulados")

    def handle(self, *args, **opts):
        if M.objects.filter(capture_source=SOURCE).exists() and not opts["force"]:
            raise CommandError("Ya hay datos simulados. Use --force para agregar más.")
        self.rng = random.Random(opts["seed"])
        days = max(7, min(opts["days"], 365))
        self.box, created = CashBox.objects.get_or_create(
            name=BOX_NAME, defaults={"branch": "Sucursal Centro", "dual_threshold": Decimal("30000"),
                                     "max_balance": Decimal("600000")})
        self.people = self._people()
        self.cashiers = [e for e in self.people if not e.can_approve]
        self.approvers = [e for e in self.people if e.can_approve]
        start = timezone.localtime().date() - timedelta(days=days)
        with at(timezone.make_aware(datetime.combine(start, time(6, 30)))):
            if created or self.box.balance < 300000:
                services.replenish(self.box, Decimal("400000") - self.box.balance, "Fondo inicial (simulado)",
                                   source=SOURCE)
        counts = {"approved": 0, "rejected": 0, "other": 0}
        for d in range(days):
            day = start + timedelta(days=d)
            for moment, employee, amount, category in self._day_plan(day, d):
                status = self._withdraw(moment, employee, amount, category)
                counts[status if status in counts else "other"] += 1
            self._end_of_day(day, d)
        self.stdout.write(self.style.SUCCESS(
            f"Simulación lista: {days} días · {counts['approved']} retiros aprobados · "
            f"{counts['rejected']} rechazados · {counts['other']} expirados/cancelados · caja «{BOX_NAME}»"))

    # ------------------------------------------------------------------
    def _people(self):
        out = []
        for i, (name, role, approve) in enumerate(PEOPLE, 1):
            emp, _ = Employee.objects.get_or_create(document_id=f"SIM-{i:03d}", defaults={
                "full_name": name, "role": role, "can_approve": approve, "consent_accepted": True,
                "daily_limit": Decimal("120000") if name == SUSPECT else Decimal("60000"),
                "single_limit": Decimal("50000"),
            })
            out.append(emp)
        return out

    def _amount(self):
        cats = list(CATEGORY_AMOUNTS)
        cat = self.rng.choices(cats, weights=[CATEGORY_AMOUNTS[c][0] for c in cats])[0]
        _, low, high = CATEGORY_AMOUNTS[cat]
        # sesgo a montos bajos (la mayoría de gastos de caja chica son pequeños)
        value = low + (high - low) * (self.rng.random() ** 1.8)
        return round_amount(value), cat

    def _day_plan(self, day, index):
        plan = []
        weekday = day.weekday()
        if weekday == 6:  # domingo: cerrado
            return plan
        for emp in self.cashiers + self.approvers[:1]:
            n = self.rng.choice([0, 1, 1, 2, 2, 3]) if weekday < 5 else self.rng.choice([0, 0, 1])
            for _ in range(n):
                hour = self.rng.choices(range(7, 20), weights=[2, 5, 7, 8, 9, 10, 6, 5, 6, 7, 6, 4, 2])[0]
                moment = self._aware(day, hour, self.rng.randint(0, 59))
                amount, cat = self._amount()
                plan.append((moment, emp, amount, cat))
        suspect = next(e for e in self.people if e.full_name == SUSPECT)
        # Patrón 1: fraccionamiento — un monto grande partido justo debajo del umbral, dentro de una hora
        if index % 9 == 4 and weekday < 6:
            base = self._aware(day, self.rng.randint(14, 17), self.rng.randint(0, 20))
            for k in range(3):
                plan.append((base + timedelta(minutes=12 * k + self.rng.randint(0, 6)), suspect,
                             round_amount(self.rng.uniform(22000, 29500)), "suppliers"))
        # Patrón 2: retiros fuera de horario
        if index % 6 == 2:
            hour = self.rng.choice([5, 20, 21])
            plan.append((self._aware(day, hour, self.rng.randint(0, 59)), suspect,
                         round_amount(self.rng.uniform(9000, 20000)), "other"))
        return sorted(plan, key=lambda p: p[0])

    def _aware(self, day, hour, minute):
        return timezone.make_aware(datetime.combine(day, time(hour, minute, self.rng.randint(0, 59))))

    def _withdraw(self, moment, employee, amount, category):
        latency = int(self.rng.gauss(1500, 350))
        with at(moment), transaction.atomic():
            movement = M.objects.create(
                cash_box=self.box, kind=M.Kind.WITHDRAWAL, direction=M.Direction.OUT, amount=amount,
                category=category, note="Simulado", requires_dual=amount >= self.box.dual_threshold,
                created_at=moment, expires_at=moment + timedelta(seconds=settings.MOVEMENT_TTL_SECONDS),
                capture_source=SOURCE, latency_ms=max(600, latency),
                face_stages={"requester": ["front", self.rng.choice(["left_profile", "right_profile"])]},
            )
            roll = self.rng.random()
            if roll < 0.03:  # la persona no terminó (se fue o canceló)
                movement.status, movement.reason = M.Status.CANCELLED, M.Reason.CANCELLED
                movement.decided_at = moment + timedelta(seconds=20)
                movement.save()
                return "other"
            if roll < 0.065:  # rostro no reconocido / mala luz
                reason = self.rng.choice([M.Reason.NO_MATCH, M.Reason.NO_MATCH, M.Reason.LOW_QUALITY])
                FaceVerification.objects.create(movement=movement, step="requester", employee=None,
                                                matched=False, similarity=round(self.rng.uniform(0.15, 0.33), 3),
                                                reason=reason)
                services._reject(movement, reason)
                return "rejected"
            FaceVerification.objects.create(movement=movement, step="requester", employee=employee, matched=True,
                                            similarity=round(self.rng.uniform(0.55, 0.85), 3), reason="ok")
            movement.requester = employee
            block = services._check_requester(movement, employee)
            if block:
                services._reject(movement, block)
                return "rejected"
            movement.risk_score, movement.risk_flags = risk.score(movement, employee)
            if movement.risk_score >= settings.RISK_BLOCK:
                services._reject(movement, M.Reason.HIGH_RISK, score=movement.risk_score)
                return "rejected"
            if movement.risk_score >= settings.RISK_DUAL:
                movement.requires_dual = True
            approver = None
            if movement.requires_dual:
                approver = self.rng.choice([a for a in self.approvers if a.pk != employee.pk])
                FaceVerification.objects.create(movement=movement, step="approver", employee=approver,
                                                matched=True, similarity=round(self.rng.uniform(0.55, 0.85), 3),
                                                reason="ok")
            movement.save()
        with at(moment + timedelta(milliseconds=movement.latency_ms)):
            movement = services.approve_movement(movement, approver=approver)
        return "approved" if movement.status == M.Status.APPROVED else "rejected"

    def _end_of_day(self, day, index):
        self.box.refresh_from_db()
        closing = self._aware(day, 20, 30)
        if self.box.balance < Decimal("180000"):
            with at(closing):
                services.replenish(self.box, Decimal("400000") - self.box.balance, "Reposición (simulada)",
                                   source=SOURCE)
        if day.weekday() == 4:  # arqueo semanal los viernes; algunas semanas falta dinero
            self.box.refresh_from_db()
            missing = Decimal(self.rng.choice([0, 0, 0, 5000, 12500]))
            with at(closing + timedelta(minutes=10)):
                services.register_count(self.box, self.box.balance - missing, "Arqueo semanal (simulado)",
                                        source=SOURCE)
