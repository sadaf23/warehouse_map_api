from django.urls import path

from . import views

urlpatterns = [
    path("locations/", views.LocationListView.as_view(), name="location-list"),
    path("locations/<str:code>/", views.LocationDetailView.as_view(), name="location-detail"),
    path("pallets/", views.PalletListView.as_view(), name="pallet-list"),
    path("operations/load/", views.LoadView.as_view(), name="load"),
    path("operations/unload/", views.UnloadView.as_view(), name="unload"),
    path("shuttle/", views.ShuttleView.as_view(), name="shuttle"),
    path("movements/", views.MovementListView.as_view(), name="movement-list"),
    path("dashboard/", views.DashboardView.as_view(), name="dashboard"),
]
