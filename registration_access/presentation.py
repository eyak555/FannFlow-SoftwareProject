"""Préparation des données pour l'affichage : noms d'événements, étapes, durées."""

from django.utils import timezone

from events_program.models import Event

from .models import Attendance, Registration, Ticket

SCAN_REASON_LABELS = {
    "expired_code": "Capture d’écran détectée",
    "forged_code": "Faux billet",
    "identity_mismatch": "Mauvaise personne",
    "static_code": "QR non valable",
    "ticket_already_inside": "Déjà à l’intérieur",
    "wrong_event": "Mauvais événement",
    "wrong_direction": "Mauvais sens de passage",
    "not_inside": "Aucune entrée en cours",
    "ticket_not_ready": "Billet non valide",
    "unknown_ticket": "Billet inconnu",
    "entry_accepted": "Entrées répétées",
}


def attach_events(registrations):
    """Ajoute ``event`` et ``event_title`` en une seule requête."""
    registrations = list(registrations)
    events = Event.objects.select_related("venue").in_bulk(
        {registration.event_id for registration in registrations}
    )
    for registration in registrations:
        registration.event = events.get(registration.event_id)
        registration.event_title = (
            registration.event.title
            if registration.event
            else f"Événement {registration.event_id}"
        )
    return registrations


def duration_label(start, end=None):
    if not start:
        return ""
    minutes = max(int(((end or timezone.now()) - start).total_seconds() // 60), 0)
    if minutes >= 1440:
        return f"{minutes // 1440} j {minutes % 1440 // 60} h"
    if minutes >= 60:
        return f"{minutes // 60} h {minutes % 60:02d}"
    return f"{minutes} min"


def journey(registration, attendances=None):
    """Étapes d'une inscription : demande, paiement, billet et, si connu, entrée.

    Chaque étape vaut « done », « current », « todo » ou « stopped ».
    """
    status = registration.status
    tickets = list(registration.tickets.all())
    free = registration.payment_status == Registration.PAYMENT_NOT_REQUIRED or (
        bool(tickets) and not any(ticket.price for ticket in tickets)
    )
    confirmed = status == Registration.STATUS_CONFIRMED
    stopped = (
        status == Registration.STATUS_CANCELLED
        or registration.payment_status == Registration.PAYMENT_REFUNDED
    )

    first = {"label": "Demande", "icon": "clipboard-check", "state": "done", "text": "Enregistrée"}
    if status == Registration.STATUS_WAITLISTED:
        first.update(state="current", text="Liste d’attente")
    elif status == Registration.STATUS_OFFERED:
        first.update(state="current", text="Place proposée")

    second = {
        "label": "Confirmation" if free else "Paiement",
        "icon": "badge-check" if free else "credit-card",
        "state": "todo",
        "text": "Gratuit" if free else registration.get_payment_status_display(),
    }
    if confirmed:
        second["state"] = "done"
    elif status == Registration.STATUS_PENDING:
        second["state"] = "current"

    third = {"label": "Billet", "icon": "ticket", "state": "todo", "text": "En préparation"}
    if confirmed and tickets:
        third.update(state="done", text="Prêt")

    steps = [first, second, third]
    if attendances is not None:
        fourth = {"label": "Entrée", "icon": "door-open", "state": "todo", "text": "Pas encore"}
        if any(item.check_in and not item.check_out for item in attendances):
            fourth.update(state="current", text="Sur place")
        elif any(item.check_in for item in attendances):
            fourth.update(state="done", text="Venu")
        elif confirmed:
            fourth["text"] = "Attendu"
        steps.append(fourth)

    if stopped:
        for step in steps[1:]:
            if step["state"] != "done":
                step["state"] = "todo"
        steps[1].update(
            state="stopped", icon="x", text=registration.get_status_display()
        )
    return steps


def next_ticket_for(user):
    """Prochain billet utilisable du participant, pour l'accueil du module."""
    tickets = list(
        Ticket.objects.filter(
            registration__user=user,
            registration__status=Registration.STATUS_CONFIRMED,
            status__in=(Ticket.STATUS_AVAILABLE, Ticket.STATUS_USED),
        ).select_related("registration__user")
    )
    attach_events([ticket.registration for ticket in tickets])
    now = timezone.now()
    upcoming = [
        ticket
        for ticket in tickets
        if ticket.registration.event and ticket.registration.event.end_date >= now
    ]
    return min(
        upcoming,
        key=lambda ticket: (ticket.registration.event.start_date, ticket.pk),
        default=None,
    )


def latest_passages(limit=5):
    """Derniers passages aux portes, entrées et sorties mêlées."""
    base = Attendance.objects.select_related(
        "ticket__registration__user", "entry_point__event", "exit_point"
    )
    passages = [
        {"kind": "in", "when": item.check_in, "door": item.entry_point.name, "item": item}
        for item in base.filter(check_in__isnull=False).order_by("-check_in")[:limit]
    ] + [
        {
            "kind": "out",
            "when": item.check_out,
            "door": item.exit_point.name if item.exit_point else "",
            "item": item,
        }
        for item in base.filter(check_out__isnull=False).order_by("-check_out")[:limit]
    ]
    return sorted(passages, key=lambda passage: passage["when"], reverse=True)[:limit]
