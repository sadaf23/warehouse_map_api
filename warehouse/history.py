"""Occupancy history for the auditor dashboard.

Definition of a daily value (UTC):
  * past days  -> occupancy at the end of that day, i.e. after its last stock
                  movement (DailyOccupancy row). If no movement happened that day,
                  occupancy did not change, so the previous day's value carries forward.
  * today      -> the live count right now (end of day is not reached yet).
"""
from datetime import timedelta

from django.utils import timezone

from .models import DailyOccupancy, Pallet
from .services import storage_capacity


def occupancy_history(days: int = 7) -> list[dict]:
    today = timezone.now().date()
    start = today - timedelta(days=days - 1)
    capacity = storage_capacity()
    rows = {r.date: r for r in DailyOccupancy.objects.filter(date__gte=start, date__lte=today)}
    previous = DailyOccupancy.objects.filter(date__lt=start).order_by("-date").first()
    last_known = previous.occupied if previous else None

    result = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        if day == today:
            occupied = Pallet.objects.filter(status=Pallet.Status.STORED).count()
            source = "live"
        elif day in rows:
            occupied = rows[day].occupied
            source = "sample" if rows[day].is_sample else "recorded"
        elif last_known is not None:
            occupied = last_known
            source = "carried_forward"
        else:
            result.append(
                {"date": day.isoformat(), "occupied": None, "free": None,
                 "capacity": capacity, "source": "no_data"}
            )
            continue
        last_known = occupied
        result.append(
            {"date": day.isoformat(), "occupied": occupied, "free": capacity - occupied,
             "capacity": capacity, "source": source}
        )
    return result
