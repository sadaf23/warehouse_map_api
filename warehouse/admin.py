from django.contrib import admin

from .models import DailyOccupancy, Location, Pallet, Shuttle, StockMovement

admin.site.register(Location)
admin.site.register(Pallet)
admin.site.register(StockMovement)
admin.site.register(DailyOccupancy)
admin.site.register(Shuttle)
