"""Studio de campagne, publication réelle, liens suivis et résultats.
Aucun test n'appelle l'IA ni Telegram : leurs réponses sont remplacées."""

import io
import json
import os
import socket
import tempfile
import urllib.error
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from events_program.models import Activity, Event
from registration_access.models import Registration

from . import ai, campaign as studio, facts, publishing, pulse
from .models import (
    Campaign, CampaignItem, Communication, Delivery, EventPause, LinkClick, Publication,
)
from .keys import load_keys
from .test_watch import at, url
from .tests import ManagementTestCase, local_dt

BROWSER = {"HTTP_USER_AGENT": "Mozilla/5.0"}
TELEGRAM = {"TELEGRAM_BOT_TOKEN": "123:secret", "TELEGRAM_CHAT_ID": "@canal", "COMMUNICATION_SIMULATED_CHANNEL": False}


class CampaignTestCase(ManagementTestCase):
    def setUp(self):
        super().setUp()
        for target in ("communication_media.ai.is_configured",):
            patcher = mock.patch(target, return_value=False)
            patcher.start()
            self.addCleanup(patcher.stop)
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "PUBLIC_URL"):
            os.environ.pop(f"FANNFLOW_{name}", None)
        start = timezone.localtime().replace(hour=20, minute=0, second=0, microsecond=0) + timedelta(days=30)
        self.event = Event.objects.create(
            title="Nuits de Carthage", description="Trois soirées de musique", event_type="festival",
            start_date=start, end_date=start + timedelta(days=2, hours=3),
            registration_deadline=start - timedelta(days=2), capacity=600, location="Acropolium",
            ticket_price=20, vip_ticket_price=50, status="published",
        )
        self.event = Event.objects.get(pk=self.event.pk)

    def post_telegram(self, content="Rendez-vous à Carthage", minutes=-1, **fields):
        return Publication.objects.create(**{
            "platform": "telegram", "event": self.event, "content": content, "status": "programmee",
            "publication_date": timezone.now() + timedelta(minutes=minutes), **fields,
        })

    def run_campaign(self):
        campaign = studio.start(self.event)
        while campaign.step != Campaign.Step.DONE:
            studio.advance(campaign)
        return campaign


class FactCheckTests(CampaignTestCase):
    def setUp(self):
        super().setUp()
        Event.objects.filter(pk=self.event.pk).update(
            start_date=at(2027, 1, 28, 20), end_date=at(2027, 1, 30, 23, 30),
            registration_deadline=at(2027, 1, 20, 18),
        )
        self.event.refresh_from_db()

    def test_true_statements_pass_in_three_languages(self):
        for text in (
            "Du 28 au 30 janvier 2027 à 20h, 20 DT, VIP à 50 dinars", "jeudi 28 janvier", "28/01/2027, 2027-01-29",
            "Thursday, January 28, 2027 at 8 PM", "from 28 to 30 January 2027 at 11:30 pm",
            "من 28 إلى 30 جانفي 2027 بسعر 20 دينار", "٢٨ جانفي", "600 places", "Inscription avant le 20 janvier",
            "à 20 heures, 20 Tunisian dinars, TND 20", "الساعة 8 مساءً بسعر 20 ديناراً", "Trois soirées, two evenings, 3 jours",
            "Edition de janvier 2027 #Carthage2027",
        ):
            with self.subTest(text=text):
                self.assertEqual(facts.check(self.event, text), [])

    def test_invented_facts_are_reported(self):
        for text, expected in {
            "le 5 février": "Date « 5 février »", "vendredi 28 janvier": "ce jour est un jeudi",
            "le 28 janvier 2028": "Date", "On February 5": "Date", "31 جانفي": "Date",
            "25 DT": "Prix « 25 DT »", "20,50 DT": "Prix", "à 21h30": "Heure « 21h30 »", "at 9 PM": "Heure",
            "95 % de satisfaction": "Nombre « 95 »", "1 200 places": "Nombre « 1 200 »",
            "entrée gratuite": "payant", "free admission": "payant", "الدخول مجاني": "payant",
            "trente dinars": "en chiffres", "le vingt-huit janvier": "en chiffres", "à vingt heures": "en chiffres",
            "thirty Tunisian dinars": "en chiffres", "the twenty-eighth of January": "en chiffres",
            "at eight in the evening": "en chiffres", "بسعر عشرين ديناراً": "en chiffres",
            "الساعة الثامنة": "en chiffres", "الساعة 9 مساءً": "Heure", "TND 25": "Prix",
            "https://exemple.tn": "sans source", "presse@exemple.tn": "sans source",
        }.items():
            with self.subTest(text=text):
                issues = facts.check(self.event, text)
                self.assertEqual(len(issues), 1, issues)
                self.assertIn(expected, issues[0])

    def test_numbers_of_the_sheet_are_allowed(self):
        Activity.objects.create(
            event=self.event, title="Atelier 12 cordes", activity_type="atelier",
            start_time=at(2027, 1, 29, 15), end_time=at(2027, 1, 29, 17),
        )
        self.assertEqual(facts.check(self.event, "12 cordes, le 29 janvier à 15h"), [])

    def test_complete_text_needs_date_and_place(self):
        self.assertEqual(len(facts.check(self.event, "Venez !", complete=True)), 2)
        self.assertEqual(facts.check(self.event, "Le 28 janvier, Acropolium", complete=True), [])

    def test_domino_follows_english_and_arabic_releases(self):
        texts = ["From 28 to 30 January 2027", "January 28, 2027", "Thursday 28 January", "من 28 إلى 30 جانفي 2027"]
        items = [
            Communication.objects.create(title="T", content=text, event=self.event, status="valide") for text in texts
        ]
        self.event.start_date, self.event.end_date = at(2027, 2, 4, 20), at(2027, 2, 6, 23, 30)
        self.event.save()
        fixed = [item.impact_alerts.first().new_text for item in items]
        self.assertEqual(fixed, [
            "4 to 6 February 2027", "February 4, 2027", "Thursday 4 February", "4 إلى 6 فيفري 2027",
        ])


