import csv
import io
import logging
import smtplib
from decimal import Decimal

from django.shortcuts import render
from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Subquery, Sum
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.views.generic import (
    CreateView,
    DeleteView,
    DetailView,
    FormView,
    ListView,
    TemplateView,
    UpdateView,
    View,
)

from events_program.models import Event
from users_teams.permissions import AdministratorRequiredMixin
from .entities import MODULE
from .forms import (
    AccessPointForm,
    AttendanceForm,
    CheckInForm,
    FreeTicketConfirmationForm,
    ParticipantRegistrationForm,
    PrototypePaymentForm,
    RegistrationForm,
    TicketForm,
    validate_event_registration,
)
from .models import AccessPoint, Attendance, Registration, Ticket
from .qr_codes import qr_code_data_uri
from .ticket_documents import ticket_pdf_response
from .services import (
    create_registration_ticket,
    check_in_ticket,
    check_out_attendance,
    confirm_participant_registration,
    event_registration_count,
    offer_next_waitlisted,
    process_expired_waitlist_offers,
    save_attendance,
    sync_registration_tickets,
    ticket_is_ready_for_qr,
)
from .notifications import send_ticket_confirmation_email

logger = logging.getLogger(__name__)


def _send_confirmation_email(request, registration_id):
    try:
        send_ticket_confirmation_email(registration_id)
    except (OSError, smtplib.SMTPException):
        logger.exception(
            "Could not send the ticket confirmation email for registration %s.",
            registration_id,
        )
        messages.warning(
            request,
            "L’inscription est confirmée, mais l’e-mail du billet n’a pas pu être envoyé.",
        )
    else:
        messages.success(
            request,
            "Le billet PDF a été envoyé par e-mail.",
        )


class PaginationOptionsMixin:
    page_size_options = (10, 25, 50, 75, 100)
    default_page_size = 25

    def get_page_size(self):
        try:
            page_size = int(self.request.GET.get("per_page", self.default_page_size))
        except (TypeError, ValueError):
            return self.default_page_size
        return page_size if page_size in self.page_size_options else self.default_page_size

    def get_paginate_by(self, queryset):
        return self.get_page_size()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        query_params = self.request.GET.copy()
        query_params.pop(self.page_kwarg, None)
        query_params["per_page"] = str(self.get_page_size())
        context["pagination_query"] = query_params.urlencode()
        filter_params = self.request.GET.copy()
        filter_params.pop(self.page_kwarg, None)
        filter_params.pop("per_page", None)
        context["pagination_filters"] = list(filter_params.items())
        context["page_size_options"] = self.page_size_options
        context["selected_page_size"] = self.get_page_size()
        return context


class RegistrationAccessListView(AdministratorRequiredMixin, PaginationOptionsMixin, ListView):
    pass


