"""Autenticación y permisos.

- Terminales ESP32: firma HMAC-SHA256 por petición (sin contraseñas ni tokens
  que viajen por la red). Cabeceras:
      X-Device-Id, X-Timestamp, X-Nonce, X-Signature
- Personas (panel): JWT de corta duración. Roles: admin (is_staff) y
  auditor (grupo "auditor", solo lectura).
"""
from django.utils import timezone
from rest_framework import authentication, exceptions, permissions
from rest_framework_simplejwt.authentication import JWTAuthentication

from .models import Terminal, UserProfile, account_status
from .security import SignatureError, client_ip, verify_terminal_signature

AUDITOR_GROUP = "auditor"
TERMINAL_GROUP = "terminal"


class ActiveAccountJWTAuthentication(JWTAuthentication):
    """JWT que deja de valer en cuanto un admin suspende o rechaza la cuenta."""

    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        if account_status(user) != UserProfile.Status.ACTIVE:
            raise exceptions.AuthenticationFailed("La cuenta no está activa")
        return user


class TerminalPrincipal:
    """Usuario 'virtual' que representa a una terminal ESP32 autenticada."""

    is_authenticated = True
    is_staff = False

    def __init__(self, terminal):
        self.terminal = terminal
        self.pk = f"terminal-{terminal.id}"  # usado por el limitador de peticiones

    def get_username(self):
        return f"terminal:{self.terminal.name}"


class TerminalAuthentication(authentication.BaseAuthentication):
    def authenticate(self, request):
        terminal_id = request.headers.get("X-Device-Id")
        if not terminal_id:
            return None
        try:
            terminal = Terminal.objects.select_related("cash_box").get(pk=terminal_id, is_active=True)
        except (Terminal.DoesNotExist, ValueError, Exception):
            raise exceptions.AuthenticationFailed("Terminal desconocida o inactiva")
        try:
            verify_terminal_signature(
                terminal,
                request.method,
                request.get_full_path(),
                request.headers.get("X-Timestamp"),
                request.headers.get("X-Nonce"),
                request.body,
                request.headers.get("X-Signature"),
            )
        except SignatureError as exc:
            raise exceptions.AuthenticationFailed(f"Firma rechazada: {exc}")
        Terminal.objects.filter(pk=terminal.pk).update(last_seen=timezone.now(), last_ip=client_ip(request))
        request.terminal = terminal
        return (TerminalPrincipal(terminal), None)

    def authenticate_header(self, request):
        return "HMAC-SHA256"


def _is_human_user(u):
    return bool(u and u.is_authenticated and not isinstance(u, TerminalPrincipal))


def is_auditor(u):
    return _is_human_user(u) and u.groups.filter(name=AUDITOR_GROUP).exists()


class IsTerminal(permissions.BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.user, TerminalPrincipal)


class IsAdmin(permissions.BasePermission):
    """Administradores del panel (is_staff)."""

    def has_permission(self, request, view):
        u = request.user
        return _is_human_user(u) and getattr(u, "is_staff", False)


class IsAuditor(permissions.BasePermission):
    """Auditores (grupo 'auditor'): solo pueden leer."""

    def has_permission(self, request, view):
        return request.method in permissions.SAFE_METHODS and is_auditor(request.user)


class IsAdminOrAuditorReadOnly(permissions.BasePermission):
    """Admin hace todo; el auditor solo consulta."""

    def has_permission(self, request, view):
        return IsAdmin().has_permission(request, view) or IsAuditor().has_permission(request, view)


class IsCashCamera(permissions.BasePermission):
    """Quien deja la webcam abierta junto a la caja: un admin o el grupo 'terminal'."""

    def has_permission(self, request, view):
        u = request.user
        if not _is_human_user(u):
            return False
        if getattr(u, "is_staff", False):
            return True
        return u.groups.filter(name=TERMINAL_GROUP).exists()
