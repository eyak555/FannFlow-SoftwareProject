"""Accès à l'IA pour le module Communication & Media.

Le module réutilise la configuration IA déjà prévue par FannFlow (API
compatible OpenAI), lue dans les réglages puis dans l'environnement :

    FANNFLOW_AI_EVENT_ARCHITECT_API_URL   adresse complète « /chat/completions »
    FANNFLOW_AI_EVENT_ARCHITECT_API_KEY   clé (jamais enregistrée ni affichée)
    FANNFLOW_AI_EVENT_ARCHITECT_MODEL     nom du modèle
    FANNFLOW_AI_BACKUP_MODEL              facultatif : modèles de secours, séparés
                                          par des virgules, essayés si le premier
                                          est saturé ou trop lent

``ask_json`` ne lève jamais d'erreur : sans clé, sans Internet ou si la
réponse est illisible, elle renvoie ``None`` et l'appelant utilise ses règles
locales. Une démonstration fonctionne donc toujours.
"""

import http.client
import json
import logging
import os
import time
import urllib.error
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

TIMEOUT = 15  # secondes : au-delà, on préfère le résultat local
MAX_RESPONSE = 200_000  # octets


def _setting(name, default=""):
    return getattr(settings, name, "") or os.environ.get(f"FANNFLOW_{name}", "") or default


def is_configured():
    url = _setting("AI_EVENT_ARCHITECT_API_URL")
    return url.startswith(("https://", "http://")) and bool(_setting("AI_EVENT_ARCHITECT_API_KEY"))


class _Busy(Exception):
    """Service saturé, trop lent ou réponse illisible : un autre modèle peut répondre."""


def ask_json(instructions, data, timeout=TIMEOUT):
    """Envoie des consignes et des données ; renvoie un dict, ou None."""
    if not is_configured():
        return None
    models = [_setting("AI_EVENT_ARCHITECT_MODEL", "gpt-4o-mini"), *_setting("AI_BACKUP_MODEL").split(",")]
    deadline = time.monotonic() + 2 * timeout  # au total, quel que soit le nombre de modèles
    for model in dict.fromkeys(name.strip() for name in models if name.strip()):
        left = deadline - time.monotonic()
        if left < 1:
            break
        try:
            return _ask(model, instructions, data, min(timeout, left))
        except _Busy:
            continue
    return None


def _ask(model, instructions, data, timeout):
    body = json.dumps({
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
        ],
    }).encode("utf-8")
    request = urllib.request.Request(
        _setting("AI_EVENT_ARCHITECT_API_URL"),
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {_setting('AI_EVENT_ARCHITECT_API_KEY')}",
            # Certains fournisseurs refusent l'agent par défaut de urllib.
            "User-Agent": "FannFlow/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            answer = json.loads(response.read(MAX_RESPONSE))
        result = json.loads(answer["choices"][0]["message"]["content"])
    except TimeoutError:
        logger.warning("IA trop lente (%s).", model)
        raise _Busy from None
    except urllib.error.HTTPError as error:
        logger.warning("Réponse IA indisponible (%s : erreur %s).", model, error.code)
        if error.code == 429 or error.code >= 500:
            raise _Busy from None
        return None
    except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError) as error:
        # Le type suffit au diagnostic : le détail pourrait contenir des données.
        logger.warning("Réponse IA indisponible (%s : %s).", model, type(error).__name__)
        raise _Busy from None
    if not isinstance(result, dict):
        raise _Busy
    return result
