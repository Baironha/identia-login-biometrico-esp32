"""Crea una cuenta de auditor: puede consultar todo el panel pero no modificar nada."""
import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email

from core.authentication import AUDITOR_GROUP


class Command(BaseCommand):
    help = "Crea un usuario del grupo 'auditor' (solo lectura) que entra con su correo"

    def add_arguments(self, parser):
        parser.add_argument("email")

    def handle(self, *args, **opts):
        email = opts["email"].strip().lower()
        validate_email(email)
        User = get_user_model()
        if User.objects.filter(email__iexact=email).exists():
            raise CommandError(f"Ya existe una cuenta con el correo {email}")
        password = getpass.getpass("Contraseña del auditor: ")
        validate_password(password)
        user = User.objects.create_user(email, email=email, password=password)
        user.groups.add(Group.objects.get_or_create(name=AUDITOR_GROUP)[0])
        self.stdout.write(self.style.SUCCESS(f"Auditor {email} creado (solo lectura)"))
