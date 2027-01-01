import logging
import smtplib
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import stripe
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import (
    PaymentAttempt,
    Registration,
    StripeWebhookEvent,
    Ticket,
)
from .services import sync_registration_tickets

logger = logging.getLogger(__name__)

STRIPE_CURRENCY_EXPONENTS = {"usd": 2}
# Session fermée parce que la personne a choisi l'autre façon de payer.
REPLACED_CODE = "checkout_replaced"


def payable_group_registrations(registration):
    """Inscriptions du même groupe qui attendent encore un paiement."""
    if not registration.group_name:
        return Registration.objects.none()
    return Registration.objects.filter(
        user_id=registration.user_id,
        event_id=registration.event_id,
        group_name=registration.group_name,
        status=Registration.STATUS_PENDING,
        payment_status=Registration.PAYMENT_PENDING,
        pk__in=Ticket.objects.filter(
            status=Ticket.STATUS_PENDING, price__gt=0
        ).values("registration_id"),
    ).order_by("pk")


def _pending_attempts(registration_ids):
    """Paiements en attente qui touchent au moins une de ces inscriptions."""
    ids = PaymentAttempt.objects.filter(
        Q(registration_id__in=registration_ids)
        | Q(group_registrations__in=registration_ids),
        status=PaymentAttempt.STATUS_PENDING,
    ).values_list("pk", flat=True)
    return PaymentAttempt.objects.select_for_update().filter(pk__in=set(ids)).order_by("pk")


def _replace_session(attempt):
    """Ferme la page Stripe ouverte : on ne peut pas payer deux fois."""
    stripe.api_key = settings.STRIPE_SECRET_KEY
    try:
        stripe.checkout.Session.expire(attempt.checkout_session_id)
    except stripe.StripeError as exc:
        logger.exception("Could not expire a replaced Stripe Checkout session.")
        raise ValidationError(
            "Un autre paiement est déjà ouvert pour ces billets. Réessaie dans quelques instants."
        ) from exc
    attempt.status = PaymentAttempt.STATUS_EXPIRED
    attempt.failure_code = REPLACED_CODE
    attempt.save(update_fields=("status", "failure_code", "updated_at"))


@transaction.atomic
def close_group_checkouts(registration):
    """Avant d'annuler un invité : son paiement de groupe n'est plus valable."""
    for attempt in _pending_attempts([registration.pk]):
        if attempt.checkout_session_id and attempt.group_registrations.exists():
            _replace_session(attempt)


def _minor_amount(amount, currency):
    exponent = STRIPE_CURRENCY_EXPONENTS.get(currency.lower())
    if exponent is None:
        raise ValidationError(
            "La devise Stripe configurée n’est pas prise en charge par l’application."
        )
    return int(amount * (10**exponent))


def convert_tnd_to_usd(amount, exchange_rate=None):
    try:
        rate = Decimal(
            str(
                settings.TND_TO_USD_RATE
                if exchange_rate is None
                else exchange_rate
            )
        ).quantize(Decimal("0.00000001"))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError(
            "Le taux TND vers USD configuré est invalide."
        ) from exc

    if not rate.is_finite() or rate <= 0:
        raise ValidationError(
            "Le taux TND vers USD doit être un nombre positif."
        )

    charge_amount = (amount * rate).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )
    if charge_amount <= 0:
        raise ValidationError(
            "Le montant converti est trop faible pour être facturé en USD."
        )
    return charge_amount, rate


def _flag_repeated_payment_failures(attempt):
    recent_failures = PaymentAttempt.objects.filter(
        registration_id=attempt.registration_id,
        status__in=(PaymentAttempt.STATUS_FAILED, PaymentAttempt.STATUS_EXPIRED),
        created_at__gte=timezone.now() - timedelta(minutes=15),
    ).exclude(pk=attempt.pk).exclude(failure_code=REPLACED_CODE).count()
    if recent_failures >= 2:
        attempt.anomaly_score = max(attempt.anomaly_score, 60)
        attempt.anomaly_reasons = [
            *attempt.anomaly_reasons,
            "Plusieurs tentatives de paiement ont échoué ou expiré en 15 minutes.",
        ]
        attempt.save(update_fields=("anomaly_score", "anomaly_reasons", "updated_at"))


