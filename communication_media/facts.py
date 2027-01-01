"""Vérificateur de faits : un texte ne dit que ce que la fiche événement dit.

L'IA rédige, ce fichier décide. Il lit les dates, heures, prix et nombres d'un
texte français, anglais ou arabe et les compare à l'événement. Principe :
**aucun nombre sans source**. Ce qui ne vient pas de la fiche est signalé et
bloque l'approbation (voir campaign.py).

Limite connue : un nom propre inventé (un artiste, un second lieu) ne contient
aucun chiffre ; il reste à la charge de la personne qui approuve.
"""

import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.utils import timezone

MONTHS = {
    "fr": ("janvier", "février", "mars", "avril", "mai", "juin", "juillet",
           "août", "septembre", "octobre", "novembre", "décembre"),
    "en": ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"),
    "ar": ("جانفي", "فيفري", "مارس", "أفريل", "ماي", "جوان", "جويلية",
           "أوت", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"),
}
# Autres écritures reconnues à la lecture, jamais utilisées à l'écriture.
OTHER_MONTHS = {
    "fevrier": 2, "aout": 8, "decembre": 12, "يناير": 1, "فبراير": 2, "أبريل": 4,
    "مايو": 5, "يونيو": 6, "يوليو": 7, "أغسطس": 8,
}
WEEKDAYS = {
    "fr": ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    "ar": ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"),
}

_MONTH = {name.casefold(): n for names in MONTHS.values() for n, name in enumerate(names, 1)}
_MONTH.update(OTHER_MONTHS)
_DAY = {name.casefold(): n for names in WEEKDAYS.values() for n, name in enumerate(names)}


def _any(names):
    return "|".join(sorted(map(re.escape, names), key=len, reverse=True))


_M, _W = _any(_MONTH), _any(_DAY)
_EN = _any(MONTHS["en"])
_ORD = r"(?:er|st|nd|rd|th)?"
FLAGS = re.IGNORECASE

RANGE = re.compile(
    rf"(?<!\d)(\d{{1,2}}){_ORD}\s*(?:au|et|to|and|-|–|إلى|و)\s*(\d{{1,2}}){_ORD}\s+({_M})(?!\w)(?:,?\s+(\d{{4}}))?", FLAGS)
DAY_MONTH = re.compile(rf"(?:({_W}),?\s+)?(?<!\d)(\d{{1,2}}){_ORD}\s+({_M})(?!\w)(?:,?\s+(\d{{4}}))?", FLAGS)
MONTH_DAY = re.compile(rf"(?:({_W}),?\s+)?(?<!\w)({_EN})\s+(\d{{1,2}}){_ORD}(?!\d)(?:,?\s+(\d{{4}}))?", FLAGS)
MONTH_YEAR = re.compile(rf"(?<!\w)({_M})\s+(\d{{4}})", FLAGS)
ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
NUMERIC = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\d/])")
TIME = re.compile(
    r"(?<![\d:])(\d{1,2})(?:\s?h(?:eures?)?\s?(\d{2})?(?!\w)|:(\d{2})(?!\d)(?:\s?([ap]\.?m\b))?|\s?([ap]\.?m\b))", FLAGS)
AR_TIME = re.compile(r"(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(مساء|ليلا|صباحا)", FLAGS)
CURRENCY = r"(?:DT|TND|(?:Tunisian )?dinars?|دينار[اً]*|د\.ت)"
PRICE = re.compile(
    rf"(?<![\d.,])(\d+(?:[.,]\d{{1,3}})?)\s?{CURRENCY}(?!\w)|(?<!\w)(?:TND|DT)\s?(\d+(?:[.,]\d{{1,2}})?)(?!\d)", FLAGS)
FREE = re.compile(
    r"(?<!\w)(?:gratuite?s?|gratuitement|entrée libre|free (?:entry|entrance|admission|of charge)|"
    r"(?:entry|entrance|admission) is free|مجان(?:ي|ية|ا|اً))(?!\w)", FLAGS)
