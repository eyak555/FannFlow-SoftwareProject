import json
import logging
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from openai import OpenAI

from .models import PaymentAttempt, TicketScanAttempt

logger = logging.getLogger(__name__)

RISK_ANALYSIS_INSTRUCTIONS = """
Tu aides les administrateurs de FannFlow à trier des signaux de risque.
Évalue uniquement les données pseudonymisées et agrégées fournies. Un signal n'est
pas une preuve de fraude. N'identifie pas une personne, n'invente pas de faits et
ne recommande jamais de bloquer ou de refuser un participant ou un paiement.
Le score représente une priorité de vérification, pas une probabilité de fraude.
Explique les facteurs observés et les limites de l'évaluation sans inventer de faits.
La décision finale appartient toujours à un administrateur humain.
"""

_MAX_SUMMARY_LENGTH = 500
_ASSESSMENT_TOOL = {
    "type": "function",
    "function": {
        "name": "submit_risk_assessment",
        "description": "Retourne un score de priorité et une explication factuelle.",
        "parameters": {
            "type": "object",
            "properties": {
                "score": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 100,
                    "description": "Priorité de vérification, pas une probabilité.",
                },
                "summary": {
                    "type": "string",
                    "maxLength": _MAX_SUMMARY_LENGTH,
                    "description": "Explication factuelle en français.",
                },
            },
            "required": ["score", "summary"],
            "additionalProperties": False,
        },
    },
}


def _scan_context(alert):
    recent_attempts = TicketScanAttempt.objects.filter(
        code_fingerprint=alert.code_fingerprint,
        created_at__gte=timezone.now() - timedelta(minutes=10),
    )
    return {
        "signal_type": "ticket_scan",
        "outcome": alert.outcome,
        "reason_code": alert.reason,
        "rule_score": alert.anomaly_score,
        "rule_signals": alert.anomaly_reasons,
        "related_scan_attempts_last_10m": recent_attempts.count(),
        "rejected_scan_attempts_last_10m": recent_attempts.filter(
            outcome=TicketScanAttempt.OUTCOME_REJECTED,
        ).count(),
    }


def _payment_context(alert):
    recent_failures = PaymentAttempt.objects.filter(
        registration_id=alert.registration_id,
        status__in=(
            PaymentAttempt.STATUS_FAILED,
            PaymentAttempt.STATUS_EXPIRED,
        ),
        created_at__gte=timezone.now() - timedelta(minutes=15),
    )
    return {
        "signal_type": "payment",
        "payment_state": alert.status,
        "rule_score": alert.anomaly_score,
        "rule_signals": alert.anomaly_reasons,
        "failed_or_expired_attempts_last_15m": recent_failures.count(),
    }


def _validated_assessment(content):
    if not isinstance(content, str) or not content.strip():
        raise ValidationError("L’analyse IA n’a renvoyé aucun résultat exploitable.")

    try:
        result = json.loads(content)
    except json.JSONDecodeError as error:
        raise ValidationError(
            "L’analyse IA a renvoyé un format invalide. Réessaie ou vérifie l’alerte manuellement."
        ) from error

    if not isinstance(result, dict):
        raise ValidationError("L’analyse IA a renvoyé un résultat invalide.")

    score = result.get("score")
    summary = result.get("summary")
    if (
        isinstance(score, bool)
        or not isinstance(score, int)
        or not 0 <= score <= 100
        or not isinstance(summary, str)
        or not summary.strip()
        or len(summary.strip()) > _MAX_SUMMARY_LENGTH
    ):
        raise ValidationError(
            "L’analyse IA n’a pas respecté le format attendu. Réessaie ou vérifie l’alerte manuellement."
        )

    return {
        "score": score,
        "summary": summary.strip(),
    }


def _assessment_content(response):
    if not response.choices:
        return None, None

    choice = response.choices[0]
    message = choice.message
    for tool_call in getattr(message, "tool_calls", None) or []:
        if tool_call.function.name == "submit_risk_assessment":
            return tool_call.function.arguments, choice.finish_reason

    return message.content, choice.finish_reason


def analyze_risk_alert(source, alert):
    if not settings.OPENROUTER_API_KEY:
        raise ValidationError(
            "Configure OPENROUTER_API_KEY pour analyser les alertes avec l’IA."
        )
    if not settings.OPENROUTER_MODEL.endswith(":free"):
        raise ValidationError(
            "Pour éviter toute facturation, le modèle doit se terminer par « :free »."
        )

    if source == "scan" and isinstance(alert, TicketScanAttempt):
        context = _scan_context(alert)
    elif source == "payment" and isinstance(alert, PaymentAttempt):
        context = _payment_context(alert)
    else:
        raise ValidationError("Ce type d’alerte ne peut pas être analysé.")

    client = OpenAI(
        api_key=settings.OPENROUTER_API_KEY,
        base_url=settings.OPENROUTER_BASE_URL,
        timeout=15.0,
        max_retries=1,
    )
    messages = [
        {"role": "system", "content": RISK_ANALYSIS_INSTRUCTIONS},
        {
            "role": "user",
            "content": json.dumps(context, ensure_ascii=False),
        },
    ]
    for attempt in range(1, 3):
        response = client.chat.completions.create(
            model=settings.OPENROUTER_MODEL,
            messages=messages,
            tools=[_ASSESSMENT_TOOL],
            tool_choice={
                "type": "function",
                "function": {"name": "submit_risk_assessment"},
            },
            extra_body={"reasoning": {"effort": "low"}},
            max_tokens=1536,
        )
        content, finish_reason = _assessment_content(response)
        try:
            return _validated_assessment(content)
        except ValidationError:
            logger.warning(
                "OpenRouter returned no usable risk assessment "
                "(model=%s, attempt=%s, finish_reason=%s, content_present=%s).",
                settings.OPENROUTER_MODEL,
                attempt,
                finish_reason,
                bool(content.strip()) if isinstance(content, str) else False,
            )
            if attempt == 2:
                raise
