from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.conf import settings


class Registration(models.Model):
    STATUS_PENDING = "pending"
    STATUS_CONFIRMED = "confirmed"
    STATUS_CANCELLED = "cancelled"
    STATUS_WAITLISTED = "waitlisted"
    STATUS_OFFERED = "offered"
    STATUS_CHOICES = [
        (STATUS_PENDING, "En attente"),
        (STATUS_CONFIRMED, "Confirmée"),
        (STATUS_CANCELLED, "Annulée"),
        (STATUS_WAITLISTED, "Sur liste d’attente"),
        (STATUS_OFFERED, "Place proposée"),
    ]

    PAYMENT_PENDING = "pending"
    PAYMENT_PAID = "paid"
    PAYMENT_NOT_REQUIRED = "not_required"
    PAYMENT_REFUNDED = "refunded"
    PAYMENT_CHOICES = [
        (PAYMENT_PENDING, "En attente"),
        (PAYMENT_PAID, "Payé"),
        (PAYMENT_NOT_REQUIRED, "Sans paiement"),
        (PAYMENT_REFUNDED, "Remboursé"),
    ]

    TICKET_TYPE_STANDARD = "standard"
    TICKET_TYPE_VIP = "vip"
    TICKET_TYPE_CHOICES = [
        (TICKET_TYPE_STANDARD, "Standard"),
        (TICKET_TYPE_VIP, "VIP"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="registrations",
        verbose_name="Participant",
    )
    event_id = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        verbose_name="Événement",
    )
    registration_date = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Date d’inscription",
    )
    waitlist_offer_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Expiration de la proposition",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        verbose_name="Statut",
    )
    ticket_type = models.CharField(
        max_length=20,
        choices=TICKET_TYPE_CHOICES,
        verbose_name="Type de billet",
    )
    payment_status = models.CharField(
        max_length=20,
        choices=PAYMENT_CHOICES,
        default=PAYMENT_PENDING,
        verbose_name="Paiement",
    )
    # Inscription de groupe : le compte du responsable possède les billets,
    # l'invité n'a pas besoin de compte.
    group_name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        verbose_name="Groupe",
    )
    guest_name = models.CharField(
        max_length=150,
        blank=True,
        default="",
        verbose_name="Nom de l’invité",
    )
    guest_email = models.EmailField(
        blank=True,
        default="",
        verbose_name="E-mail de l’invité",
    )

    class Meta:
        ordering = ["-registration_date"]
        verbose_name = "Inscription"
        verbose_name_plural = "Inscriptions"

    def clean(self):
        super().clean()
        if self.pk:
            previous = Registration.objects.filter(pk=self.pk).first()
            has_used_ticket = self.tickets.filter(status=Ticket.STATUS_USED).exists()
            if has_used_ticket and previous and (
                self.user_id != previous.user_id
                or self.event_id != previous.event_id
                or self.ticket_type != previous.ticket_type
                or self.status != previous.status
                or self.payment_status != previous.payment_status
            ):
                raise ValidationError(
                    "Une inscription avec un billet déjà utilisé ne peut plus être modifiée."
                )
            has_attendance = self.tickets.filter(attendances__isnull=False).exists()
            if has_attendance and self.event_id != previous.event_id:
                raise ValidationError(
                    "L’événement d’une inscription ayant des présences liées ne peut pas être modifié."
                )

    @property
    def participant_name(self):
        return self.guest_name or self.user.get_full_name() or self.user.email

    @property
    def participant_initials(self):
        """Initiales de l’invité, pas celles du responsable du groupe."""
        words = [word for word in self.participant_name.split("@")[0].split() if word]
        return "".join(word[0] for word in (words[:1] + words[1:][-1:])).upper()

    def __str__(self):
        return f"{self.guest_name or self.user} — Événement {self.event_id}"


