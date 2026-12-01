"""Stock operations. Each operation runs in one transaction so the pallet,
the audit log, the daily occupancy figure and the shuttle record always agree.

Concurrency: the application checks below give friendly errors; the partial
unique constraints on Pallet are the final guard if two requests race (on
Postgres `select_for_update` additionally serialises them per location).
"""
from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone

from .exceptions import StockConflict
from .models import TRANSFER_CODE, DailyOccupancy, Location, Pallet, Shuttle, StockMovement


@dataclass
class LoadRequest:
    pallet_number: str
    barcode: str
    product_name: str
    quantity: int
    destination: str


def storage_capacity() -> int:
    return Location.objects.filter(kind=Location.Kind.STORAGE).count()


def record_daily_occupancy(now=None) -> DailyOccupancy:
    """Upsert today's (UTC) row with the current occupancy."""
    now = now or timezone.now()
    occupied = Pallet.objects.filter(status=Pallet.Status.STORED).count()
    row, _ = DailyOccupancy.objects.update_or_create(
        date=now.date(),
        defaults={"occupied": occupied, "capacity": storage_capacity(), "is_sample": False},
    )
    return row


def _touch_shuttle(operation: str, now) -> None:
    shuttle = Shuttle.objects.select_for_update().order_by("id").first()
    if shuttle is None:
        return
    # Operations complete instantly, so the shuttle ends back at the transfer point.
    shuttle.last_operation = operation[:100]
    shuttle.last_operation_at = now
    shuttle.current_location = Location.objects.filter(code=TRANSFER_CODE).first()
    shuttle.save(update_fields=["last_operation", "last_operation_at", "current_location", "updated_at"])


def _ensure_shuttle_available() -> None:
    shuttle = Shuttle.objects.order_by("id").first()
    if shuttle and shuttle.status in (Shuttle.Status.OFFLINE, Shuttle.Status.MAINTENANCE):
        raise StockConflict(
            f"Shuttle {shuttle.identifier} is {shuttle.get_status_display().lower()}; "
            "stock operations are paused.",
            code="shuttle_unavailable",
        )


def load_pallet(user, req: LoadRequest) -> Pallet:
    now = timezone.now()
    try:
        with transaction.atomic():
            _ensure_shuttle_available()
            location = (
                Location.objects.select_for_update().filter(code=req.destination).first()
            )
            if location is None:
                raise StockConflict("Unknown destination location.", field="destination")
            if not location.is_storage:
                raise StockConflict(
                    "A1 is the transfer point and cannot store pallets.", field="destination"
                )
            stored = Pallet.objects.filter(status=Pallet.Status.STORED)
            occupant = stored.filter(location=location).first()
            if occupant:
                raise StockConflict(
                    f"{location.code} is already occupied by pallet {occupant.pallet_number}.",
                    field="destination",
                    code="location_occupied",
                )
            if (dup := stored.filter(pallet_number=req.pallet_number).first()):
                raise StockConflict(
                    f"Pallet {req.pallet_number} is already in stock at {dup.location.code}.",
                    field="pallet_number",
                    code="duplicate_pallet",
                )
            if (dup := stored.filter(barcode=req.barcode).first()):
                raise StockConflict(
                    f"Barcode {req.barcode} is already in stock at {dup.location.code}.",
                    field="barcode",
                    code="duplicate_barcode",
                )
            pallet = Pallet.objects.create(
                pallet_number=req.pallet_number,
                barcode=req.barcode,
                product_name=req.product_name,
                quantity=req.quantity,
                status=Pallet.Status.STORED,
                location=location,
                loaded_at=now,
                loaded_by=user,
            )
            StockMovement.objects.create(
                kind=StockMovement.Kind.LOAD, pallet=pallet, location=location,
                performed_by=user, occurred_at=now,
            )
            _touch_shuttle(f"Loaded {pallet.pallet_number} A1 → {location.code}", now)
            record_daily_occupancy(now)
            return pallet
    except IntegrityError:
        # Lost a race with a concurrent request that passed the same checks.
        raise StockConflict(
            "The warehouse changed while saving (location or pallet already taken). "
            "Refresh and try again.",
            code="concurrent_update",
        )


def unload_pallet(user, location_code: str, expected_pallet_id: int | None = None) -> Pallet:
    now = timezone.now()
    with transaction.atomic():
        _ensure_shuttle_available()
        location = Location.objects.select_for_update().filter(code=location_code).first()
        if location is None:
            raise StockConflict("Unknown location.", field="location")
        if not location.is_storage:
            raise StockConflict(
                "A1 is the transfer point; select a storage location to unload.",
                field="location",
            )
        pallet = (
            Pallet.objects.select_for_update()
            .filter(status=Pallet.Status.STORED, location=location)
            .first()
        )
        if pallet is None:
            raise StockConflict(
                f"{location.code} is already empty.", field="location", code="location_empty"
            )
        if expected_pallet_id is not None and pallet.pk != expected_pallet_id:
            # The user was looking at a different pallet (stale screen). Refuse
            # rather than unload something they did not see.
            raise StockConflict(
                f"{location.code} now holds a different pallet ({pallet.pallet_number}). "
                "Review it before unloading.",
                code="stale_pallet",
            )
        pallet.status = Pallet.Status.UNLOADED
        pallet.location = None
        pallet.unloaded_at = now
        pallet.unloaded_by = user
        pallet.save(update_fields=["status", "location", "unloaded_at", "unloaded_by"])
        StockMovement.objects.create(
            kind=StockMovement.Kind.UNLOAD, pallet=pallet, location=location,
            performed_by=user, occurred_at=now,
        )
        _touch_shuttle(f"Unloaded {pallet.pallet_number} {location.code} → A1", now)
        record_daily_occupancy(now)
        return pallet
