"""Registra una terminal ESP32 junto a una caja y muestra su ID y secreto para el firmware.

    python manage.py create_terminal "Caja principal - Terminal 1" --cash-box "Caja principal"
"""
import uuid

from django.core.management.base import BaseCommand, CommandError

from core.models import CashBox, Terminal
from core.security import terminal_secret


class Command(BaseCommand):
    help = "Crea una terminal ESP32 y muestra sus credenciales (una sola vez)"

    def add_arguments(self, parser):
        parser.add_argument("name")
        parser.add_argument("--cash-box", required=True, help="UUID o nombre de la caja")

    def handle(self, *args, **opts):
        ref = opts["cash_box"]
        try:
            box = CashBox.objects.get(pk=uuid.UUID(ref))
        except (ValueError, CashBox.DoesNotExist):
            matches = list(CashBox.objects.filter(name=ref)[:2])
            if len(matches) != 1:
                raise CommandError(f'No se encontró una única caja llamada "{ref}"')
            box = matches[0]
        t = Terminal.objects.create(name=opts["name"], cash_box=box)
        self.stdout.write(self.style.SUCCESS(f'Terminal creada para "{box.name}". Copie estos valores en el firmware:'))
        self.stdout.write(f'DEVICE_ID     = "{t.id}"')
        self.stdout.write(f'DEVICE_SECRET = "{terminal_secret(t)}"')
