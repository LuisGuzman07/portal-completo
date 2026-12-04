from django.urls import path

from .views import (
    EventoAdminDetailView,
    EventoAdminListCreateView,
    EventoPublicoListView,
    ResolveMapUrlView,
)

urlpatterns = [
    path('events/public/', EventoPublicoListView.as_view(), name='public-events'),
    path('events/resolve-map-url/', ResolveMapUrlView.as_view(), name='event-resolve-map-url'),
    path('events/', EventoAdminListCreateView.as_view(), name='event-list-create'),
    path('events/<int:pk>/', EventoAdminDetailView.as_view(), name='event-detail'),
]
