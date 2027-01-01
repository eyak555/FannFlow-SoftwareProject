import difflib
import json
import re
import unicodedata
from datetime import date, datetime, time, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.db.models import Q
from django.db.models.functions import Lower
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
        "lyom",
        "اليوم",
    ),
    "week-end": (
        "week end",
        "weekend",
        "ce week end",
        "this weekend",
        "el weekend",
        "الويكاند",
        "الويكند",
        "نهاية الاسبوع",
    ),
    "semaine": (
        "cette semaine",
        "semaine",
        "this week",
        "week",
        "jema3a",
        "jem3a",
        "jmaa",
        "الأسبوع",
        "الاسبوع",
        "الجمعة هاذي",
        "هالجمعة",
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
        "echhar",
        "الشهر",
        "هالشهر",
    ),
}

MONTH_TERMS = {
    1: ("janvier", "january", "jan", "يناير", "جانفي"),
    2: ("fevrier", "février", "february", "feb", "فيفري", "فبراير"),
    3: ("mars", "march", "مارس"),
    4: ("avril", "april", "apr", "أفريل", "افريل", "ابريل"),
    5: ("mai", "may", "ماي", "مايو"),
    6: ("juin", "june", "jun", "جوان", "يونيو"),
    7: ("juillet", "july", "jul", "جويلية", "يوليو"),
    8: ("aout", "août", "august", "aug", "أوت", "اوت", "أغسطس"),
    9: ("septembre", "september", "sep", "سبتمبر"),
    10: ("octobre", "october", "oct", "أكتوبر", "اكتوبر"),
    11: ("novembre", "november", "nov", "نوفمبر"),
    12: ("decembre", "décembre", "december", "dec", "ديسمبر"),
}

CATEGORY_TERMS = {
    Event.Category.HACKATHON: (
        "hackathon",
        "hakathon",
        "هاكاثون",
        "هاكاتون",
    ),
    Event.Category.MUSIC: (
        "musique",
        "music",
        "concert",
        "rock",
        "jazz",
        "muzika",
        "mousika",
        "7afla",
        "hafla",
        "موسيقى",
        "حفلة",
        "حفلات",
        "كونسير",
        "مهرجان موسيقى",
    ),
    Event.Category.CINEMA: (
        "cinema",
        "film",
        "cinéma",
        "movie",
        "sinima",
        "سينما",
        "فيلم",
        "افلام",
    ),
    Event.Category.CONFERENCE: (
        "conference",
        "conférence",
        "colloque",
        "talk",
        "conferance",
        "ندوة",
        "مؤتمر",
        "كونفيرونس",
    ),
    Event.Category.CULTURAL: (
        "culture",
        "culturel",
        "cultural",
        "thaqafi",
        "ثقافي",
        "ثقافية",
    ),
    Event.Category.WORKSHOP: (
        "atelier",
        "workshop",
        "formation",
        "wara",
        "warcha",
        "warsha",
        "ورشة",
        "ورشات",
        "اتليي",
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
        "el jeyin",
        "المقبلة",
        "الجايين",
        "القادمة",
        "الجاية",
    ),
    "ongoing": (
        "en cours",
        "ongoing",
        "currently happening",
        "happening now",
        "tawa",
        "توا",
        "حالية",
        "جارية",
    ),
    "completed": (
        "termines",
        "termine",
        "passes",
        "passe",
        "past events",
        "past",
        "completed",
        "finished",
        "wfew",
        "وفاو",
        "فاتو",
        "الماضية",
    ),
}

FREE_TERMS = (
    "gratuit",
    "gratuits",
    "gratuite",
    "free",
    "sans frais",
    "zero dt",
    "0 dt",
    "b blech",
    "b blach",
    "blach",
    "blech",
    "مجاني",
    "مجانية",
    "بلاش",
    "ببلاش",
    "فابور",
)

SORT_PATTERNS = (
    (
        "title_desc",
        (
            "z a a",
            "z to a",
            "de z a",
            "z a",
            "z-a",
            "z l a",
            "mn z l a",
            "men z l a",
            "alphabetique inverse",
            "ordre inverse",
            "reverse alphabetical",
            "descending title",
            "من z ل a",
            "من زيد ل ا",
            "من الياء الى الالف",
            "من ي الى ا",
            "بالعكس",
        ),
    ),
    (
        "title",
        (
            "a a z",
            "a to z",
            "de a z",
            "de a a z",
            "a z",
            "a-z",
            "a l z",
            "mn a l z",
            "men a l z",
            "ordre alphabetique",
            "alphabetique",
            "alphabetical",
            "alphabetically",
            "par nom",
            "by name",
            "by title",
            "par titre",
            "hasb el esm",
            "من a ل z",
            "من a الى z",
            "من ا الى ي",
            "من الالف الى الياء",
            "بالحروف",
            "ابجديا",
            "أبجديا",
            "ألفبائيا",
            "حسب الاسم",
        ),
    ),
    (
        "price_desc",
        (
            "plus cher",
            "plus chers",
            "prix decroissant",
            "most expensive",
            "price high",
            "highest price",
            "aghla",
            "el aghla",
            "أغلى",
            "الاغلى",
            "من الاغلى للارخص",
            "من الأغلى للأرخص",
            "سوم تنازلي",
        ),
    ),
    (
        "price",
        (
            "moins cher",
            "moins chers",
            "prix croissant",
            "cheapest",
            "lowest price",
            "price low",
            "by price",
            "par prix",
            "arkhas",
            "el arkhas",
            "أرخص",
            "الارخص",
            "من الارخص للاغلى",
            "من الأرخص للأغلى",
            "حسب السوم",
            "حسب السعر",
        ),
    ),
    (
        "date_desc",
        (
            "plus eloignee",
            "plus eloigne",
            "plus tard",
            "plus recents",
            "plus recent",
            "latest first",
            "farthest date",
            "furthest",
            "newest",
            "ab3ad tarekh",
            "أبعد تاريخ",
            "ابعد تاريخ",
            "الأبعد",
            "الاحدث",
            "الأحدث",
        ),
    ),
    (
        "date",
        (
            "plus proche",
            "plus proches",
            "par date",
            "by date",
            "chronologique",
            "nearest date",
            "soonest",
            "earliest",
            "oldest",
            "a9rab tarekh",
            "hasb el tarekh",
            "أقرب تاريخ",
            "اقرب تاريخ",
            "حسب التاريخ",
            "حسب الوقت",
        ),
    ),
)

COMMAND_VERBS = (
    "filtre",
    "filtrer",
    "trie",
    "trier",
    "classe",
    "classer",
    "ordonne",
    "ordonner",
    "organise",
    "affiche",
    "afficher",
    "montre",
    "montrer",
    "ouvre",
    "ouvrir",
    "amene",
    "va",
    "aller",
    "retourne",
    "cherche",
    "chercher",
    "trouve",
    "trouver",
    "efface",
    "reinitialise",
    "reset",
    "clear",
    "filter",
    "sort",
    "order",
    "show",
    "open",
    "display",
    "take me",
    "go to",
    "navigate",
    "find",
    "ratteb",
    "rattebli",
    "ratebli",
    "filterli",
    "filtreli",
    "faltetli",
    "warrini",
    "warini",
    "a3tini",
    "atni",
    "7el",
    "hel",
    "lawejli",
    "lawwej",
    "choufli",
    "chouf",
    "fasakh",
    "nahi",
    "رتبلي",
    "رتب",
    "فيلترلي",
    "فلترلي",
    "فلتر",
    "صففلي",
    "نظملي",
    "وريني",
    "اعطيني",
    "أعطيني",
    "اعرضلي",
    "حل",
    "افتح",
    "شوفلي",
    "نحي",
    "فسخ",
    "لوّج",
    "لوج",
)

RESET_TERMS = (
    "nouvelle recherche",
    "autre recherche",
    "efface les filtres",
    "effacer les filtres",
    "reinitialise les filtres",
    "reinitialiser",
    "supprime les filtres",
    "enleve les filtres",
    "sans filtre",
    "reset filters",
    "clear filters",
    "new search",
    "start over",
    "remove filters",
    "nahi el filter",
    "fasakh el filter",
    "bahth jdid",
    "بحث جديد",
    "نحي الفيلتر",
    "نحي الفلتر",
    "فسخ الفيلتر",
    "فسخ الفلتر",
    "عاود من الاول",
    "امسح الفلاتر",
)

OPEN_DETAIL_TERMS = (
    "detail",
    "details",
    "fiche",
    "page de",
    "ouvre",
    "ouvrir",
    "open",
    "show me",
    "show detail",
    "more info",
    "info sur",
    "infos sur",
    "informations sur",
    "parle moi de",
    "tell me about",
    "plus d info",
    "plus d informations",
    "voir l evenement",
    "voir evenement",
    "detay",
    "detail mta3",
    "7el",
    "hel",
    "warrini",
    "تفاصيل",
    "معلومات",
    "ديتاي",
    "احكيلي على",
    "افتح",
    "حل",
    "وريني",
)

REGISTER_TERMS = (
    "inscris",
    "inscrire",
    "inscription",
    "reserver",
    "reserve",
    "reservation",
    "acheter un billet",
    "prendre un billet",
    "register",
    "sign up",
    "book",
    "booking",
    "buy ticket",
    "get ticket",
    "sajel",
    "sajelni",
    "ninscri",
    "n inscri",
    "inscri",
    "rezervi",
    "nehjez",
    "سجلني",
    "سجل",
    "نحب نسجل",
    "تسجيل",
    "احجز",
    "نحجز",
    "حجز",
    "نشري تذكرة",
    "نشري بيي",
)

