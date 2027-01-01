"""Effet Domino, Bouton Pause et Conférence Blanche. Aucun test n'appelle l'IA
réelle : elle est désactivée, ou remplacée par une réponse fixe."""

import io
import json
import urllib.error
from datetime import datetime, timedelta
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from events_program.models import Event

from . import ai, impact
from .models import Communication, EventChange, EventPause, ImpactAlert, PressKit, Publication
from .tests import ManagementTestCase, local_dt


def at(*args):
    return timezone.make_aware(datetime(*args))


def url(name, *args):
    return reverse(f"communication_media:{name}", args=args)


class WatchTestCase(ManagementTestCase):
    """Événement du 10 au 12 juillet 2027 à 20 h, à l'Acropolium, 20 DT."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch("communication_media.ai.is_configured", return_value=False)
        self.ai_ready = patcher.start()
        self.addCleanup(patcher.stop)
        self.event = Event.objects.get(pk=self.event.pk)
        self.change(
            start_date=at(2027, 7, 10, 20), end_date=at(2027, 7, 12, 23),
            registration_deadline=at(2027, 7, 1), location="Acropolium", ticket_price=20,
        )
        EventChange.objects.all().delete()

    def change(self, **fields):
        for name, value in fields.items():
            setattr(self.event, name, value)
        self.event.save()
        self.event = Event.objects.get(pk=self.event.pk)

    def move(self):
        self.change(start_date=at(2027, 7, 17, 20), end_date=at(2027, 7, 19, 23))

    def communication(self, content="Rendez-vous le 10 juillet.", status="brouillon", **fields):
        return Communication.objects.create(
            title=fields.pop("title", "Infos"), content=content, status=status, event=self.event, **fields
        )

    def publication(self, content="Rendez-vous le 10 juillet.", status="programmee", days=5, **fields):
        return Publication.objects.create(
            platform=fields.pop("platform", "facebook"), content=content, status=status, event=self.event,
            publication_date=timezone.now() + timedelta(days=days), **fields
        )

    def open_alerts(self, **filters):
        return ImpactAlert.objects.filter(status="ouverte", **filters)

    def communication_data(self, item, **overrides):
        return {
            "event": self.event.pk, "title": item.title, "type": item.type, "content": item.content,
            "language": "fr", "status": item.status, "publication_date": local_dt(days=-1), **overrides,
        }

    def publication_data(self, **overrides):
        return {
            "event": self.event.pk, "platform": "linkedin", "content": "Bientôt !",
            "publication_date": local_dt(days=3), "status": "programmee", **overrides,
        }


class DetectionTests(WatchTestCase):
    def pairs(self, text):
        return [(hit.old, hit.new) for hit in impact.find_stale_facts(self.event, text)]

    def test_every_way_to_write_the_date(self):
        self.move()
        for text, expected in {
            "le 10 juillet": ("10 juillet", "17 juillet"),
            "le 10 juillet 2027": ("10 juillet 2027", "17 juillet 2027"),
            "Samedi 10 juillet": ("Samedi 10 juillet", "Samedi 17 juillet"),
            "le 10/07/2027.": ("10/07/2027", "17/07/2027"),
            "le 10/07": ("10/07", "17/07"),
            "2027-07-10": ("2027-07-10", "2027-07-17"),
            "du 10 au 12 juillet 2027": ("du 10 au 12 juillet 2027", "du 17 au 19 juillet 2027"),
            "jusqu’au 12 juillet": ("12 juillet", "19 juillet"),
        }.items():
            with self.subTest(text=text):
                self.assertEqual(self.pairs(text), [expected])

    def test_unrelated_dates_are_ignored(self):
        self.move()
        for text in ("le 10 juillet 2025", "le 110 juillet", "le 17 juillet", "10/07/2025", "réf. 5/10/07"):
            with self.subTest(text=text):
                self.assertEqual(self.pairs(text), [])

    def test_weekday_and_year_follow_the_new_date(self):
        self.change(start_date=at(2028, 7, 9, 20), end_date=at(2028, 7, 9, 23))
        self.assertEqual(self.pairs("samedi 10 juillet"), [("samedi 10 juillet", "dimanche 9 juillet 2028")])
        self.assertEqual(self.pairs("du 10 au 12 juillet"), [("du 10 au 12 juillet", "le 9 juillet")])

    def test_time_place_price_and_title(self):
        self.change(start_date=at(2027, 7, 10, 21, 30), location="Théâtre de l’Acropolium", ticket_price=25)
        self.assertEqual(self.pairs("Dès 20h, ou 20:00"), [("20h", "21h30"), ("20:00", "21:30")])
        self.assertEqual(self.pairs("À l’ acropolium"), [("acropolium", "Théâtre de l’Acropolium")])
        self.assertEqual(self.pairs("Au Théâtre de l’Acropolium"), [])
        self.assertEqual(self.pairs("20 DT, 120 DT, 20,50 DT"), [("20 DT", "25 DT")])
        self.change(title="Nuits des Arts")
        self.assertEqual(self.pairs("Vive le Festival des Arts !"), [("Festival des Arts", "Nuits des Arts")])

    def test_free_entrance_is_flagged_without_automatic_text(self):
        self.change(ticket_price=0)
        self.assertEqual(self.pairs("Billet : 20 DT"), [("20 DT", "0 DT")])
        EventChange.objects.all().delete()
        self.change(ticket_price=15)
        self.assertEqual(self.pairs("Entrée libre"), [("Entrée libre", "")])


class DominoTests(WatchTestCase):
    def test_event_form_of_the_other_module_triggers_alerts(self):
        draft, post = self.communication(), self.publication("J-7 ! Le 10 juillet.")
        other = Communication.objects.create(title="Autre", content="10 juillet", event=self.other_event)
        self.move()
        self.assertEqual(self.open_alerts(communication=draft).get().new_text, "17 juillet")
        self.assertEqual(
            set(self.open_alerts(publication=post).values_list("old_text", "source")),
            {("10 juillet", "local"), ("J-7", "relatif")},
        )
        self.assertFalse(self.open_alerts(communication=other).exists())
        self.assertContains(self.client.get(url("home")), "3 passages à vérifier")
        self.assertContains(self.client.get(draft.get_absolute_url()), "L’événement a changé.")
        self.assertContains(self.client.get(url("communication_list")), "À vérifier")
        self.assertContains(self.client.get(url("follow_up")), "3 passages à vérifier")
        self.assertContains(self.client.get(url("event_follow_up", self.event.pk)), "Appliquer la correction")

    def test_saving_an_event_without_change_does_nothing(self):
        self.communication()
        self.event.save()
        self.change(capacity=300)
        self.assertFalse(EventChange.objects.exists())

    def test_archived_cancelled_and_rectifying_contents_are_not_watched(self):
        self.communication(status="archive")
        self.publication(status="annulee")
        self.communication(type="rectificatif")
        self.move()
        self.assertFalse(ImpactAlert.objects.exists())

    def test_apply_fixes_title_and_content_and_closes_the_alert(self):
        item = self.communication("Le 10 juillet, oui le 10 juillet.", title="Rendez-vous le 10 juillet")
        self.move()
        self.client.post(url("alert_apply", self.open_alerts().get().pk))
        item.refresh_from_db()
        self.assertEqual(item.content, "Le 17 juillet, oui le 17 juillet.")
        self.assertEqual(item.title, "Rendez-vous le 17 juillet")
        self.assertEqual(ImpactAlert.objects.get().status, "corrigee")

    def test_apply_is_refused_for_an_online_content(self):
        item = self.communication(status="publie")
        self.move()
        response = self.client.post(url("alert_apply", self.open_alerts().get().pk), follow=True)
        self.assertContains(response, "Préparez un rectificatif")
        item.refresh_from_db()
        self.assertIn("10 juillet", item.content)

    def test_apply_respects_the_platform_limit(self):
        self.publication("Acropolium " + "a" * 265, platform="x")
        self.change(location="Théâtre municipal de Tunis")
        response = self.client.post(url("alert_apply", self.open_alerts().get().pk), follow=True)
        self.assertContains(response, "dépasse 280 caractères")

    def test_rectification_of_a_published_communication(self):
        item = self.communication("Le 10 juillet à l’Acropolium", status="publie")
        self.change(start_date=at(2027, 7, 11, 20), location="Carthage")
        self.assertEqual(self.open_alerts().count(), 2)
        self.client.post(url("alert_rectify", self.open_alerts().first().pk))
        draft = Communication.objects.exclude(pk=item.pk).get()
        self.assertEqual((draft.type, draft.status), ("rectificatif", "brouillon"))
        self.assertIn("« 10 juillet » devient « 11 juillet »", draft.content)
        self.assertIn("« Acropolium » devient « Carthage »", draft.content)
        self.assertFalse(self.open_alerts().exists())
        item.save()  # déjà rectifié : aucune nouvelle alerte
        self.assertFalse(self.open_alerts().exists())
        response = self.client.post(url("communication_update", draft.pk), self.communication_data(draft, status="publie"))
        self.assertEqual(response.status_code, 302)

    def test_rectification_of_a_publication_and_refusal_before_release(self):
        post = self.publication(status="publiee", days=-1)
        self.publication(status="programmee", platform="linkedin")
        self.move()
        self.client.post(url("alert_rectify", self.open_alerts(publication=post).get().pk))
        draft = Publication.objects.get(is_rectification=True)
        self.assertEqual((draft.status, draft.platform), ("brouillon", "facebook"))
        response = self.client.post(url("alert_rectify", self.open_alerts().get().pk), follow=True)
        self.assertContains(response, "un rectificatif est inutile")

    def test_confirmation_needs_a_reason_and_holds_until_the_next_change(self):
        item = self.communication("Prévu d’abord le 10 juillet.")
        self.move()
        alert = self.open_alerts().get()
        self.assertContains(self.client.post(url("alert_confirm", alert.pk), {"note": " "}, follow=True), "Expliquez")
        self.assertTrue(self.open_alerts().exists())
        self.client.post(url("alert_confirm", alert.pk), {"note": "Rappel de l’ancienne date"})
        item.save()
        self.assertFalse(self.open_alerts().exists())
        data = self.communication_data(item, status="valide")
        self.assertEqual(self.client.post(url("communication_update", item.pk), data).status_code, 302)
        self.change(start_date=at(2027, 7, 18, 20))
        self.assertEqual(self.open_alerts().get().new_text, "18 juillet")
        self.assertContains(self.client.post(url("alert_apply", alert.pk), follow=True), "déjà traitée")

    def test_second_change_updates_and_return_to_the_first_date_closes(self):
        self.communication()
        self.move()
        self.change(start_date=at(2027, 7, 18, 20))
        self.assertEqual(self.open_alerts().get().new_text, "18 juillet")
        self.change(start_date=at(2027, 7, 10, 20))
        self.assertFalse(self.open_alerts().exists())

    def test_forms_refuse_stale_text_and_accept_the_corrected_one(self):
        item = self.communication()
        self.move()
        page = url("communication_update", item.pk)
        response = self.client.post(page, self.communication_data(item, status="valide"))
        self.assertIn("« 10 juillet »", response.context["form"].errors["content"][0])
        response = self.client.post(page, self.communication_data(item, status="valide", content="Le 17 juillet."))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.open_alerts().exists())
        create = url("publication_create")
        response = self.client.post(create, self.publication_data(content="Le 10 juillet !"))
        self.assertIn("Information périmée", response.context["form"].errors["content"][0])
        response = self.client.post(create, self.publication_data(content="Le 10 juillet !", status="brouillon"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.open_alerts().count(), 1)

    def test_relative_expression_blocks_until_reworded(self):
        post = self.publication("J-7 avant la fête", status="brouillon")
        self.move()
        page = url("publication_update", post.pk)
        response = self.client.post(page, self.publication_data(content=post.content))
        self.assertIn("« J-7 »", response.context["form"].errors["content"][0])
        self.assertContains(self.client.post(url("alert_apply", self.open_alerts().get().pk), follow=True), "dépend du contexte")
        self.assertEqual(self.client.post(page, self.publication_data(content="Bientôt la fête")).status_code, 302)
        self.assertFalse(self.open_alerts().exists())

    def test_press_kit_refuses_a_stale_communication(self):
        item = self.communication(status="valide")
        self.move()
        data = {"event": self.event.pk, "title": "Dossier", "description": "Texte", "communications": [item.pk]}
        response = self.client.post(url("press_kit_create"), data)
        self.assertIn("information périmée", response.context["form"].errors["communications"][0])
        self.client.post(url("alert_apply", self.open_alerts().get().pk))
        self.assertEqual(self.client.post(url("press_kit_create"), data).status_code, 302)

    def test_a_failure_never_prevents_saving_the_event(self):
        with mock.patch("communication_media.impact.record_changes", side_effect=RuntimeError), self.assertLogs(
            "communication_media.signals", "ERROR"
        ):
            self.move()
        self.assertEqual(self.event.start_date, at(2027, 7, 17, 20))

    def test_event_with_alerts_can_be_deleted(self):
        item = self.communication()
        self.move()
        self.event.delete()
        item.refresh_from_db()
        self.assertIsNone(item.event)
        self.assertEqual(self.client.get(item.get_absolute_url()).status_code, 200)


class AiAnalysisTests(WatchTestCase):
    def analyse(self, answer):
        self.ai_ready.return_value = True
        with mock.patch("communication_media.ai.ask_json", return_value=answer) as call:
            response = self.client.post(url("event_analyse", self.event.pk), follow=True)
        return response, call

    def test_only_verified_suggestions_are_kept(self):
        item = self.communication("Le deuxième samedi de juillet, le 10 juillet.")
        self.move()
        key = f"C{item.pk}"
        response, _call = self.analyse({"alertes": [
            {"id": key, "passage": "deuxième samedi de juillet", "champ": "start_date", "correction": "troisième samedi de juillet"},
            {"id": key, "passage": "texte inventé", "champ": "start_date", "correction": "x"},
            {"id": key, "passage": "10 juillet", "champ": "start_date", "correction": "17 juillet"},
            {"id": "C9999", "passage": "Le", "champ": "start_date", "correction": "x"},
            "n’importe quoi",
        ]})
        self.assertContains(response, "1 passage de plus")
        self.client.post(url("alert_apply", self.open_alerts(source="ia").get().pk))
        item.refresh_from_db()
        self.assertEqual(item.content, "Le troisième samedi de juillet, le 10 juillet.")

    def test_without_key_or_answer_the_page_explains(self):
        self.communication()
        self.move()
        response = self.client.post(url("event_analyse", self.event.pk), follow=True)
        self.assertContains(response, "Aucune clé IA")
        self.assertContains(self.analyse(None)[0], "n’a pas répondu")
        self.assertEqual(self.open_alerts().count(), 1)

    def test_nothing_is_sent_without_change(self):
        self.communication()
        response, call = self.analyse({"alertes": []})
        self.assertContains(response, "Rien à analyser")
        call.assert_not_called()


class PauseTests(WatchTestCase):
    def pause(self, reason="Programme en révision"):
        return self.client.post(url("event_pause", self.event.pk), {"reason": reason}, follow=True)

    def test_pause_needs_a_reason_and_happens_once(self):
        self.assertContains(self.pause("  "), "Indiquez le motif")
        self.assertFalse(EventPause.objects.exists())
        self.assertContains(self.pause(), "est en pause")
        self.assertContains(self.pause(), "déjà en pause")

    def test_pause_blocks_scheduling_but_not_drafts_nor_rectifications(self):
        self.pause()
        create = url("publication_create")
        response = self.client.post(create, self.publication_data())
        self.assertIn("en pause", response.context["form"].errors["status"][0])
        for data in ({"status": "brouillon"}, {"is_rectification": "on"}):
            self.assertEqual(self.client.post(create, self.publication_data(**data)).status_code, 302)
        item = self.communication("Texte")
        page = url("communication_update", item.pk)
        response = self.client.post(page, self.communication_data(item, status="publie"))
        self.assertIn("en pause", response.context["form"].errors["status"][0])
        response = self.client.post(page, self.communication_data(item, status="publie", type="rectificatif"))
        self.assertEqual(response.status_code, 302)

    def test_other_events_are_not_affected(self):
        self.pause()
        data = self.publication_data(event=self.other_event.pk)
        self.assertEqual(self.client.post(url("publication_create"), data).status_code, 302)

    def test_scheduled_publication_is_shown_as_held_and_stays_editable(self):
        post = self.publication("Bientôt")
        self.pause()
        self.assertContains(self.client.get(post.get_absolute_url()), "retenue par la pause")
        self.assertContains(self.client.get(url("publication_list")), "En pause")
        when = timezone.localtime(post.publication_date).strftime("%Y-%m-%dT%H:%M")
        data = self.publication_data(platform="facebook", content="Très bientôt", publication_date=when)
        self.assertEqual(self.client.post(url("publication_update", post.pk), data).status_code, 302)

    def test_resume_sends_late_publications_back_to_draft(self):
        late, future = self.publication("A", days=-1), self.publication("B", days=4)
        self.pause()
        response = self.client.post(url("event_resume", self.event.pk), follow=True)
        self.assertContains(response, "1 publication dont la date est passée")
        late.refresh_from_db()
        future.refresh_from_db()
        self.assertEqual((late.status, future.status), ("brouillon", "programmee"))
        self.assertContains(self.client.post(url("event_resume", self.event.pk), follow=True), "n’est pas en pause")

    def test_cancelling_the_event_pauses_it_until_it_is_restored(self):
        self.change(status="cancelled")
        self.assertTrue(EventPause.objects.get().automatic)
        response = self.client.post(url("event_resume", self.event.pk), follow=True)
        self.assertContains(response, "la communication reste en pause")
        self.change(status="published")
        self.assertTrue(EventPause.objects.exists())
        self.client.post(url("event_resume", self.event.pk))
        self.assertFalse(EventPause.objects.exists())


class ConferenceTests(WatchTestCase):
    def hold(self, item):
        return self.client.post(url("conference_hold", item.pk), follow=True)

    def test_missing_facts_become_critical_questions_with_a_hint(self):
        item = self.communication("Venez nombreux.")
        response = self.hold(item)
        self.assertContains(response, "sans IA")
        self.assertContains(response, "Fiche de l’événement : 10 juillet 2027 à 20:00")
        self.assertEqual(item.questions.count(), 5)
        self.assertEqual(item.questions.filter(is_critical=True).count(), 4)

    def test_complete_text_still_gets_one_critical_question(self):
        item = self.communication("Le 10 juillet à l’Acropolium, 20 DT. Contact : presse@fannflow.tn")
        self.hold(item)
        self.assertIn("remboursés", item.questions.get(is_critical=True).question)

    def test_validation_is_refused_until_critical_questions_are_answered(self):
        item = self.communication("Le 10 juillet à l’Acropolium, 20 DT.")
        self.hold(item)
        page, data = url("communication_update", item.pk), self.communication_data(item, status="valide")
        self.assertIn("1 question critique sans réponse", self.client.post(page, data).context["form"].errors["status"][0])
        answer = url("question_answer", item.open_critical_questions().get().pk)
        self.assertContains(self.client.post(answer, {"answer": "Oui"}, follow=True), "Réponse trop courte")
        self.client.post(answer, {"answer": "Oui, sous quatorze jours."})
        self.assertEqual(self.client.post(page, data).status_code, 302)

    def test_restart_keeps_answers(self):
        item = self.communication("Venez.")
        self.hold(item)
        question = item.questions.first()
        self.client.post(url("question_answer", question.pk), {"answer": "Le dix juillet au soir."})
        self.hold(item)
        self.assertEqual(item.questions.count(), 5)
        self.assertTrue(item.questions.filter(pk=question.pk).exists())

    def test_published_communication_is_refused(self):
        item = self.communication(status="publie")
        self.assertContains(self.hold(item), "déjà diffusée")
        self.assertFalse(item.questions.exists())

    def test_ai_questions_are_used_and_a_bad_answer_falls_back(self):
        item = self.communication("Venez.")
        good = {"questions": [
            {"journaliste": "Radio", "question": f"Question difficile numéro {n} ?", "critique": False} for n in range(4)
        ]}
        with mock.patch("communication_media.ai.ask_json", return_value=good):
            self.assertContains(self.hold(item), "journalistes de l’IA")
        self.assertEqual(item.questions.filter(from_ai=True).count(), 4)
        self.assertEqual(item.open_critical_questions().count(), 1)
        for bad in ({"questions": "non"}, {"questions": [1, {"question": "?"}]}, {}):
            with mock.patch("communication_media.ai.ask_json", return_value=bad):
                self.assertContains(self.hold(item), "sans IA")

    def test_press_kit_waits_for_answers_then_shows_them(self):
        item = self.communication("Le 10 juillet à l’Acropolium, 20 DT.", status="valide")
        self.hold(item)
        data = {"event": self.event.pk, "title": "Dossier", "description": "Texte", "communications": [item.pk]}
        response = self.client.post(url("press_kit_create"), data)
        self.assertIn("conférence blanche", response.context["form"].errors["communications"][0])
        question = item.open_critical_questions().get()
        self.client.post(url("question_answer", question.pk), {"answer": "Remboursés sous 14 jours."})
        self.assertEqual(self.client.post(url("press_kit_create"), data).status_code, 302)
        self.assertContains(self.client.get(PressKit.objects.get().get_absolute_url()), "Remboursés sous 14 jours.")


class AccessTests(WatchTestCase):
    def test_actions_are_post_only_and_reserved_to_the_team(self):
        item = self.communication()
        self.move()
        alert = self.open_alerts().get()
        self.hold = self.client.post(url("conference_hold", item.pk))
        actions = [
            url("alert_apply", alert.pk), url("alert_confirm", alert.pk), url("alert_rectify", alert.pk),
            url("event_pause", self.event.pk), url("event_resume", self.event.pk), url("event_analyse", self.event.pk),
            url("conference_hold", item.pk), url("question_answer", item.questions.first().pk),
        ]
        for action in actions:
            self.assertEqual(self.client.get(action).status_code, 405, action)
        self.client.logout()
        for page in [*actions, url("follow_up"), url("event_follow_up", self.event.pk), url("conference", item.pk)]:
            self.assertIn(reverse("users_teams:login"), self.client.post(page).url)


@override_settings(
    AI_EVENT_ARCHITECT_API_URL="https://ia.test/v1/chat/completions",
    AI_EVENT_ARCHITECT_API_KEY="cle-de-test",
    AI_EVENT_ARCHITECT_MODEL="modele",
)
class AiClientTests(SimpleTestCase):
    def ask(self, **behaviour):
        with mock.patch("urllib.request.urlopen", **behaviour) as call:
            return ai.ask_json("Consigne", {"texte": "é"}), call

    def reply(self, content):
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode())

    def test_valid_answer_is_decoded(self):
        result, call = self.ask(return_value=self.reply('{"ok": true}'))
        self.assertEqual(result, {"ok": True})
        request = call.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer cle-de-test")
        self.assertEqual(json.loads(request.data)["model"], "modele")

    def test_every_failure_returns_none(self):
        failures = [
            {"side_effect": urllib.error.URLError("coupure")}, {"side_effect": TimeoutError()},
            {"return_value": self.reply("pas du JSON")}, {"return_value": self.reply("[1]")},
            {"return_value": io.BytesIO(b"{}")},
        ]
        for failure in failures:
            with self.subTest(failure=failure), self.assertLogs("communication_media.ai", "WARNING") if (
                failure is not failures[3]
            ) else mock.MagicMock():
                self.assertIsNone(self.ask(**failure)[0])

    @override_settings(AI_EVENT_ARCHITECT_API_KEY="")
    def test_nothing_is_sent_without_a_key(self):
        with mock.patch.dict("os.environ", {"FANNFLOW_AI_EVENT_ARCHITECT_API_KEY": ""}):
            result, call = self.ask()
        self.assertIsNone(result)
        call.assert_not_called()