@override_settings(AI_EVENT_ARCHITECT_API_URL="https://ia.test/chat", AI_EVENT_ARCHITECT_API_KEY="cle-secrete",
                   AI_EVENT_ARCHITECT_MODEL="principal", AI_BACKUP_MODEL="secours, dernier")
class BackupModelTests(TestCase):
    def ask(self, *answers):
        with mock.patch("communication_media.ai.urllib.request.urlopen", side_effect=answers) as call, \
                self.assertLogs("communication_media.ai", "WARNING") as logs:
            result = ai.ask_json("Consigne", {})
        self.assertNotIn("cle-secrete", "".join(logs.output))
        return result, [json.loads(c.args[0].data)["model"] for c in call.call_args_list]

    def error(self, code):
        return urllib.error.HTTPError("https://ia.test/chat", code, "", {}, None)

    def test_busy_model_is_replaced_by_the_backup(self):
        broken = io.BytesIO(json.dumps({"choices": [{"message": {"content": '{"coupé'}}]}).encode())
        for problem in (self.error(503), self.error(429), TimeoutError(), broken):
            good = io.BytesIO(json.dumps({"choices": [{"message": {"content": '{"ok": true}'}}]}).encode())
            self.assertEqual(self.ask(problem, good), ({"ok": True}, ["principal", "secours"]))

    def test_wrong_key_is_not_retried_and_double_failure_is_silent(self):
        self.assertEqual(self.ask(self.error(401)), (None, ["principal"]))
        self.assertEqual(self.ask(*[self.error(503)] * 3), (None, ["principal", "secours", "dernier"]))


