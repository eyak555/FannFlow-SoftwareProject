import csv
import io
import logging
import smtplib
from decimal import Decimal

import stripe
from openai import OpenAIError
from django.conf import settings
from django.views.decorators.csrf import csrf_exempt
from django.shortcuts import render
from django.db import transaction
from django.db.models import Count, Exists, F, Min, OuterRef, Q, Subquery, Sum
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.decorators import method_decorator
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
    AnomalyReviewForm,
    AttendanceForm,
    CheckInForm,
    CheckOutForm,
    FreeTicketConfirmationForm,
    ParticipantRegistrationForm,
    RegistrationAssistantForm,
    RegistrationForm,
    StripeCheckoutForm,
    TicketForm,
    validate_event_registration,
)
from .models import (
    AccessPoint,
    Attendance,
    PaymentAttempt,
    Registration,
    Ticket,
    TicketScanAttempt,
)
from .group_views import GroupRegistrationView
from .live_tickets import (
    STEP_SECONDS,
    PresentedCodeError,
    create_live_token,
    create_reserve_tokens,
    is_pdf_token,
    read_pdf_token,
    resolve_presented_code,
    seconds_until_renewal,
)
from .qr_codes import qr_code_data_uri
from .risk_detection import record_ticket_scan_attempt
from .risk_ai import analyze_risk_alert
from .assistant import answer_registration_question
from .presentation import (
    SCAN_REASON_LABELS,
    attach_events,
    duration_label,
    journey,
    latest_passages,
    next_ticket_for,
)
from .ticket_documents import ticket_pdf_response
from .venue_plan import venue_plans
from .services import (
    create_registration_ticket,
    check_in_ticket,
    check_out_attendance,
    check_out_ticket,
    confirm_participant_registration,
    event_registration_count,
    offer_next_waitlisted,
    process_expired_waitlist_offers,
    save_attendance,
    sync_registration_tickets,
    ticket_is_ready_for_qr,
)
from .notifications import send_ticket_confirmation_email
from .stripe_payments import (
    close_group_checkouts,
    convert_tnd_to_usd,
    create_checkout_session,
    payable_group_registrations,
    process_stripe_webhook_event,
    reconcile_completed_checkout_session,
)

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
                | Q(guest_name__icontains=self.search_query)
                | Q(group_name__icontains=self.search_query)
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
                    registration.participant_name,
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
                waiting=Count(
                    "pk",
                    filter=Q(status__in=(
                        Registration.STATUS_WAITLISTED,
                        Registration.STATUS_OFFERED,
                    )),
                ),
            ),
        })
        context["registrations"] = attach_events(context["registrations"])
        return context