class CsvExportMixin:
    def get(self, request, *args, **kwargs):
        self.object_list = self.get_queryset()
        if request.GET.get("export") == "csv":
            return self.export_csv(self.object_list)
        context = self.get_context_data()
        return self.render_to_response(context)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        export_params = self.request.GET.copy()
        for key in ("export", "page", "per_page"):
            export_params.pop(key, None)
        context["csv_export_query"] = export_params.urlencode()
        return context

    def export_csv(self, queryset):
        raise NotImplementedError

    @staticmethod
    def csv_response(filename, headers, rows):
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(headers)
        for row in rows:
            writer.writerow([
                f"'{value}" if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value
                for value in row
            ])

        response = HttpResponse(
            "\ufeff" + output.getvalue(),
            content_type="text/csv; charset=utf-8",
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response


class RegistrationListView(CsvExportMixin, RegistrationAccessListView):
    model = Registration
    template_name = "registration_access/registrations/list.html"
    context_object_name = "registrations"
    queryset = Registration.objects.select_related("user")

    def get_queryset(self):
        process_expired_waitlist_offers()
        queryset = super().get_queryset()
        self.search_query = self.request.GET.get("q", "").strip()
        self.selected_status = self.request.GET.get("status", "")
        self.selected_payment = self.request.GET.get("payment", "")
        self.selected_sort = self.request.GET.get("sort", "date")
        self.selected_order = self.request.GET.get("order", "desc")

        if self.search_query:
            search_filter = (
                Q(user__first_name__icontains=self.search_query)
                | Q(user__last_name__icontains=self.search_query)
                | Q(user__email__icontains=self.search_query)
                | Q(ticket_type__icontains=self.search_query)
            )
            if self.search_query.isdecimal():
                search_filter |= Q(event_id=int(self.search_query))
            queryset = queryset.filter(search_filter)

        valid_statuses = {value for value, _ in Registration.STATUS_CHOICES}
        if self.selected_status in valid_statuses:
            queryset = queryset.filter(status=self.selected_status)

        valid_payments = {value for value, _ in Registration.PAYMENT_CHOICES}
        if self.selected_payment in valid_payments:
            queryset = queryset.filter(payment_status=self.selected_payment)

        sort_fields = {
            "date": ("registration_date",),
            "name": ("user__last_name", "user__first_name"),
            "status": ("status",),
        }
        if self.selected_sort not in sort_fields:
            self.selected_sort = "date"
        if self.selected_order not in {"asc", "desc"}:
            self.selected_order = "desc"
        prefix = "-" if self.selected_order == "desc" else ""
        ordering = tuple(
            f"{prefix}{field}" for field in sort_fields[self.selected_sort]
        )
        return queryset.order_by(*ordering, f"{prefix}pk")

    def export_csv(self, queryset):
        return self.csv_response(
            "inscriptions.csv",
            (
                "ID",
                "Participant",
                "E-mail",
                "Événement",
                "Date d’inscription",
                "Type de billet",
                "Statut",
                "Paiement",
            ),
            (
                (
                    registration.pk,
                    registration.user.get_full_name() or registration.user.email,
                    registration.user.email,
                    registration.event_id,
                    registration.registration_date.isoformat(),
                    registration.get_ticket_type_display(),
                    registration.get_status_display(),
                    registration.get_payment_status_display(),
                )
                for registration in queryset
            ),
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            "search_query": self.search_query,
            "selected_status": self.selected_status,
            "selected_payment": self.selected_payment,
            "selected_sort": self.selected_sort,
            "selected_order": self.selected_order,
            "status_choices": Registration.STATUS_CHOICES,
            "payment_choices": Registration.PAYMENT_CHOICES,
            "registration_stats": Registration.objects.aggregate(
                total=Count("pk"),
                confirmed=Count(
                    "pk",
                    filter=Q(status=Registration.STATUS_CONFIRMED),
                ),
                pending=Count(
                    "pk",
                    filter=Q(status=Registration.STATUS_PENDING),
                ),
                paid=Count(
                    "pk",
                    filter=Q(payment_status=Registration.PAYMENT_PAID),
                ),
            ),
        })
        return context


class RegistrationDetailView(AdministratorRequiredMixin, DetailView):
    model = Registration
    template_name = "registration_access/registrations/details.html"
    context_object_name = "registration"


class RegistrationCreateView(AdministratorRequiredMixin, CreateView):
    model = Registration
    template_name = "registration_access/registrations/forms.html"
    form_class = RegistrationForm
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "registrations"})

    def form_valid(self, form):
        with transaction.atomic():
            response = super().form_valid(form)
            create_registration_ticket(self.object)
            if self.object.status == Registration.STATUS_CONFIRMED:
                transaction.on_commit(
                    lambda registration_id=self.object.pk: _send_confirmation_email(
                        self.request,
                        registration_id,
                    )
                )
        return response


class RegistrationUpdateView(AdministratorRequiredMixin, UpdateView):
    model = Registration
    template_name = "registration_access/registrations/forms.html"
    form_class = RegistrationForm
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "registrations"})

    def form_valid(self, form):
        previous_registration = Registration.objects.only("status", "event_id").get(
            pk=self.object.pk
        )
        previous_status = previous_registration.status
        previous_event_id = previous_registration.event_id
        with transaction.atomic():
            response = super().form_valid(form)
            sync_registration_tickets(self.object)
            if (
                self.object.status != Registration.STATUS_OFFERED
                and self.object.waitlist_offer_expires_at is not None
            ):
                self.object.waitlist_offer_expires_at = None
                self.object.save(update_fields=("waitlist_offer_expires_at",))
            if (
                previous_status != Registration.STATUS_CONFIRMED
                and self.object.status == Registration.STATUS_CONFIRMED
            ):
                transaction.on_commit(
                    lambda registration_id=self.object.pk: _send_confirmation_email(
                        self.request,
                        registration_id,
                    )
                )
            previous_registration_had_seat = previous_status not in (
                Registration.STATUS_CANCELLED,
                Registration.STATUS_WAITLISTED,
            )
            if previous_registration_had_seat and (
                self.object.status == Registration.STATUS_CANCELLED
                or previous_event_id != self.object.event_id
            ):
                offer_next_waitlisted(previous_event_id)
        return response


class RegistrationDeleteView(AdministratorRequiredMixin, DeleteView):
    model = Registration
    template_name = "registration_access/registrations/delete_confirmation.html"
    context_object_name = "registration"
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "registrations"})

    def form_valid(self, form):
        if self.object.tickets.filter(attendances__isnull=False).exists():
            messages.error(
                self.request,
                "Cette inscription possède des présences enregistrées. Supprimez d’abord les brouillons ; les entrées effectuées doivent être conservées.",
            )
            return HttpResponseRedirect(self.get_success_url())
        event_id = self.object.event_id
        had_seat = self.object.status not in (
            Registration.STATUS_CANCELLED,
            Registration.STATUS_WAITLISTED,
        )
        response = super().form_valid(form)
        if had_seat:
            offer_next_waitlisted(event_id)
        return response


