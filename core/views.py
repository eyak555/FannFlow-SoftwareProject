import asyncio
import json
from collections import OrderedDict
from datetime import datetime, timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.db.models.functions import Lower
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.access import can_access_namespace
from core.calendar import build_month, parse_month
from core.services import event_card_payload, platform_snapshot, upcoming_events
from core.visitor_assistant import (
    LANGUAGES as VISITOR_ASSISTANT_LANGUAGES,
    MAX_QUESTION_LENGTH,
    answer_event_question,
)
from events_program.models import Event


def _organize_url(user):
    target = reverse("events_program:home")
    if can_access_namespace(user, "events_program", "home"):
        return target
    if user.is_authenticated:
        return ""
    return f"{reverse('users_teams:login')}?{urlencode({'next': target})}"


def home(request):
    snapshot = platform_snapshot()
    home_events = upcoming_events(limit=6)
    return render(
        request,
        "core/home.html",
        {
            "page_title": "Accueil",
            "snapshot": snapshot,
            "cal": build_month(*parse_month(request.GET.get("mois"))),
            "events": home_events,
            "search": {**search_options(upcoming_events(limit=48)["items"]), "filters": {}},
            "organize_url": _organize_url(request.user),
        },
    )


def calendar_fragment(request):
    """Calendrier d'un mois (fragment HTML chargé par app.js lors d'un changement de mois)."""
    return render(request, "core/components/event_calendar.html",
                  {"cal": build_month(*parse_month(request.GET.get("mois")))})


DATE_PERIODS = [
    ("aujourdhui", "Aujourd’hui"),
    ("week-end", "Ce week-end"),
    ("semaine", "Cette semaine"),
    ("mois", "Ce mois-ci"),
]


@require_POST
def visitor_assistant(request):
    content_type = (request.content_type or "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        return JsonResponse(
            {"error": "La requête doit être envoyée au format JSON."},
            status=415,
        )
    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "La requête JSON est invalide."}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "La requête JSON est invalide."}, status=400)

    question = payload.get("message")
    language = payload.get("language", "auto")
    if not isinstance(question, str) or not question.strip():
        return JsonResponse({"error": "Écris une question avant de l’envoyer."}, status=400)
    if len(question) > MAX_QUESTION_LENGTH:
        return JsonResponse(
            {"error": f"La question ne peut pas dépasser {MAX_QUESTION_LENGTH} caractères."},
            status=400,
        )
    if (
        not isinstance(language, str)
        or language not in VISITOR_ASSISTANT_LANGUAGES
    ):
        return JsonResponse({"error": "La langue sélectionnée n’est pas prise en charge."}, status=400)

    context = payload.get("context") or {}
    if not isinstance(context, dict):
        context = {}
    current_path = payload.get("current_path", "")
    if not isinstance(current_path, str):
        current_path = ""
    current_event_id = payload.get("current_event_id")
    if isinstance(current_event_id, str) and current_event_id.isdigit():
        current_event_id = int(current_event_id)
    elif not isinstance(current_event_id, int) or isinstance(current_event_id, bool):
        current_event_id = None
    last_events = payload.get("last_events")
    if not isinstance(last_events, list):
        last_events = []

    return JsonResponse(
        answer_event_question(
            question.strip(),
            language,
            context,
            current_path=current_path,
            current_event_id=current_event_id,
            last_events=last_events,
            user=request.user,
        )
    )


TTS_VOICES = {
    "tn": "ar-TN-ReemNeural",
    "en": "en-US-AriaNeural",
    "fr": "fr-FR-YvetteNeural",
}
MAX_TTS_LENGTH = 600
_TTS_CACHE = OrderedDict()
_TTS_CACHE_LIMIT = 64


async def _synthesize_tts_bytes(text, voice):
    import edge_tts

    communicator = edge_tts.Communicate(text, voice)
    buffer = bytearray()
    async for chunk in communicator.stream():
        if chunk.get("type") == "audio":
            buffer.extend(chunk["data"])
    return bytes(buffer)


@require_POST
def visitor_assistant_tts(request):
    """Synthesize natural neural speech (ar-TN, en-US, fr-FR) for the voice agent."""
    content_type = (request.content_type or "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        return JsonResponse(
            {"error": "La requête doit être envoyée au format JSON."},
            status=415,
        )
    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "La requête JSON est invalide."}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "La requête JSON est invalide."}, status=400)

    text = payload.get("text")
    language = payload.get("language", "fr")
    if not isinstance(text, str) or not text.strip():
        return JsonResponse({"error": "Aucun texte à lire."}, status=400)
    if language not in TTS_VOICES:
        language = "fr"

    clean_text = text.strip()[:MAX_TTS_LENGTH]
    voice = TTS_VOICES[language]
    cache_key = (voice, clean_text)

    audio = _TTS_CACHE.get(cache_key)
    if audio is not None:
        _TTS_CACHE.move_to_end(cache_key)
    else:
        try:
            audio = asyncio.run(_synthesize_tts_bytes(clean_text, voice))
        except Exception:
            return JsonResponse(
                {"error": "Synthèse vocale serveur indisponible."},
                status=503,
            )
        if not audio:
            return JsonResponse(
                {"error": "Audio vide."},
                status=503,
            )
        _TTS_CACHE[cache_key] = audio
        while len(_TTS_CACHE) > _TTS_CACHE_LIMIT:
            _TTS_CACHE.popitem(last=False)

    response = HttpResponse(audio, content_type="audio/mpeg")
    response["Cache-Control"] = "no-store"
    return response