def create_checkout_session(registration_id, user, success_url, cancel_url, group=False):
    secret_key = settings.STRIPE_SECRET_KEY
    currency = settings.STRIPE_CURRENCY.lower()
    if not secret_key.startswith("sk_test_"):
        raise ValidationError(
            "Stripe n’est pas configuré avec une clé secrète de test (sk_test_)."
        )
    if currency != "usd":
        raise ValidationError(
            "Configure STRIPE_CURRENCY=usd pour facturer en dollars avec le taux TND→USD."
        )

    with transaction.atomic():
        try:
            registration = Registration.objects.select_for_update().get(
                pk=registration_id,
                user=user,
            )
        except Registration.DoesNotExist as exc:
            raise ValidationError("Cette inscription n’est plus disponible.") from exc

        if (
            registration.status
            not in (Registration.STATUS_PENDING, Registration.STATUS_OFFERED)
            or registration.payment_status != Registration.PAYMENT_PENDING
        ):
            raise ValidationError("Cette inscription n’est plus en attente de paiement.")
        if registration.status == Registration.STATUS_OFFERED and (
            registration.waitlist_offer_expires_at is None
            or registration.waitlist_offer_expires_at <= timezone.now()
        ):
            raise ValidationError("Le délai de cette proposition de place est expiré.")

        registration_ids = {registration.pk}
        if group:
            registration_ids = set(
                payable_group_registrations(registration)
                .select_for_update()
                .values_list("pk", flat=True)
            )
            if registration.pk not in registration_ids:
                raise ValidationError("Ce billet ne fait pas partie d’un groupe à payer.")
        is_group = len(registration_ids) > 1

        tickets = list(
            Ticket.objects.select_for_update()
            .filter(registration_id__in=registration_ids)
            .order_by("pk")
        )
        if not tickets or any(
            ticket.status != Ticket.STATUS_PENDING for ticket in tickets
        ):
            raise ValidationError("Aucun billet en attente ne peut être payé.")
        amount = sum(
            (ticket.price for ticket in tickets),
            Decimal("0.00"),
        )
        if amount <= 0:
            raise ValidationError("Aucun paiement n’est requis pour cette inscription.")
        charge_amount, exchange_rate = convert_tnd_to_usd(amount)

        for existing_attempt in _pending_attempts(registration_ids):
            same_scope = existing_attempt.registration_ids() == registration_ids
            if existing_attempt.checkout_session_id:
                try:
                    stripe.api_key = secret_key
                    existing_session = stripe.checkout.Session.retrieve(
                        existing_attempt.checkout_session_id
                    )
                except stripe.StripeError as exc:
                    logger.exception("Could not retrieve an existing Stripe Checkout session.")
                    raise ValidationError(
                        "Le paiement est déjà en cours. Réessaie dans quelques instants."
                    ) from exc
                if existing_session.status == "open" and not same_scope:
                    _replace_session(existing_attempt)
                    continue
                if existing_session.status == "open" and existing_session.url:
                    same_conversion = (
                        existing_attempt.amount == amount
                        and existing_attempt.currency.lower() == "tnd"
                        and existing_attempt.charge_amount == charge_amount
                        and existing_attempt.charge_currency.lower() == currency
                        and existing_attempt.exchange_rate == exchange_rate
                    )
                    if not same_conversion:
                        raise ValidationError(
                            "Une session Stripe active utilise un ancien montant ou taux. Termine-la ou attends son expiration avant de réessayer."
                        )
                    return existing_attempt, existing_session.url
                if (
                    existing_session.status == "complete"
                    and existing_session.payment_status == "paid"
                ):
                    processed_attempt, _processed = (
                        reconcile_completed_checkout_session(
                            existing_attempt,
                            existing_session,
                        )
                    )
                    if processed_attempt.status == PaymentAttempt.STATUS_PAID:
                        return processed_attempt, None
                    raise ValidationError(
                        "Stripe a confirmé un paiement qui nécessite une vérification. Contacte l’équipe avant de réessayer."
                    )
                if existing_session.status != "expired":
                    raise ValidationError(
                        "Le paiement est en cours de vérification. Attends avant de réessayer."
                    )
                existing_attempt.status = PaymentAttempt.STATUS_EXPIRED
                existing_attempt.failure_code = "checkout_expired"
                existing_attempt.save(
                    update_fields=("status", "failure_code", "updated_at")
                )
                _flag_repeated_payment_failures(existing_attempt)
            elif existing_attempt.created_at >= timezone.now() - timedelta(minutes=2):
                raise ValidationError(
                    "La création du paiement est en cours. Réessaie dans quelques instants."
                )
            else:
                existing_attempt.status = PaymentAttempt.STATUS_FAILED
                existing_attempt.failure_code = "checkout_initialization_timeout"
                existing_attempt.save(
                    update_fields=("status", "failure_code", "updated_at")
                )

        attempt = PaymentAttempt.objects.create(
            registration=registration,
            amount=amount,
            currency="tnd",
            charge_amount=charge_amount,
            charge_currency=currency,
            exchange_rate=exchange_rate,
        )
        if is_group:
            attempt.group_registrations.set(registration_ids)

    try:
        stripe.api_key = secret_key
        session = stripe.checkout.Session.create(
            mode="payment",
            line_items=[
                {
                    "price_data": {
                        "currency": currency,
                        "product_data": {
                            "name": (
                                f"{len(tickets)} billets FannFlow — {registration.group_name}"
                                if is_group
                                else f"Billet FannFlow — Événement {registration.event_id}"
                            ),
                            "description": (
                                f"Prix d’origine : {amount} TND. "
                                f"Taux de conversion : 1 TND = {exchange_rate} USD."
                            ),
                        },
                        "unit_amount": _minor_amount(charge_amount, currency),
                    },
                    "quantity": 1,
                }
            ],
            metadata={
                "payment_attempt_id": str(attempt.pk),
            },
            payment_intent_data={
                "metadata": {
                    "payment_attempt_id": str(attempt.pk),
                }
            },
            success_url=success_url,
            cancel_url=cancel_url,
            idempotency_key=f"fannflow-payment-{attempt.pk}",
        )
    except stripe.StripeError as exc:
        attempt.status = PaymentAttempt.STATUS_FAILED
        attempt.failure_code = type(exc).__name__[:80]
        attempt.save(update_fields=("status", "failure_code", "updated_at"))
        _flag_repeated_payment_failures(attempt)
        logger.exception("Stripe test Checkout session creation failed.")
        raise ValidationError(
            "Stripe n’a pas pu démarrer le paiement de test. Réessaie plus tard."
        ) from exc

    if not session.id or not session.url:
        attempt.status = PaymentAttempt.STATUS_FAILED
        attempt.failure_code = "missing_checkout_url"
        attempt.save(update_fields=("status", "failure_code", "updated_at"))
        raise ValidationError(
            "Stripe n’a pas renvoyé de lien de paiement valide."
        )

    attempt.checkout_session_id = session.id
    attempt.save(update_fields=("checkout_session_id", "updated_at"))
    return attempt, session.url