class ParticipantRegistrationListView(LoginRequiredMixin, PaginationOptionsMixin, ListView):
    model = Registration
    template_name = "registration_access/participants/registrations.html"
    context_object_name = "registrations"

    def get_queryset(self):
        process_expired_waitlist_offers()
        return (
            Registration.objects.filter(user=self.request.user)
            .annotate(
                requires_payment=Exists(
                    Ticket.objects.filter(
                        registration_id=OuterRef("pk"),
                        price__gt=0,
                    )
                )
            )
            .prefetch_related("tickets")
        )


class ParticipantRegistrationCreateView(LoginRequiredMixin, CreateView):
    model = Registration
    template_name = "registration_access/participants/registration_form.html"
    form_class = ParticipantRegistrationForm
    success_url = reverse_lazy("registration_access:my_registrations")

    def dispatch(self, request, *args, **kwargs):
        process_expired_waitlist_offers()
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_initial(self):
        initial = super().get_initial()
        event_id = self.request.GET.get("event_id", "")
        if event_id.isdecimal():
            from events_program.models import Event

            if Event.objects.filter(pk=int(event_id), status=Event.Status.PUBLISHED).exists():
                initial["event_id"] = int(event_id)
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        event_id = self.request.POST.get("event_id") or self.request.GET.get("event_id", "")
        if event_id.isdecimal():
            from events_program.models import Event

            context["event"] = Event.objects.filter(
                pk=int(event_id),
                status=Event.Status.PUBLISHED,
            ).first()
        return context

    def form_valid(self, form):
        form.instance.user = self.request.user
        form.instance.payment_status = Registration.PAYMENT_PENDING
        join_waitlist = form.cleaned_data["join_waitlist"]
        with transaction.atomic():

            from events_program.models import Event

            event = Event.objects.select_for_update().filter(
                pk=form.cleaned_data["event_id"]
            ).first()
            if event is None:
                form.add_error("event_id", "Cet événement n’est plus disponible.")
                return self.form_invalid(form)
            try:
                validate_event_registration(
                    event,
                    self.request.user,
                    allow_waitlist=join_waitlist,
                )
            except ValidationError as error:
                form.add_error("event_id", error)
                return self.form_invalid(form)
            is_full = event_registration_count(event.pk) >= event.capacity
            if is_full and not join_waitlist:
                form.add_error(
                    "event_id",
                    "La capacité maximale de cet événement est atteinte.",
                )
                return self.form_invalid(form)
            form.instance.status = (
                Registration.STATUS_WAITLISTED
                if is_full
                else Registration.STATUS_PENDING
            )
            response = super().form_valid(form)
            create_registration_ticket(self.object)
        if self.object.status == Registration.STATUS_WAITLISTED:
            messages.success(
                self.request,
                "Vous êtes sur la liste d’attente. Nous vous contacterons si une place se libère.",
            )
        else:
            messages.success(
                self.request,
                "Votre demande est enregistrée. Retrouvez votre billet pour le confirmer gratuitement ou simuler le paiement ; aucun débit réel n’est effectué.",
            )
        return response


class ParticipantRegistrationCancelView(LoginRequiredMixin, View):
    def post(self, request, pk):
        process_expired_waitlist_offers()
        registration = get_object_or_404(
            Registration,
            pk=pk,
            user=request.user,
        )
        can_cancel = (
            registration.status in (
                Registration.STATUS_PENDING,
                Registration.STATUS_WAITLISTED,
                Registration.STATUS_OFFERED,
            )
            and registration.payment_status == Registration.PAYMENT_PENDING
            and not registration.tickets.filter(attendances__isnull=False).exists()
        )
        if not can_cancel:
            messages.error(
                request,
                "Seule une inscription en attente ou une place proposée peut être annulée ici.",
            )
        else:
            event_id = registration.event_id
            registration.status = Registration.STATUS_CANCELLED
            registration.waitlist_offer_expires_at = None
            registration.save(
                update_fields=("status", "waitlist_offer_expires_at"),
            )
            sync_registration_tickets(registration)
            offer_next_waitlisted(event_id)
            messages.success(request, "Votre inscription a été annulée.")
        return redirect("registration_access:my_registrations")


