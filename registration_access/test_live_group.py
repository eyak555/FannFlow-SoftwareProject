"""Tests du billet en direct, de la porte connectée et de l'inscription de groupe."""

import io
import json
import time
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openai import OpenAIError
from openpyxl import Workbook
from PIL import Image

from events_program.models import Event

from .group_import import read_guest_list, review_guests
from .live_tickets import STEP_SECONDS, create_live_token, create_pdf_token
from .models import (
    AccessPoint,
    Attendance,
    PaymentAttempt,
    Registration,
    Ticket,
    TicketScanAttempt,
)
from .services import create_registration_ticket
from .presentation import journey
from .stripe_payments import process_stripe_webhook_event
from .venue_plan import venue_plans


class BaseCase(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.user = users.create_user(
            email="leader@example.test", first_name="Lina", last_name="Leader", password="x"
        )
        self.other = users.create_user(
            email="other@example.test", first_name="Omar", last_name="Other", password="x"
        )
        self.admin = users.create_superuser(
            email="admin@example.test", first_name="Admin", last_name="Fann", password="x"
        )
        self.event = self.make_event()

    def make_event(self, **values):
        now = timezone.now()
        return Event.objects.create(**{
            "title": "Festival",
            "description": "Test",
            "event_type": Event.EventType.FESTIVAL,
            "start_date": now + timedelta(days=5),
            "end_date": now + timedelta(days=6),
            "registration_deadline": now + timedelta(days=4),
            "capacity": 20,
            "ticket_price": Decimal("0"),
            "vip_ticket_price": Decimal("0"),
            "location": "Tunis",
            "status": Event.Status.PUBLISHED,
            **values,
        })


class LiveTicketTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.registration = Registration.objects.create(
            user=self.user,
            event_id=self.event.pk,
            status=Registration.STATUS_CONFIRMED,
            payment_status=Registration.PAYMENT_NOT_REQUIRED,
            ticket_type="vip",
        )
        self.ticket = Ticket.objects.create(
            registration=self.registration, price=0, category="vip"
        )
        self.gate = AccessPoint.objects.create(event=self.event, name="Nord")

    def scan(self, code, **values):
        self.client.force_login(self.admin)
        return self.client.post(
            reverse("registration_access:attendance_check_in"),
            {
                "event": self.event.pk,
                "entry_point": self.gate.pk,
                "code": code,
                "source": "camera",
                **values,
            },
        )

    def test_fresh_code_opens_the_gate_once(self):
        data = self.scan(create_live_token(self.ticket)).json()
        self.assertTrue(data["accepted"])
        self.assertEqual(data["name"], "Lina Leader")
        again = self.scan(create_live_token(self.ticket)).json()
        self.assertFalse(again["accepted"])
        self.assertEqual(again["reason"], "ticket_already_inside")
        self.assertEqual(Attendance.objects.count(), 1)

    def test_screenshot_is_refused_and_reported(self):
        old = create_live_token(self.ticket, now=time.time() - 60)
        data = self.scan(old).json()
        self.assertFalse(data["accepted"])
        self.assertEqual(data["title"], "Capture d’écran détectée")
        self.assertIn("analysis_url", data)
        attempt = TicketScanAttempt.objects.get()
        self.assertEqual((attempt.ticket, attempt.reason), (self.ticket, "expired_code"))
        self.assertGreaterEqual(attempt.anomaly_score, 50)
        self.scan(old)
        self.assertGreater(
            TicketScanAttempt.objects.first().anomaly_score, attempt.anomaly_score
        )
        self.assertFalse(Attendance.objects.exists())

    def test_code_is_tolerated_only_briefly_after_renewal(self):
        start = 1_800_000_000 // STEP_SECONDS * STEP_SECONDS
        token = create_live_token(self.ticket, now=start)
        with patch("registration_access.live_tickets.time.time", return_value=start + 21):
            self.assertFalse(self.scan(token).json()["accepted"])
        with patch("registration_access.live_tickets.time.time", return_value=start + 19):
            self.assertTrue(self.scan(token).json()["accepted"])

    def test_forged_future_and_static_codes_are_refused(self):
        token = create_live_token(self.ticket)
        head, signature = token.rsplit(".", 1)
        flipped = ("A" if signature[0] != "A" else "B") + signature[1:]
        for code, reason in (
            (f"{head}.{flipped}", "forged_code"),
            ("FL.1.²." + signature, "forged_code"),
            ("FL.x", "forged_code"),
            (self.ticket.code, "static_code"),
        ):
            with self.subTest(code=code):
                self.assertEqual(self.scan(code).json()["reason"], reason)
        self.assertFalse(Attendance.objects.exists())

    def test_pdf_opens_the_gate_after_identity_check(self):
        code = create_pdf_token(self.ticket)
        data = self.scan(code).json()
        self.assertTrue(data["verify"])
        self.assertEqual(data["name"], "Lina Leader")
        self.assertFalse(Attendance.objects.exists())
        self.assertFalse(TicketScanAttempt.objects.exists())
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.STATUS_AVAILABLE)

        refused = self.scan(code, identity_refused="on").json()
        self.assertEqual(refused["reason"], "identity_mismatch")
        self.assertIn("analysis_url", refused)
        self.assertEqual(TicketScanAttempt.objects.get().ticket, self.ticket)

        self.assertTrue(self.scan(code, identity_checked="on").json()["accepted"])
        # La copie du même PDF est bloquée avant même le contrôle d'identité.
        self.assertEqual(self.scan(code).json()["reason"], "ticket_already_inside")

    def test_exit_is_scanned_like_the_entry(self):
        code = create_live_token(self.ticket)
        early = self.scan(code, passage="exit").json()
        self.assertEqual(early["reason"], "not_inside")
        self.scan(code)
        old = create_live_token(self.ticket, now=time.time() - 60)
        self.assertEqual(self.scan(old, passage="exit").json()["reason"], "expired_code")
        data = self.scan(code, passage="exit").json()
        self.assertTrue(data["accepted"] and data["exit"])
        self.assertEqual((data["name"], data["on_site"]), ("Lina Leader", 0))
        attendance = Attendance.objects.get()
        self.assertEqual(attendance.exit_point, self.gate)
        self.assertIsNotNone(attendance.check_out)
        self.assertEqual(self.scan(code, passage="exit").json()["reason"], "not_inside")
        # Après une sortie, le billet permet de revenir.
        self.assertTrue(self.scan(code).json()["accepted"])

    def test_pdf_exit_needs_no_identity_check(self):
        self.scan(create_live_token(self.ticket))
        data = self.scan(create_pdf_token(self.ticket), passage="exit").json()
        self.assertTrue(data["exit"])

    def test_each_door_works_only_in_its_direction(self):
        code = create_live_token(self.ticket)
        self.gate.direction = AccessPoint.DIRECTION_EXIT
        self.gate.save()
        self.assertEqual(self.scan(code).json()["reason"], "form")
        self.gate.direction = AccessPoint.DIRECTION_ENTRY
        self.gate.save()
        self.assertTrue(self.scan(code).json()["accepted"])
        self.assertEqual(self.scan(code, passage="exit").json()["reason"], "form")

    def test_manual_exit_by_number(self):
        self.scan(create_live_token(self.ticket))
        response = self.client.post(
            reverse("registration_access:attendance_check_in"),
            {"event": self.event.pk, "entry_point": self.gate.pk,
             "code": self.ticket.code, "passage": "exit"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIsNotNone(Attendance.objects.get().check_out)

    def test_forged_pdf_code_is_refused(self):
        code = create_pdf_token(self.ticket)
        for value in (code[:-1] + ("A" if code[-1] != "A" else "B"), "FP.1", "FP.x.y"):
            with self.subTest(value=value):
                self.assertEqual(
                    self.scan(value, identity_checked="on").json()["reason"], "forged_code"
                )

    def test_open_ticket_receives_codes_in_advance(self):
        self.client.force_login(self.user)
        url = reverse("registration_access:my_ticket_detail", args=[self.ticket.pk])
        self.assertNotIn("reserve", self.client.get(url + "?live=1").json())
        data = self.client.get(url + "?live=1&reserve=1").json()
        self.assertEqual(len(data["reserve"]), 20)
        self.assertEqual(len(set(data["reserve"])), 20)

    def test_manual_number_requires_identity_check(self):
        self.client.force_login(self.admin)
        url = reverse("registration_access:attendance_check_in")
        data = {
            "event": self.event.pk,
            "entry_point": self.gate.pk,
            "code": self.ticket.code,
        }
        self.assertContains(self.client.post(url, data), "vérifiez d’abord l’identité")
        self.assertFalse(Attendance.objects.exists())
        self.assertEqual(
            self.client.post(url, {**data, "identity_checked": "on"}).status_code, 302
        )

    def test_only_the_owner_gets_the_live_code(self):
        url = reverse("registration_access:my_ticket_detail", args=[self.ticket.pk])
        self.client.force_login(self.user)
        response = self.client.get(url, {"live": 1})
        self.assertEqual(response.json()["state"], "ready")
        self.assertIn("no-store", response["Cache-Control"])
        self.scan(create_live_token(self.ticket))
        self.client.force_login(self.user)
        inside = self.client.get(url, {"live": 1}).json()
        self.assertEqual(inside["state"], "inside")
        self.assertIn("qr", inside)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url, {"live": 1}).status_code, 404)

    def test_participant_cannot_use_the_gate(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("registration_access:attendance_check_in"), {})
        self.assertEqual(response.status_code, 403)

    def test_analysis_can_be_read_by_the_gate(self):
        url = self.scan(create_live_token(self.ticket, now=1000)).json()["analysis_url"]
        with patch(
            "registration_access.views.analyze_risk_alert",
            return_value={"score": 80, "summary": "Code expiré présenté."},
        ):
            data = self.client.post(url, headers={"Accept": "application/json"}).json()
        self.assertEqual(data, {"ok": True, "score": 80, "message": "Code expiré présenté."})


