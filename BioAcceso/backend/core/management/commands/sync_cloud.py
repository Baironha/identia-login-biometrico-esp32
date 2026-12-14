"""Sube a S3 las plantillas cifradas pendientes y borra las revocadas.

    python manage.py sync_cloud
"""
from django.conf import settings
from django.core.management.base import BaseCommand

from core.cloud_sync import run_pending


class Command(BaseCommand):
    help = "Procesa el outbox CloudSyncTask (respaldo cifrado de plantillas en S3)"

    def handle(self, *args, **opts):
        if not settings.BIOMETRIC_BUCKET:
            self.stdout.write("BIOMETRIC_BUCKET no está configurado: las tareas quedan pendientes.")
            return
        done, failed = run_pending()
        self.stdout.write(f"Sincronizadas: {done}. Fallidas definitivamente: {failed}.")
