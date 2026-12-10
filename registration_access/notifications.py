from django.conf import settings
from django.core.mail import EmailMessage
from django.urls import reverse
from django.utils import timezone

from events_program.models import Event

from .models import Registration, Ticket
from .ticket_documents import build_ticket_pdf


def send_ticket_confirmation_email(registration_id):
    registration = Registration.objects.select_related("user").get(pk=registration_id)
    if not registration.user.email:
        raise ValueError("Le participant n’a pas d’adresse e-mail.")

    tickets = list(
        Ticket.objects.filter(
            registration=registration,
            status=Ticket.STATUS_AVAILABLE,
        ).select_related("registration", "registration__user")
    )
    if not tickets:
        raise ValueError("Aucun billet valide à joindre à l’e-mail.")

    event = Event.objects.filter(pk=registration.event_id).first()
    event_title = event.title if event else f"Événement {registration.event_id}"
    message = EmailMessage(
        subject=f"Votre billet pour {event_title}",
        body=(
            f"Bonjour {registration.user.get_full_name() or registration.user.email},\n\n"
            f"Votre inscription à « {event_title} » est confirmée. "
            "Vous trouverez votre billet PDF en pièce jointe. "
            "Présentez son code QR à l’entrée de l’événement."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[registration.user.email],
    )
    for ticket in tickets:
        message.attach(
            f"billet-{ticket.code}.pdf",
            build_ticket_pdf(ticket),
            "application/pdf",
        )
    message.send(fail_silently=False)


def send_waitlist_offer_email(registration_id):
    registration = Registration.objects.select_related("user").get(pk=registration_id)
    if not registration.user.email:
        raise ValueError("Le participant n’a pas d’adresse e-mail.")
    if registration.waitlist_offer_expires_at is None:
        raise ValueError("La proposition de place n’a pas de date d’expiration.")

    event = Event.objects.filter(pk=registration.event_id).first()
    event_title = event.title if event else f"Événement {registration.event_id}"
    confirm_url = (
        f"{settings.SITE_URL.rstrip('/')}"
        f"{reverse('registration_access:registration_confirm', args=[registration.pk])}"
    )
    expires_at = timezone.localtime(registration.waitlist_offer_expires_at)
    message = EmailMessage(
        subject=f"Une place est disponible pour {event_title}",
        body=(
            f"Bonjour {registration.user.get_full_name() or registration.user.email},\n\n"
            f"Une place s’est libérée pour « {event_title} ». "
            f"Elle vous est réservée jusqu’au {expires_at:%d/%m/%Y à %H:%M}.\n\n"
            f"Confirmez votre inscription ici : {confirm_url}\n\n"
            "Sans confirmation avant cette échéance, la place sera proposée à la "
            "personne suivante sur la liste d’attente."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[registration.user.email],
    )
    message.send(fail_silently=False)
