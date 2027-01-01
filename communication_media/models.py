import os
import secrets
import uuid
from datetime import timedelta

from django.core.validators import RegexValidator
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone


phone_validator = RegexValidator(
    regex=r"^\+?[0-9][0-9 .()\-]{5,19}$",
    message=(
        "Saisissez un numéro valide : chiffres, espaces, points, tirets "
        "ou parenthèses, avec un « + » facultatif au début."
    ),
)


class MediaContact(models.Model):
    """Contact de l'annuaire presse (entité « Contact média » du module 6).

    Le contact est indépendant des événements : aucun lien vers Event.
    """

    class Role(models.TextChoices):
        JOURNALIST = "journaliste", "Journaliste"
        EDITOR = "redaction", "Rédaction en chef"
        PHOTOGRAPHER = "photographe", "Photographe"
        VIDEOGRAPHER = "videaste", "Vidéaste"
        PRESS_OFFICER = "attache_presse", "Attaché·e de presse"
        INFLUENCER = "influenceur", "Influenceur·se"
        OTHER = "autre", "Autre"

    name = models.CharField("nom", max_length=150)
    organization = models.CharField("organisation", max_length=150, blank=True)
    email = models.EmailField("adresse e-mail", max_length=254, blank=True)
    phone = models.CharField(
        "téléphone", max_length=20, blank=True, validators=[phone_validator]
    )
    role = models.CharField(
        "rôle", max_length=20, choices=Role.choices, default=Role.JOURNALIST
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    updated_at = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        verbose_name = "contact média"
        verbose_name_plural = "contacts médias"
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("communication_media:media_contact_detail", args=[self.pk])

    @property
    def phone_href(self):
        """Numéro sans séparateurs, pour un lien ``tel:``."""
        return "".join(ch for ch in self.phone if ch.isdigit() or ch == "+")


# --- Liens vers les événements ---------------------------------------------
#
# Communication, Média, Dossier de presse et Publication sont rattachés à un
# événement (Id_event du cahier des charges) par une vraie clé étrangère vers
# ``events_program.Event``.
#
# - La colonne accepte NULL : les lignes créées avant l'intégration d'Event
#   (migration 0002) restent valides. Les formulaires, eux, exigent un
#   événement : toute création ou modification en choisit un.
# - SET_NULL à la suppression : le module Événements supprime ses événements
#   par ``delete()`` sans gérer d'erreur ; PROTECT y provoquerait une erreur
#   500 et CASCADE effacerait les contenus de communication sans prévenir.


def event_link(related_name):
    return models.ForeignKey(
        "events_program.Event",
        verbose_name="événement",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name=related_name,
    )


class Communication(models.Model):
    """Communiqué ou contenu officiel (entité « Communication »)."""

    class Type(models.TextChoices):
        PRESS_RELEASE = "communique", "Communiqué de presse"
        ANNOUNCEMENT = "annonce", "Annonce officielle"
        NEWSLETTER = "newsletter", "Newsletter"
        INFORMATION = "note", "Note d’information"
        INVITATION = "invitation", "Invitation presse"
        CORRECTION = "rectificatif", "Rectificatif"

    class Language(models.TextChoices):
        FRENCH = "fr", "Français"
        ARABIC = "ar", "Arabe"
        ENGLISH = "en", "Anglais"

    class Status(models.TextChoices):
        DRAFT = "brouillon", "Brouillon"
        VALIDATED = "valide", "Validé"
        PUBLISHED = "publie", "Publié"
        ARCHIVED = "archive", "Archivé"

    title = models.CharField("titre", max_length=200)
    content = models.TextField("contenu")
    type = models.CharField(
        "type", max_length=20, choices=Type.choices, default=Type.PRESS_RELEASE
    )
    language = models.CharField(
        "langue", max_length=2, choices=Language.choices, default=Language.FRENCH
    )
    status = models.CharField(
        "statut", max_length=12, choices=Status.choices, default=Status.DRAFT
    )
    publication_date = models.DateTimeField("date de publication", null=True, blank=True)
    event = event_link("communications")
    created_at = models.DateTimeField("créée le", auto_now_add=True)
    updated_at = models.DateTimeField("modifiée le", auto_now=True)

    class Meta:
        verbose_name = "communication"
        verbose_name_plural = "communications"
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("communication_media:communication_detail", args=[self.pk])

    # Règle métier : on n'archive qu'un contenu déjà publié. Un brouillon ou
    # un contenu validé n'a jamais été diffusé : il n'y a rien à archiver.
    ONLY_PUBLISHED_CAN_BE_ARCHIVED = (
        "Seule une communication publiée peut être archivée. "
        "Publiez-la d’abord, ou supprimez-la si elle n’est plus utile."
    )

    @property
    def can_be_archived(self):
        return self.status == self.Status.PUBLISHED

    # --- Points communs avec Publication (Effet Domino, Bouton Pause) -------

    @property
    def is_rectification(self):
        """Un rectificatif cite l'ancienne information et reste autorisé
        pendant une pause."""
        return self.type == self.Type.CORRECTION

    @property
    def is_online(self):
        """Déjà diffusée : le texte ne se corrige plus en silence."""
        return self.status in (self.Status.PUBLISHED, self.Status.ARCHIVED)

    @property
    def full_text(self):
        return f"{self.title}\n{self.content}"

    # --- Conférence Blanche -------------------------------------------------

    def open_critical_questions(self):
        return self.questions.filter(is_critical=True, answer="")


# Règles des fichiers médias, sur le modèle de la photo de profil du projet
# (extensions + taille maximale + nom aléatoire). Pillow n'étant pas installé,
# le contenu réel est contrôlé par la signature des premiers octets (forms.py).
MEGABYTE = 1024 * 1024

MEDIA_FILE_RULES = {
    "image": {"extensions": ["jpg", "jpeg", "png", "webp"], "max_size": 5 * MEGABYTE},
    "affiche": {"extensions": ["jpg", "jpeg", "png", "webp", "pdf"], "max_size": 10 * MEGABYTE},
    "video": {"extensions": ["mp4", "webm"], "max_size": 50 * MEGABYTE},
    "document": {"extensions": ["pdf", "docx"], "max_size": 10 * MEGABYTE},
}

MEDIA_EXTENSIONS = sorted(
    {ext for rule in MEDIA_FILE_RULES.values() for ext in rule["extensions"]}
)


def media_upload_to(instance, filename):
    """Nom de fichier aléatoire : le nom fourni est conservé à part."""
    extension = os.path.splitext(filename)[1].lower()
    folder = instance.media_type or "autre"
    return f"communication_media/{folder}/{uuid.uuid4().hex}{extension}"


class Media(models.Model):
    """Image, affiche, vidéo ou document (entité « Média »)."""

    class Type(models.TextChoices):
        IMAGE = "image", "Image"
        POSTER = "affiche", "Affiche"
        VIDEO = "video", "Vidéo"
        DOCUMENT = "document", "Document"

    name = models.CharField("nom", max_length=150)
    media_type = models.CharField("type", max_length=10, choices=Type.choices)
    file = models.FileField("fichier", upload_to=media_upload_to, max_length=255)
    original_filename = models.CharField(
        "nom du fichier d’origine", max_length=255, editable=False, default=""
    )
    format = models.CharField("format", max_length=10, editable=False, default="")
    size = models.PositiveBigIntegerField("taille (octets)", editable=False, default=0)
    event = event_link("media_files")
    communication = models.ForeignKey(
        Communication,
        verbose_name="communication liée",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="media",
    )
    uploaded_at = models.DateTimeField("téléversé le", auto_now_add=True)
    updated_at = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        verbose_name = "média"
        verbose_name_plural = "médias"
        ordering = ["-uploaded_at", "-pk"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("communication_media:media_detail", args=[self.pk])

    @property
    def url(self):
        """Adresse du fichier, servie par la vue protégée du module."""
        return reverse("communication_media:media_file", args=[self.pk])

    @property
    def is_image(self):
        return self.format in {"JPG", "JPEG", "PNG", "WEBP"}

    @property
    def is_video(self):
        return self.format in {"MP4", "WEBM"}

    @property
    def is_pdf(self):
        return self.format == "PDF"

    def save(self, *args, **kwargs):
        previous_name = None
        if self.pk:
            previous_name = (
                Media.objects.filter(pk=self.pk).values_list("file", flat=True).first()
            )
        # Nouveau fichier (envoi non encore écrit, ou fichier déjà écrit par
        # ``file.save(..., save=False)``) : les métadonnées sont recalculées.
        new_file = self.file and (
            not self.file._committed or self.file.name != previous_name or not self.format
        )
        if new_file:
            if not self.file._committed or not self.original_filename:
                self.original_filename = os.path.basename(self.file.name)[:255]
            self.format = os.path.splitext(self.file.name)[1].lstrip(".").upper()
            self.size = self.file.size
        super().save(*args, **kwargs)
        # Fichier remplacé : l'ancien est supprimé une fois la base à jour.
        if previous_name and previous_name != self.file.name:
            storage = self.file.storage
            transaction.on_commit(lambda: storage.delete(previous_name))

    def delete(self, *args, **kwargs):
        storage, name = self.file.storage, self.file.name
        result = super().delete(*args, **kwargs)
        if name:
            transaction.on_commit(lambda: storage.delete(name))
        return result


class PressKit(models.Model):
    """Dossier de presse (entité « Dossier de presse »)."""

    title = models.CharField("titre", max_length=200)
    description = models.TextField("description")
    event = event_link("press_kits")
    communications = models.ManyToManyField(
        Communication,
        verbose_name="communications incluses",
        blank=True,
        related_name="press_kits",
    )
    media = models.ManyToManyField(
        Media,
        verbose_name="médias inclus",
        blank=True,
        related_name="press_kits",
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    updated_at = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        verbose_name = "dossier de presse"
        verbose_name_plural = "dossiers de presse"
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("communication_media:press_kit_detail", args=[self.pk])


class Publication(models.Model):
    """Publication sur un réseau social ou un site (entité « Publication »)."""

    class Platform(models.TextChoices):
        FACEBOOK = "facebook", "Facebook"
        INSTAGRAM = "instagram", "Instagram"
        X = "x", "X (Twitter)"
        LINKEDIN = "linkedin", "LinkedIn"
        TIKTOK = "tiktok", "TikTok"
        YOUTUBE = "youtube", "YouTube"
        TELEGRAM = "telegram", "Telegram"
        WEBSITE = "site_web", "Site web FannFlow"
        OTHER = "autre", "Autre"

    class Status(models.TextChoices):
        DRAFT = "brouillon", "Brouillon"
        SCHEDULED = "programmee", "Programmée"
        PUBLISHED = "publiee", "Publiée"
        CANCELLED = "annulee", "Annulée"

    CONTENT_MAX_LENGTH = 5000
    # Limite de caractères imposée par certaines plateformes.
    # Telegram accepte 4 096 caractères, dont le lien suivi ajouté à l'envoi.
    PLATFORM_MAX_LENGTH = {"x": 280, "telegram": 3900}
    # Écart minimal entre deux publications sur la même plateforme : au-delà
    # de deux messages rapprochés, l'algorithme des réseaux pénalise le compte
    # et les abonnés ne voient qu'un des deux messages.
    MIN_GAP = timedelta(hours=1)

    platform = models.CharField("plateforme", max_length=12, choices=Platform.choices)
    event = event_link("publications")
    content = models.TextField("contenu", max_length=CONTENT_MAX_LENGTH)
    publication_date = models.DateTimeField("date de publication")
    status = models.CharField(
        "statut", max_length=12, choices=Status.choices, default=Status.DRAFT
    )
    is_rectification = models.BooleanField("rectificatif ou annonce d’annulation", default=False)
    created_at = models.DateTimeField("créée le", auto_now_add=True)
    updated_at = models.DateTimeField("modifiée le", auto_now=True)

    class Meta:
        verbose_name = "publication"
        verbose_name_plural = "publications"
        ordering = ["-publication_date", "-pk"]

    def __str__(self):
        return f"{self.get_platform_display()} — {self.excerpt}"

    def get_absolute_url(self):
        return reverse("communication_media:publication_detail", args=[self.pk])

    @property
    def excerpt(self):
        text = " ".join(self.content.split())
        return text if len(text) <= 60 else f"{text[:57].rstrip()}…"

    # --- Points communs avec Communication (Effet Domino, Bouton Pause) -----

    @property
    def is_online(self):
        return self.status == self.Status.PUBLISHED

    @property
    def full_text(self):
        return self.content

    @property
    def is_frozen(self):
        """Programmée, mais retenue par la pause de son événement."""
        return (
            self.status == self.Status.SCHEDULED
            and not self.is_rectification
            and self.event is not None
            and hasattr(self.event, "communication_pause")
        )

    # --- Annulation (règle métier) -----------------------------------------
    #
    # Seule une publication « Programmée » peut être annulée : elle n'est pas
    # encore diffusée. Une publication « Publiée » est déjà en ligne ; la
    # passer en « Annulée » ferait croire qu'elle n'a jamais été diffusée.

    PUBLISHED_CANNOT_BE_CANCELLED = (
        "Cette publication est déjà en ligne : elle ne peut plus être annulée. "
        "Retirez-la directement sur la plateforme."
    )

    # --- Créneaux (règle métier) -------------------------------------------
    #
    # Deux publications « Programmée » ou « Publiée » sur la même plateforme
    # doivent être espacées d'au moins MIN_GAP. Les brouillons et les
    # publications annulées n'occupent aucun créneau.

    @classmethod
    def busy_slots(cls, platform, exclude_pk=None):
        slots = cls.objects.filter(
            platform=platform,
            status__in=[cls.Status.SCHEDULED, cls.Status.PUBLISHED],
        )
        return slots.exclude(pk=exclude_pk) if exclude_pk else slots

    @classmethod
    def slot_conflict(cls, platform, date, exclude_pk=None):
        """Publication trop proche de ``date`` sur la plateforme, ou None."""
        return (
            cls.busy_slots(platform, exclude_pk)
            .filter(
                publication_date__gt=date - cls.MIN_GAP,
                publication_date__lt=date + cls.MIN_GAP,
            )
            .order_by("publication_date")
            .first()
        )

    @classmethod
    def next_free_slot(cls, platform, date, exclude_pk=None):
        """Premier créneau libre à partir de ``date`` (en avançant d'une
        publication gênante à la suivante)."""
        candidate = date
        for _ in range(200):  # garde-fou : jamais de boucle infinie
            latest = (
                cls.busy_slots(platform, exclude_pk)
                .filter(
                    publication_date__gt=candidate - cls.MIN_GAP,
                    publication_date__lt=candidate + cls.MIN_GAP,
                )
                .order_by("-publication_date")
                .first()
            )
            if latest is None:
                return candidate
            candidate = latest.publication_date + cls.MIN_GAP
        return candidate

    # --- Compte à rebours ---------------------------------------------------

    @property
    def is_upcoming(self):
        """Programmée et pas encore arrivée : on affiche « dans X jours »."""
        return self.status == self.Status.SCHEDULED and self.publication_date > timezone.now()

    @property
    def is_overdue(self):
        """Programmée mais date passée : l'organisateur doit vérifier la diffusion."""
        return self.status == self.Status.SCHEDULED and self.publication_date <= timezone.now()

    @property
    def can_be_cancelled(self):
        return self.status == self.Status.SCHEDULED

    def cancellation_refusal(self):
        """Message expliquant pourquoi l'annulation est refusée, ou None."""
        if self.status == self.Status.PUBLISHED:
            return self.PUBLISHED_CANNOT_BE_CANCELLED
        if self.status == self.Status.CANCELLED:
            return "Cette publication est déjà annulée."
        if self.status == self.Status.DRAFT:
            return (
                "Seule une publication programmée peut être annulée. "
                "Un brouillon se modifie ou se supprime."
            )
        return None


# --- Effet Domino ------------------------------------------------------------
#
# Quand un événement change (date, lieu, prix, titre), le module enregistre le
# changement (EventChange) et ouvre une alerte (ImpactAlert) pour chaque
# contenu qui cite encore l'ancienne information. Voir impact.py.


class EventChange(models.Model):
    """Une information d'un événement a changé (ancienne → nouvelle valeur)."""

    class Field(models.TextChoices):
        TITLE = "title", "Titre"
        START = "start_date", "Date de début"
        END = "end_date", "Date de fin"
        LOCATION = "location", "Lieu"
        PRICE = "ticket_price", "Prix du billet"

    event = models.ForeignKey(
        "events_program.Event", on_delete=models.CASCADE, related_name="communication_changes"
    )
    field = models.CharField("information", max_length=20, choices=Field.choices)
    # Texte brut (dates au format ISO) : relu par impact.parse_value().
    old_value = models.CharField("ancienne valeur", max_length=255)
    new_value = models.CharField("nouvelle valeur", max_length=255)
    created_at = models.DateTimeField("détecté le", auto_now_add=True)

    class Meta:
        verbose_name = "changement d’événement"
        verbose_name_plural = "changements d’événement"
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.get_field_display()} : {self.old_value} → {self.new_value}"


class ImpactAlert(models.Model):
    """Passage d'un contenu devenu faux après un changement d'événement."""

    class Source(models.TextChoices):
        LOCAL = "local", "Analyse locale"
        RELATIVE = "relatif", "Expression relative"
        AI = "ia", "Analyse IA"

    class Status(models.TextChoices):
        OPEN = "ouverte", "À vérifier"
        FIXED = "corrigee", "Corrigée"
        CONFIRMED = "verifiee", "Vérifiée"
        RECTIFIED = "rectifiee", "Rectificatif préparé"

    change = models.ForeignKey(EventChange, on_delete=models.CASCADE, related_name="alerts")
    communication = models.ForeignKey(
        Communication, null=True, blank=True, on_delete=models.CASCADE, related_name="impact_alerts"
    )
    publication = models.ForeignKey(
        Publication, null=True, blank=True, on_delete=models.CASCADE, related_name="impact_alerts"
    )
    old_text = models.CharField("passage périmé", max_length=300)
    new_text = models.CharField("correction proposée", max_length=300, blank=True)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.LOCAL)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    note = models.CharField("justification", max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "alerte Effet Domino"
        verbose_name_plural = "alertes Effet Domino"
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(communication__isnull=False, publication__isnull=True)
                    | models.Q(communication__isnull=True, publication__isnull=False)
                ),
                name="impact_alert_one_content",
            )
        ]

    def __str__(self):
        return f"« {self.old_text} » dans {self.content}"

    @property
    def content(self):
        return self.communication or self.publication

    @property
    def can_be_applied(self):
        return self.status == self.Status.OPEN and bool(self.new_text) and not self.content.is_online

    def close(self, status, note=""):
        self.status = status
        self.note = note
        self.resolved_at = timezone.now()
        self.save(update_fields=["status", "note", "resolved_at"])


