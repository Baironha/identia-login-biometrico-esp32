"""Descarga los modelos faciales de OpenCV Zoo y verifica su SHA-256 fijado.

    python manage.py download_models
"""
import tempfile
import urllib.request
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.biometrics import MODELS, file_sha256


class Command(BaseCommand):
    help = "Descarga YuNet y SFace a BIOMETRIC_MODEL_DIR y verifica su SHA-256"

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Volver a descargar aunque ya existan")

    def handle(self, *args, force=False, **opts):
        folder = Path(settings.BIOMETRIC_MODEL_DIR)
        folder.mkdir(parents=True, exist_ok=True)
        for filename, url, digest in MODELS.values():
            dest = folder / filename
            if dest.exists() and not force and file_sha256(dest) == digest:
                self.stdout.write(f"{filename}: ya existe y está verificado")
                continue
            self.stdout.write(f"Descargando {filename}…")
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
                tmp_path = Path(tmp.name)
                with urllib.request.urlopen(url, timeout=120) as r:
                    for chunk in iter(lambda: r.read(1 << 20), b""):
                        tmp.write(chunk)
            actual = file_sha256(tmp_path)
            if actual != digest:
                tmp_path.unlink(missing_ok=True)
                raise CommandError(f"{filename}: SHA-256 inesperado ({actual}). Descarga descartada.")
            tmp_path.replace(dest)
            self.stdout.write(self.style.SUCCESS(f"{filename}: verificado"))
