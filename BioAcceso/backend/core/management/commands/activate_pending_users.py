"""Activa las cuentas que quedaron pendientes de aprobación antes de habilitar el registro libre.

    python manage.py activate_pending_users            # rol por defecto (REGISTER_DEFAULT_ROLE)
    python manage.py activate_pending_users --role admin
"""
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.biometric_flow import _grant_role
from core.models import UserProfile


class Command(BaseCommand):
    help = "Activa las cuentas pendientes de aprobación (registro libre)"

    def add_arguments(self, parser):
        parser.add_argument("--role", choices=["auditor", "admin"], default=settings.REGISTER_DEFAULT_ROLE)

    def handle(self, *args, **opts):
        pending = UserProfile.objects.select_related("user").filter(status=UserProfile.Status.PENDING)
        for p in pending:
            _grant_role(p.user, opts["role"])
            p.status, p.approved_at = UserProfile.Status.ACTIVE, timezone.now()
            p.save(update_fields=["status", "approved_at"])
            self.stdout.write(f"Activada: {p.user.email} ({opts['role']})")
        if not pending:
            self.stdout.write("No hay cuentas pendientes.")
