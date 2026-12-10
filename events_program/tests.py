import json
import os
import tempfile
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import MagicMock, patch
from urllib.error import URLError

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from registration_access.forms import ParticipantRegistrationForm
from registration_access.models import AccessPoint, Attendance, Registration, Ticket
from resources_operations.models import Venue
from .forms import ActivityForm, EventForm
from .models import Activity, Event, Speaker


class EventProgramTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.organizer = user_model.objects.create_user(
            email="organizer@example.test",
            first_name="Ada",
            last_name="Organizer",
            password="test-password",
            business_role=user_model.BusinessRole.ORGANIZER,
        )
        self.participant = user_model.objects.create_user(
            email="participant@example.test",
            first_name="Sam",
            last_name="Participant",
            password="test-password",
        )
        self.client.force_login(self.organizer)
        self.now = timezone.now()
        self.media_dir = tempfile.TemporaryDirectory()
        self.media_settings = override_settings(MEDIA_ROOT=self.media_dir.name)
        self.media_settings.enable()
        self.addCleanup(self.media_settings.disable)
        self.addCleanup(self.media_dir.cleanup)

    def make_event(self, **kwargs):
        defaults = {
            "title": "Festival de printemps",
            "description": "Un rendez-vous culturel.",
            "event_type": Event.EventType.FESTIVAL,
            "category": Event.Category.MUSIC,
            "start_date": self.now + timedelta(days=5),
            "end_date": self.now + timedelta(days=6),
            "registration_deadline": self.now + timedelta(days=4),
            "capacity": 250,
            "ticket_price": Decimal("12.50"),
            "location": "Tunis",
            "director": self.organizer,
            "status": Event.Status.PUBLISHED,
        }
        defaults.update(kwargs)
        return Event.objects.create(**defaults)

    def uploaded_image(self, name="poster.png", color=(65, 110, 150)):
        image_buffer = BytesIO()
        Image.new("RGB", (4, 3), color=color).save(image_buffer, format="PNG")
        return SimpleUploadedFile(name, image_buffer.getvalue(), content_type="image/png")

    def event_form_payload(self, title="Nouvel événement"):
        start = timezone.localtime(self.now + timedelta(days=4))
        end = timezone.localtime(self.now + timedelta(days=5))
        deadline = timezone.localtime(self.now + timedelta(days=3))
        return {
            "title": title,
            "description": "Description complète.",
            "event_type": Event.EventType.CONCERT,
            "category": Event.Category.HACKATHON,
            "start_date": start.strftime("%Y-%m-%dT%H:%M"),
            "end_date": end.strftime("%Y-%m-%dT%H:%M"),
            "registration_deadline": deadline.strftime("%Y-%m-%dT%H:%M"),
            "capacity": 100,
            "ticket_price": "5.00",
            "vip_ticket_price": "15.00",
            "location": "Salle principale",
            "director": self.organizer.pk,
            "status": Event.Status.PUBLISHED,
        }

    def test_event_crud_is_connected_to_active_users_and_validates_dates(self):
        self.assertIn(
            self.organizer,
            EventForm().fields["director"].queryset,
        )
        self.assertNotIn(
            self.participant,
            EventForm().fields["director"].queryset,
        )

        invalid = EventForm(
            data={
                "title": "Dates incohérentes",
                "description": "Description",
                "event_type": Event.EventType.CONCERT,
                "category": "",
                "start_date": (self.now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),
                "end_date": (self.now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
                "registration_deadline": (self.now + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M"),
                "capacity": 10,
                "ticket_price": "0.00",
                "location": "Tunis",
                "director": self.organizer.pk,
                "status": Event.Status.DRAFT,
            }
        )
        self.assertFalse(invalid.is_valid())
        self.assertIn("end_date", invalid.errors)
        self.assertIn("registration_deadline", invalid.errors)

        self.assertEqual(self.client.get(reverse("events_program:entity_list", args=["events"])).status_code, 200)
        event = self.make_event()
        detail = self.client.get(
            reverse("events_program:entity_detail", args=["events", event.pk])
        )
        self.assertContains(detail, "Festival de printemps")
        delete_url = reverse("events_program:entity_delete", args=["events", event.pk])
        self.assertEqual(self.client.post(delete_url).status_code, 302)
        self.assertFalse(Event.objects.filter(pk=event.pk).exists())

    def test_event_can_be_created_through_the_crud_form(self):
        response = self.client.post(
            reverse("events_program:entity_create", args=["events"]),
            self.event_form_payload(),
        )
        self.assertEqual(response.status_code, 302)
        event = Event.objects.get(title="Nouvel événement")
        self.assertEqual(event.director, self.organizer)
        self.assertEqual(event.ticket_price, Decimal("5.00"))
        self.assertEqual(event.vip_ticket_price, Decimal("15.00"))

    def test_event_can_reference_a_venue_from_resources_module(self):
        venue = Venue.objects.create(
            name="Théâtre municipal",
            address="Place du Théâtre",
            city="Sousse",
            latitude=Decimal("35.8256"),
            longitude=Decimal("10.6369"),
        )
        response = self.client.post(
            reverse("events_program:entity_create", args=["events"]),
            {**self.event_form_payload("Concert à Sousse"), "venue": venue.pk},
        )

        self.assertEqual(response.status_code, 302)
        event = Event.objects.get(title="Concert à Sousse")
        self.assertEqual(event.venue, venue)
        detail = self.client.get(event.get_absolute_url())
        self.assertContains(detail, venue.name)
        self.assertContains(detail, venue.city)
        self.assertContains(detail, "data-event-location-map")
        self.assertContains(
            self.client.get(event.get_absolute_url()),
            "data-event-location-map",
        )

    def test_geocode_search_returns_only_tunisian_results_and_caches_response(self):
        cache.clear()
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(
            [
                {
                    "lat": "36.8000",
                    "lon": "10.1800",
                    "name": "Tunis",
                    "display_name": "Tunis, Tunisie",
                    "address": {
                        "country_code": "tn",
                        "city": "Tunis",
                        "road": "Avenue Habib Bourguiba",
                    },
                },
                {
                    "lat": "48.8566",
                    "lon": "2.3522",
                    "display_name": "Paris, France",
                    "address": {"country_code": "fr"},
                },
            ]
        ).encode("utf-8")
        with patch("events_program.views.urlopen", return_value=response) as urlopen:
            response_data = self.client.get(
                reverse("events_program:geocode"),
                {"q": "Tunis"},
            ).json()
            cached_data = self.client.get(
                reverse("events_program:geocode"),
                {"q": "Tunis"},
            ).json()

        self.assertEqual(len(response_data["results"]), 1)
        self.assertEqual(response_data, cached_data)
        self.assertTrue(response_data["results"][0]["token"])
        self.assertIn("countrycodes=tn", urlopen.call_args.args[0].full_url)
        urlopen.assert_called_once()

    def test_geocode_throttles_uncached_queries_and_rejects_out_of_bounds_points(self):
        cache.clear()
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b"[]"
        with patch("events_program.views.urlopen", return_value=response) as urlopen:
            first = self.client.get(
                reverse("events_program:geocode"),
                {"q": "Tunis"},
            )
            throttled = self.client.get(
                reverse("events_program:geocode"),
                {"q": "Sousse"},
            )
            outside_tunisia = self.client.get(
                reverse("events_program:geocode"),
                {"reverse": "1", "lat": "48.8566", "lon": "2.3522"},
            )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(throttled.status_code, 429)
        self.assertEqual(throttled["Retry-After"], "1")
        self.assertEqual(outside_tunisia.status_code, 400)
        self.assertEqual(urlopen.call_count, 1)

    def test_geocode_reports_service_network_errors(self):
        cache.clear()
        with patch(
            "events_program.views.urlopen",
            side_effect=URLError("service unavailable"),
        ):
            response = self.client.get(
                reverse("events_program:geocode"),
                {"q": "Tunis"},
            )

        self.assertEqual(response.status_code, 502)
        self.assertIn("Impossible de joindre", response.json()["error"])

    def test_verified_map_location_creates_venue_and_invalid_token_is_rejected(self):
        cache.clear()
        reverse_result = {
            "lat": "36.800000",
            "lon": "10.180000",
            "name": "Tunis",
            "display_name": "Avenue Habib Bourguiba, Tunis, Tunisie",
            "address": {
                "country_code": "tn",
                "city": "Tunis",
                "road": "Avenue Habib Bourguiba",
            },
        }
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps(reverse_result).encode("utf-8")
        with patch("events_program.views.urlopen", return_value=response):
            verified_location = self.client.get(
                reverse("events_program:geocode"),
                {"reverse": "1", "lat": "36.8", "lon": "10.18"},
            ).json()

        response = self.client.post(
            reverse("events_program:entity_create", args=["events"]),
            {
                **self.event_form_payload("Événement cartographié"),
                "location": verified_location["name"],
                "selected_latitude": verified_location["latitude"],
                "selected_longitude": verified_location["longitude"],
                "location_token": verified_location["token"],
                "new_venue_address": verified_location["address"],
                "new_venue_city": verified_location["city"],
            },
        )
        self.assertEqual(response.status_code, 302)
        event = Event.objects.get(title="Événement cartographié")
        self.assertEqual(event.venue.city, "Tunis")
        self.assertEqual(event.venue.latitude, Decimal("36.800000"))

        response = self.client.post(
            reverse("events_program:entity_create", args=["events"]),
            {
                **self.event_form_payload("Événement non vérifié"),
                "selected_latitude": "36.800000",
                "selected_longitude": "10.180000",
                "location_token": "invalid-token",
                "new_venue_address": "Adresse",
                "new_venue_city": "Tunis",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Event.objects.filter(title="Événement non vérifié").exists())

    def test_event_image_upload_default_fallback_and_public_card(self):
        create_url = reverse("events_program:entity_create", args=["events"])
        response = self.client.post(
            create_url,
            {**self.event_form_payload("Hackathon illustré"), "image": self.uploaded_image()},
        )
        self.assertEqual(response.status_code, 302)
        event = Event.objects.get(title="Hackathon illustré")
        self.assertTrue(event.image)
        self.assertTrue(os.path.exists(event.image.path))
        self.assertIn("events/hackathon/", event.image.name)

        no_image_event = self.make_event(
            title="Sans image importée",
            category=Event.Category.CINEMA,
        )
        self.assertFalse(no_image_event.image)
        self.assertEqual(
            no_image_event.display_image_url,
            "/static/events_program/images/cinema.svg",
        )
        response = self.client.get(reverse("core:events"))
        self.assertContains(response, "/static/events_program/images/cinema.svg")
        self.assertContains(response, "Hackathon illustré")
        self.assertContains(response, "Voir les détails")

    def test_event_image_can_be_replaced_and_is_deleted_with_event(self):
        event = self.make_event(category=Event.Category.WORKSHOP)
        event.image = self.uploaded_image("first.png")
        event.save()
        old_image_path = event.image.path
        edit_url = reverse("events_program:entity_update", args=["events", event.pk])

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                edit_url,
                {
                    **self.event_form_payload(event.title),
                    "image": self.uploaded_image("replacement.png", color=(150, 70, 50)),
                },
            )
        self.assertEqual(response.status_code, 302)
        event.refresh_from_db()
        self.assertTrue(os.path.exists(event.image.path))
        self.assertFalse(os.path.exists(old_image_path))

        image_path = event.image.path
        delete_url = reverse("events_program:entity_delete", args=["events", event.pk])
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(delete_url)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(os.path.exists(image_path))

    def test_event_image_upload_rejects_non_image_files(self):
        response = self.client.post(
            reverse("events_program:entity_create", args=["events"]),
            {
                **self.event_form_payload("Fichier invalide"),
                "image": SimpleUploadedFile(
                    "not-an-image.png",
                    b"not an image",
                    content_type="image/png",
                ),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "image")
        self.assertFalse(Event.objects.filter(title="Fichier invalide").exists())

    def test_event_delete_is_blocked_when_registration_references_it(self):
        event = self.make_event()
        Registration.objects.create(
            user=self.participant,
            event_id=event.pk,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        delete_url = reverse("events_program:entity_delete", args=["events", event.pk])
        response = self.client.get(delete_url)
        self.assertContains(response, "Des inscriptions sont liées")
        self.client.post(delete_url)
        self.assertTrue(Event.objects.filter(pk=event.pk).exists())

    def test_event_list_search_sort_pagination_and_exports_share_filters(self):
        for index in range(21):
            self.make_event(
                title=f"Concert {index:02d}",
                status=Event.Status.PUBLISHED,
            )
        self.make_event(title="Autre événement", status=Event.Status.DRAFT)

        list_url = reverse("events_program:entity_list", args=["events"])
        filters = {"q": "concert", "status": "published", "sort": "-title"}
        first_page = self.client.get(list_url, filters)
        self.assertEqual(first_page.context["page_obj"].paginator.count, 21)
        self.assertEqual(first_page.context["objects"][0].title, "Concert 20")
        self.assertEqual(len(first_page.context["objects"]), 20)
        self.assertContains(first_page, "Télécharger CSV")
        self.assertContains(first_page, "sort=-title")

        second_page = self.client.get(list_url, {**filters, "page": 2})
        self.assertEqual(second_page.context["page_obj"].number, 2)
        self.assertEqual(
            [event.title for event in second_page.context["objects"]],
            ["Concert 00"],
        )

        csv_response = self.client.get(
            reverse("events_program:entity_export", args=["events", "csv"]),
            filters,
        )
        self.assertEqual(csv_response["Content-Type"], "text/csv; charset=utf-8")
        csv_content = csv_response.content.decode("utf-8-sig")
        self.assertIn("Concert 20", csv_content)
        self.assertNotIn("Autre événement", csv_content)
        self.assertEqual(csv_content.count("Concert "), 21)

        pdf_response = self.client.get(
            reverse("events_program:entity_export", args=["events", "pdf"]),
            filters,
        )
        self.assertEqual(pdf_response["Content-Type"], "application/pdf")
        self.assertTrue(pdf_response.content.startswith(b"%PDF-"))

    def test_activity_and_speaker_lists_can_be_searched_and_exported(self):
        event = self.make_event()
        speaker = Speaker.objects.create(
            name="Nour Haddad",
            organization="FannFlow",
            country="Tunisie",
            expertise="Musique",
        )
        activity = Activity.objects.create(
            event=event,
            title="Atelier de musique",
            activity_type="Atelier",
            start_time=event.start_date + timedelta(hours=1),
            end_time=event.start_date + timedelta(hours=2),
        )
        activity.speakers.add(speaker)

        for entity, search in (
            ("activities", "Atelier"),
            ("speakers", "Nour"),
            ("activity-speakers", "Nour"),
        ):
            response = self.client.get(
                reverse("events_program:entity_list", args=[entity]),
                {"q": search},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context["page_obj"].paginator.count, 1)

            for export_format in ("csv", "pdf"):
                export = self.client.get(
                    reverse(
                        "events_program:entity_export",
                        args=[entity, export_format],
                    ),
                    {"q": search},
                )
                self.assertEqual(export.status_code, 200)
                self.assertIn(
                    "application/pdf" if export_format == "pdf" else "text/csv",
                    export["Content-Type"],
                )

    def test_activities_can_be_added_to_events_and_link_multiple_speakers(self):
        event = self.make_event()
        speakers = [
            Speaker.objects.create(name="Nour Haddad"),
            Speaker.objects.create(name="Youssef Ben Ali"),
        ]
        start = event.start_date + timedelta(hours=1)
        end = start + timedelta(hours=2)
        response = self.client.post(
            reverse("events_program:entity_create", args=["activities"]),
            {
                "event": event.pk,
                "title": "Atelier de musique",
                "description": "Initiation et pratique.",
                "activity_type": "Atelier",
                "start_time": timezone.localtime(start).strftime("%Y-%m-%dT%H:%M"),
                "end_time": timezone.localtime(end).strftime("%Y-%m-%dT%H:%M"),
                "capacity": 30,
                "room": "Salle A",
                "speakers": [speaker.pk for speaker in speakers],
            },
        )
        self.assertEqual(response.status_code, 302)
        activity = Activity.objects.get(title="Atelier de musique")
        selected_ids = {speaker.pk for speaker in speakers}
        self.assertEqual(set(activity.speakers.values_list("pk", flat=True)), selected_ids)
        self.assertEqual(activity.event, event)

    def test_activity_date_must_fit_inside_parent_event(self):
        event = self.make_event()
        activity = Activity(
            event=event,
            title="Hors programme",
            activity_type="Conférence",
            start_time=event.end_date + timedelta(hours=1),
            end_time=event.end_date + timedelta(hours=2),
        )
        form = ActivityForm(
            data={
                "event": event.pk,
                "title": activity.title,
                "description": "",
                "activity_type": activity.activity_type,
                "start_time": timezone.localtime(activity.start_time).strftime("%Y-%m-%dT%H:%M"),
                "end_time": timezone.localtime(activity.end_time).strftime("%Y-%m-%dT%H:%M"),
                "capacity": "",
                "room": "",
                "speakers": [],
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("start_time", form.errors)

    def test_public_catalog_exposes_only_published_events_and_registration_prefills_event(self):
        event = self.make_event()
        draft = self.make_event(title="Événement privé", status=Event.Status.DRAFT)

        response = self.client.get(event.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, event.title)
        self.assertContains(response, reverse("registration_access:registration_request"))
        self.assertEqual(
            self.client.get(draft.get_absolute_url()).status_code,
            404,
        )

        self.client.force_login(self.participant)
        registration_page = self.client.get(
            reverse("registration_access:registration_request"),
            {"event_id": event.pk},
        )
        self.assertEqual(registration_page.context["form"].initial["event_id"], event.pk)

    def test_dashboard_counts_events_by_published_lifecycle_state(self):
        self.make_event(title="À venir")
        self.make_event(
            title="En cours",
            start_date=self.now - timedelta(hours=1),
            end_date=self.now + timedelta(hours=1),
            registration_deadline=self.now - timedelta(hours=2),
        )
        self.make_event(
            title="Terminé",
            start_date=self.now - timedelta(days=2),
            end_date=self.now - timedelta(days=1),
            registration_deadline=self.now - timedelta(days=3),
        )
        self.make_event(title="Brouillon", status=Event.Status.DRAFT)
        response = self.client.get(reverse("events_program:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Prochains événements")
        self.assertContains(response, "Catégories")
        self.assertContains(response, "Calendrier des événements")
        self.assertContains(response, 'data-calendar-view-button="day"')
        from .views import event_dashboard

        counts = event_dashboard()["counts"]
        self.assertEqual(counts["total"], 4)
        self.assertEqual(counts["upcoming"], 1)
        self.assertEqual(counts["ongoing"], 1)
        self.assertEqual(counts["completed"], 1)
        self.assertEqual(counts["draft"], 1)
        self.assertContains(response, "Festival de musique")

    def test_dashboard_filter_state_is_valid_initially_and_reports_invalid_dates(self):
        self.make_event()

        initial = self.client.get(reverse("events_program:home"))
        self.assertTrue(initial.context["dashboard"]["filters_valid"])
        self.assertNotContains(initial, "Les filtres n’ont pas été appliqués")

        invalid = self.client.get(
            reverse("events_program:home"),
            {"start_date": "2026-12-10", "end_date": "2026-12-01"},
        )
        self.assertFalse(invalid.context["dashboard"]["filters_valid"])
        self.assertContains(invalid, "Les filtres n’ont pas été appliqués")
        self.assertEqual(invalid.context["dashboard"]["counts"]["total"], 1)

    def test_dashboard_filters_by_category_and_limits_results_to_assigned_events(self):
        self.make_event(title="Événement de mon équipe")
        self.make_event(
            title="Atelier de mon équipe",
            category=Event.Category.WORKSHOP,
        )
        another_organizer = get_user_model().objects.create_user(
            email="another-organizer@example.test",
            first_name="Autre",
            last_name="Organisateur",
            password="test-password",
            business_role=get_user_model().BusinessRole.ORGANIZER,
        )
        self.make_event(
            title="Événement d’une autre équipe",
            director=another_organizer,
        )

        response = self.client.get(
            reverse("events_program:home"),
            {"category": Event.Category.MUSIC},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["dashboard"]["counts"]["total"], 1)
        self.assertContains(response, "Événement de mon équipe")
        self.assertNotContains(response, "Événement d’une autre équipe")
        self.assertNotContains(response, "Atelier de mon équipe")
        self.assertContains(response, "Événements par mois de début")

    def test_calendar_feed_returns_filtered_events_with_local_schedule_and_place(self):
        venue = Venue.objects.create(
            name="Maison de la culture",
            address="Avenue Habib Bourguiba",
            city="Tunis",
        )
        event = self.make_event(
            title="Concert au centre-ville",
            venue=venue,
        )
        self.make_event(
            title="Atelier non sélectionné",
            category=Event.Category.WORKSHOP,
        )
        another_organizer = get_user_model().objects.create_user(
            email="calendar-other@example.test",
            first_name="Autre",
            last_name="Organisateur",
            password="test-password",
            business_role=get_user_model().BusinessRole.ORGANIZER,
        )
        self.make_event(
            title="Événement privé",
            director=another_organizer,
        )

        start = timezone.localdate(self.now + timedelta(days=4))
        end = start + timedelta(days=7)
        response = self.client.get(
            reverse("events_program:calendar_events"),
            {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "category": Event.Category.MUSIC,
            },
        )

        self.assertEqual(response.status_code, 200)
        events = response.json()["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "Concert au centre-ville")
        self.assertEqual(events[0]["place"], "Maison de la culture · Tunis")
        self.assertEqual(
            events[0]["start_day"],
            timezone.localtime(event.start_date).date().isoformat(),
        )
        self.assertEqual(
            events[0]["start_time"],
            timezone.localtime(event.start_date).strftime("%H:%M"),
        )
        self.assertEqual(events[0]["status"], "upcoming")
        self.assertEqual(
            events[0]["url"],
            reverse("events_program:entity_detail", args=["events", event.pk]),
        )

    def test_calendar_feed_rejects_invalid_and_oversized_date_ranges(self):
        url = reverse("events_program:calendar_events")
        invalid = self.client.get(
            url,
            {"start": "not-a-date", "end": "2026-12-01"},
        )
        oversized = self.client.get(
            url,
            {"start": "2026-11-01", "end": "2027-01-01"},
        )

        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(oversized.status_code, 400)

    def test_dashboard_map_only_contains_upcoming_geolocated_published_events(self):
        venue = Venue.objects.create(
            name="Salle de Tunis",
            address="Avenue Habib Bourguiba",
            city="Tunis",
            latitude=Decimal("36.800000"),
            longitude=Decimal("10.180000"),
        )
        self.make_event(
            title="Concert cartographié",
            venue=venue,
        )
        self.make_event(
            title="Événement sans coordonnées",
            location="Sousse",
        )
        self.make_event(
            title="Brouillon géolocalisé",
            venue=venue,
            status=Event.Status.DRAFT,
        )

        response = self.client.get(reverse("events_program:home"))
        map_events = response.context["dashboard"]["map_events"]

        self.assertEqual(len(map_events), 1)
        self.assertEqual(map_events[0]["title"], "Concert cartographié")
        self.assertEqual(map_events[0]["place"], "Tunis")
        self.assertContains(response, "Carte des événements à venir")
        self.assertContains(response, "event-dashboard-map.js")

    def test_dashboard_uses_confirmed_registrations_and_real_attendance(self):
        event = self.make_event(capacity=1)
        registration = Registration.objects.create(
            user=self.participant,
            event_id=event.pk,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
            status=Registration.STATUS_CONFIRMED,
            payment_status=Registration.PAYMENT_NOT_REQUIRED,
        )
        ticket = Ticket.objects.create(
            registration=registration,
            price=event.ticket_price,
            category=Ticket.CATEGORY_STANDARD,
            status=Ticket.STATUS_AVAILABLE,
        )
        access_point = AccessPoint.objects.create(
            event_id=event.pk,
            name="Entrée principale",
            location="Porte A",
            capacity=100,
        )
        Attendance.objects.create(
            ticket=ticket,
            access_point=access_point,
            check_in=self.now,
        )

        response = self.client.get(reverse("events_program:home"))
        counts = response.context["dashboard"]["counts"]

        self.assertEqual(counts["confirmed_registrations"], 1)
        self.assertEqual(counts["admissions"], 1)
        self.assertEqual(counts["fill_rate"], 100)
        self.assertContains(response, "1 entrée")

    def test_registration_ticket_uses_event_price(self):
        event = self.make_event()
        registration = Registration.objects.create(
            user=self.participant,
            event_id=event.pk,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        from registration_access.services import create_registration_ticket

        ticket = create_registration_ticket(registration)
        self.assertEqual(ticket.price, event.ticket_price)

    def test_vip_registration_uses_vip_event_price(self):
        event = self.make_event(vip_ticket_price=Decimal("29.90"))
        registration = Registration.objects.create(
            user=self.participant,
            event_id=event.pk,
            ticket_type=Registration.TICKET_TYPE_VIP,
        )
        from registration_access.services import create_registration_ticket

        ticket = create_registration_ticket(registration)
        self.assertEqual(ticket.price, Decimal("29.90"))
        self.assertEqual(ticket.category, "vip")

    def test_age_restriction_is_displayed_and_blocks_ineligible_registrations(self):
        event = self.make_event(
            minimum_age=18,
            maximum_age=30,
            vip_ticket_price=Decimal("29.90"),
        )
        event_day = timezone.localtime(event.start_date).date()
        self.assertEqual(event.age_requirement_display, "De 18 à 30 ans")
        form_without_birth_date = ParticipantRegistrationForm(
            data={
                "event_id": event.pk,
                "ticket_type": Registration.TICKET_TYPE_STANDARD,
            },
            user=self.participant,
        )
        self.assertFalse(form_without_birth_date.is_valid())
        self.assertIn("event_id", form_without_birth_date.errors)
        self.assertContains(
            self.client.get(event.get_absolute_url()),
            "De 18 à 30 ans",
        )

        self.participant.birth_date = event_day.replace(year=event_day.year - 17)
        self.participant.save(update_fields=["birth_date"])
        underage_form = ParticipantRegistrationForm(
            data={
                "event_id": event.pk,
                "ticket_type": Registration.TICKET_TYPE_STANDARD,
            },
            user=self.participant,
        )
        self.assertFalse(underage_form.is_valid())
        self.assertIn("réservé aux personnes de 18 ans", str(underage_form.errors))

        self.client.force_login(self.participant)
        blocked_response = self.client.post(
            reverse("registration_access:registration_request"),
            {
                "event_id": event.pk,
                "ticket_type": Registration.TICKET_TYPE_STANDARD,
            },
        )
        self.assertEqual(blocked_response.status_code, 200)
        self.assertFalse(
            Registration.objects.filter(user=self.participant, event_id=event.pk).exists()
        )

        self.participant.birth_date = event_day.replace(year=event_day.year - 20)
        self.participant.save(update_fields=["birth_date"])
        eligible_form = ParticipantRegistrationForm(
            data={
                "event_id": event.pk,
                "ticket_type": Registration.TICKET_TYPE_VIP,
            },
            user=self.participant,
        )
        self.assertTrue(eligible_form.is_valid(), eligible_form.errors)
        response = self.client.post(
            reverse("registration_access:registration_request"),
            {
                "event_id": event.pk,
                "ticket_type": Registration.TICKET_TYPE_VIP,
            },
        )
        self.assertEqual(response.status_code, 302)
        registration = Registration.objects.get(user=self.participant, event_id=event.pk)
        self.assertEqual(registration.tickets.get().price, Decimal("29.90"))

    def test_participant_registration_obeys_event_capacity(self):
        event = self.make_event(capacity=1)
        Registration.objects.create(
            user=self.participant,
            event_id=event.pk,
            ticket_type=Registration.TICKET_TYPE_STANDARD,
        )
        form = ParticipantRegistrationForm(
            data={
                "event_id": event.pk,
                "ticket_type": Registration.TICKET_TYPE_STANDARD,
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("event_id", form.errors)
        self.assertIn("capacité maximale", str(form.errors))

    def test_public_event_pagination_handles_invalid_and_out_of_range_pages(self):
        for index in range(11):
            self.make_event(
                title=f"Concert {index:02d}",
                start_date=self.now + timedelta(days=index + 1),
                end_date=self.now + timedelta(days=index + 1, hours=2),
                registration_deadline=self.now + timedelta(days=index),
            )

        first_page = self.client.get(reverse("core:events"))
        self.assertEqual(first_page.context["result_count"], 11)
        self.assertEqual(first_page.context["page_obj"].number, 1)
        self.assertEqual(len(first_page.context["events"]["items"]), 9)
        self.assertContains(first_page, "Suivant")

        second_page = self.client.get(reverse("core:events"), {"page": 2})
        self.assertEqual(second_page.context["page_obj"].number, 2)
        self.assertEqual(len(second_page.context["events"]["items"]), 2)
        self.assertContains(second_page, "Précédent")

        invalid_page = self.client.get(reverse("core:events"), {"page": "abc"})
        self.assertEqual(invalid_page.context["page_obj"].number, 1)
        missing_page = self.client.get(reverse("core:events"), {"page": 100})
        self.assertEqual(missing_page.context["page_obj"].number, 2)

    def test_event_search_and_filters_are_applied_before_pagination_and_preserved(self):
        for index in range(10):
            start = self.now + timedelta(days=1, hours=index)
            self.make_event(
                title=f"Concert {index:02d}",
                description="Un programme musical.",
                location="Salle A",
                category=Event.Category.MUSIC,
                start_date=start,
                end_date=start + timedelta(hours=2),
                registration_deadline=start - timedelta(hours=1),
            )
        self.make_event(
            title="Conférence différente",
            category=Event.Category.CONFERENCE,
            location="Salle B",
        )

        filters = {
            "q": "concert",
            "salle": "Salle A",
            "date": "semaine",
            "categorie": Event.Category.MUSIC,
            "status": "upcoming",
            "sort": "title",
        }
        first_page = self.client.get(reverse("core:events"), filters)
        self.assertEqual(first_page.context["result_count"], 10)
        self.assertEqual(first_page.context["page_obj"].number, 1)
        self.assertEqual(first_page.context["events"]["items"][0]["title"], "Concert 00")
        self.assertContains(first_page, "q=concert")
        self.assertContains(first_page, "categorie=music_festival")
        self.assertContains(first_page, "status=upcoming")

        next_page_query = {**filters, "page": 2}
        second_page = self.client.get(reverse("core:events"), next_page_query)
        self.assertEqual(second_page.context["page_obj"].number, 2)
        self.assertEqual(
            [event["title"] for event in second_page.context["events"]["items"]],
            ["Concert 09"],
        )

        changed_criteria = self.client.get(
            reverse("core:events"),
            {**filters, "q": "introuvable", "page": 1},
        )
        self.assertEqual(changed_criteria.context["result_count"], 0)
        self.assertContains(changed_criteria, "Aucun événement ne correspond")
