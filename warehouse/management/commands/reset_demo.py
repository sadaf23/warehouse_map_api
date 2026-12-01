"""DESTRUCTIVE: wipe warehouse stock, movements and history, then re-seed.

Kept separate from seed_demo on purpose. It only runs against a SQLite
database and only when --confirm repeats that database's file path, so it
cannot be pointed at a hosted database by accident. User accounts are kept.
"""
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from warehouse.models import DailyOccupancy, Pallet, Shuttle, StockMovement


class Command(BaseCommand):
    help = "Delete all stock/history in the selected SQLite evaluation DB and re-seed."

    def add_arguments(self, parser):
        parser.add_argument(
            "--confirm", required=True,
            help="Must equal the active SQLite database path (see SQLITE_PATH).",
        )

    def handle(self, *args, **options):
        if connection.vendor != "sqlite":
            raise CommandError("reset_demo only runs against a local SQLite database.")
        db_path = str(connection.settings_dict["NAME"])
        if options["confirm"] != db_path:
            raise CommandError(f"--confirm must equal the active database path: {db_path}")
        with transaction.atomic():
            StockMovement.objects.all().delete()
            Pallet.objects.all().delete()
            DailyOccupancy.objects.all().delete()
            Shuttle.objects.all().delete()
        self.stdout.write(self.style.WARNING(f"Cleared warehouse data in {db_path}."))
        call_command("seed_demo")
