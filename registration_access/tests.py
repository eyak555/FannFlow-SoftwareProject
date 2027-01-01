from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
import base64
import csv
import io
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

from events_program.models import Event
from resources_operations.models import Venue

from .models import (
    AccessPoint,
    Attendance,
    PaymentAttempt,
    Registration,
    StripeWebhookEvent,
    Ticket,
    TicketScanAttempt,
)
from .risk_detection import record_ticket_scan_attempt
from .services import check_in_ticket, process_expired_waitlist_offers
from .stripe_payments import convert_tnd_to_usd, process_stripe_webhook_event


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class RegistrationAccessCrudTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = get_user_model().objects.create_user(
            email="participant@example.test",
            first_name="Ada",
            last_name="Participant",
            password="test-password",
        )
        self.admin = user_model.objects.create_superuser(
            email="admin@example.test",
            first_name="Admin",
            last_name="FannFlow",
            password="admin-password",
        )
        self.client.force_login(self.admin)
        self.event = self.make_event(pk=12, title="Festival FannFlow")
        self.registration = Registration.objects.create(
            user=self.user,
            event_id=12,
            status=Registration.STATUS_CONFIRMED,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
            payment_status=Registration.PAYMENT_PAID,
        )
        self.ticket = Ticket.objects.create(
            registration=self.registration,
            price="25.00",
        )
        self.access_point = AccessPoint.objects.create(
            event_id=12,
            name="Entrée principale",
            location="Hall Nord",
        )
        self.attendance = Attendance.objects.create(
            ticket=self.ticket,
            entry_point=self.access_point,
        )

    def make_event(
        self,
        pk=None,
        title="Festival de test",
        ticket_price=Decimal("25.00"),
        vip_ticket_price=Decimal("40.00"),
    ):
        now = timezone.now()
        return Event.objects.create(
            pk=pk,
            title=title,
            description="Un événement de test.",
            event_type=Event.EventType.FESTIVAL,
            start_date=now + timedelta(days=5),
            end_date=now + timedelta(days=6),
            registration_deadline=now + timedelta(days=4),
            capacity=100,
            ticket_price=ticket_price,
            vip_ticket_price=vip_ticket_price,
            location="Tunis",
            status=Event.Status.PUBLISHED,
        )

    def test_registration_access_homepage_uses_admin_dashboard_template(self):
        response = self.client.get(reverse("registration_access:home"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(
            response,
            "registration_access/home.html",
        )
        self.assertContains(response, "Tableau de bord")
        self.assertContains(response, "Centre de vigilance")
        self.assertContains(response, "Consulter les signalements")
        self.assertContains(response, "Inscriptions")
        self.assertContains(response, "Points d’accès")

    def test_module_navigation_has_simple_previous_page_arrow(self):
        tickets_url = reverse(
            "registration_access:entity_list",
            args=["tickets"],
        )
        response = self.client.get(tickets_url)
        self.assertContains(response, 'aria-label="Retour à la page précédente"')
        self.assertContains(response, 'class="access-page-navigation__back"')
        self.assertContains(response, 'href="/registration/"')
        self.assertNotContains(response, 'class="access-page-navigation__steps"')

    def test_registration_form_shows_server_side_errors_next_to_invalid_fields(self):
        create_url = reverse(
            "registration_access:entity_create",
            args=["registrations"],
        )
        response = self.client.post(
            create_url,
            {
                "user": self.user.pk,
                "event_id": "",
                "status": Registration.STATUS_PENDING,
                "ticket_type": Registration.TICKET_TYPE_STANDARD,
                "payment_status": Registration.PAYMENT_PENDING,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "novalidate")
        self.assertContains(
            response,
            "Veuillez saisir le numéro de l’événement.",
        )
        self.assertContains(response, 'aria-invalid="true"')

    def test_registration_type_is_a_choice_and_ticket_code_is_generated(self):
        registration_form_response = self.client.get(
            reverse("registration_access:entity_create", args=["registrations"])
        )
        self.assertContains(registration_form_response, 'name="ticket_type"')
        self.assertContains(registration_form_response, 'value="standard"')
        self.assertContains(registration_form_response, 'value="vip"')
        self.assertNotContains(registration_form_response, 'value="group"')

        self.assertEqual(self.ticket.code, f"FF-{self.ticket.pk:06d}")
        second_ticket = Ticket.objects.create(
            registration=self.registration,
            price="15.00",
        )
        self.assertGreater(second_ticket.pk, self.ticket.pk)
        self.assertEqual(second_ticket.code, f"FF-{second_ticket.pk:06d}")

        ticket_form_response = self.client.get(
            reverse("registration_access:entity_create", args=["tickets"])
        )
        self.assertNotContains(ticket_form_response, 'name="code"')
        self.assertNotContains(ticket_form_response, "attribué automatiquement")

        update_response = self.client.get(
            reverse(
                "registration_access:entity_update",
                args=["tickets", self.ticket.pk],
            )
        )
        self.assertContains(update_response, self.ticket.code)

    def test_ticket_category_tracks_registration_type_changes(self):
        response = self.client.post(
            reverse(
                "registration_access:entity_update",
                args=["registrations", self.registration.pk],
            ),
            {
                "user": self.user.pk,
                "event_id": 12,
                "status": Registration.STATUS_CONFIRMED,
                "ticket_type": Registration.TICKET_TYPE_VIP,
                "payment_status": Registration.PAYMENT_PAID,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.category, Ticket.CATEGORY_VIP)

    def test_lists_and_details_use_model_templates(self):
        pages = [
            ("registrations", self.registration.pk),
            ("tickets", self.ticket.pk),
            ("attendances", self.attendance.pk),
            ("access-points", self.access_point.pk),
        ]
        for entity, pk in pages:
            with self.subTest(entity=entity):
                list_url = reverse(
                    "registration_access:entity_list",
                    args=[entity],
                )
                detail_url = reverse(
                    "registration_access:entity_detail",
                    args=[entity, pk],
                )
                self.assertEqual(self.client.get(list_url).status_code, 200)
                detail_response = self.client.get(detail_url)
                self.assertEqual(detail_response.status_code, 200)
                self.assertContains(
                    detail_response,
                    "data-live-ticket" if entity == "tickets" else "detail-grid",
                )
                self.assertContains(
                    detail_response,
                    "pass__fact" if entity == "tickets" else "detail-item",
                )

    def test_registration_search_status_and_payment_filters(self):
        confirmed = Registration.objects.create(
            user=self.user,
            event_id=13,
            status=Registration.STATUS_CONFIRMED,
            ticket_type=Registration.TICKET_TYPE_VIP,
            payment_status=Registration.PAYMENT_PAID,
        )
        response = self.client.get(
            reverse("registration_access:entity_list", args=["registrations"]),
            {"q": "13", "status": Registration.STATUS_CONFIRMED, "payment": Registration.PAYMENT_PAID},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["registrations"]), [confirmed])
        self.assertEqual(response.context["registration_stats"]["total"], 2)
        self.assertContains(response, "status-pill--success")
        self.assertContains(response, "Filtres actifs")
        self.assertContains(
            response,
            "?q=13&amp;status=confirmed&amp;payment=paid&amp;export=csv",
        )

    def test_registration_list_sorts_by_date_name_and_status_in_both_directions(self):
        alpha_user = get_user_model().objects.create_user(
            email="alpha@example.test",
            first_name="Ada",
            last_name="Alpha",
            password="test-password",
        )
        zulu_user = get_user_model().objects.create_user(
            email="zulu@example.test",
            first_name="Zoe",
            last_name="Zulu",
            password="test-password",
        )
        alpha = Registration.objects.create(
            user=alpha_user,
            event_id=13,
            status=Registration.STATUS_PENDING,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        zulu = Registration.objects.create(
            user=zulu_user,
            event_id=14,
            status=Registration.STATUS_CANCELLED,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        registrations = [self.registration, alpha, zulu]

        now = timezone.now()
        for offset, registration in enumerate(registrations):
            Registration.objects.filter(pk=registration.pk).update(
                registration_date=now + timedelta(days=offset)
            )

        list_url = reverse("registration_access:entity_list", args=["registrations"])
        cases = (
            ("name", "asc", [alpha.pk, self.registration.pk, zulu.pk]),
            ("name", "desc", [zulu.pk, self.registration.pk, alpha.pk]),
            ("status", "asc", [zulu.pk, self.registration.pk, alpha.pk]),
            ("status", "desc", [alpha.pk, self.registration.pk, zulu.pk]),
            ("date", "asc", [self.registration.pk, alpha.pk, zulu.pk]),
            ("date", "desc", [zulu.pk, alpha.pk, self.registration.pk]),
        )
        for sort, order, expected_ids in cases:
            with self.subTest(sort=sort, order=order):
                response = self.client.get(list_url, {"sort": sort, "order": order})
                self.assertEqual(
                    [registration.pk for registration in response.context["registrations"]],
                    expected_ids,
                )

    def test_registration_csv_export_uses_filters_and_exports_all_matching_rows(self):
        matching = Registration.objects.create(
            user=self.user,
            event_id=13,
            status=Registration.STATUS_CONFIRMED,
            ticket_type=Registration.TICKET_TYPE_VIP,
            payment_status=Registration.PAYMENT_PAID,
        )
        Registration.objects.create(
            user=self.user,
            event_id=14,
            status=Registration.STATUS_PENDING,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        response = self.client.get(
            reverse("registration_access:entity_list", args=["registrations"]),
            {
                "status": Registration.STATUS_CONFIRMED,
                "payment": Registration.PAYMENT_PAID,
                "q": "13",
                "page": 99,
                "export": "csv",
            },
        )
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))

        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn('filename="inscriptions.csv"', response["Content-Disposition"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], str(matching.pk))
        self.assertEqual(rows[1][3], "13")

    def test_attendance_csv_export_uses_search_and_state_filters(self):
        checked_in = Attendance.objects.create(
            ticket=self.ticket,
            entry_point=self.access_point,
            check_in=timezone.now(),
        )
        response = self.client.get(
            reverse("registration_access:entity_list", args=["attendances"]),
            {"q": "Entrée principale", "state": "checked_in", "export": "csv"},
        )
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))

        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn('filename="presences.csv"', response["Content-Disposition"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], checked_in.ticket.code)
        self.assertEqual(rows[1][5], "Entrée principale")
        self.assertEqual(rows[1][11], "Sur place")

    def test_ticket_list_search_and_filters(self):
        used_ticket = Ticket.objects.create(
            registration=self.registration,
            price="40.00",
            category=Ticket.CATEGORY_VIP,
            status=Ticket.STATUS_USED,
        )
        response = self.client.get(
            reverse("registration_access:entity_list", args=["tickets"]),
            {
                "q": used_ticket.code,
                "category": Ticket.CATEGORY_VIP,
                "status": Ticket.STATUS_USED,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["tickets"]), [used_ticket])
        self.assertEqual(response.context["ticket_stats"]["total"], 2)
        self.assertContains(response, "Filtres actifs")

    def test_attendance_list_search_and_state_filter(self):
        checked_in = Attendance.objects.create(
            ticket=self.ticket,
            entry_point=self.access_point,
            check_in=timezone.now(),
        )
        response = self.client.get(
            reverse("registration_access:entity_list", args=["attendances"]),
            {"q": "Entrée principale", "state": "checked_in"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["attendances"]), [checked_in])
        self.assertEqual(response.context["attendance_stats"]["on_site"], 1)
        self.assertContains(
            response,
            "?q=Entr%C3%A9e+principale&amp;state=checked_in&amp;export=csv",
        )

    def test_attendance_list_filters_by_event_and_updates_event_counts(self):
        self.attendance.check_in = timezone.now()
        self.attendance.save(update_fields=("check_in",))
        other_event = self.make_event(pk=13, title="Autre festival")
        other_registration = Registration.objects.create(
            user=self.user,
            event_id=other_event.pk,
            status=Registration.STATUS_CONFIRMED,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
            payment_status=Registration.PAYMENT_PAID,
        )
        other_ticket = Ticket.objects.create(
            registration=other_registration,
            price="10.00",
            status=Ticket.STATUS_USED,
        )
        other_point = AccessPoint.objects.create(
            event=other_event,
            name="Entrée secondaire",
            location="Porte B",
        )
        Attendance.objects.create(
            ticket=other_ticket,
            entry_point=other_point,
            check_in=timezone.now(),
        )

        response = self.client.get(
            reverse("registration_access:entity_list", args=["attendances"]),
            {"event": self.event.pk},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            list(response.context["attendances"]),
            [self.attendance],
        )
        self.assertEqual(response.context["attendance_stats"]["total"], 1)
        self.assertEqual(response.context["attendance_stats"]["on_site"], 1)
        self.assertContains(response, "Festival FannFlow")

    def test_attendance_report_summarizes_entries_exits_and_current_occupancy(self):
        now = timezone.now()
        Attendance.objects.create(
            ticket=self.ticket,
            entry_point=self.access_point,
            check_in=now,
        )
        exited_ticket = Ticket.objects.create(
            registration=self.registration,
            price="25.00",
            status=Ticket.STATUS_USED,
        )
        Attendance.objects.create(
            ticket=exited_ticket,
            entry_point=self.access_point,
            exit_point=self.access_point,
            check_in=now - timedelta(hours=1),
            check_out=now,
        )
        empty_event = self.make_event(pk=13, title="Événement sans présence")

        response = self.client.get(
            reverse("registration_access:attendance_report")
        )

        self.assertEqual(response.status_code, 200)
        report_by_event = {
            row["event_id"]: row for row in response.context["report_rows"]
        }
        self.assertEqual(
            {
                key: report_by_event[self.event.pk][key]
                for key in ("entered", "exited", "on_site")
            },
            {"entered": 2, "exited": 1, "on_site": 1},
        )
        self.assertEqual(
            {
                key: report_by_event[empty_event.pk][key]
                for key in ("entered", "exited", "on_site")
            },
            {"entered": 0, "exited": 0, "on_site": 0},
        )
        self.assertEqual(
            response.context["report_totals"],
            {"entered": 2, "exited": 1, "on_site": 1},
        )

    def test_participant_can_join_waitlist_when_event_is_full(self):
        self.event.capacity = 1
        self.event.save(update_fields=("capacity",))
        waitlisted_user = get_user_model().objects.create_user(
            email="waitlisted@example.test",
            first_name="Wendy",
            last_name="Waiting",
            password="test-password",
        )
        self.client.force_login(waitlisted_user)

        response = self.client.post(
            reverse("registration_access:registration_request"),
            {
                "event_id": self.event.pk,
                "ticket_type": Registration.TICKET_TYPE_STANDARD,
                "join_waitlist": "on",
            },
            follow=True,
        )

        registration = Registration.objects.get(user=waitlisted_user)
        ticket = registration.tickets.get()
        self.assertContains(response, "Vous êtes sur la liste d’attente")
        self.assertEqual(registration.status, Registration.STATUS_WAITLISTED)
        self.assertEqual(ticket.status, Ticket.STATUS_PENDING)

    def test_admin_confirmation_emails_the_available_ticket_after_commit(self):
        registration = Registration.objects.create(
            user=self.user,
            event_id=self.event.pk,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        ticket = Ticket.objects.create(
            registration=registration,
            price="25.00",
            status=Ticket.STATUS_PENDING,
        )

        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.post(
                reverse(
                    "registration_access:entity_update",
                    args=["registrations", registration.pk],
                ),
                {
                    "user": self.user.pk,
                    "event_id": self.event.pk,
                    "status": Registration.STATUS_CONFIRMED,
                    "ticket_type": Registration.TICKET_TYPE_STANDARD,
                    "payment_status": Registration.PAYMENT_PAID,
                },
            )

        registration.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(registration.status, Registration.STATUS_CONFIRMED)
        self.assertEqual(ticket.status, Ticket.STATUS_AVAILABLE)
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertEqual(
            mail.outbox[0].attachments[0][0],
            f"billet-{ticket.code}.pdf",
        )

    def test_cancellation_offers_the_next_waitlisted_place_in_fifo_order(self):
        self.event.capacity = 2
        self.event.save(update_fields=("capacity",))
        cancelling_user = get_user_model().objects.create_user(
            email="cancel-seat@example.test",
            first_name="Casey",
            last_name="Cancelling",
            password="test-password",
        )
        first_waitlisted_user = get_user_model().objects.create_user(
            email="first-waitlisted@example.test",
            first_name="First",
            last_name="Waiting",
            password="test-password",
        )
        second_waitlisted_user = get_user_model().objects.create_user(
            email="second-waitlisted@example.test",
            first_name="Second",
            last_name="Waiting",
            password="test-password",
        )
        cancellable = Registration.objects.create(
            user=cancelling_user,
            event_id=self.event.pk,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        Ticket.objects.create(
            registration=cancellable,
            price="25.00",
            status=Ticket.STATUS_PENDING,
        )
        first_waitlisted = Registration.objects.create(
            user=first_waitlisted_user,
            event_id=self.event.pk,
            status=Registration.STATUS_WAITLISTED,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        Ticket.objects.create(
            registration=first_waitlisted,
            price="25.00",
            status=Ticket.STATUS_PENDING,
        )
        second_waitlisted = Registration.objects.create(
            user=second_waitlisted_user,
            event_id=self.event.pk,
            status=Registration.STATUS_WAITLISTED,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        Ticket.objects.create(
            registration=second_waitlisted,
            price="25.00",
            status=Ticket.STATUS_PENDING,
        )
        self.client.force_login(cancelling_user)

        before_offer = timezone.now()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("registration_access:registration_cancel", args=[cancellable.pk])
            )
        after_offer = timezone.now()

        first_waitlisted.refresh_from_db()
        second_waitlisted.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(first_waitlisted.status, Registration.STATUS_OFFERED)
        self.assertGreaterEqual(
            first_waitlisted.waitlist_offer_expires_at,
            before_offer + timedelta(hours=24),
        )
        self.assertLessEqual(
            first_waitlisted.waitlist_offer_expires_at,
            after_offer + timedelta(hours=24),
        )
        self.assertEqual(second_waitlisted.status, Registration.STATUS_WAITLISTED)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [first_waitlisted_user.email])
        self.assertIn("Une place est disponible", mail.outbox[0].subject)

    def test_participant_can_accept_an_unexpired_waitlist_offer(self):
        registration = Registration.objects.create(
            user=self.user,
            event_id=self.event.pk,
            status=Registration.STATUS_OFFERED,
            waitlist_offer_expires_at=timezone.now() + timedelta(hours=1),
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        ticket = Ticket.objects.create(
            registration=registration,
            price="0.00",
            status=Ticket.STATUS_PENDING,
        )
        self.client.force_login(self.user)
        confirmation_url = reverse(
            "registration_access:registration_confirm",
            args=[registration.pk],
        )

        page = self.client.get(confirmation_url)
        self.assertContains(page, "Cette place vous est réservée")
        response = self.client.post(
            confirmation_url,
            {"confirmation": "on"},
            follow=True,
        )

        registration.refresh_from_db()
        ticket.refresh_from_db()
        self.assertContains(response, "Votre billet gratuit est confirmé.")
        self.assertEqual(registration.status, Registration.STATUS_CONFIRMED)
        self.assertIsNone(registration.waitlist_offer_expires_at)
        self.assertEqual(ticket.status, Ticket.STATUS_AVAILABLE)
        self.assertEqual(len(mail.outbox), 1)

    def test_expired_waitlist_offer_is_cancelled_and_next_person_is_notified(self):
        now = timezone.now()
        expired_user = get_user_model().objects.create_user(
            email="expired-offer@example.test",
            first_name="Expired",
            last_name="Offer",
            password="test-password",
        )
        next_user = get_user_model().objects.create_user(
            email="next-waitlisted@example.test",
            first_name="Next",
            last_name="Waiting",
            password="test-password",
        )
        expired = Registration.objects.create(
            user=expired_user,
            event_id=self.event.pk,
            status=Registration.STATUS_OFFERED,
            waitlist_offer_expires_at=now - timedelta(minutes=1),
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        expired_ticket = Ticket.objects.create(
            registration=expired,
            price="25.00",
            status=Ticket.STATUS_PENDING,
        )
        next_registration = Registration.objects.create(
            user=next_user,
            event_id=self.event.pk,
            status=Registration.STATUS_WAITLISTED,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        Ticket.objects.create(
            registration=next_registration,
            price="25.00",
            status=Ticket.STATUS_PENDING,
        )

        with self.captureOnCommitCallbacks(execute=True):
            expired_count = process_expired_waitlist_offers(now=now)

        expired.refresh_from_db()
        expired_ticket.refresh_from_db()
        next_registration.refresh_from_db()
        self.assertEqual(expired_count, 1)
        self.assertEqual(expired.status, Registration.STATUS_CANCELLED)
        self.assertEqual(expired_ticket.status, Ticket.STATUS_CANCELLED)
        self.assertEqual(next_registration.status, Registration.STATUS_OFFERED)
        self.assertEqual(
            next_registration.waitlist_offer_expires_at,
            now + timedelta(hours=24),
        )
        self.assertEqual(mail.outbox[0].to, [next_user.email])

    def test_ticket_pdf_is_downloadable_only_by_its_owner_or_an_admin(self):
        pdf_url = reverse("registration_access:ticket_pdf", args=[self.ticket.pk])
        admin_response = self.client.get(pdf_url)
        self.assertEqual(admin_response.status_code, 200)
        self.assertEqual(admin_response["Content-Type"], "application/pdf")
        self.assertIn(b"%PDF", admin_response.content[:10])
        self.assertIn(b"/Subtype /Image", admin_response.content)
        self.assertIn(
            f'filename="billet-{self.ticket.code}.pdf"',
            admin_response["Content-Disposition"],
        )

        self.client.force_login(self.user)
        owner_response = self.client.get(pdf_url)
        self.assertEqual(owner_response.status_code, 200)
        self.assertContains(
            self.client.get(
                reverse("registration_access:my_ticket_detail", args=[self.ticket.pk])
            ),
            "Télécharger le billet PDF",
        )

        other_user = get_user_model().objects.create_user(
            email="pdf-other@example.test",
            first_name="Other",
            last_name="Participant",
            password="test-password",
        )
        self.client.force_login(other_user)
        self.assertEqual(self.client.get(pdf_url).status_code, 404)

    def test_access_point_list_search_and_direction_summary(self):
        response = self.client.get(
            reverse("registration_access:entity_list", args=["access-points"]),
            {"q": "Hall Nord"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["access_points"]), [self.access_point])
        self.assertContains(response, "Festival FannFlow")
        self.assertEqual(response.context["access_point_stats"]["total"], 1)
        self.assertEqual(response.context["access_point_stats"]["entry_only"], 0)

        form_response = self.client.get(
            reverse("registration_access:entity_create", args=["access-points"])
        )
        self.assertContains(form_response, '<select name="event"')
        self.assertContains(form_response, "Festival FannFlow")
        self.assertContains(form_response, "Lieu de l’événement")
        self.assertContains(form_response, 'data-site-location="Tunis"')

    def test_access_point_inherits_venue_location_from_its_event(self):
        venue = Venue.objects.create(
            name="Théâtre municipal",
            address="12 avenue Habib Bourguiba",
            city="Tunis",
        )
        self.event.venue = venue
        self.event.save(update_fields=("venue",))

        self.assertEqual(
            self.access_point.site_location,
            "Théâtre municipal — 12 avenue Habib Bourguiba, Tunis",
        )
        detail_response = self.client.get(
            reverse(
                "registration_access:entity_detail",
                args=("access-points", self.access_point.pk),
            )
        )
        self.assertContains(
            detail_response,
            "Théâtre municipal — 12 avenue Habib Bourguiba, Tunis",
        )

    def test_entity_lists_paginate_and_keep_search_filters(self):
        for entity in ("registrations", "tickets", "attendances", "access-points"):
            with self.subTest(entity=entity):
                response = self.client.get(
                    reverse("registration_access:entity_list", args=[entity])
                )
                self.assertEqual(response.context["paginator"].per_page, 25)
                self.assertEqual(
                    response.context["page_size_options"],
                    (10, 25, 50, 75, 100),
                )

        for event_id in range(100, 120):
            Registration.objects.create(
                user=self.user,
                event_id=event_id,
                ticket_type=Registration.TICKET_TYPE_STANDARD,
            )

        list_url = reverse("registration_access:entity_list", args=["registrations"])
        first_page = self.client.get(
            list_url,
            {"q": "participant@example.test", "per_page": 10},
        )
        self.assertEqual(first_page.context["paginator"].count, 21)
        self.assertEqual(first_page.context["paginator"].per_page, 10)
        self.assertEqual(first_page.context["page_obj"].number, 1)
        self.assertContains(
            first_page,
            '?page=2&amp;q=participant%40example.test&amp;per_page=10',
        )
        self.assertContains(first_page, 'aria-label="Page suivante"')

        second_page = self.client.get(
            list_url,
            {"q": "participant@example.test", "per_page": 10, "page": 2},
        )
        self.assertEqual(second_page.context["page_obj"].number, 2)
        self.assertEqual(len(second_page.context["registrations"]), 10)

    def test_create_update_and_delete_registration(self):
        create_url = reverse(
            "registration_access:entity_create",
            args=["registrations"],
        )
        response = self.client.post(create_url, {
            "user": self.user.pk,
            "event_id": 45,
            "status": Registration.STATUS_CONFIRMED,
            "ticket_type": Registration.TICKET_TYPE_VIP,
            "payment_status": Registration.PAYMENT_PAID,
        })
        created = Registration.objects.get(event_id=45)
        self.assertRedirects(
            response,
            reverse("registration_access:entity_list", args=["registrations"]),
        )
        issued_ticket = Ticket.objects.get(registration=created)
        self.assertEqual(issued_ticket.price, Decimal("10.00"))
        self.assertEqual(issued_ticket.category, Ticket.CATEGORY_VIP)
        self.assertEqual(issued_ticket.status, Ticket.STATUS_AVAILABLE)

        update_url = reverse(
            "registration_access:entity_update",
            args=["registrations", created.pk],
        )
        response = self.client.post(update_url, {
            "user": self.user.pk,
            "event_id": 45,
            "status": Registration.STATUS_CANCELLED,
            "ticket_type": Registration.TICKET_TYPE_VIP,
            "payment_status": Registration.PAYMENT_REFUNDED,
        })
        created.refresh_from_db()
        self.assertEqual(created.status, Registration.STATUS_CANCELLED)
        issued_ticket.refresh_from_db()
        self.assertEqual(issued_ticket.status, Ticket.STATUS_REFUND)
        self.assertEqual(response.status_code, 302)

        delete_url = reverse(
            "registration_access:entity_delete",
            args=["registrations", created.pk],
        )
        response = self.client.post(delete_url)
        self.assertRedirects(
            response,
            reverse("registration_access:entity_list", args=["registrations"]),
        )
        self.assertFalse(Registration.objects.filter(pk=created.pk).exists())

    def test_registration_ticket_qr_is_unlocked_after_confirmation_and_payment(self):
        create_url = reverse(
            "registration_access:entity_create",
            args=["registrations"],
        )
        self.client.post(create_url, {
            "user": self.user.pk,
            "event_id": 46,
            "status": Registration.STATUS_PENDING,
            "ticket_type": Registration.TICKET_TYPE_VIP,
            "payment_status": Registration.PAYMENT_PENDING,
        })
        registration = Registration.objects.get(event_id=46)
        ticket = Ticket.objects.get(registration=registration)
        self.assertEqual(ticket.status, Ticket.STATUS_PENDING)

        ticket_detail_url = reverse(
            "registration_access:entity_detail",
            args=["tickets", ticket.pk],
        )
        pending_response = self.client.get(ticket_detail_url)
        self.assertNotContains(pending_response, "data:image/svg+xml;base64,")
        self.assertContains(pending_response, "Le QR sera disponible")

        update_url = reverse(
            "registration_access:entity_update",
            args=["registrations", registration.pk],
        )
        response = self.client.post(update_url, {
            "user": self.user.pk,
            "event_id": 46,
            "status": Registration.STATUS_CONFIRMED,
            "ticket_type": Registration.TICKET_TYPE_VIP,
            "payment_status": Registration.PAYMENT_PENDING,
        })
        self.assertEqual(response.status_code, 200)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.STATUS_PENDING)

        response = self.client.post(update_url, {
            "user": self.user.pk,
            "event_id": 46,
            "status": Registration.STATUS_PENDING,
            "ticket_type": Registration.TICKET_TYPE_VIP,
            "payment_status": Registration.PAYMENT_PAID,
        })
        self.assertEqual(response.status_code, 302)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.STATUS_AVAILABLE)
        available_response = self.client.get(ticket_detail_url)
        self.assertContains(available_response, "data:image/svg+xml;base64,")
        self.assertContains(available_response, "<img")
        qr_svg = base64.b64decode(
            available_response.context["qr_code_image"].partition(",")[2]
        )
        self.assertIn(b"<svg", qr_svg)

    def test_admin_cannot_confirm_a_paid_registration_before_prototype_payment(self):
        registration = Registration.objects.create(
            user=self.user,
            event_id=47,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        ticket = Ticket.objects.create(
            registration=registration,
            price="25.00",
            status=Ticket.STATUS_PENDING,
        )
        update_url = reverse(
            "registration_access:entity_update",
            args=["registrations", registration.pk],
        )
        payload = {
            "user": self.user.pk,
            "event_id": 47,
            "status": Registration.STATUS_CONFIRMED,
            "ticket_type": Registration.TICKET_TYPE_STANDARD,
            "payment_status": Registration.PAYMENT_PENDING,
        }
        response = self.client.post(update_url, payload)
        self.assertEqual(response.status_code, 200)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.STATUS_PENDING)

        payload["status"] = Registration.STATUS_PENDING
        payload["payment_status"] = Registration.PAYMENT_PAID
        response = self.client.post(update_url, payload)
        self.assertEqual(response.status_code, 302)
        registration.refresh_from_db()
        self.assertEqual(registration.status, Registration.STATUS_CONFIRMED)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.STATUS_AVAILABLE)

    def test_ticket_form_rejects_availability_before_registration_confirmation(self):
        registration = Registration.objects.create(
            user=self.user,
            event_id=48,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        response = self.client.post(
            reverse("registration_access:entity_create", args=["tickets"]),
            {
                "registration": registration.pk,
                "price": "0.00",
                "category": Ticket.CATEGORY_STANDARD,
                "status": Ticket.STATUS_AVAILABLE,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Ticket.objects.filter(registration=registration).exists())
        self.assertContains(response, "avant la confirmation")

    def test_ticket_price_validation_is_server_side_and_clear(self):
        create_url = reverse("registration_access:entity_create", args=["tickets"])
        base_payload = {
            "registration": self.registration.pk,
            "category": Ticket.CATEGORY_STANDARD,
            "status": Ticket.STATUS_AVAILABLE,
        }
        free_ticket_response = self.client.post(
            create_url,
            {**base_payload, "price": "0.00"},
        )
        self.assertEqual(free_ticket_response.status_code, 302)
        self.assertTrue(
            Ticket.objects.filter(
                registration=self.registration,
                price="0.00",
            ).exists()
        )

        cases = [
            ("-1.00", "Le prix du billet ne peut pas être négatif."),
            ("not-a-price", "Saisissez un montant valide, par exemple 25,00."),
        ]
        initial_count = Ticket.objects.count()

        for price, expected_error in cases:
            with self.subTest(price=price):
                response = self.client.post(
                    create_url,
                    {**base_payload, "price": price},
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, expected_error)
                self.assertEqual(Ticket.objects.count(), initial_count)

    def test_create_update_and_delete_related_records(self):
        attendance_registration = Registration.objects.create(
            user=self.user,
            event_id=12,
            status=Registration.STATUS_CONFIRMED,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
            payment_status=Registration.PAYMENT_PAID,
        )
        attendance_ticket = Ticket.objects.create(
            registration=attendance_registration,
            price="10.00",
            status=Ticket.STATUS_AVAILABLE,
        )
        replacement_ticket = Ticket.objects.create(
            registration=attendance_registration,
            price="10.00",
            status=Ticket.STATUS_AVAILABLE,
        )
        cases = [
            (
                "tickets",
                {
                    "registration": self.registration.pk,
                    "price": "40.00",
                    "category": Ticket.CATEGORY_VIP,
                    "status": Ticket.STATUS_AVAILABLE,
                },
                Ticket,
                "category",
                Ticket.CATEGORY_VIP,
                Ticket.CATEGORY_STANDARD,
            ),
            (
                "attendances",
                {
                    "ticket": attendance_ticket.pk,
                    "entry_point": self.access_point.pk,
                    "exit_point": "",
                    "check_in": "",
                    "check_out": "",
                },
                Attendance,
                "ticket",
                attendance_ticket,
                replacement_ticket,
            ),
            (
                "access-points",
                {
                    "event": 12,
                    "name": "Entrée secondaire",
                    "location": "Hall Sud",
                    "direction": AccessPoint.DIRECTION_ENTRY,
                },
                AccessPoint,
                "name",
                "Entrée secondaire",
                "Entrée mise à jour",
            ),
        ]

        for entity, payload, model, changed_field, initial_value, updated_value in cases:
            with self.subTest(entity=entity):
                create_url = reverse(
                    "registration_access:entity_create",
                    args=[entity],
                )
                response = self.client.post(create_url, payload)
                self.assertEqual(response.status_code, 302)
                record = model.objects.get(**{changed_field: initial_value})

                update_payload = dict(payload)
                update_payload[changed_field] = (
                    updated_value.pk
                    if hasattr(updated_value, "pk")
                    else updated_value
                )
                update_url = reverse(
                    "registration_access:entity_update",
                    args=[entity, record.pk],
                )
                response = self.client.post(update_url, update_payload)
                self.assertEqual(response.status_code, 302)
                record.refresh_from_db()
                actual_value = (
                    getattr(record, f"{changed_field}_id")
                    if hasattr(updated_value, "pk")
                    else getattr(record, changed_field)
                )
                expected_value = (
                    updated_value.pk
                    if hasattr(updated_value, "pk")
                    else updated_value
                )
                self.assertEqual(actual_value, expected_value)

                delete_url = reverse(
                    "registration_access:entity_delete",
                    args=[entity, record.pk],
                )
                response = self.client.post(delete_url)
                self.assertEqual(response.status_code, 302)
                self.assertFalse(model.objects.filter(pk=record.pk).exists())

    def test_admin_crud_requires_an_administrator(self):
        self.client.logout()
        for entity in ("registrations", "tickets", "attendances", "access-points"):
            with self.subTest(entity=entity):
                response = self.client.get(
                    reverse("registration_access:entity_create", args=[entity])
                )
                self.assertEqual(response.status_code, 302)

        self.client.force_login(self.user)
        for entity in ("registrations", "tickets", "attendances", "access-points"):
            with self.subTest(entity=entity):
                response = self.client.get(
                    reverse("registration_access:entity_create", args=[entity])
                )
                self.assertEqual(response.status_code, 403)

        self.client.force_login(self.admin)
        for entity in ("registrations", "tickets", "attendances", "access-points"):
            with self.subTest(entity=entity):
                response = self.client.get(
                    reverse("registration_access:entity_create", args=[entity])
                )
                self.assertEqual(response.status_code, 200)

    def test_participant_registration_uses_logged_in_user_and_pending_states(self):
        event = self.make_event(vip_ticket_price=Decimal("10.00"))
        another_user = get_user_model().objects.create_user(
            email="other@example.test",
            first_name="Other",
            last_name="Participant",
            password="test-password",
        )
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("registration_access:registration_request"),
            {
                "event_id": event.pk,
                "ticket_type": Registration.TICKET_TYPE_VIP,
                "user": another_user.pk,
                "status": Registration.STATUS_CONFIRMED,
                "payment_status": Registration.PAYMENT_PAID,
            },
        )
        self.assertRedirects(response, reverse("registration_access:my_registrations"))
        registration = Registration.objects.get(event_id=event.pk)
        self.assertEqual(registration.user, self.user)
        self.assertEqual(registration.status, Registration.STATUS_PENDING)
        self.assertEqual(registration.payment_status, Registration.PAYMENT_PENDING)
        ticket = Ticket.objects.get(registration=registration)
        self.assertEqual(ticket.category, Ticket.CATEGORY_VIP)
        self.assertEqual(ticket.status, Ticket.STATUS_PENDING)
        self.assertEqual(ticket.price, Decimal("10.00"))
        form_response = self.client.get(
            reverse("registration_access:registration_request")
        )
        self.assertContains(form_response, "Stripe Checkout en mode test")
        self.assertContains(form_response, "Standard")
        self.assertContains(form_response, "VIP")

    def test_participant_event_choice_displays_name_and_assigns_price(self):
        event = self.make_event(
            title="Festival des lumières",
            ticket_price=Decimal("35.50"),
            vip_ticket_price=Decimal("80.00"),
        )
        self.client.force_login(self.user)
        registration_url = reverse("registration_access:registration_request")

        form_response = self.client.get(registration_url)
        self.assertContains(form_response, '<select name="event_id"')
        self.assertContains(form_response, "Festival des lumières")
        self.assertContains(form_response, "Standard : 35.50 DT")
        self.assertContains(form_response, "VIP : 80.00 DT")

        for ticket_type, expected_price in (
            (Registration.TICKET_TYPE_STANDARD, Decimal("35.50")),
            (Registration.TICKET_TYPE_VIP, Decimal("80.00")),
        ):
            with self.subTest(ticket_type=ticket_type):
                response = self.client.post(
                    registration_url,
                    {"event_id": event.pk, "ticket_type": ticket_type},
                )
                self.assertRedirects(
                    response,
                    reverse("registration_access:my_registrations"),
                )
                registration = Registration.objects.filter(
                    event_id=event.pk,
                    ticket_type=ticket_type,
                ).latest("pk")
                ticket = Ticket.objects.get(registration=registration)
                self.assertEqual(ticket.price, expected_price)

    def test_participant_lists_and_ticket_details_are_scoped_to_their_account(self):
        another_user = get_user_model().objects.create_user(
            email="other@example.test",
            first_name="Other",
            last_name="Participant",
            password="test-password",
        )
        other_registration = Registration.objects.create(
            user=another_user,
            event_id=73,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        other_ticket = Ticket.objects.create(
            registration=other_registration,
            price="10.00",
        )

        self.client.force_login(self.user)
        response = self.client.get(reverse("registration_access:my_registrations"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Événement 73")
        self.assertContains(response, "Festival FannFlow")
        self.assertEqual(response.context["paginator"].count, 1)

        response = self.client.get(reverse("registration_access:my_tickets"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, other_ticket.code)
        self.assertEqual(response.context["paginator"].count, 1)

        response = self.client.get(
            reverse("registration_access:my_ticket_detail", args=[other_ticket.pk])
        )
        self.assertEqual(response.status_code, 404)
        response = self.client.post(
            reverse(
                "registration_access:registration_cancel",
                args=[other_registration.pk],
            )
        )
        self.assertEqual(response.status_code, 404)
        response = self.client.post(
            reverse(
                "registration_access:registration_confirm",
                args=[other_registration.pk],
            )
        )
        self.assertEqual(response.status_code, 404)
        other_registration.refresh_from_db()
        self.assertEqual(other_registration.status, Registration.STATUS_PENDING)

    def test_participant_can_confirm_a_free_ticket_and_view_its_qr(self):
        registration = Registration.objects.create(
            user=self.user,
            event_id=75,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        ticket = Ticket.objects.create(
            registration=registration,
            price="0.00",
            status=Ticket.STATUS_PENDING,
        )
        self.client.force_login(self.user)

        registration_list = self.client.get(
            reverse("registration_access:my_registrations")
        )
        self.assertContains(registration_list, "Confirmer")
        self.assertContains(registration_list, "Annuler l’inscription")

        response = self.client.get(reverse("registration_access:my_tickets"))
        self.assertContains(response, "Confirmer")

        checkout_url = reverse(
            "registration_access:registration_confirm",
            args=[registration.pk],
        )
        response = self.client.get(checkout_url)
        self.assertContains(response, "Le montant est nul")
        self.assertNotContains(response, "Nom du payeur")

        response = self.client.post(
            checkout_url,
            {"confirmation": "on"},
            follow=True,
        )
        self.assertContains(response, "Votre billet gratuit est confirmé.")
        registration.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(registration.status, Registration.STATUS_CONFIRMED)
        self.assertEqual(
            registration.payment_status,
            Registration.PAYMENT_NOT_REQUIRED,
        )
        self.assertEqual(ticket.status, Ticket.STATUS_AVAILABLE)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        attachment_name, attachment_content, attachment_type = (
            mail.outbox[0].attachments[0]
        )
        self.assertEqual(attachment_name, f"billet-{ticket.code}.pdf")
        self.assertTrue(attachment_content.startswith(b"%PDF"))
        self.assertEqual(attachment_type, "application/pdf")

        response = self.client.get(
            reverse("registration_access:my_ticket_detail", args=[ticket.pk])
        )
        self.assertContains(response, "data:image/svg+xml;base64,")

    @override_settings(
        STRIPE_SECRET_KEY="sk_test_example",
        STRIPE_CURRENCY="usd",
        TND_TO_USD_RATE="0.32",
    )
    @patch(
        "registration_access.stripe_payments.stripe.checkout.Session.create",
        return_value=Mock(
            id="cs_test_123",
            url="https://checkout.stripe.test/session",
        ),
    )
    def test_participant_starts_stripe_test_checkout_without_marking_payment_paid(
        self,
        create_session,
    ):
        registration = Registration.objects.create(
            user=self.user,
            event_id=76,
            ticket_type=Registration.TICKET_TYPE_VIP,
        )
        ticket = Ticket.objects.create(
            registration=registration,
            price="25.00",
            status=Ticket.STATUS_PENDING,
        )
        self.client.force_login(self.user)

        registration_list = self.client.get(
            reverse("registration_access:my_registrations")
        )
        self.assertContains(registration_list, "Payer")
        self.assertContains(registration_list, "Annuler l’inscription")
        self.assertContains(
            registration_list,
            f'href="{reverse("registration_access:registration_confirm", args=[registration.pk])}"',
        )

        response = self.client.get(reverse("registration_access:my_tickets"))
        self.assertContains(response, "Payer")
        self.assertNotContains(response, "Simulation, sans débit réel")

        checkout_url = reverse(
            "registration_access:registration_confirm",
            args=[registration.pk],
        )
        response = self.client.get(checkout_url)
        self.assertContains(response, "Stripe Checkout en mode test")
        self.assertContains(response, "Continuer vers Stripe Checkout")
        self.assertContains(response, "8,00 USD")
        self.assertContains(response, "1 DT = 0,32 USD")
        self.assertNotContains(response, "Numéro de carte")
        self.assertNotContains(response, "Cryptogramme visuel")
        self.assertEqual(set(response.context["form"].fields), set())

        response = self.client.post(checkout_url)
        self.assertRedirects(
            response,
            "https://checkout.stripe.test/session",
            fetch_redirect_response=False,
        )
        create_session.assert_called_once()
        line_item = create_session.call_args.kwargs["line_items"][0]
        self.assertEqual(line_item["price_data"]["currency"], "usd")
        self.assertEqual(line_item["price_data"]["unit_amount"], 800)
        self.assertIn("25.00 TND", line_item["price_data"]["product_data"]["description"])

        with patch(
            "registration_access.stripe_payments.stripe.checkout.Session.retrieve",
            return_value=Mock(
                status="open",
                url="https://checkout.stripe.test/session",
            ),
        ) as retrieve_session:
            repeated_response = self.client.post(checkout_url)
        self.assertRedirects(
            repeated_response,
            "https://checkout.stripe.test/session",
            fetch_redirect_response=False,
        )
        retrieve_session.assert_called_once_with("cs_test_123")
        self.assertEqual(PaymentAttempt.objects.filter(registration=registration).count(), 1)
        create_session.assert_called_once()

        registration.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(registration.status, Registration.STATUS_PENDING)
        self.assertEqual(registration.payment_status, Registration.PAYMENT_PENDING)
        self.assertEqual(ticket.status, Ticket.STATUS_PENDING)
        attempt = PaymentAttempt.objects.get(registration=registration)
        self.assertEqual(attempt.checkout_session_id, "cs_test_123")
        self.assertEqual(attempt.amount, Decimal("25.00"))
        self.assertEqual(attempt.currency, "tnd")
        self.assertEqual(attempt.charge_amount, Decimal("8.00"))
        self.assertEqual(attempt.charge_currency, "usd")
        self.assertEqual(attempt.exchange_rate, Decimal("0.32000000"))

        registration_list = self.client.get(
            reverse("registration_access:my_registrations")
        )
        self.assertContains(registration_list, "Payer")
        self.assertContains(registration_list, "Annuler l’inscription")

        completed_session_data = {
            "id": "cs_test_123",
            "mode": "payment",
            "metadata": {
                "payment_attempt_id": str(
                    PaymentAttempt.objects.get(registration=registration).pk
                )
            },
            "status": "complete",
            "payment_status": "paid",
            "livemode": False,
            "amount_total": 800,
            "currency": "usd",
            "payment_intent": "pi_test_123",
        }
        completed_session = Mock(status="complete", payment_status="paid")
        completed_session.get.side_effect = completed_session_data.get
        with patch(
            "registration_access.stripe_payments.stripe.checkout.Session.retrieve",
            return_value=completed_session,
        ):
            response = self.client.post(checkout_url)

        self.assertRedirects(response, reverse("registration_access:my_tickets"))
        registration.refresh_from_db()
        ticket.refresh_from_db()
        self.assertEqual(registration.status, Registration.STATUS_CONFIRMED)
        self.assertEqual(registration.payment_status, Registration.PAYMENT_PAID)
        self.assertEqual(ticket.status, Ticket.STATUS_AVAILABLE)

    def test_participant_can_cancel_only_their_pending_request(self):
        event = self.make_event()
        self.client.force_login(self.user)
        home_response = self.client.get(reverse("registration_access:home"))
        self.assertContains(home_response, "Mes inscriptions")
        self.assertNotContains(home_response, "Gérer les inscriptions")

        response = self.client.post(
            reverse("registration_access:registration_request"),
            {
                "event_id": event.pk,
                "ticket_type": Registration.TICKET_TYPE_STANDARD,
            },
        )
        self.assertEqual(response.status_code, 302)
        registration = Registration.objects.get(event_id=event.pk)
        response = self.client.post(
            reverse("registration_access:registration_cancel", args=[registration.pk])
        )
        self.assertRedirects(response, reverse("registration_access:my_registrations"))
        registration.refresh_from_db()
        self.assertEqual(registration.status, Registration.STATUS_CANCELLED)
        self.assertEqual(registration.tickets.get().status, Ticket.STATUS_CANCELLED)

    def test_attendance_rejects_checkout_before_checkin(self):
        attendance = Attendance(
            ticket=self.ticket,
            entry_point=self.access_point,
            check_in=timezone.now(),
            check_out=timezone.now() - timedelta(hours=1),
        )
        with self.assertRaisesMessage(ValidationError, "sortie"):
            attendance.full_clean()

    def test_check_in_and_check_out_validate_ticket_and_access_points(self):
        exit_point = AccessPoint.objects.create(
            event_id=12,
            name="Sortie Sud",
            location="Hall Sud",
            direction=AccessPoint.DIRECTION_EXIT,
        )
        form_response = self.client.get(
            reverse("registration_access:attendance_check_in")
        )
        self.assertContains(form_response, 'data-access-event-select="true"')
        self.assertContains(form_response, f'data-event-id="{self.event.pk}"')
        response = self.client.post(
            reverse("registration_access:attendance_check_in"),
            {
                "event": self.event.pk,
                "code": self.ticket.code,
                "identity_checked": "on",
                "entry_point": self.access_point.pk,
            },
        )
        self.assertEqual(response.status_code, 302)
        attendance = Attendance.objects.get(
            ticket=self.ticket,
            check_in__isnull=False,
        )
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.STATUS_USED)
        self.assertEqual(self.access_point.active_visits, 1)

        duplicate_response = self.client.post(
            reverse("registration_access:attendance_check_in"),
            {
                "event": self.event.pk,
                "code": self.ticket.code,
                "identity_checked": "on",
                "entry_point": self.access_point.pk,
            },
        )
        self.assertEqual(duplicate_response.status_code, 200)
        self.assertContains(duplicate_response, "présence active")

        response = self.client.post(
            reverse("registration_access:attendance_check_out", args=[attendance.pk]),
            {"exit_point": exit_point.pk},
        )
        self.assertEqual(response.status_code, 302)
        attendance.refresh_from_db()
        self.ticket.refresh_from_db()
        self.assertIsNotNone(attendance.check_out)
        self.assertEqual(attendance.exit_point, exit_point)
        self.assertEqual(self.ticket.status, Ticket.STATUS_USED)
        self.assertEqual(self.access_point.active_visits, 0)

        response = self.client.post(
            reverse("registration_access:attendance_check_in"),
            {
                "event": self.event.pk,
                "code": self.ticket.code,
                "identity_checked": "on",
                "entry_point": self.access_point.pk,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            Attendance.objects.filter(ticket=self.ticket, check_in__isnull=False).count(),
            2,
        )
        self.assertEqual(
            Attendance.objects.filter(
                ticket=self.ticket,
                check_in__isnull=False,
                check_out__isnull=True,
            ).count(),
            1,
        )

    def test_check_in_enforces_event_and_point_direction_without_gate_capacity(self):
        self.make_event(pk=99, title="Autre événement")
        other_event_point = AccessPoint.objects.create(
            event_id=99,
            name="Entrée autre événement",
            location="Hall Sud",
        )
        response = self.client.post(
            reverse("registration_access:attendance_check_in"),
            {
                "event": self.event.pk,
                "code": self.ticket.code,
                "identity_checked": "on",
                "entry_point": other_event_point.pk,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "point d’entrée de cet événement")
        with self.assertRaisesMessage(ValidationError, "autre événement"):
            check_in_ticket(self.ticket.code, other_event_point)

        exit_only_point = AccessPoint.objects.create(
            event_id=12,
            name="Sortie uniquement",
            location="Hall Sud",
            direction=AccessPoint.DIRECTION_EXIT,
        )
        response = self.client.post(
            reverse("registration_access:attendance_check_in"),
            {
                "event": self.event.pk,
                "code": self.ticket.code,
                "identity_checked": "on",
                "entry_point": exit_only_point.pk,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "point d’entrée de cet événement")

        second_registration = Registration.objects.create(
            user=self.user,
            event_id=12,
            status=Registration.STATUS_CONFIRMED,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
            payment_status=Registration.PAYMENT_PAID,
        )
        second_ticket = Ticket.objects.create(
            registration=second_registration,
            price="10.00",
            status=Ticket.STATUS_AVAILABLE,
        )
        response = self.client.post(
            reverse("registration_access:attendance_check_in"),
            {
                "event": self.event.pk,
                "code": self.ticket.code,
                "identity_checked": "on",
                "entry_point": self.access_point.pk,
            },
        )
        self.assertEqual(response.status_code, 302)

        response = self.client.post(
            reverse("registration_access:attendance_check_in"),
            {
                "event": self.event.pk,
                "code": second_ticket.code,
                "identity_checked": "on",
                "entry_point": self.access_point.pk,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Attendance.objects.filter(
                ticket=second_ticket,
                check_in__isnull=False,
            ).exists()
        )

    def test_checked_in_attendance_cannot_be_deleted_or_registration_cancelled(self):
        attendance = Attendance.objects.create(
            ticket=self.ticket,
            entry_point=self.access_point,
            check_in=timezone.now(),
        )
        self.ticket.status = Ticket.STATUS_USED
        self.ticket.save(update_fields=["status"])

        response = self.client.post(
            reverse(
                "registration_access:entity_delete",
                args=["attendances", attendance.pk],
            )
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Attendance.objects.filter(pk=attendance.pk).exists())

        response = self.client.post(
            reverse(
                "registration_access:entity_update",
                args=["registrations", self.registration.pk],
            ),
            {
                "user": self.user.pk,
                "event_id": 12,
                "status": Registration.STATUS_CANCELLED,
                "ticket_type": Registration.TICKET_TYPE_STANDARD,
                "payment_status": Registration.PAYMENT_REFUNDED,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.registration.refresh_from_db()
        self.assertEqual(self.registration.status, Registration.STATUS_CONFIRMED)


class RegistrationAiPaymentTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.event = Event.objects.create(
            pk=88,
            title="Événement de test",
            description="Test",
            event_type=Event.EventType.FESTIVAL,
            start_date=now + timedelta(days=5),
            end_date=now + timedelta(days=6),
            registration_deadline=now + timedelta(days=4),
            capacity=100,
            location="Tunis",
        )
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            email="ai-participant@example.test",
            first_name="Ada",
            last_name="Participant",
            password="test-password",
        )
        self.admin = user_model.objects.create_superuser(
            email="ai-admin@example.test",
            first_name="Admin",
            last_name="FannFlow",
            password="admin-password",
        )
        self.registration = Registration.objects.create(
            user=self.user,
            event_id=88,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        self.ticket = Ticket.objects.create(
            registration=self.registration,
            price="25.00",
            status=Ticket.STATUS_PENDING,
        )
        self.access_point = AccessPoint.objects.create(
            event_id=88,
            name="Entrée test",
            location="Tunis",
        )

    def _paid_checkout_event(self, attempt, amount=None, event_id="evt_test_1"):
        if amount is None:
            amount = int(attempt.charge_amount * 100)
        return {
            "id": event_id,
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": attempt.checkout_session_id,
                    "metadata": {"payment_attempt_id": str(attempt.pk)},
                    "livemode": False,
                    "amount_total": amount,
                    "currency": attempt.charge_currency,
                    "payment_status": "paid",
                    "payment_intent": "pi_test_123",
                }
            },
        }

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        STRIPE_SECRET_KEY="sk_test_example",
        STRIPE_CURRENCY="usd",
        TND_TO_USD_RATE="0.32",
    )
    @patch("registration_access.stripe_payments.stripe.checkout.Session.retrieve")
    def test_paid_checkout_return_confirms_ticket_and_late_webhook_is_idempotent(
        self,
        retrieve_session,
    ):
        attempt = PaymentAttempt.objects.create(
            registration=self.registration,
            checkout_session_id="cs_test_return",
            amount=Decimal("25.00"),
            currency="tnd",
            charge_amount=Decimal("8.00"),
            charge_currency="usd",
            exchange_rate=Decimal("0.32"),
        )
        retrieve_session.return_value = {
            "id": attempt.checkout_session_id,
            "mode": "payment",
            "metadata": {"payment_attempt_id": str(attempt.pk)},
            "status": "complete",
            "payment_status": "paid",
            "livemode": False,
            "amount_total": 800,
            "currency": "usd",
            "payment_intent": "pi_test_return",
        }
        self.client.force_login(self.user)

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.get(
                reverse("registration_access:payment_result"),
                {"session_id": attempt.checkout_session_id},
            )

        self.assertContains(response, "Le paiement est confirmé")
        attempt.refresh_from_db()
        self.registration.refresh_from_db()
        self.ticket.refresh_from_db()
        self.assertEqual(attempt.status, PaymentAttempt.STATUS_PAID)
        self.assertEqual(self.registration.status, Registration.STATUS_CONFIRMED)
        self.assertEqual(self.registration.payment_status, Registration.PAYMENT_PAID)
        self.assertEqual(self.ticket.status, Ticket.STATUS_AVAILABLE)
        self.assertEqual(len(mail.outbox), 1)

        process_stripe_webhook_event(
            self._paid_checkout_event(attempt, event_id="evt_test_late_webhook")
        )
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, PaymentAttempt.STATUS_PAID)
        self.assertEqual(
            StripeWebhookEvent.objects.filter(
                payment_attempt=attempt,
                processed_at__isnull=False,
            ).count(),
            2,
        )
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(
        STRIPE_SECRET_KEY="sk_test_example",
        STRIPE_CURRENCY="usd",
        TND_TO_USD_RATE="0.32",
    )
    @patch("registration_access.stripe_payments.stripe.checkout.Session.retrieve")
    def test_unpaid_checkout_return_does_not_confirm_registration(
        self,
        retrieve_session,
    ):
        attempt = PaymentAttempt.objects.create(
            registration=self.registration,
            checkout_session_id="cs_test_unpaid_return",
            amount=Decimal("25.00"),
            currency="tnd",
            charge_amount=Decimal("8.00"),
            charge_currency="usd",
            exchange_rate=Decimal("0.32"),
        )
        retrieve_session.return_value = {
            "id": attempt.checkout_session_id,
            "mode": "payment",
            "metadata": {"payment_attempt_id": str(attempt.pk)},
            "status": "open",
            "payment_status": "unpaid",
            "livemode": False,
            "amount_total": 800,
            "currency": "usd",
        }
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("registration_access:payment_result"),
            {"session_id": attempt.checkout_session_id},
        )

        self.assertContains(response, "en attente de confirmation")
        self.registration.refresh_from_db()
        self.assertEqual(self.registration.status, Registration.STATUS_PENDING)
        self.assertEqual(self.registration.payment_status, Registration.PAYMENT_PENDING)
        self.assertFalse(
            StripeWebhookEvent.objects.filter(payment_attempt=attempt).exists()
        )

    def test_rejected_reused_ticket_scan_is_recorded_for_human_review(self):
        self.registration.status = Registration.STATUS_CONFIRMED
        self.registration.payment_status = Registration.PAYMENT_PAID
        self.registration.save(update_fields=("status", "payment_status"))
        self.ticket.status = Ticket.STATUS_AVAILABLE
        self.ticket.save(update_fields=("status",))
        check_in_ticket(self.ticket.code, self.access_point, operator=self.admin)

        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("registration_access:attendance_check_in"),
            {
                "event": self.event.pk,
                "code": self.ticket.code,
                "identity_checked": "on",
                "entry_point": self.access_point.pk,
            },
        )

        self.assertEqual(response.status_code, 200)
        scan = TicketScanAttempt.objects.latest("created_at")
        self.assertEqual(scan.outcome, TicketScanAttempt.OUTCOME_REJECTED)
        self.assertEqual(scan.reason, "ticket_already_inside")
        self.assertEqual(scan.operator, self.admin)
        self.assertEqual(scan.anomaly_score, 85)
        self.assertNotEqual(scan.code_fingerprint, self.ticket.code)

    def test_repeated_unknown_scan_alert_uses_hmac_not_raw_code(self):
        for _ in range(3):
            alert = record_ticket_scan_attempt(
                "FF-999999",
                TicketScanAttempt.OUTCOME_REJECTED,
                "unknown_ticket",
            )

        self.assertEqual(alert.anomaly_score, 60)
        self.assertEqual(alert.ticket, None)
        self.assertNotEqual(alert.code_fingerprint, "FF-999999")
        self.assertEqual(alert.reason, "unknown_ticket")

    @override_settings(STRIPE_CURRENCY="usd", TND_TO_USD_RATE="0.32")
    def test_signed_payment_event_is_idempotent_and_confirms_matching_test_amount(self):
        attempt = PaymentAttempt.objects.create(
            registration=self.registration,
            checkout_session_id="cs_test_idempotent",
            amount=Decimal("25.00"),
            currency="tnd",
            charge_amount=Decimal("8.00"),
            charge_currency="usd",
            exchange_rate=Decimal("0.32"),
        )
        event = self._paid_checkout_event(attempt)

        processed_attempt, processed = process_stripe_webhook_event(event)
        self.assertTrue(processed)
        self.assertEqual(processed_attempt.status, PaymentAttempt.STATUS_PAID)
        self.registration.refresh_from_db()
        self.ticket.refresh_from_db()
        self.assertEqual(self.registration.status, Registration.STATUS_CONFIRMED)
        self.assertEqual(self.registration.payment_status, Registration.PAYMENT_PAID)
        self.assertEqual(self.ticket.status, Ticket.STATUS_AVAILABLE)

        _same_attempt, processed_again = process_stripe_webhook_event(event)
        self.assertFalse(processed_again)
        self.assertEqual(
            StripeWebhookEvent.objects.filter(event_id="evt_test_1").count(),
            1,
        )

    @override_settings(STRIPE_CURRENCY="usd", TND_TO_USD_RATE="0.32")
    def test_payment_amount_mismatch_requires_review_and_does_not_confirm_registration(self):
        attempt = PaymentAttempt.objects.create(
            registration=self.registration,
            checkout_session_id="cs_test_mismatch",
            amount=Decimal("25.00"),
            currency="tnd",
            charge_amount=Decimal("8.00"),
            charge_currency="usd",
            exchange_rate=Decimal("0.32"),
        )

        process_stripe_webhook_event(
            self._paid_checkout_event(
                attempt,
                amount=2500,
                event_id="evt_test_mismatch",
            )
        )

        attempt.refresh_from_db()
        self.registration.refresh_from_db()
        self.assertEqual(attempt.status, PaymentAttempt.STATUS_REVIEW)
        self.assertEqual(attempt.anomaly_score, 100)
        self.assertEqual(attempt.review_status, PaymentAttempt.REVIEW_OPEN)
        self.assertEqual(self.registration.status, Registration.STATUS_PENDING)
        self.assertEqual(self.registration.payment_status, Registration.PAYMENT_PENDING)

    def test_repeated_stripe_payment_failures_raise_review_alert_without_blocking_user(self):
        attempt = PaymentAttempt.objects.create(
            registration=self.registration,
            checkout_session_id="cs_test_failed_intents",
            amount=Decimal("25.00"),
            currency="tnd",
            charge_amount=Decimal("8.00"),
            charge_currency="usd",
            exchange_rate=Decimal("0.32"),
        )

        for event_id in ("evt_payment_failure_1", "evt_payment_failure_2"):
            process_stripe_webhook_event(
                {
                    "id": event_id,
                    "type": "payment_intent.payment_failed",
                    "data": {
                        "object": {
                            "id": "pi_test_failed",
                            "metadata": {"payment_attempt_id": str(attempt.pk)},
                            "last_payment_error": {"code": "card_declined"},
                        }
                    },
                }
            )

        attempt.refresh_from_db()
        self.registration.refresh_from_db()
        self.assertEqual(attempt.status, PaymentAttempt.STATUS_PENDING)
        self.assertEqual(attempt.anomaly_score, 60)
        self.assertEqual(attempt.review_status, PaymentAttempt.REVIEW_OPEN)
        self.assertEqual(self.registration.status, Registration.STATUS_PENDING)

    @override_settings(
        OPENROUTER_API_KEY="test-key",
        OPENROUTER_MODEL="nvidia/nemotron-3.5-lightning:free",
    )
    def test_ai_scan_triage_sends_aggregate_signal_without_ticket_or_personal_data(self):
        scan = TicketScanAttempt.objects.create(
            ticket=self.ticket,
            event_id=self.registration.event_id,
            entry_point=self.access_point,
            operator=self.admin,
            code_fingerprint="a" * 64,
            outcome=TicketScanAttempt.OUTCOME_REJECTED,
            reason="ticket_already_inside",
            anomaly_score=85,
            anomaly_reasons=[
                "Le même billet a été présenté alors qu’une visite est encore active."
            ],
        )
        self.client.force_login(self.admin)
        mock_client = Mock()
        mock_client.chat.completions.create.return_value.choices = [
            Mock(
                message=Mock(
                    content=(
                        '{"score":87,'
                        '"summary":"Vérifier la chronologie des scans."}'
                    ),
                    tool_calls=None,
                )
            )
        ]

        with patch(
            "registration_access.risk_ai.OpenAI",
            return_value=mock_client,
        ) as mock_openai:
            response = self.client.post(
                reverse(
                    "registration_access:anomaly_ai_analysis",
                    args=("scan", scan.pk),
                ),
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        scan.refresh_from_db()
        self.assertEqual(scan.ai_score, 87)
        self.assertEqual(scan.ai_summary, "Vérifier la chronologie des scans.")
        self.assertEqual(scan.review_status, TicketScanAttempt.REVIEW_OPEN)
        self.assertIsNotNone(scan.ai_analyzed_at)
        scan_row = (
            response.content.decode()
            .split(f'id="anomaly-scan-{scan.pk}">', 1)[1]
            .split("</article>", 1)[0]
        )
        self.assertIn(
            "L’évaluation est enregistrée. La décision finale reste humaine.",
            scan_row,
        )
        mock_openai.assert_called_once_with(
            api_key="test-key",
            base_url="https://openrouter.ai/api/v1",
            timeout=15.0,
            max_retries=1,
        )
        sent_context = json.loads(
            mock_client.chat.completions.create.call_args.kwargs["messages"][1][
                "content"
            ]
        )
        self.assertEqual(sent_context["signal_type"], "ticket_scan")
        self.assertNotIn("ticket_id", sent_context)
        self.assertNotIn("operator_id", sent_context)
        serialized_context = json.dumps(sent_context)
        self.assertNotIn(self.ticket.code, serialized_context)
        self.assertNotIn(self.user.email, serialized_context)
        self.assertNotIn(self.access_point.name, serialized_context)

    @override_settings(
        OPENROUTER_API_KEY="test-key",
        OPENROUTER_MODEL="nvidia/nemotron-3.5-lightning:free",
    )
    def test_ai_scan_retries_empty_response_and_accepts_structured_assessment(self):
        scan = TicketScanAttempt.objects.create(
            code_fingerprint="d" * 64,
            outcome=TicketScanAttempt.OUTCOME_REJECTED,
            reason="ticket_already_inside",
            anomaly_score=85,
            anomaly_reasons=[
                "Le même billet a été présenté alors qu’une visite est encore active."
            ],
        )
        self.client.force_login(self.admin)
        function_call = Mock()
        function_call.name = "submit_risk_assessment"
        function_call.arguments = (
            '{"score":82,"summary":"Le billet a été présenté pendant une visite active."}'
        )
        mock_client = Mock()
        mock_client.chat.completions.create.side_effect = [
            Mock(
                choices=[
                    Mock(
                        message=Mock(content=None, tool_calls=None),
                        finish_reason="stop",
                    )
                ]
            ),
            Mock(
                choices=[
                    Mock(
                        message=Mock(
                            content=None,
                            tool_calls=[Mock(function=function_call)],
                        ),
                        finish_reason="tool_calls",
                    )
                ]
            ),
        ]

        with patch(
            "registration_access.risk_ai.OpenAI",
            return_value=mock_client,
        ):
            response = self.client.post(
                reverse(
                    "registration_access:anomaly_ai_analysis",
                    args=("scan", scan.pk),
                ),
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        scan.refresh_from_db()
        self.assertEqual(scan.ai_score, 82)
        self.assertEqual(
            scan.ai_summary,
            "Le billet a été présenté pendant une visite active.",
        )
        self.assertEqual(mock_client.chat.completions.create.call_count, 2)
        self.assertEqual(
            mock_client.chat.completions.create.call_args.kwargs["tool_choice"],
            {
                "type": "function",
                "function": {"name": "submit_risk_assessment"},
            },
        )

    @override_settings(
        OPENROUTER_API_KEY="test-key",
        OPENROUTER_MODEL="nvidia/nemotron-3.5-lightning:free",
    )
    def test_ai_payment_triage_does_not_send_identity_or_amount(self):
        attempt = PaymentAttempt.objects.create(
            registration=self.registration,
            checkout_session_id="cs_test_ai_triage",
            amount=Decimal("25.00"),
            currency="tnd",
            charge_amount=Decimal("8.00"),
            charge_currency="usd",
            exchange_rate=Decimal("0.32"),
            status=PaymentAttempt.STATUS_REVIEW,
            anomaly_score=100,
            anomaly_reasons=[
                "Le mode, le montant ou la devise du paiement Stripe ne correspond pas à la session de test attendue."
            ],
        )
        self.client.force_login(self.admin)
        mock_client = Mock()
        mock_client.chat.completions.create.return_value.choices = [
            Mock(
                message=Mock(
                    content=(
                        '{"score":64,'
                        '"summary":"Contrôler la cohérence du signal Stripe."}'
                    ),
                    tool_calls=None,
                )
            )
        ]

        with patch(
            "registration_access.risk_ai.OpenAI",
            return_value=mock_client,
        ):
            response = self.client.post(
                reverse(
                    "registration_access:anomaly_ai_analysis",
                    args=("payment", attempt.pk),
                ),
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        attempt.refresh_from_db()
        self.assertEqual(attempt.ai_score, 64)
        self.assertEqual(attempt.review_status, PaymentAttempt.REVIEW_OPEN)
        sent_context = json.loads(
            mock_client.chat.completions.create.call_args.kwargs["messages"][1][
                "content"
            ]
        )
        self.assertEqual(sent_context["signal_type"], "payment")
        self.assertNotIn("registration_id", sent_context)
        self.assertNotIn("amount", sent_context)
        self.assertNotIn("currency", sent_context)
        self.assertNotIn(self.user.email, json.dumps(sent_context))

    @override_settings(OPENROUTER_API_KEY="")
    def test_ai_risk_triage_requires_openrouter_and_preserves_alert(self):
        scan = TicketScanAttempt.objects.create(
            code_fingerprint="b" * 64,
            outcome=TicketScanAttempt.OUTCOME_REJECTED,
            reason="unknown_ticket",
            anomaly_score=60,
            anomaly_reasons=["Plusieurs scans refusés du même code ont été détectés."],
        )
        self.client.force_login(self.admin)

        with patch("registration_access.risk_ai.OpenAI") as mock_openai:
            response = self.client.post(
                reverse(
                    "registration_access:anomaly_ai_analysis",
                    args=("scan", scan.pk),
                ),
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Configure OPENROUTER_API_KEY")
        scan.refresh_from_db()
        self.assertIsNone(scan.ai_score)
        self.assertEqual(scan.review_status, TicketScanAttempt.REVIEW_OPEN)
        mock_openai.assert_not_called()

    @override_settings(
        OPENROUTER_API_KEY="test-key",
        OPENROUTER_MODEL="nvidia/nemotron-3.5-lightning:free",
    )
    def test_ai_triage_rejects_malformed_score_without_changing_review_state(self):
        scan = TicketScanAttempt.objects.create(
            code_fingerprint="c" * 64,
            outcome=TicketScanAttempt.OUTCOME_REJECTED,
            reason="unknown_ticket",
            anomaly_score=60,
            anomaly_reasons=["Plusieurs scans refusés du même code ont été détectés."],
        )
        self.client.force_login(self.admin)
        mock_client = Mock()
        mock_client.chat.completions.create.return_value.choices = [
            Mock(
                message=Mock(
                    content='{"score":[],"summary":"Résultat invalide."}',
                    tool_calls=None,
                ),
                finish_reason="stop",
            )
        ]

        with patch(
            "registration_access.risk_ai.OpenAI",
            return_value=mock_client,
        ):
            response = self.client.post(
                reverse(
                    "registration_access:anomaly_ai_analysis",
                    args=("scan", scan.pk),
                ),
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "format attendu")
        scan.refresh_from_db()
        self.assertIsNone(scan.ai_score)
        self.assertEqual(scan.review_status, TicketScanAttempt.REVIEW_OPEN)

    @override_settings(
        OPENROUTER_API_KEY="test-key",
        OPENROUTER_BASE_URL="https://openrouter.ai/api/v1",
        OPENROUTER_MODEL="nvidia/nemotron-3.5-lightning:free",
    )
    def test_assistant_sends_only_a_predefined_topic_to_openrouter(self):
        self.client.force_login(self.user)
        mock_client = Mock()
        mock_client.chat.completions.create.return_value.choices = [
            Mock(
                message=Mock(
                    content="Le paiement de test passe par Stripe Checkout."
                )
            )
        ]
        with patch(
            "registration_access.assistant.OpenAI",
            return_value=mock_client,
        ) as mock_openai:
            response = self.client.post(
                reverse("registration_access:assistant"),
                {"topic": "payment", "question": "my private payment data"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Le paiement de test passe par Stripe Checkout.")
        mock_openai.assert_called_once_with(
            api_key="test-key",
            base_url="https://openrouter.ai/api/v1",
            timeout=15.0,
            max_retries=1,
        )
        messages = mock_client.chat.completions.create.call_args.kwargs["messages"]
        self.assertEqual(
            messages[1]["content"],
            "Comment fonctionne le paiement avec Stripe ?",
        )
        self.assertNotIn(
            "my private payment data",
            " ".join(message["content"] for message in messages),
        )
        self.assertEqual(
            mock_client.chat.completions.create.call_args.kwargs["extra_body"],
            {"reasoning": {"effort": "low"}},
        )
        self.assertEqual(
            mock_client.chat.completions.create.call_args.kwargs["max_tokens"],
            1536,
        )

    @override_settings(OPENROUTER_API_KEY="")
    def test_assistant_does_not_answer_locally_when_openrouter_is_unconfigured(self):
        self.client.force_login(self.user)
        with patch("registration_access.assistant.OpenAI") as mock_openai:
            response = self.client.post(
                reverse("registration_access:assistant"),
                {"topic": "payment"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "L’assistant OpenRouter nécessite")
        self.assertContains(response, "Configuration requise")
        self.assertNotContains(response, "Réponses immédiates activées")
        mock_openai.assert_not_called()

    @override_settings(
        OPENROUTER_API_KEY="test-key",
        OPENROUTER_MODEL="gpt-4o-mini",
    )
    def test_assistant_rejects_non_free_openrouter_models(self):
        self.client.force_login(self.user)
        with patch("registration_access.assistant.OpenAI") as mock_openai:
            response = self.client.post(
                reverse("registration_access:assistant"),
                {"topic": "payment"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "le modèle doit se terminer par")
        mock_openai.assert_not_called()

    def test_assistant_rejects_unknown_topics_without_calling_openai(self):
        self.client.force_login(self.user)
        with patch("registration_access.assistant.OpenAI") as mock_openai:
            response = self.client.post(
                reverse("registration_access:assistant"),
                {"topic": "unknown"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("topic", response.context["form"].errors)
        mock_openai.assert_not_called()

    def test_staff_can_review_anomaly_without_automatic_participant_block(self):
        attempt = PaymentAttempt.objects.create(
            registration=self.registration,
            amount=Decimal("25.00"),
            currency="tnd",
            charge_amount=Decimal("8.00"),
            charge_currency="usd",
            exchange_rate=Decimal("0.32"),
            status=PaymentAttempt.STATUS_REVIEW,
            anomaly_score=100,
            anomaly_reasons=["Test de vérification."],
        )
        self.client.force_login(self.admin)

        response = self.client.post(
            reverse(
                "registration_access:anomaly_review",
                args=["payment", attempt.pk],
            ),
            {"review_status": PaymentAttempt.REVIEW_CONFIRMED},
        )

        self.assertRedirects(response, reverse("registration_access:anomalies"))
        attempt.refresh_from_db()
        self.assertEqual(attempt.review_status, PaymentAttempt.REVIEW_CONFIRMED)
        self.assertEqual(attempt.reviewed_by, self.admin)
        self.registration.refresh_from_db()
        self.assertEqual(self.registration.status, Registration.STATUS_PENDING)

    def test_stripe_webhook_endpoint_is_available_without_login(self):
        attempt = PaymentAttempt.objects.create(
            registration=self.registration,
            checkout_session_id="cs_test_public_webhook",
            amount=Decimal("25.00"),
            currency="tnd",
            charge_amount=Decimal("8.00"),
            charge_currency="usd",
            exchange_rate=Decimal("0.32"),
        )
        event = self._paid_checkout_event(attempt, event_id="evt_test_public")
        with override_settings(STRIPE_WEBHOOK_SECRET="whsec_test"):
            with patch(
                "registration_access.views.stripe.Webhook.construct_event",
                return_value=event,
            ):
                response = self.client.post(
                    reverse("registration_access:stripe_webhook"),
                    data=b"{}",
                    content_type="application/json",
                    HTTP_STRIPE_SIGNATURE="signature",
                )

        self.assertEqual(response.status_code, 200)
        self.registration.refresh_from_db()
        self.assertEqual(self.registration.payment_status, Registration.PAYMENT_PAID)

    def test_tnd_conversion_uses_fixed_rate_and_rounds_to_usd_cents(self):
        charge_amount, exchange_rate = convert_tnd_to_usd(
            Decimal("90.00"),
            Decimal("0.32"),
        )

        self.assertEqual(charge_amount, Decimal("28.80"))
        self.assertEqual(exchange_rate, Decimal("0.32000000"))