class ParticipantRegistrationConfirmView(LoginRequiredMixin, FormView):
    template_name = "registration_access/participants/payment_form.html"

    def dispatch(self, request, *args, **kwargs):
        process_expired_waitlist_offers()
        self.registration = get_object_or_404(
            Registration.objects.prefetch_related("tickets"),
            pk=kwargs["pk"],
            user=request.user,
        )
        self.tickets = list(self.registration.tickets.all().order_by("pk"))
        if self.registration.status == Registration.STATUS_WAITLISTED:
            messages.info(
                request,
                "Vous êtes sur la liste d’attente. Attendez qu’une place vous soit proposée.",
            )
            return redirect("registration_access:my_registrations")
        if (
            self.registration.status
            not in (Registration.STATUS_PENDING, Registration.STATUS_OFFERED)
            or self.registration.payment_status != Registration.PAYMENT_PENDING
        ):
            messages.info(request, "Cette inscription a déjà été traitée.")
            return redirect("registration_access:my_tickets")
        if not self.tickets or any(
            ticket.status != Ticket.STATUS_PENDING for ticket in self.tickets
        ):
            messages.error(request, "Aucun billet en attente ne peut être confirmé.")
            return redirect("registration_access:my_tickets")
        self.total_amount = sum(
            (ticket.price for ticket in self.tickets),
            Decimal("0.00"),
        )
        self.payment_required = self.total_amount > Decimal("0.00")
        return super().dispatch(request, *args, **kwargs)

    def get_form_class(self):
        if self.payment_required:
            return PrototypePaymentForm
        return FreeTicketConfirmationForm

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            registration=self.registration,
            tickets=self.tickets,
            total_amount=self.total_amount,
            payment_required=self.payment_required,
            waitlist_offer_expires_at=self.registration.waitlist_offer_expires_at,
        )
        return context

    def form_valid(self, form):
        try:
            registration = confirm_participant_registration(
                self.registration.pk,
                self.request.user,
            )
        except Registration.DoesNotExist as error:
            raise Http404 from error
        except ValidationError as error:
            form.add_error(None, error)
            return self.form_invalid(form)
        else:
            if registration.payment_status == Registration.PAYMENT_PAID:
                messages.success(
                    self.request,
                    "Votre paiement de test est confirmé. Votre billet est activé.",
                )
            else:
                messages.success(self.request, "Votre billet gratuit est confirmé.")
            _send_confirmation_email(self.request, registration.pk)
        return redirect("registration_access:my_tickets")


class ParticipantTicketListView(LoginRequiredMixin, PaginationOptionsMixin, ListView):
    model = Ticket
    template_name = "registration_access/participants/tickets.html"
    context_object_name = "tickets"

    def get_queryset(self):
        process_expired_waitlist_offers()
        return Ticket.objects.filter(
            registration__user=self.request.user
        ).select_related("registration")


class ParticipantTicketDetailView(LoginRequiredMixin, DetailView):
    model = Ticket
    template_name = "registration_access/tickets/details.html"
    context_object_name = "ticket"

    def get_queryset(self):
        return Ticket.objects.filter(registration__user=self.request.user).select_related(
            "registration",
            "registration__user",
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if ticket_is_ready_for_qr(self.object):
            context["qr_code_image"] = qr_code_data_uri(self.object.code)
        return context


class TicketListView(RegistrationAccessListView):
    model = Ticket
    template_name = "registration_access/tickets/list.html"
    context_object_name = "tickets"
    queryset = Ticket.objects.select_related("registration", "registration__user")

    def get_queryset(self):
        queryset = super().get_queryset()
        self.search_query = self.request.GET.get("q", "").strip()
        self.selected_status = self.request.GET.get("status", "")
        self.selected_category = self.request.GET.get("category", "")

        if self.search_query:
            search_filter = (
                Q(code__icontains=self.search_query)
                | Q(registration__user__first_name__icontains=self.search_query)
                | Q(registration__user__last_name__icontains=self.search_query)
                | Q(registration__user__email__icontains=self.search_query)
            )
            queryset = queryset.filter(search_filter)

        valid_statuses = {value for value, _ in Ticket.STATUS_CHOICES}
        if self.selected_status in valid_statuses:
            queryset = queryset.filter(status=self.selected_status)

        valid_categories = {value for value, _ in Ticket.CATEGORY_CHOICES}
        if self.selected_category in valid_categories:
            queryset = queryset.filter(category=self.selected_category)

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            "search_query": self.search_query,
            "selected_status": self.selected_status,
            "selected_category": self.selected_category,
            "status_choices": Ticket.STATUS_CHOICES,
            "category_choices": Ticket.CATEGORY_CHOICES,
            "ticket_stats": Ticket.objects.aggregate(
                total=Count("pk"),
                pending=Count("pk", filter=Q(status=Ticket.STATUS_PENDING)),
                available=Count("pk", filter=Q(status=Ticket.STATUS_AVAILABLE)),
                used=Count("pk", filter=Q(status=Ticket.STATUS_USED)),
                cancelled=Count("pk", filter=Q(status=Ticket.STATUS_CANCELLED)),
            ),
        })
        return context


