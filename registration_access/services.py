import logging
import smtplib
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import AccessPoint, Attendance, Registration, Ticket

PROTOTYPE_TICKET_PRICE = Decimal("10.00")
logger = logging.getLogger(__name__)


def event_registration_count(event_id):
    return (
        Registration.objects.filter(event_id=event_id)
        .exclude(
            status__in=(
                Registration.STATUS_CANCELLED,
                Registration.STATUS_WAITLISTED,
            )
        )
        .count()
    )


@transaction.atomic
def offer_next_waitlisted(event_id, now=None):
    from events_program.models import Event

    now = now or timezone.now()
    event = Event.objects.select_for_update().filter(pk=event_id).first()
    if event is None or event_registration_count(event_id) >= event.capacity:
        return None

    registration = (
        Registration.objects.select_for_update()
        .filter(
            event_id=event_id,
            status=Registration.STATUS_WAITLISTED,
        )
        .order_by("registration_date", "pk")
        .first()
    )
    if registration is None:
        return None

    registration.status = Registration.STATUS_OFFERED
    registration.waitlist_offer_expires_at = now + timedelta(hours=24)
    registration.save(
        update_fields=("status", "waitlist_offer_expires_at"),
    )
    transaction.on_commit(
        lambda registration_id=registration.pk: _send_waitlist_offer_notification(
            registration_id
        )
    )
    return registration


def process_expired_waitlist_offers(now=None):
    now = now or timezone.now()
    expired_ids = list(
        Registration.objects.filter(
            status=Registration.STATUS_OFFERED,
            waitlist_offer_expires_at__lte=now,
        )
        .order_by("waitlist_offer_expires_at", "pk")
        .values_list("pk", flat=True)
    )
    expired_count = 0
    for registration_id in expired_ids:
        with transaction.atomic():
            registration = (
                Registration.objects.select_for_update()
                .filter(
                    pk=registration_id,
                    status=Registration.STATUS_OFFERED,
                    waitlist_offer_expires_at__lte=now,
                )
                .first()
            )
            if registration is None:
                continue
            event_id = registration.event_id
            registration.status = Registration.STATUS_CANCELLED
            registration.waitlist_offer_expires_at = None
            registration.save(
                update_fields=("status", "waitlist_offer_expires_at"),
            )
            sync_registration_tickets(registration)
            offer_next_waitlisted(event_id, now=now)
            expired_count += 1
    return expired_count


def _send_waitlist_offer_notification(registration_id):
    from .notifications import send_waitlist_offer_email

    try:
        send_waitlist_offer_email(registration_id)
    except (OSError, smtplib.SMTPException):
        logger.exception(
            "Could not send the waitlist offer for registration %s.",
            registration_id,
        )


def ticket_category_for_registration(registration):
    ticket_type = registration.ticket_type.strip().casefold()
    for value, label in Ticket.CATEGORY_CHOICES:
        if ticket_type in (value.casefold(), label.casefold()):
            return value
    return Ticket.CATEGORY_STANDARD


def ticket_status_for_registration(registration, ticket):
    if ticket.status == Ticket.STATUS_USED:
        return Ticket.STATUS_USED
    if registration.payment_status == Registration.PAYMENT_REFUNDED:
        return Ticket.STATUS_REFUND
    if registration.status == Registration.STATUS_CANCELLED:
        return Ticket.STATUS_CANCELLED
    if registration.status == Registration.STATUS_CONFIRMED and (
        ticket.price == Decimal("0.00")
        or registration.payment_status == Registration.PAYMENT_PAID
    ):
        return Ticket.STATUS_AVAILABLE
    if ticket.status in (Ticket.STATUS_AVAILABLE, Ticket.STATUS_PENDING):
        return Ticket.STATUS_PENDING
    return ticket.status


def ticket_is_ready_for_qr(ticket):
    registration = ticket.registration
    return (
        ticket.status == Ticket.STATUS_AVAILABLE
        and registration.status == Registration.STATUS_CONFIRMED
        and (
            ticket.price == Decimal("0.00")
            or registration.payment_status == Registration.PAYMENT_PAID
        )
        and registration.payment_status != Registration.PAYMENT_REFUNDED
    )


def create_registration_ticket(registration):
    ticket = Ticket.objects.create(
        registration=registration,
        price=_event_ticket_price(registration),
        category=ticket_category_for_registration(registration),
        status=Ticket.STATUS_PENDING,
    )
    ticket.status = ticket_status_for_registration(registration, ticket)
    if ticket.status != Ticket.STATUS_PENDING:
        ticket.save(update_fields=["status"])
    return ticket


def _event_ticket_price(registration):
    from events_program.models import Event

    event = Event.objects.filter(pk=registration.event_id).first()
    if event is None:
        return PROTOTYPE_TICKET_PRICE
    if registration.ticket_type == Registration.TICKET_TYPE_VIP:
        return event.vip_ticket_price
    return event.ticket_price