# « trente dinars » échapperait au contrôle : dates, heures et prix s'écrivent
# en chiffres. « trois soirées » reste permis.
_WORDS_FR = (
    "deux|trois|quatre|cinq|six|sept|huit|neuf|dix|onze|douze|treize|quatorze|quinze|seize|vingts?|"
    "trente|quarante|cinquante|soixante|cents?|mille|premier"
)
_WORDS_EN = (
    "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
    "seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|"
    r"first|second|third|fifth|eighth|ninth|twelfth|\w+teenth|\w+tieth|(?:four|six|seven|ten)th"
)
_WORDS_AR = r"\w*(?:عشر|عشرة|عشرين|ثلاثين|أربعين|خمسين|ستين|سبعين|ثمانين|تسعين|مائة|مئة|ألف|خمسة|واحد)"
SPELLED = re.compile(
    rf"(?<!\w)(?:(?:{_WORDS_FR})\s+(?:dinars?|pour cent|{_M})|à\s+(?:{_WORDS_FR})\s+heures?|"
    rf"(?:{_WORDS_EN})\s+(?:(?:Tunisian )?dinars?|percent|o[’']clock|in the (?:morning|evening|afternoon)|(?:of )?(?:{_EN}))|"
    rf"(?:{_EN})\s+(?:{_WORDS_EN})|"
    rf"{_WORDS_AR}\s+(?:دينار[اً]*|{_any(MONTHS['ar'])})|الساعة\s+ال\w+)(?!\w)",
    FLAGS,
)
CONTACT = re.compile(r"https?://\S+|www\.\S+|[\w.+-]+@[\w-]+\.[\w.]+", FLAGS)
NUMBER = re.compile(r"\d+(?:[  \u202f.,]\d{3}(?!\d))*(?:[.,]\d+)?")

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _amount(raw):
    try:
        return Decimal(raw.replace(",", "."))
    except InvalidOperation:
        return None


def _plain(raw):
    return re.sub(r"\D", "", raw)


def source_text(event):
    """Tout ce que la fiche de l'événement affirme, hors dates et prix."""
    parts = [event.title, event.description, event.location, str(event.capacity),
             str(event.minimum_age or ""), str(event.maximum_age or "")]
    for activity in event.activities.all():
        parts += [activity.title, activity.description, activity.room, str(activity.capacity or "")]
    return "\n".join(parts).translate(_DIGITS)


class Facts:
    """Valeurs autorisées pour un événement."""

    def __init__(self, event):
        moments = [event.start_date, event.end_date, event.registration_deadline]
        for activity in event.activities.all():
            moments += [activity.start_time, activity.end_time]
        moments = [timezone.localtime(moment) for moment in moments]
        self.start, self.end, self.deadline = (moment.date() for moment in moments[:3])
        self.times = {(moment.hour, moment.minute) for moment in moments}
        self.prices = {event.ticket_price, event.vip_ticket_price}
        self.is_free = event.ticket_price == 0
        self.location = event.location
        self.source = source_text(event)
        self.numbers = {_plain(m[0]) for m in NUMBER.finditer(self.source)}
        self.numbers.add(str((self.end - self.start).days + 1))  # « 3 jours », « 3 soirées »
        self.numbers |= {str(self.start.year), str(self.end.year), str(self.deadline.year)}

    def match_day(self, day, month, year=None):
        """Le jour de l'événement (ou la date limite) désigné, sinon None."""
        if year is not None and year < 100:
            year += 2000
        candidates = [self.deadline]
        # Un événement dure quelques jours ; la borne évite un parcours sans fin.
        for offset in range(min((self.end - self.start).days, 366) + 1):
            candidates.append(self.start + timedelta(days=offset))
        for date in candidates:
            if (date.day, date.month) == (day, month) and year in (None, date.year):
                return date
        return None


