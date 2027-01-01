"""Inscription de groupe magique : importer, vérifier, créer.

Accessible par la page d'inscription existante avec « ?groupe=1 ».
"""

from django import forms
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.generic import View

from core.forms import FannFlowFormMixin
from events_program.models import Event

from .group_import import (
    MAX_GUESTS,
    SOURCE_AI,
    clean_guest,
    read_guest_list,
    review_guests,
)
from .models import Registration, Ticket
from .services import (
    confirm_participant_registration,
    create_registration_ticket,
    event_registration_count,
)

TEMPLATE = "registration_access/participants/group_registration.html"
RESULT_SESSION_KEY = "group_registration_result"


def _group_events():
    """Événements publiés dont les inscriptions sont encore ouvertes."""
    return Event.objects.filter(
        status=Event.Status.PUBLISHED,
        registration_deadline__gt=timezone.now(),
    ).order_by("start_date", "title")


def _has_age_limit(event):
    return event.minimum_age is not None or event.maximum_age is not None


class GroupForm(FannFlowFormMixin, forms.Form):
    event = forms.ModelChoiceField(
        label="Événement",
        queryset=Event.objects.none(),
        empty_label="Choisissez un événement",
        error_messages={
            "required": "Choisissez l’événement du groupe.",
            "invalid_choice": "Cet événement n’accepte pas les inscriptions de groupe.",
        },
    )
    group_name = forms.CharField(
        label="Nom du groupe",
        max_length=120,
        widget=forms.TextInput(attrs={"placeholder": "Ex. Lycée Carthage, classe 4B"}),
        error_messages={"required": "Donnez un nom à votre groupe."},
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["event"].queryset = _group_events()
        self.fields["event"].label_from_instance = lambda event: (
            f"{event.title} · {timezone.localtime(event.start_date):%d/%m/%Y}"
            + (f" · {event.age_requirement_display}" if _has_age_limit(event) else "")
        )
        if not self.fields["event"].queryset.exists():
            self.fields["event"].empty_label = "Aucun événement ouvert aux inscriptions"

    def clean_group_name(self):
        return " ".join(self.cleaned_data["group_name"].split())


class GroupImportForm(GroupForm):
    guest_file = forms.FileField(
        label="Fichier ou photo",
        required=False,
        widget=forms.FileInput(
            attrs={"accept": ".xlsx,.csv,.txt,image/jpeg,image/png,image/webp"}
        ),
    )
    guest_text = forms.CharField(
        label="Ou collez votre liste",
        required=False,
        widget=forms.Textarea(attrs={
            "rows": 4,
            "placeholder": "Sami Trabelsi, sami@mail.tn, VIP\nleila ben amor\n…",
        }),
    )


class GroupRegistrationView(LoginRequiredMixin, View):
    http_method_names = ["get", "post"]

    def get(self, request, *args, **kwargs):
        if "termine" in request.GET:
            result = self._result(request)
            if result:
                return render(request, TEMPLATE, {"step": 3, **result})
        event_id = request.GET.get("event_id", "")
        form = GroupImportForm(
            initial={"event": event_id} if event_id.isdecimal() else None
        )
        return self._show_import(form)

    def post(self, request, *args, **kwargs):
        if request.POST.get("step") == "create":
            return self._create(request)
        return self._import(request)

    # Étape 1 : importer ----------------------------------------------------
    def _show_import(self, form):
        return render(self.request, TEMPLATE, {"step": 1, "form": form})

    def _import(self, request):
        form = GroupImportForm(request.POST, request.FILES)
        if not form.is_valid():
            return self._show_import(form)
        try:
            guests, source = read_guest_list(
                form.cleaned_data["guest_file"],
                form.cleaned_data["guest_text"],
            )
        except ValidationError as error:
            form.add_error(None, error)
            return self._show_import(form)
        event = form.cleaned_data["event"]
        return self._show_preview(
            event,
            form.cleaned_data["group_name"],
            review_guests(guests, request.user, event),
            source=source,
        )

    # Étape 2 : vérifier ----------------------------------------------------
    def _show_preview(self, event, group_name, guests, source="", error=""):
        for guest in guests:
            # Un doublon est décoché : le responsable le garde s'il le souhaite.
            guest.setdefault("included", guest["status"] != "duplicate")
        return render(self.request, TEMPLATE, {
            "step": 2,
            "event": event,
            "group_name": group_name,
            "guests": guests,
            "source_is_ai": source == SOURCE_AI,
            "source": source,
            "error": error,
            "needs_age_confirmation": _has_age_limit(event),
            "age_confirmed": self.request.POST.get("age_confirmed") == "on",
            "seats_left": max(event.capacity - event_registration_count(event.pk), 0),
        })

    # Étape 3 : créer -------------------------------------------------------
    def _create(self, request):
        form = GroupForm(request.POST)
        if not form.is_valid():
            return self._show_import(GroupImportForm(request.POST))
        event = form.cleaned_data["event"]
        group_name = form.cleaned_data["group_name"]
        rows = self._posted_guests(request)
        chosen = [row for row in rows if row["included"]]
        reviewed = review_guests(chosen, request.user, event)

        error = ""
        if len(rows) > MAX_GUESTS:
            error = f"{MAX_GUESTS} invités maximum par groupe."
        elif not chosen:
            error = "Cochez au moins un invité."
        elif any(guest["status"] == "missing" for guest in reviewed):
            error = "Complétez ou décochez les lignes en rouge."
        elif _has_age_limit(event) and request.POST.get("age_confirmed") != "on":
            error = "Confirmez que tous les invités respectent la condition d’âge."
        if not error:
            try:
                registrations = self._create_registrations(
                    request.user, event, group_name, reviewed
                )
            except ValidationError as exception:
                error = " ".join(exception.messages)
        if error:
            statuses = iter(reviewed)
            for row in rows:
                if row["included"]:
                    row.update(next(statuses))
                else:
                    row.update(status="duplicate", message="Non inclus")
            return self._show_preview(
                event, group_name, rows, request.POST.get("source", ""), error
            )

        request.session[RESULT_SESSION_KEY] = [item.pk for item in registrations]
        return redirect(
            f"{reverse('registration_access:registration_request')}?groupe=1&termine=1"
        )

    def _posted_guests(self, request):
        included = set(request.POST.getlist("included"))
        columns = zip(
            request.POST.getlist("row"),
            request.POST.getlist("name"),
            request.POST.getlist("email"),
            request.POST.getlist("ticket_type"),
        )
        return [
            {
                **clean_guest(
                    {"name": name, "email": email, "ticket_type": ticket_type}
                ),
                "included": row in included,
            }
            for row, name, email, ticket_type in columns
        ]

    @transaction.atomic
    def _create_registrations(self, user, event, group_name, guests):
        """Tout le groupe est créé, ou personne."""
        # L’âge du responsable ne compte pas : il répond de celui de ses invités.
        event = _group_events().select_for_update().filter(pk=event.pk).first()
        if event is None:
            raise ValidationError("Les inscriptions à cet événement sont terminées.")
        seats_left = event.capacity - event_registration_count(event.pk)
        if len(guests) > seats_left:
            raise ValidationError(
                f"Il reste {seats_left} place(s) pour {len(guests)} invités. "
                "Décochez des invités pour continuer."
            )
        registrations = []
        for guest in guests:
            registration = Registration.objects.create(
                user=user,
                event_id=event.pk,
                ticket_type=guest["ticket_type"],
                group_name=group_name,
                guest_name=guest["name"],
                guest_email=guest["email"],
            )
            ticket = create_registration_ticket(registration)
            if ticket.price == 0:
                confirm_participant_registration(registration.pk, user)
            registrations.append(registration)
        return registrations

    def _result(self, request):
        tickets = list(
            Ticket.objects.filter(
                registration_id__in=request.session.get(RESULT_SESSION_KEY, []),
                registration__user=request.user,
            )
            .select_related("registration", "registration__user")
            .order_by("pk")
        )
        if not tickets:
            return None
        registration = tickets[0].registration
        return {
            "tickets": tickets,
            "event": Event.objects.filter(pk=registration.event_id).first(),
            "group_name": registration.group_name,
            "ready_count": sum(
                ticket.status == Ticket.STATUS_AVAILABLE for ticket in tickets
            ),
            "pay_registration": next(
                (
                    ticket.registration_id
                    for ticket in tickets
                    if ticket.status == Ticket.STATUS_PENDING and ticket.price
                ),
                None,
            ),
            "to_pay": sum(
                ticket.price
                for ticket in tickets
                if ticket.status == Ticket.STATUS_PENDING
            ),
        }
