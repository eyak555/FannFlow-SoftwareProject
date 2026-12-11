from django.urls import path
from core.routing import crud_patterns
from . import views

app_name = "sponsors_finance"
urlpatterns = [
    path(
        "<slug:entity>/export/<str:export_format>/",
        views.entity_export,
        name="entity_export",
    ),
    *crud_patterns(views),
]
