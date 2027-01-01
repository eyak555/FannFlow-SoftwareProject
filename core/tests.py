import json
from datetime import datetime, time, timedelta
from urllib.parse import urlencode

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from events_program.models import Event
from registration_access.models import Registration, Ticket
from users_teams.models import User

PASSWORD = "Str0ng-Pass!2026"


def make_user(email, **extra):
    extra.setdefault("first_name", "Test")
    extra.setdefault("last_name", "User")
    return User.objects.create_user(email=email, password=PASSWORD, **extra)


class CorePagesTests(TestCase):
    def test_home_page(self):
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Communication &amp; Media", html=True)
        self.assertContains(response, "Découvrir les événements")
        self.assertContains(response, "Organiser un événement")
        self.assertContains(response, reverse("users_teams:register"))

    def test_home_shows_real_counts(self):
        participant = make_user("p@test.tn")
        Registration.objects.create(user=participant, event_id=1, ticket_type="standard")
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.context["snapshot"]["registrations"], 1)

    def test_home_shows_empty_event_catalog_when_no_events_are_published(self):
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, "Aucun événement à venir")

    def test_public_events_page(self):
        response = self.client.get(reverse("core:events"))
        self.assertEqual(response.status_code, 200)

    def test_public_pages_include_the_visitor_assistant(self):
        for name in ("core:home", "core:events"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertContains(response, "Assistant vocal")
                self.assertContains(response, 'data-assistant-mic')

    def test_module_placeholder_page(self):
        self.client.force_login(make_user("orga@test.tn", business_role=User.BusinessRole.ORGANIZER))
        response = self.client.get(reverse("events_program:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Événement")
        self.assertContains(response, "bo-sidebar")


class VisitorAssistantTests(TestCase):
    def setUp(self):
        today = timezone.localdate()
        first_of_month = today.replace(day=1)
        self.month_start = timezone.make_aware(
            datetime.combine(first_of_month, time(hour=12)),
        )
        next_month = (first_of_month.replace(day=28) + timedelta(days=4)).replace(day=1)
        self.next_month_start = timezone.make_aware(
            datetime.combine(next_month, time(hour=12)),
        )
        self.event = self.make_event(
            "Concert publié ce mois",
            self.month_start,
            Event.Category.MUSIC,
        )
        self.make_event(
            "Conférence publiée le mois prochain",
            self.next_month_start,
            Event.Category.CONFERENCE,
        )
        self.make_event(
            "Atelier brouillon ce mois",
            self.month_start + timedelta(hours=1),
            Event.Category.WORKSHOP,
            Event.Status.DRAFT,
        )

    def make_event(self, title, start, category, status=Event.Status.PUBLISHED):
        return Event.objects.create(
            title=title,
            description="Événement public de test.",
            event_type=Event.EventType.CONCERT,
            category=category,
            start_date=start,
            end_date=start + timedelta(hours=2),
            registration_deadline=start - timedelta(days=1),
            capacity=100,
            location="Tunis",
            status=status,
        )

    def ask(self, message, language, context=None):
        payload = {"message": message, "language": language}
        if context is not None:
            payload["context"] = context
        return self.client.post(
            reverse("core:visitor_assistant"),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_month_question_returns_only_published_events_and_a_filtered_catalogue_link(self):
        response = self.ask("Quels événements sont publiés ce mois-ci ?", "fr")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["events"][0]["title"], self.event.title)
        self.assertIn(self.event.title, payload["spoken"])
        self.assertEqual(payload["filter_url"], "/evenements/?date=mois")

    def test_named_month_stays_a_search_and_is_spoken_with_the_matching_event(self):
        month_name = (
            "janvier",
            "février",
            "mars",
            "avril",
            "mai",
            "juin",
            "juillet",
            "août",
            "septembre",
            "octobre",
            "novembre",
            "décembre",
        )[timezone.localdate().month - 1]
        payload = self.ask(f"Événements en {month_name}", "fr").json()

        self.assertEqual(payload["total"], 1)
        self.assertNotIn("Je peux chercher", payload["answer"])
        self.assertIn("Voici les premiers résultats", payload["spoken"])
        self.assertIn(self.event.title, payload["spoken"])

    def test_english_category_question_filters_results_and_tunisian_derja_is_answered(self):
        english = self.ask("Show music events this month", "en").json()
        derja = self.ask("شنية التظاهرات هذا الشهر؟", "tn").json()

        self.assertEqual(english["total"], 1)
        self.assertIn("I found", english["answer"])
        self.assertIn("categorie=music_festival", english["filter_url"])
        self.assertIn("لقيت", derja["answer"])
        self.assertEqual(derja["events"][0]["title"], self.event.title)

    def test_follow_up_keeps_the_previous_period_and_a_new_question_does_not(self):
        month = self.ask("Quels événements ce mois-ci ?", "fr").json()
        follow_up = self.ask("Et les concerts", "fr", context=month["filters"]).json()
        fresh = self.ask(
            "Quels événements ce week-end ?",
            "fr",
            context={"date": "mois", "categorie": Event.Category.MUSIC},
        ).json()
        reset = self.ask("Nouvelle recherche", "fr", context=month["filters"]).json()

        self.assertEqual(follow_up["total"], 1)
        self.assertIn("date=mois", follow_up["filter_url"])
        self.assertIn("categorie=music_festival", follow_up["filter_url"])
        self.assertIn("Et les ateliers", follow_up["suggestions"])
        self.assertNotIn("categorie=music_festival", fresh["filter_url"])
        self.assertIn("date=week-end", fresh["filter_url"])
        self.assertNotIn("date=mois", reset["filter_url"])
        self.assertIn("Je peux chercher", reset["answer"])

    def test_visitor_assistant_validates_payload_without_requiring_login(self):
        invalid_language = self.client.post(
            reverse("core:visitor_assistant"),
            data=json.dumps({"message": "hello", "language": []}),
            content_type="application/json",
        )

        self.assertEqual(invalid_language.status_code, 400)
        self.assertEqual(
            self.client.get(reverse("core:visitor_assistant")).status_code,
            405,
        )

    def test_sort_a_to_z_and_z_to_a_orders_in_fr_en_and_derja(self):
        alpha = self.make_event(
            "Atelier Jazz",
            self.next_month_start + timedelta(days=2),
            Event.Category.WORKSHOP,
        )
        zeta = self.make_event(
            "Zumba Festival",
            self.next_month_start + timedelta(days=1),
            Event.Category.MUSIC,
        )

        fr_az = self.ask("filtre moi les evenemet de a -z", "fr").json()
        self.assertEqual(fr_az["action"]["type"], "apply_filters")
        self.assertTrue(fr_az["action"]["auto_execute"])
        self.assertIn("sort=title", fr_az["action"]["url"])
        self.assertEqual(fr_az["events"][0]["title"], alpha.title)

        en_za = self.ask("sort events z to a", "en").json()
        self.assertEqual(en_za["action"]["type"], "apply_filters")
        self.assertTrue(en_za["action"]["auto_execute"])
        self.assertIn("sort=title_desc", en_za["action"]["url"])
        self.assertEqual(en_za["events"][0]["title"], zeta.title)

        tn_az = self.ask("رتبلي التظاهرات من أ إلى ي", "tn").json()
        self.assertEqual(tn_az["language"], "tn")
        self.assertEqual(tn_az["action"]["type"], "apply_filters")
        self.assertTrue(tn_az["action"]["auto_execute"])
        self.assertIn("sort=title", tn_az["action"]["url"])
        self.assertEqual(tn_az["events"][0]["title"], alpha.title)

    def test_open_event_detail_with_code_switching_fuzzy_and_ordinal(self):
        kizuna = self.make_event(
            "kizuna",
            self.next_month_start + timedelta(days=5),
            Event.Category.HACKATHON,
        )

        mixed = self.ask("show me le detail de l'evenment kizuna", "fr").json()
        self.assertEqual(mixed["intent"], "open_event")
        self.assertEqual(mixed["action"]["type"], "open_event")
        self.assertTrue(mixed["action"]["auto_execute"])
        self.assertEqual(mixed["action"]["url"], kizuna.get_absolute_url())

        fuzzy_tn = self.ask("وريني تفاصيل كيزونا kizona", "tn").json()
        self.assertEqual(fuzzy_tn["language"], "tn")
        self.assertEqual(fuzzy_tn["action"]["type"], "open_event")
        self.assertEqual(fuzzy_tn["action"]["url"], kizuna.get_absolute_url())

        # Ordinal reference from previous results list
        ordinal_resp = self.client.post(
            reverse("core:visitor_assistant"),
            data=json.dumps({
                "message": "open the first one",
                "language": "en",
                "last_events": [{"id": kizuna.pk, "title": kizuna.title}],
            }),
            content_type="application/json",
        ).json()
        self.assertEqual(ordinal_resp["action"]["type"], "open_event")
        self.assertEqual(ordinal_resp["action"]["url"], kizuna.get_absolute_url())

    def test_event_info_and_registration_use_current_page_event_context(self):
        event = Event.objects.create(
            title="Nuit du Luth",
            description="Soirée musicale.",
            event_type=Event.EventType.CONCERT,
            category=Event.Category.MUSIC,
            start_date=self.next_month_start + timedelta(days=3),
            end_date=self.next_month_start + timedelta(days=3, hours=2),
            registration_deadline=self.next_month_start + timedelta(days=2),
            capacity=150,
            ticket_price=25,
            vip_ticket_price=60,
            location="Carthage",
            status=Event.Status.PUBLISHED,
        )
        price = self.client.post(
            reverse("core:visitor_assistant"),
            data=json.dumps({
                "message": "Combien coûte le billet ?",
                "language": "fr",
                "current_path": event.get_absolute_url(),
                "current_event_id": event.pk,
            }),
            content_type="application/json",
        ).json()
        self.assertEqual(price["intent"], "event_info_price")
        self.assertIn("25 DT", price["answer"])
        self.assertIn("60 DT", price["answer"])

        register = self.client.post(
            reverse("core:visitor_assistant"),
            data=json.dumps({
                "message": "سجلني في التظاهرة هاذي",
                "language": "tn",
                "current_path": event.get_absolute_url(),
                "current_event_id": event.pk,
            }),
            content_type="application/json",
        ).json()
        self.assertEqual(register["intent"], "register_event")
        self.assertEqual(register["action"]["type"], "open_registration")
        self.assertTrue(register["action"]["auto_execute"])
        self.assertIn(f"event_id%3D{event.pk}", register["action"]["url"])

    def test_navigation_scroll_language_switch_and_free_filter(self):
        Event.objects.create(
            title="Atelier Gratuit",
            description="Gratuit pour tous.",
            event_type=Event.EventType.WORKSHOP,
            category=Event.Category.WORKSHOP,
            start_date=self.next_month_start + timedelta(days=4),
            end_date=self.next_month_start + timedelta(days=4, hours=2),
            registration_deadline=self.next_month_start + timedelta(days=3),
            capacity=50,
            ticket_price=0,
            location="Sousse",
            status=Event.Status.PUBLISHED,
        )

        paid_event = Event.objects.create(
            title="Soirée Payante",
            description="Avec billet.",
            event_type=Event.EventType.CONCERT,
            category=Event.Category.MUSIC,
            start_date=self.next_month_start + timedelta(days=2),
            end_date=self.next_month_start + timedelta(days=2, hours=2),
            registration_deadline=self.next_month_start + timedelta(days=1),
            capacity=50,
            ticket_price=45,
            location="Sousse",
            status=Event.Status.PUBLISHED,
        )

        free_tn = self.ask("وريني التظاهرات ببلاش", "tn").json()
        self.assertIn("gratuit=1", free_tn["action"]["url"])
        free_titles = [ev["title"] for ev in free_tn["events"]]
        self.assertIn("Atelier Gratuit", free_titles)
        self.assertNotIn(paid_event.title, free_titles)

        cal = self.ask("affiche le calendrier de juin", "fr").json()
        self.assertEqual(cal["action"]["type"], "calendar_month")
        self.assertTrue(cal["action"]["month"].endswith("-06"))

        switch = self.ask("parle en anglais", "fr").json()
        self.assertEqual(switch["language"], "en")
        self.assertEqual(switch["action"]["type"], "set_language")
        self.assertEqual(switch["action"]["language"], "en")

        scroll = self.ask("scroll down", "en").json()
        self.assertEqual(scroll["action"]["type"], "scroll")
        self.assertEqual(scroll["action"]["direction"], "down")

        # Reset filters on catalogue page executes in place
        reset_resp = self.client.post(
            reverse("core:visitor_assistant"),
            data=json.dumps({
                "message": "efface les filtres",
                "language": "fr",
                "current_path": reverse("core:events"),
                "context": {"sort": "title", "categorie": Event.Category.MUSIC},
            }),
            content_type="application/json",
        ).json()
        self.assertEqual(reset_resp["intent"], "reset")
        self.assertEqual(reset_resp["action"]["type"], "apply_filters")
        self.assertEqual(reset_resp["action"]["url"], reverse("core:events"))

    def test_events_catalog_supports_case_insensitive_sort_month_and_free_filters(self):
        self.make_event(
            "alpha event",
            self.next_month_start + timedelta(days=2),
            Event.Category.WORKSHOP,
        )
        Event.objects.create(
            title="Beta Free",
            description="Libre.",
            event_type=Event.EventType.CONCERT,
            category=Event.Category.MUSIC,
            start_date=self.next_month_start + timedelta(days=1),
            end_date=self.next_month_start + timedelta(days=1, hours=2),
            registration_deadline=self.next_month_start,
            capacity=80,
            ticket_price=0,
            location="Tunis",
            status=Event.Status.PUBLISHED,
        )

        sorted_resp = self.client.get(reverse("core:events"), {"sort": "title"})
        titles = [item["title"] for item in sorted_resp.context["events"]["items"]]
        self.assertEqual(titles[0], "alpha event")
        self.assertEqual(titles[1], "Beta Free")

        free_resp = self.client.get(reverse("core:events"), {"gratuit": "1"})
        free_titles = [item["title"] for item in free_resp.context["events"]["items"]]
        self.assertIn("Beta Free", free_titles)

        month_param = f"{self.next_month_start.year:04d}-{self.next_month_start.month:02d}"
        month_resp = self.client.get(reverse("core:events"), {"mois": month_param})
        self.assertEqual(month_resp.context["result_count"], 3)

    def test_unknown_event_detail_request_lists_available_events(self):
        resp = self.ask("ouvre l'événement inexistant zzzzz", "fr").json()
        self.assertEqual(resp["intent"], "event_not_found")
        self.assertIsNone(resp["action"])
        self.assertGreaterEqual(len(resp["events"]), 1)

    def test_json_charset_content_type_is_accepted(self):
        resp = self.client.post(
            reverse("core:visitor_assistant"),
            data=json.dumps({"message": "trie de A à Z", "language": "fr"}),
            content_type="application/json; charset=utf-8",
        )
        self.assertEqual(resp.status_code, 200)

    def test_greetings_smalltalk_and_derja_auto_detection(self):
        salut = self.ask("salut", "auto").json()
        self.assertEqual(salut["language"], "fr")
        self.assertEqual(salut["intent"], "greeting")
        self.assertIn("Salut", salut["answer"])
        self.assertEqual(salut["events"], [])

        hello = self.ask("hello", "auto").json()
        self.assertEqual(hello["language"], "en")
        self.assertEqual(hello["intent"], "greeting")

        # Derja Arabizi and Arabic MUST reply in Tunisian Derja even if UI stayed on "fr"
        aslema = self.ask("aslema", "fr").json()
        self.assertEqual(aslema["language"], "tn")
        self.assertEqual(aslema["intent"], "greeting")
        self.assertIn("عسلامة", aslema["answer"])

        derja_order = self.ask("rattebli el events mn a l z", "fr").json()
        self.assertEqual(derja_order["language"], "tn")
        self.assertEqual(derja_order["action"]["type"], "apply_filters")
        self.assertIn("sort=title", derja_order["action"]["url"])

        derja_ar = self.ask("شنية التظاهرات هذا الشهر؟", "fr").json()
        self.assertEqual(derja_ar["language"], "tn")
        self.assertIn("لقيت", derja_ar["answer"])

        thanks_tn = self.ask("aychek", "auto").json()
        self.assertEqual(thanks_tn["language"], "tn")
        self.assertEqual(thanks_tn["intent"], "thanks")

        cap_fr = self.ask("tu peux faire quoi ?", "auto").json()
        self.assertEqual(cap_fr["intent"], "capabilities")

        # Unrecognized chat shouldn't dump "found X events"
        unknown = self.ask("blablabla test", "fr").json()
        self.assertEqual(unknown["intent"], "fallback")
        self.assertEqual(unknown["events"], [])

        # Greeting combined with a real order still executes the order!
        combined = self.ask("salut trie les événements de A à Z", "auto").json()
        self.assertEqual(combined["intent"], "sort_events")
        self.assertEqual(combined["action"]["type"], "apply_filters")

    def test_tts_endpoint_uses_matching_neural_voice_and_validates_payload(self):
        from unittest.mock import AsyncMock, patch

        self.assertEqual(
            self.client.get(reverse("core:visitor_assistant_tts")).status_code,
            405,
        )
        self.assertEqual(
            self.client.post(
                reverse("core:visitor_assistant_tts"),
                data=json.dumps({"text": "", "language": "tn"}),
                content_type="application/json",
            ).status_code,
            400,
        )

        with patch("core.views._synthesize_tts_bytes", new=AsyncMock(return_value=b"ID3fake")) as mock_tts:
            resp_tn = self.client.post(
                reverse("core:visitor_assistant_tts"),
                data=json.dumps({"text": "عسلامة", "language": "tn"}),
                content_type="application/json",
            )
            self.assertEqual(resp_tn.status_code, 200)
            self.assertEqual(resp_tn["Content-Type"], "audio/mpeg")
            self.assertEqual(resp_tn.content, b"ID3fake")
            mock_tts.assert_awaited_once_with("عسلامة", "ar-TN-ReemNeural")

        with patch("core.views._synthesize_tts_bytes", new=AsyncMock(return_value=b"ID3en")) as mock_tts:
            resp_en = self.client.post(
                reverse("core:visitor_assistant_tts"),
                data=json.dumps({"text": "Hello", "language": "en"}),
                content_type="application/json",
            )
            self.assertEqual(resp_en.status_code, 200)
            mock_tts.assert_awaited_once_with("Hello", "en-US-AriaNeural")


class BackOfficeAccessTests(TestCase):
    MODULE_URLS = [
        "events_program:home",
        "registration_access:home",
        "resources_operations:home",
        "sponsors_finance:home",
        "communication_media:home",
        "users_teams:home",
    ]

    def test_visitor_is_redirected_to_login(self):
        for name in self.MODULE_URLS:
            with self.subTest(name=name):
                url = reverse(name)
                self.assertRedirects(
                    self.client.get(url), f"{reverse('users_teams:login')}?next={url}", fetch_redirect_response=False
                )

    def test_participant_is_forbidden(self):
        self.client.force_login(make_user("p@test.tn"))
        for name in self.MODULE_URLS:
            if name == "registration_access:home":
                continue  # page d'accueil commune participants / équipe
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 403)
        listing = reverse("registration_access:entity_list", args=["registrations"])
        self.assertEqual(self.client.get(listing).status_code, 403)

    def test_participant_reaches_registration_participant_pages(self):
        self.client.force_login(make_user("p@test.tn"))
        for name in ("registration_access:home", "registration_access:my_registrations", "registration_access:my_tickets"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "bo-sidebar")  # affichées dans le site public

    def test_team_members_reach_backoffice(self):
        for role in (User.BusinessRole.DIRECTOR, User.BusinessRole.ORGANIZER):
            self.client.force_login(make_user(f"{role}@test.tn", business_role=role))
            for name in self.MODULE_URLS:
                with self.subTest(role=role, name=name):
                    expected_status = (
                        403
                        if role == User.BusinessRole.ORGANIZER
                        and name == "sponsors_finance:home"
                        else 200
                    )
                    self.assertEqual(
                        self.client.get(reverse(name)).status_code,
                        expected_status,
                    )

    def test_auth_pages_stay_public(self):
        for name in ("users_teams:login", "users_teams:register", "users_teams:password_forgotten"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)


class DashboardTests(TestCase):
    def test_director_dashboard_shows_finance(self):
        self.client.force_login(make_user("dir@test.tn", business_role=User.BusinessRole.DIRECTOR))
        response = self.client.get(reverse("users_teams:home"))
        self.assertEqual(response.status_code, 200)
        labels = [kpi["label"] for kpi in response.context["dashboard"]["kpis"]]
        self.assertIn("Recettes billetterie", labels)
        self.assertNotIn("Utilisateurs", labels)
        self.assertContains(response, "Évolution des inscriptions")

    def test_organizer_does_not_see_finance_or_users(self):
        self.client.force_login(make_user("orga@test.tn", business_role=User.BusinessRole.ORGANIZER))
        response = self.client.get(reverse("users_teams:home"))
        labels = [kpi["label"] for kpi in response.context["dashboard"]["kpis"]]
        self.assertNotIn("Utilisateurs", labels)
        self.assertNotIn("Recettes billetterie", labels)
        self.assertContains(response, "Billets par catégorie")

    def test_pending_registration_raises_alert(self):
        participant = make_user("p@test.tn")
        Registration.objects.create(user=participant, event_id=3, ticket_type="vip")
        self.client.force_login(make_user("dir@test.tn", business_role=User.BusinessRole.DIRECTOR))
        response = self.client.get(reverse("users_teams:home"))
        titles = [alert["title"] for alert in response.context["dashboard"]["alerts"]]
        self.assertTrue(any("en attente" in title for title in titles))
        self.assertEqual(response.context["dashboard"]["charts"]["evolution"][-1]["value"], 1)


class MySpaceTests(TestCase):
    def test_requires_login(self):
        url = reverse("core:my_space")
        self.assertRedirects(self.client.get(url), f"{reverse('users_teams:login')}?next={url}")

    def test_participant_sees_only_own_registrations(self):
        me = make_user("me@test.tn")
        other = make_user("other@test.tn")
        mine = Registration.objects.create(
            user=me, event_id=7, ticket_type="standard", status="confirmed", payment_status="paid"
        )
        Ticket.objects.create(registration=mine, price="10.00")
        Registration.objects.create(user=other, event_id=99, ticket_type="standard")
        self.client.force_login(me)
        response = self.client.get(reverse("core:my_space"))
        self.assertContains(response, "Événement n° 7")
        self.assertNotContains(response, "Événement n° 99")

    def test_team_member_is_sent_to_dashboard(self):
        self.client.force_login(make_user("orga@test.tn", business_role=User.BusinessRole.ORGANIZER))
        self.assertRedirects(self.client.get(reverse("core:my_space")), reverse("users_teams:home"))

    def test_sponsor_manager_is_sent_to_finance_dashboard(self):
        self.client.force_login(
            make_user(
                "sponsor-manager@test.tn",
                business_role=User.BusinessRole.SPONSOR_MANAGER,
            )
        )
        self.assertRedirects(
            self.client.get(reverse("core:my_space")),
            reverse("sponsors_finance:home"),
        )


class EventSearchTests(TestCase):
    """Filtres de la barre de recherche (mot clé, salle, période)."""

    def items(self):
        from datetime import timedelta
        from django.utils import timezone

        today = timezone.localdate()
        base = {"description": "", "category": "", "event_type": "", "image": "", "url": "", "pk": 0}
        return [
            {**base, "title": "Concert de jazz", "location": "Salle A", "start": today},
            {**base, "title": "Exposition photo", "location": "Galerie", "start": today + timedelta(days=40)},
        ]

    def test_keyword_venue_and_period(self):
        from core.views import filter_events

        items = self.items()
        self.assertEqual([i["title"] for i in filter_events(items, {"q": "JAZZ"})], ["Concert de jazz"])
        self.assertEqual([i["title"] for i in filter_events(items, {"salle": "Galerie"})], ["Exposition photo"])
        self.assertEqual([i["title"] for i in filter_events(items, {"date": "aujourdhui"})], ["Concert de jazz"])
        self.assertEqual(len(filter_events(items, {})), 2)

    def test_search_bar_on_home_and_events_page(self):
        for name in ("core:home", "core:events"):
            with self.subTest(name=name):
                response = self.client.get(reverse(name), {"q": "x", "date": "semaine"})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'class="event-search"')

    def test_anonymous_can_browse_events_but_must_sign_in_to_register(self):
        from datetime import timedelta
        from django.utils import timezone

        now = timezone.now()
        event = Event.objects.create(
            title="Concert public",
            description="Un événement visible à tous.",
            event_type=Event.EventType.CONCERT,
            category=Event.Category.MUSIC,
            start_date=now + timedelta(days=2),
            end_date=now + timedelta(days=2, hours=2),
            registration_deadline=now + timedelta(days=1),
            capacity=100,
            location="Salle principale",
            status=Event.Status.PUBLISHED,
        )
        list_response = self.client.get(reverse("core:events"))
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, event.title)

        detail_response = self.client.get(
            reverse("core:event_detail", args=[event.pk])
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, "Se connecter pour demander une inscription")

        registration_path = (
            f"{reverse('registration_access:registration_request')}?"
            f"{urlencode({'event_id': event.pk})}"
        )
        login_url = (
            f"{reverse('users_teams:login')}?"
            f"{urlencode({'next': registration_path})}"
        )
        self.assertEqual(detail_response.context["registration_login_url"], login_url)

        registration_url = reverse("registration_access:registration_request")
        response = self.client.get(registration_url, {"event_id": event.pk})
        self.assertRedirects(response, login_url, fetch_redirect_response=False)
        self.assertFalse(Registration.objects.filter(event_id=event.pk).exists())

        self.client.force_login(make_user("event-guest@test.tn"))
        self.assertEqual(
            self.client.get(registration_url, {"event_id": event.pk}).status_code,
            200,
        )

    def test_public_event_catalog_uses_database_pagination_and_filters(self):
        from datetime import timedelta

        from django.utils import timezone

        now = timezone.now()
        for index in range(10):
            start = now + timedelta(days=index + 1)
            Event.objects.create(
                title=f"Concert {index:02d}",
                description="Musique et scène.",
                event_type=Event.EventType.CONCERT,
                category=Event.Category.MUSIC,
                start_date=start,
                end_date=start + timedelta(hours=2),
                registration_deadline=start - timedelta(days=1),
                capacity=100,
                location="Salle principale",
                status=Event.Status.PUBLISHED,
            )
        Event.objects.create(
            title="Conférence",
            description="Une autre catégorie.",
            event_type=Event.EventType.CONFERENCE,
            category=Event.Category.CONFERENCE,
            start_date=now + timedelta(days=2),
            end_date=now + timedelta(days=2, hours=2),
            registration_deadline=now + timedelta(days=1),
            capacity=100,
            location="Autre salle",
            status=Event.Status.PUBLISHED,
        )
        Event.objects.create(
            title="Brouillon caché",
            description="Non public.",
            event_type=Event.EventType.OTHER,
            category=Event.Category.OTHER,
            start_date=now + timedelta(days=2),
            end_date=now + timedelta(days=2, hours=2),
            registration_deadline=now + timedelta(days=1),
            capacity=100,
            location="Salle principale",
            status=Event.Status.DRAFT,
        )

        filters = {
            "q": "concert",
            "salle": "Salle principale",
            "categorie": Event.Category.MUSIC,
            "status": "upcoming",
            "sort": "title",
        }
        page_one = self.client.get(reverse("core:events"), filters)
        self.assertEqual(page_one.context["result_count"], 10)
        self.assertEqual(len(page_one.context["events"]["items"]), 9)
        self.assertEqual(page_one.context["events"]["items"][0]["title"], "Concert 00")
        self.assertContains(page_one, 'name="categorie"')
        self.assertContains(page_one, 'name="status"')
        self.assertContains(page_one, "status=upcoming")

        page_two = self.client.get(reverse("core:events"), {**filters, "page": 2})
        self.assertEqual(page_two.context["page_obj"].number, 2)
        self.assertEqual(
            [item["title"] for item in page_two.context["events"]["items"]],
            ["Concert 09"],
        )

        empty_result = self.client.get(reverse("core:events"), {**filters, "q": "aucun"})
        self.assertEqual(empty_result.context["result_count"], 0)
        self.assertContains(empty_result, "Aucun événement ne correspond")


