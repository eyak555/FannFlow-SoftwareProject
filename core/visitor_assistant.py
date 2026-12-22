import re
import unicodedata
from datetime import datetime, time, timedelta

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from events_program.models import Event


LANGUAGES = {"auto", "fr", "en", "tn"}
MAX_QUESTION_LENGTH = 500
MAX_RESULTS = 6

DATE_TERMS = {
    "aujourdhui": (
        "aujourd hui",
        "aujourdhui",
        "today",
        "lyoum",
        "اليوم",
    ),
    "week-end": (
        "week end",
        "weekend",
        "ce week end",
        "this weekend",
        "الويكاند",
    ),
    "semaine": (
        "cette semaine",
        "semaine",
        "this week",
        "week",
        "jema3a",
        "jem3a",
        "الأسبوع",
        "الاسبوع",
    ),
    "mois": (
        "ce mois",
        "ce mois ci",
        "mois",
        "this month",
        "current month",
        "month",
        "chhar",
        "chahr",
        "الشهر",
    ),
}

CATEGORY_TERMS = {
    Event.Category.HACKATHON: ("hackathon",),
    Event.Category.MUSIC: (
        "musique",
        "music",
        "concert",
        "muzika",
        "موسيقى",
        "حفلة",
    ),
    Event.Category.CINEMA: (
        "cinema",
        "film",
        "cinéma",
        "سينما",
    ),
    Event.Category.CONFERENCE: (
        "conference",
        "conférence",
        "colloque",
        "ندوة",
    ),
    Event.Category.CULTURAL: (
        "culture",
        "culturel",
        "cultural",
        "ثقافي",
    ),
    Event.Category.WORKSHOP: (
        "atelier",
        "workshop",
        "formation",
        "wara",
        "ورشة",
    ),
}

STATUS_TERMS = {
    "upcoming": (
        "a venir",
        "prochain",
        "prochains",
        "upcoming",
        "next events",
        "jeyin",
        "المقبلة",
    ),
    "ongoing": (
        "en cours",
        "ongoing",
        "currently happening",
        "tawa",
        "توا",
    ),
    "completed": (
        "termines",
        "passés",
        "past events",
        "completed",
        "وفاو",
    ),
}

RESPONSES = {
    "fr": {
        "found": "J’ai trouvé {count} événement{plural} publié{plural}.",
        "empty": "Je n’ai trouvé aucun événement publié avec ces critères.",
        "help": (
            "Je peux chercher les événements publiés par période, catégorie ou "
            "lieu. Par exemple : « les événements de ce mois »."
        ),
        "catalogue": "Voir tous les résultats filtrés",
    },
    "en": {
        "found": "I found {count} published event{plural}.",
        "empty": "I couldn’t find any published events matching those filters.",
        "help": (
            "I can find published events by date, category, or location. "
            "For example: “events this month”."
        ),
        "catalogue": "View all filtered results",
    },
    "tn": {
        "found": "لقيت {count} تظاهرة منشورة.",
        "empty": "ما لقيتش تظاهرات منشورة توافق البحث هذا.",
        "help": (
            "نجم نلوّج على التظاهرات المنشورة حسب الوقت، الصنف ولا البلاصة. "
            "مثال: «التظاهرات متاع الشهر هذا»."
        ),
        "catalogue": "شوف النتائج الكل",
    },
}

def _normalize(value):
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(
        character
        for character in decomposed
        if not unicodedata.combining(character)
    )
    plain = re.sub(r"['’`-]", " ", plain)
    return re.sub(r"\s+", " ", plain).strip()


def _has_term(text, terms):
    for term in terms:
        normalized_term = _normalize(term)
        if any("\u0600" <= character <= "\u06ff" for character in normalized_term):
            if normalized_term in text:
                return True
        elif re.search(
            rf"(?<![a-z0-9]){re.escape(normalized_term)}(?![a-z0-9])",
            text,
        ):
            return True
    return False


def _detect_language(question):
    if any("\u0600" <= character <= "\u06ff" for character in question):
        return "tn"
    normalized = _normalize(question)
    if _has_term(
        normalized,
        ("chneya", "famma", "nheb", "a7sen", "chhar", "events", "event"),
    ):
        return "tn" if _has_term(normalized, ("chneya", "famma", "nheb", "a7sen", "chhar")) else "en"
    if _has_term(normalized, ("what", "which", "show", "list", "find", "month")):
        return "en"
    return "fr"


