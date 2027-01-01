import hashlib
import hmac
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import Ticket, TicketScanAttempt

# Refus liés au code présenté lui-même : (score de priorité, explication).
_PRESENTED_CODE_SIGNALS = {
    "expired_code": (
        75,
        "Le code QR présenté avait expiré : capture d’écran ou photo probable.",
    ),
    "forged_code": (
        80,
        "La signature du code QR est invalide : il n’a pas été émis par FannFlow.",
    ),
    "identity_mismatch": (
        85,
        "Un billet PDF authentique a été présenté par une personne dont l’identité ne correspond pas.",
    ),
    "static_code": (
        55,
        "Un QR fixe a été présenté à la place du billet en direct.",
    ),
}


def _code_fingerprint(code):
    normalized_code = (code or "").strip().upper()
    return hmac.new(
        settings.SCAN_FINGERPRINT_KEY.encode("utf-8"),
        normalized_code.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def record_ticket_scan_attempt(
    code,
    outcome,
    reason,
    entry_point=None,
    operator=None,
    detail="",
):
    fingerprint = _code_fingerprint(code)
    ticket = Ticket.objects.select_related("registration").filter(
        code=(code or "").strip().upper()
    ).first()
    now = timezone.now()
    recent = TicketScanAttempt.objects.filter(
        code_fingerprint=fingerprint,
        created_at__gte=now - timedelta(minutes=10),
    )
    anomaly_score = 0
    anomaly_reasons = []

    if outcome == TicketScanAttempt.OUTCOME_REJECTED:
        if reason in _PRESENTED_CODE_SIGNALS:
            anomaly_score, default_detail = _PRESENTED_CODE_SIGNALS[reason]
            anomaly_reasons.append(detail or default_detail)
            repeated = recent.filter(reason=reason).count()
            if repeated:
                anomaly_score = min(anomaly_score + 15, 100)
                anomaly_reasons.append(
                    f"Même refus déjà constaté {repeated} fois en moins de 10 minutes."
                )
        elif reason == "ticket_already_inside":
            anomaly_score = 85
            anomaly_reasons.append(
                "Le même billet a été présenté alors qu’une visite est encore active."
            )
        elif recent.filter(
            outcome=TicketScanAttempt.OUTCOME_REJECTED,
        ).count() >= 2:
            anomaly_score = 60
            anomaly_reasons.append(
                "Plusieurs scans refusés du même code ont été détectés en moins de 10 minutes."
            )
    elif reason != "exit_accepted" and ticket and recent.filter(
        ticket=ticket,
        outcome=TicketScanAttempt.OUTCOME_ACCEPTED,
        created_at__gte=now - timedelta(minutes=5),
    ).exclude(reason="exit_accepted").count() >= 3:
        anomaly_score = 55
        anomaly_reasons.append(
            "Le même billet a été accepté plusieurs fois en quelques minutes; vérification humaine recommandée."
        )

    return TicketScanAttempt.objects.create(
        ticket=ticket,
        event_id=ticket.registration.event_id if ticket else None,
        entry_point=entry_point,
        operator=operator,
        code_fingerprint=fingerprint,
        outcome=outcome,
        reason=reason[:40],
        anomaly_score=anomaly_score,
        anomaly_reasons=anomaly_reasons,
    )