INFO_ASPECT_TERMS = {
    "price": (
        "prix",
        "tarif",
        "cout",
        "coute",
        "combien",
        "billet",
        "billets",
        "vip",
        "price",
        "cost",
        "how much",
        "ticket price",
        "soum",
        "9adech",
        "b 9adech",
        "b9adech",
        "فلوس",
        "السوم",
        "سوم",
        "سعر",
        "قداش",
        "بقداش",
        "تذكرة",
    ),
    "date": (
        "quand",
        "date",
        "heure",
        "horaire",
        "commence",
        "finit",
        "debut",
        "when",
        "time",
        "start",
        "end",
        "wa9tech",
        "waqtech",
        "waktech",
        "وقتاش",
        "يمتاش",
        "التاريخ",
        "تاريخ",
        "الساعة",
    ),
    "location": (
        "ou ",
        "ou est",
        "lieu",
        "adresse",
        "salle",
        "endroit",
        "localisation",
        "carte",
        "where",
        "location",
        "venue",
        "address",
        "map",
        "win",
        "blasa",
        "fin",
        "وين",
        "بلاصة",
        "المكان",
        "العنوان",
        "قاعة",
    ),
    "program": (
        "programme",
        "activite",
        "activites",
        "intervenant",
        "intervenants",
        "speaker",
        "speakers",
        "planning",
        "agenda",
        "program",
        "schedule",
        "activities",
        "barnamej",
        "برنامج",
        "أنشطة",
        "انشطة",
        "متدخلين",
        "ضيوف",
    ),
    "capacity": (
        "capacite",
        "places",
        "place",
        "combien de places",
        "capacity",
        "seats",
        "age",
        "limite",
        "deadline",
        "cloture",
        "سعة",
        "بلايص",
        "مقاعد",
        "عمر",
        "آخر أجل",
        "اخر اجل",
    ),
}

NAV_TERMS = {
    "home": (
        "accueil",
        "page d accueil",
        "home",
        "main page",
        "retourne a l accueil",
        "صفحة رئيسية",
        "الرئيسية",
        "الاستقبال",
        "ارجع للرئيسية",
        "arje3",
    ),
    "calendar": (
        "calendrier",
        "calendar",
        "agenda",
        "kalondriye",
        "calendri",
        "رزنامة",
        "الرزنامة",
        "كالوندريي",
        "الكالوندريي",
        "تقويم",
    ),
    "my_space": (
        "mon espace",
        "mes billets",
        "mes inscriptions",
        "my space",
        "my tickets",
        "my registrations",
        "billets mta3i",
        "billiety",
        "تذاكري",
        "بليياتي",
        "بلياتي",
        "تسجيلاتي",
        "مساحتي",
    ),
    "events": (
        "tous les evenements",
        "tout le programme",
        "catalogue",
        "liste des evenements",
        "page des evenements",
        "all events",
        "events page",
        "event list",
        "show all events",
        "kol el events",
        "التظاهرات الكل",
        "كل التظاهرات",
        "الاحداث الكل",
        "صفحة التظاهرات",
        "القائمة",
    ),
}

SCROLL_TERMS = {
    "down": (
        "descends",
        "descendre",
        "en bas",
        "scroll down",
        "go down",
        "habbet",
        "habet",
        "louta",
        "هبط",
        "لوطة",
        "تحت",
        "لتحت",
    ),
    "up": (
        "monte",
        "monter",
        "en haut",
        "scroll up",
        "go up",
        "back to top",
        "atla3",
        "elfou9",
        "فوق",
        "الفوق",
        "اطلع",
    ),
}

CLOSE_TERMS = (
    "ferme l assistant",
    "ferme le chat",
    "fermer l assistant",
    "close assistant",
    "close chat",
    "close the chat",
    "sakker el chat",
    "sakker",
    "سكر الشات",
    "سكر المساعد",
    "سكر",
)

LANGUAGE_SWITCH_TERMS = {
    "en": (
        "en anglais",
        "parle en anglais",
        "parle anglais",
        "in english",
        "speak english",
        "switch to english",
        "english please",
        "bel anglais",
        "احكي انجليزي",
        "بالانجليزي",
        "بالإنجليزي",
    ),
    "fr": (
        "en francais",
        "parle en francais",
        "parle francais",
        "in french",
        "speak french",
        "switch to french",
        "french please",
        "bel francais",
        "احكي فرنسي",
        "بالفرنسي",
        "بالفرنسية",
    ),
    "tn": (
        "en tunisien",
        "en derja",
        "parle tunisien",
        "parle en derja",
        "parle arabe",
        "in tunisian",
        "speak tunisian",
        "speak arabic",
        "switch to tunisian",
        "derja",
        "tounsi",
        "b tounsi",
        "بالتونسي",
        "احكي تونسي",
        "احكي بالتونسي",
        "بالدارجة",
        "دارجة",
        "عربي",
        "بالعربي",
    ),
}

ORDINAL_TERMS = (
    (0, ("premier", "premiere", "1er", "first", "number 1", "option 1", "el louwel", "louwel", "lowel", "الأول", "الاول", "أول واحد")),
    (1, ("deuxieme", "second", "2eme", "2e", "number 2", "option 2", "theni", "el theni", "الثاني", "ثاني واحد")),
    (2, ("troisieme", "third", "3eme", "3e", "number 3", "option 3", "theleth", "el theleth", "الثالث", "ثالث واحد")),
    (3, ("quatrieme", "fourth", "4eme", "4e", "number 4", "rabe3", "الرابع")),
    (4, ("cinquieme", "fifth", "5eme", "5e", "number 5", "khames", "الخامس")),
    (5, ("sixieme", "sixth", "6eme", "6e", "number 6", "sedes", "السادس")),
)

DEICTIC_EVENT_TERMS = (
    "cet evenement",
    "ce event",
    "celui ci",
    "celui la",
    "this event",
    "this one",
    "it",
    "hada",
    "hadha",
    "hathi",
    "hadhi",
    "التظاهرة هاذي",
    "هذا الحدث",
    "هاذي",
    "هذا",
)

CONTINUATION_PREFIXES = (
    "et ",
    "aussi ",
    "plutot ",
    "seulement ",
    "and ",
    "also ",
    "only ",
    "w ",
    "zida ",
    "و ",
)

FRESH_QUESTION_TERMS = (
    "evenement",
    "evenements",
    "event",
    "events",
    "what",
    "which",
    "show",
    "list",
    "chneya",
    "تظاهرة",
    "تظاهرات",
    "شنية",
)

SORT_LABELS = {
    "fr": {
        "title": "Nom : A à Z",
        "title_desc": "Nom : Z à A",
        "date": "Date : plus proche",
        "date_desc": "Date : plus éloignée",
        "price": "Prix : croissant",
        "price_desc": "Prix : décroissant",
    },
    "en": {
        "title": "Name: A to Z",
        "title_desc": "Name: Z to A",
        "date": "Date: soonest first",
        "date_desc": "Date: latest first",
        "price": "Price: low to high",
        "price_desc": "Price: high to low",
    },
    "tn": {
        "title": "الاسم: من A ل Z",
        "title_desc": "الاسم: من Z ل A",
        "date": "أقرب تاريخ",
        "date_desc": "أبعد تاريخ",
        "price": "من الأرخص للأغلى",
        "price_desc": "من الأغلى للأرخص",
    },
}

