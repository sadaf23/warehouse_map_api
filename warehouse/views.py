from datetime import timedelta

from django.db import connection
from django.db.models import Count, Min, Prefetch, Q, Sum
from django.http import JsonResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAuditorOrAdmin, IsTechnicianOrAdmin

from .history import occupancy_history
from .models import Location, Pallet, Shuttle, StockMovement
from .serializers import (
    LoadSerializer,
    LocationSerializer,
    PalletSerializer,
    ShuttleSerializer,
    StockMovementSerializer,
    UnloadSerializer,
)
from .services import LoadRequest, load_pallet, storage_capacity, unload_pallet


def health(request):
    """Unauthenticated readiness probe: confirms the DB answers and is migrated."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        locations = Location.objects.count()
    except Exception:  # pragma: no cover - only when DB is unavailable
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok", "locations": locations})


def _locations_queryset():
    return Location.objects.prefetch_related(
        Prefetch(
            "pallets",
            queryset=Pallet.objects.filter(status=Pallet.Status.STORED).select_related(
                "loaded_by", "location"
            ),
            to_attr="stored_pallets",
        )
    )


def _summary() -> dict:
    capacity = storage_capacity()
    occupied = Pallet.objects.filter(status=Pallet.Status.STORED).count()
    return {
        "capacity": capacity,
        "occupied": occupied,
        "free": capacity - occupied,
        "occupancy_percent": round(occupied * 100 / capacity, 1) if capacity else 0,
    }


class LocationListView(APIView):
    """Full floor map. Available to every authenticated role."""

    def get(self, request):
        locations = LocationSerializer(_locations_queryset(), many=True).data
        return Response(
            {"summary": _summary(), "locations": locations, "server_time": timezone.now()}
        )


class LocationDetailView(APIView):
    def get(self, request, code: str):
        location = _locations_queryset().filter(code=code.upper()).first()
        if location is None:
            raise NotFound("Unknown location.")
        return Response(LocationSerializer(location).data)


class PalletListView(APIView):
    """Pallets; ?status=stored (default) | unloaded | all, optional ?q= search."""

    def get(self, request):
        status_filter = request.query_params.get("status", "stored")
        qs = Pallet.objects.select_related("location", "loaded_by", "unloaded_by")
        if status_filter in (Pallet.Status.STORED, Pallet.Status.UNLOADED):
            qs = qs.filter(status=status_filter)
        elif status_filter != "all":
            return Response({"status": ["Use stored, unloaded or all."]}, status=400)
        if q := request.query_params.get("q", "").strip():
            qs = qs.filter(
                Q(pallet_number__icontains=q) | Q(barcode__icontains=q)
                | Q(product_name__icontains=q)
            )
        return Response(PalletSerializer(qs[:500], many=True).data)


class LoadView(APIView):
    permission_classes = [IsTechnicianOrAdmin]

    def post(self, request):
        serializer = LoadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        pallet = load_pallet(request.user, LoadRequest(**serializer.validated_data))
        return Response(PalletSerializer(pallet).data, status=status.HTTP_201_CREATED)


class UnloadView(APIView):
    permission_classes = [IsTechnicianOrAdmin]

    def post(self, request):
        serializer = UnloadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        pallet = unload_pallet(
            request.user,
            serializer.validated_data["location"],
            serializer.validated_data.get("pallet_id"),
        )
        return Response(PalletSerializer(pallet).data)


class ShuttleView(APIView):
    def get(self, request):
        shuttle = Shuttle.objects.select_related("current_location").order_by("id").first()
        if shuttle is None:
            raise NotFound("No shuttle configured. Run the seed command.")
        return Response(ShuttleSerializer(shuttle).data)


class MovementListView(APIView):
    permission_classes = [IsAuditorOrAdmin]

    def get(self, request):
        try:
            limit = max(1, min(int(request.query_params.get("limit", 50)), 200))
        except ValueError:
            limit = 50
        qs = StockMovement.objects.select_related("pallet", "location", "performed_by")
        return Response(StockMovementSerializer(qs[:limit], many=True).data)


class DashboardView(APIView):
    permission_classes = [IsAuditorOrAdmin]

    def get(self, request):
        now = timezone.now()
        stored = Pallet.objects.filter(status=Pallet.Status.STORED)
        products = list(
            stored.values("product_name")
            .annotate(pallets=Count("id"), total_quantity=Sum("quantity"))
            .order_by("-pallets", "product_name")
        )
        start_of_today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        today_moves = StockMovement.objects.filter(occurred_at__gte=start_of_today)
        week_moves = StockMovement.objects.filter(occurred_at__gte=now - timedelta(days=7))
        oldest = stored.aggregate(oldest=Min("loaded_at"))["oldest"]

        rows = {r: 0 for r in range(1, 6)}
        for loc in stored.values("location__row"):
            rows[loc["location__row"]] += 1

        return Response(
            {
                "generated_at": now,
                "summary": _summary(),
                "history": occupancy_history(7),
                "activity": {
                    "loads_today": today_moves.filter(kind="load").count(),
                    "unloads_today": today_moves.filter(kind="unload").count(),
                    "loads_7d": week_moves.filter(kind="load").count(),
                    "unloads_7d": week_moves.filter(kind="unload").count(),
                },
                "total_units": stored.aggregate(total=Sum("quantity"))["total"] or 0,
                "oldest_loaded_at": oldest,
                "products": products,
                "occupied_by_row": [{"row": r, "occupied": n} for r, n in rows.items()],
                "pallets": PalletSerializer(
                    stored.select_related("location", "loaded_by").order_by(
                        "location__row", "location__column"
                    ),
                    many=True,
                ).data,
                "recent_movements": StockMovementSerializer(
                    StockMovement.objects.select_related("pallet", "location", "performed_by")[:15],
                    many=True,
                ).data,
            }
        )