class TicketDetailView(AdministratorRequiredMixin, DetailView):
    model = Ticket
    template_name = "registration_access/tickets/details.html"
    context_object_name = "ticket"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if ticket_is_ready_for_qr(self.object):
            context["qr_code_image"] = qr_code_data_uri(self.object.code)
        return context


class TicketPdfView(LoginRequiredMixin, View):
    def get_queryset(self):
        queryset = Ticket.objects.select_related("registration__user")
        if not self.request.user.is_administrator:
            queryset = queryset.filter(registration__user=self.request.user)
        return queryset

    def get(self, request, *args, **kwargs):
        ticket = get_object_or_404(self.get_queryset(), pk=kwargs["pk"])
        if not ticket_is_ready_for_qr(ticket):
            messages.error(request, "Ce billet n’est pas encore valide pour le téléchargement.")
            if request.user.is_administrator:
                return redirect(
                    "registration_access:entity_detail",
                    entity="tickets",
                    pk=ticket.pk,
                )
            return redirect("registration_access:my_ticket_detail", pk=ticket.pk)
        return ticket_pdf_response(ticket)


class TicketCreateView(AdministratorRequiredMixin, CreateView):
    model = Ticket
    template_name = "registration_access/tickets/forms.html"
    form_class = TicketForm
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "tickets"})


class TicketUpdateView(AdministratorRequiredMixin, UpdateView):
    model = Ticket
    template_name = "registration_access/tickets/forms.html"
    form_class = TicketForm
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "tickets"})


class TicketDeleteView(AdministratorRequiredMixin, DeleteView):
    model = Ticket
    template_name = "registration_access/tickets/delete_confirmation.html"
    context_object_name = "ticket"
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "tickets"})

    def form_valid(self, form):
        if self.object.attendances.exists():
            messages.error(
                self.request,
                "Ce billet possède des présences liées et ne peut pas être supprimé.",
            )
            return HttpResponseRedirect(self.get_success_url())
        return super().form_valid(form)


class AttendanceListView(CsvExportMixin, RegistrationAccessListView):
    model = Attendance
    template_name = "registration_access/attendances/list.html"
    context_object_name = "attendances"
    queryset = Attendance.objects.select_related(
        "ticket",
        "ticket__registration",
        "ticket__registration__user",
        "access_point",
    )

    def get_queryset(self):
        queryset = super().get_queryset()
        self.search_query = self.request.GET.get("q", "").strip()
        self.selected_state = self.request.GET.get("state", "")

        if self.search_query:
            search_filter = (
                Q(access_point__name__icontains=self.search_query)
                | Q(ticket__code__icontains=self.search_query)
                | Q(ticket__registration__user__first_name__icontains=self.search_query)
                | Q(ticket__registration__user__last_name__icontains=self.search_query)
                | Q(ticket__registration__user__email__icontains=self.search_query)
            )
            queryset = queryset.filter(search_filter)

        if self.selected_state == "checked_in":
            queryset = queryset.filter(
                check_in__isnull=False,
                check_out__isnull=True,
            )
        elif self.selected_state == "checked_out":
            queryset = queryset.filter(check_out__isnull=False)
        elif self.selected_state == "not_checked":
            queryset = queryset.filter(
                check_in__isnull=True,
                check_out__isnull=True,
            )

        return queryset

    def export_csv(self, queryset):
        def attendance_state(attendance):
            if attendance.check_out:
                return "Sortie effectuée"
            if attendance.check_in:
                return "Sur place"
            return "Non pointée"

        return self.csv_response(
            "presences.csv",
            (
                "Billet",
                "Participant",
                "E-mail",
                "Événement",
                "Point d’accès",
                "Localisation",
                "Entrée",
                "Sortie",
                "État",
            ),
            (
                (
                    attendance.ticket.code,
                    attendance.ticket.registration.user.get_full_name()
                    or attendance.ticket.registration.user.email,
                    attendance.ticket.registration.user.email,
                    attendance.ticket.registration.event_id,
                    attendance.access_point.name,
                    attendance.access_point.location,
                    attendance.check_in.isoformat() if attendance.check_in else "",
                    attendance.check_out.isoformat() if attendance.check_out else "",
                    attendance_state(attendance),
                )
                for attendance in queryset
            ),
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            "search_query": self.search_query,
            "selected_state": self.selected_state,
            "attendance_stats": Attendance.objects.aggregate(
                total=Count("pk"),
                on_site=Count(
                    "pk",
                    filter=Q(check_in__isnull=False, check_out__isnull=True),
                ),
                checked_out=Count("pk", filter=Q(check_out__isnull=False)),
                not_checked=Count(
                    "pk",
                    filter=Q(check_in__isnull=True, check_out__isnull=True),
                ),
            ),
        })
        return context