class Ticket(models.Model):
    CATEGORY_STANDARD = Registration.TICKET_TYPE_STANDARD
    CATEGORY_VIP = Registration.TICKET_TYPE_VIP
    CATEGORY_CHOICES = Registration.TICKET_TYPE_CHOICES

    STATUS_AVAILABLE = "available"
    STATUS_PENDING = "pending"
    STATUS_USED = "used"
    STATUS_CANCELLED = "cancelled"
    STATUS_REFUND = "refunded"
    STATUS_CHOICES = [
        (STATUS_PENDING, "En attente"),
        (STATUS_AVAILABLE, "Disponible"),
        (STATUS_USED, "Utilisé"),
        (STATUS_CANCELLED, "Annulé"),
        (STATUS_REFUND, "Remboursé"),
    ]

    registration = models.ForeignKey(
        Registration,
        on_delete=models.CASCADE,
        related_name="tickets",
        verbose_name="Inscription",
    )
    code = models.CharField(
        max_length=32,
        unique=True,
        blank=True,
        editable=False,
        verbose_name="Code billet",
    )
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[
            MinValueValidator(
                0,
                message="Le prix du billet ne peut pas être négatif.",
            )
        ],
        verbose_name="Prix (DT)",
    )
    category = models.CharField(
        max_length=20,
        choices=CATEGORY_CHOICES,
        default=CATEGORY_STANDARD,
        verbose_name="Catégorie",
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_AVAILABLE,
        verbose_name="Statut",
    )

    class Meta:
        ordering = ["id"]
        verbose_name = "Billet"
        verbose_name_plural = "Billets"

    def clean(self):
        super().clean()
        if self.registration_id:
            registration = self.registration
            if self.status == self.STATUS_AVAILABLE:
                if registration.status != Registration.STATUS_CONFIRMED:
                    raise ValidationError({
                        "status": "Le billet ne peut pas être disponible avant la confirmation de l’inscription."
                    })
                if registration.payment_status == Registration.PAYMENT_REFUNDED:
                    raise ValidationError({
                        "status": "Un billet remboursé ne peut pas être disponible."
                    })
                if (
                    self.price is not None
                    and self.price > 0
                    and registration.payment_status != Registration.PAYMENT_PAID
                ):
                    raise ValidationError({
                        "status": "Le billet payant ne peut pas être disponible avant le paiement."
                    })
            elif self.status == self.STATUS_CANCELLED and registration.status != Registration.STATUS_CANCELLED:
                raise ValidationError({
                    "status": "L’inscription associée doit être annulée."
                })
            elif self.status == self.STATUS_REFUND and registration.payment_status != Registration.PAYMENT_REFUNDED:
                raise ValidationError({
                    "status": "Le remboursement doit être enregistré sur l’inscription."
                })
            elif self.status == self.STATUS_USED:
                if registration.status != Registration.STATUS_CONFIRMED or (
                    self.price is not None
                    and self.price > 0
                    and registration.payment_status != Registration.PAYMENT_PAID
                ):
                    raise ValidationError({
                        "status": "Un billet ne peut être utilisé que si l’inscription est confirmée et payée."
                    })
                if not self.attendances.filter(check_in__isnull=False).exists():
                    raise ValidationError({
                        "status": "Le statut « Utilisé » nécessite une entrée enregistrée."
                    })
            elif self.status == self.STATUS_PENDING and (
                registration.status == Registration.STATUS_CANCELLED
                or registration.payment_status == Registration.PAYMENT_REFUNDED
                or (
                    registration.status == Registration.STATUS_CONFIRMED
                    and (
                        self.price == 0
                        or registration.payment_status == Registration.PAYMENT_PAID
                    )
                )
            ):
                raise ValidationError({
                    "status": "Le statut du billet ne correspond pas à l’inscription et au paiement."
                })
        if not self.pk:
            return
        previous = Ticket.objects.filter(pk=self.pk).first()
        if previous and previous.status == self.STATUS_USED and any(
            getattr(self, field_name) != getattr(previous, field_name)
            for field_name in ("registration_id", "code", "price", "category")
        ):
            raise ValidationError(
                "Un billet déjà utilisé ne peut pas être modifié."
            )

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.code = ""
            using = kwargs.get("using") or self._state.db
            with transaction.atomic(using=using):
                super().save(*args, **kwargs)
                self.code = f"FF-{self.pk:06d}"
                super().save(using=using, update_fields=["code"])
            return
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.get_category_display()} — {self.code}"


