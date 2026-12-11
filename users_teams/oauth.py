"""Connexion OAuth (Google / GitHub) du Module 1, via django-allauth.

Règles métier :
- un nouveau compte créé par Google / GitHub est toujours un **Participant** actif ;
- un compte FannFlow existant avec le même email **vérifié** par le fournisseur
  se connecte directement, et le compte Google / GitHub lui est lié. Comme
  FannFlow ne vérifie pas encore les emails, allauth désactive alors l'ancien
  mot de passe du compte (anti-détournement) : l'utilisateur en est prévenu
  et en définit un nouveau dans « Mon profil » ;
- un compte inactif est refusé ;
- après connexion, la redirection suit le rôle (comme la connexion par email).
"""

from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.models import EmailAddress
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.socialaccount.adapter import get_adapter as get_social_adapter
from django.conf import settings
from django.contrib import messages
from django.http import HttpResponseRedirect
from django.urls import reverse

from .models import User

# Ordre d'affichage et libellés des boutons.
PROVIDERS = (
    ("google", "Google"),
    ("github", "GitHub"),
)


class LocalhostForOAuthMixin:
    """En développement, ouvre les pages Connexion / Inscription sur ``localhost``.

    Google et GitHub n'acceptent que l'adresse de retour déclarée chez eux
    (``http://localhost:8000/comptes/<fournisseur>/login/callback/``). Ouverte via
    ``127.0.0.1``, la page enverrait ``http://127.0.0.1:8000/...`` et le fournisseur
    répondrait « redirect_uri_mismatch ». On bascule donc avant le premier clic :
    les cookies de session ne sont pas partagés entre les deux adresses.
    """

    def get(self, request, *args, **kwargs):
        host = request.get_host()
        if settings.DEBUG and (host == "127.0.0.1" or host.startswith("127.0.0.1:")):
            return HttpResponseRedirect(
                f"{request.scheme}://localhost{host[len('127.0.0.1'):]}{request.get_full_path()}"
            )
        return super().get(request, *args, **kwargs)


def oauth_providers(request):
    """Fournisseurs à afficher, avec ``configured`` = identifiants présents dans l'environnement."""
    adapter = get_social_adapter()
    providers = []
    for provider_id, name in PROVIDERS:
        configured = bool(adapter.list_apps(request, provider=provider_id))
        providers.append({
            "id": provider_id,
            "name": name,
            "configured": configured,
            "url": reverse(f"{provider_id}_login") if configured else "",
        })
    return providers


class AccountAdapter(DefaultAccountAdapter):
    def get_login_redirect_url(self, request):
        from .views import get_home_url_for

        return get_home_url_for(request.user)

    def get_signup_redirect_url(self, request):
        """Premier passage par Google / GitHub (compte créé) : même règle qu'une connexion."""
        return self.get_login_redirect_url(request)

    def get_logout_redirect_url(self, request):
        return reverse("core:home")


class SocialAccountAdapter(DefaultSocialAccountAdapter):
    def pre_social_login(self, request, sociallogin):
        """Prévient l'utilisateur quand allauth désactive son ancien mot de passe.

        Premier passage par Google / GitHub sur un compte FannFlow existant dont
        l'email n'a jamais été vérifié : allauth désactive le mot de passe local,
        car quelqu'un a pu créer ce compte avec l'email d'une autre personne
        (protection contre la prise de contrôle de compte).
        """
        super().pre_social_login(request, sociallogin)
        email = getattr(sociallogin, "_did_authenticate_by_email", None)
        user = sociallogin.user
        if not email or not user.pk or not user.has_usable_password():
            return
        if EmailAddress.objects.filter(user=user, email__iexact=email, verified=True).exists():
            return
        messages.warning(
            request,
            f"Votre compte {sociallogin.account.get_provider().name} est maintenant lié à votre compte FannFlow. "
            "Par sécurité, votre ancien mot de passe a été désactivé : définissez-en un nouveau "
            "dans « Mon profil » pour pouvoir aussi vous connecter par email.",
        )

    def populate_user(self, request, sociallogin, data):
        user = super().populate_user(request, sociallogin, data)
        if user.email:
            user.email = user.email.strip().lower()
        if not user.first_name:
            # GitHub peut ne pas fournir de nom : identifiant GitHub, sinon début de l'email.
            user.first_name = (data.get("username") or (user.email or "").split("@")[0])[:100]
        user.first_name = user.first_name[:100]
        user.last_name = (user.last_name or "")[:100]
        # Un compte créé par OAuth n'obtient jamais de droits : seul un
        # administrateur attribue les rôles Administrateur / Directeur / Organisateur.
        user.role = User.Role.PARTICIPANT
        user.business_role = ""
        user.status = User.Status.ACTIVE
        user.is_superuser = False
        return user

    def get_connect_redirect_url(self, request, socialaccount):
        return reverse("core:profile")