class RegistrationDetailView(AdministratorRequiredMixin, DetailView):
    model = Registration
    template_name = "registration_access/registrations/details.html"
    context_object_name = "registration"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        registration = self.object
        attach_events([registration])
        attendances = list(
            Attendance.objects.filter(ticket__registration=registration)
            .select_related("entry_point", "exit_point")
        )
        context["journey"] = journey(registration, attendances)
        return context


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
        if (
            self.object.payment_attempts.exists()
            or self.object.group_payment_attempts.exists()
        ):
            messages.error(
                self.request,
                "Cette inscription possède un historique de paiement qui doit être conservé.",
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
            .select_related("user")
            .prefetch_related("tickets")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        registrations = attach_events(context["registrations"])
        for registration in registrations:
            registration.journey = journey(registration)
        context["registrations"] = registrations
        return context


class ParticipantRegistrationCreateView(LoginRequiredMixin, CreateView):
    model = Registration
    template_name = "registration_access/participants/registration_form.html"
    form_class = ParticipantRegistrationForm
    success_url = reverse_lazy("registration_access:my_registrations")

    def dispatch(self, request, *args, **kwargs):
        # « ?groupe=1 » : même page d'inscription, en version groupe.
        if "groupe" in request.GET:
            return GroupRegistrationView.as_view()(request, *args, **kwargs)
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
                "Votre demande est enregistrée. Confirmez gratuitement votre billet ou poursuivez vers Stripe Checkout en mode test.",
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
            try:
                close_group_checkouts(registration)
            except ValidationError as error:
                messages.error(request, " ".join(error.messages))
                return redirect("registration_access:my_registrations")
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
        self.ticket_amount = sum(ticket.price for ticket in self.tickets)
        self.group_tickets = list(
            Ticket.objects.filter(
                registration__in=payable_group_registrations(self.registration)
            ).select_related("registration", "registration__user").order_by("pk")
        )
        # Le choix n'a de sens qu'avec au moins deux billets à payer.
        self.can_pay_group = len(self.group_tickets) > 1
        self.pay_group = self.can_pay_group and request.GET.get("groupe") == "1"
        if self.pay_group:
            self.tickets = self.group_tickets
        self.total_amount = sum(
            (ticket.price for ticket in self.tickets),
            Decimal("0.00"),
        )
        self.payment_required = self.total_amount > Decimal("0.00")
        self.charge_amount = None
        self.exchange_rate = None
        self.conversion_errors = []
        if self.payment_required:
            try:
                self.charge_amount, self.exchange_rate = convert_tnd_to_usd(
                    self.total_amount
                )
            except ValidationError as error:
                self.conversion_errors = error.messages
        return super().dispatch(request, *args, **kwargs)

    def get_form_class(self):
        if self.payment_required:
            return StripeCheckoutForm
        return FreeTicketConfirmationForm

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            registration=self.registration,
            tickets=self.tickets,
            total_amount=self.total_amount,
            charge_amount=self.charge_amount,
            exchange_rate=self.exchange_rate,
            conversion_errors=self.conversion_errors,
            payment_required=self.payment_required,
            stripe_test_configured=settings.STRIPE_SECRET_KEY.startswith("sk_test_"),
            stripe_currency_configured=settings.STRIPE_CURRENCY.lower() == "usd",
            waitlist_offer_expires_at=self.registration.waitlist_offer_expires_at,
            can_pay_group=self.can_pay_group,
            pay_group=self.pay_group,
            group_count=len(self.group_tickets),
            group_amount=sum(ticket.price for ticket in self.group_tickets),
            ticket_amount=self.ticket_amount,
            event=Event.objects.filter(pk=self.registration.event_id).first(),
        )
        return context

    def form_valid(self, form):
        if self.payment_required:
            success_url = (
                f"{self.request.build_absolute_uri(reverse('registration_access:payment_result'))}"
                "?session_id={CHECKOUT_SESSION_ID}"
            )
            cancel_url = self.request.build_absolute_uri(
                reverse(
                    "registration_access:payment_cancel",
                    kwargs={"pk": self.registration.pk},
                )
            ) + ("?groupe=1" if self.pay_group else "")
            try:
                _attempt, checkout_url = create_checkout_session(
                    self.registration.pk,
                    self.request.user,
                    success_url=success_url,
                    cancel_url=cancel_url,
                    group=self.pay_group,
                )
            except ValidationError as error:
                form.add_error(None, error)
                return self.form_invalid(form)
            if checkout_url is None:
                messages.success(
                    self.request,
                    "Votre paiement est confirmé. Votre billet est activé.",
                )
                return redirect("registration_access:my_tickets")
            return redirect(checkout_url)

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
                    "Votre paiement est confirmé. Votre billet est activé.",
                )
            else:
                messages.success(self.request, "Votre billet gratuit est confirmé.")
            _send_confirmation_email(self.request, registration.pk)
        return redirect("registration_access:my_tickets")


class RegistrationAssistantView(LoginRequiredMixin, FormView):
    template_name = "registration_access/participants/assistant.html"
    form_class = RegistrationAssistantForm

    def form_valid(self, form):
        try:
            self.answer = answer_registration_question(
                form.cleaned_data["topic"],
            )
        except ValidationError as error:
            form.add_error(None, error)
            return self.form_invalid(form)
        except OpenAIError:
            logger.exception("The registration assistant request failed.")
            form.add_error(
                None,
                "L’assistant IA est temporairement indisponible. Réessaie plus tard.",
            )
            return self.form_invalid(form)
        return self.render_to_response(self.get_context_data(form=form))

    def get_success_url(self):
        return reverse_lazy("registration_access:assistant")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["answer"] = getattr(self, "answer", "")
        context["assistant_ai_enabled"] = (
            bool(settings.OPENROUTER_API_KEY)
            and settings.OPENROUTER_MODEL.endswith(":free")
        )
        return context


class StripePaymentResultView(LoginRequiredMixin, TemplateView):
    template_name = "registration_access/participants/payment_result.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        session_id = self.request.GET.get("session_id", "").strip()
        attempt = get_object_or_404(
            PaymentAttempt.objects.select_related("registration"),
            checkout_session_id=session_id,
            registration__user=self.request.user,
        )
        context["verification_error"] = ""
        if attempt.status == PaymentAttempt.STATUS_PENDING:
            try:
                attempt, _processed = reconcile_completed_checkout_session(attempt)
            except ValidationError as error:
                context["verification_error"] = " ".join(error.messages)
        context["attempt"] = attempt
        context["group_count"] = attempt.group_registrations.count()
        context["group_name"] = attempt.registration.group_name
        return context


