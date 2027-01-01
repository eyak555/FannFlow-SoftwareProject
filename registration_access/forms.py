from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.formats import date_format

from core.forms import FannFlowFormMixin, FannFlowModelForm
from events_program.models import Event
from .models import (
    AccessPoint,
    Attendance,
    Registration,
    Ticket,
    event_site_location,
)
from .services import event_registration_count


def validate_event_registration(event, user=None, allow_waitlist=False):
    from events_program.models import Event

    if event.status != Event.Status.PUBLISHED:
        raise ValidationError("Les inscriptions ne sont ouvertes que pour un événement publié.")
    if event.registration_deadline <= timezone.now():
        raise ValidationError("La période d’inscription à cet événement est terminée.")
    age_error = event.age_access_error(user)
    if age_error:
        raise ValidationError(age_error)
    if not allow_waitlist and event_registration_count(event.pk) >= event.capacity:
        raise ValidationError("La capacité maximale de cet événement est atteinte.")

class RegistrationForm(FannFlowModelForm):
    class Meta:
        model = Registration
        exclude = ("registration_date", "waitlist_offer_expires_at")
        error_messages = {
            "user": {
                "required": "Veuillez sélectionner un participant.",
            },
            "event_id": {
                "required": "Veuillez saisir le numéro de l’événement.",
            },
            "ticket_type": {
                "required": "Veuillez choisir un type de billet.",
            },
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["event_id"].widget = forms.Select(
            attrs={"class": "ff-input"},
            choices=event_id_choices(self.instance.event_id),
        )
        internal_statuses = {
            Registration.STATUS_WAITLISTED,
            Registration.STATUS_OFFERED,
        }
        self.fields["status"].choices = [
            choice
            for choice in self.fields["status"].choices
            if choice[0] not in internal_statuses
            or choice[0] == self.instance.status
        ]

    def clean(self):
        cleaned_data = super().clean()
        event_id = cleaned_data.get("event_id")
        user = cleaned_data.get("user")
        if event_id and user and (
            not self.instance.pk
            or event_id != self.instance.event_id
            or user.pk != self.instance.user_id
        ):
            from events_program.models import Event

            event = Event.objects.filter(pk=event_id).first()
            if event:
                age_error = event.age_access_error(user)
                if age_error:
                    self.add_error("user", age_error)
        status = cleaned_data.get("status")
        payment_status = cleaned_data.get("payment_status")

        if payment_status == Registration.PAYMENT_PAID:
            if status == Registration.STATUS_CANCELLED:
                self.add_error(
                    "payment_status",
                    "Une inscription annulée ne peut pas être marquée comme payée.",
                )
            else:
                cleaned_data["status"] = Registration.STATUS_CONFIRMED
        elif payment_status == Registration.PAYMENT_NOT_REQUIRED:
            has_paid_ticket = (
                not self.instance.pk
                or self.instance.tickets.filter(price__gt=0).exists()
            )
            if status == Registration.STATUS_CANCELLED or has_paid_ticket:
                self.add_error(
                    "payment_status",
                    "« Sans paiement » est réservé aux billets gratuits non annulés.",
                )
            else:
                cleaned_data["status"] = Registration.STATUS_CONFIRMED
        elif payment_status == Registration.PAYMENT_REFUNDED:
            cleaned_data["status"] = Registration.STATUS_CANCELLED
        elif (
            status == Registration.STATUS_CONFIRMED
            and (
                not self.instance.pk
                or self.instance.tickets.filter(price__gt=0).exists()
            )
        ):
            self.add_error(
                "payment_status",
                "Le paiement doit être validé avant de confirmer cette inscription.",
            )

        if self.instance.pk and self.instance.tickets.filter(
            status=Ticket.STATUS_USED
        ).exists():
            if any(
                cleaned_data.get(field_name) != getattr(self.instance, field_name)
                for field_name in (
                    "user",
                    "event_id",
                    "ticket_type",
                    "status",
                    "payment_status",
                )
            ):
                raise forms.ValidationError(
                    "Une inscription avec un billet déjà utilisé ne peut plus être modifiée."
                )
        return cleaned_data


def event_id_choices(current=None):
    """Le nom des événements plutôt que leur numéro à recopier."""
    choices = [
        (event.pk, access_point_event_label(event))
        for event in Event.objects.order_by("start_date", "title")
    ]
    if current and current not in dict(choices):
        choices.append((current, f"Événement {current}"))
    return [("", "Choisissez un événement"), *choices]


class ParticipantRegistrationForm(FannFlowModelForm):
    join_waitlist = forms.BooleanField(
        required=False,
        label="Me placer sur la liste d’attente si l’événement est complet",
    )

    class Meta:
        model = Registration
        fields = ("event_id", "ticket_type")
        labels = {
            "event_id": "Numéro de l’événement",
            "ticket_type": "Catégorie de billet souhaitée",
        }
        error_messages = {
            "event_id": {
                "required": "Veuillez saisir le numéro de l’événement.",
            },
            "ticket_type": {
                "required": "Veuillez choisir une catégorie de billet.",
            },
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        from events_program.models import Event

        self.fields["event_id"] = forms.ModelChoiceField(
            queryset=Event.objects.filter(status=Event.Status.PUBLISHED).order_by(
                "start_date",
                "title",
            ),
            label="Événement",
            empty_label="Choisissez un événement",
            error_messages={
                "required": "Veuillez choisir un événement.",
                "invalid_choice": "Choisissez un événement valide.",
            },
        )
        self.fields["event_id"].label_from_instance = event_registration_label
        # Sert à l'aperçu du billet pendant le choix.
        self.fields["event_id"].widget = DataAttributeSelect(
            {
                str(event.pk): {
                    "data-title": event.title,
                    "data-date": date_format(
                        timezone.localtime(event.start_date), "j F Y, H:i"
                    ),
                    "data-place": event_site_location(event),
                    "data-access": event.age_requirement_display,
                    "data-standard": price_label(event.ticket_price),
                    "data-vip": price_label(event.vip_ticket_price),
                }
                for event in self.fields["event_id"].queryset.select_related("venue")
            },
            attrs={"class": "ff-input"},
        )
        self.fields["event_id"].widget.choices = self.fields["event_id"].choices

    def clean_event_id(self):
        event = self.cleaned_data["event_id"]
        allow_waitlist = self.fields["join_waitlist"].widget.value_from_datadict(
            self.data,
            self.files,
            "join_waitlist",
        )
        validate_event_registration(
            event,
            self.user,
            allow_waitlist=allow_waitlist,
        )
        return event.pk


def price_label(price):
    return f"{price} DT" if price else "Gratuit"


def event_registration_label(event):
    start_date = timezone.localtime(event.start_date).strftime("%d/%m/%Y")
    standard_price = price_label(event.ticket_price)
    vip_price = price_label(event.vip_ticket_price)
    return (
        f"{event.title} — {start_date} · "
        f"Standard : {standard_price} · VIP : {vip_price}"
    )


class StripeCheckoutForm(forms.Form):
    pass


class FreeTicketConfirmationForm(FannFlowFormMixin, forms.Form):
    confirmation = forms.BooleanField(
        label="Je confirme cette inscription gratuite.",
    )


class TicketForm(FannFlowModelForm):
    price = forms.DecimalField(
        label="Prix (DT)",
        min_value=Decimal("0.00"),
        max_digits=10,
        decimal_places=2,
        error_messages={
            "required": "Veuillez saisir le prix du billet.",
            "invalid": "Saisissez un montant valide, par exemple 25,00.",
            "min_value": "Le prix du billet ne peut pas être négatif.",
            "max_digits": "Le prix ne peut pas dépasser 10 chiffres.",
            "max_decimal_places": "Le prix ne peut pas comporter plus de 2 chiffres après la virgule.",
            "max_whole_digits": "Le prix ne peut pas dépasser 8 chiffres avant la virgule.",
        },
        widget=forms.NumberInput(attrs={"min": "0", "step": "0.01"}),
    )

    class Meta:
        model = Ticket
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        titles = dict(Event.objects.values_list("pk", "title"))
        field = self.fields["registration"]
        field.queryset = field.queryset.select_related("user")
        field.label_from_instance = lambda registration: (
            f"{registration.participant_name} — "
            f"{titles.get(registration.event_id, f'Événement {registration.event_id}')}"
        )

    def clean(self):
        cleaned_data = super().clean()
        registration = cleaned_data.get("registration")
        status = cleaned_data.get("status")
        price = cleaned_data.get("price")

        if status == Ticket.STATUS_AVAILABLE and registration and price is not None:
            if registration.status != Registration.STATUS_CONFIRMED:
                self.add_error("status", "Le billet ne peut pas être disponible avant la confirmation de l’inscription.")
            elif price > 0 and registration.payment_status != Registration.PAYMENT_PAID:
                self.add_error("status", "Le billet payant ne peut pas être disponible avant le paiement.")
        if status == Ticket.STATUS_USED and self.instance.status != Ticket.STATUS_USED:
            self.add_error("status", "Le statut « Utilisé » est attribué uniquement lors de l’enregistrement d’une entrée.")
        if self.instance.status == Ticket.STATUS_USED and status != Ticket.STATUS_USED:
            self.add_error("status", "Un billet déjà utilisé ne peut pas être réactivé ou annulé.")
        if status == Ticket.STATUS_CANCELLED and registration and registration.status != Registration.STATUS_CANCELLED:
            self.add_error("status", "Annulez d’abord l’inscription associée.")
        if status == Ticket.STATUS_REFUND and registration and registration.payment_status != Registration.PAYMENT_REFUNDED:
            self.add_error("status", "Le remboursement doit d’abord être enregistré sur l’inscription.")
        if (
            self.instance.pk
            and registration
            and registration.pk != self.instance.registration_id
            and self.instance.attendances.exists()
        ):
            self.add_error("registration", "Un billet avec une présence liée ne peut pas être déplacé vers une autre inscription.")
        if self.instance.pk and self.instance.status == Ticket.STATUS_USED:
            if any(
                cleaned_data.get(field_name) != getattr(self.instance, field_name)
                for field_name in ("registration", "price", "category")
            ):
                raise forms.ValidationError(
                    "Un billet déjà utilisé ne peut pas être modifié."
                )
        return cleaned_data


class AttendanceForm(FannFlowModelForm):
    class Meta:
        model = Attendance
        fields = "__all__"
        widgets = {
            "check_in": forms.DateTimeInput(
                attrs={"type": "datetime-local"},
                format="%Y-%m-%dT%H:%M",
            ),
            "check_out": forms.DateTimeInput(
                attrs={"type": "datetime-local"},
                format="%Y-%m-%dT%H:%M",
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        datetime_format = "%Y-%m-%dT%H:%M"
        for field_name in ("check_in", "check_out"):
            self.fields[field_name].input_formats = [datetime_format]
        ticket_field = self.fields["ticket"]
        ticket_field.queryset = ticket_field.queryset.select_related("registration__user")
        ticket_field.label_from_instance = lambda ticket: (
            f"{ticket.code} — {ticket.registration.participant_name}"
        )
        self.fields["entry_point"].queryset = AccessPoint.objects.order_by(
            "event_id",
            "name",
        )
        self.fields["exit_point"].queryset = AccessPoint.objects.order_by(
            "event_id",
            "name",
        )


class DataAttributeSelect(forms.Select):
    def __init__(self, option_attributes, *args, **kwargs):
        self.option_attributes = option_attributes
        super().__init__(*args, **kwargs)

    def create_option(
        self,
        name,
        value,
        label,
        selected,
        index,
        subindex=None,
        attrs=None,
    ):
        option = super().create_option(
            name,
            value,
            label,
            selected,
            index,
            subindex=subindex,
            attrs=attrs,
        )
        option["attrs"].update(self.option_attributes.get(str(value), {}))
        return option


class CheckInForm(FannFlowFormMixin, forms.Form):
    PASSAGE_ENTRY = "entry"
    PASSAGE_EXIT = "exit"

    passage = forms.ChoiceField(
        choices=((PASSAGE_ENTRY, "Entrée"), (PASSAGE_EXIT, "Sortie")),
        required=False,
        widget=forms.RadioSelect,
    )
    event = forms.ModelChoiceField(
        label="Événement",
        queryset=Event.objects.none(),
        empty_label="Choisissez un événement",
        error_messages={
            "required": "Veuillez choisir l’événement du contrôle.",
            "invalid_choice": "Choisissez un événement valide.",
        },
    )
    entry_point = forms.ModelChoiceField(
        label="Porte",
        queryset=AccessPoint.objects.none(),
        empty_label="Choisissez une porte",
        error_messages={
            "required": "Veuillez choisir la porte utilisée.",
            "invalid_choice": "Choisissez un point d’entrée de cet événement.",
        },
    )
    code = forms.CharField(
        label="Code billet",
        max_length=255,
        widget=forms.TextInput(attrs={"autocomplete": "off", "autofocus": True}),
    )
    identity_checked = forms.BooleanField(
        label="J’ai vérifié l’identité du participant",
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.is_exit = self.is_bound and self.data.get("passage") == self.PASSAGE_EXIT
        self.fields["passage"].initial = self.PASSAGE_ENTRY
        if self.is_exit:
            self.fields["entry_point"].error_messages["invalid_choice"] = (
                "Choisissez un point de sortie de cet événement."
            )
        # La page affiche toutes les portes ; l'envoi n'accepte que le bon sens.
        directions = [direction for direction, _ in AccessPoint.DIRECTION_CHOICES]
        if self.is_bound:
            directions.remove(
                AccessPoint.DIRECTION_ENTRY if self.is_exit else AccessPoint.DIRECTION_EXIT
            )
        entry_points = AccessPoint.objects.filter(
            direction__in=directions
        ).select_related("event").order_by("event__start_date", "event__title", "name")
        self.fields["event"].queryset = Event.objects.filter(
            access_points__isnull=False
        ).distinct().order_by("start_date", "title")
        self.fields["event"].empty_label = "Choisissez un événement"
        self.fields["event"].label_from_instance = access_point_event_label
        self.fields["event"].widget.attrs["data-access-event-select"] = "true"

        selected_event_id = (
            self.data.get("event", "")
            if self.is_bound
            else self.initial.get("event", "")
        )
        if self.is_bound:
            if str(selected_event_id).isdecimal():
                entry_points = entry_points.filter(event_id=int(selected_event_id))
            else:
                entry_points = entry_points.none()
        self.fields["entry_point"].queryset = entry_points
        self.fields["entry_point"].label_from_instance = access_point_choice_label
        point_event_ids = {
            str(point.pk): {
                "data-event-id": str(point.event_id),
                "data-direction": point.direction,
            }
            for point in AccessPoint.objects.only("pk", "event_id", "direction")
        }
        point_widget = self.fields["entry_point"].widget
        self.fields["entry_point"].widget = DataAttributeSelect(
            point_event_ids,
            attrs=point_widget.attrs.copy(),
        )
        self.fields["entry_point"].widget.choices = (
            self.fields["entry_point"].choices
        )

    def clean(self):
        cleaned_data = super().clean()
        event = cleaned_data.get("event")
        entry_point = cleaned_data.get("entry_point")
        if event and entry_point and entry_point.event_id != event.pk:
            self.add_error(
                "entry_point",
                "Le point d’entrée doit appartenir à l’événement sélectionné.",
            )
        return cleaned_data


class CheckOutForm(FannFlowFormMixin, forms.Form):
    exit_point = forms.ModelChoiceField(
        label="Point de sortie",
        queryset=AccessPoint.objects.none(),
        error_messages={
            "required": "Veuillez choisir le point où la sortie a été enregistrée.",
            "invalid_choice": "Choisissez un point de sortie valide pour cet événement.",
        },
    )

    def __init__(self, *args, event_id, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["exit_point"].queryset = AccessPoint.objects.filter(
            event_id=event_id,
        ).exclude(
            direction=AccessPoint.DIRECTION_ENTRY,
        ).order_by("name")


class RegistrationAssistantForm(FannFlowFormMixin, forms.Form):
    topic = forms.ChoiceField(
        label="Sujet",
        choices=(
            ("registration", "Demander une inscription"),
            ("pending", "Comprendre un statut en attente"),
            ("payment", "Comprendre le paiement avec Stripe"),
            ("qr", "Utiliser le QR code et enregistrer une sortie"),
            ("waitlist", "Comprendre la liste d’attente"),
        ),
    )


class AnomalyReviewForm(FannFlowFormMixin, forms.Form):
    review_status = forms.ChoiceField(
        choices=(
            ("confirmed", "Anomalie confirmée"),
            ("dismissed", "Faux positif"),
        ),
    )


def access_point_event_label(event):
    start_date = timezone.localtime(event.start_date).strftime("%d/%m/%Y")
    return f"{event.title} — {start_date}"


def access_point_choice_label(access_point):
    return " — ".join(
        part
        for part in (access_point.name, access_point.location)
        if part
    )


class AccessPointForm(FannFlowModelForm):
    event_site_location = forms.CharField(
        label="Lieu de l’événement",
        required=False,
        disabled=True,
        help_text="Adresse et ville reprises automatiquement de l’événement.",
    )

    class Meta:
        model = AccessPoint
        fields = ("event", "event_site_location", "name", "location", "direction", "plan_angle")
        widgets = {"plan_angle": forms.HiddenInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        events = list(
            Event.objects.select_related("venue").order_by("start_date", "title")
        )
        event_locations = {
            str(event.pk): event_site_location(event)
            for event in events
        }
        self.event_locations = event_locations
        self.fields["event"].queryset = Event.objects.filter(
            pk__in=[event.pk for event in events]
        )
        self.fields["event"].empty_label = "Choisissez un événement"
        self.fields["event"].label_from_instance = access_point_event_label
        event_widget = self.fields["event"].widget
        self.fields["event"].widget = DataAttributeSelect(
            {
                event_id: {"data-site-location": location}
                for event_id, location in event_locations.items()
            },
            attrs={**event_widget.attrs, "data-site-location-select": "true"},
        )
        self.fields["event"].widget.choices = self.fields["event"].choices
        selected_event_id = (
            self.data.get("event", "")
            if self.is_bound
            else self.initial.get(
                "event",
                self.instance.event_id if self.instance.pk else "",
            )
        )
        self.fields["event_site_location"].initial = event_locations.get(
            str(selected_event_id),
            "",
        )
        self.fields["location"].required = False
        self.fields["location"].label = "Repère sur le site"
        self.order_fields(
            ("event", "event_site_location", "name", "location", "direction", "plan_angle")
        )
