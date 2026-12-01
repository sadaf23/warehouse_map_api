"""Idempotent demo setup.

* Demo accounts: created or updated from EVAL_* environment variables
  (password + role reset every run, account re-activated). Missing variables
  are reported and that account is skipped; nothing is hard-coded.
* Shuttle: created once if missing.
* Sample stock: created only if the database has never had a pallet, so a
  re-run never duplicates or overwrites real data.
* Sample history: the six days before today are filled only where no
  DailyOccupancy row exists yet (recorded data is never overwritten).
"""
import os
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from warehouse.models import DailyOccupancy, Location, Pallet, Shuttle, StockMovement
from warehouse.services import record_daily_occupancy, storage_capacity

DEMO_ACCOUNTS = [
    ("admin", "EVAL_ADMIN_USERNAME", "EVAL_ADMIN_PASSWORD", "demo_admin"),
    ("auditor", "EVAL_AUDITOR_USERNAME", "EVAL_AUDITOR_PASSWORD", "demo_auditor"),
    ("technician", "EVAL_TECHNICIAN_USERNAME", "EVAL_TECHNICIAN_PASSWORD", "demo_technician"),
]

# Deterministic synthetic stock: (location, pallet, barcode, product, qty, days ago loaded)
SAMPLE_PALLETS = [
    ("B1", "PAL-1001", "4006381333931", "Steel Bolts M8", 1200, 6),
    ("C1", "PAL-1002", "5012345678900", "Packing Tape 48mm", 360, 5),
    ("E1", "PAL-1003", "7622210449283", "Bottled Water 500ml", 960, 5),
    ("A2", "PAL-1004", "8901234567892", "Cardboard Boxes L", 250, 4),
    ("C2", "PAL-1005", "4006381333948", "Steel Bolts M10", 900, 3),
    ("D3", "PAL-1006", "0012345678905", "LED Bulbs 9W", 480, 3),
    ("B4", "PAL-1007", "9780201379624", "Safety Gloves", 600, 2),
    ("E4", "PAL-1008", "5901234123457", "Stretch Film", 72, 1),
    ("C5", "PAL-1009", "7612345678904", "Copy Paper A4", 400, 1),
]

# End-of-day occupied counts for 6..1 days ago (sample history, see DESIGN.md).
SAMPLE_HISTORY = [11, 13, 12, 10, 12, 10]


class Command(BaseCommand):
    help = "Create/update demo accounts and sample warehouse data (idempotent)."

    def handle(self, *args, **options):
        with transaction.atomic():
            users = self._seed_accounts()
            self._seed_shuttle()
            self._seed_stock(users.get("technician"))
            self._seed_history()
        self.stdout.write(self.style.SUCCESS("Demo seed complete."))

    def _seed_accounts(self) -> dict:
        User = get_user_model()
        users = {}
        for role, user_var, pass_var, default_username in DEMO_ACCOUNTS:
            username = os.environ.get(user_var) or default_username
            password = os.environ.get(pass_var)
            if not password:
                self.stderr.write(
                    self.style.WARNING(f"{pass_var} not set; skipping account '{username}'.")
                )
                existing = User.objects.filter(username=username).first()
                if existing:
                    users[role] = existing
                continue
            if any(c.isspace() for c in password) or not 12 <= len(password) <= 128:
                self.stderr.write(
                    self.style.WARNING(
                        f"{pass_var} should be 12-128 characters without whitespace."
                    )
                )
            try:
                validate_password(password)
            except ValidationError as exc:
                # Demo passwords are operator-chosen; warn but still apply them.
                self.stderr.write(self.style.WARNING(f"{pass_var}: {' '.join(exc.messages)}"))
            user, created = User.objects.get_or_create(username=username)
            user.role = role
            user.is_active = True
            user.is_staff = role == "admin"
            user.is_superuser = role == "admin"
            user.set_password(password)
            user.save()
            users[role] = user
            self.stdout.write(f"{'Created' if created else 'Updated'} {role} account '{username}'.")
        return users

    def _seed_shuttle(self) -> None:
        shuttle, created = Shuttle.objects.get_or_create(
            identifier="SHUTTLE-01",
            defaults={
                "status": Shuttle.Status.IDLE,
                "battery_percent": 87,
                "current_location": Location.objects.get(code="A1"),
                "last_operation": "Commissioned",
            },
        )
        if created:
            self.stdout.write("Created shuttle SHUTTLE-01.")

    def _seed_stock(self, technician) -> None:
        if Pallet.objects.exists():
            self.stdout.write("Pallet data already present; sample stock not added.")
            return
        now = timezone.now()
        for code, number, barcode, product, qty, days_ago in SAMPLE_PALLETS:
            location = Location.objects.get(code=code)
            loaded_at = now - timedelta(days=days_ago, hours=3)
            pallet = Pallet.objects.create(
                pallet_number=number, barcode=barcode, product_name=product, quantity=qty,
                status=Pallet.Status.STORED, location=location, loaded_at=loaded_at,
                loaded_by=technician,
            )
            StockMovement.objects.create(
                kind=StockMovement.Kind.LOAD, pallet=pallet, location=location,
                performed_by=technician, occurred_at=loaded_at, note="sample data",
            )
        record_daily_occupancy(now)
        self.stdout.write(f"Added {len(SAMPLE_PALLETS)} sample pallets.")

    def _seed_history(self) -> None:
        today = timezone.now().date()
        capacity = storage_capacity()
        added = 0
        for i, occupied in enumerate(SAMPLE_HISTORY):
            day = today - timedelta(days=len(SAMPLE_HISTORY) - i)
            _, created = DailyOccupancy.objects.get_or_create(
                date=day,
                defaults={"occupied": occupied, "capacity": capacity, "is_sample": True},
            )
            added += int(created)
        self.stdout.write(f"Added {added} sample history day(s).")