CATEGORY_LABELS = {
    "fr": {
        Event.Category.HACKATHON: "hackathon",
        Event.Category.MUSIC: "musique",
        Event.Category.CINEMA: "cinéma",
        Event.Category.CONFERENCE: "conférence",
        Event.Category.CULTURAL: "culturel",
        Event.Category.WORKSHOP: "atelier",
    },
    "en": {
        Event.Category.HACKATHON: "hackathon",
        Event.Category.MUSIC: "music",
        Event.Category.CINEMA: "cinema",
        Event.Category.CONFERENCE: "conference",
        Event.Category.CULTURAL: "cultural",
        Event.Category.WORKSHOP: "workshop",
    },
    "tn": {
        Event.Category.HACKATHON: "هاكاثون",
        Event.Category.MUSIC: "موسيقى وحفلات",
        Event.Category.CINEMA: "سينما",
        Event.Category.CONFERENCE: "ندوات",
        Event.Category.CULTURAL: "ثقافية",
        Event.Category.WORKSHOP: "ورشات",
    },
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
        "sorted_done": "C’est fait ! J’ai trié les événements par {sort_label} ({count} résultat{plural}).",
        "filtered_done": "J’ai trouvé {count} événement{plural} publié{plural} et appliqué les filtres.",
        "filtered_sorted_done": "C’est fait ! J’ai filtré et trié les événements par {sort_label} ({count} résultat{plural}).",
        "reset_done": "J’ai effacé les filtres et réinitialisé la recherche.",
        "opening_event": "J’ouvre la fiche détaillée de « {title} ».",
        "event_not_found": "Je n’ai pas trouvé d’événement publié correspondant à votre demande.",
        "event_not_found_hint": "Voici les événements disponibles :",
        "opening_registration": "Je vous ouvre la page d’inscription pour « {title} ».",
        "opening_registration_login": "Je vous dirige vers la connexion pour vous inscrire à « {title} ».",
        "nav_home": "Je vous ramène à l’accueil.",
        "nav_events": "J’ouvre le catalogue de tous les événements.",
        "nav_calendar": "Je vous affiche le calendrier des événements.",
        "nav_calendar_month": "J’affiche le calendrier de {month}.",
        "nav_my_space": "J’ouvre votre espace participant et vos billets.",
        "nav_my_space_login": "Connectez-vous pour accéder à vos billets. J’ouvre votre espace.",
        "scroll_down": "Je descends la page.",
        "scroll_up": "Je remonte en haut de la page.",
        "close": "D’accord, je ferme l’assistant. À bientôt !",
        "lang_switched": "D’accord, je continue en français.",
        "intro_results": "Voici les premiers résultats : ",
        "free": "Gratuit",
        "greeting": "Salut ! Bienvenue sur FannFlow. Comment puis-je vous aider ? Vous pouvez me demander par exemple de trier les événements de A à Z ou d’ouvrir la fiche d’un événement.",
        "how_are_you": "Je vais très bien, merci ! Que voulez-vous faire avec les événements aujourd’hui ?",
        "thanks": "Avec plaisir ! Dites-moi si je peux vous aider pour autre chose.",
        "goodbye": "À bientôt ! N’hésitez pas à revenir quand vous voulez.",
        "ack": "Parfait ! Dites-moi ce que vous voulez faire : trier de A à Z, filtrer des événements ou ouvrir une fiche détaillée.",
        "capabilities": (
            "Je suis l’agent vocal de FannFlow ! Je peux exécuter vos ordres à la voix ou à l’écrit :\n"
            "• Trier et filtrer les événements (ex. : de A à Z, ce mois-ci, gratuits)\n"
            "• Ouvrir la fiche d’un événement ou donner son prix, sa date et son lieu\n"
            "• Ouvrir le calendrier, l’inscription ou vos billets\n"
            "• Vous répondre en français, anglais ou derja tunisienne."
        ),
        "fallback": "Je n’ai pas bien compris votre demande. Voulez-vous chercher un événement, trier le catalogue de A à Z, ou ouvrir un événement précis ?",
        "info_price": "Pour « {title} », le billet Standard est à {std} et le billet VIP à {vip}.",
        "info_date": "« {title} » a lieu du {start} au {end}.",
        "info_location": "« {title} » se déroule à {location}.",
        "info_capacity": "« {title} » dispose de {capacity} places ({age}). Clôture des inscriptions le {deadline}.",
        "info_program": "Le programme de « {title} » comprend : {program}.",
        "info_program_empty": "Le programme détaillé de « {title} » n’est pas encore publié.",
        "action_filter": "Filtres appliqués",
        "action_sort": "Tri appliqué : {sort_label}",
        "action_open_event": "Ouverture : {title}",
        "action_register": "Inscription : {title}",
        "action_nav": "Navigation",
        "action_reset": "Filtres effacés",
        "action_calendar": "Calendrier mis à jour",
        "action_scroll": "Défilement",
        "action_close": "Assistant fermé",
        "action_lang": "Langue : Français",
    },
    "en": {
        "found": "I found {count} published event{plural}.",
        "empty": "I couldn’t find any published events matching those filters.",
        "help": (
            "I can find published events by date, category, or location. "
            "For example: “events this month”."
        ),
        "catalogue": "View all filtered results",
        "sorted_done": "Done! I sorted the events by {sort_label} ({count} result{plural}).",
        "filtered_done": "I found {count} published event{plural} and applied the filters.",
        "filtered_sorted_done": "Done! I filtered and sorted the events by {sort_label} ({count} result{plural}).",
        "reset_done": "I cleared all filters and reset the search.",
        "opening_event": "Opening the details page for “{title}”.",
        "event_not_found": "I couldn’t find a published event matching your request.",
        "event_not_found_hint": "Here are the available events:",
        "opening_registration": "Opening the registration page for “{title}”.",
        "opening_registration_login": "Redirecting you to sign in so you can register for “{title}”.",
        "nav_home": "Taking you back to the home page.",
        "nav_events": "Opening the full events catalogue.",
        "nav_calendar": "Opening the events calendar.",
        "nav_calendar_month": "Showing the calendar for {month}.",
        "nav_my_space": "Opening your participant space and tickets.",
        "nav_my_space_login": "Please sign in to access your tickets. Opening your space.",
        "scroll_down": "Scrolling down.",
        "scroll_up": "Scrolling back to the top.",
        "close": "Okay, closing the assistant. See you soon!",
        "lang_switched": "Sure, I’ll continue in English.",
        "intro_results": "Here are the first results: ",
        "free": "Free",
        "greeting": "Hi! Welcome to FannFlow. How can I help you today? You can ask me to sort events A to Z, filter by category, or open an event’s details.",
        "how_are_you": "I’m doing great, thanks! What would you like to do with events today?",
        "thanks": "You’re welcome! Let me know if there’s anything else I can do.",
        "goodbye": "See you soon! Come back anytime you need help.",
        "ack": "Got it! Tell me what you’d like to do next: sort A to Z, filter events, or open an event’s details.",
        "capabilities": (
            "I’m FannFlow’s voice agent! I can run your voice or text commands:\n"
            "• Sort and filter events (e.g. A to Z, this month, free)\n"
            "• Open an event’s details or tell you its price, date, and location\n"
            "• Open the calendar, registration page, or your tickets\n"
            "• Reply in French, English, or Tunisian Derja."
        ),
        "fallback": "I didn’t quite catch that. Would you like to search events, sort them A to Z, or open a specific event?",
        "info_price": "For “{title}”, the Standard ticket is {std} and the VIP ticket is {vip}.",
        "info_date": "“{title}” takes place from {start} to {end}.",
        "info_location": "“{title}” is held at {location}.",
        "info_capacity": "“{title}” has {capacity} seats ({age}). Registration closes on {deadline}.",
        "info_program": "The program for “{title}” includes: {program}.",
        "info_program_empty": "The detailed program for “{title}” isn’t published yet.",
        "action_filter": "Filters applied",
        "action_sort": "Sorted: {sort_label}",
        "action_open_event": "Opening: {title}",
        "action_register": "Registering: {title}",
        "action_nav": "Navigation",
        "action_reset": "Filters cleared",
        "action_calendar": "Calendar updated",
        "action_scroll": "Scrolled",
        "action_close": "Assistant closed",
        "action_lang": "Language: English",
    },
    "tn": {
        "found": "لقيت {count} تظاهرة منشورة.",
        "empty": "ما لقيتش تظاهرات منشورة توافق البحث هذا.",
        "help": (
            "نجم نلوّج على التظاهرات المنشورة حسب الوقت، الصنف ولا البلاصة. "
            "مثال: «التظاهرات متاع الشهر هذا»."
        ),
        "catalogue": "شوف النتائج الكل",
        "sorted_done": "مريقل! رتبتلك التظاهرات حسب {sort_label} ({count} نتيجة).",
        "filtered_done": "لقيت {count} تظاهرة منشورة وطبّقت الفلتر.",
        "filtered_sorted_done": "مريقل! فلترت ورتبت التظاهرات حسب {sort_label} ({count} نتيجة).",
        "reset_done": "نحّيت الفلاتر الكل ورجّعت البحث مالأول.",
        "opening_event": "توا نحلك تفاصيل تظاهرة «{title}».",
        "event_not_found": "ما لقيتش تظاهرة منشورة بالاسم هذا.",
        "event_not_found_hint": "هاو التظاهرات المتوفرة:",
        "opening_registration": "توا نحلك صفحة التسجيل متاع «{title}».",
        "opening_registration_login": "يلزمك تسجل الدخول باش تسجل في «{title}». توا نهزك لصفحة الدخول.",
        "nav_home": "توا نرجعك للصفحة الرئيسية.",
        "nav_events": "توا نحلك قائمة التظاهرات الكل.",
        "nav_calendar": "توا نوريك الرزنامة متاع التظاهرات.",
        "nav_calendar_month": "هاو رزنامة شهر {month}.",
        "nav_my_space": "توا نحلك مساحتك وتذاكرك.",
        "nav_my_space_login": "يلزمك تدخل لحسابك باش تشوف تذاكرك. توا نهزك.",
        "scroll_down": "توا نهبطلك لتحت.",
        "scroll_up": "توا نطلعلك لفوق.",
        "close": "باهي، نسكر المساعد. بالسلامة!",
        "lang_switched": "مريقل، توا نحكي معاك بالتونسي.",
        "intro_results": "هاو أول النتائج: ",
        "free": "بلاش",
        "greeting": "عسلامة! مرحبا بيك في FannFlow. كيفاش نجم نعاونك اليوم؟ تنجم تقولي مثلاً نرتب التظاهرات من A ل Z، ولا نحلك تفاصيل تظاهرة.",
        "how_are_you": "لاباس الحمد لله، يعيشك! شنوة تحب تعمل اليوم في التظاهرات؟",
        "thanks": "بلا مزية، يعيشك! كان تحب حاجة أخرى أنا هنا ديما.",
        "goodbye": "بالسلامة! إن شاء الله تعجبك التظاهرات، نرجعلك وقت ما تحب.",
        "ack": "مريقل! قلي شنوة تحب نعمل توة: نلوّج على تظاهرة، نرتبهم من A ل Z، ولا نحلك تفاصيل وحدة منهم؟",
        "capabilities": (
            "أنا الوكيل الصوتي متاع FannFlow! نجم ننفذ أوامرك بالصوت ولا بالكتابة:\n"
            "• نرتب ونفلتر التظاهرات (مثال: من A ل Z، هذا الشهر، ببلاش)\n"
            "• نحلك تفاصيل أي تظاهرة ولا نقولك السوم، الوقت والبلاصة\n"
            "• نهزك للرزنامة، صفحة التسجيل ولا تذاكرك\n"
            "• نحكي بالفرنسي، الإنجليزي ولا الدارجة التونسية."
        ),
        "fallback": "ما فهمتكش مليح. تحب نلوّج على التظاهرات، نرتبهم من A ل Z، ولا نحلك تفاصيل تظاهرة معينة؟",
        "info_price": "بالنسبة ل«{title}»، تذكرة Standard بـ {std} وتذكرة VIP بـ {vip}.",
        "info_date": "«{title}» تكون من {start} حتى {end}.",
        "info_location": "«{title}» تصير في {location}.",
        "info_capacity": "«{title}» فيها {capacity} بلاصة ({age}). آخر أجل للتسجيل {deadline}.",
        "info_program": "برنامج «{title}» فيه: {program}.",
        "info_program_empty": "البرنامج المفصل متاع «{title}» مازال ما تهبطش.",
        "action_filter": "تم تطبيق الفلتر",
        "action_sort": "الترتيب: {sort_label}",
        "action_open_event": "فتح: {title}",
        "action_register": "تسجيل: {title}",
        "action_nav": "تنقل",
        "action_reset": "تم مسح الفلاتر",
        "action_calendar": "تحديث الرزنامة",
        "action_scroll": "تحريك الصفحة",
        "action_close": "تم غلق المساعد",
        "action_lang": "اللغة: دارجة تونسية",
    },
}