def _send_ticket_confirmation_email(*registration_ids):
    from .notifications import send_ticket_confirmation_email

    try:
        send_ticket_confirmation_email(*registration_ids)
    except (OSError, smtplib.SMTPException):
        logger.exception(
            "Could not send the ticket confirmation email for registration %s.",
            registration_ids[0],
        )


def reconcile_completed_checkout_session(attempt, session=None):
    if not attempt.checkout_session_id:
        return attempt, False

    if session is None:
        if not settings.STRIPE_SECRET_KEY.startswith("sk_test_"):
            raise ValidationError(
                "La vérification du paiement nécessite une clé Stripe de test."
            )
        stripe.api_key = settings.STRIPE_SECRET_KEY
        try:
            session = stripe.checkout.Session.retrieve(
                attempt.checkout_session_id
            )
        except stripe.StripeError as exc:
            logger.exception("Could not retrieve a Stripe Checkout session.")
            raise ValidationError(
                "Stripe ne peut pas vérifier le paiement pour le moment."
            ) from exc

    session_id = session.get("id")
    metadata = session.get("metadata") or {}
    if (
        session_id != attempt.checkout_session_id
        or session.get("mode") != "payment"
        or metadata.get("payment_attempt_id") != str(attempt.pk)
        or session.get("status") != "complete"
        or session.get("payment_status") != "paid"
    ):
        return attempt, False

    session_data = {
        key: session.get(key)
        for key in (
            "id",
            "metadata",
            "livemode",
            "amount_total",
            "currency",
            "payment_status",
            "payment_intent",
        )
    }
    return process_stripe_webhook_event(
        {
            "id": f"fannflow_reconcile_{session_id}",
            "type": "checkout.session.completed",
            "data": {"object": session_data},
        }
    )


