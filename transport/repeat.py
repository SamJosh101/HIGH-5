"""Trips that repeat by themselves. Rules decided with Sam (Dec 2026),
design: docs/design/repeat-trips-concept.png.

* Every trip repeats unless the admin switches "Repeat this trip" off.
* When a trip is **completed** (by the `complete_bookings` job or by an admin
  marking it Completed), the same bus makes the **return trip** (Lagos → Abuja
  is followed by Abuja → Lagos, then Lagos → Abuja again, and so on).
* The bus first rests `rest_days` whole days: the next trip leaves on
  arrival day + rest days + 1, at the same time of day as the trip it follows.
  If that time has already gone (the job did not run for a while), it moves to
  the next day it can still be booked.
* Fare: the last fare used on the return route, or the same fare if that
  route has had no trips yet. A missing return route is added with the same
  distance and travel time.
* No new trip when the bus is retired, inactive, in Maintenance or
  Unavailable, the return route is switched off, or the bus already has a trip
  then. The reason is kept in `repeat_note` and shown on the Completed tab.
* Cancelled trips never repeat. A trip only ever gets one next trip.
"""

from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Bus, Route, Schedule

# How far ahead we look for a free day before giving up (only reached if the job stopped for weeks).
_MAX_DAYS_FORWARD = 60


def next_departure(schedule, now=None):
    """When the bus leaves again: arrival day + rest days + 1, same time of day,
    never in the past. Returns an aware datetime."""
    now = now or timezone.now()
    arrived = timezone.localtime(schedule.arrival_datetime).date()
    day = arrived + timedelta(days=schedule.rest_days + 1)
    tz = timezone.get_current_timezone()
    leaves = timezone.make_aware(datetime.combine(day, schedule.departure_time), tz)
    while leaves <= now:
        day += timedelta(days=1)
        leaves = timezone.make_aware(datetime.combine(day, schedule.departure_time), tz)
    return leaves


def return_route(route):
    """The way back (Abuja → Lagos for Lagos → Abuja). Added if it does not exist yet."""
    back = Route.objects.filter(origin__iexact=route.destination, destination__iexact=route.origin).first()
    if back is None:
        back = Route.objects.create(
            origin=route.destination, destination=route.origin, distance_km=route.distance_km,
            duration_estimate=route.duration_estimate,
            description="Return route added automatically for repeating trips.",
        )
    return back


def _why_not(bus, back):
    """The reason this bus can't make the return trip, or '' if it can."""
    if bus.is_retired:
        return f"{bus.name_or_plate} is retired"
    if not bus.is_active:
        return f"{bus.name_or_plate} is inactive"
    if bus.status == Bus.Status.MAINTENANCE:
        return f"{bus.name_or_plate} is in maintenance"
    if bus.status == Bus.Status.UNAVAILABLE:
        return f"{bus.name_or_plate} is unavailable"
    if not back.is_active:
        return f"the {back.origin} → {back.destination} route is switched off"
    return ""


def _fare_for(back, schedule):
    last = (Schedule.objects.filter(route=back).exclude(status=Schedule.Status.CANCELLED)
            .order_by("-departure_date", "-departure_time").first())
    return last.fare if last else schedule.fare


def repeat_trip(schedule, now=None):
    """Make the next trip after this completed one. Returns the new trip, or
    None (the reason is saved in schedule.repeat_note when there is one).
    Safe to call more than once: a trip never gets two next trips."""
    if schedule.status != Schedule.Status.COMPLETED or not schedule.repeats:
        return None
    existing = Schedule.objects.filter(repeated_from=schedule).first()
    if existing:
        return existing

    bus = Bus.objects.get(pk=schedule.bus_id)  # fresh: the admin may have just changed it
    back = return_route(schedule.route)
    reason = _why_not(bus, back)
    new = None
    if not reason:
        leaves = timezone.localtime(next_departure(schedule, now))
        new = Schedule(route=back, bus=bus, departure_date=leaves.date(), departure_time=schedule.departure_time,
                       fare=_fare_for(back, schedule), repeats=True, rest_days=schedule.rest_days,
                       repeated_from=schedule)
        try:
            new.full_clean()
            with transaction.atomic():
                new.save()
        except ValidationError as error:
            new = None
            errors = getattr(error, "message_dict", {})
            if "bus" in errors or "__all__" in errors:
                reason = f"{bus.name_or_plate} already has a trip on {leaves:%a} {leaves.day} {leaves:%b}"
            else:
                reason = " ".join(m for ms in errors.values() for m in ms) or "the next trip could not be added"
        except IntegrityError:  # made at the same moment by another request
            return Schedule.objects.filter(repeated_from=schedule).first()

    if new and bus.status == Bus.Status.AVAILABLE:
        bus.status = Bus.Status.ASSIGNED
        bus.save(update_fields=["status"])
    note = "" if new else reason[:200]
    if schedule.repeat_note != note:
        schedule.repeat_note = note
        schedule.save(update_fields=["repeat_note"])
    return new
