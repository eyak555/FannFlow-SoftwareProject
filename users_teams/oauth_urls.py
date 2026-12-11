"""Routes de django-allauth, préfixe ``/comptes/``.

Seules la connexion Google / GitHub et ses écrans (erreur, annulation,
email manquant) sont utilisés. Les pages d'allauth qui doublonnent celles
de FannFlow sont redirigées vers les nôtres : elles sont déclarées avant
``allauth.urls`` et sont donc résolues en premier.

Adresses de retour à déclarer chez les fournisseurs (développement) :
- http://localhost:8000/comptes/google/login/callback/
- http://localhost:8000/comptes/github/login/callback/
"""

from django.urls import include, path
from django.views.generic import RedirectView


def redirect_to(pattern_name):
    return RedirectView.as_view(pattern_name=pattern_name, query_string=True)


urlpatterns = [
    path("login/", redirect_to("users_teams:login")),
    path("signup/", redirect_to("users_teams:register")),
    path("logout/", redirect_to("core:home")),
    path("password/reset/", redirect_to("users_teams:password_forgotten")),
    path("password/change/", redirect_to("core:profile")),
    path("password/set/", redirect_to("core:profile")),
    path("email/", redirect_to("core:profile")),
    path("3rdparty/", redirect_to("core:profile")),
    path("", include("allauth.urls")),
]
