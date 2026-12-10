"""Calendrier mensuel des événements publiés (site public).

Construit la grille d'un mois (semaines du lundi au dimanche) avec, pour
chaque jour, les événements publiés qui s'y déroulent. Un événement sur
plusieurs jours apparaît sur chacun de ses jours.
"""

import calendar
from datetime import date, datetime, time, timedelta

from django.utils import timezone

MONTHS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
             "août", "septembre", "octobre", "novembre", "décembre"]
WEEKDAYS_FR = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]
MAX_CHIPS = 2   # événements affichés par case avant « +N »

# Une couleur par catégorie (texte blanc lisible sur chacune).
CATEGORY_COLORS = {
    "hackathon": "#5B4BC4",
    "music_festival": "#0F766E",
    "film_festival": "#B4485A",
    "conference": "#1E3A5F",
    "cultural": "#C2410C",
    "workshop": "#2E7D32",
    "other": "#475569",
}
DEFAULT_COLOR = "#475569"


def parse_month(value, today=None):
    """« 2026-12 » -> (2026, 12) ; valeur absente ou invalide -> mois courant."""
    today = today or timezone.localdate()
    try:
        year, month = (int(part) for part in (value or "").split("-"))
        if 2000 <= year <= 2100 and 1 <= month <= 12:
            return year, month
    except ValueError:
        pass
    return today.year, today.month


def shift_month(year, month, delta):
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def month_param(year, month):
    return f"{year:04d}-{month:02d}"


def _published_events(first_day, last_day):
    from events_program.models import Event

    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(first_day, time.min), tz)
    end = timezone.make_aware(datetime.combine(last_day + timedelta(days=1), time.min), tz)
    return (Event.objects.filter(status=Event.Status.PUBLISHED, start_date__lt=end, end_date__gte=start)
            .order_by("start_date", "title"))


def build_month(year, month):
    today = timezone.localdate()
    weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(year, month)
    first_day, last_day = weeks[0][0], weeks[-1][-1]

    from events_program.models import Event

    category_labels = dict(Event.Category.choices)
    by_day, month_events, categories = {}, [], {}
    for event in _published_events(first_day, last_day):
        start = timezone.localtime(event.start_date)
        end = timezone.localtime(event.end_date)
        label = category_labels.get(event.category, event.category.replace("_", " ").capitalize())
        color = CATEGORY_COLORS.get(event.category, DEFAULT_COLOR)
        item = {
            "pk": event.pk,
            "title": event.title,
            "time": start.strftime("%H:%M"),
            "start": start,
            "end": end,
            "location": event.location,
            "category": label,
            "color": color,
            "url": event.get_absolute_url(),
        }
        if start.date() <= date(year, month, calendar.monthrange(year, month)[1]) and end.date() >= date(year, month, 1):
            month_events.append(item)
            categories[label] = color
        day = max(start.date(), first_day)
        while day <= min(end.date(), last_day):
            by_day.setdefault(day, []).append(item)
            day += timedelta(days=1)

    grid = []
    for week in weeks:
        row = []
        for day in week:
            events = by_day.get(day, [])
            row.append({
                "date": day,
                "in_month": day.month == month,
                "is_today": day == today,
                "events": events[:MAX_CHIPS],
                "more": max(0, len(events) - MAX_CHIPS),
                "count": len(events),
            })
        grid.append(row)

    prev_y, prev_m = shift_month(year, month, -1)
    next_y, next_m = shift_month(year, month, 1)
    return {
        "label": f"{MONTHS_FR[month - 1]} {year}",
        "param": month_param(year, month),
        "prev": month_param(prev_y, prev_m),
        "next": month_param(next_y, next_m),
        "today": month_param(today.year, today.month),
        "is_current": (year, month) == (today.year, today.month),
        "weekdays": WEEKDAYS_FR,
        "weeks": grid,
        "events": month_events,
        "legend": sorted(categories.items()),
    }