MONTH_DISPLAY = {
    "fr": ("", "janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"),
    "en": ("", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"),
    "tn": ("", "جانفي", "فيفري", "مارس", "أفريل", "ماي", "جوان", "جويلية", "أوت", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"),
}

STOP_WORDS = {
    "le", "la", "les", "l", "de", "du", "des", "d", "un", "une", "a", "au", "aux", "en",
    "et", "ou", "me", "moi", "mon", "ma", "mes", "sur", "pour", "par", "dans", "ce", "cet",
    "cette", "ces", "est", "sont", "qui", "que", "quoi", "quel", "quels", "quelle", "quelles",
    "the", "of", "to", "for", "on", "in", "at", "is", "are", "show", "open", "tell", "about",
    "detail", "details", "event", "events", "evenement", "evenements", "evenemet", "evenemets",
    "filtre", "filtrer", "trie", "trier", "affiche", "montre", "ouvre", "voir", "info", "infos",
    "information", "informations", "fiche", "page", "please", "stp", "svp", "brabbi", "mta3",
    "meta3", "el", "il", "al", "fi", "men", "mn", "li", "w", "warrini", "warini", "7el", "hel",
    "ratteb", "rattebli", "inscri", "sajel", "sajelni", "prix", "price", "tarif", "soum", "date",
    "quand", "when", "where", "lieu", "location", "programme", "program", "combien", "how",
    "much", "billet", "ticket", "tickets", "gratuit", "free", "blach", "blech", "تظاهرة",
    "تظاهرات", "تفاصيل", "ديتاي", "متاع", "وريني", "حل", "افتح", "اعطيني", "أعطيني", "قداش",
    "وقتاش", "وين", "برنامج", "سجلني", "في", "على", "من", "الى", "ل", "و",
}


def _normalize(value):
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(value).casefold())
    plain = "".join(
        character
        for character in decomposed
        if not unicodedata.combining(character)
    )
    # Harmonise Arabic character variants for reliable matching.
    plain = (
        plain.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ة", "ه")
        .replace("ى", "ي")
        .replace("ؤ", "و")
        .replace("ئ", "ي")
    )
    plain = re.sub(r"['’`\-_.,!?;:/\\()«»\"“”]", " ", plain)
    return re.sub(r"\s+", " ", plain).strip()


def _has_term(text, terms):
    for term in terms:
        normalized_term = _normalize(term)
        if not normalized_term:
            continue
        if any("\u0600" <= character <= "\u06ff" for character in normalized_term):
            if normalized_term in text:
                return True
        else:
            suffix = "s?" if len(normalized_term) >= 4 else ""
            if re.search(
                rf"(?<![a-z0-9]){re.escape(normalized_term)}{suffix}(?![a-z0-9])",
                text,
            ):
                return True
    return False


DERJA_STRONG_TERMS = (
    "aslema", "3aslema", "asslema", "aslama", "aslma", "ahla", "ahlan", "salem", "salam",
    "slm", "slama", "marhba", "mar7ba", "labes", "lebes", "ch7alek", "chahwalek", "a7welek",
    "chnawa", "chnowa", "chneya", "chniya", "chnia", "chneia", "chnouwa", "chnowwa", "chna",
    "chfamma", "chfama", "famma", "fama", "mafama", "mafamech", "thamma", "thama",
    "nheb", "n7eb", "nhebb", "a7sen", "ahsen", "chhar", "warrini", "warini", "warri",
    "ourini", "ouri", "warili", "rattebli", "ratteb", "ratebli", "rateb", "nadhem", "nadhemli",
    "filterli", "filtreli", "faltetli", "faltet", "sajelni", "sajel", "tsajel", "nsajel",
    "9ayed", "9ayedni", "n9ayed", "qayed", "wa9tech", "waqtech", "waktech", "we9tech", "wa9teh",
    "9adech", "9adeh", "b9adech", "b9adeh", "qadech", "mta3", "mte3", "meta3", "mt3",
    "blach", "blech", "fabor", "fabour", "majani", "majeni", "brabbi", "brabi", "billehi",
    "bilehi", "bilahi", "habbet", "habet", "atla3", "etla3", "tala3", "sakker", "saker",
    "arje3", "arja3", "irja3", "rja3", "lyoum", "lyom", "jem3a", "jema3a", "ghodwa", "lbareh",
    "billety", "billiety", "bahi", "behi", "behia", "bahia", "mrigel", "mrigla", "mriglin",
    "aychek", "3aychek", "y3aychek", "ya3tik", "yaatik", "sahit", "sa7it", "sa7a", "yizzi",
    "kifech", "kifach", "kifeh", "kifesh", "winek", "winou", "winha", "wini", "weyn",
    "chkoun", "choufli", "chofli", "chouf", "chof", "a3tini", "aatini", "atni", "a3ti",
    "lawejli", "lawej", "lawwej", "fatech", "farkes", "jibli", "jib", "beslema", "besslama",
    "bislema", "bisslema", "tadhahra", "tadhahret", "tathahra", "7afla", "hafla", "7aflet",
    "haflet", "sahra", "mahrajan", "ma7rajan", "warcha", "warsha", "warchat", "barnamej",
    "ma3loumet", "tafasil", "tafsil", "tafssil", "blasa", "bllasa", "blayes", "blays",
    "soum", "som", "soumhom", "ninscri", "rezervi", "nehjez", "fasakh", "fasa5", "nahi", "na7i",
    "kima", "haja", "7aja", "yaser", "yesser", "barsha", "barcha", "chwaya", "chweya",
    "ech", "ach", "3lech", "alech", "chbih", "chbik", "a3mel", "aamel", "na3mel", "a3malli",
    "taw", "tawa", "tawika", "fech", "3ala", "3la", "wela", "wala", "fou9", "fouk", "fouq",
    "louta", "lota", "hadha", "hada", "hadhi", "hathi", "elli", "eli", "mouch", "moch",
    "bech", "bach", "bch", "tounsi", "tounsia", "tonsi", "derja", "darja", "e7ki", "a7ki",
    "ehki", "ahki", "7el", "hel", "7elli", "helli", "efta7", "ifta7", "kol", "koll", "lkol",
    "elkol", "louwel", "lowel", "theni", "theleth", "jey", "jeya", "jeyin", "aghla", "agla",
    "arkhas", "arkhes", "a9rab", "aqreb", "ab3ad", "abaad", "lkit", "l9it", "lqit", "talqa",
    "tal9a", "khouya", "okhti", "yalla", "haya", "nchallah", "inchallah", "ditey", "detay",
)

ARABIZI_WORD_RE = re.compile(
    r"(?<![a-z0-9])(?!(?:\d+(?:er|ere|e|eme|st|nd|rd|th|h|m|s|d|dt)|mp3|ps4|ps5|a3|a4|b2|c1|h264)(?![a-z0-9]))"
    r"(?:[a-z]+[379][a-z]*|[a-z]*[379][a-z]{2,})(?![a-z0-9])"
)

CONVERSATIONAL_PATTERNS = (
    (
        "greeting",
        (
            "salut", "slt", "bonjour", "bjr", "bonsoir", "bsr", "coucou", "cc",
            "hello", "hi", "hey", "yo", "good morning", "good evening", "good afternoon",
            "aslema", "3aslema", "asslema", "aslama", "aslma", "ahla", "ahlan", "salam", "salem", "slm", "marhba", "mar7ba",
            "عسلامة", "السلام", "سلام", "أهلا", "اهلا", "مرحبا", "صباح الخير", "مساء الخير", "هلو", "هاي",
        ),
    ),
    (
        "how_are_you",
        (
            "ca va", "comment vas tu", "comment allez vous", "comment tu vas",
            "how are you", "how r u", "whats up", "what s up", "how s it going",
            "labes", "lebes", "ch7alek", "chahwalek", "chnowa a7welek", "chnawa a7welek", "kifech enta",
            "لاباس", "لباس", "شحالك", "شنوة احوالك", "شنوا احوالك", "كيفاش راك", "كيف حالك", "شني احوالك",
        ),
    ),
    (
        "thanks",
        (
            "merci", "merci beaucoup", "super", "parfait", "genial", "top", "bravo", "nice",
            "thank you", "thanks", "thx", "great", "awesome", "cool",
            "aychek", "3aychek", "y3aychek", "ya3tik sa7a", "ya3tik el sa7a", "sahit", "sa7it", "mrigel", "mrigla",
            "يعيشك", "يعطيك الصحة", "شكرا", "مرسي", "صحيت", "مريقل", "بارك الله فيك", "برافو",
        ),
    ),
    (
        "goodbye",
        (
            "au revoir", "a bientot", "a plus", "ciao", "bye", "goodbye", "see you", "see ya",
            "beslema", "besslama", "bislema", "bisslema", "b slema",
            "بسلامة", "بالسلامة", "باي", "إلى اللقاء",
        ),
    ),
    (
        "capabilities",
        (
            "qui es tu", "tu es qui", "tu fais quoi", "que peux tu faire", "tu peux faire quoi",
            "aide", "aide moi", "aidez moi", "help", "who are you", "what can you do",
            "what do you do", "commands", "commandes",
            "chkoun enta", "chnowa ta3mel", "chnawa ta3mel", "3awenni", "awenni",
            "شنوة تنجم تعمل", "اش تنجم تعمل", "شكون انت", "عاونني", "مساعدة", "ساعدني", "الأوامر", "الاوامر",
        ),
    ),
    (
        "ack",
        (
            "ok", "okay", "d accord", "daccord", "oui", "ouais", "non", "yep", "yes", "sure",
            "bahi", "behi", "ey", "eyh", "le", "la",
            "باهي", "ايه", "أوكي", "موافق", "تمام", "لا",
        ),
    ),
)


def _detect_conversational_intent(normalized):
    words = normalized.split()
    if not words:
        return ""
    has_task_signal = (
        bool(_sort_filter(normalized))
        or _has_term(normalized, COMMAND_VERBS)
        or _has_term(normalized, OPEN_DETAIL_TERMS)
        or _has_term(normalized, REGISTER_TERMS)
        or _has_term(normalized, FREE_TERMS)
        or _has_term(normalized, FRESH_QUESTION_TERMS)
        or bool(_detect_info_aspect(normalized))
        or any(_has_term(normalized, t) for t in DATE_TERMS.values())
        or any(_has_term(normalized, t) for t in CATEGORY_TERMS.values())
        or any(_has_term(normalized, t) for t in NAV_TERMS.values())
    )
    for intent, terms in CONVERSATIONAL_PATTERNS:
        if intent == "ack":
            normalized_terms = {_normalize(term) for term in terms}
            if normalized in normalized_terms:
                return intent
            continue
        if intent == "capabilities" and _has_term(normalized, terms):
            return intent
        if len(words) <= 5 and _has_term(normalized, terms) and not has_task_signal:
            return intent
    return ""

STRONG_ENGLISH_PHRASES = (
    "show me", "open the", "open details", "details of", "detail of", "tell me about",
    "sort events", "filter events", "find events", "list events", "all events",
    "what is", "what s", "where is", "when is", "how much", "how many", "who are",
    "give me", "take me", "go to", "scroll down", "scroll up", "close chat",
    "register me", "book ticket", "my tickets", "my space", "this month", "this weekend",
    "next month", "free events", "thank you", "good morning", "good evening", "how are you",
    "what can you do", "who are you",
)

ENGLISH_WORDS = (
    "hello", "hi", "hey", "thanks", "thank", "bye", "goodbye", "help", "please",
    "what", "which", "show", "list", "find", "month", "open", "sort", "filter",
    "details", "detail", "event", "events", "price", "when", "where", "free", "ticket",
    "tickets", "register", "calendar", "home", "scroll", "close", "upcoming", "weekend",
    "workshop", "music", "how", "are", "you", "who", "the", "this", "from", "all",
    "about", "tell", "give", "take", "can", "my", "clear", "reset", "name", "date",
    "program", "schedule", "speakers", "location", "capacity",
)

FRENCH_WORDS = (
    "salut", "bonjour", "bonsoir", "coucou", "merci", "super", "parfait", "aide",
    "quel", "quels", "quelle", "quelles", "evenement", "evenements", "evenemet",
    "filtre", "filtrer", "trie", "trier", "affiche", "afficher", "montre", "montrer",
    "ouvre", "ouvrir", "prix", "tarif", "quand", "lieu", "mois", "semaine", "gratuit",
    "gratuite", "gratuits", "billet", "billets", "inscris", "inscrire", "calendrier",
    "accueil", "descends", "monte", "ferme", "concert", "atelier", "moi", "les", "des",
    "oui", "non", "qui", "quoi", "comment", "avec", "pour", "dans", "sur", "est",
    "sont", "cette", "cet", "mon", "mes", "tout", "tous", "combien", "coute", "programme",
    "detail", "details", "fiche", "efface", "reinitialise", "plus", "par", "de", "du",
)


def _has_strong_derja(question):
    if any("\u0600" <= character <= "\u06ff" for character in question):
        return True
    normalized = _normalize(question)
    if _has_term(normalized, DERJA_STRONG_TERMS):
        return True
    return bool(ARABIZI_WORD_RE.search(normalized))


def _has_strong_english(question):
    normalized = _normalize(question)
    if _has_term(normalized, STRONG_ENGLISH_PHRASES):
        return True
    english_score = sum(1 for token in ENGLISH_WORDS if _has_term(normalized, (token,)))
    french_score = sum(1 for token in FRENCH_WORDS if _has_term(normalized, (token,)))
    return english_score >= 2 and english_score > french_score


def _detect_language(question):
    if _has_strong_derja(question):
        return "tn"
    normalized = _normalize(question)
    english_score = sum(1 for token in ENGLISH_WORDS if _has_term(normalized, (token,)))
    french_score = sum(1 for token in FRENCH_WORDS if _has_term(normalized, (token,)))
    if _has_term(normalized, STRONG_ENGLISH_PHRASES) and english_score >= french_score:
        return "en"
    if english_score > french_score and english_score >= 1:
        return "en"
    if french_score > english_score and french_score >= 1:
        return "fr"
    # Neutral short input (e.g. just "kizuna") defaults to French.
    return "fr"


def _detect_language_switch(normalized):
    for lang, terms in LANGUAGE_SWITCH_TERMS.items():
        if _has_term(normalized, terms):
            return lang
    return ""


def _sort_filter(normalized):
    for sort_key, terms in SORT_PATTERNS:
        if _has_term(normalized, terms):
            return sort_key
    return ""


def _specific_month_filter(normalized_question):
    year_match = re.search(r"(?<!\d)\d{4}(?!\d)", normalized_question)
    year = int(year_match.group()) if year_match else timezone.localdate().year
    if not 2000 <= year <= 2100:
        return ""
    for month, terms in MONTH_TERMS.items():
        if _has_term(normalized_question, terms):
            return f"{year:04d}-{month:02d}"
    return ""


def _query_filters(question, language):
    normalized = _normalize(question)
    specific_month = _specific_month_filter(normalized)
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
    sort_filter = _sort_filter(normalized)
    free_filter = "1" if _has_term(normalized, FREE_TERMS) else ""

    base_queryset = Event.objects.filter(status=Event.Status.PUBLISHED)
    location_filter = next(
        (
            location
            for location in base_queryset.exclude(location="")
            .order_by()
            .values_list("location", flat=True)
            .distinct()
            if _normalize(location) and _normalize(location) in normalized
        ),
        "",
    )
    return {
        "date": date_filter,
        "mois": specific_month,
        "categorie": category_filter,
        "status": status_filter,
        "salle": location_filter,
        "sort": sort_filter,
        "gratuit": free_filter,
        "q": "",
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


def _clean_context(raw):
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    date_filter = raw.get("date", "")
    if isinstance(date_filter, str) and date_filter in DATE_TERMS:
        cleaned["date"] = date_filter
    month_filter = raw.get("mois", "")
    if isinstance(month_filter, str) and re.fullmatch(r"\d{4}-\d{2}", month_filter):
        year, month = int(month_filter[:4]), int(month_filter[5:])
        if 2000 <= year <= 2100 and 1 <= month <= 12:
            cleaned["mois"] = month_filter
    category_filter = raw.get("categorie", "")
    if category_filter in CATEGORY_TERMS:
        cleaned["categorie"] = category_filter
    status_filter = raw.get("status", "")
    if isinstance(status_filter, str) and status_filter in STATUS_TERMS:
        cleaned["status"] = status_filter
    sort_filter = raw.get("sort", "")
    if isinstance(sort_filter, str) and sort_filter in SORT_LABELS["fr"]:
        cleaned["sort"] = sort_filter
    gratuit_filter = raw.get("gratuit", "")
    if str(gratuit_filter) in {"1", "true", "oui"}:
        cleaned["gratuit"] = "1"
    q_filter = raw.get("q", "")
    if isinstance(q_filter, str) and q_filter.strip():
        cleaned["q"] = q_filter.strip()[:100]
    location_filter = raw.get("salle", "")
    if (
        isinstance(location_filter, str)
        and location_filter
        and Event.objects.filter(
            status=Event.Status.PUBLISHED,
            location=location_filter,
        ).exists()
    ):
        cleaned["salle"] = location_filter
    return cleaned


def _is_follow_up(normalized_question, filters, context):
    if not context or _has_term(normalized_question, RESET_TERMS):
        return False
    if normalized_question.startswith(CONTINUATION_PREFIXES):
        return True
    if _has_term(normalized_question, FRESH_QUESTION_TERMS):
        return False
    return any(filters.values())


def _merge_context(question, language, context):
    filters = _query_filters(question, language)
    previous = _clean_context(context)
    if not _is_follow_up(_normalize(question), filters, previous):
        return filters
    if filters["date"]:
        previous.pop("mois", None)
    if filters["mois"]:
        previous.pop("date", None)
    for key, value in previous.items():
        if not filters.get(key):
            filters[key] = value
    return filters


def _is_command_style(normalized):
    return _has_term(normalized, COMMAND_VERBS)


def _format_price(amount, language):
    if not amount or float(amount) == 0:
        return RESPONSES[language]["free"]
    value = f"{amount:.2f}".rstrip("0").rstrip(".")
    return f"{value} DT"


def _event_summary_payload(event, language):
    return {
        "id": event.pk,
        "title": event.title,
        "start": timezone.localtime(event.start_date).strftime("%d/%m/%Y %H:%M"),
        "location": event.location,
        "category": event.category_display,
        "price_label": _format_price(event.ticket_price, language),
        "url": event.get_absolute_url(),
    }


def _event_rich_payload(event, language):
    activities = []
    for activity in event.activities.all():
        speakers = [speaker.name for speaker in activity.speakers.all()]
        activities.append(
            {
                "title": activity.title,
                "start": timezone.localtime(activity.start_time).strftime("%d/%m %H:%M"),
                "end": timezone.localtime(activity.end_time).strftime("%H:%M"),
                "room": activity.room,
                "speakers": speakers,
            }
        )
    return {
        **_event_summary_payload(event, language),
        "end": timezone.localtime(event.end_date).strftime("%d/%m/%Y %H:%M"),
        "description": event.description,
        "capacity": event.capacity,
        "ticket_price": float(event.ticket_price or 0),
        "vip_ticket_price": float(event.vip_ticket_price or 0),
        "vip_price_label": _format_price(event.vip_ticket_price, language),
        "registration_deadline": timezone.localtime(event.registration_deadline).strftime("%d/%m/%Y %H:%M"),
        "age_requirement": event.age_requirement_display,
        "registration_url": f"{reverse('registration_access:registration_request')}?{urlencode({'event_id': event.pk})}",
        "activities": activities,
    }


def _find_ordinal_event(normalized, last_events):
    if not last_events:
        return None
    for index, terms in ORDINAL_TERMS:
        if _has_term(normalized, terms) and index < len(last_events):
            item = last_events[index]
            event_id = item.get("id") if isinstance(item, dict) else None
            if isinstance(event_id, int):
                return (
                    Event.objects.select_related("venue")
                    .prefetch_related("activities__speakers")
                    .filter(pk=event_id, status=Event.Status.PUBLISHED)
                    .first()
                )
    return None


def _match_event_by_title(question):
    normalized_q = _normalize(question)
    if not normalized_q:
        return None
    events = list(
        Event.objects.filter(status=Event.Status.PUBLISHED)
        .select_related("venue")
        .prefetch_related("activities__speakers")
    )
    if not events:
        return None

    # 1. Direct normalized title substring match (prefer longest title).
    exact_matches = []
    for event in events:
        norm_title = _normalize(event.title)
        if not norm_title:
            continue
        if re.search(rf"(?<![a-z0-9]){re.escape(norm_title)}(?![a-z0-9])", normalized_q) or (
            any("\u0600" <= ch <= "\u06ff" for ch in norm_title) and norm_title in normalized_q
        ):
            exact_matches.append((len(norm_title), event))
    if exact_matches:
        exact_matches.sort(key=lambda pair: pair[0], reverse=True)
        return exact_matches[0][1]

    # 2. Content-word overlap and fuzzy similarity (handles voice typos like "kizona" -> "kizuna").
    q_tokens = [
        tok for tok in normalized_q.split()
        if len(tok) >= 3 and tok not in STOP_WORDS
    ]
    if not q_tokens:
        return None

    best_score = 0.0
    best_event = None
    for event in events:
        norm_title = _normalize(event.title)
        title_tokens = [tok for tok in norm_title.split() if len(tok) >= 2]
        if not title_tokens:
            continue

        # Token overlap ratio
        matched_tokens = 0
        fuzzy_token_scores = []
        for t_tok in title_tokens:
            if t_tok in q_tokens:
                matched_tokens += 1
                fuzzy_token_scores.append(1.0)
            else:
                token_best = max(
                    (difflib.SequenceMatcher(None, t_tok, q_tok).ratio() for q_tok in q_tokens),
                    default=0.0,
                )
                fuzzy_token_scores.append(token_best)
                if token_best >= 0.8:
                    matched_tokens += 0.85

        overlap_score = matched_tokens / max(len(title_tokens), 1)
        # Whole candidate phrase fuzzy match
        candidate_q = " ".join(q_tokens)
        phrase_ratio = difflib.SequenceMatcher(None, norm_title, candidate_q).ratio()
        max_single = max(fuzzy_token_scores, default=0.0)

        # Single-word titles (e.g. "kizuna") require a strong fuzzy match.
        if len(title_tokens) == 1:
            score = max_single if max_single >= 0.72 else 0.0
        else:
            score = max(overlap_score, phrase_ratio)
            if score < 0.52 and matched_tokens >= 1 and len(title_tokens) <= 4:
                score = max(score, 0.55 if max_single >= 0.9 and len([t for t in title_tokens if t in q_tokens and t not in {"festival", "concert", "event", "juin"}]) >= 1 else 0.0)

        if score > best_score:
            best_score = score
            best_event = event

    if best_event and best_score >= 0.62:
        return best_event
    return None


def _detect_info_aspect(normalized):
    for aspect, terms in INFO_ASPECT_TERMS.items():
        if _has_term(normalized, terms):
            return aspect
    return ""


def _resolve_target_event(question, normalized, current_event_id=None, last_events=None):
    # 1. Explicit title match takes top priority.
    matched = _match_event_by_title(question)
    if matched:
        return matched

    # 2. Ordinal match from previous assistant results ("le premier", "first one", "الأول").
    ordinal = _find_ordinal_event(normalized, last_events or [])
    if ordinal:
        return ordinal

    # 3. Deictic / contextual event currently open on screen.
    if current_event_id:
        wants_current = (
            _has_term(normalized, DEICTIC_EVENT_TERMS)
            or bool(_detect_info_aspect(normalized))
            or _has_term(normalized, REGISTER_TERMS)
        )
        if wants_current:
            return (
                Event.objects.select_related("venue")
                .prefetch_related("activities__speakers")
                .filter(pk=current_event_id, status=Event.Status.PUBLISHED)
                .first()
            )
    return None


def _build_event_info_response(event, aspect, language, extra_actions=None):
    response = RESPONSES[language]
    rich = _event_rich_payload(event, language)
    location = (
        f"{event.venue.name}, {event.venue.city}"
        if event.venue
        else event.location
    )
    if aspect == "price":
        answer = response["info_price"].format(
            title=event.title,
            std=rich["price_label"],
            vip=rich["vip_price_label"],
        )
    elif aspect == "date":
        answer = response["info_date"].format(
            title=event.title,
            start=rich["start"],
            end=rich["end"],
        )
    elif aspect == "location":
        answer = response["info_location"].format(
            title=event.title,
            location=location,
        )
    elif aspect == "capacity":
        answer = response["info_capacity"].format(
            title=event.title,
            capacity=event.capacity,
            age=rich["age_requirement"],
            deadline=rich["registration_deadline"],
        )
    elif aspect == "program":
        if rich["activities"]:
            snippets = [
                f"{act['title']} ({act['start']})"
                for act in rich["activities"][:4]
            ]
            answer = response["info_program"].format(
                title=event.title,
                program=", ".join(snippets),
            )
        else:
            answer = response["info_program_empty"].format(title=event.title)
    else:
        answer = response["opening_event"].format(title=event.title)

    actions = list(extra_actions or [])
    if not aspect:
        actions.append(
            {
                "type": "open_event",
                "url": event.get_absolute_url(),
                "event_id": event.pk,
                "title": event.title,
                "label": response["action_open_event"].format(title=event.title),
                "auto_execute": True,
            }
        )
    primary = actions[-1] if actions else None

    suggestions_by_lang = {
        "fr": ["Quel est le prix ?", "Inscris-moi", "Tous les événements"],
        "en": ["What’s the price?", "Register me", "All events"],
        "tn": ["قداش السوم؟", "سجلني", "التظاهرات الكل"],
    }
    return {
        "answer": answer,
        "spoken": answer,
        "events": [_event_summary_payload(event, language)],
        "event": rich,
        "total": 1,
        "filter_url": event.get_absolute_url(),
        "catalogue_label": (
            {"fr": "Voir la fiche complète", "en": "View full details", "tn": "شوف التفاصيل الكل"}[language]
        ),
        "language": language,
        "filters": {},
        "suggestions": suggestions_by_lang[language],
        "intent": "open_event" if not aspect else f"event_info_{aspect}",
        "action": primary,
        "actions": actions,
        "action_executed_label": primary["label"] if primary else "",
    }


def _follow_up_suggestions(language, filters):
    text = {
        "fr": {
            "sort_az": "Trier de A à Z",
            "music": "Et les concerts",
            "workshop": "Et les ateliers",
            "weekend": "Et ce week-end",
            "reset": "Nouvelle recherche",
        },
        "en": {
            "sort_az": "Sort A to Z",
            "music": "And music",
            "workshop": "And workshops",
            "weekend": "And this weekend",
            "reset": "New search",
        },
        "tn": {
            "sort_az": "رتب من A ل Z",
            "music": "و حفلة",
            "workshop": "و ورشة",
            "weekend": "و الويكاند",
            "reset": "بحث جديد",
        },
    }[language]
    ideas = []
    if filters.get("sort") != "title":
        ideas.append(text["sort_az"])
    if not filters.get("date") and not filters.get("mois"):
        ideas.append(text["weekend"])
    if filters.get("categorie") != Event.Category.MUSIC:
        ideas.append(text["music"])
    else:
        ideas.append(text["workshop"])
    ideas.append(text["reset"])
    return ideas[:3]


def _extract_search_keyword(question):
    """Extract a clean search keyword when the user says 'search for X' / 'cherche X'."""
    patterns = (
        r"(?:cherche|chercher|trouve|recherche|search for|find|look for|لوّج على|لوج على|lawej 3la)\s+(.+)$",
    )
    for pattern in patterns:
        match = re.search(pattern, question, flags=re.IGNORECASE)
        if match:
            candidate = match.group(1).strip(" .?!\"'«»“”")
            if candidate and len(candidate) >= 2:
                return candidate[:80]
    return ""


def _optional_llm_plan(question, language, current_event_id=None):
    """Optional OpenAI-compatible intent planner; skipped if no API URL is configured."""
    api_url = getattr(settings, "AI_EVENT_ARCHITECT_API_URL", "")
    if not api_url:
        return None
    published = list(
        Event.objects.filter(status=Event.Status.PUBLISHED)
        .values("id", "title", "category", "location")[:40]
    )
    system_prompt = (
        "You are an intent router for FannFlow's cultural events voice agent. "
        "Respond ONLY with a valid JSON object matching this schema: "
        '{"intent":"filter|open_event|event_info|register|navigate|reset|help",'
        '"event_id":int|null,"aspect":"price|date|location|program|capacity|",'
        '"sort":"title|title_desc|date|date_desc|price|price_desc|",'
        '"date":"aujourdhui|week-end|semaine|mois|",'
        '"categorie":"hackathon|music_festival|film_festival|conference|cultural|workshop|",'
        '"gratuit":bool,"target":"home|events|calendar|my_space|"}. '
        "Support French, English, and Tunisian Derja (Arabic and Arabizi). "
        "Never invent event IDs; only use IDs from the provided list."
    )
    user_payload = json.dumps(
        {
            "message": question,
            "language": language,
            "current_event_id": current_event_id,
            "events": published,
        },
        ensure_ascii=False,
    )
    payload = json.dumps(
        {
            "model": getattr(settings, "AI_EVENT_ARCHITECT_MODEL", "gpt-4o-mini"),
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_payload},
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    api_key = getattr(settings, "AI_EVENT_ARCHITECT_API_KEY", "")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = Request(api_url, data=payload, headers=headers, method="POST")
    try:
        with urlopen(request, timeout=min(getattr(settings, "AI_EVENT_ARCHITECT_TIMEOUT", 10), 8)) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        return parsed if isinstance(parsed, dict) else None
    except (HTTPError, URLError, TimeoutError, OSError, KeyError, IndexError, ValueError, TypeError):
        return None


def _build_queryset_and_results(filters, language, respect_upcoming_default=True):
    queryset = Event.objects.filter(status=Event.Status.PUBLISHED).select_related("venue")
    if filters.get("q"):
        queryset = queryset.filter(
            Q(title__icontains=filters["q"])
            | Q(description__icontains=filters["q"])
            | Q(location__icontains=filters["q"])
        )
    if filters.get("mois"):
        year, month = (int(part) for part in filters["mois"].split("-"))
        first_day = date(year, month, 1)
        last_day = (first_day.replace(day=28) + timedelta(days=4)).replace(day=1)
        current_timezone = timezone.get_current_timezone()
        start = timezone.make_aware(datetime.combine(first_day, time.min), current_timezone)
        end = timezone.make_aware(datetime.combine(last_day, time.min), current_timezone)
        queryset = queryset.filter(start_date__gte=start, start_date__lt=end)
    elif filters.get("date"):
        start, end = _date_bounds(filters["date"], timezone.localdate())
        queryset = queryset.filter(start_date__gte=start, start_date__lt=end)
    if filters.get("categorie"):
        queryset = queryset.filter(category=filters["categorie"])
    if filters.get("salle"):
        queryset = queryset.filter(location=filters["salle"])
    if filters.get("gratuit") == "1":
        queryset = queryset.filter(ticket_price=0)
    if filters.get("status"):
        now = timezone.now()
        status_filters = {
            "upcoming": Q(start_date__gt=now),
            "ongoing": Q(start_date__lte=now, end_date__gte=now),
            "completed": Q(end_date__lt=now),
        }
        queryset = queryset.filter(status_filters[filters["status"]])
    elif (
        respect_upcoming_default
        and not filters.get("date")
        and not filters.get("mois")
        and not filters.get("sort")
        and not filters.get("q")
        and not filters.get("gratuit")
    ):
        queryset = queryset.filter(start_date__gt=timezone.now())

    sort_key = filters.get("sort", "")
    if sort_key == "title":
        queryset = queryset.order_by(Lower("title"), "pk")
    elif sort_key == "title_desc":
        queryset = queryset.order_by(Lower("title").desc(), "pk")
    elif sort_key == "date_desc":
        queryset = queryset.order_by("-start_date", "pk")
    elif sort_key == "price":
        queryset = queryset.order_by("ticket_price", "start_date", "pk")
    elif sort_key == "price_desc":
        queryset = queryset.order_by("-ticket_price", "start_date", "pk")
    else:
        queryset = queryset.order_by("start_date", "title")

    total = queryset.count()
    events = [_event_summary_payload(event, language) for event in queryset[:MAX_RESULTS]]
    return total, events


def _build_catalog_url(filters, respect_upcoming_default=True):
    catalog_filters = {key: value for key, value in filters.items() if value}
    if filters.get("mois"):
        catalog_filters.pop("date", None)
    if (
        respect_upcoming_default
        and not filters.get("date")
        and not filters.get("mois")
        and not filters.get("status")
        and not filters.get("sort")
        and not filters.get("q")
        and not filters.get("gratuit")
    ):
        catalog_filters["status"] = "upcoming"
    filter_url = reverse("core:events")
    if catalog_filters:
        filter_url = f"{filter_url}?{urlencode(catalog_filters)}"
    return filter_url


def answer_event_question(
    question,
    language="auto",
    context=None,
    *,
    current_path="",
    current_event_id=None,
    last_events=None,
    user=None,
):
    """Act as an integrated voice/text agent over published events and front-office routes."""
    if language == "auto":
        language = _detect_language(question)
    elif language != "tn" and _has_strong_derja(question):
        # Always mirror Tunisian Derja (Arabic script or Arabizi) even if the dropdown stayed on FR/EN.
        language = "tn"
    elif language == "fr" and _has_strong_english(question):
        # Also switch cleanly to English when the user writes a clearly English sentence.
        language = "en"
    if language not in RESPONSES:
        raise ValueError("Unsupported assistant language.")

    normalized = _normalize(question)
    extra_actions = []

    # 1. Explicit language switch (can be standalone or combined with a command).
    switched_lang = _detect_language_switch(normalized)
    if switched_lang and switched_lang in RESPONSES:
        language = switched_lang
        extra_actions.append(
            {
                "type": "set_language",
                "language": language,
                "label": RESPONSES[language]["action_lang"],
                "auto_execute": True,
            }
        )

    response = RESPONSES[language]
    is_on_events_page = current_path.rstrip("/") == reverse("core:events").rstrip("/")

    # 1b. Natural conversational small-talk / greetings / capabilities (never dump event search boilerplate).
    smalltalk_intent = _detect_conversational_intent(normalized)
    if smalltalk_intent and not switched_lang:
        answer = response[smalltalk_intent]
        suggestions_map = {
            "fr": ["Trie les événements de A à Z", "Événements ce mois-ci", "Ouvre le calendrier"],
            "en": ["Sort events A to Z", "Events this month", "Open calendar"],
            "tn": ["رتب التظاهرات من A ل Z", "شنية التظاهرات؟", "وريني الرزنامة"],
        }
        return {
            "answer": answer,
            "spoken": answer,
            "events": [],
            "total": 0,
            "filter_url": "",
            "catalogue_label": response["catalogue"],
            "language": language,
            "filters": _clean_context(context),
            "suggestions": [] if smalltalk_intent == "goodbye" else suggestions_map[language],
            "intent": smalltalk_intent,
            "action": extra_actions[-1] if extra_actions else None,
            "actions": extra_actions,
            "action_executed_label": "",
        }

    # 2. Close assistant command.
    if _has_term(normalized, CLOSE_TERMS) and len(normalized.split()) <= 6:
        action = {
            "type": "close_assistant",
            "label": response["action_close"],
            "auto_execute": True,
        }
        return {
            "answer": response["close"],
            "spoken": response["close"],
            "events": [],
            "total": 0,
            "filter_url": "",
            "catalogue_label": response["catalogue"],
            "language": language,
            "filters": _clean_context(context),
            "suggestions": [],
            "intent": "close_assistant",
            "action": action,
            "actions": [*extra_actions, action],
            "action_executed_label": action["label"],
        }

    # 3. Scroll commands.
    for direction, terms in SCROLL_TERMS.items():
        if _has_term(normalized, terms) and len(normalized.split()) <= 6:
            text_key = "scroll_down" if direction == "down" else "scroll_up"
            action = {
                "type": "scroll",
                "direction": direction,
                "label": response["action_scroll"],
                "auto_execute": True,
            }
            return {
                "answer": response[text_key],
                "spoken": response[text_key],
                "events": [],
                "total": 0,
                "filter_url": "",
                "catalogue_label": response["catalogue"],
                "language": language,
                "filters": _clean_context(context),
                "suggestions": _follow_up_suggestions(language, {}),
                "intent": "scroll",
                "action": action,
                "actions": [*extra_actions, action],
                "action_executed_label": action["label"],
            }

    # 4. Reset / clear filters command.
    if _has_term(normalized, RESET_TERMS):
        action = None
        if is_on_events_page or _has_term(normalized, ("filtre", "filtres", "filter", "filters", "فيلتر", "فلتر", "فلاتر")):
            action = {
                "type": "apply_filters",
                "url": reverse("core:events"),
                "ajax": True,
                "label": response["action_reset"],
                "auto_execute": True,
                "filters": {},
            }
        total, events = _build_queryset_and_results({}, language, respect_upcoming_default=True)
        filter_url = _build_catalog_url({}, respect_upcoming_default=True)
        answer = response["help"] if "nouvelle recherche" in normalized or "new search" in normalized or "بحث جديد" in normalized else response["reset_done"]
        if action is None:
            answer = response["help"]
        actions = [*extra_actions, *([action] if action else [])]
        return {
            "answer": answer,
            "spoken": answer,
            "events": events,
            "total": total,
            "filter_url": filter_url,
            "catalogue_label": response["catalogue"],
            "language": language,
            "filters": {},
            "suggestions": _follow_up_suggestions(language, {}),
            "intent": "reset",
            "action": action,
            "actions": actions,
            "action_executed_label": action["label"] if action else "",
        }

    # 5. Pure language-switch message (no other task).
    if switched_lang and len(normalized.split()) <= 5 and not any(_query_filters(question, language).values()):
        total, events = _build_queryset_and_results({}, language)
        return {
            "answer": response["lang_switched"],
            "spoken": response["lang_switched"],
            "events": [],
            "total": total,
            "filter_url": reverse("core:events"),
            "catalogue_label": response["catalogue"],
            "language": language,
            "filters": _clean_context(context),
            "suggestions": _follow_up_suggestions(language, {}),
            "intent": "switch_language",
            "action": extra_actions[0],
            "actions": extra_actions,
            "action_executed_label": extra_actions[0]["label"],
        }

    # 6. Register / book intent for a specific event.
    if _has_term(normalized, REGISTER_TERMS):
        target_event = _resolve_target_event(
            question,
            normalized,
            current_event_id=current_event_id,
            last_events=last_events,
        )
        if target_event:
            registration_url = (
                f"{reverse('registration_access:registration_request')}?"
                f"{urlencode({'event_id': target_event.pk})}"
            )
            is_authenticated = bool(user and getattr(user, "is_authenticated", False))
            target_url = (
                registration_url
                if is_authenticated
                else f"{reverse('users_teams:login')}?{urlencode({'next': registration_url})}"
            )
            answer = (
                response["opening_registration"].format(title=target_event.title)
                if is_authenticated
                else response["opening_registration_login"].format(title=target_event.title)
            )
            action = {
                "type": "open_registration",
                "url": target_url,
                "event_id": target_event.pk,
                "title": target_event.title,
                "label": response["action_register"].format(title=target_event.title),
                "auto_execute": True,
            }
            return {
                "answer": answer,
                "spoken": answer,
                "events": [_event_summary_payload(target_event, language)],
                "event": _event_rich_payload(target_event, language),
                "total": 1,
                "filter_url": target_url,
                "catalogue_label": response["action_register"].format(title=target_event.title),
                "language": language,
                "filters": {},
                "suggestions": [],
                "intent": "register_event",
                "action": action,
                "actions": [*extra_actions, action],
                "action_executed_label": action["label"],
            }

    # 7. Calendar navigation (with optional specific month).
    specific_month = _specific_month_filter(normalized)
    if _has_term(normalized, NAV_TERMS["calendar"]):
        if specific_month:
            month_num = int(specific_month.split("-")[1])
            year_num = int(specific_month.split("-")[0])
            month_label = f"{MONTH_DISPLAY[language][month_num]} {year_num}"
            target_url = f"{reverse('core:home')}?{urlencode({'mois': specific_month})}#calendrier"
            fragment_url = f"{reverse('core:calendar')}?{urlencode({'mois': specific_month})}"
            answer = response["nav_calendar_month"].format(month=month_label)
            action = {
                "type": "calendar_month",
                "month": specific_month,
                "url": target_url,
                "fragment_url": fragment_url,
                "label": response["action_calendar"],
                "auto_execute": True,
            }
        else:
            target_url = f"{reverse('core:home')}#calendrier"
            answer = response["nav_calendar"]
            action = {
                "type": "navigate",
                "target": "calendar",
                "url": target_url,
                "label": response["action_calendar"],
                "auto_execute": True,
            }
        return {
            "answer": answer,
            "spoken": answer,
            "events": [],
            "total": 0,
            "filter_url": target_url,
            "catalogue_label": response["action_calendar"],
            "language": language,
            "filters": {},
            "suggestions": _follow_up_suggestions(language, {}),
            "intent": "calendar_month" if specific_month else "navigate_calendar",
            "action": action,
            "actions": [*extra_actions, action],
            "action_executed_label": action["label"],
        }

    # 8. Open event details or ask about a specific event (price, date, location, program, capacity).
    wants_detail = _has_term(normalized, OPEN_DETAIL_TERMS)
    info_aspect = _detect_info_aspect(normalized)
    filters_preview = _query_filters(question, language)
    has_catalog_intent = any(
        filters_preview.get(key)
        for key in ("sort", "date", "mois", "categorie", "status", "gratuit")
    )
    if (wants_detail or info_aspect) and not (
        filters_preview.get("sort") and not _match_event_by_title(question)
    ):
        # Avoid treating "show music events this month" or "show all events" as single-event lookup.
        looks_plural_list = (
            _has_term(normalized, ("tous les", "all events", "events", "evenements", "التظاهرات", "الحفلات", "الورشات"))
            and has_catalog_intent
        )
        if not looks_plural_list:
            target_event = _resolve_target_event(
                question,
                normalized,
                current_event_id=current_event_id,
                last_events=last_events,
            )
            if target_event:
                return _build_event_info_response(
                    target_event,
                    info_aspect,
                    language,
                    extra_actions=extra_actions,
                )
            # If the user clearly asked to open a specific event name that wasn't matched (and no catalog filter was given), tell them cleanly.
            if (
                wants_detail
                and not has_catalog_intent
                and not _has_term(normalized, NAV_TERMS["events"])
                and not _has_term(normalized, NAV_TERMS["home"])
                and not _has_term(normalized, NAV_TERMS["my_space"])
            ):
                available_total, available = _build_queryset_and_results({}, language, respect_upcoming_default=False)
                hint = f" {response['event_not_found_hint']}" if available else ""
                answer = f"{response['event_not_found']}{hint}"
                return {
                    "answer": answer,
                    "spoken": _spoken_answer(language, answer, available),
                    "events": available,
                    "total": available_total,
                    "filter_url": reverse("core:events"),
                    "catalogue_label": response["catalogue"],
                    "language": language,
                    "filters": {},
                    "suggestions": [ev["title"] for ev in available[:3]] or _follow_up_suggestions(language, {}),
                    "intent": "event_not_found",
                    "action": extra_actions[-1] if extra_actions else None,
                    "actions": extra_actions,
                    "action_executed_label": "",
                }

    # 9. General page navigation commands (home, my space, all events).
    if _has_term(normalized, NAV_TERMS["my_space"]):
        is_authenticated = bool(user and getattr(user, "is_authenticated", False))
        target_url = reverse("core:my_space")
        answer = response["nav_my_space"] if is_authenticated else response["nav_my_space_login"]
        action = {
            "type": "navigate",
            "target": "my_space",
            "url": target_url,
            "label": response["action_nav"],
            "auto_execute": True,
        }
        return {
            "answer": answer,
            "spoken": answer,
            "events": [],
            "total": 0,
            "filter_url": target_url,
            "catalogue_label": response["action_nav"],
            "language": language,
            "filters": {},
            "suggestions": [],
            "intent": "navigate_my_space",
            "action": action,
            "actions": [*extra_actions, action],
            "action_executed_label": action["label"],
        }

    if _has_term(normalized, NAV_TERMS["home"]) and not has_catalog_intent:
        target_url = reverse("core:home")
        action = {
            "type": "navigate",
            "target": "home",
            "url": target_url,
            "label": response["action_nav"],
            "auto_execute": True,
        }
        return {
            "answer": response["nav_home"],
            "spoken": response["nav_home"],
            "events": [],
            "total": 0,
            "filter_url": target_url,
            "catalogue_label": response["action_nav"],
            "language": language,
            "filters": {},
            "suggestions": _follow_up_suggestions(language, {}),
            "intent": "navigate_home",
            "action": action,
            "actions": [*extra_actions, action],
            "action_executed_label": action["label"],
        }

    # 10. Event search / filter / sort (including follow-up context).
    filters = _merge_context(question, language, context)
    has_structured_filter = any(
        filters.get(key)
        for key in ("date", "mois", "categorie", "salle", "status", "gratuit", "sort")
    )

    if not has_structured_filter:
        # Try explicit keyword search like "cherche jazz" or "find rock".
        keyword = _extract_search_keyword(question)
        if keyword:
            filters["q"] = keyword
            has_structured_filter = True

    if not has_structured_filter:
        # Try direct event title match even without "open"/"detail" verb (e.g. just saying "kizuna").
        direct_event = _match_event_by_title(question)
        if direct_event and len(normalized.split()) <= 5:
            return _build_event_info_response(
                direct_event,
                "",
                language,
                extra_actions=extra_actions,
            )

    if not has_structured_filter and _has_term(normalized, NAV_TERMS["events"]):
        total, events = _build_queryset_and_results({}, language, respect_upcoming_default=False)
        action = {
            "type": "apply_filters",
            "url": reverse("core:events"),
            "ajax": True,
            "label": response["action_nav"],
            "auto_execute": True,
            "filters": {},
        }
        return {
            "answer": response["nav_events"],
            "spoken": _spoken_answer(language, response["nav_events"], events),
            "events": events,
            "total": total,
            "filter_url": reverse("core:events"),
            "catalogue_label": response["catalogue"],
            "language": language,
            "filters": {},
            "suggestions": _follow_up_suggestions(language, {}),
            "intent": "navigate_events",
            "action": action,
            "actions": [*extra_actions, action],
            "action_executed_label": action["label"],
        }

    # 11. Optional LLM fallback for complex natural phrasing if configured.
    if not has_structured_filter and not _has_term(normalized, FRESH_QUESTION_TERMS):
        llm_plan = _optional_llm_plan(question, language, current_event_id=current_event_id)
        if llm_plan:
            llm_intent = llm_plan.get("intent")
            if llm_intent in {"open_event", "event_info", "register"} and isinstance(llm_plan.get("event_id"), int):
                llm_event = (
                    Event.objects.select_related("venue")
                    .prefetch_related("activities__speakers")
                    .filter(pk=llm_plan["event_id"], status=Event.Status.PUBLISHED)
                    .first()
                )
                if llm_event:
                    if llm_intent == "register":
                        registration_url = (
                            f"{reverse('registration_access:registration_request')}?"
                            f"{urlencode({'event_id': llm_event.pk})}"
                        )
                        is_authenticated = bool(user and getattr(user, "is_authenticated", False))
                        target_url = (
                            registration_url
                            if is_authenticated
                            else f"{reverse('users_teams:login')}?{urlencode({'next': registration_url})}"
                        )
                        action = {
                            "type": "open_registration",
                            "url": target_url,
                            "event_id": llm_event.pk,
                            "title": llm_event.title,
                            "label": response["action_register"].format(title=llm_event.title),
                            "auto_execute": True,
                        }
                        answer = (
                            response["opening_registration"].format(title=llm_event.title)
                            if is_authenticated
                            else response["opening_registration_login"].format(title=llm_event.title)
                        )
                        return {
                            "answer": answer,
                            "spoken": answer,
                            "events": [_event_summary_payload(llm_event, language)],
                            "event": _event_rich_payload(llm_event, language),
                            "total": 1,
                            "filter_url": target_url,
                            "catalogue_label": action["label"],
                            "language": language,
                            "filters": {},
                            "suggestions": [],
                            "intent": "register_event",
                            "action": action,
                            "actions": [*extra_actions, action],
                            "action_executed_label": action["label"],
                        }
                    aspect = llm_plan.get("aspect", "")
                    if aspect not in INFO_ASPECT_TERMS:
                        aspect = ""
                    return _build_event_info_response(
                        llm_event,
                        aspect if llm_intent == "event_info" else "",
                        language,
                        extra_actions=extra_actions,
                    )
            if llm_intent == "filter":
                if llm_plan.get("sort") in SORT_LABELS["fr"]:
                    filters["sort"] = llm_plan["sort"]
                if llm_plan.get("date") in DATE_TERMS:
                    filters["date"] = llm_plan["date"]
                if llm_plan.get("categorie") in CATEGORY_TERMS:
                    filters["categorie"] = llm_plan["categorie"]
                if llm_plan.get("gratuit"):
                    filters["gratuit"] = "1"
                has_structured_filter = any(filters.values())

    has_filter = any(
        filters.get(key)
        for key in ("date", "mois", "categorie", "salle", "status", "gratuit", "q")
    )
    sort_key = filters.get("sort", "")

    # 12. If the user didn't ask an event/search question at all, respond conversationally instead of dumping results.
    is_generic_event_query = _has_term(normalized, FRESH_QUESTION_TERMS)
    if not has_filter and not sort_key and not is_generic_event_query:
        answer = response["fallback"]
        return {
            "answer": answer,
            "spoken": answer,
            "events": [],
            "total": 0,
            "filter_url": "",
            "catalogue_label": response["catalogue"],
            "language": language,
            "filters": _clean_context(context),
            "suggestions": _follow_up_suggestions(language, {}),
            "intent": "fallback",
            "action": extra_actions[-1] if extra_actions else None,
            "actions": extra_actions,
            "action_executed_label": "",
        }

    total, events = _build_queryset_and_results(filters, language, respect_upcoming_default=True)
    filter_url = _build_catalog_url(filters, respect_upcoming_default=True)
    is_command = _is_command_style(normalized) or bool(sort_key)

    if sort_key and has_filter:
        sort_label = SORT_LABELS[language][sort_key]
        answer = response["filtered_sorted_done"].format(
            sort_label=sort_label,
            count=total,
            plural="" if total == 1 else "s",
        )
        action_label = response["action_sort"].format(sort_label=sort_label)
        intent = "filter_and_sort_events"
    elif sort_key:
        sort_label = SORT_LABELS[language][sort_key]
        answer = response["sorted_done"].format(
            sort_label=sort_label,
            count=total,
            plural="" if total == 1 else "s",
        )
        action_label = response["action_sort"].format(sort_label=sort_label)
        intent = "sort_events"
    elif has_filter and is_command:
        answer = (
            response["filtered_done"].format(
                count=total,
                plural="" if total == 1 else "s",
            )
            if total
            else response["empty"]
        )
        action_label = response["action_filter"]
        intent = "filter_events"
    else:
        answer = (
            response["found"].format(
                count=total,
                plural="" if total == 1 else "s",
            )
            if total
            else response["empty"]
        )
        if not has_filter:
            answer = f"{answer} {response['help']}" if total else response["help"]
        action_label = response["action_filter"] if has_filter else ""
        intent = "search_events" if has_filter else "help"

    should_execute = bool((has_filter or sort_key) and (is_command or is_on_events_page))
    action = None
    if has_filter or sort_key:
        action = {
            "type": "apply_filters",
            "url": filter_url,
            "ajax": True,
            "label": action_label or response["action_filter"],
            "auto_execute": should_execute,
            "filters": {key: value for key, value in filters.items() if value},
        }
    actions = [*extra_actions, *([action] if action else [])]

    return {
        "answer": answer,
        "spoken": _spoken_answer(language, answer, events),
        "events": events,
        "total": total,
        "filter_url": filter_url,
        "catalogue_label": response["catalogue"],
        "language": language,
        "filters": {key: value for key, value in filters.items() if value},
        "suggestions": _follow_up_suggestions(language, filters),
        "intent": intent,
        "action": action,
        "actions": actions,
        "action_executed_label": action["label"] if (action and should_execute) else "",
    }


def _spoken_answer(language, answer, events):
    """Short text meant to be read aloud, including the first event titles."""
    if not events:
        return answer
    snippets = [
        f"{event['title']}, {event['start']}, {event['location']}"
        for event in events[:3]
    ]
    intro = RESPONSES[language]["intro_results"]
    return f"{answer} {intro}{' ; '.join(snippets)}."