# --- Bouton Pause ------------------------------------------------------------


class EventPause(models.Model):
    """La communication d'un événement est en pause tant que la ligne existe."""

    event = models.OneToOneField(
        "events_program.Event", on_delete=models.CASCADE, related_name="communication_pause"
    )
    reason = models.CharField("motif", max_length=200)
    automatic = models.BooleanField("déclenchée par l’annulation de l’événement", default=False)
    created_at = models.DateTimeField("en pause depuis", auto_now_add=True)

    class Meta:
        verbose_name = "pause de communication"
        verbose_name_plural = "pauses de communication"

    def __str__(self):
        return f"{self.event} — {self.reason}"


# --- Conférence Blanche ------------------------------------------------------


class JournalistQuestion(models.Model):
    """Question qu'un journaliste pourrait poser sur une communication."""

    ANSWER_MIN_LENGTH = 10

    communication = models.ForeignKey(
        Communication, on_delete=models.CASCADE, related_name="questions"
    )
    journalist = models.CharField("journaliste", max_length=80)
    question = models.CharField("question", max_length=300)
    hint = models.CharField("information utile", max_length=300, blank=True)
    is_critical = models.BooleanField("critique", default=False)
    from_ai = models.BooleanField("proposée par l’IA", default=False)
    answer = models.TextField("réponse", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "question de journaliste"
        verbose_name_plural = "questions de journalistes"
        ordering = ["-is_critical", "pk"]

    def __str__(self):
        return self.question


# --- Publication réelle et liens suivis ----------------------------------------


def new_link_code():
    return secrets.token_urlsafe(6)


class TrackedLink(models.Model):
    """Lien court propre à une publication : il compte les visites obtenues."""

    publication = models.OneToOneField(
        Publication, on_delete=models.CASCADE, related_name="tracked_link"
    )
    code = models.CharField(max_length=16, unique=True, default=new_link_code, editable=False)

    class Meta:
        verbose_name = "lien suivi"
        verbose_name_plural = "liens suivis"

    def __str__(self):
        return self.code


class LinkClick(models.Model):
    """Une visite. Aucune donnée personnelle : ni adresse IP, ni compte."""

    link = models.ForeignKey(TrackedLink, on_delete=models.CASCADE, related_name="clicks")
    clicked_at = models.DateTimeField(default=timezone.now)
    simulated = models.BooleanField("donnée de démonstration", default=False)

    class Meta:
        verbose_name = "visite"
        verbose_name_plural = "visites"
        indexes = [models.Index(fields=["link", "clicked_at"])]


class Delivery(models.Model):
    """Envoi réel d'une publication. Une seule ligne par publication : c'est
    ce qui empêche un double envoi (voir publishing.py)."""

    class Status(models.TextChoices):
        WAITING = "attente", "En attente"
        SENDING = "envoi", "Envoi en cours"
        SENT = "envoyee", "Envoyée"
        FAILED = "echec", "Échec"
        UNCERTAIN = "incertaine", "À vérifier"

    publication = models.OneToOneField(Publication, on_delete=models.CASCADE, related_name="delivery")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.WAITING)
    attempts = models.PositiveSmallIntegerField("tentatives", default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    external_id = models.CharField("identifiant du message", max_length=40, blank=True)
    error = models.CharField("erreur", max_length=300, blank=True)
    simulated = models.BooleanField("simulation", default=False)

    class Meta:
        verbose_name = "envoi"
        verbose_name_plural = "envois"


# --- Studio de campagne ----------------------------------------------------------


class Campaign(models.Model):
    """Campagne préparée par des agents, étape par étape (voir campaign.py)."""

    class Step(models.TextChoices):
        WRITE = "redaction", "Rédacteur"
        VERIFY = "verification", "Vérificateur de faits"
        REVIEW = "critique", "Critique"
        PLAN = "planification", "Planificateur"
        DONE = "terminee", "Terminée"

    event = models.ForeignKey(
        "events_program.Event", on_delete=models.CASCADE, related_name="campaigns"
    )
    step = models.CharField(max_length=15, choices=Step.choices, default=Step.WRITE)
    claimed_at = models.DateTimeField(null=True, blank=True)
    journal = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "campagne"
        verbose_name_plural = "campagnes"
        ordering = ["-pk"]

    def __str__(self):
        return f"Campagne — {self.event}"

    def get_absolute_url(self):
        return reverse("communication_media:campaign_detail", args=[self.pk])


class CampaignItem(models.Model):
    """Texte proposé : rien n'entre dans le module sans approbation humaine."""

    class Status(models.TextChoices):
        PROPOSED = "propose", "À approuver"
        APPROVED = "approuve", "Approuvé"
        REJECTED = "refuse", "Écarté"

    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE, related_name="items")
    # Une plateforme pour une publication, vide pour un communiqué.
    platform = models.CharField(max_length=12, choices=Publication.Platform.choices, blank=True)
    language = models.CharField(
        max_length=2, choices=Communication.Language.choices, default=Communication.Language.FRENCH
    )
    title = models.CharField(max_length=200, blank=True)
    content = models.TextField()
    planned_at = models.DateTimeField(null=True, blank=True)
    from_ai = models.BooleanField(default=False)
    rewritten = models.BooleanField("réécrit par le critique", default=False)
    issues = models.JSONField(default=list, blank=True)
    missing = models.JSONField(default=list, blank=True)
    score = models.PositiveSmallIntegerField(default=0)
    remark = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PROPOSED)
    communication = models.ForeignKey(
        Communication, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    publication = models.ForeignKey(
        Publication, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        verbose_name = "élément de campagne"
        verbose_name_plural = "éléments de campagne"
        ordering = ["pk"]

    def __str__(self):
        return self.label

    @property
    def is_press_release(self):
        return not self.platform

    @property
    def label(self):
        if self.is_press_release:
            return f"Communiqué — {self.get_language_display()}"
        return self.get_platform_display()

    @property
    def result(self):
        return self.communication or self.publication
