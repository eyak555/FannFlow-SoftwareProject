"""Connexion OAuth (Google / GitHub).

Les appels réseau vers Google et GitHub sont simulés : on joue le vrai
parcours de FannFlow (bouton POST → redirection avec ``state`` → retour
sur l'adresse de callback) avec un échange de jeton et un profil factices.
"""

from unittest import mock
from urllib.parse import parse_qs, urlparse

from allauth.socialaccount.models import SocialAccount
from allauth.socialaccount.providers.github.views import GitHubOAuth2Adapter
from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter
from django.test import TestCase, override_settings
from django.urls import reverse

from .forms import PasswordSettingsForm
from .models import User

TEST_PROVIDERS = {
    "google": {
        "APPS": [{"client_id": "test-google-id", "secret": "test-google-secret", "key": ""}],
        "SCOPE": ["profile", "email"],
        "OAUTH_PKCE_ENABLED": True,
    },
    "github": {
        "APPS": [{"client_id": "test-github-id", "secret": "test-github-secret", "key": ""}],
        "SCOPE": ["read:user", "user:email"],
    },
}
NO_PROVIDERS = {"google": {"APPS": []}, "github": {"APPS": []}}
TOKEN = {"access_token": "test-access-token", "token_type": "bearer", "expires_in": 3600}


def google_profile(email="nour@gmail.com", verified=True, **extra):
    data = {"sub": "google-123", "email": email, "email_verified": verified,
            "given_name": "Nour", "family_name": "Ben Salah", "name": "Nour Ben Salah"}
    data.update(extra)
    return data


def github_profile(email="octo@example.tn", verified=True, name=None):
    return {
        "id": 4242, "login": "octocat", "name": name, "email": None,
        "emails": [{"email": email, "primary": True, "verified": verified}],
    }


class OAuthFlowMixin:
    def oauth_login(self, provider, profile, state=None):
        """Bouton → fournisseur → retour callback. Renvoie la réponse du callback."""
        start = self.client.post(reverse(f"{provider}_login"))
        self.assertEqual(start.status_code, 302)
        query = parse_qs(urlparse(start["Location"]).query)
        callback_state = state or query["state"][0]

        def fake_github_login(adapter, request, app, token, **kwargs):
            return adapter.get_provider().sociallogin_from_response(request, profile)

        with mock.patch(
            "allauth.socialaccount.providers.oauth2.client.OAuth2Client.get_access_token",
            return_value=dict(TOKEN),
        ), mock.patch.object(
            GoogleOAuth2Adapter, "_fetch_user_info", return_value=dict(profile)
        ), mock.patch.object(GitHubOAuth2Adapter, "complete_login", fake_github_login):
            return self.client.get(
                reverse(f"{provider}_callback"), {"code": "test-code", "state": callback_state}
            )

    def logged_in_user_id(self):
        user_id = self.client.session.get("_auth_user_id")
        return int(user_id) if user_id else None


