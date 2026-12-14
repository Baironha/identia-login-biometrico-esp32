"""Crea una cuenta con rol de administrador del panel, que entra con su correo."""
import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email


class Command(BaseCommand):
    help = "Crea un administrador del panel (rol admin) que entra con su correo"

    def add_arguments(self, parser):
        parser.add_argument("email")

    def handle(self, *args, **opts):
        email = opts["email"].strip().lower()
        validate_email(email)
        User = get_user_model()
        if User.objects.filter(email__iexact=email).exists():
            raise CommandError(f"Ya existe una cuenta con el correo {email}")
        password = getpass.getpass("Contraseña del administrador: ")
        validate_password(password)
        User.objects.create_superuser(email, email=email, password=password)
        self.stdout.write(self.style.SUCCESS(f"Administrador {email} creado"))