class AccountSelfServiceTests(TestCase):
    """Fenêtre « Mon profil » : modification et suppression du compte par l'utilisateur."""

    def setUp(self):
        self.me = make_user("me@test.tn", first_name="Khadija", last_name="Test")
        self.client.force_login(self.me)

    def test_header_opens_profile_dialog(self):
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, 'id="profile-dialog"')
        self.assertContains(response, 'data-dialog-open="profile-dialog"')
        self.assertContains(response, reverse("core:delete_account"))

    def test_profile_update(self):
        response = self.client.post(reverse("core:profile"), {
            "first_name": "Khadija", "last_name": "Nouveau", "phone": "+216 20 111 222",
            "birth_date": "1999-01-02", "next": reverse("core:events"),
            "role": User.Role.ADMIN,  # ignoré : non modifiable
        })
        self.assertRedirects(response, reverse("core:events"))
        self.me.refresh_from_db()
        self.assertEqual(self.me.last_name, "Nouveau")
        self.assertEqual(self.me.role, User.Role.PARTICIPANT)

    def test_profile_errors_render_page(self):
        response = self.client.post(reverse("core:profile"), {"first_name": "", "last_name": "X", "birth_date": "2999-01-01"})
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "La date de naissance doit être dans le passé.", status_code=400)

    def test_external_next_is_ignored(self):
        response = self.client.post(reverse("core:profile"), {
            "first_name": "Khadija", "last_name": "Test", "next": "https://evil.example/",
        })
        self.assertRedirects(response, reverse("core:my_space"))

    def test_password_change(self):
        response = self.client.post(reverse("core:password"), {
            "old_password": PASSWORD, "new_password1": "Autre-Mot!2026x", "new_password2": "Autre-Mot!2026x",
        })
        self.assertRedirects(response, reverse("core:my_space"))
        self.me.refresh_from_db()
        self.assertTrue(self.me.check_password("Autre-Mot!2026x"))

    def test_delete_requires_password_and_confirmation(self):
        url = reverse("core:delete_account")
        self.client.post(url, {"password": PASSWORD})
        self.client.post(url, {"password": "faux", "confirm": "1"})
        self.assertTrue(User.objects.filter(pk=self.me.pk).exists())

    def test_delete_own_account(self):
        Registration.objects.create(user=self.me, event_id=4, ticket_type="standard")
        response = self.client.post(reverse("core:delete_account"), {"password": PASSWORD, "confirm": "1"})
        self.assertRedirects(response, reverse("core:home"))
        self.assertFalse(User.objects.filter(pk=self.me.pk).exists())
        self.assertFalse(Registration.objects.filter(event_id=4).exists())
        self.assertNotIn("_auth_user_id", self.client.session)
        from users_teams.models import AccountActivity
        self.assertEqual(AccountActivity.objects.get().target_label, "Khadija Test")

    def test_last_admin_cannot_delete_self(self):
        admin = make_user("admin@test.tn", role=User.Role.ADMIN)
        self.client.force_login(admin)
        self.client.post(reverse("core:delete_account"), {"password": PASSWORD, "confirm": "1"})
        self.assertTrue(User.objects.filter(pk=admin.pk).exists())

    def test_attendance_blocks_deletion(self):
        from django.utils import timezone
        from registration_access.models import AccessPoint, Attendance

        now = timezone.now()
        event = Event.objects.create(
            title="Festival", description="Desc", event_type=Event.EventType.FESTIVAL,
            start_date=now, end_date=now, registration_deadline=now,
            capacity=100, ticket_price=0, location="Tunis", status=Event.Status.PUBLISHED,
        )
        reg = Registration.objects.create(user=self.me, event_id=event.pk, ticket_type="standard",
                                          status="confirmed", payment_status="paid")
        ticket = Ticket.objects.create(registration=reg, price="0.00")
        point = AccessPoint.objects.create(event_id=event.pk, name="Porte", location="Hall")
        Attendance.objects.create(ticket=ticket, entry_point=point)
        response = self.client.post(reverse("core:delete_account"), {"password": PASSWORD, "confirm": "1"})
        self.assertEqual(response.status_code, 400)
        self.assertTrue(User.objects.filter(pk=self.me.pk).exists())
        self.assertIn("_auth_user_id", self.client.session)


