"""Everything shown on a ticket, worked out once for the ticket page, the
"You're booked" page and the ticket email, so the three always agree."""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.utils import timezone

from .barcode import barcode_svg_data, code128_runs
from .models import Booking
from .services import CHANGE_FEE_RATE, booking_window, paid_for_seats
from .trip_adapter import _duration_label


def ticket_facts(booking):
    """A dict for templates. Expects the booking with schedule, route, bus,
    passenger (the account) and passengers loaded (see get_booking_details)."""
    schedule = booking.schedule
    cutoff_hours = settings.BOOKING_CANCELLATION_CUTOFF_HOURS
    departure = timezone.localtime(schedule.departure_datetime)
    arrival = timezone.localtime(schedule.arrival_datetime)
    cancel_until = departure - timedelta(hours=cutoff_hours)
    travellers = sorted(booking.passengers.all(), key=lambda p: p.pk)
    window, times = booking_window(booking)
    moved_by_company = booking.notice == Booking.Notice.TRIP_MOVED
    seats_paid = paid_for_seats(booking)

    return {
        # what the passenger can do now: "free" | "late" | "missed" | None
        "window": window,
        "missed_until": timezone.localtime(times["missed_until"]),
        "moved_by_company": moved_by_company,
        "change_fee_percent": int(CHANGE_FEE_RATE * 100),
        "change_fee": (seats_paid * CHANGE_FEE_RATE).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        "amount_paid": booking.amount_paid,
        "changes": list(booking.changes.all()),
        "is_forfeited": booking.status == Booking.Status.FORFEITED,
        "is_void": booking.status in (Booking.Status.CANCELLED, Booking.Status.FORFEITED),
        # barcode of the reference: SVG on the ticket, table runs in the email
        "barcode": barcode_svg_data(booking.booking_ref),
        "barcode_runs": code128_runs(booking.booking_ref),

        "booking": booking,
        "schedule": schedule,
        "route": schedule.route,
        "bus": schedule.bus,
        "departure": departure,
        "arrival": arrival,
        "arrives_next_day": arrival.date() > departure.date(),
        "duration": _duration_label(schedule.route.duration_estimate),
        "travellers": travellers,
        "fare": schedule.fare,
        "currency": settings.CURRENCY_SYMBOL,
        "cutoff_hours": cutoff_hours,
        "cancel_until": cancel_until,
        # full refund before the cutoff, or up to departure if HIGH 5 moved the trip
        "can_cancel": window == "free" or (moved_by_company and window == "late"),
        "is_paid": booking.payment_status == Booking.PaymentStatus.PAID,
        "is_refunded": booking.payment_status == Booking.PaymentStatus.REFUNDED,
        "is_confirmed": booking.status == Booking.Status.CONFIRMED,
        "is_cancelled": booking.status == Booking.Status.CANCELLED,
        "trip_cancelled": schedule.status == "CANCELLED",
    }
