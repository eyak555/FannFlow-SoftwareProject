"""Publication réelle : une publication « Telegram » part vraiment sur le canal.

Configuration (variables d'environnement, jamais dans le code) :

    FANNFLOW_TELEGRAM_BOT_TOKEN   jeton donné par @BotFather
    FANNFLOW_TELEGRAM_CHAT_ID     canal, par exemple « @mon_canal »
    FANNFLOW_PUBLIC_URL           adresse publique du site, pour les liens suivis

Trois garanties :

- **Contrôles au dernier moment** : pause, information périmée et statut sont
  revérifiés juste avant l'envoi, pas seulement à la programmation.
- **Jamais deux fois** : une ligne ``Delivery`` unique est réservée avant
  l'appel réseau. Deux clics simultanés ne donnent qu'un message.
- **Pas de renvoi à l'aveugle** : si la connexion est coupée après l'envoi, on
  ignore si le message est arrivé. L'envoi passe « À vérifier » et c'est une
  personne qui tranche.
"""

import http.client
import json
import logging
import os
import socket
import ssl
import urllib.error
import urllib.request
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.urls import reverse
from django.utils import timezone

from .impact import ActionRefused, stale_passages
from .models import Delivery, Publication, TrackedLink
from .pause import current_pause

logger = logging.getLogger(__name__)

TIMEOUT = 15
MAX_ATTEMPTS = 3
RETRY_DELAYS = (timedelta(minutes=1), timedelta(minutes=5))
STUCK_AFTER = timedelta(minutes=2)

Status = Delivery.Status


class NotSent(Exception):
    """Le message n'est certainement pas parti : un nouvel essai est sûr."""


class Unknown(Exception):
    """Le message est peut-être parti : ne pas réessayer automatiquement."""


def _env(name):
    return (getattr(settings, name, "") or os.environ.get(f"FANNFLOW_{name}", "")).strip()


def is_configured():
    return bool(_env("TELEGRAM_BOT_TOKEN") and _env("TELEGRAM_CHAT_ID"))


def is_simulated():
    """Démonstration sans bot : réservée à demo_settings.py et toujours signalée."""
    return not is_configured() and getattr(settings, "COMMUNICATION_SIMULATED_CHANNEL", False)


# --- Liens suivis ---------------------------------------------------------------


def base_url(request=None):
    """Adresse du site : FANNFLOW_PUBLIC_URL, sinon celle de la requête."""
    configured = _env("PUBLIC_URL").rstrip("/")
    if configured:
        return configured
    return request.build_absolute_uri("/").rstrip("/") if request else "http://127.0.0.1:8000"


def link_for(publication):
    return TrackedLink.objects.get_or_create(publication=publication)[0]


def link_url(link, site):
    return f"{site}{reverse('communication_media:links:follow', args=[link.code])}"


def message_text(publication, site):
    return f"{publication.content}\n\n{link_url(link_for(publication), site)}"


# --- Règles ------------------------------------------------------------------------


def refusal(publication):
    """Pourquoi cette publication ne peut pas partir maintenant, ou None."""
    if publication.platform != Publication.Platform.TELEGRAM:
        return (
            f"FannFlow n’envoie pas encore sur {publication.get_platform_display()} : "
            "publiez-la sur la plateforme avec son lien suivi."
        )
    delivery = Delivery.objects.filter(publication=publication).first()
    if delivery and delivery.status == Status.SENT:
        return "Cette publication a déjà été envoyée : elle ne part jamais deux fois."
    if delivery and delivery.status == Status.SENDING:
        return "L’envoi est déjà en cours."
    if delivery and delivery.status == Status.UNCERTAIN:
        return "Le dernier envoi est à vérifier : regardez le canal, puis indiquez si le message est arrivé."
    if publication.status != Publication.Status.SCHEDULED:
        return "Seule une publication programmée peut être envoyée."
    if publication.event is None:
        return "Cette publication n’est rattachée à aucun événement."
    if not publication.is_rectification:
        pause = current_pause(publication.event)
        if pause:
            return f"La communication de cet événement est en pause : {pause.reason}."
        passages = stale_passages(publication.event, publication.full_text, publication)
        if passages:
            return f"Information périmée : le texte cite encore « {passages[0]} »."
    if not (is_configured() or is_simulated()):
        return "Aucun canal Telegram n’est configuré."
    return None


# --- Envoi -------------------------------------------------------------------------


