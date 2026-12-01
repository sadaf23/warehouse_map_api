from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

COLUMNS = "ABCDE"
ROWS = range(1, 6)
TRANSFER_CODE = "A1"


class Location(models.Model):
    """One cell of the fixed 5x5 floor. Rows are created by a data migration."""

    class Kind(models.TextChoices):
        TRANSFER = "transfer", "Transfer point"
        STORAGE = "storage", "Storage"

    code = models.CharField(max_length=2, unique=True)
    column = models.CharField(max_length=1)
    row = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=10, choices=Kind.choices)

    class Meta:
        ordering = ["row", "column"]
        constraints = [
            models.UniqueConstraint(fields=["column", "row"], name="unique_grid_cell"),
        ]

    def __str__(self) -> str:
        return self.code

    @property
    def is_storage(self) -> bool:
        return self.kind == self.Kind.STORAGE


class Pallet(models.Model):
    """A pallet that is or was in stock. Unloaded pallets are kept (status
    UNLOADED, location NULL) so history and audit trails stay intact."""

    class Status(models.TextChoices):
        STORED = "stored", "Stored"
        UNLOADED = "unloaded", "Unloaded"

    pallet_number = models.CharField(max_length=32)
    barcode = models.CharField(max_length=64)
    product_name = models.CharField(max_length=100)
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(100_000)]
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.STORED)
    location = models.ForeignKey(
        Location, null=True, blank=True, on_delete=models.PROTECT, related_name="pallets"
    )
    loaded_at = models.DateTimeField()
    loaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    unloaded_at = models.DateTimeField(null=True, blank=True)
    unloaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        ordering = ["-loaded_at"]
        constraints = [
            # The database itself guarantees one pallet per location and no
            # duplicate pallet numbers/barcodes among pallets currently in stock,
            # even if two requests race past the application-level checks.
            models.UniqueConstraint(
                fields=["location"], condition=Q(status="stored"), name="one_pallet_per_location"
            ),
            models.UniqueConstraint(
                fields=["pallet_number"], condition=Q(status="stored"),
                name="unique_stored_pallet_number",
            ),
            models.UniqueConstraint(
                fields=["barcode"], condition=Q(status="stored"), name="unique_stored_barcode"
            ),
            models.CheckConstraint(
                condition=(Q(status="stored", location__isnull=False))
                | (Q(status="unloaded", location__isnull=True)),
                name="stored_pallet_has_location",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=1) & Q(quantity__lte=100_000),
                name="pallet_quantity_range",
            ),
        ]
        indexes = [models.Index(fields=["status"])]

    def __str__(self) -> str:
        return f"{self.pallet_number} @ {self.location_id or '-'}"


class StockMovement(models.Model):
    """Append-only audit log of every load and unload."""

    class Kind(models.TextChoices):
        LOAD = "load", "Load"
        UNLOAD = "unload", "Unload"

    kind = models.CharField(max_length=10, choices=Kind.choices)
    pallet = models.ForeignKey(Pallet, on_delete=models.PROTECT, related_name="movements")
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="movements")
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    occurred_at = models.DateTimeField(db_index=True)
    note = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ["-occurred_at", "-id"]


class DailyOccupancy(models.Model):
    """End-of-day (UTC) occupancy. Updated after every stock movement, so the
    row for a given day holds the state after that day's last movement."""

    date = models.DateField(unique=True)
    occupied = models.PositiveSmallIntegerField()
    capacity = models.PositiveSmallIntegerField(default=24)
    is_sample = models.BooleanField(
        default=False, help_text="True for seeded sample history rather than recorded data."
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["date"]
        verbose_name_plural = "daily occupancy"

    @property
    def free(self) -> int:
        return self.capacity - self.occupied


class Shuttle(models.Model):
    class Status(models.TextChoices):
        IDLE = "idle", "Idle"
        BUSY = "busy", "Busy"
        CHARGING = "charging", "Charging"
        OFFLINE = "offline", "Offline"
        MAINTENANCE = "maintenance", "Maintenance"

    identifier = models.CharField(max_length=32, unique=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.IDLE)
    battery_percent = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    current_location = models.ForeignKey(
        Location, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    last_operation = models.CharField(max_length=100, blank=True)
    last_operation_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(battery_percent__gte=0) & Q(battery_percent__lte=100),
                name="battery_percent_range",
            )
        ]

    def __str__(self) -> str:
        return self.identifier
