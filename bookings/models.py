
import secrets
import string
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from accounts.models import phone_validator


def generate_booking_reference():
    """Generate a random HIGH 5 booking reference."""
    characters = string.ascii_uppercase + string.digits
    code = "".join(secrets.choice(characters) for _ in range(9))
    return f"H5-{code}"


class Booking(models.Model):

    class Status(models.TextChoices):
        CONFIRMED = "CONFIRMED", "Confirmed"
        CANCELLED = "CANCELLED", "Cancelled"
        COMPLETED = "COMPLETED", "Completed"
        # Given up in the last hours before departure: seats freed, money kept
        # (still counts as revenue). See bookings.services.forfeit_booking.
        FORFEITED = "FORFEITED", "Forfeited"

    class Notice(models.TextChoices):
        """A message for the passenger on My Bookings after HIGH 5 changed their trip."""
        NONE = "", "None"
        TRIP_CANCELLED = "TRIP_CANCELLED", "HIGH 5 cancelled the trip"
        TRIP_MOVED = "TRIP_MOVED", "HIGH 5 moved the trip"

    class PaymentStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PAID = "PAID", "Paid"
        REFUNDED = "REFUNDED", "Refunded"

    booking_ref = models.CharField(
        max_length=12,
        unique=True,
        editable=False
    )

    passenger = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="bookings"
    )

    schedule = models.ForeignKey(
        "transport.Schedule",
        on_delete=models.PROTECT,
        related_name="bookings"
    )

    seats_booked = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1)]
    )

    total_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.CONFIRMED
    )

    payment_status = models.CharField(
        max_length=10,
        choices=PaymentStatus.choices,
        default=PaymentStatus.PENDING
    )

    booked_at = models.DateTimeField(auto_now_add=True)

    cancelled_at = models.DateTimeField(
        null=True,
        blank=True
    )

    # When the payment was confirmed. Revenue is counted on this date, not on
    # the booking date (a booking made in November can be paid in December).
    paid_at = models.DateTimeField(
        null=True,
        blank=True
    )

    # Set when HIGH 5 cancels or moves the trip (transport views). Shown on
    # My Bookings until the passenger dismisses it; also emailed.
    notice = models.CharField(max_length=20, choices=Notice.choices, blank=True, default="")
    notice_text = models.CharField(max_length=300, blank=True, default="")
    notice_at = models.DateTimeField(null=True, blank=True)
    notice_dismissed = models.BooleanField(default=False)

    class Meta:
        ordering = ["-booked_at"]
        indexes = [
            models.Index(fields=["schedule", "status"]),
        ]

    def save(self, *args, **kwargs):
        if not self.booking_ref:
            while True:
                reference = generate_booking_reference()

                if not Booking.objects.filter(
                    booking_ref=reference
                ).exists():
                    self.booking_ref = reference
                    break

        # Record the payment date the first time a booking becomes Paid,
        # whichever page or tool set it (dashboard button, Django admin, ...).
        if self.payment_status == self.PaymentStatus.PAID and self.paid_at is None:
            self.paid_at = timezone.now()
            update_fields = kwargs.get("update_fields")
            if update_fields is not None:
                kwargs["update_fields"] = set(update_fields) | {"paid_at"}

        super().save(*args, **kwargs)

    @property
    def change_payments(self):
        """Money paid later for moving to another trip (fees + fare differences)."""
        return sum((c.amount_paid for c in self.changes.all()), Decimal("0"))

    @property
    def amount_paid(self):
        """Everything paid for this booking: the fare when booking plus any trip changes."""
        return self.total_amount + self.change_payments

    @property
    def seat_list(self):
        """The booked seats in reading order, e.g. "4A, 4B" ("" if none were assigned)."""
        from .seats import sort_key

        codes = [p.seat_number for p in self.passengers.all() if p.seat_number]
        return ", ".join(sorted(codes, key=sort_key))

    def __str__(self):
        return self.booking_ref


class PassengerDetail(models.Model):

    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,
        related_name="passengers"
    )

    full_name = models.CharField(max_length=150)

    phone = models.CharField(
        max_length=16,
        validators=[phone_validator]
    )

    email = models.EmailField(blank=True)

    seat_number = models.CharField(
        max_length=4,
        null=True,
        blank=True
    )

    # Ticked by staff on the trip's passenger list. A booking with anyone
    # boarded cannot use "Missed your bus?".
    boarded = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.full_name} - {self.booking.booking_ref}"


class BookingChange(models.Model):
    """A booking moved to another trip by the passenger, inside the last hours
    before departure (LATE) or after missing the bus (MISSED). The fee and any
    fare difference are paid at once and count as revenue on `created_at`."""

    class Reason(models.TextChoices):
        LATE = "LATE", "Changed in the last hours"
        MISSED = "MISSED", "Missed the bus"

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="changes")
    from_schedule = models.ForeignKey("transport.Schedule", on_delete=models.PROTECT, related_name="+")
    to_schedule = models.ForeignKey("transport.Schedule", on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=10, choices=Reason.choices)
    change_fee = models.DecimalField(max_digits=10, decimal_places=2)
    fare_difference = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.booking.booking_ref}: {self.from_schedule_id} -> {self.to_schedule_id}"