def sync_registration_tickets(registration):
    for ticket in registration.tickets.all():
        status = ticket_status_for_registration(registration, ticket)
        category = ticket.category
        if ticket.status != Ticket.STATUS_USED:
            category = ticket_category_for_registration(registration)
        changed_fields = []
        if status != ticket.status:
            ticket.status = status
            changed_fields.append("status")
        if category != ticket.category:
            ticket.category = category
            changed_fields.append("category")
            ticket.price = _event_ticket_price(registration)
            changed_fields.append("price")
        if changed_fields:
            ticket.save(update_fields=changed_fields)


@transaction.atomic
def confirm_participant_registration(registration_id, user):
    registration = Registration.objects.select_for_update().get(
        pk=registration_id,
        user=user,
    )

    if (
        registration.status
        not in (Registration.STATUS_PENDING, Registration.STATUS_OFFERED)
        or registration.payment_status != Registration.PAYMENT_PENDING
    ):
        raise ValidationError("Cette inscription n’est plus en attente de confirmation.")
    if registration.status == Registration.STATUS_OFFERED and (
        registration.waitlist_offer_expires_at is None
        or registration.waitlist_offer_expires_at <= timezone.now()
    ):
        raise ValidationError("Le délai de cette proposition de place est expiré.")

    tickets = list(
        Ticket.objects.select_for_update()
        .filter(registration=registration)
        .order_by("pk")
    )
    if not tickets:
        raise ValidationError("Aucun billet n’est associé à cette inscription.")
    if any(ticket.status != Ticket.STATUS_PENDING for ticket in tickets):
        raise ValidationError("Un billet associé n’est pas en attente de confirmation.")

    payment_required = any(ticket.price > Decimal("0.00") for ticket in tickets)
    registration.status = Registration.STATUS_CONFIRMED
    registration.payment_status = (
        Registration.PAYMENT_PAID
        if payment_required
        else Registration.PAYMENT_NOT_REQUIRED
    )
    registration.waitlist_offer_expires_at = None
    registration.save(
        update_fields=("status", "payment_status", "waitlist_offer_expires_at"),
    )
    sync_registration_tickets(registration)
    return registration


@transaction.atomic
def check_in_ticket(code, access_point):
    try:
        locked_access_point = AccessPoint.objects.select_for_update().get(
            pk=access_point.pk
        )
    except AccessPoint.DoesNotExist as exc:
        raise ValidationError("Le point d’accès sélectionné n’existe plus.") from exc

    try:
        ticket = Ticket.objects.select_for_update().select_related(
            "registration"
        ).get(code=code.strip().upper())
    except Ticket.DoesNotExist as exc:
        raise ValidationError({"code": "Aucun billet ne correspond à ce code."}) from exc

    if ticket.registration.event_id != locked_access_point.event_id:
        raise ValidationError({
            "access_point": "Ce billet concerne un autre événement que le point d’accès."
        })
    if not ticket_is_ready_for_qr(ticket):
        raise ValidationError(
            "Ce billet n’est pas valide : l’inscription doit être confirmée et le paiement effectué."
        )
    if Attendance.objects.filter(ticket=ticket, check_in__isnull=False).exists():
        raise ValidationError("Ce billet a déjà été utilisé ; la réentrée n’est pas autorisée.")

    occupancy = Attendance.objects.filter(
        access_point=locked_access_point,
        check_in__isnull=False,
        check_out__isnull=True,
    ).count()
    if occupancy >= locked_access_point.capacity:
        raise ValidationError(
            "La capacité maximale de ce point d’accès est atteinte."
        )

    attendance = Attendance(
        ticket=ticket,
        access_point=locked_access_point,
        check_in=timezone.now(),
    )
    try:
        attendance.full_clean()
    except ValidationError as error:
        raise ValidationError(error.messages) from error
    attendance.save()

    ticket.status = Ticket.STATUS_USED
    ticket.save(update_fields=["status"])
    return attendance


@transaction.atomic
def check_out_attendance(attendance_id):
    try:
        attendance = Attendance.objects.select_for_update().select_related(
            "access_point"
        ).get(pk=attendance_id)
    except Attendance.DoesNotExist as exc:
        raise ValidationError("Cette présence n’existe plus.") from exc

    AccessPoint.objects.select_for_update().get(pk=attendance.access_point_id)
    if not attendance.check_in:
        raise ValidationError("Aucune entrée n’est enregistrée pour cette présence.")
    if attendance.check_out:
        raise ValidationError("La sortie de ce participant est déjà enregistrée.")

    attendance.check_out = timezone.now()
    attendance.full_clean()
    attendance.save(update_fields=["check_out"])
    return attendance


@transaction.atomic
def save_attendance(attendance):
    locked_access_point = AccessPoint.objects.select_for_update().get(
        pk=attendance.access_point_id
    )
    ticket = Ticket.objects.select_for_update().select_related(
        "registration"
    ).get(pk=attendance.ticket_id)
    attendance.access_point = locked_access_point
    attendance.ticket = ticket
    attendance.full_clean()
    attendance.save()

    if attendance.check_in and ticket.status != Ticket.STATUS_USED:
        ticket.status = Ticket.STATUS_USED
        ticket.save(update_fields=["status"])
    return attendance
