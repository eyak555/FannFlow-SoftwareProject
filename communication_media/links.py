"""Seule page publique du module : la redirection d'un lien suivi.

Ces routes ont leur propre espace de noms (``communication_media:links``).
Le contrôle d'accès du socle (core.access) réserve à l'équipe l'espace
``communication_media`` ; celui-ci reste donc ouvert au public. N'y ajouter
aucune page de gestion.
"""

import re

from django.shortcuts import get_object_or_404, redirect
from django.urls import path
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from events_program.models import Event

from .models import LinkClick, TrackedLink

app_name = "links"

ROBOTS = re.compile(r"bot|crawl|spider|preview|facebookexternalhit|whatsapp|curl|python", re.IGNORECASE)
SAME_VISIT = 30 * 60  # secondes : un rechargement ne compte pas deux fois


@require_safe
@never_cache
def follow(request, code):
    link = get_object_or_404(TrackedLink.objects.select_related("publication__event"), code=code)
    event = link.publication.event
    # La destination vient de la base, jamais de l'adresse : pas de redirection ouverte.
    if event and event.status == Event.Status.PUBLISHED:
        response = redirect("core:event_detail", pk=event.pk)
    else:
        response = redirect("core:events")
    cookie = f"ff_{link.pk}"
    agent = request.headers.get("User-Agent", "")
    if request.method == "GET" and agent and not ROBOTS.search(agent) and cookie not in request.COOKIES:
        LinkClick.objects.create(link=link)
        response.set_cookie(cookie, "1", max_age=SAME_VISIT, httponly=True, samesite="Lax")
    return response


urlpatterns = [path("<str:code>/", follow, name="follow")]