def _event_day(start):
    if isinstance(start, datetime):
        return timezone.localtime(start).date() if timezone.is_aware(start) else start.date()
    return start


def _in_period(start, period, today):
    day = _event_day(start)
    if day is None:
        return False
    if period == "aujourdhui":
        return day == today
    if period == "week-end":
        saturday = today + timedelta(days=(5 - today.weekday()) % 7) if today.weekday() != 6 else today - timedelta(days=1)
        return saturday <= day <= saturday + timedelta(days=1)
    if period == "semaine":
        return today <= day <= today + timedelta(days=6 - today.weekday())
    if period == "mois":
        return (day.year, day.month) == (today.year, today.month)
    return True


def search_options(items):
    """Valeurs proposées par la barre de recherche (issues des vrais événements)."""
    return {
        "venues": sorted({item["location"] for item in items if item["location"]}),
        "periods": DATE_PERIODS,
    }


def filter_events(items, params):
    query = params.get("q", "").strip().lower()
    venue = params.get("salle", "")
    period = params.get("date", "")
    category = params.get("categorie", "")
    today = timezone.localdate()
    result = []
    for item in items:
        if query and query not in f"{item['title']} {item['description']} {item['category']}".lower():
            continue
        if venue and item["location"] != venue:
            continue
        if period and not _in_period(item["start"], period, today):
            continue
        if category and item["category"] != category:
            continue
        result.append(item)
    return result


def events(request):
    """Catalogue public paginé, filtré et recherché en base."""
    filters = {
        key: request.GET.get(key, "").strip()
        for key in ("q", "salle", "date", "mois", "categorie", "status", "sort", "gratuit")
    }
    queryset = Event.objects.filter(status=Event.Status.PUBLISHED)
    if filters["q"]:
        queryset = queryset.filter(
            Q(title__icontains=filters["q"])
            | Q(description__icontains=filters["q"])
            | Q(location__icontains=filters["q"])
        )

    venues = list(
        Event.objects.filter(status=Event.Status.PUBLISHED)
        .exclude(location="")
        .order_by("location")
        .values_list("location", flat=True)
        .distinct()
    )
    categories = Event.Category.choices
    valid_categories = {value for value, _ in categories}
    if filters["categorie"] in valid_categories:
        queryset = queryset.filter(category=filters["categorie"])
    if filters["salle"] in venues:
        queryset = queryset.filter(location=filters["salle"])
    if filters["gratuit"] in {"1", "true", "oui"}:
        filters["gratuit"] = "1"
        queryset = queryset.filter(ticket_price=0)
    else:
        filters["gratuit"] = ""

    today = timezone.localdate()
    if filters["mois"] and len(filters["mois"]) == 7 and filters["mois"][4] == "-":
        try:
            year_val, month_val = int(filters["mois"][:4]), int(filters["mois"][5:])
            if 2000 <= year_val <= 2100 and 1 <= month_val <= 12:
                first_day = datetime(year_val, month_val, 1).date()
                last_day = (first_day.replace(day=28) + timedelta(days=4)).replace(day=1)
                start = timezone.make_aware(datetime.combine(first_day, datetime.min.time()))
                end = timezone.make_aware(datetime.combine(last_day, datetime.min.time()))
                queryset = queryset.filter(start_date__gte=start, start_date__lt=end)
            else:
                filters["mois"] = ""
        except ValueError:
            filters["mois"] = ""
    elif filters["date"] in {value for value, _ in DATE_PERIODS}:
        filters["mois"] = ""
        if filters["date"] == "aujourdhui":
            first_day = today
            last_day = today + timedelta(days=1)
        elif filters["date"] == "week-end":
            first_day = (
                today + timedelta(days=(5 - today.weekday()) % 7)
                if today.weekday() != 6
                else today - timedelta(days=1)
            )
            last_day = first_day + timedelta(days=2)
        elif filters["date"] == "semaine":
            first_day = today
            last_day = today + timedelta(days=7 - today.weekday())
        else:
            first_day = today.replace(day=1)
            last_day = (first_day.replace(day=28) + timedelta(days=4)).replace(day=1)
        start = timezone.make_aware(datetime.combine(first_day, datetime.min.time()))
        end = timezone.make_aware(datetime.combine(last_day, datetime.min.time()))
        queryset = queryset.filter(start_date__gte=start, start_date__lt=end)
    else:
        filters["mois"] = ""

    status_filters = {
        "upcoming": Q(start_date__gt=timezone.now()),
        "ongoing": Q(start_date__lte=timezone.now(), end_date__gte=timezone.now()),
        "completed": Q(end_date__lt=timezone.now()),
    }
    if filters["status"] in status_filters:
        queryset = queryset.filter(status_filters[filters["status"]])

    sort_options = {
        "date": ("start_date", "Date : plus proche"),
        "date_desc": ("-start_date", "Date : plus éloignée"),
        "title": (Lower("title"), "Nom : A à Z"),
        "title_desc": (Lower("title").desc(), "Nom : Z à A"),
        "price": ("ticket_price", "Prix : croissant"),
        "price_desc": ("-ticket_price", "Prix : décroissant"),
    }
    sort = filters["sort"] if filters["sort"] in sort_options else "date"
    queryset = queryset.order_by(sort_options[sort][0], "pk")
    paginator = Paginator(queryset, 9)
    page_obj = paginator.get_page(request.GET.get("page"))
    page_numbers = [
        {"number": number, "ellipsis": False}
        if isinstance(number, int)
        else {"number": "", "ellipsis": True}
        for number in paginator.get_elided_page_range(page_obj.number, on_each_side=1, on_ends=1)
    ]
    pagination_filters = request.GET.copy()
    pagination_filters.pop("page", None)
    has_filters = any(
        filters[key] for key in ("q", "salle", "date", "mois", "categorie", "status", "gratuit")
    )
    has_sort = sort != "date"
    return render(
        request,
        "core/events.html",
        {
            "page_title": "Événements",
            "events": {
                "available": True,
                "error": False,
                "items": [event_card_payload(event) for event in page_obj.object_list],
            },
            "page_obj": page_obj,
            "page_numbers": page_numbers,
            "pagination_query": pagination_filters.urlencode(),
            "result_count": paginator.count,
            "has_filters": has_filters,
            "has_sort": has_sort,
            "unfiltered_count": Event.objects.filter(status=Event.Status.PUBLISHED).count(),
            "categories": categories,
            "selected_category": filters["categorie"],
            "status_choices": (
                ("upcoming", "À venir"),
                ("ongoing", "En cours"),
                ("completed", "Terminés"),
            ),
            "sort_choices": tuple((value, label) for value, (_, label) in sort_options.items()),
            "search": {
                "venues": venues,
                "periods": DATE_PERIODS,
                "categories": categories,
                "statuses": (
                    ("upcoming", "À venir"),
                    ("ongoing", "En cours"),
                    ("completed", "Terminés"),
                ),
                "sorts": tuple((value, label) for value, (_, label) in sort_options.items()),
                "filters": filters,
            },
            "organize_url": _organize_url(request.user),
        },
    )


