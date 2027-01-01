import random
from pathlib import Path

from django.core.files.base import ContentFile

from .models import EVENT_IMAGE_EXTENSIONS, EVENT_IMAGE_MAX_SIZE, Event


THEME_IMAGE_ROOT = (
    Path(__file__).resolve().parent
    / "static"
    / "events_program"
    / "images"
    / "themes"
)

CATEGORY_IMAGE_FILES = {
    Event.Category.HACKATHON: ("hackathon.jpg",),
    Event.Category.MUSIC: ("festival de musique.jpg",),
    Event.Category.CINEMA: ("festival de cinema.jpg",),
    Event.Category.CONFERENCE: ("conferance.jpg",),
    Event.Category.CULTURAL: ("event culturel.jpg",),
    Event.Category.WORKSHOP: ("atelier.jpg",),
    Event.Category.OTHER: ("autre.jpg",),
}


def load_theme_image(category):
    categories = {value for value, _label in Event.Category.choices}
    if category not in categories:
        return None

    category_directory = THEME_IMAGE_ROOT / category
    category_files = (
        list(category_directory.iterdir())
        if category_directory.is_dir()
        else []
    )
    category_files.extend(
        THEME_IMAGE_ROOT.parent / filename
        for filename in CATEGORY_IMAGE_FILES[category]
    )
    candidates = [
        path
        for path in category_files
        if path.is_file()
        and path.suffix.lower().lstrip(".") in EVENT_IMAGE_EXTENSIONS
        and 0 < path.stat().st_size <= EVENT_IMAGE_MAX_SIZE
    ]
    if not candidates:
        return None

    selected = random.choice(sorted(candidates))
    return ContentFile(selected.read_bytes(), name=selected.name)