def _query_filters(question, language):
    normalized = _normalize(question)
    date_filter = next(
        (
            period
            for period in ("aujourdhui", "week-end", "semaine", "mois")
            if _has_term(normalized, DATE_TERMS[period])
        ),
        "",
    )
    category_filter = next(
        (
            category
            for category, terms in CATEGORY_TERMS.items()
            if _has_term(normalized, terms)
        ),
        "",
    )
    status_filter = next(
        (
            status
            for status, terms in STATUS_TERMS.items()
            if _has_term(normalized, terms)
        ),
        "",
    )

    base_queryset = Event.objects.filter(status=Event.Status.PUBLISHED)
    location_filter = next(
        (
            location
            for location in base_queryset.exclude(location="")
            .order_by()
            .values_list("location", flat=True)
            .distinct()
            if _normalize(location) in normalized
        ),
        "",
    )
    return {
        "date": date_filter,
        "categorie": category_filter,
        "status": status_filter,
        "salle": location_filter,
    }


def _date_bounds(period, today):
    if period == "aujourdhui":
        first_day = today
        last_day = today + timedelta(days=1)
    elif period == "week-end":
        first_day = (
            today + timedelta(days=(5 - today.weekday()) % 7)
            if today.weekday() != 6
            else today - timedelta(days=1)
        )
        last_day = first_day + timedelta(days=2)
    elif period == "semaine":
        first_day = today
        last_day = today + timedelta(days=7 - today.weekday())
    else:
        first_day = today.replace(day=1)
        last_day = (first_day.replace(day=28) + timedelta(days=4)).replace(day=1)

    current_timezone = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(first_day, time.min), current_timezone)
    end = timezone.make_aware(datetime.combine(last_day, time.min), current_timezone)
    return start, end


def answer_event_question(question, language="auto"):
    """Answer a visitor using only published event data and deterministic filters."""
    if language == "auto":
        language = _detect_language(question)
    if language not in RESPONSES:
        raise ValueError("Unsupported assistant language.")

    filters = _query_filters(question, language)
    queryset = Event.objects.filter(status=Event.Status.PUBLISHED).select_related("venue")
    if filters["date"]:
        start, end = _date_bounds(filters["date"], timezone.localdate())
        queryset = queryset.filter(start_date__gte=start, start_date__lt=end)
    if filters["categorie"]:
        queryset = queryset.filter(category=filters["categorie"])
    if filters["salle"]:
        queryset = queryset.filter(location=filters["salle"])
    if filters["status"]:
        now = timezone.now()
        status_filters = {
            "upcoming": Q(start_date__gt=now),
            "ongoing": Q(start_date__lte=now, end_date__gte=now),
            "completed": Q(end_date__lt=now),
        }
        queryset = queryset.filter(status_filters[filters["status"]])
    elif not filters["date"]:
        queryset = queryset.filter(start_date__gt=timezone.now())

    queryset = queryset.order_by("start_date", "title")
    total = queryset.count()
    events = [
        {
            "title": event.title,
            "start": timezone.localtime(event.start_date).strftime("%d/%m/%Y %H:%M"),
            "location": event.location,
            "url": event.get_absolute_url(),
        }
        for event in queryset[:MAX_RESULTS]
    ]

    response = RESPONSES[language]
    answer = (
        response["found"].format(
            count=total,
            plural="" if total == 1 else "s",
        )
        if total
        else response["empty"]
    )
    if not filters["date"] and not filters["categorie"] and not filters["salle"] and not filters["status"]:
        answer = f"{answer} {response['help']}" if total else response["help"]

    catalog_filters = {
        key: value
        for key, value in filters.items()
        if value
    }
    if not filters["date"] and not filters["status"]:
        catalog_filters["status"] = "upcoming"
    filter_url = reverse("core:events")
    if catalog_filters:
        from urllib.parse import urlencode

        filter_url = f"{filter_url}?{urlencode(catalog_filters)}"

    return {
        "answer": answer,
        "events": events,
        "total": total,
        "filter_url": filter_url,
        "catalogue_label": response["catalogue"],
        "language": language,
    }