class EventCalendarTests(TestCase):
    """Calendrier des événements publiés sur l'accueil."""

    def make_event(self, title, start, days=0, status=None, category="hackathon"):
        from datetime import timedelta
        from decimal import Decimal

        return Event.objects.create(
            title=title, description="Desc", event_type=Event.EventType.FESTIVAL, category=category,
            start_date=start, end_date=start + timedelta(days=days, hours=3),
            registration_deadline=start - timedelta(days=1), capacity=100,
            ticket_price=Decimal("10.00"), location="Tunis", status=status or Event.Status.PUBLISHED,
        )

    def month_start(self, year, month):
        from datetime import datetime
        from django.utils import timezone

        return timezone.make_aware(datetime(year, month, 10, 18, 30))

    def test_home_shows_calendar_of_current_month(self):
        from django.utils import timezone

        today = timezone.localdate()
        self.make_event("Concert du mois", self.month_start(today.year, today.month))
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, 'data-calendar')
        self.assertContains(response, "Concert du mois")
        self.assertContains(response, "18:30")

    def test_only_published_events_are_shown(self):
        self.make_event("Brouillon secret", self.month_start(2026, 3), status=Event.Status.DRAFT)
        self.make_event("Festival public", self.month_start(2026, 3))
        response = self.client.get(reverse("core:calendar"), {"mois": "2026-03"})
        self.assertContains(response, "Festival public")
        self.assertNotContains(response, "Brouillon secret")
        self.assertContains(response, "Mars 2026")

    def test_multi_day_event_appears_on_each_day(self):
        self.make_event("Festival trois jours", self.month_start(2026, 5), days=2)
        cal = self.client.get(reverse("core:calendar"), {"mois": "2026-05"}).context["cal"]
        days = [d["date"].day for week in cal["weeks"] for d in week if d["in_month"] and d["count"]]
        self.assertEqual(days, [10, 11, 12])

    def test_navigation_links_and_invalid_month(self):
        cal = self.client.get(reverse("core:calendar"), {"mois": "2026-01"}).context["cal"]
        self.assertEqual((cal["prev"], cal["next"]), ("2025-12", "2026-02"))
        response = self.client.get(reverse("core:calendar"), {"mois": "pas-un-mois"})
        self.assertEqual(response.status_code, 200)

    def test_event_chip_links_to_public_detail_and_overflow(self):
        start = self.month_start(2026, 6)
        first = self.make_event("Un", start)
        self.make_event("Deux", start)
        self.make_event("Trois", start)
        response = self.client.get(reverse("core:calendar"), {"mois": "2026-06"})
        self.assertContains(response, first.get_absolute_url())
        self.assertContains(response, "+1 autre")