class AttendanceReportView(AdministratorRequiredMixin, TemplateView):
    template_name = "registration_access/attendances/report.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        attendance_totals = {
            row["event_id"]: row
            for row in Attendance.objects.filter(
                check_in__isnull=False,
            )
            .values(event_id=F("ticket__registration__event_id"))
            .annotate(
                entered=Count("pk"),
                exited=Count("pk", filter=Q(check_out__isnull=False)),
                on_site=Count("pk", filter=Q(check_out__isnull=True)),
            )
        }
        events = list(Event.objects.order_by("start_date", "title"))
        event_ids = {event.pk for event in events}
        report_rows = [
            {
                "event_id": event.pk,
                "event_title": event.title,
                **attendance_totals.pop(
                    event.pk,
                    {"entered": 0, "exited": 0, "on_site": 0},
                ),
            }
            for event in events
        ]
        report_rows.extend(
            {
                "event_id": event_id,
                "event_title": f"Événement {event_id}",
                **totals,
            }
            for event_id, totals in sorted(attendance_totals.items())
            if event_id not in event_ids
        )
        context.update({
            "report_rows": report_rows,
            "report_totals": {
                "entered": sum(row["entered"] for row in report_rows),
                "exited": sum(row["exited"] for row in report_rows),
                "on_site": sum(row["on_site"] for row in report_rows),
            },
        })
        return context


class AttendanceDetailView(AdministratorRequiredMixin, DetailView):
    model = Attendance
    template_name = "registration_access/attendances/details.html"
    context_object_name = "attendance"


class AttendanceCreateView(AdministratorRequiredMixin, CreateView):
    model = Attendance
    template_name = "registration_access/attendances/forms.html"
    form_class = AttendanceForm
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "attendances"})

    def form_valid(self, form):
        try:
            with transaction.atomic():
                self.object = save_attendance(form.save(commit=False))
        except ValidationError as error:
            form.add_error(None, error)
            return self.form_invalid(form)
        return HttpResponseRedirect(self.get_success_url())


class AttendanceUpdateView(AdministratorRequiredMixin, UpdateView):
    model = Attendance
    template_name = "registration_access/attendances/forms.html"
    form_class = AttendanceForm
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "attendances"})

    def form_valid(self, form):
        try:
            with transaction.atomic():
                self.object = save_attendance(form.save(commit=False))
        except ValidationError as error:
            form.add_error(None, error)
            return self.form_invalid(form)
        return HttpResponseRedirect(self.get_success_url())


class AttendanceDeleteView(AdministratorRequiredMixin, DeleteView):
    model = Attendance
    template_name = "registration_access/attendances/delete_confirmation.html"
    context_object_name = "attendance"
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "attendances"})

    def form_valid(self, form):
        if self.object.check_in:
            messages.error(
                self.request,
                "Une présence avec une entrée enregistrée ne peut pas être supprimée.",
            )
            return HttpResponseRedirect(self.get_success_url())
        return super().form_valid(form)


class AttendanceCheckInView(AdministratorRequiredMixin, FormView):
    template_name = "registration_access/attendances/check_in.html"
    form_class = CheckInForm
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "attendances"})

    def form_valid(self, form):
        try:
            attendance = check_in_ticket(
                form.cleaned_data["code"],
                form.cleaned_data["access_point"],
            )
        except ValidationError as error:
            form.add_error(None, error)
            return self.form_invalid(form)
        messages.success(
            self.request,
            f"Entrée enregistrée pour {attendance.ticket.registration.user}.",
        )
        return HttpResponseRedirect(
            reverse_lazy(
                "registration_access:entity_detail",
                kwargs={"entity": "attendances", "pk": attendance.pk},
            )
        )


class AttendanceCheckOutView(AdministratorRequiredMixin, View):
    def post(self, request, pk):
        try:
            attendance = check_out_attendance(pk)
        except ValidationError as error:
            messages.error(request, error.message)
        else:
            messages.success(
                request,
                f"Sortie enregistrée pour {attendance.ticket.registration.user}.",
            )
        return HttpResponseRedirect(
            reverse_lazy("registration_access:entity_list", kwargs={"entity": "attendances"})
        )


