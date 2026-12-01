import re

from rest_framework import serializers

from .models import DailyOccupancy, Location, Pallet, Shuttle, StockMovement

PALLET_NUMBER_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,31}$")
BARCODE_RE = re.compile(r"^[A-Za-z0-9-]{4,64}$")
LOCATION_RE = re.compile(r"^[A-E][1-5]$")


class PalletSerializer(serializers.ModelSerializer):
    location = serializers.CharField(source="location.code", default=None, read_only=True)
    loaded_by = serializers.CharField(source="loaded_by.username", default=None, read_only=True)
    unloaded_by = serializers.CharField(source="unloaded_by.username", default=None, read_only=True)

    class Meta:
        model = Pallet
        fields = (
            "id", "pallet_number", "barcode", "product_name", "quantity", "status",
            "location", "loaded_at", "loaded_by", "unloaded_at", "unloaded_by",
        )
        read_only_fields = fields


class LocationSerializer(serializers.ModelSerializer):
    occupied = serializers.SerializerMethodField()
    pallet = serializers.SerializerMethodField()

    class Meta:
        model = Location
        fields = ("code", "column", "row", "kind", "occupied", "pallet")

    def _pallet(self, obj):
        # `stored_pallets` is prefetched by the view to avoid N+1 queries.
        stored = getattr(obj, "stored_pallets", None)
        if stored is None:
            return obj.pallets.filter(status=Pallet.Status.STORED).first()
        return stored[0] if stored else None

    def get_occupied(self, obj) -> bool:
        return self._pallet(obj) is not None

    def get_pallet(self, obj):
        pallet = self._pallet(obj)
        return PalletSerializer(pallet).data if pallet else None


class LoadSerializer(serializers.Serializer):
    pallet_number = serializers.CharField(max_length=32)
    barcode = serializers.CharField(max_length=64)
    product_name = serializers.CharField(max_length=100)
    quantity = serializers.IntegerField(min_value=1, max_value=100_000)
    destination = serializers.CharField(max_length=2)

    def validate_pallet_number(self, value: str) -> str:
        value = value.strip().upper()
        if not PALLET_NUMBER_RE.match(value):
            raise serializers.ValidationError(
                "Use 3-32 letters, digits or dashes, starting with a letter or digit."
            )
        return value

    def validate_barcode(self, value: str) -> str:
        value = value.strip()
        if not BARCODE_RE.match(value):
            raise serializers.ValidationError("Use 4-64 letters, digits or dashes.")
        return value

    def validate_product_name(self, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("Product name is required.")
        return value

    def validate_destination(self, value: str) -> str:
        value = value.strip().upper()
        if not LOCATION_RE.match(value):
            raise serializers.ValidationError("Destination must be a location A1-E5.")
        if value == "A1":
            raise serializers.ValidationError(
                "A1 is the transfer point; choose a storage location."
            )
        return value


class UnloadSerializer(serializers.Serializer):
    location = serializers.CharField(max_length=2)
    pallet_id = serializers.IntegerField(required=False, min_value=1)

    def validate_location(self, value: str) -> str:
        value = value.strip().upper()
        if not LOCATION_RE.match(value):
            raise serializers.ValidationError("Location must be A1-E5.")
        return value


class StockMovementSerializer(serializers.ModelSerializer):
    pallet_number = serializers.CharField(source="pallet.pallet_number", read_only=True)
    product_name = serializers.CharField(source="pallet.product_name", read_only=True)
    location = serializers.CharField(source="location.code", read_only=True)
    performed_by = serializers.CharField(source="performed_by.username", default=None, read_only=True)

    class Meta:
        model = StockMovement
        fields = (
            "id", "kind", "pallet_number", "product_name", "location", "performed_by",
            "occurred_at", "note",
        )


class ShuttleSerializer(serializers.ModelSerializer):
    current_location = serializers.CharField(source="current_location.code", default=None)

    class Meta:
        model = Shuttle
        fields = (
            "identifier", "status", "battery_percent", "current_location",
            "last_operation", "last_operation_at", "updated_at",
        )


class DailyOccupancySerializer(serializers.ModelSerializer):
    free = serializers.IntegerField(read_only=True)

    class Meta:
        model = DailyOccupancy
        fields = ("date", "occupied", "free", "capacity", "is_sample")