class Attendance(models.Model):
    ticket = models.ForeignKey(
        Ticket,
        on_delete=models.PROTECT,
        related_name="attendances",
        verbose_name="Billet",
    )
    entry_point = models.ForeignKey(
        "AccessPoint",
        on_delete=models.PROTECT,
        related_name="entry_attendances",
        verbose_name="Point d’entrée",
    )
    exit_point = models.ForeignKey(
        "AccessPoint",
        on_delete=models.PROTECT,
        related_name="exit_attendances",
        null=True,
        blank=True,
        verbose_name="Point de sortie",
    )
    check_in = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Entrée",
    )
    check_out = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Sortie",
    )
    class Meta:
        ordering = ["-check_in"]
        verbose_name = "Présence"
        verbose_name_plural = "Présences"
        constraints = [
            models.UniqueConstraint(
                fields=("ticket",),
                condition=models.Q(
                    check_in__isnull=False,
                    check_out__isnull=True,
                ),
                name="one_active_attendance_per_ticket",
            )
        ]

    def clean(self):
        super().clean()

        if self.check_out and self.check_in and self.check_out < self.check_in:
            raise ValidationError(
                {"check_out": "La sortie ne peut pas précéder l’entrée."}
            )
        if self.check_out and not self.check_in:
            raise ValidationError(
                {"check_out": "Une sortie ne peut pas être enregistrée sans entrée."}
            )
        previous = Attendance.objects.filter(pk=self.pk).first() if self.pk else None
        if self.check_out and not self.exit_point_id and not (
            previous and previous.check_out
        ):
            raise ValidationError(
                {"exit_point": "Veuillez choisir le point où la sortie a été enregistrée."}
            )
        if not self.ticket_id or not self.entry_point_id:
            return

        event_id = self.ticket.registration.event_id
        if event_id != self.entry_point.event_id:
            raise ValidationError({
                "entry_point": "Ce point d’entrée appartient à un autre événement que le billet."
            })
        if self.entry_point.direction == AccessPoint.DIRECTION_EXIT:
            raise ValidationError(
                {"entry_point": "Ce point d’accès est réservé aux sorties."}
            )
        if self.exit_point_id:
            if event_id != self.exit_point.event_id:
                raise ValidationError({
                    "exit_point": "Ce point de sortie appartient à un autre événement que le billet."
                })
            if self.exit_point.direction == AccessPoint.DIRECTION_ENTRY:
                raise ValidationError(
                    {"exit_point": "Ce point d’accès est réservé aux entrées."}
                )

        if previous and previous.check_in:
            if (
                self.ticket_id != previous.ticket_id
                or self.entry_point_id != previous.entry_point_id
                or self.check_in != previous.check_in
            ):
                raise ValidationError(
                    "Une entrée déjà enregistrée ne peut pas être déplacée ni modifiée."
                )
            if previous.check_out and (
                self.check_out != previous.check_out
                or self.exit_point_id != previous.exit_point_id
            ):
                raise ValidationError({
                    "check_out": "Une sortie déjà enregistrée ne peut pas être modifiée."
                })

        if not self.check_in or (previous and previous.check_in):
            return

        registration = self.ticket.registration
        is_registration_valid = (
            registration.status == Registration.STATUS_CONFIRMED
            and registration.payment_status != Registration.PAYMENT_REFUNDED
            and (
                self.ticket.price == 0
                or registration.payment_status == Registration.PAYMENT_PAID
            )
        )
        if self.ticket.status not in (
            Ticket.STATUS_AVAILABLE,
            Ticket.STATUS_USED,
        ) or not is_registration_valid:
            raise ValidationError({
                "ticket": "Seul un billet disponible, confirmé et payé si nécessaire peut être utilisé pour entrer."
            })
        if Attendance.objects.filter(
            ticket_id=self.ticket_id,
            check_in__isnull=False,
            check_out__isnull=True,
        ).exclude(pk=self.pk).exists():
            raise ValidationError({
                "ticket": "Ce billet est déjà associé à une présence active."
            })

    def delete(self, *args, **kwargs):
        if self.check_in:
            raise ValidationError(
                "Une présence avec une entrée enregistrée ne peut pas être supprimée."
            )
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.ticket} — {self.entry_point}"