def ai_response(guests):
    call = SimpleNamespace(
        function=SimpleNamespace(
            name="submit_guests", arguments=json.dumps({"guests": guests})
        )
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))]
    )


@override_settings(OPENROUTER_API_KEY="", OPENROUTER_MODEL="test/model:free")
class GroupRegistrationTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.url = reverse("registration_access:registration_request") + "?groupe=1"

    def post_import(self, **values):
        return self.client.post(self.url, {
            "step": "import", "event": self.event.pk, "group_name": "Classe 4B", **values,
        })

    def post_create(self, guests, included=None, event=None):
        rows = [str(index) for index in range(len(guests))]
        return self.client.post(self.url, {
            "step": "create",
            "event": (event or self.event).pk,
            "group_name": "Classe 4B",
            "row": rows,
            "name": [guest[0] for guest in guests],
            "email": [guest[1] for guest in guests],
            "ticket_type": [guest[2] for guest in guests],
            "included": rows if included is None else included,
        })

    def test_excel_without_ai_is_read_directly(self):
        book = Workbook()
        for row in (
            ["Prénom", "Nom", "E-mail", "Billet"],
            ["Sami", "Trabelsi", "sami@mail.tn", "VIP"],
            ["LEILA", "BEN AMOR", None, None],
        ):
            book.active.append(row)
        output = io.BytesIO()
        book.save(output)
        response = self.post_import(
            guest_file=SimpleUploadedFile("liste.xlsx", output.getvalue())
        )
        self.assertContains(response, "Lecture directe, sans IA")
        self.assertEqual(
            [(g["name"], g["email"], g["ticket_type"]) for g in response.context["guests"]],
            [("Sami Trabelsi", "sami@mail.tn", "vip"), ("Leila Ben Amor", "", "standard")],
        )
        self.assertFalse(Registration.objects.exists())

    @override_settings(OPENROUTER_API_KEY="key")
    @patch("registration_access.group_import.OpenAI")
    def test_ai_list_is_checked_and_invented_email_removed(self, client):
        client.return_value.chat.completions.create.return_value = ai_response([
            {"name": "Sami Trabelsi", "email": "sami@mail.tn", "ticket_type": "vip"},
            {"name": "Leila Amor", "email": "leila@invented.tn", "ticket_type": "gold"},
            {"name": "Trabelsi Sami", "email": "", "ticket_type": "standard"},
        ])
        guests, source = read_guest_list(text="sami trabelsi sami@mail.tn vip, leila...")
        self.assertEqual(source, "ai")
        self.assertEqual(guests[1]["email"], "")
        self.assertEqual(guests[1]["ticket_type"], "standard")
        self.assertEqual(
            [g["status"] for g in review_guests(guests, self.user, self.event)],
            ["ready", "ready", "duplicate"],
        )

    @override_settings(OPENROUTER_API_KEY="key")
    @patch("registration_access.group_import.OpenAI")
    def test_photo_uses_free_vision_models_and_tries_the_next_one(self, client):
        create = client.return_value.chat.completions.create
        create.side_effect = [
            OpenAIError("busy"),
            ai_response([{"name": "Sami Trabelsi", "email": "", "ticket_type": "vip"}]),
        ]
        output = io.BytesIO()
        Image.new("RGB", (60, 60), "white").save(output, format="PNG")
        response = self.post_import(
            guest_file=SimpleUploadedFile("liste.png", output.getvalue(), "image/png")
        )
        self.assertContains(response, "Lu par l’IA")
        self.assertTrue(
            all("free" in call.kwargs["model"] for call in create.call_args_list)
        )
        self.assertEqual(create.call_count, 2)

    @override_settings(OPENROUTER_API_KEY="key")
    @patch("registration_access.group_import.OpenAI")
    def test_photo_failure_says_why(self, client):
        create = client.return_value.chat.completions.create
        output = io.BytesIO()
        Image.new("RGB", (60, 60), "white").save(output, format="PNG")

        def http_error(status):
            error = OpenAIError("refused")
            error.status_code = status
            return error

        busy = SimpleNamespace(choices=None, error={"code": 429, "message": "busy"})
        for outcome, text, calls in (
            (http_error(401), "clé OpenRouter est refusée", 1),
            (http_error(404), "openrouter.ai/settings/privacy", 5),
            (http_error(429), "saturés", 5),
            ([busy] * 5, "saturés", 5),
            ([busy] + [http_error(503)] * 4, "gemma-4-31b-it : 429", 5),
            ([ai_response([])] * 5, "Aucun nom", 5),
        ):
            with self.subTest(text=text):
                create.reset_mock()
                create.side_effect = outcome
                response = self.post_import(
                    guest_file=SimpleUploadedFile("liste.png", output.getvalue(), "image/png")
                )
                self.assertContains(response, text)
                self.assertEqual(create.call_count, calls)

    @override_settings(OPENROUTER_API_KEY="key")
    @patch("registration_access.group_import.OpenAI")
    def test_text_falls_back_to_direct_reading_when_ai_fails(self, client):
        client.return_value.chat.completions.create.side_effect = OpenAIError("down")
        guests, source = read_guest_list(text="1. sami trabelsi sami@mail.tn VIP\n- Leila Amor")
        self.assertEqual(source, "local")
        self.assertEqual([g["name"] for g in guests], ["Sami Trabelsi", "Leila Amor"])

    def test_bad_files_show_an_error(self):
        for name in ("a.xlsx", "a.png", "a.pdf"):
            with self.subTest(name=name):
                response = self.post_import(guest_file=SimpleUploadedFile(name, b"nope"))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["step"], 1)
                self.assertTrue(response.context["form"].non_field_errors())

    def test_free_group_is_created_and_confirmed(self):
        response = self.post_create([
            ("Sami Trabelsi", "sami@mail.tn", "vip"),
            ("Sami Trabelsi", "", "standard"),
            ("Leila Amor", "", "standard"),
        ], included=["0", "2"])
        self.assertRedirects(response, self.url + "&termine=1")
        self.assertEqual(
            list(Registration.objects.order_by("pk").values_list("guest_name", "status")),
            [("Sami Trabelsi", "confirmed"), ("Leila Amor", "confirmed")],
        )
        self.assertEqual(Ticket.objects.filter(status="available").count(), 2)
        done = self.client.get(self.url + "&termine=1")
        self.assertContains(done, "Leila Amor")
        first = self.client.get(reverse(
            "registration_access:my_ticket_detail", args=[Ticket.objects.earliest("pk").pk]
        ))
        self.assertContains(first, "Billet 1 sur 2")
        # Les guests déjà inscrits sont signalés à la prochaine importation.
        again = self.post_import(guest_text="Leila Amor")
        self.assertEqual(again.context["guests"][0]["status"], "duplicate")

    def test_group_is_all_or_nothing_when_seats_run_out(self):
        event = self.make_event(capacity=1)
        response = self.post_create(
            [("Sami Trabelsi", "", "vip"), ("Leila Amor", "", "vip")], event=event
        )
        self.assertContains(response, "Il reste 1 place(s) pour 2 invités")
        self.assertFalse(Registration.objects.exists())

    def test_missing_name_blocks_creation(self):
        response = self.post_create([("", "a@b.tn", "vip")])
        self.assertContains(response, "lignes en rouge")
        self.assertFalse(Registration.objects.exists())

    def test_paid_group_waits_for_payment(self):
        event = self.make_event(ticket_price=Decimal("20"))
        self.post_create([("Leila Amor", "", "standard")], event=event)
        registration = Registration.objects.get()
        self.assertEqual(registration.status, "pending")
        self.assertContains(self.client.get(self.url + "&termine=1"), "billet par billet")

    def test_age_restricted_event_needs_confirmation(self):
        event = self.make_event(minimum_age=18)
        preview = self.client.post(self.url, {
            "step": "import", "event": event.pk, "group_name": "4B",
            "guest_text": "Leila Amor",
        })
        self.assertContains(preview, 'name="age_confirmed"')
        self.assertContains(preview, "À partir de 18 ans")
        data = {
            "step": "create", "event": event.pk, "group_name": "4B",
            "included": ["1"], "row": ["1"], "name": ["Leila Amor"],
            "email": [""], "ticket_type": ["standard"],
        }
        self.assertContains(self.client.post(self.url, data), "Confirmez que tous")
        self.assertFalse(Registration.objects.exists())
        response = self.client.post(self.url, {**data, "age_confirmed": "on"})
        self.assertRedirects(response, self.url + "&termine=1")
        self.assertEqual(Registration.objects.get().guest_name, "Leila Amor")

    def test_closed_events_are_not_offered(self):
        type(self.event).objects.update(registration_deadline=timezone.now())
        self.assertContains(self.client.get(self.url), "Aucun événement ouvert")


