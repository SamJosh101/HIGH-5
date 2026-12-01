"""Taking a bus off the road: delete it, deactivate it, or set it to
Maintenance / Unavailable. Rules decided with Sam (Dec 2026):

* A bus **on the road with passengers** (a trip that has left, not yet arrived,
  with live bookings) cannot be taken off the road until that trip is completed.
* A bus with **upcoming trips** can be: the admin first moves those trips to
  another free bus of the same type, or cancels them (passengers refunded in
  full and emailed).
* Deleting a bus that has past trips **retires** it instead (hidden, can't get
  new trips), so old bookings and the revenue reports stay correct. A bus that
  never had a trip is really deleted.

Design: docs/design/bus-off-road-concept.png. Used by transport.views.
"""

from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import Bus, Schedule

# Buses the admin has taken off the road (the app never sets these itself).
OFF_ROAD = (Bus.Status.MAINTENANCE, Bus.Status.UNAVAILABLE)
# Longest journey we look back for when finding trips still on the road.
LOOK_BACK_DAYS = 3


def _live_bookings(schedule):
    from bookings.models import Booking
    return [b for b in schedule.bookings.all() if b.status == Booking.Status.CONFIRMED]


def _trip_facts(schedule):
    from bookings.models import Booking
    live = _live_bookings(schedule)
    return {
        "schedule": schedule,
        "departure": timezone.localtime(schedule.departure_datetime),
        "arrival": timezone.localtime(schedule.arrival_datetime),
        "passengers": sum(b.seats_booked for b in live),
        "paid": sum((b.amount_paid for b in live if b.payment_status == Booking.PaymentStatus.PAID), Decimal("0")),
    }


def trips_on_road(buses=None, now=None):
    """{bus_id: trip facts} for trips that have left, not yet arrived, and
    still have passengers booked on them."""
    now = now or timezone.now()
    today = timezone.localdate()
    schedules = (
        Schedule.objects.filter(status=Schedule.Status.SCHEDULED,
                                departure_date__gte=today - timedelta(days=LOOK_BACK_DAYS),
                                departure_date__lte=today)
        .select_related("route", "bus")
        .prefetch_related("bookings__changes")
    )
    if buses is not None:
        schedules = schedules.filter(bus__in=buses)
    on_road = {}
    for schedule in schedules:
        if schedule.departure_datetime <= now < schedule.arrival_datetime:
            facts = _trip_facts(schedule)
            if facts["passengers"]:
                on_road[schedule.bus_id] = facts
    return on_road


def upcoming_trips(bus, now=None):
    """Trips on this bus that have not left yet, soonest first, with how many
    passengers are booked and what they paid."""
    now = now or timezone.now()
    schedules = (
        bus.schedules.filter(status=Schedule.Status.SCHEDULED, departure_date__gte=timezone.localdate())
        .select_related("route", "bus")
        .prefetch_related("bookings__changes")
        .order_by("departure_date", "departure_time")
    )
    return [_trip_facts(s) for s in schedules if s.departure_datetime > now]


def replacement_buses(bus, trips):
    """Buses that could take over all these trips: same type, at least as many
    seats (so every booked seat number exists), in service, and free at the
    time of every trip."""
    candidates = (
        Bus.objects.filter(bus_type=bus.bus_type, total_seats__gte=bus.total_seats,
                           is_active=True, is_retired=False)
        .exclude(pk=bus.pk).exclude(status__in=OFF_ROAD)
    )
    schedules = [t["schedule"] for t in trips]
    free = []
    for candidate in candidates:
        busy = [s for s in candidate.schedules.filter(status=Schedule.Status.SCHEDULED).select_related("route")]
        clash = any(
            other.departure_datetime < trip.arrival_datetime and trip.departure_datetime < other.arrival_datetime
            for trip in schedules for other in busy
        )
        if not clash:
            free.append(candidate)
    return free


def totals(trips):
    return {
        "trips": len(trips),
        "passengers": sum(t["passengers"] for t in trips),
        "paid": sum((t["paid"] for t in trips), Decimal("0")),
    }


@transaction.atomic
def move_trips(trips, new_bus):
    """Put these trips on another bus. Passengers keep their seat numbers.
    Returns the ids of the bookings to email."""
    from bookings.models import Booking
    ids = []
    for trip in trips:
        schedule = trip["schedule"]
        schedule.bus = new_bus
        schedule.full_clean()  # the overlap check runs again here
        schedule.save(update_fields=["bus"])
        ids += list(schedule.bookings.filter(status=Booking.Status.CONFIRMED).values_list("pk", flat=True))
    return ids


@transaction.atomic
def cancel_trips(trips):
    """Cancel these trips: every live booking is cancelled, the paid ones
    refunded in full. Returns (bookings cancelled, the ids to email)."""
    from bookings.services import cancel_trip_bookings
    cancelled, ids = 0, []
    for trip in trips:
        schedule = trip["schedule"]
        schedule.status = Schedule.Status.CANCELLED
        schedule.save(update_fields=["status"])
        count, _, trip_ids = cancel_trip_bookings(schedule)
        cancelled += count
        ids += trip_ids
    return cancelled, ids


def delete_or_retire(bus):
    """Really delete a bus that never had a trip; retire one that did.
    Returns "deleted" or "retired"."""
    if bus.schedules.exists():
        bus.is_active = False
        bus.is_retired = True
        bus.status = Bus.Status.UNAVAILABLE
        bus.save(update_fields=["is_active", "is_retired", "status"])
        return "retired"
    bus.delete()
    return "deleted"