def event_site_location(event):
    venue = event.venue
    if venue:
        address = ", ".join(
            part for part in (venue.address, venue.city) if part
        )
        return " — ".join(part for part in (venue.name, address) if part)
    return event.location or "Lieu non renseigné"


class AccessPoint(models.Model):
    DIRECTION_ENTRY = "entry"
    DIRECTION_EXIT = "exit"
    DIRECTION_BOTH = "both"
    DIRECTION_CHOICES = [
        (DIRECTION_ENTRY, "Entrée uniquement"),
        (DIRECTION_EXIT, "Sortie uniquement"),
        (DIRECTION_BOTH, "Entrée et sortie"),
    ]

    event = models.ForeignKey(
        "events_program.Event",
        db_column="event_id",
        on_delete=models.CASCADE,
        related_name="access_points",
        verbose_name="Événement",
    )
    name = models.CharField(
        max_length=100,
        verbose_name="Nom",
    )
    location = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Repère interne facultatif, par exemple « Porte Nord ». L’adresse vient de l’événement.",
        verbose_name="Repère sur le site",
    )
    direction = models.CharField(
        max_length=5,
        choices=DIRECTION_CHOICES,
        default=DIRECTION_BOTH,
        verbose_name="Sens autorisé",
    )
    plan_angle = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MaxValueValidator(359)],
        verbose_name="Position sur le plan",
        help_text="En degrés depuis le nord. Vide : position automatique.",
    )

    class Meta:
        ordering = ["name"]
        verbose_name = "Point d’accès"
        verbose_name_plural = "Points d’accès"

    def clean(self):
        super().clean()
        if self.pk:
            previous = AccessPoint.objects.filter(pk=self.pk).first()
            if previous:
                has_entry_visits = self.entry_attendances.exists()
                has_exit_visits = self.exit_attendances.exists()
                if (
                    self.event_id != previous.event_id
                    and (has_entry_visits or has_exit_visits)
                ):
                    raise ValidationError(
                        "L’événement d’un point d’accès ayant des présences liées ne peut pas être modifié."
                    )
                if (
                    self.direction == self.DIRECTION_EXIT
                    and has_entry_visits
                ):
                    raise ValidationError({
                        "direction": "Un point déjà utilisé pour des entrées ne peut pas devenir exclusivement une sortie."
                    })
                if (
                    self.direction == self.DIRECTION_ENTRY
                    and has_exit_visits
                ):
                    raise ValidationError({
                        "direction": "Un point déjà utilisé pour des sorties ne peut pas devenir exclusivement une entrée."
                    })

    @property
    def active_visits(self):
        return self.entry_attendances.filter(
            check_in__isnull=False,
            check_out__isnull=True,
        ).count()

    @property
    def site_location(self):
        return event_site_location(self.event)

    def __str__(self):
        return f"{self.name} — {self.event.title}"