class AccessPointListView(RegistrationAccessListView):
    model = AccessPoint
    template_name = "registration_access/access_points/list.html"
    context_object_name = "access_points"

    def get_queryset(self):
        from events_program.models import Event

        queryset = super().get_queryset().annotate(
            occupancy=Count(
                "attendances",
                filter=Q(
                    attendances__check_in__isnull=False,
                    attendances__check_out__isnull=True,
                ),
            ),
            event_name=Subquery(
                Event.objects.filter(pk=OuterRef("event_id")).values("title")[:1]
            ),
        ).order_by("pk")
        self.search_query = self.request.GET.get("q", "").strip()
        if self.search_query:
            search_filter = (
                Q(name__icontains=self.search_query)
                | Q(location__icontains=self.search_query)
            )
            search_filter |= Q(
                event_id__in=Event.objects.filter(
                    title__icontains=self.search_query
                ).values("pk")
            )
            if self.search_query.isdecimal():
                search_filter |= Q(event_id=int(self.search_query))
            queryset = queryset.filter(search_filter)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            "search_query": self.search_query,
            "access_point_stats": AccessPoint.objects.aggregate(
                total=Count("pk"),
                capacity=Sum("capacity"),
                on_site=Count(
                    "attendances",
                    filter=Q(
                        attendances__check_in__isnull=False,
                        attendances__check_out__isnull=True,
                    ),
                ),
            ),
        })
        return context


class AccessPointDetailView(AdministratorRequiredMixin, DetailView):
    model = AccessPoint
    template_name = "registration_access/access_points/details.html"
    context_object_name = "access_point"

    def get_context_data(self, **kwargs):
        from events_program.models import Event

        context = super().get_context_data(**kwargs)
        context["current_occupancy"] = self.object.current_occupancy
        context["event_name"] = Event.objects.filter(
            pk=self.object.event_id
        ).values_list("title", flat=True).first()
        return context


class AccessPointCreateView(AdministratorRequiredMixin, CreateView):
    model = AccessPoint
    template_name = "registration_access/access_points/forms.html"
    form_class = AccessPointForm
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "access-points"})


class AccessPointUpdateView(AdministratorRequiredMixin, UpdateView):
    model = AccessPoint
    template_name = "registration_access/access_points/forms.html"
    form_class = AccessPointForm
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "access-points"})


class AccessPointDeleteView(AdministratorRequiredMixin, DeleteView):
    model = AccessPoint
    template_name = "registration_access/access_points/delete_confirmation.html"
    context_object_name = "access_point"
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "access-points"})

    def form_valid(self, form):
        if self.object.attendances.exists():
            messages.error(
                self.request,
                "Ce point d’accès possède des présences liées et ne peut pas être supprimé.",
            )
            return HttpResponseRedirect(self.get_success_url())
        return super().form_valid(form)


