import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings


class AIEventArchitectError(Exception):
    pass


class AIEventArchitectService:
    def __init__(self, *, api_url=None, api_key=None, model=None, timeout=None):
        self.api_url = api_url or settings.AI_EVENT_ARCHITECT_API_URL
        self.api_key = api_key or settings.AI_EVENT_ARCHITECT_API_KEY
        self.model = model or settings.AI_EVENT_ARCHITECT_MODEL
        self.timeout = timeout or settings.AI_EVENT_ARCHITECT_TIMEOUT

    def generate(self, idea, *, historical_context=None):
        if not self.api_url:
            raise AIEventArchitectError(
                "Le fournisseur IA n’est pas configuré. "
                "Définissez FANNFLOW_AI_EVENT_ARCHITECT_API_URL."
            )

        system_prompt = (
            "Tu es un architecte d’événements culturel. Produis uniquement un objet "
            "JSON valide en français. Ne fabrique aucun fait historique. Utilise "
            "seulement les informations de la demande et les exemples fournis."
        )
        user_prompt = json.dumps(
            {
                "request": idea,
                "authorized_reference_events": historical_context or [],
                "expected_schema": {
                    "title": "string",
                    "description": "string",
                    "event_type": "festival|concert|spectacle|exposition|conference|atelier|autre",
                    "category": "hackathon|music_festival|film_festival|conference|cultural|workshop|other",
                    "main_theme": "string",
                    "objectives": ["string"],
                    "target_audience": "string",
                    "expected_participants": "integer",
                    "duration_days": "integer",
                    "main_topics": ["string"],
                    "language_requirements": "string",
                    "location": "string",
                    "capacity": "integer",
                    "ticket_price": "number",
                    "suggested_structure": "string",
                    "activities": [
                        {
                            "title": "string",
                            "description": "string",
                            "activity_type": "string",
                            "day": "integer",
                            "duration_minutes": "integer",
                            "capacity": "integer",
                            "room": "string"
                        }
                    ],
                },
            },
            ensure_ascii=False,
        )

        payload = json.dumps(
            {
                "model": self.model,
                "temperature": 0.35,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        request = Request(
            self.api_url,
            data=payload,
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise AIEventArchitectError(
                f"Le fournisseur IA a refusé la demande ({exc.code})."
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise AIEventArchitectError(
                "Le fournisseur IA est indisponible pour le moment."
            ) from exc

        try:
            content = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AIEventArchitectError(
                "Réponse IA invalide : aucun contenu généré."
            ) from exc

        return self.parse_response(content)

    def parse_response(self, content):
        text = content.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        try:
            proposal = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AIEventArchitectError(
                "Réponse IA invalide : le JSON retourné est incorrect."
            ) from exc

        if not isinstance(proposal, dict):
            raise AIEventArchitectError(
                "Réponse IA invalide : une proposition JSON est attendue."
            )
        return self.normalize(proposal)

    @staticmethod
    def normalize(proposal):
        normalized = dict(proposal)
        normalized["title"] = str(normalized.get("title") or "Événement proposé")[:200]
        normalized["description"] = str(
            normalized.get("description")
            or "Proposition générée à partir de l’idée fournie."
        )
        event_types = {
            "festival", "concert", "spectacle", "exposition",
            "conference", "atelier", "autre",
        }
        categories = {
            "hackathon", "music_festival", "film_festival",
            "conference", "cultural", "workshop", "other",
        }
        normalized["event_type"] = (
            normalized.get("event_type")
            if normalized.get("event_type") in event_types
            else "autre"
        )
        normalized["category"] = (
            normalized.get("category")
            if normalized.get("category") in categories
            else "other"
        )
        normalized["main_theme"] = str(normalized.get("main_theme") or "")
        normalized["target_audience"] = str(
            normalized.get("target_audience") or "Grand public"
        )
        normalized["language_requirements"] = str(
            normalized.get("language_requirements") or "Français"
        )
        normalized["location"] = str(normalized.get("location") or "Tunis")
        normalized["suggested_structure"] = str(
            normalized.get("suggested_structure") or ""
        )

        for integer_field in ("expected_participants", "duration_days", "capacity"):
            try:
                value = int(normalized.get(integer_field) or 0)
            except (TypeError, ValueError):
                value = 0
            normalized[integer_field] = max(value, 1) if integer_field != "duration_days" else max(value, 1)

        try:
            normalized["ticket_price"] = float(normalized.get("ticket_price") or 0)
        except (TypeError, ValueError):
            normalized["ticket_price"] = 0.0
        normalized["ticket_price"] = max(normalized["ticket_price"], 0)

        for list_field in ("objectives", "main_topics"):
            value = normalized.get(list_field)
            normalized[list_field] = (
                [str(item) for item in value if str(item).strip()]
                if isinstance(value, list)
                else []
            )

        activities = normalized.get("activities")
        normalized["activities"] = activities if isinstance(activities, list) else []
        for activity in normalized["activities"]:
            if not isinstance(activity, dict):
                continue
            activity["title"] = str(activity.get("title") or "Activité proposée")[:200]
            activity["description"] = str(activity.get("description") or "")
            activity["activity_type"] = str(
                activity.get("activity_type") or "Session"
            )[:100]
            activity["room"] = str(activity.get("room") or "")[:150]
            for field in ("day", "duration_minutes", "capacity"):
                try:
                    activity[field] = max(int(activity.get(field) or 0), 0)
                except (TypeError, ValueError):
                    activity[field] = 0
        return normalized