@override_settings(SOCIALACCOUNT_PROVIDERS=TEST_PROVIDERS)
class OAuthButtonsTests(TestCase):
    def test_login_and_register_pages_show_enabled_provider_forms(self):
        for url in (reverse("users_teams:login"), reverse("users_teams:register")):
            response = self.client.get(url)
            self.assertContains(response, f'action="{reverse("google_login")}"')
            self.assertContains(response, f'action="{reverse("github_login")}"')
            self.assertContains(response, "avec Google")
            self.assertContains(response, "avec GitHub")

    @override_settings(SOCIALACCOUNT_PROVIDERS=NO_PROVIDERS)
    def test_unconfigured_providers_are_disabled(self):
        response = self.client.get(reverse("users_teams:login"))
        self.assertNotContains(response, reverse("google_login"))
        self.assertContains(response, "non configurée sur ce serveur")

    def test_provider_login_requires_post(self):
        """Un simple lien (GET) affiche une confirmation au lieu de partir chez le fournisseur."""
        response = self.client.get(reverse("google_login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Continuer vers Google")

    def test_button_redirects_to_provider_with_state_and_pkce(self):
        response = self.client.post(reverse("google_login"))
        location = urlparse(response["Location"])
        query = parse_qs(location.query)
        self.assertEqual(location.netloc, "accounts.google.com")
        self.assertEqual(query["client_id"], ["test-google-id"])
        self.assertIn("state", query)
        self.assertIn("code_challenge", query)
        self.assertTrue(query["redirect_uri"][0].endswith("/comptes/google/login/callback/"))


@override_settings(SOCIALACCOUNT_PROVIDERS=TEST_PROVIDERS)
class OAuthSignInTests(OAuthFlowMixin, TestCase):
    def test_google_creates_participant_account(self):
        response = self.oauth_login("google", google_profile())
        self.assertRedirects(response, reverse("core:home"), fetch_redirect_response=False)
        user = User.objects.get(email="nour@gmail.com")
        self.assertEqual(self.logged_in_user_id(), user.pk)
        self.assertEqual((user.first_name, user.last_name), ("Nour", "Ben Salah"))
        self.assertEqual(user.role, User.Role.PARTICIPANT)
        self.assertEqual(user.business_role, "")
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.has_usable_password())
        self.assertIsNotNone(user.last_login)
        self.assertTrue(SocialAccount.objects.filter(user=user, provider="google", uid="google-123").exists())

    def test_github_creates_participant_without_name(self):
        response = self.oauth_login("github", github_profile())
        self.assertRedirects(response, reverse("core:home"), fetch_redirect_response=False)
        user = User.objects.get(email="octo@example.tn")
        self.assertEqual(user.first_name, "octocat")
        self.assertEqual(user.role, User.Role.PARTICIPANT)
        self.assertTrue(SocialAccount.objects.filter(user=user, provider="github", uid="4242").exists())

    def test_provider_cannot_grant_admin_role(self):
        self.oauth_login("google", google_profile(role="administrateur", is_superuser=True))
        user = User.objects.get(email="nour@gmail.com")
        self.assertEqual(user.role, User.Role.PARTICIPANT)
        self.assertFalse(user.is_superuser)

    def test_second_login_reuses_the_same_account(self):
        self.oauth_login("google", google_profile())
        self.client.logout()
        self.oauth_login("google", google_profile())
        self.assertEqual(User.objects.filter(email="nour@gmail.com").count(), 1)
        self.assertEqual(SocialAccount.objects.count(), 1)

    def test_verified_email_logs_into_existing_account_and_keeps_its_role(self):
        admin = User.objects.create_user(
            email="amira@gmail.com", password="Str0ng-Pass!2026", role=User.Role.ADMIN,
            first_name="Amira", last_name="Admin",
        )
        response = self.oauth_login("google", google_profile(email="Amira@Gmail.com"))
        self.assertRedirects(response, reverse("users_teams:home"), fetch_redirect_response=False)
        self.assertEqual(self.logged_in_user_id(), admin.pk)
        admin.refresh_from_db()
        self.assertEqual(admin.role, User.Role.ADMIN)
        self.assertTrue(SocialAccount.objects.filter(user=admin, provider="google").exists())
        self.assertEqual(User.objects.count(), 1)
        # Email jamais vérifié par FannFlow : l'ancien mot de passe est désactivé
        # (anti-détournement) et l'utilisateur en est prévenu.
        self.assertFalse(admin.has_usable_password())
        page = self.client.get(response["Location"])
        self.assertContains(page, "votre ancien mot de passe a été désactivé")

    def test_linked_account_keeps_password_set_afterwards(self):
        """Une fois le compte lié, un nouveau mot de passe n'est plus désactivé."""
        user = User.objects.create_user(
            email="amira@gmail.com", password="Str0ng-Pass!2026", first_name="Amira", last_name="Admin",
        )
        self.oauth_login("google", google_profile(email="amira@gmail.com"))
        user.refresh_from_db()
        user.set_password("N0uveau-Pass!26")
        user.save()
        self.client.logout()
        self.oauth_login("google", google_profile(email="amira@gmail.com"))
        user.refresh_from_db()
        self.assertTrue(user.check_password("N0uveau-Pass!26"))
        self.assertTrue(self.client.login(username="amira@gmail.com", password="N0uveau-Pass!26"))

    def test_unverified_email_never_logs_into_existing_account(self):
        victim = User.objects.create_user(
            email="victim@example.tn", password="Str0ng-Pass!2026", first_name="V", last_name="Ictim",
        )
        self.oauth_login("google", google_profile(email="victim@example.tn", verified=False))
        self.assertNotEqual(self.logged_in_user_id(), victim.pk)
        self.assertFalse(SocialAccount.objects.filter(user=victim).exists())

    def test_inactive_account_is_refused(self):
        User.objects.create_user(
            email="inactif@gmail.com", password="Str0ng-Pass!2026", status=User.Status.INACTIVE,
            first_name="In", last_name="Actif",
        )
        response = self.oauth_login("google", google_profile(email="inactif@gmail.com"))
        self.assertIsNone(self.logged_in_user_id())
        if response.status_code == 302:
            response = self.client.get(response["Location"])
        self.assertContains(response, "Compte inactif")

    def test_wrong_state_is_rejected(self):
        response = self.oauth_login("google", google_profile(), state="forged-state")
        self.assertIsNone(self.logged_in_user_id())
        self.assertFalse(User.objects.filter(email="nour@gmail.com").exists())
        self.assertContains(response, "Échec de la connexion")

    def test_next_parameter_is_respected(self):
        start = self.client.post(reverse("google_login"), {"next": reverse("core:my_space")})
        state = parse_qs(urlparse(start["Location"]).query)["state"][0]
        with mock.patch(
            "allauth.socialaccount.providers.oauth2.client.OAuth2Client.get_access_token",
            return_value=dict(TOKEN),
        ), mock.patch.object(GoogleOAuth2Adapter, "_fetch_user_info", return_value=google_profile()):
            response = self.client.get(reverse("google_callback"), {"code": "c", "state": state})
        self.assertRedirects(response, reverse("core:my_space"), fetch_redirect_response=False)


