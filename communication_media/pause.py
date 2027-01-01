"""Bouton Pause : suspendre toute la communication d'un événement.

- En pause, rien ne se programme ni ne se publie, sauf un rectificatif ou une
  annonce d'annulation.
- L'annulation d'un événement déclenche la pause automatiquement.
- À la reprise, une publication dont la date est passée redevient un
  brouillon : elle ne part jamais en retard sans relecture.
"""

from django.db import transaction
from django.utils import timezone

from events_program.models import Event

from .impact import ActionRefused
from .models import EventPause, Publication

REASON_MIN_LENGTH = 5


def current_pause(event):
    """La pause en cours de l'événement, ou None."""
    return EventPause.objects.filter(event=event).first() if event else None


def refusal(pause, what):
    """Message affiché par les formulaires pendant une pause."""
    return (
        f"La communication de « {pause.event.title} » est en pause "
        f"({pause.reason}) : {what}. "
        "Seul un rectificatif ou une annonce d’annulation peut partir."
    )


def pause_event(event, reason):
    reason = " ".join(reason.split())
    if current_pause(event):
        raise ActionRefused("La communication de cet événement est déjà en pause.")
    if len(reason) < REASON_MIN_LENGTH:
        raise ActionRefused("Indiquez le motif de la pause (quelques mots).")
    return EventPause.objects.create(event=event, reason=reason[:200])


def pause_after_cancellation(event):
    return EventPause.objects.get_or_create(
        event=event, defaults={"reason": "Événement annulé", "automatic": True}
    )[0]


@transaction.atomic
def resume_event(event):
    """Lève la pause ; renvoie le nombre de publications remises en brouillon."""
    if not current_pause(event):
        raise ActionRefused("La communication de cet événement n’est pas en pause.")
    if event.status == Event.Status.CANCELLED:
        raise ActionRefused(
            "L’événement est annulé : la communication reste en pause. "
            "Publiez une annonce d’annulation, ou rétablissez d’abord l’événement."
        )
    EventPause.objects.filter(event=event).delete()
    return Publication.objects.filter(
        event=event,
        status=Publication.Status.SCHEDULED,
        is_rectification=False,
        publication_date__lte=timezone.now(),
    ).update(status=Publication.Status.DRAFT, updated_at=timezone.now())