class StripePaymentCancelView(LoginRequiredMixin, TemplateView):
    template_name = "registration_access/participants/payment_cancel.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["registration"] = get_object_or_404(
            Registration,
            pk=self.kwargs["pk"],
            user=self.request.user,
        )
        return context


@method_decorator(csrf_exempt, name="dispatch")
class StripeWebhookView(View):
    http_method_names = ["post"]

    def post(self, request, *args, **kwargs):
        webhook_secret = settings.STRIPE_WEBHOOK_SECRET
        if not webhook_secret:
            logger.error("Stripe webhook secret is not configured.")
            return HttpResponse("Webhook unavailable.", status=503)

        signature = request.headers.get("Stripe-Signature", "")
        try:
            event = stripe.Webhook.construct_event(
                request.body,
                signature,
                webhook_secret,
            )
        except ValueError:
            logger.warning("Stripe webhook received an invalid payload.")
            return HttpResponse("Invalid payload.", status=400)
        except stripe.SignatureVerificationError:
            logger.warning("Stripe webhook signature verification failed.")
            return HttpResponse("Invalid signature.", status=400)

        try:
            process_stripe_webhook_event(event)
        except ValidationError:
            logger.exception("Stripe webhook event could not be matched locally.")
            return HttpResponse("Event could not be processed.", status=400)
        return HttpResponse("Webhook received.", status=200)


class ParticipantTicketListView(LoginRequiredMixin, PaginationOptionsMixin, ListView):
    model = Ticket
    template_name = "registration_access/participants/tickets.html"
    context_object_name = "tickets"

    def get_queryset(self):
        process_expired_waitlist_offers()
        queryset = Ticket.objects.filter(
            registration__user=self.request.user
        ).select_related("registration", "registration__user")
        self.selected_group = self.request.GET.get("groupe", "").strip()
        if self.selected_group:
            queryset = queryset.filter(registration__group_name=self.selected_group)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        tickets = list(context["tickets"])
        events = Event.objects.select_related("venue").in_bulk(
            {ticket.registration.event_id for ticket in tickets}
        )
        for ticket in tickets:
            ticket.event = events.get(ticket.registration.event_id)
        context["tickets"] = tickets
        context["selected_group"] = self.selected_group
        context["groups_to_pay"] = self._groups_to_pay()
        return context


    def _groups_to_pay(self):
        groups = Ticket.objects.filter(
            registration__user=self.request.user,
            registration__status=Registration.STATUS_PENDING,
            registration__payment_status=Registration.PAYMENT_PENDING,
            status=Ticket.STATUS_PENDING,
            price__gt=0,
        ).exclude(registration__group_name="")
        if self.selected_group:
            groups = groups.filter(registration__group_name=self.selected_group)
        return (
            groups.values("registration__event_id", "registration__group_name")
            .annotate(count=Count("pk"), total=Sum("price"), first=Min("registration_id"))
            .filter(count__gt=1)
            .order_by("first")
        )


def _live_ticket_state(ticket):
    """État affiché sur le billet : prêt, sur place, ou raison de l'attente."""
    if ticket_is_ready_for_qr(ticket):
        return "ready"
    if ticket.status in (Ticket.STATUS_CANCELLED, Ticket.STATUS_REFUND):
        return "invalid"
    if ticket.attendances.filter(
        check_in__isnull=False,
        check_out__isnull=True,
    ).exists():
        return "inside"
    return "pending"


class LiveTicketMixin:
    """Fiche billet dont le QR se renouvelle ; « ?live=1 » renvoie le code courant."""

    template_name = "registration_access/tickets/details.html"
    context_object_name = "ticket"

    def _live_data(self):
        state = _live_ticket_state(self.object)
        data = {"state": state, "step": STEP_SECONDS}
        # Le code sert aussi à scanner la sortie.
        if state in ("ready", "inside"):
            data["qr"] = qr_code_data_uri(create_live_token(self.object))
            if "reserve" in self.request.GET:
                data["reserve"] = [
                    qr_code_data_uri(token)
                    for token in create_reserve_tokens(self.object)
                ]
            data["expires_in"] = seconds_until_renewal()
        return data

    def get(self, request, *args, **kwargs):
        if "live" not in request.GET:
            response = super().get(request, *args, **kwargs)
            response["Cache-Control"] = "no-store"
            return response
        self.object = self.get_object()
        response = JsonResponse(self._live_data())
        response["Cache-Control"] = "no-store"
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        live = self._live_data()
        registration = self.object.registration
        siblings = []
        if registration.group_name:
            siblings = list(
                Ticket.objects.filter(
                    registration__user_id=registration.user_id,
                    registration__event_id=registration.event_id,
                    registration__group_name=registration.group_name,
                )
                .order_by("pk")
                .values_list("pk", flat=True)
            )
        position = siblings.index(self.object.pk) if self.object.pk in siblings else 0
        context.update({
            "live": live,
            "qr_code_image": live.get("qr"),
            "event": Event.objects.select_related("venue")
            .filter(pk=registration.event_id)
            .first(),
            "is_owner": registration.user_id == self.request.user.pk,
            "group_position": position + 1,
            "group_total": len(siblings),
            "previous_ticket": siblings[position - 1] if position > 0 else None,
            "next_ticket": (
                siblings[position + 1] if position + 1 < len(siblings) else None
            ),
        })
        return context