@override_settings(
    STRIPE_SECRET_KEY="sk_test_x", STRIPE_CURRENCY="usd", TND_TO_USD_RATE="0.32",
    OPENROUTER_API_KEY="",
)
@patch("registration_access.stripe_payments.stripe.checkout.Session")
class GroupPaymentTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.event = self.make_event(
            ticket_price=Decimal("20"), vip_ticket_price=Decimal("50")
        )
        self.registrations = []
        for name, kind in (("Sami", "vip"), ("Leila", "standard"), ("Nour", "standard")):
            registration = Registration.objects.create(
                user=self.user, event_id=self.event.pk, ticket_type=kind,
                group_name="4B", guest_name=name,
            )
            create_registration_ticket(registration)
            self.registrations.append(registration)
        self.url = reverse(
            "registration_access:registration_confirm", args=[self.registrations[0].pk]
        )

    def start(self, session, session_id, group=True):
        session.create.return_value = SimpleNamespace(
            id=session_id, url="https://checkout.stripe.test/" + session_id
        )
        response = self.client.post(self.url + ("?groupe=1" if group else ""))
        self.assertRedirects(
            response, "https://checkout.stripe.test/" + session_id,
            fetch_redirect_response=False,
        )
        return PaymentAttempt.objects.get(checkout_session_id=session_id)

    def finish(self, attempt, amount=None):
        with self.captureOnCommitCallbacks(execute=True):
            process_stripe_webhook_event({
                "id": f"evt_{attempt.pk}",
                "type": "checkout.session.completed",
                "data": {"object": {
                    "id": attempt.checkout_session_id,
                    "livemode": False,
                    "amount_total": amount or int(attempt.charge_amount * 100),
                    "currency": "usd",
                    "payment_status": "paid",
                    "payment_intent": "pi_1",
                    "metadata": {"payment_attempt_id": str(attempt.pk)},
                }},
            })
        attempt.refresh_from_db()

    def test_choice_is_offered_with_both_amounts(self, session):
        group = self.client.get(self.url + "?groupe=1")
        self.assertContains(group, "Tout le groupe")
        self.assertContains(group, "Ce billet seulement")
        self.assertEqual(group.context["total_amount"], Decimal("90"))
        self.assertEqual(self.client.get(self.url).context["total_amount"], Decimal("50"))
        tickets = self.client.get(reverse("registration_access:my_tickets"))
        self.assertContains(tickets, "Payer tout le groupe")

    def test_one_payment_activates_every_ticket(self, session):
        attempt = self.start(session, "cs_group")
        self.assertEqual(attempt.amount, Decimal("90"))
        self.assertEqual(
            session.create.call_args.kwargs["line_items"][0]["price_data"]["unit_amount"],
            2880,
        )
        self.finish(attempt)
        self.assertEqual(attempt.status, "paid")
        self.assertEqual(Ticket.objects.filter(status="available").count(), 3)
        self.assertEqual(Registration.objects.filter(payment_status="paid").count(), 3)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(len(mail.outbox[0].attachments), 3)
        result = self.client.get(
            reverse("registration_access:payment_result") + "?session_id=cs_group"
        )
        self.assertContains(result, "Les 3 billets sont prêts")
        pdf = self.client.get(
            reverse("registration_access:ticket_pdf", args=[Ticket.objects.first().pk])
            + "?groupe=1"
        )
        self.assertEqual(pdf.content.count(b"/Type /Page\n"), 3)

    def test_wrong_amount_activates_nothing(self, session):
        attempt = self.start(session, "cs_group")
        self.finish(attempt, amount=100)
        self.assertEqual(attempt.status, "review")
        self.assertFalse(Ticket.objects.filter(status="available").exists())

    def test_changing_choice_closes_the_other_checkout(self, session):
        first = self.start(session, "cs_group")
        session.retrieve.return_value = SimpleNamespace(
            status="open", url="https://checkout.stripe.test/cs_group"
        )
        single = self.start(session, "cs_single", group=False)
        session.expire.assert_called_once_with("cs_group")
        first.refresh_from_db()
        self.assertEqual((first.status, first.failure_code), ("expired", "checkout_replaced"))
        self.assertEqual(first.anomaly_score, 0)
        self.finish(single)
        self.assertEqual(Ticket.objects.filter(status="available").count(), 1)
        # Le groupe ne contient plus que les billets encore à payer.
        self.url = reverse(
            "registration_access:registration_confirm", args=[self.registrations[1].pk]
        )
        self.assertEqual(self.start(session, "cs_rest").amount, Decimal("40"))

    def test_same_choice_reuses_the_open_checkout(self, session):
        self.start(session, "cs_group")
        session.retrieve.return_value = SimpleNamespace(
            status="open", url="https://checkout.stripe.test/cs_group"
        )
        self.start(session, "cs_group")
        self.assertEqual(session.create.call_count, 1)

    def test_cancelling_a_guest_closes_the_group_checkout(self, session):
        self.start(session, "cs_group")
        self.client.post(reverse(
            "registration_access:registration_cancel", args=[self.registrations[2].pk]
        ))
        session.expire.assert_called_once_with("cs_group")
        self.assertEqual(self.start(session, "cs_new").amount, Decimal("70"))

    def test_someone_else_cannot_pay_the_group(self, session):
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(self.url + "?groupe=1").status_code, 404)
        session.create.assert_not_called()


