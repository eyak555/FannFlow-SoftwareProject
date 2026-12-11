from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from events_program.models import Event
from .models import User

PASSWORD = "Str0ng-Pass!2026"
NEW_PASSWORD = "An0ther-Pass!2026"


def make_user(email, role=User.Role.PARTICIPANT, **extra):
    extra.setdefault("first_name", "Test")
    extra.setdefault("last_name", "User")
    return User.objects.create_user(email=email, password=PASSWORD, role=role, **extra)


def user_payload(**overrides):
    data = {
        "first_name": "Nour",
        "last_name": "Ben Salah",
        "email": "nour@example.tn",
        "phone": "+216 20 123 456",
        "birth_date": "1998-04-12",
        "role": User.Role.PARTICIPANT,
        "business_role": User.BusinessRole.ORGANIZER,
        "status": User.Status.ACTIVE,
        "password1": PASSWORD,
        "password2": PASSWORD,
    }
    data.update(overrides)
    return data


class UserCrudTests(TestCase):
    def setUp(self):
        self.admin = make_user("admin@test.tn", role=User.Role.ADMIN, first_name="Ada", last_name="Min")
        self.client.force_login(self.admin)

    def test_list_displays_users(self):
        make_user("zied@test.tn", first_name="Zied", last_name="Trabelsi")
        response = self.client.get(reverse("users_teams:user_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "zied@test.tn")

    def test_list_search_sort_and_pagination(self):
        for index in range(12):
            make_user(f"user{index:02d}@test.tn", last_name=f"Nom{index:02d}")
        make_user("cible@test.tn", first_name="Cible", last_name="Unique")

        response = self.client.get(reverse("users_teams:user_list"), {"q": "unique"})
        self.assertEqual(list(response.context["users"]), [User.objects.get(email="cible@test.tn")])

        response = self.client.get(reverse("users_teams:user_list"), {"role": User.Role.ADMIN})
        self.assertEqual(list(response.context["users"]), [self.admin])

        response = self.client.get(reverse("users_teams:user_list"), {"sort": "-last_name"})
        self.assertEqual(response.context["users"][0].last_name, "Unique")

        response = self.client.get(reverse("users_teams:user_list"), {"page": 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["users"]), 4)  # 14 comptes, 10 par page

    def test_create_valid_user_hashes_password(self):
        response = self.client.post(reverse("users_teams:user_create"), user_payload())
        user = User.objects.get(email="nour@example.tn")
        self.assertRedirects(response, reverse("users_teams:user_detail", args=[user.pk]))
        self.assertNotEqual(user.password, PASSWORD)
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual(user.business_role, User.BusinessRole.ORGANIZER)
        self.assertIsNotNone(user.created_at)
        self.assertIsNone(user.last_login)

    def test_create_requires_password_confirmation(self):
        response = self.client.post(
            reverse("users_teams:user_create"), user_payload(password1="", password2="")
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors["password1"])
        self.assertFalse(User.objects.filter(email="nour@example.tn").exists())

    def test_create_rejects_password_mismatch(self):
        response = self.client.post(
            reverse("users_teams:user_create"), user_payload(password2="Different-123!")
        )
        self.assertIn("password2", response.context["form"].errors)

    def test_create_rejects_duplicate_email_case_insensitive(self):
        make_user("nour@example.tn")
        response = self.client.post(
            reverse("users_teams:user_create"), user_payload(email="NOUR@Example.tn")
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("email", response.context["form"].errors)
        self.assertEqual(User.objects.filter(email__iexact="nour@example.tn").count(), 1)

    def test_create_rejects_invalid_role_and_missing_names(self):
        response = self.client.post(
            reverse("users_teams:user_create"),
            user_payload(role="superadmin", first_name="", last_name=""),
        )
        errors = response.context["form"].errors
        self.assertIn("role", errors)
        self.assertIn("first_name", errors)
        self.assertIn("last_name", errors)

    @override_settings(MEDIA_ROOT="media_test")
    def test_create_rejects_non_image_profile_picture(self):
        payload = user_payload(profile_picture=SimpleUploadedFile("script.exe", b"MZ"))
        response = self.client.post(reverse("users_teams:user_create"), payload)
        self.assertIn("profile_picture", response.context["form"].errors)

    def test_detail_never_shows_password_hash(self):
        user = make_user("voir@test.tn")
        response = self.client.get(reverse("users_teams:user_detail", args=[user.pk]))
        self.assertContains(response, "voir@test.tn")
        self.assertNotContains(response, user.password)
        self.assertNotContains(response, "pbkdf2")

    def test_update_with_empty_password_keeps_it(self):
        user = make_user("edit@test.tn")
        old_hash = user.password
        response = self.client.post(
            reverse("users_teams:user_update", args=[user.pk]),
            user_payload(email="edit@test.tn", first_name="Modifié", password1="", password2=""),
        )
        self.assertRedirects(response, reverse("users_teams:user_detail", args=[user.pk]))
        user.refresh_from_db()
        self.assertEqual(user.first_name, "Modifié")
        self.assertEqual(user.password, old_hash)

    def test_update_with_new_password_rehashes_it(self):
        user = make_user("edit@test.tn")
        self.client.post(
            reverse("users_teams:user_update", args=[user.pk]),
            user_payload(email="edit@test.tn", password1=NEW_PASSWORD, password2=NEW_PASSWORD),
        )
        user.refresh_from_db()
        self.assertTrue(user.check_password(NEW_PASSWORD))
        self.assertNotEqual(user.password, NEW_PASSWORD)

    def test_update_rejects_email_of_another_user(self):
        make_user("pris@test.tn")
        user = make_user("edit@test.tn")
        response = self.client.post(
            reverse("users_teams:user_update", args=[user.pk]),
            user_payload(email="pris@test.tn", password1="", password2=""),
        )
        self.assertIn("email", response.context["form"].errors)

    def test_admin_cannot_demote_himself(self):
        response = self.client.post(
            reverse("users_teams:user_update", args=[self.admin.pk]),
            user_payload(email=self.admin.email, role=User.Role.PARTICIPANT, password1="", password2=""),
        )
        self.assertEqual(response.status_code, 200)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, User.Role.ADMIN)

    def test_delete_requires_confirmation_then_deletes(self):
        user = make_user("delete@test.tn")
        url = reverse("users_teams:user_delete", args=[user.pk])
        response = self.client.get(url)
        self.assertContains(response, "Confirmer la suppression")
        self.assertTrue(User.objects.filter(pk=user.pk).exists())

        response = self.client.post(url)
        self.assertRedirects(response, reverse("users_teams:user_list"))
        self.assertFalse(User.objects.filter(pk=user.pk).exists())

    def test_admin_cannot_delete_himself(self):
        self.client.post(reverse("users_teams:user_delete", args=[self.admin.pk]))
        self.assertTrue(User.objects.filter(pk=self.admin.pk).exists())


class AccessControlTests(TestCase):
    def setUp(self):
        self.target = make_user("cible@test.tn")
        self.crud_urls = [
            reverse("users_teams:user_list"),
            reverse("users_teams:user_create"),
            reverse("users_teams:user_detail", args=[self.target.pk]),
            reverse("users_teams:user_update", args=[self.target.pk]),
            reverse("users_teams:user_delete", args=[self.target.pk]),
        ]

    def test_visitor_is_redirected_to_login(self):
        for url in self.crud_urls + [reverse("users_teams:home")]:
            response = self.client.get(url)
            self.assertRedirects(response, f"{reverse('users_teams:login')}?next={url}")

    def test_participant_is_forbidden(self):
        self.client.force_login(make_user("participant@test.tn"))
        for url in self.crud_urls + [reverse("users_teams:home")]:
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_organizer_reaches_dashboard_but_not_user_crud(self):
        organizer = make_user("orga@test.tn", business_role=User.BusinessRole.ORGANIZER)
        self.client.force_login(organizer)
        self.assertEqual(self.client.get(reverse("users_teams:home")).status_code, 200)
        for url in self.crud_urls:
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_participant_cannot_delete_via_post(self):
        self.client.force_login(make_user("participant@test.tn"))
        self.client.post(reverse("users_teams:user_delete", args=[self.target.pk]))
        self.assertTrue(User.objects.filter(pk=self.target.pk).exists())


class AuthenticationTests(TestCase):
    def login(self, email, password=PASSWORD):
        return self.client.post(reverse("users_teams:login"), {"username": email, "password": password})

    def test_login_page_renders_mockup(self):
        response = self.client.get(reverse("users_teams:login"))
        self.assertContains(response, "Se connecter")
        self.assertContains(response, "Continuer avec Google")
        self.assertContains(response, reverse("users_teams:register"))
        self.assertContains(response, reverse("users_teams:password_forgotten"))
        self.assertNotContains(response, "placeholder-note")

    def test_admin_is_redirected_to_dashboard(self):
        make_user("admin@test.tn", role=User.Role.ADMIN)
        self.assertRedirects(self.login("admin@test.tn"), reverse("users_teams:home"))

    def test_organizer_is_redirected_to_dashboard(self):
        make_user("orga@test.tn", business_role=User.BusinessRole.ORGANIZER)
        self.assertRedirects(self.login("orga@test.tn"), reverse("users_teams:home"))

    def test_participant_is_redirected_to_home(self):
        make_user("participant@test.tn")
        self.assertRedirects(self.login("participant@test.tn"), reverse("core:home"))

    def test_login_is_case_insensitive_and_updates_last_login(self):
        user = make_user("casse@test.tn")
        self.login("CASSE@Test.tn")
        user.refresh_from_db()
        self.assertIsNotNone(user.last_login)

    def test_wrong_password_is_rejected(self):
        make_user("participant@test.tn")
        response = self.login("participant@test.tn", "wrong-password")
        self.assertContains(response, "Email ou mot de passe incorrect.")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_inactive_account_is_rejected(self):
        make_user("inactif@test.tn", status=User.Status.INACTIVE)
        response = self.login("inactif@test.tn")
        self.assertContains(response, "Ce compte est inactif")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_requires_post(self):
        self.client.force_login(make_user("participant@test.tn"))
        self.assertEqual(self.client.get(reverse("users_teams:logout")).status_code, 405)
        response = self.client.post(reverse("users_teams:logout"))
        self.assertRedirects(response, reverse("core:home"))
        self.assertNotIn("_auth_user_id", self.client.session)


class RegistrationTests(TestCase):
    def payload(self, **overrides):
        data = user_payload(email="inscrit@test.tn")
        for field in ("role", "business_role", "status"):
            data.pop(field)
        data.update(overrides)
        return data

    def test_register_forces_participant_role(self):
        response = self.client.post(
            reverse("users_teams:register"),
            self.payload(role=User.Role.ADMIN, business_role=User.BusinessRole.DIRECTOR),
        )
        self.assertRedirects(response, reverse("core:home"))
        user = User.objects.get(email="inscrit@test.tn")
        self.assertEqual(user.role, User.Role.PARTICIPANT)
        self.assertEqual(user.business_role, "")
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_register_rejects_duplicate_email(self):
        make_user("inscrit@test.tn")
        response = self.client.post(reverse("users_teams:register"), self.payload())
        self.assertIn("email", response.context["form"].errors)

    def test_register_rejects_weak_password(self):
        response = self.client.post(
            reverse("users_teams:register"), self.payload(password1="123", password2="123")
        )
        self.assertIn("password1", response.context["form"].errors)
        self.assertFalse(User.objects.filter(email="inscrit@test.tn").exists())

    def test_register_form_has_no_role_fields(self):
        response = self.client.get(reverse("users_teams:register"))
        self.assertNotContains(response, 'name="role"')
        self.assertNotContains(response, 'name="business_role"')


# --- Tableau de bord d'administration, journal, préférences -----------------

from .models import AccountActivity, EventOrganizer  # noqa: E402


class AdminDashboardTests(TestCase):
    def setUp(self):
        self.admin = make_user("admin@test.tn", role=User.Role.ADMIN, first_name="Ada", last_name="Min")
        self.client.force_login(self.admin)

    def test_kpis_come_from_database(self):
        make_user("dir@test.tn", business_role=User.BusinessRole.DIRECTOR)
        make_user("orga@test.tn", business_role=User.BusinessRole.ORGANIZER)
        make_user("sponsor-manager@test.tn", business_role=User.BusinessRole.SPONSOR_MANAGER)
        make_user("off@test.tn", status=User.Status.INACTIVE)
        response = self.client.get(reverse("users_teams:home"))
        self.assertTemplateUsed(response, "users_teams/dashboard_admin.html")
        kpis = {kpi["label"]: kpi["value"] for kpi in response.context["admin"]["kpis"]}
        self.assertEqual(kpis["Total utilisateurs"], 5)
        self.assertEqual(kpis["Administrateurs"], 1)
        self.assertEqual(kpis["Équipe de gestion"], 3)
        self.assertEqual(kpis["Comptes actifs"], 4)
        self.assertContains(response, "Bonjour, Ada")

    def test_charts_match_counts(self):
        make_user("p@test.tn")
        make_user("off@test.tn", status=User.Status.INACTIVE)
        charts = self.client.get(reverse("users_teams:home")).context["admin"]["charts"]
        roles = {row["label"]: row["value"] for row in charts["roles"]}
        self.assertEqual(
            roles,
            {
                "Administrateurs": 1,
                "Directeurs": 0,
                "Organisateurs": 0,
                "Responsables Sponsors": 0,
                "Participants": 2,
            },
        )
        status = {row["label"]: row["value"] for row in charts["status"]}
        self.assertEqual(status, {"Actifs": 2, "Inactifs": 1})
        self.assertEqual(sum(row["value"] for row in charts["evolution"]), 3)

    def test_inactive_accounts_raise_notification(self):
        make_user("off@test.tn", status=User.Status.INACTIVE)
        response = self.client.get(reverse("users_teams:home"))
        titles = [n["title"] for n in response.context["topbar_notifications"]]
        self.assertIn("1 compte(s) inactif(s)", titles)

    def test_management_cards_link_to_working_pages(self):
        response = self.client.get(reverse("users_teams:home"))
        for url in (
            reverse("users_teams:user_list"),
            f"{reverse('users_teams:user_create')}?role=participant",
            f"{reverse('users_teams:user_create')}?role=administrateur",
            reverse("users_teams:organizers"),
            reverse("users_teams:profile"),
            reverse("users_teams:settings"),
        ):
            with self.subTest(url=url):
                self.assertContains(response, url.replace("&", "&amp;"))
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_no_duplicate_welcome_message_for_team(self):
        self.client.logout()
        response = self.client.post(
            reverse("users_teams:login"), {"username": "admin@test.tn", "password": PASSWORD}, follow=True
        )
        self.assertNotContains(response, "Bienvenue, Ada")


class ActivityLogTests(TestCase):
    def setUp(self):
        self.admin = make_user("admin@test.tn", role=User.Role.ADMIN)
        self.client.force_login(self.admin)
        self.target = make_user("cible@test.tn", first_name="Cible", last_name="Compte")

    def update(self, **overrides):
        data = user_payload(
            first_name="Cible", last_name="Compte", email="cible@test.tn",
            business_role="", password1="", password2="",
        )
        data.update(overrides)
        return self.client.post(reverse("users_teams:user_update", args=[self.target.pk]), data)

    def test_role_change_is_logged(self):
        self.update(business_role=User.BusinessRole.ORGANIZER)
        entry = AccountActivity.objects.get()
        self.assertEqual(entry.action, AccountActivity.Action.ROLE_CHANGED)
        self.assertEqual(entry.actor, self.admin)
        self.assertIn("Organisateur", entry.details)

    def test_deactivation_is_logged(self):
        self.update(status=User.Status.INACTIVE)
        self.assertEqual(AccountActivity.objects.get().action, AccountActivity.Action.DEACTIVATED)

    def test_plain_edit_is_logged(self):
        self.update(phone="+216 22 333 444")
        self.assertEqual(AccountActivity.objects.get().action, AccountActivity.Action.UPDATED)

    def test_delete_keeps_label(self):
        self.client.post(reverse("users_teams:user_delete", args=[self.target.pk]))
        entry = AccountActivity.objects.get()
        self.assertEqual(entry.action, AccountActivity.Action.DELETED)
        self.assertIsNone(entry.target)
        self.assertEqual(entry.target_label, "Cible Compte")

    def test_dashboard_lists_activity_and_creations(self):
        self.update(status=User.Status.INACTIVE)
        labels = [item["label"] for item in self.client.get(reverse("users_teams:home")).context["admin"]["activities"]]
        self.assertIn("Compte désactivé", labels)
        self.assertIn("Nouveau compte", labels)


class AdvancedSearchTests(TestCase):
    def setUp(self):
        self.admin = make_user("admin@test.tn", role=User.Role.ADMIN)
        self.client.force_login(self.admin)
        self.organizer = make_user("orga@test.tn", business_role=User.BusinessRole.ORGANIZER, phone="+216 20 000 000")
        self.participant = make_user("p@test.tn")

    def emails(self, **params):
        response = self.client.get(reverse("users_teams:user_list"), params)
        return {u.email for u in response.context["users"]}

    def test_business_role_filter(self):
        self.assertEqual(self.emails(business_role="organisateur"), {"orga@test.tn"})
        self.assertEqual(self.emails(business_role="none"), {"admin@test.tn", "p@test.tn"})

    def test_phone_and_connexion_filters(self):
        self.assertEqual(self.emails(phone="1"), {"orga@test.tn"})
        # force_login met à jour last_login de l'administrateur.
        self.assertNotIn("admin@test.tn", self.emails(connexion="never"))
        self.assertIn("admin@test.tn", self.emails(connexion="recent"))

    def test_creation_date_range(self):
        from datetime import timedelta
        from django.utils import timezone

        User.objects.filter(pk=self.participant.pk).update(created_at=timezone.now() - timedelta(days=400))
        old = (timezone.localdate() - timedelta(days=300)).isoformat()
        self.assertEqual(self.emails(created_to=old), {"p@test.tn"})
        self.assertNotIn("p@test.tn", self.emails(created_from=old))

    def test_invalid_values_are_ignored(self):
        self.assertEqual(len(self.emails(business_role="hack", created_from="pas-une-date")), 3)


class CreatePresetTests(TestCase):
    def test_role_preset(self):
        self.client.force_login(make_user("admin@test.tn", role=User.Role.ADMIN))
        response = self.client.get(reverse("users_teams:user_create"), {"role": "administrateur"})
        self.assertEqual(response.context["form"].initial["role"], User.Role.ADMIN)
        self.assertContains(response, "Nouveau compte administrateur")


class PreferencesTests(TestCase):
    def setUp(self):
        self.organizer = make_user("orga@test.tn", business_role=User.BusinessRole.ORGANIZER, first_name="Sana")
        self.client.force_login(self.organizer)

    def test_profile_update_cannot_change_role(self):
        response = self.client.post(reverse("users_teams:profile"), {
            "first_name": "Sana", "last_name": "Nouveau", "phone": "", "birth_date": "",
            "role": User.Role.ADMIN, "business_role": "", "status": User.Status.INACTIVE,
        })
        self.assertRedirects(response, reverse("users_teams:profile"))
        self.organizer.refresh_from_db()
        self.assertEqual(self.organizer.last_name, "Nouveau")
        self.assertEqual(self.organizer.role, User.Role.PARTICIPANT)
        self.assertEqual(self.organizer.business_role, User.BusinessRole.ORGANIZER)
        self.assertEqual(self.organizer.status, User.Status.ACTIVE)

    def test_password_change_keeps_session(self):
        response = self.client.post(reverse("users_teams:settings"), {
            "old_password": PASSWORD, "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD,
        })
        self.assertRedirects(response, reverse("users_teams:settings"))
        self.organizer.refresh_from_db()
        self.assertTrue(self.organizer.check_password(NEW_PASSWORD))
        self.assertEqual(self.client.get(reverse("users_teams:home")).status_code, 200)

    def test_organizer_sees_team_page_without_admin_actions(self):
        start = timezone.now() + timedelta(days=2)
        event = Event.objects.create(
            title="Événement de Sana",
            description="Programme de test.",
            event_type=Event.EventType.CONCERT,
            start_date=start,
            end_date=start + timedelta(hours=4),
            registration_deadline=start - timedelta(days=1),
            capacity=100,
            location="Tunis",
            director=self.organizer,
        )
        response = self.client.get(reverse("users_teams:organizers"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sana")
        self.assertNotContains(response, "Modifier le rôle")
        self.assertContains(response, event.title)

    def test_participant_cannot_reach_preferences(self):
        self.client.force_login(make_user("p@test.tn"))
        for name in ("users_teams:profile", "users_teams:settings", "users_teams:organizers"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 403)


class InputControlTests(TestCase):
    """Contrôles de saisie : nom/prénom (3 caractères min., lettres) et email avec « @ »."""

    def register(self, **overrides):
        data = user_payload(**overrides)
        return self.client.post(reverse("users_teams:register"), data)

    def test_short_names_are_refused(self):
        response = self.register(first_name="Al", last_name="B")
        self.assertContains(response, "Le prénom doit contenir au moins 3 caractères.")
        self.assertContains(response, "Le nom doit contenir au moins 3 caractères.")
        self.assertFalse(User.objects.filter(email="nour@example.tn").exists())

    def test_spaces_do_not_count(self):
        response = self.register(first_name="  A  ")
        self.assertContains(response, "Le prénom doit contenir au moins 3 caractères.")

    def test_digits_and_symbols_are_refused(self):
        response = self.register(first_name="Nour123", last_name="B@d")
        self.assertContains(response, "Le prénom ne peut contenir que des lettres")
        self.assertContains(response, "Le nom ne peut contenir que des lettres")

    def test_valid_compound_names_are_accepted_and_cleaned(self):
        self.register(first_name="  Aïcha   ", last_name="Ben  Salah-O’Neil")
        user = User.objects.get(email="nour@example.tn")
        self.assertEqual((user.first_name, user.last_name), ("Aïcha", "Ben Salah-O’Neil"))

    def test_email_without_at_is_refused(self):
        response = self.register(email="nour.example.tn")
        self.assertContains(response, "elle doit contenir « @ »")
        self.assertEqual(User.objects.count(), 0)

    def test_login_email_without_at_shows_clear_message(self):
        response = self.client.post(reverse("users_teams:login"), {"username": "nouremail", "password": "x"})
        self.assertContains(response, "elle doit contenir « @ »")

    def test_admin_create_and_profile_use_same_checks(self):
        admin = make_user("admin@test.tn", role=User.Role.ADMIN, first_name="Ada", last_name="Min")
        self.client.force_login(admin)
        response = self.client.post(reverse("users_teams:user_create"), user_payload(first_name="Jo"))
        self.assertContains(response, "Le prénom doit contenir au moins 3 caractères.")
        response = self.client.post(reverse("users_teams:profile"), {"first_name": "Ada", "last_name": "X"})
        self.assertContains(response, "Le nom doit contenir au moins 3 caractères.")

    def test_name_fields_have_minlength_attribute(self):
        response = self.client.get(reverse("users_teams:register"))
        self.assertContains(response, 'minlength="3"')


class EventOrganizerAssignmentTests(TestCase):
    """Affectation d'un ou plusieurs organisateurs à un événement (CRUD + filtres)."""

    def setUp(self):
        from datetime import timedelta
        from decimal import Decimal

        from django.utils import timezone
        from events_program.models import Event

        now = timezone.now()
        self.admin = make_user("admin@test.tn", role=User.Role.ADMIN, first_name="Ada", last_name="Min")
        self.director = make_user("dir@test.tn", business_role=User.BusinessRole.DIRECTOR, first_name="Karim", last_name="Directeur")
        self.orga1 = make_user("o1@test.tn", business_role=User.BusinessRole.ORGANIZER, first_name="Sana", last_name="Alpha")
        self.orga2 = make_user("o2@test.tn", business_role=User.BusinessRole.ORGANIZER, first_name="Omar", last_name="Beta")

        def event(title):
            return Event.objects.create(
                title=title, description="Desc", event_type=Event.EventType.FESTIVAL,
                category=Event.Category.MUSIC, start_date=now + timedelta(days=5),
                end_date=now + timedelta(days=6), registration_deadline=now + timedelta(days=4),
                capacity=100, ticket_price=Decimal("10.00"), location="Tunis",
                status=Event.Status.PUBLISHED,
            )

        self.event = event("Festival Jazz")
        self.other_event = event("Expo Photo")

    def assign(self, organizers, event=None, **extra):
        data = {"event": (event or self.event).pk, "organizers": [o.pk for o in organizers],
                "permissions": EventOrganizer.Permission.REGISTRATIONS, "task": "Accueil"}
        data.update(extra)
        return self.client.post(reverse("users_teams:assignment_create"), data)

    def test_admin_assigns_several_organizers_at_once(self):
        self.client.force_login(self.admin)
        response = self.assign([self.orga1, self.orga2])
        self.assertRedirects(response, f"{reverse('users_teams:assignment_list')}?event={self.event.pk}")
        rows = EventOrganizer.objects.filter(event=self.event)
        self.assertEqual(rows.count(), 2)
        self.assertTrue(all(r.assigned_by == self.admin and r.task == "Accueil" for r in rows))

    def test_duplicates_are_skipped_or_refused(self):
        self.client.force_login(self.director)
        self.assign([self.orga1])
        self.assign([self.orga1, self.orga2])
        self.assertEqual(EventOrganizer.objects.filter(event=self.event).count(), 2)
        response = self.assign([self.orga1])
        self.assertContains(response, "déjà affectés")

    def test_only_active_organizers_can_be_selected(self):
        self.client.force_login(self.admin)
        response = self.assign([self.director])
        self.assertEqual(response.status_code, 200)
        self.assertFalse(EventOrganizer.objects.exists())

    def test_list_filter_by_event_search_and_pagination(self):
        self.client.force_login(self.admin)
        self.assign([self.orga1])
        self.assign([self.orga2], event=self.other_event)
        url = reverse("users_teams:assignment_list")
        response = self.client.get(url, {"event": self.event.pk})
        self.assertEqual([a.user for a in response.context["assignments"]], [self.orga1])
        self.assertContains(response, "Organisateurs de « Festival Jazz »")
        response = self.client.get(url, {"q": "omar"})
        self.assertEqual([a.user for a in response.context["assignments"]], [self.orga2])
        self.assertEqual(self.client.get(url, {"sort": "user__last_name", "page": 1}).status_code, 200)

    def test_update_permissions_and_remove(self):
        self.client.force_login(self.admin)
        self.assign([self.orga1])
        assignment = EventOrganizer.objects.get()
        response = self.client.post(reverse("users_teams:assignment_update", args=[assignment.pk]), {
            "permissions": EventOrganizer.Permission.FULL, "status": EventOrganizer.Status.SUSPENDED,
            "task": "Billetterie", "task_status": EventOrganizer.TaskStatus.IN_PROGRESS,
        })
        self.assertEqual(response.status_code, 302)
        assignment.refresh_from_db()
        self.assertEqual((assignment.permissions, assignment.status), ("complet", "suspendu"))
        self.client.post(reverse("users_teams:assignment_delete", args=[assignment.pk]))
        self.assertFalse(EventOrganizer.objects.exists())
        self.assertTrue(User.objects.filter(pk=self.orga1.pk).exists())  # le compte reste

    def test_organizer_sees_only_own_assignments_and_cannot_manage(self):
        self.client.force_login(self.admin)
        self.assign([self.orga1, self.orga2])
        self.client.force_login(self.orga1)
        response = self.client.get(reverse("users_teams:assignment_list"))
        self.assertEqual([a.user for a in response.context["assignments"]], [self.orga1])
        self.assertNotContains(response, "Retirer")
        pk = EventOrganizer.objects.first().pk
        for url in (reverse("users_teams:assignment_create"),
                    reverse("users_teams:assignment_update", args=[pk]),
                    reverse("users_teams:assignment_delete", args=[pk])):
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_participant_and_visitor_are_blocked(self):
        url = reverse("users_teams:assignment_list")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(make_user("p@test.tn"))
        self.assertEqual(self.client.get(url).status_code, 403)


class Sprint2ExportTests(TestCase):
    """Sprint 2 : filtrage avancé, pagination réglable, exports CSV / Excel / PDF."""

    def setUp(self):
        from decimal import Decimal

        now = timezone.now()
        self.admin = make_user("admin@test.tn", role=User.Role.ADMIN, first_name="Ada", last_name="Admin")
        self.director = make_user("dir@test.tn", business_role=User.BusinessRole.DIRECTOR, first_name="Karim", last_name="Directeur")
        self.orga1 = make_user("o1@test.tn", business_role=User.BusinessRole.ORGANIZER, first_name="Sana", last_name="Alpha", phone="+216 20 111 222")
        self.orga2 = make_user("o2@test.tn", business_role=User.BusinessRole.ORGANIZER, first_name="Omar", last_name="Beta")
        self.evil = make_user("evil@test.tn", first_name="=HYPERLINK", last_name="Injection")
        self.event = Event.objects.create(
            title="Festival Jazz", description="Desc", event_type=Event.EventType.FESTIVAL,
            category=Event.Category.MUSIC, start_date=now + timedelta(days=5), end_date=now + timedelta(days=6),
            registration_deadline=now + timedelta(days=4), capacity=100, ticket_price=Decimal("10.00"),
            location="Tunis", status=Event.Status.PUBLISHED,
        )
        EventOrganizer.objects.create(user=self.orga1, event=self.event, assigned_by=self.admin,
                                      task="Accueil", task_status=EventOrganizer.TaskStatus.DONE)

    def export(self, name, fmt, **params):
        return self.client.get(reverse(f"users_teams:{name}", args=[fmt]), params)

    # --- Accès ---
    def test_user_exports_are_admin_only(self):
        self.assertEqual(self.export("user_export", "csv").status_code, 302)
        self.client.force_login(self.director)
        self.assertEqual(self.export("user_export", "csv").status_code, 403)
        self.assertEqual(self.client.get(reverse("users_teams:user_report", args=[self.orga1.pk])).status_code, 403)

    def test_unknown_format_is_404(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.export("user_export", "docx").status_code, 404)
        self.assertEqual(self.export("assignment_export", "docx").status_code, 404)

    # --- Utilisateurs ---
    def test_csv_export_honours_filters_and_neutralises_formulas(self):
        self.client.force_login(self.admin)
        response = self.export("user_export", "csv", business_role=User.BusinessRole.ORGANIZER)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn('attachment; filename="utilisateurs-', response["Content-Disposition"])
        text = response.content.decode("utf-8-sig")
        self.assertIn("Alpha;Sana;o1@test.tn", text)
        self.assertIn("Beta", text)
        self.assertNotIn("Directeur", text)
        self.assertEqual(len(text.strip().splitlines()), 3)  # en-tête + 2 organisateurs
        all_rows = self.export("user_export", "csv", q="Injection").content.decode("utf-8-sig")
        self.assertIn("'=HYPERLINK", all_rows)

    def test_excel_export(self):
        from io import BytesIO

        from openpyxl import load_workbook

        self.client.force_login(self.admin)
        response = self.export("user_export", "xlsx", q="Alpha")
        sheet = load_workbook(BytesIO(response.content)).active
        self.assertEqual(sheet["A4"].value, "Nom")
        self.assertEqual(sheet["A5"].value, "Alpha")
        self.assertEqual(sheet["D5"].value, "+216 20 111 222")
        self.assertEqual(sheet["J5"].value, 1)  # une affectation
        self.assertIsNone(sheet["A6"].value)

    def test_pdf_report_and_user_sheet(self):
        self.client.force_login(self.admin)
        response = self.export("user_export", "pdf", status=User.Status.ACTIVE)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))
        sheet = self.client.get(reverse("users_teams:user_report", args=[self.orga1.pk]))
        self.assertTrue(sheet.content.startswith(b"%PDF"))
        self.assertIn(f"fiche-utilisateur-{self.orga1.pk}", sheet["Content-Disposition"])

    def test_search_on_phone_and_several_words(self):
        self.client.force_login(self.admin)
        url = reverse("users_teams:user_list")
        self.assertEqual(list(self.client.get(url, {"q": "111 222"}).context["users"]), [self.orga1])
        self.assertEqual(list(self.client.get(url, {"q": "sana alpha"}).context["users"]), [self.orga1])

    def test_assignment_filter_on_users(self):
        self.client.force_login(self.admin)
        url = reverse("users_teams:user_list")
        self.assertEqual(list(self.client.get(url, {"affectation": "with"}).context["users"]), [self.orga1])
        self.assertEqual(list(self.client.get(url, {"affectation": "without"}).context["users"]), [self.orga2])

    def test_page_size_selector(self):
        self.client.force_login(self.admin)
        url = reverse("users_teams:user_list")
        for i in range(12):
            make_user(f"extra{i}@test.tn", first_name="Extra", last_name=f"Compte{i:02d}")
        self.assertEqual(len(self.client.get(url).context["users"]), 10)
        response = self.client.get(url, {"per_page": 25})
        self.assertEqual(len(response.context["users"]), 17)
        self.assertEqual(response.context["selected_page_size"], 25)
        self.assertEqual(self.client.get(url, {"per_page": 7}).context["selected_page_size"], 10)
        self.assertContains(response, 'name="per_page"')

    # --- Affectations ---
    def test_assignment_advanced_filters(self):
        self.client.force_login(self.admin)
        url = reverse("users_teams:assignment_list")
        today = timezone.localdate().isoformat()
        self.assertEqual(self.client.get(url, {"organizer": self.orga1.pk}).context["paginator"].count, 1)
        self.assertEqual(self.client.get(url, {"organizer": self.orga2.pk}).context["paginator"].count, 0)
        self.assertEqual(self.client.get(url, {"task_status": "terminee"}).context["paginator"].count, 1)
        self.assertEqual(self.client.get(url, {"task_status": "a_faire"}).context["paginator"].count, 0)
        self.assertEqual(self.client.get(url, {"assigned_from": today}).context["paginator"].count, 1)
        self.assertEqual(self.client.get(url, {"event_to": today}).context["paginator"].count, 0)

    def test_event_organizers_report(self):
        self.client.force_login(self.director)
        response = self.export("assignment_export", "pdf", event=self.event.pk)
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertIn(f"organisateurs-evenement-{self.event.pk}", response["Content-Disposition"])
        csv_text = self.export("assignment_export", "csv").content.decode("utf-8-sig")
        self.assertIn("Sana Alpha;o1@test.tn;Festival Jazz", csv_text)

    def test_organizer_exports_only_own_assignments(self):
        EventOrganizer.objects.create(user=self.orga2, event=self.event, assigned_by=self.admin)
        self.client.force_login(self.orga2)
        csv_text = self.export("assignment_export", "csv").content.decode("utf-8-sig")
        self.assertIn("o2@test.tn", csv_text)
        self.assertNotIn("o1@test.tn", csv_text)

    # --- Autocomplétion ---
    def test_suggestions_prefix_first_and_admin_only(self):
        url = reverse("users_teams:user_suggest")
        self.client.force_login(self.director)
        self.assertEqual(self.client.get(url, {"q": "a"}).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url, {"q": ""}).json(), {"results": []})
        names = [r["name"] for r in self.client.get(url, {"q": "a"}).json()["results"]]
        # Nom, prénom ou email commençant par « a » d'abord ; « Beta Omar » le contient seulement.
        self.assertEqual(names[:2], ["Admin Ada", "Alpha Sana"])
        self.assertIn("Beta Omar", names[2:])
        result = self.client.get(url, {"q": "111"}).json()["results"]
        self.assertEqual([r["email"] for r in result], ["o1@test.tn"])
        self.assertEqual(result[0]["url"], reverse("users_teams:user_detail", args=[self.orga1.pk]))