@override_settings(SOCIALACCOUNT_PROVIDERS=TEST_PROVIDERS)
class OAuthAccountPasswordTests(OAuthFlowMixin, TestCase):
    def test_oauth_user_can_set_a_password_without_old_one(self):
        self.oauth_login("google", google_profile())
        user = User.objects.get(email="nour@gmail.com")
        form = PasswordSettingsForm(user)
        self.assertNotIn("old_password", form.fields)
        form = PasswordSettingsForm(user, {"new_password1": "N0uveau-Pass!26", "new_password2": "N0uveau-Pass!26"})
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        user.refresh_from_db()
        self.assertTrue(user.check_password("N0uveau-Pass!26"))

    def test_password_user_still_needs_old_password(self):
        user = User.objects.create_user(email="a@b.tn", password="Str0ng-Pass!2026", first_name="A", last_name="B")
        self.assertIn("old_password", PasswordSettingsForm(user).fields)


class AllauthDuplicatePagesTests(TestCase):
    def test_allauth_pages_redirect_to_fannflow_pages(self):
        self.assertRedirects(self.client.get("/comptes/login/"), reverse("users_teams:login"), fetch_redirect_response=False)
        self.assertRedirects(self.client.get("/comptes/signup/"), reverse("users_teams:register"), fetch_redirect_response=False)
        self.assertRedirects(
            self.client.get("/comptes/password/reset/"), reverse("users_teams:password_forgotten"),
            fetch_redirect_response=False,
        )


class LocalhostRedirectTests(TestCase):
    """127.0.0.1 → localhost, sinon Google / GitHub refusent l'adresse de retour."""

    @override_settings(DEBUG=True, ALLOWED_HOSTS=["localhost", "127.0.0.1"])
    def test_login_and_register_move_to_localhost_in_debug(self):
        for name in ("users_teams:login", "users_teams:register"):
            url = reverse(name) + "?next=/x/"
            response = self.client.get(url, HTTP_HOST="127.0.0.1:8000")
            self.assertRedirects(
                response, f"http://localhost:8000{url}", fetch_redirect_response=False,
            )

    @override_settings(DEBUG=True, ALLOWED_HOSTS=["localhost", "127.0.0.1"])
    def test_localhost_is_served_directly(self):
        response = self.client.get(reverse("users_teams:login"), HTTP_HOST="localhost:8000")
        self.assertEqual(response.status_code, 200)

    @override_settings(DEBUG=False, ALLOWED_HOSTS=["localhost", "127.0.0.1"])
    def test_no_redirect_outside_debug(self):
        response = self.client.get(reverse("users_teams:login"), HTTP_HOST="127.0.0.1:8000")
        self.assertEqual(response.status_code, 200)