@transaction.atomic
def process_stripe_webhook_event(event):
    event_id = event.get("id")
    event_type = event.get("type")
    stripe_object = (event.get("data") or {}).get("object") or {}
    relevant_types = {
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
        "checkout.session.async_payment_failed",
        "checkout.session.expired",
        "payment_intent.payment_failed",
    }
    if event_type not in relevant_types:
        return None, False
    if not event_id or not stripe_object.get("id"):
        raise ValidationError("L’événement Stripe ne contient pas les identifiants requis.")

    metadata = stripe_object.get("metadata") or {}
    attempt_id = metadata.get("payment_attempt_id")
    attempts = PaymentAttempt.objects.select_for_update()
    if event_type == "payment_intent.payment_failed":
        attempt = None
    else:
        attempt = attempts.filter(
            checkout_session_id=stripe_object["id"]
        ).first()
    if (
        attempt is None
        and attempt_id
        and str(attempt_id).isdecimal()
        and event_type == "payment_intent.payment_failed"
    ):
        attempt = attempts.filter(pk=int(attempt_id)).first()
    if attempt is None or not attempt.checkout_session_id:
        raise ValidationError("Aucune tentative locale ne correspond à cette session Stripe.")

    try:
        with transaction.atomic():
            webhook_event = StripeWebhookEvent.objects.create(
                event_id=event_id,
                event_type=event_type,
                payment_attempt=attempt,
            )
    except IntegrityError:
        return attempt, False

    registrations = list(
        Registration.objects.select_for_update()
        .filter(pk__in=attempt.registration_ids())
        .order_by("pk")
    )
    if event_type in (
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
    ):
        actual_amount = stripe_object.get("amount_total")
        current_amount = sum(
            Ticket.objects.select_for_update()
            .filter(registration__in=registrations)
            .values_list("price", flat=True),
            Decimal("0.00"),
        )
        expected_amount = None
        if (
            attempt.charge_amount is not None
            and attempt.charge_currency.lower() == "usd"
        ):
            expected_amount = _minor_amount(
                attempt.charge_amount,
                attempt.charge_currency,
            )
        current_conversion_valid = True
        try:
            current_charge_amount, _current_rate = convert_tnd_to_usd(
                current_amount,
                attempt.exchange_rate,
            )
        except ValidationError:
            current_charge_amount = Decimal("0.00")
            current_conversion_valid = False
        actual_currency = (stripe_object.get("currency") or "").lower()
        invalid_payment = (
            stripe_object.get("livemode") is not False
            or attempt.currency.lower() != "tnd"
            or attempt.charge_currency.lower() != "usd"
            or expected_amount is None
            or not current_conversion_valid
            or actual_amount != expected_amount
            or expected_amount
            != _minor_amount(current_charge_amount, attempt.charge_currency)
            or actual_currency != attempt.charge_currency.lower()
        )
        if invalid_payment:
            attempt.status = PaymentAttempt.STATUS_REVIEW
            attempt.anomaly_score = 100
            attempt.review_status = PaymentAttempt.REVIEW_OPEN
            attempt.anomaly_reasons = [
                "Le mode, le montant ou la devise du paiement Stripe ne correspond pas à la session de test attendue."
            ]
            attempt.save(
                update_fields=(
                    "status",
                    "anomaly_score",
                    "review_status",
                    "anomaly_reasons",
                    "updated_at",
                )
            )
        elif stripe_object.get("payment_status") == "paid":
            if (
                attempt.status == PaymentAttempt.STATUS_PAID
                and all(
                    item.payment_status == Registration.PAYMENT_PAID
                    for item in registrations
                )
            ):
                pass
            elif any(
                item.status
                not in (Registration.STATUS_PENDING, Registration.STATUS_OFFERED)
                or item.payment_status != Registration.PAYMENT_PENDING
                for item in registrations
            ):
                attempt.status = PaymentAttempt.STATUS_REVIEW
                attempt.anomaly_score = 100
                attempt.review_status = PaymentAttempt.REVIEW_OPEN
                attempt.anomaly_reasons = [
                    "Le paiement a été confirmé alors que l’inscription n’est plus en attente; vérification humaine nécessaire."
                ]
                attempt.save(
                    update_fields=(
                        "status",
                        "anomaly_score",
                        "review_status",
                        "anomaly_reasons",
                        "updated_at",
                    )
                )
            else:
                attempt.status = PaymentAttempt.STATUS_PAID
                attempt.payment_intent_id = str(
                    stripe_object.get("payment_intent") or ""
                )
                attempt.save(
                    update_fields=(
                        "status",
                        "payment_intent_id",
                        "updated_at",
                    )
                )
                for item in registrations:
                    item.status = Registration.STATUS_CONFIRMED
                    item.payment_status = Registration.PAYMENT_PAID
                    item.waitlist_offer_expires_at = None
                    item.save(
                        update_fields=(
                            "status",
                            "payment_status",
                            "waitlist_offer_expires_at",
                        )
                    )
                    sync_registration_tickets(item)
                paid_ids = [item.pk for item in registrations]
                transaction.on_commit(
                    lambda: _send_ticket_confirmation_email(*paid_ids)
                )
    elif event_type == "checkout.session.async_payment_failed":
        attempt.status = PaymentAttempt.STATUS_FAILED
        attempt.failure_code = "async_payment_failed"
        attempt.save(update_fields=("status", "failure_code", "updated_at"))
        _flag_repeated_payment_failures(attempt)
    elif (
        event_type == "checkout.session.expired"
        and attempt.failure_code == REPLACED_CODE
    ):
        pass  # Fermée volontairement : ni échec, ni anomalie.
    elif event_type == "checkout.session.expired":
        attempt.status = PaymentAttempt.STATUS_EXPIRED
        attempt.failure_code = "checkout_expired"
        attempt.save(update_fields=("status", "failure_code", "updated_at"))
        _flag_repeated_payment_failures(attempt)
    elif event_type == "payment_intent.payment_failed":
        if attempt.status == PaymentAttempt.STATUS_PENDING:
            recent_failures = StripeWebhookEvent.objects.filter(
                payment_attempt=attempt,
                event_type="payment_intent.payment_failed",
                received_at__gte=timezone.now() - timedelta(minutes=15),
            ).count()
            attempt.payment_intent_id = stripe_object["id"]
            last_error = stripe_object.get("last_payment_error") or {}
            attempt.failure_code = str(last_error.get("code") or "payment_failed")[:80]
            if recent_failures >= 2:
                attempt.anomaly_score = max(attempt.anomaly_score, 60)
                attempt.review_status = PaymentAttempt.REVIEW_OPEN
                attempt.anomaly_reasons = list(dict.fromkeys([
                    *attempt.anomaly_reasons,
                    "Plusieurs échecs de paiement Stripe ont été détectés en 15 minutes.",
                ]))
            attempt.save(
                update_fields=(
                    "payment_intent_id",
                    "failure_code",
                    "anomaly_score",
                    "review_status",
                    "anomaly_reasons",
                    "updated_at",
                )
            )

    webhook_event.processed_at = timezone.now()
    webhook_event.save(update_fields=("processed_at",))
    return attempt, True