def module_home(request):
    from datetime import date, timedelta
    from django.db.models.functions import TruncMonth

    is_administrator = (
        request.user.is_authenticated and request.user.is_administrator
    )
    access_areas = [
        {
            "slug": "registrations",
            "title": "Inscriptions",
            "description": "Suivez les demandes, les participants et leurs paiements.",
            "icon": "registration",
        },
        {
            "slug": "tickets",
            "title": "Billets",
            "description": "Gérez les billets émis, leurs catégories et leur validité.",
            "icon": "ticket",
        },
        {
            "slug": "attendances",
            "title": "Présences",
            "description": "Consultez les entrées et sorties des participants.",
            "icon": "attendance",
        },
        {
            "slug": "access-points",
            "title": "Points d’accès",
            "description": "Organisez les entrées, emplacements et capacités.",
            "icon": "access",
        },
    ]

    dashboard = None
    if is_administrator:
        # ---- KPIs ----
        total_reg = Registration.objects.count()
        confirmed = Registration.objects.filter(status=Registration.STATUS_CONFIRMED).count()
        pending = Registration.objects.filter(status=Registration.STATUS_PENDING).count()
        total_tickets = Ticket.objects.count()
        used_tickets = Ticket.objects.filter(status=Ticket.STATUS_USED).count()
        total_attendances = Attendance.objects.count()
        total_access_points = AccessPoint.objects.count()

        kpis = [
            {
                "label": "Inscriptions totales",
                "value": total_reg,
                "hint": f"{confirmed} confirmée(s)",
                "icon": "clipboard-list",
                "tone": "blue",
                "url": "/registration-access/registrations/",
            },
            {
                "label": "En attente",
                "value": pending,
                "hint": "À traiter",
                "icon": "clock",
                "tone": "orange",
                "url": "/registration-access/registrations/",
            },
            {
                "label": "Billets émis",
                "value": total_tickets,
                "hint": f"{used_tickets} utilisé(s)",
                "icon": "ticket",
                "tone": "teal",
                "url": "/registration-access/tickets/",
            },
            {
                "label": "Présences",
                "value": total_attendances,
                "hint": f"{total_access_points} point(s) d'accès",
                "icon": "users",
                "tone": "green",
                "url": "/registration-access/attendances/",
            },
        ]

        # ---- Chart : évolution inscriptions sur 6 mois ----
        six_months_ago = date.today().replace(day=1) - timedelta(days=5 * 30)
        monthly_qs = (
            Registration.objects
            .filter(registration_date__date__gte=six_months_ago)
            .annotate(month=TruncMonth("registration_date"))
            .values("month")
            .annotate(count=Count("pk"))
            .order_by("month")
        )
        evolution_data = [
            {"label": r["month"].strftime("%b %Y"), "value": r["count"]}
            for r in monthly_qs
        ] or None

        # ---- Chart : répartition statuts inscriptions ----
        status_counts = (
            Registration.objects
            .values("status")
            .annotate(count=Count("pk"))
            .order_by("status")
        )
        STATUS_LABELS = {
            Registration.STATUS_PENDING: "En attente",
            Registration.STATUS_CONFIRMED: "Confirmées",
            Registration.STATUS_CANCELLED: "Annulées",
        }
        status_data = [
            {"label": STATUS_LABELS.get(r["status"], r["status"]), "value": r["count"]}
            for r in status_counts
        ] or None

        # ---- Chart : billets par catégorie ----
        ticket_cat_counts = (
            Ticket.objects
            .values("category")
            .annotate(count=Count("pk"))
            .order_by("category")
        )
        CAT_LABELS = {
            Ticket.CATEGORY_STANDARD: "Standard",
            Ticket.CATEGORY_VIP: "VIP",
        }
        ticket_cat_data = [
            {"label": CAT_LABELS.get(r["category"], r["category"]), "value": r["count"]}
            for r in ticket_cat_counts
        ] or None

        # ---- Alertes ----
        alerts = []
        if pending > 0:
            alerts.append({
                "title": f"{pending} inscription(s) en attente",
                "text": "Des demandes attendent votre validation.",
                "icon": "clock",
                "tone": "warning",
                "url": "/registration-access/registrations/",
            })
        cancelled = Registration.objects.filter(status=Registration.STATUS_CANCELLED).count()
        if cancelled > 0:
            alerts.append({
                "title": f"{cancelled} inscription(s) annulée(s)",
                "text": "Des inscriptions ont été annulées.",
                "icon": "x-circle",
                "tone": "danger",
                "url": "/registration-access/registrations/",
            })

        # ---- Activité récente ----
        recent_regs = (
            Registration.objects
            .select_related("user")
            .order_by("-registration_date")[:8]
        )
        STATUS_ICONS = {
            Registration.STATUS_PENDING: ("clock", "orange"),
            Registration.STATUS_CONFIRMED: ("circle-check", "green"),
            Registration.STATUS_CANCELLED: ("circle-x", "red"),
        }
        activities = []
        for reg in recent_regs:
            icon, tone = STATUS_ICONS.get(reg.status, ("clipboard-list", "blue"))
            activities.append({
                "text": f"Inscription — Événement #{reg.event_id}",
                "meta": f"{reg.user.get_full_name() or reg.user.username} · {STATUS_LABELS.get(reg.status, reg.status)}",
                "icon": icon,
                "tone": tone,
                "when": reg.registration_date,
                "url": f"/registration-access/registrations/{reg.pk}/",
            })

        dashboard = {
            "kpis": kpis,
            "alerts": alerts,
            "activities": activities,
            "charts": {
                "evolution": evolution_data,
                "status": status_data,
                "ticket_categories": ticket_cat_data,
            },
        }

    return render(
        request,
        "registration_access/home.html",
        {
            "module": MODULE,
            "page_title": MODULE["title"],
            "page_intro": MODULE["summary"],
            "is_administrator": is_administrator,
            "access_areas": access_areas,
            "dashboard": dashboard,
        },
    )


ENTITY_VIEWS = {
    "registrations": {
        "list": RegistrationListView,
        "create": RegistrationCreateView,
        "detail": RegistrationDetailView,
        "update": RegistrationUpdateView,
        "delete": RegistrationDeleteView,
    },
    "tickets": {
        "list": TicketListView,
        "create": TicketCreateView,
        "detail": TicketDetailView,
        "update": TicketUpdateView,
        "delete": TicketDeleteView,
    },
    "attendances": {
        "list": AttendanceListView,
        "create": AttendanceCreateView,
        "detail": AttendanceDetailView,
        "update": AttendanceUpdateView,
        "delete": AttendanceDeleteView,
    },
    "access-points": {
        "list": AccessPointListView,
        "create": AccessPointCreateView,
        "detail": AccessPointDetailView,
        "update": AccessPointUpdateView,
        "delete": AccessPointDeleteView,
    },
}


def entity_view(action):
    def dispatch(request, entity, **kwargs):
        from django.http import Http404

        views = ENTITY_VIEWS.get(entity)
        if views is None:
            raise Http404
        return views[action].as_view()(request, **kwargs)

    return dispatch