class StudioTests(CampaignTestCase):
    def test_full_campaign_step_by_step_without_ai(self):
        response = self.client.post(url("campaign_create"), {"event": self.event.pk})
        campaign = Campaign.objects.get()
        self.assertRedirects(response, campaign.get_absolute_url())
        for done in (False, False, False, True):
            answer = self.client.post(url("campaign_step", campaign.pk), HTTP_ACCEPT="application/json").json()
            self.assertEqual(answer["done"], done)
        self.assertEqual(campaign.items.count(), 8)
        for item in campaign.items.all():
            with self.subTest(item=item.label):
                self.assertEqual(item.issues, [])
                self.assertGreaterEqual(item.score, studio.GOOD_SCORE)
        page = self.client.get(campaign.get_absolute_url())
        self.assertContains(page, "Vérificateur de faits")
        self.assertContains(page, 'dir="rtl"')
        self.assertContains(self.client.get(url("campaign_list")), "Textes approuvés : 0 sur 8")
        answer = self.client.post(url("campaign_step", campaign.pk), HTTP_ACCEPT="application/json")
        self.assertEqual(answer.status_code, 409)

    def test_local_texts_are_right_for_free_and_one_day_events(self):
        self.event.ticket_price = 0
        self.event.end_date = self.event.start_date + timedelta(hours=2)
        self.event.save()
        for item in self.run_campaign().items.all():
            self.assertEqual(item.issues, [], item.content)

    def test_impossible_events_are_refused(self):
        for changes, reason in (
            ({"status": "draft"}, "n’est pas publié"),
            ({"start_date": timezone.now() - timedelta(hours=1)}, "a déjà commencé"),
        ):
            with self.subTest(reason=reason):
                Event.objects.filter(pk=self.event.pk).update(**changes)
                response = self.client.post(url("campaign_create"), {"event": self.event.pk}, follow=True)
                self.assertContains(response, reason)
                Event.objects.filter(pk=self.event.pk).update(status="published", start_date=self.event.start_date)
        EventPause.objects.create(event=self.event, reason="Révision")
        self.assertContains(self.client.post(url("campaign_create"), {"event": self.event.pk}, follow=True), "en pause")
        self.assertFalse(Campaign.objects.exists())
        self.assertEqual(self.client.post(url("campaign_create"), {"event": "x"}).status_code, 404)

    def test_a_step_cannot_run_twice_at_once_and_a_crash_can_be_resumed(self):
        campaign = studio.start(self.event)
        Campaign.objects.filter(pk=campaign.pk).update(claimed_at=timezone.now())
        with self.assertRaisesMessage(studio.ActionRefused, "déjà en cours"):
            studio.advance(campaign)
        Campaign.objects.filter(pk=campaign.pk).update(claimed_at=None)
        with mock.patch("communication_media.campaign.local_post", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            studio.advance(campaign)
        studio.advance(campaign)
        self.assertEqual(campaign.items.count(), 8)

    def test_ai_lie_is_corrected_only_by_a_verified_rewrite(self):
        good = studio.local_press_release(self.event, "fr")
        lie = {"communiques": {"fr": {"titre": "Carthage", "texte": "Le 5 mars à l’Acropolium, 99 DT. Réservez."}},
               "publications": {"facebook": "Déjà 10 000 billets vendus !"}}

        def critic(_instructions, data, timeout=0):
            if "textes" not in data:
                return lie
            by_label = {text["support"]: text["id"] for text in data["textes"]}
            return {"textes": [
                {"id": by_label["Communiqué — Français"], "titre": good[0], "texte": good[1], "remarque": "Faits corrigés"},
                {"id": by_label["Facebook"], "titre": "", "texte": "Déjà 5 000 billets !"},
                {"id": 999999, "texte": "inconnu"}, "bruit",
            ]}

        with mock.patch("communication_media.ai.ask_json", side_effect=critic):
            campaign = self.run_campaign()
        release = campaign.items.get(language="fr", platform="")
        self.assertTrue(release.rewritten and release.from_ai)
        self.assertEqual((release.issues, release.remark), ([], "Faits corrigés"))
        facebook = campaign.items.get(platform="facebook")
        self.assertFalse(facebook.rewritten)
        self.assertIn("10 000", facebook.issues[0])
        response = self.client.post(url("campaign_item_approve", facebook.pk), follow=True)
        self.assertContains(response, "approbation refusée")
        self.assertFalse(Publication.objects.exists())

    def test_malformed_ai_answers_fall_back_to_local_texts(self):
        for answer in ({}, {"communiques": [], "publications": "x"}, {"communiques": {"fr": 3}, "publications": {"x": 4}}):
            with self.subTest(answer=answer), mock.patch("communication_media.ai.ask_json", return_value=answer):
                campaign = self.run_campaign()
                self.assertFalse(campaign.items.filter(from_ai=True).exists())

    def test_approval_creates_real_contents_once(self):
        campaign = self.run_campaign()
        release, post = campaign.items.get(language="ar"), campaign.items.get(platform="telegram")
        self.client.post(url("campaign_item_approve", release.pk))
        self.client.post(url("campaign_item_approve", post.pk))
        communication, publication = Communication.objects.get(), Publication.objects.get()
        self.assertEqual((communication.status, communication.language), ("valide", "ar"))
        self.assertEqual((publication.status, publication.platform), ("programmee", "telegram"))
        self.assertLess(publication.publication_date, self.event.start_date)
        response = self.client.post(url("campaign_item_approve", post.pk), follow=True)
        self.assertContains(response, "déjà été traité")
        self.assertEqual(Publication.objects.count(), 1)

    def test_edit_is_checked_and_reject_is_final(self):
        item = self.run_campaign().items.get(platform="facebook")
        response = self.client.post(url("campaign_item_edit", item.pk), {"content": "Billet à 99 DT"}, follow=True)
        self.assertContains(response, "Prix « 99 DT »")
        self.client.post(url("campaign_item_edit", item.pk), {"content": "Billet à 20 DT"})
        item.refresh_from_db()
        self.assertEqual(item.issues, [])
        self.assertContains(self.client.post(url("campaign_item_edit", item.pk), {"content": " "}, follow=True), "vides")
        self.client.post(url("campaign_item_reject", item.pk))
        self.client.post(url("campaign_item_approve", item.pk))
        self.assertFalse(Publication.objects.exists())

    def test_event_change_or_pause_after_writing_blocks_approval(self):
        campaign = self.run_campaign()
        post, other = campaign.items.get(platform="telegram"), campaign.items.get(platform="linkedin")
        EventPause.objects.create(event=self.event, reason="Révision")
        self.assertContains(self.client.post(url("campaign_item_approve", other.pk), follow=True), "en pause")
        EventPause.objects.all().delete()
        self.event.ticket_price = 35
        self.event.save()
        self.assertContains(self.client.post(url("campaign_item_approve", post.pk), follow=True), "approbation refusée")
        self.assertFalse(Publication.objects.exists())

    def test_planning_stays_before_a_close_event_and_moves_a_taken_slot(self):
        start = timezone.now().replace(second=0, microsecond=0) + timedelta(days=2)
        Event.objects.filter(pk=self.event.pk).update(start_date=start, end_date=start + timedelta(hours=3))
        self.event.refresh_from_db()
        campaign = self.run_campaign()
        for item in campaign.items.exclude(platform=""):
            self.assertTrue(timezone.now() < item.planned_at < start)
        item = campaign.items.get(platform="telegram")
        taken = self.post_telegram(publication_date=item.planned_at)
        self.client.post(url("campaign_item_approve", item.pk))
        item.refresh_from_db()
        self.assertEqual(item.publication.publication_date - taken.publication_date, timedelta(hours=1))


@override_settings(**TELEGRAM)
class DeliveryTests(CampaignTestCase):
    def telegram(self, **behaviour):
        behaviour = behaviour or {"return_value": io.BytesIO(b'{"ok": true, "result": {"message_id": 77}}')}
        patcher = mock.patch("communication_media.publishing.urllib.request.urlopen", **behaviour)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def send(self, post):
        return self.client.post(url("publication_send", post.pk), follow=True)

    def test_scheduled_post_is_sent_with_its_link_and_only_once(self):
        call, post = self.telegram(), self.post_telegram()
        self.assertContains(self.send(post), "Publication envoyée sur Telegram")
        body = json.loads(call.call_args.args[0].data)
        self.assertEqual(body["chat_id"], "@canal")
        self.assertIn(f"/communication/l/{post.tracked_link.code}/", body["text"])
        post.refresh_from_db()
        self.assertEqual((post.status, post.delivery.external_id), ("publiee", "77"))
        self.assertContains(self.send(post), "jamais deux fois")
        self.assertEqual(call.call_count, 1)

    def test_two_simultaneous_requests_send_one_message(self):
        post = self.post_telegram()
        call = self.telegram(side_effect=lambda *a, **k: (
            self.assertRaises(studio.ActionRefused, publishing._claim, post),
            io.BytesIO(b'{"result": {"message_id": 1}}'),
        )[1])
        publishing.deliver(post, "http://test")
        self.assertEqual(call.call_count, 1)

    def test_rules_are_checked_again_at_the_last_moment(self):
        call = self.telegram()
        cases = {
            "Seule une publication programmée": self.post_telegram(status="brouillon"),
            "n’envoie pas encore sur Facebook": self.post_telegram(platform="facebook"),
            "aucun événement": self.post_telegram(event=None),
        }
        for reason, post in cases.items():
            with self.subTest(reason=reason):
                self.assertContains(self.send(post), reason)
        Publication.objects.all().delete()
        post = self.post_telegram("Rendez-vous à l’Acropolium")
        self.event.location = "Carthage"
        self.event.save()
        self.assertContains(self.send(post), "Information périmée")
        Publication.objects.filter(pk=post.pk).update(content="Rendez-vous")
        EventPause.objects.create(event=self.event, reason="Révision")
        self.assertContains(self.send(post), "en pause")
        call.assert_not_called()
        self.assertContains(self.send(self.post_telegram("Annulation", minutes=-90, is_rectification=True)), "occupe ce créneau")
        post.delete()
        self.assertContains(self.send(Publication.objects.get(content="Annulation")), "envoyée")

    def test_refused_message_is_retried_three_times(self):
        call, post = self.telegram(side_effect=lambda *a, **k: (_ for _ in ()).throw(urllib.error.HTTPError(
            "https://api.telegram.org/bot123:secret/", 400, "Bad", {}, io.BytesIO(b'{"description": "chat not found"}')
        ))), self.post_telegram()
        for attempt in range(1, 4):
            publishing.publish_due("http://test")
            delivery = Delivery.objects.get()
            self.assertEqual((delivery.status, delivery.attempts), ("echec", attempt))
            self.assertIn("chat not found", delivery.error)
            self.assertNotIn("secret", delivery.error)
            publishing.publish_due("http://test")  # trop tôt : rien
            Delivery.objects.exclude(next_attempt_at=None).update(next_attempt_at=timezone.now())
        publishing.publish_due("http://test")
        self.assertEqual(call.call_count, 3)
        post.refresh_from_db()
        self.assertEqual(post.status, "programmee")

    def test_lost_connection_is_never_resent_blindly(self):
        call, post = self.telegram(side_effect=TimeoutError()), self.post_telegram()
        self.assertContains(self.send(post), "Vérifiez le canal")
        publishing.publish_due("http://test")
        self.send(post)
        self.assertEqual(call.call_count, 1)
        self.client.post(url("publication_settle", post.pk), {"arrived": "non"})
        self.assertEqual(Delivery.objects.get().status, "echec")
        Delivery.objects.update(status="incertaine")
        self.client.post(url("publication_settle", post.pk), {"arrived": "oui"})
        post.refresh_from_db()
        self.assertEqual(post.status, "publiee")
        response = self.client.post(url("publication_settle", post.pk), {"arrived": "non"}, follow=True)
        self.assertContains(response, "pas à vérifier")

    def test_offline_is_a_safe_failure(self):
        self.telegram(side_effect=urllib.error.URLError(socket.gaierror()))
        self.assertContains(self.send(self.post_telegram()), "Vérifiez Internet")
        self.assertEqual(Delivery.objects.get().status, "echec")

    def test_command_sends_what_is_due_and_flags_interrupted_sendings(self):
        call = self.telegram()
        self.post_telegram("Maintenant")
        self.post_telegram("Plus tard", minutes=120)
        stuck = self.post_telegram("Interrompue", minutes=-200)
        Delivery.objects.create(publication=stuck, status="envoi", started_at=timezone.now() - timedelta(hours=1))
        output = io.StringIO()
        call_command("publish_due", stdout=output)
        self.assertIn("Envoyée", output.getvalue())
        self.assertEqual(call.call_count, 1)
        self.assertEqual(Delivery.objects.get(publication=stuck).status, "incertaine")

    def test_without_channel_nothing_leaves_except_a_labelled_simulation(self):
        call, post = self.telegram(), self.post_telegram()
        with self.settings(TELEGRAM_BOT_TOKEN=""):
            self.assertContains(self.send(post), "Aucun canal Telegram")
            with self.settings(COMMUNICATION_SIMULATED_CHANNEL=True):
                self.assertContains(self.send(post), "Simulation : aucun message")
        self.assertTrue(Delivery.objects.get().simulated)
        call.assert_not_called()

    def check_connections(self):
        output = io.StringIO()
        call_command("check_connections", stdout=output, no_color=True)
        return output.getvalue()

    def test_connection_check_never_posts_nor_shows_the_token(self):
        def answer(can_post):
            return [io.BytesIO(json.dumps({"result": result}).encode()) for result in (
                {"id": 5}, {"type": "channel"}, {"status": "administrator", "can_post_messages": can_post},
            )]
        call = self.telegram(side_effect=answer(True))
        self.assertIn("Telegram : OK", self.check_connections())
        self.assertNotIn("sendMessage", "".join(c.args[0].full_url for c in call.call_args_list))
        call.side_effect = answer(False)
        self.assertIn("pas le droit de publier", self.check_connections())
        call.side_effect = urllib.error.HTTPError("https://x/bot123:secret/", 401, "", {}, None)
        text = self.check_connections()
        self.assertIn("jeton du bot est refusé", text)
        self.assertNotIn("secret", text)
        with self.settings(TELEGRAM_BOT_TOKEN=""):
            self.assertIn("IA : non configurée", self.check_connections())

    def test_keys_file_is_read_and_ignores_blank_or_foreign_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text(
                "\ufeff# note\nFANNFLOW_TEST_A = 'un=deux'\nFANNFLOW_TEST_B=\nPATH_TEST=non\n", encoding="utf-8"
            )
            load_keys(path)
            load_keys(Path(folder) / "absent")
        self.assertEqual(os.environ.get("FANNFLOW_TEST_A"), "un=deux")
        self.assertNotIn("FANNFLOW_TEST_B", os.environ)
        self.assertNotIn("PATH_TEST", os.environ)

    def test_form_refuses_to_declare_a_telegram_post_as_published(self):
        data = {"event": self.event.pk, "platform": "telegram", "content": "Texte",
                "publication_date": local_dt(hours=-1), "status": "publiee"}
        response = self.client.post(url("publication_create"), data)
        self.assertIn("réellement envoyée", response.context["form"].errors["status"][0])
        self.assertEqual(self.client.post(url("publication_create"), {**data, "platform": "facebook"}).status_code, 302)


class LinkTests(CampaignTestCase):
    def follow(self, client, post, **headers):
        return client.get(url("links:follow", post.tracked_link.code), **{**BROWSER, **headers})

    def test_public_visit_is_counted_once_and_leads_to_the_event(self):
        post, visitor = self.post_telegram(), Client()
        response = self.follow(visitor, post)
        self.assertRedirects(response, f"/evenements/{self.event.pk}/")
        self.follow(visitor, post)
        self.assertEqual(LinkClick.objects.count(), 1)
        self.follow(Client(), post)
        self.assertEqual(LinkClick.objects.count(), 2)

    def test_robots_are_not_counted_and_unknown_codes_fail(self):
        post = self.post_telegram()
        self.follow(Client(), post, HTTP_USER_AGENT="TelegramBot (like TwitterBot)")
        Client().head(url("links:follow", post.tracked_link.code), **BROWSER)
        self.assertFalse(LinkClick.objects.exists())
        self.assertEqual(Client().get(url("links:follow", "inconnu"), **BROWSER).status_code, 404)

    def test_unpublished_event_leads_to_the_catalogue(self):
        post = self.post_telegram()
        Event.objects.filter(pk=self.event.pk).update(status="draft")
        self.assertRedirects(self.follow(Client(), post), "/evenements/")

    def test_only_the_redirection_is_public(self):
        campaign, post = self.run_campaign(), self.post_telegram()
        item = campaign.items.first()
        for page in (
            url("campaign_list"), url("campaign_create"), url("campaign_detail", campaign.pk),
            url("campaign_step", campaign.pk), url("campaign_item_approve", item.pk),
            url("campaign_item_edit", item.pk), url("campaign_item_reject", item.pk), url("results"),
            url("publication_send", post.pk), url("publication_settle", post.pk), url("publication_qr", post.pk),
        ):
            self.assertIn("/users/connexion/", Client().post(page).url, page)

    def test_detail_page_shows_link_and_qr_code(self):
        post = self.post_telegram(platform="instagram")
        page = self.client.get(post.get_absolute_url())
        self.assertContains(page, post.tracked_link.code)
        self.assertContains(page, "Collez-le dans votre publication Instagram")
        response = self.client.get(url("publication_qr", post.pk))
        self.assertEqual(response["Content-Type"], "image/svg+xml")
        self.assertIn(b"<svg", response.content)


class PulseTests(CampaignTestCase):
    def publish(self, platform, clicks, hour=19, days=5, late=0):
        when = timezone.localtime().replace(hour=hour, minute=0, second=0, microsecond=0) - timedelta(days=days)
        post = self.post_telegram(platform=platform, status="publiee", publication_date=when)
        LinkClick.objects.bulk_create(
            LinkClick(link=post.tracked_link, clicked_at=when + delay)
            for delay in [timedelta(hours=1)] * clicks + [timedelta(hours=50)] * late
        )
        return post

    def test_too_little_data_gives_no_recommendation(self):
        self.publish("telegram", 90)
        self.publish("facebook", 1)
        response = self.client.get(url("results"))
        self.assertContains(response, "Pas encore de recommandation", count=2)
        self.assertEqual(pulse.best_hour(), (18, False))

    def test_clear_winner_is_recommended_and_used_by_the_planner(self):
        for _ in range(4):
            self.publish("telegram", 30, hour=9)
            self.publish("facebook", 8, hour=19)
        response = self.client.get(url("results"))
        self.assertContains(response, "Recommandé : <strong>Telegram</strong>")
        self.assertEqual(pulse.best_hour(), (9, True))
        planned = self.run_campaign().items.get(platform="telegram").planned_at
        self.assertEqual(timezone.localtime(planned).hour, 9)

    def test_equal_options_are_not_separated(self):
        for _ in range(3):
            self.publish("telegram", 10)
            self.publish("facebook", 10)
        rows = pulse.analyse(pulse.measured_posts())[0]
        self.assertEqual(len(rows), 2)
        self.assertIsNone(pulse.recommendation(rows))
        self.assertContains(self.client.get(url("results")), "Trop serré")

    def test_one_lucky_post_is_not_a_winner(self):
        for telegram, facebook in ((2, 9), (75, 10), (4, 11)):
            self.publish("telegram", telegram)
            self.publish("facebook", facebook)
        rows = pulse.analyse(pulse.measured_posts())[0]
        self.assertEqual(rows[0]["key"], "telegram")
        self.assertIsNone(pulse.recommendation(rows))
        self.assertEqual((pulse.percent_text(1), pulse.percent_text(0)), ("plus de 99 %", "moins de 1 %"))

    def test_only_the_first_48_hours_count(self):
        self.publish("telegram", 4, late=9)
        self.publish("facebook", 7, days=1)
        self.assertEqual([post.n_clicks for post in pulse.measured_posts()], [4])

    def test_registrations_before_and_after(self):
        post = self.publish("telegram", 1)
        for hours, status in ((-3, "confirmed"), (2, "confirmed"), (3, "pending"), (4, "cancelled"), (60, "confirmed")):
            item = Registration(user=self.staff, event_id=self.event.pk, status=status, ticket_type="standard")
            Registration.objects.bulk_create([item])
            Registration.objects.filter(pk=Registration.objects.order_by("-pk").first().pk).update(
                registration_date=post.publication_date + timedelta(hours=hours)
            )
        row = pulse.with_registrations([post])[0]
        self.assertEqual((row.before, row.after), (1, 2))

    def test_simulated_visits_are_always_announced(self):
        call_command("seed_communication_media", "--resultats", stdout=io.StringIO())
        call_command("seed_communication_media", "--resultats", stdout=io.StringIO())
        self.assertEqual(Publication.objects.filter(content__contains="simulée").count(), 24)
        self.assertContains(self.client.get(url("results")), "Données simulées")