def check(event, text, *, complete=False):
    """Liste des problèmes, en français. Vide : le texte est conforme.

    ``complete`` exige en plus la date et le lieu exact de l'événement.
    """
    facts = Facts(event)
    left = text.translate(_DIGITS)
    issues, dated = [], False

    def report(message):
        if message not in issues:
            issues.append(message)

    def take(pattern, handle):
        """Traite chaque passage puis l'efface, pour ne pas le relire."""
        nonlocal left

        def visit(m):
            handle(m, text[m.start():m.end()].strip())
            return " " * len(m[0])

        left = pattern.sub(visit, left)

    def day(raw, d, month, year, weekday=None):
        nonlocal dated
        date = facts.match_day(int(d), month, int(year) if year else None)
        if date is None:
            report(f"Date « {raw} » absente de la fiche de l’événement")
            return
        dated = dated or facts.start <= date <= facts.end
        if weekday and _DAY[weekday.casefold()] != date.weekday():
            report(f"« {raw} » : ce jour est un {WEEKDAYS['fr'][date.weekday()]}")

    def on_range(m, raw):
        day(raw, m[1], _MONTH[m[3].casefold()], m[4])
        day(raw, m[2], _MONTH[m[3].casefold()], m[4])

    def on_time(m, raw):
        hour, minute, half = int(m[1]), int(m[2] or m[3] or 0), (m[4] or m[5] or "").lower()
        if half:
            hour = hour % 12 + (12 if half.startswith("p") else 0)
        if (hour, minute) not in facts.times:
            report(f"Heure « {raw} » absente de la fiche de l’événement")

    def on_price(m, raw):
        if _amount(m[1] or m[2]) not in facts.prices:
            report(f"Prix « {raw} » différent de la fiche de l’événement")

    def on_arabic_time(m, raw):
        hour = int(m[1]) % 12 + (0 if m[3] == "صباحا" else 12)
        if (hour, int(m[2] or 0)) not in facts.times:
            report(f"Heure « {raw} » absente de la fiche de l’événement")

    def on_contact(m, raw):
        if raw.rstrip(".,;)").casefold() not in facts.source.casefold():
            report(f"Contact ou lien « {raw} » sans source")

    def on_month_year(m, raw):
        nonlocal dated
        if (int(m[2]), _MONTH[m[1].casefold()]) in {(d.year, d.month) for d in (facts.start, facts.end)}:
            dated = True
        else:
            report(f"Date « {raw} » absente de la fiche de l’événement")

    # Un titre ou un lieu peut contenir des chiffres : ils ont une source.
    for known in (event.title, event.location):
        if re.search(r"\d", known):
            left = re.sub(re.escape(known), lambda m: " " * len(m[0]), left, flags=FLAGS)
    take(CONTACT, on_contact)
    take(RANGE, on_range)
    take(DAY_MONTH, lambda m, raw: day(raw, m[2], _MONTH[m[3].casefold()], m[4], m[1]))
    take(MONTH_DAY, lambda m, raw: day(raw, m[3], _MONTH[m[2].casefold()], m[4], m[1]))
    take(ISO, lambda m, raw: day(raw, m[3], int(m[2]), m[1]))
    take(NUMERIC, lambda m, raw: day(raw, m[1], int(m[2]), m[3]))
    take(MONTH_YEAR, on_month_year)
    take(PRICE, on_price)
    take(AR_TIME, on_arabic_time)
    take(TIME, on_time)
    take(SPELLED, lambda m, raw: report(f"« {raw} » : écrivez ce nombre en chiffres pour qu’il soit vérifié"))
    if not facts.is_free:
        take(FREE, lambda m, raw: report(f"« {raw} » : le billet Standard est payant"))
    take(NUMBER, lambda m, raw: None if _plain(m[0]) in facts.numbers else report(f"Nombre « {raw} » sans source"))

    if complete:
        if not dated:
            report("La date de l’événement manque")
        if facts.location.casefold() not in text.casefold():
            report(f"Le lieu exact manque : « {facts.location} »")
    return issues


# --- Écriture des mêmes faits dans chaque langue ------------------------------


def write_date(date, language="fr", year=True):
    month = MONTHS[language][date.month - 1]
    day = "1er" if language == "fr" and date.day == 1 else str(date.day)
    return f"{day} {month} {date.year}" if year else f"{day} {month}"


def write_period(event, language="fr"):
    start, end = (timezone.localtime(m).date() for m in (event.start_date, event.end_date))
    if start == end:
        return {"fr": "le {}", "en": "on {}", "ar": "يوم {}"}[language].format(write_date(start, language))
    if (start.year, start.month) == (end.year, end.month):
        first = "1er" if language == "fr" and start.day == 1 else str(start.day)
    else:
        first = write_date(start, language, year=start.year != end.year)
    return {"fr": "du {} au {}", "en": "from {} to {}", "ar": "من {} إلى {}"}[language].format(
        first, write_date(end, language)
    )