def _send_to_telegram(text):
    """Renvoie l'identifiant du message ; lève NotSent ou Unknown."""
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{_env('TELEGRAM_BOT_TOKEN')}/sendMessage",
        data=json.dumps({
            "chat_id": _env("TELEGRAM_CHAT_ID"),
            "text": text,
            # Sans aperçu, Telegram ne visite pas le lien : pas de faux clic.
            "link_preview_options": {"is_disabled": True},
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "FannFlow/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            answer = json.loads(response.read(100_000))
        return str(answer["result"]["message_id"])
    except urllib.error.HTTPError as error:
        if error.code >= 500:
            raise Unknown(f"Telegram a répondu une erreur {error.code}.") from None
        try:
            detail = json.loads(error.read(10_000)).get("description", "")
        except (OSError, ValueError, AttributeError):
            detail = ""
        raise NotSent(f"Telegram a refusé le message ({error.code}) : {detail or 'sans précision'}") from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, (socket.gaierror, ConnectionRefusedError, ssl.SSLError)):
            raise NotSent("Connexion à Telegram impossible. Vérifiez Internet.") from None
        raise Unknown("La connexion a été coupée pendant l’envoi.") from None
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        raise Unknown("La réponse de Telegram n’a pas été reçue.") from None


def channel_problem():
    """Vérifie le bot et ses droits sans rien publier ; None si tout va bien."""
    def call(method, **data):
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{_env('TELEGRAM_BOT_TOKEN')}/{method}",
            data=json.dumps(data).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "FannFlow/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read(100_000))["result"]

    step = "Le jeton du bot est refusé : recopiez celui donné par @BotFather"
    try:
        bot = call("getMe")
        step = "Canal introuvable : vérifiez son nom (avec @) et que le bot en est administrateur"
        chat = call("getChat", chat_id=_env("TELEGRAM_CHAT_ID"))
        member = call("getChatMember", chat_id=_env("TELEGRAM_CHAT_ID"), user_id=bot["id"])
    except urllib.error.HTTPError as error:
        return f"{step} (erreur {error.code})."
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        # Le détail de l'erreur contiendrait l'adresse, donc le jeton.
        return "Connexion à Telegram impossible. Vérifiez Internet."
    if chat.get("type") == "channel" and not member.get("can_post_messages"):
        return "Le bot n’a pas le droit de publier : donnez-lui « Publier des messages » dans le canal."
    return None


def _claim(publication):
    """Réserve l'envoi. Une seule requête peut y parvenir."""
    delivery = Delivery.objects.get_or_create(publication=publication)[0]
    now = timezone.now()
    claimed = Delivery.objects.filter(
        pk=delivery.pk, status__in=[Status.WAITING, Status.FAILED]
    ).update(status=Status.SENDING, attempts=F("attempts") + 1, started_at=now, error="")
    if not claimed:
        raise ActionRefused("L’envoi est déjà en cours ou terminé.")
    delivery.refresh_from_db()
    return delivery


@transaction.atomic
def _mark_sent(delivery, external_id="", simulated=False):
    now = timezone.now()
    Delivery.objects.filter(pk=delivery.pk).update(
        status=Status.SENT, sent_at=now, external_id=external_id, simulated=simulated,
        error="", next_attempt_at=None,
    )
    publication = delivery.publication
    publication.status = Publication.Status.PUBLISHED
    # À la minute, comme les formulaires : les créneaux se comparent ainsi.
    publication.publication_date = now.replace(second=0, microsecond=0)
    publication.save(update_fields=["status", "publication_date", "updated_at"])


def deliver(publication, site):
    """Envoie une publication ; lève ActionRefused si une règle s'y oppose."""
    reason = refusal(publication)
    if reason:
        raise ActionRefused(reason)
    text = message_text(publication, site)
    delivery = _claim(publication)
    if is_simulated():
        _mark_sent(delivery, simulated=True)
    else:
        try:
            external_id = _send_to_telegram(text)
        except NotSent as problem:
            again = delivery.attempts < MAX_ATTEMPTS
            Delivery.objects.filter(pk=delivery.pk).update(
                status=Status.FAILED,
                error=str(problem)[:300],
                next_attempt_at=timezone.now() + RETRY_DELAYS[delivery.attempts - 1] if again else None,
            )
        except Unknown as problem:
            Delivery.objects.filter(pk=delivery.pk).update(status=Status.UNCERTAIN, error=str(problem)[:300])
        else:
            _mark_sent(delivery, external_id)
    delivery.refresh_from_db()
    return delivery


def publish_now(publication, site):
    """Bouton « Envoyer maintenant » : la règle d'une heure s'applique aussi."""
    if publication.platform == Publication.Platform.TELEGRAM:
        near = Publication.slot_conflict(publication.platform, timezone.now(), publication.pk)
        if near and refusal(publication) is None:
            raise ActionRefused(
                "Une autre publication Telegram occupe ce créneau "
                f"({timezone.localtime(near.publication_date):%d/%m/%Y à %H:%M}). "
                "Laissez au moins 1 heure entre les deux."
            )
    return deliver(publication, site)


def settle(delivery, arrived):
    """Une personne a regardé le canal : le message y est, ou non."""
    if delivery.status != Status.UNCERTAIN:
        raise ActionRefused("Cet envoi n’est pas à vérifier.")
    if arrived:
        _mark_sent(delivery)
    else:
        Delivery.objects.filter(pk=delivery.pk).update(
            status=Status.FAILED, next_attempt_at=None, error="Message non reçu, à renvoyer."
        )


def publish_due(site):
    """Envoie ce dont l'heure est arrivée. Appelé par la commande publish_due."""
    now = timezone.now()
    # Arrêt brutal pendant un envoi : personne ne sait si le message est parti.
    Delivery.objects.filter(status=Status.SENDING, started_at__lt=now - STUCK_AFTER).update(
        status=Status.UNCERTAIN, error="L’envoi a été interrompu."
    )
    due = Publication.objects.filter(
        platform=Publication.Platform.TELEGRAM,
        status=Publication.Status.SCHEDULED,
        publication_date__lte=now,
    ).select_related("event", "delivery").order_by("publication_date")
    results = []
    for publication in due:
        delivery = getattr(publication, "delivery", None)
        if delivery and delivery.status == Status.FAILED and not (
            delivery.next_attempt_at and delivery.next_attempt_at <= now
        ):
            continue
        try:
            done = deliver(publication, site)
            results.append((publication, done.get_status_display()))
        except ActionRefused as reason:
            results.append((publication, f"retenue — {reason}"))
    return results
