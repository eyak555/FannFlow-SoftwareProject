"""Plan du lieu : position des portes et affluence, pour la vue en 3D.

Le bâtiment dessiné est une salle type, pas une copie du vrai lieu. Seules la
position des portes, leur sens et l'affluence viennent des données.
"""

import re
import unicodedata

from django.db.models import Count, Q

from .models import AccessPoint, event_site_location

# 0° = nord, puis dans le sens des aiguilles d'une montre.
_COMPASS = (
    (r"\bnord[\s-]*est\b", 45),
    (r"\bsude?[\s-]*est\b", 135),
    (r"\bsude?[\s-]*ouest\b", 225),
    (r"\bnord[\s-]*ouest\b", 315),
    (r"\bnord\b", 0),
    (r"\best\b", 90),
    (r"\bsude?\b", 180),
    (r"\bouest\b", 270),
)
# Écart minimal entre deux portes placées automatiquement.
MIN_GAP = 26


def _named_angle(point):
    """« Porte Nord » se place au nord sans réglage."""
    text = unicodedata.normalize("NFKD", f"{point.name} {point.location}".lower())
    text = "".join(char for char in text if not unicodedata.combining(char))
    for pattern, angle in _COMPASS:
        if re.search(pattern, text):
            return angle
    return None


def _distance(first, second):
    gap = abs(first - second) % 360
    return min(gap, 360 - gap)


def _free_angle(wanted, used):
    """L'angle libre le plus proche de celui souhaité."""
    for shift in range(0, 181, 2):
        for angle in ((wanted + shift) % 360, (wanted - shift) % 360):
            if all(_distance(angle, other) >= MIN_GAP for other in used):
                return angle
    return wanted


def place_points(points):
    """Associe un angle à chaque porte : choisi, déduit du nom, ou libre."""
    angles = {
        point.pk: point.plan_angle for point in points if point.plan_angle is not None
    }
    waiting = [point for point in points if point.pk not in angles]
    waiting.sort(key=lambda point: (_named_angle(point) is None, point.pk))
    for index, point in enumerate(waiting):
        wanted = _named_angle(point)
        if wanted is None:
            wanted = (180 + index * 90) % 360
        angles[point.pk] = _free_angle(wanted, angles.values())
    return angles


def venue_plans(event_ids=None):
    """Un plan par événement qui possède au moins une porte."""
    points = AccessPoint.objects.select_related("event__venue").annotate(
        inside=Count(
            "entry_attendances",
            filter=Q(
                entry_attendances__check_in__isnull=False,
                entry_attendances__check_out__isnull=True,
            ),
            distinct=True,
        ),
        entered=Count(
            "entry_attendances",
            filter=Q(entry_attendances__check_in__isnull=False),
            distinct=True,
        ),
        left=Count(
            "exit_attendances",
            filter=Q(exit_attendances__check_out__isnull=False),
            distinct=True,
        ),
    ).order_by("event__start_date", "event__title", "event_id", "pk")
    if event_ids is not None:
        points = points.filter(event_id__in=event_ids)

    by_event = {}
    for point in points:
        by_event.setdefault(point.event_id, []).append(point)
    plans = []
    for event_id, event_points in by_event.items():
        angles = place_points(event_points)
        event = event_points[0].event
        plans.append({
            "event": event_id,
            "title": event.title,
            "place": event_site_location(event),
            "inside": sum(point.inside for point in event_points),
            "points": [
                {
                    "id": point.pk,
                    "name": point.name,
                    "location": point.location,
                    "direction": point.direction,
                    "angle": angles[point.pk],
                    "inside": point.inside,
                    "entered": point.entered,
                    "left": point.left,
                }
                for point in event_points
            ],
        })
    return plans