def event_detail(request, pk):
    event = get_object_or_404(
        Event.objects.select_related("venue").prefetch_related("activities__speakers"),
        pk=pk,
        status=Event.Status.PUBLISHED,
    )
    event_map = (
        {
            "latitude": str(event.venue.latitude),
            "longitude": str(event.venue.longitude),
            "title": event.venue.name,
        }
        if event.venue
        and event.venue.latitude is not None
        and event.venue.longitude is not None
        else None
    )
    registration_url = reverse("registration_access:registration_request")
    registration_url = f"{registration_url}?{urlencode({'event_id': event.pk})}"
    return render(
        request,
        "core/event_detail.html",
        {
            "event": event,
            "event_image": event.display_image_url,
            "event_access_error": event.age_access_error(request.user),
            "event_map": event_map,
            "osm_tile_url": settings.OSM_TILE_URL,
            "registration_login_url": (
                f"{reverse('users_teams:login')}?{urlencode({'next': registration_url})}"
            ),
            "page_title": event.title,
        },
    )


@login_required
def my_space(request):
    """Espace participant : ses inscriptions et ses billets."""
    if can_access_namespace(request.user, "users_teams", "home"):
        return redirect("users_teams:home")
    if can_access_namespace(request.user, "sponsors_finance", "home"):
        return redirect("sponsors_finance:home")

    from registration_access.qr_codes import qr_code_data_uri
    from registration_access.services import ticket_is_ready_for_qr

    registrations = (
        request.user.registrations.prefetch_related("tickets").order_by("-registration_date")
    )
    items = []
    for registration in registrations:
        tickets = []
        for ticket in registration.tickets.all():
            ready = ticket_is_ready_for_qr(ticket)
            tickets.append({
                "ticket": ticket,
                "ready": ready,
                "qr": qr_code_data_uri(ticket.code) if ready else "",
            })
        items.append({"registration": registration, "tickets": tickets})
    return render(
        request,
        "core/my_space.html",
        {
            "page_title": "Mon espace",
            "items": items,
            "stats": {
                "total": len(items),
                "confirmed": sum(1 for i in items if i["registration"].status == "confirmed"),
                "ready": sum(1 for i in items for t in i["tickets"] if t["ready"]),
            },
        },
    )


def page_not_found(request, exception):
    return render(
        request,
        "404.html",
        {"page_title": "Page introuvable"},
        status=404,
    )
