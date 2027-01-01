from django.conf import settings
from django.core.exceptions import ValidationError
from openai import OpenAI

ASSISTANT_QUESTIONS = {
    "registration": "Quelles sont les étapes générales pour demander une inscription ?",
    "pending": "Pourquoi une inscription ou un billet peut-il rester en attente ?",
    "payment": "Comment fonctionne le paiement avec Stripe ?",
    "qr": "Quand le QR code d’un billet est-il disponible et comment fonctionne la sortie ?",
    "waitlist": "Comment fonctionne la liste d’attente et le délai de 24 heures ?",
}

ASSISTANT_INSTRUCTIONS = """
Tu es l’assistant d’aide de FannFlow pour les inscriptions, les billets et les paiements.
Réponds en français, clairement et brièvement, uniquement à partir des informations
ci-dessous. N’invente jamais le statut d’une inscription ou d’un paiement. Tu ne peux
pas consulter les comptes, billets, QR codes ni paiements individuels. Ne demande
jamais de nom, adresse e-mail, numéro de billet, numéro de carte ou cryptogramme.
Pour une question sur un dossier personnel, invite l’utilisateur à consulter son espace
ou à contacter l’équipe. N’affirme jamais qu’un paiement est encaissé tant que Stripe
ne l’a pas confirmé. N’évoque pas les détails de l’environnement de démonstration
dans une explication générale ; si l’utilisateur demande directement si un débit réel
sera effectué, précise clairement qu’aucun débit réel n’a lieu dans cette démonstration.

Informations vérifiées :
- Une demande d’inscription apparaît comme en attente jusqu’à sa confirmation.
- Un billet payant devient disponible seulement après confirmation du paiement.
- Le paiement est hébergé par Stripe Checkout; FannFlow ne collecte pas les données
  de carte dans ses formulaires.
- Dans cette démonstration, Stripe Checkout ne débite pas de paiement réel.
- Le QR code s’affiche lorsque le billet est valide et qu’aucune visite n’est active.
- Après une sortie enregistrée, une nouvelle entrée peut être créée avec le même billet.
- Quand l’événement est complet, le participant peut rejoindre la liste d’attente.
- Une proposition de place expire après 24 heures si elle n’est pas acceptée.
"""


def answer_registration_question(topic):
    question = ASSISTANT_QUESTIONS.get(topic)
    if question is None:
        raise ValidationError("Choisis un sujet d’aide disponible.")

    if not settings.OPENROUTER_API_KEY:
        raise ValidationError(
            "L’assistant OpenRouter nécessite OPENROUTER_API_KEY dans le fichier .env."
        )
    if not settings.OPENROUTER_MODEL.endswith(":free"):
        raise ValidationError(
            "Pour éviter toute facturation, le modèle doit se terminer par « :free »."
        )

    client = OpenAI(
        api_key=settings.OPENROUTER_API_KEY,
        base_url=settings.OPENROUTER_BASE_URL,
        timeout=15.0,
        max_retries=1,
    )
    response = client.chat.completions.create(
        model=settings.OPENROUTER_MODEL,
        messages=[
            {"role": "system", "content": ASSISTANT_INSTRUCTIONS},
            {"role": "user", "content": question},
        ],
        extra_body={"reasoning": {"effort": "low"}},
        max_tokens=1536,
    )
    content = response.choices[0].message.content
    answer = content.strip() if isinstance(content, str) else ""
    if not answer:
        raise ValidationError(
            "L’assistant n’a pas généré de réponse. Réessaie avec une question générale."
        )
    return answer
