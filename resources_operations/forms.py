from django import forms
from django.contrib.auth.forms import AuthenticationForm

from core.forms import FannFlowFormMixin, FannFlowModelForm
from .models import Resource, ResourceAllocation, Venue


class OperationsLoginForm(FannFlowFormMixin, AuthenticationForm):
    pass


class VenueForm(FannFlowModelForm):
    class Meta:
        model = Venue
        fields = (
            "name",
            "type",
            "venue_type",
            "address",
            "city",
            "latitude",
            "longitude",
            "capacity",
            "surface",
            "parking_capacity",
            "accessibility",
            "accessibility_details",
        )
        widgets = {
            "latitude": forms.NumberInput(attrs={"step": "0.000001"}),
            "longitude": forms.NumberInput(attrs={"step": "0.000001"}),
            "surface": forms.NumberInput(attrs={"min": "0.01", "step": "0.01"}),
            "accessibility_details": forms.Textarea(attrs={"rows": 3}),
        }
        help_texts = {
            "latitude": "Saisissez les deux coordonnées GPS ou laissez-les vides.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["venue_type"].required = False

    def clean(self):
        cleaned_data = super().clean()
        venue_type = cleaned_data.get("venue_type")
        venue_type = venue_type or Venue.VenueType.OTHER
        cleaned_data["venue_type"] = venue_type
        if not cleaned_data.get("type"):
            cleaned_data["type"] = dict(Venue.VenueType.choices).get(
                venue_type,
                venue_type,
            )
        return cleaned_data


class ResourceForm(FannFlowModelForm):
    class Meta:
        model = Resource
        fields = ("name", "type", "quantity", "unit_cost", "location")


class LocalDateTimeInput(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self):
        super().__init__(attrs={"step": 1}, format="%Y-%m-%dT%H:%M:%S")


class ResourceChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, resource):
        return f"{resource.name} · {resource.location} (#{resource.pk})"


class ResourceAllocationForm(FannFlowModelForm):
    resource = ResourceChoiceField(label="Ressource", queryset=Resource.objects.all())

    class Meta:
        model = ResourceAllocation
        fields = ("resource", "event_id", "quantity", "start_time", "end_time")
        widgets = {
            "start_time": LocalDateTimeInput(),
            "end_time": LocalDateTimeInput(),
        }
        help_texts = {
            "event_id": "Saisissez l’identifiant numérique de l’événement.",
            "start_time": "Heure locale de Tunis.",
        }
