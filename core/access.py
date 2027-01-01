"""Séparation front-office / back-office.

- Front-office (site public) : accueil, catalogue des événements, espace
  participant. Accessible aux visiteurs et aux participants.
- Back-office (espace de gestion) : pages des modules métier, avec une
  restriction propre au module Sponsors & Finance pour les rôles métier.

Le contrôle est centralisé ici pour que chaque module reste inchangé :
un module n'a rien à déclarer pour être protégé.
"""

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

# Espaces de noms d'URL qui appartiennent au back-office.
BACKOFFICE_NAMESPACES = {
    "users_teams",
    "events_program",
    "registration_access",
    "resources_operations",
    "sponsors_finance",
    "communication_media",
}

# Pages de ces espaces qui restent publiques (authentification).
PUBLIC_URL_NAMES = {
    ("users_teams", "login"),
    ("users_teams", "logout"),
    ("users_teams", "register"),
    ("users_teams", "password_forgotten"),
    ("resources_operations", "login"),
    ("resources_operations", "logout"),
    ("registration_access", "stripe_webhook"),
}

# Pages de modules destinées aussi aux participants : connexion requise,
# puis chaque vue applique ses propres règles (ex. Registration & Access :
# un participant ne voit que ses inscriptions et ses billets).
PARTICIPANT_URL_NAMES = {
    ("registration_access", "home"),
    ("registration_access", "my_registrations"),
    ("registration_access", "registration_request"),
    ("registration_access", "registration_cancel"),
    ("registration_access", "registration_confirm"),
    ("registration_access", "assistant"),
    ("registration_access", "payment_result"),
    ("registration_access", "payment_cancel"),
    ("registration_access", "my_tickets"),
    ("registration_access", "my_ticket_detail"),
    ("registration_access", "ticket_pdf"),
}


def is_participant_page(match):
    return match is not None and (match.namespace, match.url_name) in PARTICIPANT_URL_NAMES


def is_backoffice_match(match):
    if match is None or match.namespace not in BACKOFFICE_NAMESPACES:
        return False
    return (match.namespace, match.url_name) not in PUBLIC_URL_NAMES


def can_access_backoffice(user):
    return bool(user and user.is_authenticated and getattr(user, "has_management_access", False))


def can_access_namespace(user, namespace, url_name=""):
    if not user or not user.is_authenticated:
        return False
    if getattr(user, "is_administrator", False):
        return True

    business_role = getattr(user, "business_role", "")
    if namespace == "sponsors_finance":
        return business_role in {"responsable_sponsors", "directeur"}
    if namespace == "users_teams" and url_name in {"profile", "settings"}:
        return bool(getattr(user, "has_management_access", False))
    if namespace in BACKOFFICE_NAMESPACES:
        return business_role in {"directeur", "organisateur"}
    return False


class BackOfficeAccessMiddleware:
    """Visiteur → connexion ; participant → 403 ; équipe → accès."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not is_backoffice_match(request.resolver_match):
            return None
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if is_participant_page(request.resolver_match):
            return None
        if not can_access_namespace(
            request.user,
            request.resolver_match.namespace,
            request.resolver_match.url_name,
        ):
            raise PermissionDenied("Espace réservé à l’équipe d’organisation.")
        return None
