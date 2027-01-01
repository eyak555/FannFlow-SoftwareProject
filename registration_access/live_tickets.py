"""Billet vivant : un code QR signé qui se renouvelle toutes les 15 secondes.

Le QR ne contient plus le simple numéro du billet (facile à deviner ou à
photographier) mais un jeton « FL.<billet>.<période>.<signature> ». La signature
utilise la clé secrète du serveur : personne ne peut fabriquer un code, et une
capture d'écran devient inutilisable après quelques secondes.
"""

import base64
import time

from django.core.exceptions import ValidationError
from django.utils.crypto import constant_time_compare, salted_hmac

from .models import Ticket

TOKEN_PREFIX = "FL"
# QR fixe et signé du PDF : utilisable sans connexion, avec une pièce d'identité.
PDF_PREFIX = "FP"
STEP_SECONDS = 15
# Tolérance après le renouvellement : temps de présenter le téléphone.
GRACE_SECONDS = 5
_SALT = "registration_access.live_ticket"
_PDF_SALT = "registration_access.pdf_ticket"
# Codes confiés d'avance à la page ouverte, si le réseau coupe à l'entrée.
RESERVE_STEPS = 20


def _signature(ticket_id, step):
    digest = salted_hmac(_SALT, f"{ticket_id}:{step}", algorithm="sha256").digest()
    return base64.b32encode(digest[:10]).decode("ascii")


def create_live_token(ticket, now=None):
    now = time.time() if now is None else now
    step = int(now // STEP_SECONDS)
    return f"{TOKEN_PREFIX}.{ticket.pk}.{step}.{_signature(ticket.pk, step)}"


def create_reserve_tokens(ticket):
    """Le code courant et les suivants : environ cinq minutes d'autonomie."""
    now = time.time()
    return [
        create_live_token(ticket, now=now + index * STEP_SECONDS)
        for index in range(RESERVE_STEPS)
    ]


def _pdf_signature(ticket_id):
    digest = salted_hmac(_PDF_SALT, str(ticket_id), algorithm="sha256").digest()
    return base64.b32encode(digest[:10]).decode("ascii")


def create_pdf_token(ticket):
    return f"{PDF_PREFIX}.{ticket.pk}.{_pdf_signature(ticket.pk)}"


def is_pdf_token(value):
    return (value or "").strip().upper().startswith(f"{PDF_PREFIX}.")


def read_pdf_token(value):
    """Renvoie le code du billet PDF, ou lève PresentedCodeError."""
    parts = (value or "").strip().upper().split(".")
    if (
        len(parts) == 3
        and parts[1].isascii()
        and parts[1].isdigit()
        and len(parts[1]) <= 18
        and constant_time_compare(parts[2], _pdf_signature(int(parts[1])))
    ):
        ticket_code = (
            Ticket.objects.filter(pk=int(parts[1])).values_list("code", flat=True).first()
        )
        if ticket_code:
            return ticket_code
    raise PresentedCodeError(
        "Ce billet PDF n’a pas été émis par FannFlow.",
        code="forged_code",
    )


def seconds_until_renewal(now=None):
    now = time.time() if now is None else now
    return round(STEP_SECONDS - (now % STEP_SECONDS), 2)


def is_live_token(value):
    return (value or "").strip().upper().startswith(f"{TOKEN_PREFIX}.")


class PresentedCodeError(ValidationError):
    """Refus d'un code, avec le billet concerné quand il est authentifié."""

    def __init__(self, message, code, ticket_code="", detail=""):
        super().__init__(message, code=code)
        self.ticket_code = ticket_code
        self.detail = detail


def read_live_token(value, now=None):
    """Renvoie le code du billet, ou lève PresentedCodeError."""
    now = time.time() if now is None else now
    invalid = PresentedCodeError(
        "Ce code QR n’a pas été émis par FannFlow.",
        code="forged_code",
    )
    parts = (value or "").strip().upper().split(".")
    if len(parts) != 4 or parts[0] != TOKEN_PREFIX:
        raise invalid
    _, ticket_id, step, signature = parts
    if not (
        ticket_id.isascii()
        and ticket_id.isdigit()
        and step.isascii()
        and step.isdigit()
        and len(ticket_id) <= 18
        and len(step) <= 12
    ):
        raise invalid
    if not constant_time_compare(signature, _signature(int(ticket_id), int(step))):
        raise invalid

    ticket_code = (
        Ticket.objects.filter(pk=int(ticket_id)).values_list("code", flat=True).first()
    )
    if ticket_code is None:
        raise invalid

    expired_since = now - (int(step) + 1) * STEP_SECONDS
    if expired_since > GRACE_SECONDS:
        age = format_age(expired_since)
        raise PresentedCodeError(
            f"Ce code a expiré il y a {age}. "
            "Demandez au participant d’ouvrir son billet en direct dans FannFlow.",
            code="expired_code",
            ticket_code=ticket_code,
            detail=f"Le code QR présenté avait expiré depuis {age} : capture d’écran ou photo probable.",
        )
    return ticket_code


def format_age(seconds):
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    if seconds < 86400:
        return f"{seconds // 3600} h"
    return f"{seconds // 86400} j"


def resolve_presented_code(value, from_camera=False, identity_checked=False):
    """Traduit ce qui est présenté à la porte en code billet.

    Le QR vivant suffit. Le QR du PDF et le numéro FF-… saisi à la main
    peuvent être copiés : ils demandent un contrôle de l'identité.
    """
    value = (value or "").strip()
    if is_live_token(value):
        return read_live_token(value)
    if is_pdf_token(value):
        value = read_pdf_token(value)
    elif from_camera:
        raise PresentedCodeError(
            "Ce QR n’est pas un billet FannFlow. "
            "Demandez le billet en direct ou le billet PDF.",
            code="static_code",
        )
    if not identity_checked:
        raise PresentedCodeError(
            "Pour un numéro ou un billet PDF, vérifiez d’abord l’identité du "
            "participant puis cochez la case correspondante.",
            code="identity_required",
        )
    return value.upper()
