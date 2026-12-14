"""Middlewares de seguridad."""
import hmac

from django.conf import settings
from django.http import JsonResponse


class OriginVerifyMiddleware:
    """Solo acepta tráfico que pasó por CloudFront (y su WAF)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        secret = settings.ORIGIN_VERIFY_SECRET
        if secret and request.path != "/health/":
            given = request.headers.get("X-Origin-Verify", "")
            if not hmac.compare_digest(given, secret):
                return JsonResponse({"detail": "Acceso directo no permitido"}, status=403)
        return self.get_response(request)

class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("Cache-Control", "no-store")  # no cachear datos personales
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.path.startswith("/api/"):
            response.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        return response
