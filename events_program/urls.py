from django.urls import path
from core.routing import crud_patterns
from . import views

app_name = "events_program"
urlpatterns = [
    path("geocodage/", views.geocode_location, name="geocode"),
    path("calendrier/evenements/", views.calendar_events, name="calendar_events"),
    path("ai/event-architect/", views.event_architect, name="event_architect"),
    path(
        "ai/attendance-predictor/",
        views.attendance_predictor,
        name="attendance_predictor",
    ),
    path(
        "<slug:entity>/export/<str:export_format>/",
        views.entity_export,
        name="entity_export",
    ),
    *crud_patterns(views),
]
