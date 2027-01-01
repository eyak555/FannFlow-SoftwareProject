from django.contrib import admin
from .models import (
    AccessPoint,
    Attendance,
    PaymentAttempt,
    Registration,
    StripeWebhookEvent,
    Ticket,
    TicketScanAttempt,
)


@admin.register(Registration)
class RegistrationAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "event_id", "status", "payment_status", "registration_date")
    list_filter = ("status", "payment_status")
    search_fields = ("user__first_name", "user__last_name", "user__email", "ticket_type")


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ("id", "registration", "code", "category", "price", "status")
    list_filter = ("category", "status")
    search_fields = (
        "code",
        "registration__user__first_name",
        "registration__user__last_name",
        "registration__user__email",
    )


@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = ("id", "ticket", "entry_point", "exit_point", "check_in", "check_out")
    list_filter = ("entry_point", "exit_point")
    search_fields = ("entry_point__name", "exit_point__name", "ticket__code")


@admin.register(AccessPoint)
class AccessPointAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "event", "location", "direction")
    list_filter = ("event",)
    search_fields = ("name", "location", "event__title", "event__venue__address")


@admin.register(TicketScanAttempt)
class TicketScanAttemptAdmin(admin.ModelAdmin):
    list_display = ("created_at", "ticket", "outcome", "reason", "anomaly_score", "review_status")
    list_filter = ("outcome", "review_status")
    readonly_fields = [field.name for field in TicketScanAttempt._meta.fields]


@admin.register(PaymentAttempt)
class PaymentAttemptAdmin(admin.ModelAdmin):
    list_display = (
        "created_at",
        "registration",
        "amount",
        "currency",
        "charge_amount",
        "charge_currency",
        "status",
        "anomaly_score",
        "review_status",
    )
    list_filter = ("status", "review_status", "currency")
    readonly_fields = [field.name for field in PaymentAttempt._meta.fields]


@admin.register(StripeWebhookEvent)
class StripeWebhookEventAdmin(admin.ModelAdmin):
    list_display = ("received_at", "event_type", "payment_attempt", "processed_at")
    readonly_fields = [field.name for field in StripeWebhookEvent._meta.fields]