class VenuePlanTests(BaseCase):
    def add(self, name, **values):
        return AccessPoint.objects.create(event=self.event, name=name, **values)

    def angles(self):
        return {point["name"]: point["angle"] for point in venue_plans()[0]["points"]}

    def test_doors_are_placed_by_name_and_never_overlap(self):
        self.add("Porte Nord")
        self.add("P2", location="Porte Sude")
        self.add("Entrée Nord-Ouest")
        self.add("Choisie", plan_angle=90)
        for index in range(4):
            self.add(f"Libre {index}")
        angles = self.angles()
        self.assertEqual(
            (angles["Porte Nord"], angles["P2"], angles["Entrée Nord-Ouest"], angles["Choisie"]),
            (0, 180, 315, 90),
        )
        values = sorted(angles.values())
        gaps = [b - a for a, b in zip(values, values[1:] + [values[0] + 360])]
        self.assertGreaterEqual(min(gaps), 26)

    def test_plan_counts_and_access(self):
        door = self.add("Porte Nord")
        registration = Registration.objects.create(
            user=self.user, event_id=self.event.pk, status="confirmed",
            payment_status=Registration.PAYMENT_NOT_REQUIRED,
        )
        ticket = Ticket.objects.create(registration=registration, price=0)
        Attendance.objects.create(ticket=ticket, entry_point=door, check_in=timezone.now())
        url = reverse("registration_access:entity_list", args=["access-points"])
        self.client.force_login(self.user)
        self.assertNotEqual(self.client.get(url, {"plan": 1}).status_code, 200)
        self.client.force_login(self.admin)
        plan = self.client.get(url, {"plan": 1}).json()["plans"][0]
        self.assertEqual((plan["inside"], plan["points"][0]["entered"]), (1, 1))
        for page in (
            url,
            reverse("registration_access:entity_detail", args=["access-points", door.pk]),
            reverse("registration_access:entity_create", args=["access-points"]),
            reverse("registration_access:entity_update", args=["access-points", door.pk]),
        ):
            self.assertContains(self.client.get(page), "data-plan-canvas")

    def test_position_is_saved_from_the_form(self):
        self.client.force_login(self.admin)
        data = {"event": self.event.pk, "name": "Est", "direction": "both", "plan_angle": "400"}
        url = reverse("registration_access:entity_create", args=["access-points"])
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.client.post(url, {**data, "plan_angle": "75"})
        self.assertEqual(AccessPoint.objects.get().plan_angle, 75)


class PresentationTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.door = AccessPoint.objects.create(event=self.event, name="Porte Nord")
        self.registration = Registration.objects.create(
            user=self.user, event_id=self.event.pk, status="confirmed",
            payment_status=Registration.PAYMENT_NOT_REQUIRED,
            ticket_type="vip", group_name="Classe 4B", guest_name="Nour Ben Hamdi",
        )
        self.ticket = Ticket.objects.create(
            registration=self.registration, price=0, category="vip"
        )

    def enter(self, hours=0, **values):
        return Attendance.objects.create(
            ticket=self.ticket, entry_point=self.door,
            check_in=timezone.now() - timedelta(hours=hours), **values,
        )

    def test_every_page_shows_names_instead_of_numbers(self):
        attendance = self.enter()
        self.client.force_login(self.admin)
        pages = [
            reverse("registration_access:attendance_report"),
            reverse("registration_access:attendance_check_out", args=[attendance.pk]),
        ]
        for entity, item in (
            ("registrations", self.registration), ("tickets", self.ticket),
            ("attendances", attendance), ("access-points", self.door),
        ):
            pages.append(reverse("registration_access:entity_list", args=[entity]))
            for action in ("detail", "update", "delete"):
                pages.append(
                    reverse(f"registration_access:entity_{action}", args=[entity, item.pk])
                )
        for page in pages:
            with self.subTest(page=page):
                response = self.client.get(page)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, f"Événement {self.event.pk}<")
                self.assertNotContains(response, "Sprint 2")
        self.assertContains(self.client.get(pages[2]), self.event.title)

    def test_guest_initials_come_from_the_guest(self):
        self.assertEqual(self.registration.participant_initials, "NH")

    def test_report_counts_each_ticket_once(self):
        self.enter(hours=3, check_out=timezone.now() - timedelta(hours=2))
        self.enter()
        self.client.force_login(self.admin)
        response = self.client.get(reverse("registration_access:attendance_report"))
        row = response.context["report_rows"][0]
        self.assertEqual((row["entered"], row["came"], row["rate"]), (2, 1, 100))
        doors = self.client.get(
            reverse("registration_access:entity_list", args=["access-points"])
        )
        self.assertEqual(doors.context["access_point_stats"]["total"], 1)

    def test_journey_follows_the_registration(self):
        states = lambda: [step["state"] for step in journey(self.registration, self.visits)]
        self.visits = []
        self.assertEqual(states(), ["done", "done", "done", "todo"])
        self.visits = [self.enter()]
        self.assertEqual(states()[-1], "current")
        self.registration.status = "pending"
        self.registration.payment_status = "pending"
        self.assertEqual(states()[1:3], ["current", "todo"])
        self.registration.status = "cancelled"
        self.assertEqual(states()[1], "stopped")

    def test_home_shows_the_next_ticket(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("registration_access:home"))
        self.assertEqual(response.context["next_ticket"], self.ticket)
        self.assertContains(response, "Votre prochaine sortie")

    def test_director_dashboard_uses_current_attendance_fields(self):
        User = get_user_model()
        director = User.objects.create_user(
            email="director@example.test", password="demo-pass-1",
            first_name="Dali", last_name="Directeur",
        )
        director.business_role = User.BusinessRole.DIRECTOR
        director.save()
        self.enter()
        Event.objects.filter(pk=self.event.pk).update(capacity=1)
        self.client.force_login(director)
        response = self.client.get(reverse("users_teams:home"))
        self.assertContains(response, f"{self.event.title} : 1/1 sur place")
        self.assertContains(response, "Porte Nord")
        self.assertContains(response, f"Nour Ben Hamdi s’est inscrit·e à {self.event.title}")