class ParticipantTicketDetailView(LiveTicketMixin, LoginRequiredMixin, DetailView):
    model = Ticket
    template_name = "registration_access/tickets/details.html"
    context_object_name = "ticket"

    def get_queryset(self):
        return Ticket.objects.filter(registration__user=self.request.user).select_related(
            "registration",
            "registration__user",
        )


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
                | Q(registration__guest_name__icontains=self.search_query)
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
        attach_events([ticket.registration for ticket in context["tickets"]])
        return context


class TicketDetailView(LiveTicketMixin, AdministratorRequiredMixin, DetailView):
    model = Ticket
    template_name = "registration_access/tickets/details.html"
    context_object_name = "ticket"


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
        registration = ticket.registration
        if "groupe" in request.GET and registration.group_name:
            group = self.get_queryset().filter(
                registration__user_id=registration.user_id,
                registration__event_id=registration.event_id,
                registration__group_name=registration.group_name,
            ).order_by("pk")
            return ticket_pdf_response(*filter(ticket_is_ready_for_qr, group))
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
        "entry_point",
        "entry_point__event__venue",
        "exit_point",
        "exit_point__event__venue",
    )

    def get_queryset(self):
        queryset = super().get_queryset()
        self.search_query = self.request.GET.get("q", "").strip()
        self.selected_state = self.request.GET.get("state", "")
        self.selected_event = self.request.GET.get("event", "").strip()

        if self.search_query:
            search_filter = (
                Q(entry_point__name__icontains=self.search_query)
                | Q(exit_point__name__icontains=self.search_query)
                | Q(entry_point__event__title__icontains=self.search_query)
                | Q(entry_point__event__venue__address__icontains=self.search_query)
                | Q(entry_point__event__venue__city__icontains=self.search_query)
                | Q(ticket__code__icontains=self.search_query)
                | Q(ticket__registration__user__first_name__icontains=self.search_query)
                | Q(ticket__registration__user__last_name__icontains=self.search_query)
                | Q(ticket__registration__user__email__icontains=self.search_query)
                | Q(ticket__registration__guest_name__icontains=self.search_query)
            )
            queryset = queryset.filter(search_filter)

        if self.selected_event.isdecimal():
            queryset = queryset.filter(
                ticket__registration__event_id=int(self.selected_event)
            )
        elif self.selected_event:
            self.selected_event = ""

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
                "Lieu de l’événement",
                "Point d’entrée",
                "Lieu d’entrée",
                "Point de sortie",
                "Lieu de sortie",
                "Entrée",
                "Sortie",
                "État",
            ),
            (
                (
                    attendance.ticket.code,
                    attendance.ticket.registration.participant_name,
                    attendance.ticket.registration.user.email,
                    attendance.entry_point.event.title,
                    attendance.entry_point.site_location,
                    attendance.entry_point.name,
                    attendance.entry_point.location,
                    attendance.exit_point.name if attendance.exit_point else "",
                    attendance.exit_point.location if attendance.exit_point else "",
                    attendance.check_in.isoformat() if attendance.check_in else "",
                    attendance.check_out.isoformat() if attendance.check_out else "",
                    attendance_state(attendance),
                )
                for attendance in queryset
            ),
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        attendance_stats = Attendance.objects.all()
        if self.selected_event:
            attendance_stats = attendance_stats.filter(
                ticket__registration__event_id=int(self.selected_event)
            )
        context.update({
            "search_query": self.search_query,
            "selected_state": self.selected_state,
            "selected_event": self.selected_event,
            "events": Event.objects.filter(
                pk__in=Registration.objects.values("event_id").distinct()
            ).order_by("start_date", "title"),
            "attendance_stats": attendance_stats.aggregate(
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
        for attendance in context["attendances"]:
            attendance.duration = duration_label(attendance.check_in, attendance.check_out)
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
                came=Count("ticket", distinct=True),
            )
        }
        expected = dict(
            Registration.objects.filter(status=Registration.STATUS_CONFIRMED)
            .values_list("event_id")
            .annotate(Count("pk"))
        )
        events = list(Event.objects.order_by("start_date", "title"))
        event_ids = {event.pk for event in events}
        report_rows = [
            {
                "event_id": event.pk,
                "event_title": event.title,
                "start_date": event.start_date,
                **attendance_totals.pop(
                    event.pk,
                    {"entered": 0, "exited": 0, "on_site": 0, "came": 0},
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
        for row in report_rows:
            row["expected"] = expected.get(row["event_id"], 0)
            row["rate"] = min(
                round(100 * row["came"] / row["expected"]) if row["expected"] else 0, 100
            )
        # Les événements avec du passage d'abord, l'ordre des dates ensuite.
        report_rows.sort(key=lambda row: not row["entered"])
        context.update({
            "report_rows": report_rows,
            "report_totals": {
                "entered": sum(row["entered"] for row in report_rows),
                "exited": sum(row["exited"] for row in report_rows),
                "on_site": sum(row["on_site"] for row in report_rows),
            },
        })
        return context


class AnomalyDashboardView(AdministratorRequiredMixin, TemplateView):
    template_name = "registration_access/anomalies/list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["analysis_feedback"] = self.request.session.pop(
            "anomaly_analysis_feedback",
            None,
        )
        context["scan_alerts"] = (
            TicketScanAttempt.objects.filter(anomaly_score__gte=50)
            .select_related(
                "ticket__registration__user",
                "entry_point",
                "operator",
                "reviewed_by",
            )[:100]
        )
        context["payment_alerts"] = (
            PaymentAttempt.objects.filter(anomaly_score__gte=50)
            .select_related("registration__user", "reviewed_by")[:100]
        )
        for alert in context["scan_alerts"]:
            alert.title = SCAN_REASON_LABELS.get(alert.reason, alert.get_outcome_display())
        attach_events([alert.registration for alert in context["payment_alerts"]])
        alerts = [*context["scan_alerts"], *context["payment_alerts"]]
        context["alert_stats"] = {
            "open": sum(alert.review_status == "open" for alert in alerts),
            "urgent": sum(
                alert.review_status == "open" and alert.anomaly_score >= 80
                for alert in alerts
            ),
            "confirmed": sum(alert.review_status == "confirmed" for alert in alerts),
            "dismissed": sum(alert.review_status == "dismissed" for alert in alerts),
        }
        return context


class AnomalyAiAnalysisView(AdministratorRequiredMixin, View):
    def post(self, request, source, pk):
        model = {
            "scan": TicketScanAttempt,
            "payment": PaymentAttempt,
        }.get(source)
        if model is None:
            raise Http404

        alert = get_object_or_404(model, pk=pk, anomaly_score__gte=50)
        feedback_level = "success"
        feedback_message = "L’évaluation est enregistrée. La décision finale reste humaine."
        try:
            assessment = analyze_risk_alert(source, alert)
        except ValidationError as error:
            feedback_level = "error"
            feedback_message = " ".join(error.messages)
        except OpenAIError:
            logger.exception(
                "OpenRouter risk analysis failed for %s alert %s.",
                source,
                pk,
            )
            feedback_level = "error"
            feedback_message = (
                "L’évaluation n’a pas pu être produite. Le signal reste à examiner."
            )
        else:
            alert.ai_score = assessment["score"]
            alert.ai_summary = assessment["summary"]
            alert.ai_model = settings.OPENROUTER_MODEL
            alert.ai_analyzed_at = timezone.now()
            alert.save(
                update_fields=(
                    "ai_score",
                    "ai_summary",
                    "ai_model",
                    "ai_analyzed_at",
                )
            )
        if request.headers.get("Accept") == "application/json":
            return JsonResponse({
                "ok": feedback_level == "success",
                "score": alert.ai_score if feedback_level == "success" else None,
                "message": (
                    alert.ai_summary
                    if feedback_level == "success"
                    else feedback_message
                ),
            })
        request.session["anomaly_analysis_feedback"] = {
            "source": source,
            "pk": alert.pk,
            "level": feedback_level,
            "message": feedback_message,
        }
        return redirect(
            f"{reverse('registration_access:anomalies')}#anomaly-{source}-{alert.pk}"
        )


class AnomalyReviewView(AdministratorRequiredMixin, View):
    def post(self, request, source, pk):
        form = AnomalyReviewForm(request.POST)
        if not form.is_valid():
            messages.error(request, "Choisissez un résultat de vérification valide.")
            return redirect("registration_access:anomalies")

        model = {
            "scan": TicketScanAttempt,
            "payment": PaymentAttempt,
        }.get(source)
        if model is None:
            raise Http404

        alert = get_object_or_404(model, pk=pk, anomaly_score__gte=50)
        alert.review_status = form.cleaned_data["review_status"]
        alert.reviewed_by = request.user
        alert.reviewed_at = timezone.now()
        alert.save(
            update_fields=("review_status", "reviewed_by", "reviewed_at")
        )
        messages.success(
            request,
            "La décision de vérification est enregistrée. Aucun participant n’est bloqué automatiquement par cette alerte.",
        )
        return redirect("registration_access:anomalies")


class AttendanceDetailView(AdministratorRequiredMixin, DetailView):
    model = Attendance
    template_name = "registration_access/attendances/details.html"
    context_object_name = "attendance"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        attendance = self.object
        attendance.duration = duration_label(attendance.check_in, attendance.check_out)
        attach_events([attendance.ticket.registration])
        return context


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
    """Porte connectée : caméra (réponse JSON) ou saisie manuelle (formulaire)."""

    template_name = "registration_access/attendances/check_in.html"
    form_class = CheckInForm
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "attendances"})

    @property
    def from_camera(self):
        return self.request.POST.get("source") == "camera"

    def form_valid(self, form):
        if form.is_exit:
            return self._check_out(form)
        presented = form.cleaned_data["code"]
        entry_point = form.cleaned_data["entry_point"]
        code = presented
        try:
            if self.from_camera and is_pdf_token(presented):
                code = read_pdf_token(presented)
                if self.request.POST.get("identity_refused"):
                    raise PresentedCodeError(
                        "La personne présente ne correspond pas au nom du billet.",
                        code="identity_mismatch",
                        ticket_code=code,
                    )
                if not form.cleaned_data["identity_checked"]:
                    return self._identity_json(code, entry_point)
            code = resolve_presented_code(
                presented,
                from_camera=self.from_camera,
                identity_checked=form.cleaned_data["identity_checked"],
            )
            attendance = check_in_ticket(
                code,
                entry_point,
                operator=self.request.user,
            )
        except ValidationError as error:
            reason, detail = _refusal_reason(error)
            if reason == "identity_required":
                form.add_error("identity_checked", error.messages[0])
                return self.form_invalid(form)
            code = getattr(error, "ticket_code", "") or code
            scan = record_ticket_scan_attempt(
                code,
                TicketScanAttempt.OUTCOME_REJECTED,
                reason,
                entry_point=entry_point,
                operator=self.request.user,
                detail=detail,
            )
            if self.from_camera:
                return self._refused_json(scan, error)
            # Un refus lié au QR n'est rattaché à aucun champ du formulaire.
            form.add_error(None, error.messages)
            return self.form_invalid(form)

        registration = attendance.ticket.registration
        if self.from_camera:
            return JsonResponse({
                "accepted": True,
                "name": registration.participant_name,
                "category": attendance.ticket.get_category_display(),
                "vip": attendance.ticket.category == Ticket.CATEGORY_VIP,
                "group": registration.group_name,
                "ticket": attendance.ticket.code,
                "on_site": self._on_site(entry_point),
            })
        messages.success(
            self.request,
            f"Entrée enregistrée pour {registration.participant_name}.",
        )
        return HttpResponseRedirect(
            reverse_lazy(
                "registration_access:entity_detail",
                kwargs={"entity": "attendances", "pk": attendance.pk},
            )
        )

    def _check_out(self, form):
        """Sortie : pas de contrôle d'identité, la personne quitte les lieux."""
        presented = form.cleaned_data["code"]
        point = form.cleaned_data["entry_point"]
        code = presented
        try:
            code = resolve_presented_code(
                presented, from_camera=self.from_camera, identity_checked=True
            )
            attendance = check_out_ticket(code, point, operator=self.request.user)
        except ValidationError as error:
            reason, detail = _refusal_reason(error)
            scan = record_ticket_scan_attempt(
                getattr(error, "ticket_code", "") or code,
                TicketScanAttempt.OUTCOME_REJECTED,
                reason,
                entry_point=point,
                operator=self.request.user,
                detail=detail,
            )
            if self.from_camera:
                return self._refused_json(scan, error)
            form.add_error(None, error.messages)
            return self.form_invalid(form)

        registration = attendance.ticket.registration
        if self.from_camera:
            minutes = int((attendance.check_out - attendance.check_in).total_seconds() // 60)
            return JsonResponse({
                "accepted": True,
                "exit": True,
                "name": registration.participant_name,
                "group": registration.group_name,
                "ticket": attendance.ticket.code,
                "duration": (
                    f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else f"{minutes} min"
                ),
                "on_site": self._on_site(point),
            })
        messages.success(
            self.request, f"Sortie enregistrée pour {registration.participant_name}."
        )
        return redirect(
            "registration_access:entity_detail", entity="attendances", pk=attendance.pk
        )

    @staticmethod
    def _on_site(point):
        return Attendance.objects.filter(
            entry_point__event_id=point.event_id,
            check_in__isnull=False,
            check_out__isnull=True,
        ).count()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["venue_plans"] = venue_plans()
        return context

    def form_invalid(self, form):
        if self.from_camera:
            return JsonResponse(
                {
                    "accepted": False,
                    "reason": "form",
                    "title": "Porte non configurée",
                    "message": " ".join(
                        message
                        for errors in form.errors.values()
                        for message in errors
                    ),
                },
                status=400,
            )
        return super().form_invalid(form)

    def _identity_json(self, code, entry_point):
        """Billet PDF valable : l'équipe contrôle l'identité avant l'entrée."""
        with transaction.atomic():
            # Mêmes contrôles que l'entrée réelle, puis tout est annulé.
            ticket = check_in_ticket(code, entry_point, operator=self.request.user).ticket
            transaction.set_rollback(True)
        return JsonResponse({
            "verify": True,
            "name": ticket.registration.participant_name,
            "vip": ticket.category == Ticket.CATEGORY_VIP,
            "group": ticket.registration.group_name,
            "ticket": ticket.code,
        })

    def _refused_json(self, scan, error):
        data = {
            "accepted": False,
            "reason": scan.reason,
            "title": SCAN_REASON_LABELS.get(scan.reason, "Entrée refusée"),
            "message": " ".join(error.messages),
            "ticket": scan.ticket.code if scan.ticket else "",
        }
        if scan.anomaly_score >= 50:
            data["analysis_url"] = reverse(
                "registration_access:anomaly_ai_analysis",
                args=["scan", scan.pk],
            )
            data["alert_url"] = (
                f"{reverse('registration_access:anomalies')}#anomaly-scan-{scan.pk}"
            )
        return JsonResponse(data)


def _refusal_reason(error):
    """Code et détail d'un refus, y compris quand l'erreur vise un champ."""
    if isinstance(error, PresentedCodeError):
        return error.code, error.detail
    if hasattr(error, "error_dict"):
        for errors in error.error_dict.values():
            for item in errors:
                if item.code:
                    return item.code, ""
    return getattr(error, "code", None) or "validation_rejected", ""


class AttendanceCheckOutView(AdministratorRequiredMixin, View):
    template_name = "registration_access/attendances/check_out.html"

    def get_attendance(self, pk):
        return get_object_or_404(
            Attendance.objects.select_related(
                "ticket__registration",
                "entry_point",
            ),
            pk=pk,
            check_in__isnull=False,
            check_out__isnull=True,
        )

    def render_form(self, request, attendance, form, status=200):
        return render(
            request,
            self.template_name,
            {
                "attendance": attendance,
                "form": form,
                "duration": duration_label(attendance.check_in),
            },
            status=status,
        )

    def get(self, request, pk):
        attendance = self.get_attendance(pk)
        form = CheckOutForm(
            event_id=attendance.ticket.registration.event_id,
        )
        return self.render_form(request, attendance, form)

    def post(self, request, pk):
        attendance = self.get_attendance(pk)
        form = CheckOutForm(
            request.POST,
            event_id=attendance.ticket.registration.event_id,
        )
        if not form.is_valid():
            return self.render_form(request, attendance, form, status=400)
        try:
            attendance = check_out_attendance(
                pk,
                form.cleaned_data["exit_point"],
            )
        except ValidationError as error:
            form.add_error(None, error)
            return self.render_form(request, attendance, form, status=400)
        messages.success(
            request,
            f"Sortie enregistrée pour {attendance.ticket.registration.participant_name}.",
        )
        return redirect(
            "registration_access:entity_detail",
            entity="attendances",
            pk=attendance.pk,
        )


class AccessPointListView(RegistrationAccessListView):
    model = AccessPoint
    template_name = "registration_access/access_points/list.html"
    context_object_name = "access_points"

    def get(self, request, *args, **kwargs):
        # Le plan en 3D se met à jour tout seul.
        if "plan" in request.GET:
            return JsonResponse({"plans": venue_plans()})
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        queryset = super().get_queryset().annotate(
            active_visit_count=Count(
                "entry_attendances",
                filter=Q(
                    entry_attendances__check_in__isnull=False,
                    entry_attendances__check_out__isnull=True,
                ),
            ),
        ).select_related("event__venue").order_by("pk")
        self.search_query = self.request.GET.get("q", "").strip()
        if self.search_query:
            search_filter = (
                Q(name__icontains=self.search_query)
                | Q(location__icontains=self.search_query)
                | Q(event__title__icontains=self.search_query)
                | Q(event__location__icontains=self.search_query)
                | Q(event__venue__address__icontains=self.search_query)
                | Q(event__venue__city__icontains=self.search_query)
            )
            if self.search_query.isdecimal():
                search_filter |= Q(event_id=int(self.search_query))
            queryset = queryset.filter(search_filter)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            "search_query": self.search_query,
            "venue_plans": venue_plans(),
            "access_point_stats": AccessPoint.objects.aggregate(
                # distinct : la jointure avec les présences répète les portes.
                total=Count("pk", distinct=True),
                entry_only=Count(
                    "pk",
                    distinct=True,
                    filter=Q(direction=AccessPoint.DIRECTION_ENTRY),
                ),
                exit_only=Count(
                    "pk",
                    distinct=True,
                    filter=Q(direction=AccessPoint.DIRECTION_EXIT),
                ),
                on_site=Count(
                    "entry_attendances",
                    filter=Q(
                        entry_attendances__check_in__isnull=False,
                        entry_attendances__check_out__isnull=True,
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
        context = super().get_context_data(**kwargs)
        context["active_visits"] = self.object.active_visits
        context["venue_plans"] = venue_plans([self.object.event_id])
        return context


class AccessPointPlanMixin:
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["venue_plans"] = venue_plans()
        return context


class AccessPointCreateView(AccessPointPlanMixin, AdministratorRequiredMixin, CreateView):
    model = AccessPoint
    template_name = "registration_access/access_points/forms.html"
    form_class = AccessPointForm
    success_url = reverse_lazy("registration_access:entity_list", kwargs={"entity": "access-points"})


class AccessPointUpdateView(AccessPointPlanMixin, AdministratorRequiredMixin, UpdateView):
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
        if (
            self.object.entry_attendances.exists()
            or self.object.exit_attendances.exists()
        ):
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
                "url": reverse("registration_access:entity_list", args=["registrations"]),
            },
            {
                "label": "En attente",
                "value": pending,
                "hint": "À traiter",
                "icon": "clock",
                "tone": "orange",
                "url": reverse("registration_access:entity_list", args=["registrations"]),
            },
            {
                "label": "Billets émis",
                "value": total_tickets,
                "hint": f"{used_tickets} utilisé(s)",
                "icon": "ticket",
                "tone": "teal",
                "url": reverse("registration_access:entity_list", args=["tickets"]),
            },
            {
                "label": "Présences",
                "value": total_attendances,
                "hint": f"{total_access_points} point(s) d'accès",
                "icon": "users",
                "tone": "green",
                "url": reverse("registration_access:entity_list", args=["attendances"]),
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
            Registration.STATUS_WAITLISTED: "Liste d’attente",
            Registration.STATUS_OFFERED: "Place proposée",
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
                "url": reverse("registration_access:entity_list", args=["registrations"]),
            })
        cancelled = Registration.objects.filter(status=Registration.STATUS_CANCELLED).count()
        if cancelled > 0:
            alerts.append({
                "title": f"{cancelled} inscription(s) annulée(s)",
                "text": "Des inscriptions ont été annulées.",
                "icon": "x-circle",
                "tone": "danger",
                "url": reverse("registration_access:entity_list", args=["registrations"]),
            })

        # ---- Activité récente ----
        recent_regs = attach_events(
            Registration.objects
            .select_related("user")
            .order_by("-registration_date")[:6]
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
                "text": reg.participant_name,
                "meta": f"{reg.event_title} · {reg.get_status_display()}",
                "icon": icon,
                "tone": tone,
                "when": reg.registration_date,
                "url": reverse("registration_access:entity_detail", args=["registrations", reg.pk]),
            })

        dashboard = {
            "kpis": kpis,
            "alerts": alerts,
            "activities": activities,
            "passages": latest_passages(),
            "on_site": Attendance.objects.filter(
                check_in__isnull=False, check_out__isnull=True
            ).count(),
            "open_alerts": TicketScanAttempt.objects.filter(
                anomaly_score__gte=50, review_status="open"
            ).count(),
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
            "next_ticket": (
                next_ticket_for(request.user) if request.user.is_authenticated else None
            ),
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

