"""Kopia zapasowa bazy: python manage.py backup_db  →  backups/baza-RRRR-MM-DD_GGMM.sqlite3 (+ .json)"""

import shutil
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection
from django.utils import timezone


class Command(BaseCommand):
    help = "Robi kopię zapasową bazy do folderu backups/ i usuwa kopie starsze niż --zostaw najnowszych."

    def add_arguments(self, parser):
        parser.add_argument("--zostaw", type=int, default=30, help="Ile najnowszych kopii zachować (domyślnie 30).")

    def handle(self, *args, **options):
        folder = Path(settings.BASE_DIR) / "backups"
        folder.mkdir(exist_ok=True)
        stamp = timezone.localtime().strftime("%Y-%m-%d_%H%M%S")

        # 1) plik bazy SQLite – spójna kopia przez backup API (działa też przy włączonym serwerze)
        if connection.vendor == "sqlite":
            import sqlite3

            target = folder / f"baza-{stamp}.sqlite3"
            connection.ensure_connection()
            dest = sqlite3.connect(target)
            with dest:
                connection.connection.backup(dest)
            dest.close()
            self.stdout.write(f"Plik bazy: {target}")

        # 2) zrzut danych do JSON – da się go wczytać do każdej bazy (loaddata)
        json_path = folder / f"dane-{stamp}.json"
        with open(json_path, "w", encoding="utf-8") as fh:
            call_command(
                "dumpdata", "--natural-foreign", "--natural-primary", "--indent", "1",
                "--exclude", "contenttypes", "--exclude", "auth.permission", "--exclude", "sessions",
                stdout=fh,
            )
        self.stdout.write(f"Dane JSON: {json_path}")

        for pattern in ("baza-*.sqlite3", "dane-*.json"):
            for old in sorted(folder.glob(pattern))[: -options["zostaw"]]:
                old.unlink()
        self.stdout.write(self.style.SUCCESS("Kopia zapasowa gotowa."))
