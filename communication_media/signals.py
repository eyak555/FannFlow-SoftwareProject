"""Le module observe les événements sans modifier le code de leur module.

Un problème ici ne doit jamais empêcher un collègue d'enregistrer son
événement : chaque réaction est isolée (point de sauvegarde) et journalisée.
"""

import logging

from django.db import transaction
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from events_program.models import Event

from . import impact, pause, publishing
from .models import Communication, Publication

logger = logging.getLogger(__name__)


@receiver(pre_save, sender=Event, dispatch_uid="communication_media.event_before")
def remember_event(sender, instance, raw=False, **kwargs):
    instance._communication_before = (
        Event.objects.filter(pk=instance.pk).first() if instance.pk and not raw else None
    )


@receiver(post_save, sender=Event, dispatch_uid="communication_media.event_after")
def react_to_event(sender, instance, raw=False, **kwargs):
    before = instance.__dict__.pop("_communication_before", None)
    if raw or before is None:
        return
    try:
        with transaction.atomic():
            after = Event.objects.get(pk=instance.pk)  # valeurs réellement enregistrées
            impact.record_changes(before, after)
            if after.status == Event.Status.CANCELLED != before.status:
                pause.pause_after_cancellation(after)
    except Exception:
        logger.exception("Effet Domino impossible pour l’événement %s.", instance.pk)


@receiver(post_save, sender=Communication, dispatch_uid="communication_media.communication_saved")
@receiver(post_save, sender=Publication, dispatch_uid="communication_media.publication_saved")
def recheck_content(sender, instance, raw=False, **kwargs):
    if raw:
        return
    if sender is Publication:
        publishing.link_for(instance)
    impact.sync_content(instance)