class AnomalyReviewMixin(models.Model):
    REVIEW_OPEN = "open"
    REVIEW_CONFIRMED = "confirmed"
    REVIEW_DISMISSED = "dismissed"
    REVIEW_CHOICES = [
        (REVIEW_OPEN, "À vérifier"),
        (REVIEW_CONFIRMED, "Anomalie confirmée"),
        (REVIEW_DISMISSED, "Faux positif"),
    ]

    anomaly_score = models.PositiveSmallIntegerField(default=0)
    anomaly_reasons = models.JSONField(default=list, blank=True)
    ai_score = models.PositiveSmallIntegerField(null=True, blank=True)
    ai_summary = models.TextField(blank=True)
    ai_model = models.CharField(max_length=120, blank=True)
    ai_analyzed_at = models.DateTimeField(null=True, blank=True)
    review_status = models.CharField(
        max_length=12,
        choices=REVIEW_CHOICES,
        default=REVIEW_OPEN,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        abstract = True


class TicketScanAttempt(AnomalyReviewMixin):
    OUTCOME_ACCEPTED = "accepted"
    OUTCOME_REJECTED = "rejected"
    OUTCOME_CHOICES = [
        (OUTCOME_ACCEPTED, "Accepté"),
        (OUTCOME_REJECTED, "Refusé"),
    ]

    ticket = models.ForeignKey(
        Ticket,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="scan_attempts",
    )
    event_id = models.PositiveIntegerField(null=True, blank=True)
    entry_point = models.ForeignKey(
        AccessPoint,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="scan_attempts",
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="ticket_scan_attempts",
    )
    code_fingerprint = models.CharField(max_length=64, db_index=True)
    outcome = models.CharField(max_length=10, choices=OUTCOME_CHOICES)
    reason = models.CharField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=("code_fingerprint", "created_at"),
                name="scan_fp_created_idx",
            )
        ]

    def __str__(self):
        return f"{self.get_outcome_display()} — {self.reason}"


class PaymentAttempt(AnomalyReviewMixin):
    STATUS_PENDING = "pending"
    STATUS_PAID = "paid"
    STATUS_FAILED = "failed"
    STATUS_EXPIRED = "expired"
    STATUS_REVIEW = "review"
    STATUS_CHOICES = [
        (STATUS_PENDING, "En attente"),
        (STATUS_PAID, "Payé"),
        (STATUS_FAILED, "Échoué"),
        (STATUS_EXPIRED, "Expiré"),
        (STATUS_REVIEW, "À vérifier"),
    ]

    registration = models.ForeignKey(
        Registration,
        on_delete=models.PROTECT,
        related_name="payment_attempts",
    )
    # Paiement de groupe : toutes les inscriptions réglées en une fois.
    group_registrations = models.ManyToManyField(
        Registration,
        related_name="group_payment_attempts",
        blank=True,
    )
    checkout_session_id = models.CharField(
        max_length=255,
        unique=True,
        null=True,
        blank=True,
    )
    payment_intent_id = models.CharField(max_length=255, blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default="tnd")
    charge_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    charge_currency = models.CharField(max_length=3, default="usd")
    exchange_rate = models.DecimalField(
        max_digits=12,
        decimal_places=8,
        default=Decimal("0.32"),
    )
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
    )
    failure_code = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=("registration",),
                condition=models.Q(status="pending"),
                name="one_pending_payment_attempt_per_registration",
            )
        ]

    def registration_ids(self):
        """Les inscriptions couvertes par ce paiement (une seule hors groupe)."""
        ids = set(self.group_registrations.values_list("pk", flat=True))
        return ids or {self.registration_id}

    def __str__(self):
        return f"Paiement {self.pk} — {self.get_status_display()}"


class StripeWebhookEvent(models.Model):
    event_id = models.CharField(max_length=255, unique=True)
    event_type = models.CharField(max_length=100)
    payment_attempt = models.ForeignKey(
        PaymentAttempt,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="webhook_events",
    )
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-received_at"]

    def __str__(self):
        return f"{self.event_type} — {self.event_id}"
