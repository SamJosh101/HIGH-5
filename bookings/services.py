from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .models import Booking, PassengerDetail
from .seats import seat_codes, sort_key, taken_seats


class BookingError(Exception):
    """Raised when a booking operation cannot be completed."""

    def __init__(self, message, taken_seats=()):
        super().__init__(message)
        # Seats someone else booked first, so the page can grey them out.
        self.taken_seats = list(taken_seats)


def get_available_seats(schedule):
    """
    Return the number of seats available for a schedule.
    Cancelled bookings are excluded.
    """

    booked_seats = Booking.objects.filter(
        schedule=schedule,
        status=Booking.Status.CONFIRMED
    ).aggregate(
        total=Sum("seats_booked")
    )["total"] or 0

    total_seats = schedule.bus.total_seats

    return total_seats - booked_seats


@transaction.atomic
def create_booking(passenger, schedule, passengers):
    """
    Create a booking safely while preventing overbooking.

    passengers should be a list of dictionaries containing:
    full_name, phone and optionally email.
    """

    # Lock the schedule so simultaneous bookings cannot
    # both claim the same remaining seats.
    schedule = schedule.__class__.objects.select_for_update().get(
        pk=schedule.pk
    )

    # Check that the passenger account is allowed to book.
    if not passenger.is_authenticated:
        raise BookingError("You must log in before booking.")

    if passenger.role != "PASSENGER":
        raise BookingError("Only passengers can create bookings.")

    # Check that the trip is still available.
    if schedule.status != "SCHEDULED":
        raise BookingError("This trip is not available for booking.")

    if not schedule.bus.is_active or not schedule.route.is_active:
        raise BookingError("This bus or route is no longer active.")

    # Prevent booking trips that have already departed.
    if schedule.departure_datetime <= timezone.now():
        raise BookingError("This trip has already departed.")

    seats_requested = len(passengers)

    if seats_requested < 1:
        raise BookingError("You must provide at least one passenger.")

    if seats_requested > 10:
        raise BookingError("You can book a maximum of 10 seats at once.")

    # Calculate available seats while holding the schedule lock.
    available_seats = get_available_seats(schedule)

    if seats_requested > available_seats:
        raise BookingError(
            f"Only {available_seats} seat(s) are available."
        )

    seats = _choose_seats(schedule, passengers)

    # Calculate the total fare on the server.
    total_amount = schedule.fare * seats_requested

    # Create the booking. Payment is taken when booking, so it is Paid straight
    # away and no admin has to confirm it (Booking.save() records paid_at).
    booking = Booking.objects.create(
        passenger=passenger,
        schedule=schedule,
        seats_booked=seats_requested,
        total_amount=total_amount,
        payment_status=Booking.PaymentStatus.PAID,
    )

    # Save each passenger's details.
    for passenger_data, seat in zip(passengers, seats):
        detail = PassengerDetail(
            booking=booking,
            full_name=passenger_data["full_name"],
            phone=passenger_data["phone"],
            email=passenger_data.get("email", ""),
            seat_number=seat
        )

        detail.full_clean()
        detail.save()

    return booking


def _choose_seats(schedule, passengers):
    """One seat code per passenger, checked while the trip row is locked.

    If the passengers chose seats (the seat map), every one must have a seat,
    each seat must exist on this bus and be free. If nobody chose a seat (an
    API client), the first free seats from the front are given out."""
    all_seats = seat_codes(schedule.bus)
    taken = taken_seats(schedule)
    chosen = [str(p.get("seat") or "").strip().upper() for p in passengers]

    if not any(chosen):
        free = [code for code in all_seats if code not in taken]
        if len(free) < len(passengers):
            raise BookingError("There are not enough free seats on this trip.")
        return free[: len(passengers)]

    if not all(chosen):
        raise BookingError("Choose a seat for every passenger.")
    if len(set(chosen)) != len(chosen):
        raise BookingError("Each passenger needs a different seat.")
    unknown = [code for code in chosen if code not in all_seats]
    if unknown:
        raise BookingError(f"Seat {', '.join(unknown)} does not exist on this bus.")
    clash = sorted((code for code in chosen if code in taken), key=sort_key)
    if clash:
        were = "was" if len(clash) == 1 else "were"
        raise BookingError(
            f"Seat {', '.join(clash)} {were} just booked by someone else. "
            "Your other choices are kept; please pick another seat.",
            taken_seats=clash,
        )
    return chosen


@transaction.atomic
def cancel_booking(passenger, booking_id):
    """
    Cancel a passenger's booking before the cancellation cutoff.
    """

    # Find the booking first so we know which schedule to lock.
    try:
        existing_booking = Booking.objects.get(
            pk=booking_id,
            passenger=passenger
        )
    except Booking.DoesNotExist:
        raise BookingError("Booking not found.")

    # Lock the schedule to coordinate booking and cancellation.
    schedule = existing_booking.schedule.__class__.objects.select_for_update().get(
        pk=existing_booking.schedule_id
    )

    # Lock and retrieve the booking again.
    booking = Booking.objects.select_for_update().get(
        pk=booking_id,
        passenger=passenger
    )

    if booking.status != Booking.Status.CONFIRMED:
        raise BookingError("This booking cannot be cancelled.")

    # Get the cancellation cutoff from project settings.
    cutoff_hours = getattr(
        settings,
        "BOOKING_CANCELLATION_CUTOFF_HOURS",
        24
    )

    cutoff_time = schedule.departure_datetime - timedelta(
        hours=cutoff_hours
    )

    # If HIGH 5 moved the trip, the passenger may cancel with a full refund
    # right up to departure: the new time was not their choice.
    moved_by_company = booking.notice == Booking.Notice.TRIP_MOVED
    if moved_by_company and timezone.now() >= schedule.departure_datetime:
        raise BookingError("This trip has already left.")
    if not moved_by_company and timezone.now() >= cutoff_time:
        raise BookingError(
            f"Bookings must be cancelled at least {cutoff_hours} "
            "hours before departure."
        )

    # Update booking status.
    booking.status = Booking.Status.CANCELLED
    booking.cancelled_at = timezone.now()

    # Cancelling is only allowed before the cutoff, so a paid booking is
    # refunded in full; it then no longer counts as revenue anywhere.
    if booking.payment_status == Booking.PaymentStatus.PAID:
        booking.payment_status = Booking.PaymentStatus.REFUNDED

    booking.save(
        update_fields=["status", "cancelled_at", "payment_status"]
    )

    return booking


@transaction.atomic
def cancel_trip_bookings(schedule):
    """The company cancelled this trip: cancel every live booking on it and
    refund the paid ones (no cutoff applies; it is not the passenger's choice).
    Returns (bookings cancelled, of which refunded, their ids) – the ids are
    for the "trip cancelled" emails, which are sent after this commits."""
    now = timezone.now()
    ids = list(
        Booking.objects.select_for_update()
        .filter(schedule=schedule, status=Booking.Status.CONFIRMED)
        .values_list("pk", flat=True)
    )
    live = Booking.objects.filter(pk__in=ids)
    # flag it on each passenger's My Bookings until they dismiss it
    live.update(notice=Booking.Notice.TRIP_CANCELLED, notice_text="", notice_at=now, notice_dismissed=False)
    refunded = live.filter(payment_status=Booking.PaymentStatus.PAID).update(
        status=Booking.Status.CANCELLED, cancelled_at=now, payment_status=Booking.PaymentStatus.REFUNDED)
    unpaid = live.filter(status=Booking.Status.CONFIRMED).update(status=Booking.Status.CANCELLED, cancelled_at=now)
    return refunded + unpaid, refunded, ids


def mark_trip_moved(schedule, old_departure):
    """The company moved this trip to another date or time: flag every live
    booking on it (My Bookings notice; these passengers may now cancel with a
    full refund until departure). Returns the booking ids, for the emails."""
    was = timezone.localtime(old_departure)
    text = f"{was:%a} {was.day} {was:%b}, {was.strftime('%I:%M %p').lstrip('0')}"  # e.g. "Sat 29 Nov, 7:00 AM"
    live = Booking.objects.filter(schedule=schedule, status=Booking.Status.CONFIRMED)
    ids = list(live.values_list("pk", flat=True))
    live.update(notice=Booking.Notice.TRIP_MOVED, notice_text=text, notice_at=timezone.now(), notice_dismissed=False)
    return ids


# ---------------------------------------------------------------------------
# Can't make it / missed the bus (decided with Sam, Nov 2026)
#   * up to the cutoff (5 h)      -> cancel, full refund (cancel_booking above)
#   * last 5 h before departure   -> forfeit (no refund) or move to any trip
#   * missed the bus, 24 h after  -> move to any later trip, else forfeited
# Moving costs 30% of what was paid for the seats, plus the difference if the
# new trip costs more (a cheaper trip gives nothing back). Paid at once.
# ---------------------------------------------------------------------------
CHANGE_FEE_RATE = Decimal("0.30")
MISSED_BUS_HOURS = 24


def boarding_recorded(schedule):
    """Did staff tick anyone as boarded on this trip's passenger list? Only then
    does "nobody on this booking boarded" mean the passenger missed the bus
    (otherwise everyone who travelled could claim it)."""
    return PassengerDetail.objects.filter(booking__schedule=schedule, boarded=True).exists()


def booking_window(booking, now=None):
    """What the passenger can do with this booking right now:
    "free" (cancel with refund), "late" (forfeit or move), "missed" (move)
    or None. Also returns the times that bound the windows."""
    now = now or timezone.now()
    departure = booking.schedule.departure_datetime
    cutoff = departure - timedelta(hours=settings.BOOKING_CANCELLATION_CUTOFF_HOURS)
    missed_until = departure + timedelta(hours=MISSED_BUS_HOURS)
    times = {"cutoff": cutoff, "departure": departure, "missed_until": missed_until}
    if booking.status == Booking.Status.CONFIRMED and now < cutoff:
        return "free", times
    if booking.status == Booking.Status.CONFIRMED and now < departure:
        return "late", times
    if (booking.status in (Booking.Status.CONFIRMED, Booking.Status.COMPLETED)
            and departure <= now < missed_until
            and not any(p.boarded for p in booking.passengers.all())
            and boarding_recorded(booking.schedule)):
        return "missed", times
    return None, times


def paid_for_seats(booking):
    """What was paid for the seats themselves: the booking fare plus any fare
    differences paid when moving (change fees are not included)."""
    return booking.total_amount + sum((c.fare_difference for c in booking.changes.all()), Decimal("0"))


def quote_change(booking, new_schedule):
    """Change fee, fare difference and total to pay for moving to new_schedule."""
    seats_paid = paid_for_seats(booking)
    fee = (seats_paid * CHANGE_FEE_RATE).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    new_fares = new_schedule.fare * booking.seats_booked
    difference = max(Decimal("0"), new_fares - seats_paid)
    return {"fee": fee, "difference": difference, "total": fee + difference,
            "seats_paid": seats_paid, "new_fares": new_fares}


@transaction.atomic
def forfeit_booking(passenger, booking_ref):
    """Give up the booking in the last hours before departure: the seats are
    freed for others and the money is kept (no refund)."""
    booking = Booking.objects.select_for_update().filter(booking_ref=booking_ref, passenger=passenger).first()
    if booking is None:
        raise BookingError("Booking not found.")
    window, _ = booking_window(booking)
    if window == "free":
        raise BookingError("You can still cancel this booking with a full refund.")
    if window != "late":
        raise BookingError("This booking can no longer be given up.")
    booking.status = Booking.Status.FORFEITED
    booking.cancelled_at = timezone.now()
    booking.save(update_fields=["status", "cancelled_at"])
    return booking


@transaction.atomic
def change_booking(passenger, booking_ref, new_schedule_id, seats=()):
    """Move a booking to another trip (any route) in the "late" or "missed"
    window. `seats` are seat codes for the new trip, one per traveller in the
    order of the travellers; empty = the first free seats are given out.
    Returns (booking, BookingChange)."""
    from .models import BookingChange
    from transport.models import Schedule

    booking = Booking.objects.select_for_update().filter(booking_ref=booking_ref, passenger=passenger).first()
    if booking is None:
        raise BookingError("Booking not found.")
    window, _ = booking_window(booking)
    if window not in ("late", "missed"):
        raise BookingError("This booking cannot be moved to another trip now.")

    try:
        new_schedule = Schedule.objects.select_for_update().select_related("route", "bus").get(pk=new_schedule_id)
    except (Schedule.DoesNotExist, ValueError, TypeError):
        raise BookingError("That trip does not exist.")
    if new_schedule.pk == booking.schedule_id:
        raise BookingError("Choose a different trip from the one you have.")
    if new_schedule.status != Schedule.Status.SCHEDULED or not (new_schedule.route.is_active and new_schedule.bus.is_active):
        raise BookingError("That trip is not available.")
    if new_schedule.departure_datetime <= timezone.now():
        raise BookingError("That trip has already left. Choose a later one.")
    if get_available_seats(new_schedule) < booking.seats_booked:
        raise BookingError(f"That trip does not have {booking.seats_booked} free seats.")

    travellers = list(booking.passengers.order_by("pk"))
    codes = [str(s or "").strip().upper() for s in seats]
    if any(codes) and len(codes) != len(travellers):
        raise BookingError(f"Pick {len(travellers)} seats, one for each traveller.")
    chosen = _choose_seats(new_schedule, [{"seat": c} for c in codes] if any(codes) else [{} for _ in travellers])

    quote = quote_change(booking, new_schedule)
    change = BookingChange.objects.create(
        booking=booking, from_schedule_id=booking.schedule_id, to_schedule=new_schedule,
        reason=BookingChange.Reason.LATE if window == "late" else BookingChange.Reason.MISSED,
        change_fee=quote["fee"], fare_difference=quote["difference"], amount_paid=quote["total"],
    )
    for traveller, code in zip(travellers, chosen):
        traveller.seat_number = code
        traveller.boarded = False
        traveller.save(update_fields=["seat_number", "boarded"])
    booking.schedule = new_schedule
    booking.status = Booking.Status.CONFIRMED  # a missed trip may already be marked Completed
    booking.notice, booking.notice_text, booking.notice_dismissed = "", "", False
    booking.save(update_fields=["schedule", "status", "notice", "notice_text", "notice_dismissed"])
    return booking, change


def get_passenger_bookings(passenger):
    """
    Retrieve all bookings belonging to a passenger.
    """

    return Booking.objects.filter(
        passenger=passenger
    ).select_related(
        "schedule",
        "schedule__route",
        "schedule__bus"
    ).prefetch_related(
        "passengers",
        "changes",
    ).order_by(
        "-booked_at"
    )


def get_booking_details(passenger, booking_ref):
    """
    Retrieve one booking using its unique reference.
    Only the passenger who owns the booking can access it.
    """

    try:
        return Booking.objects.select_related(
            "schedule",
            "schedule__route",
            "schedule__bus",
            "passenger"
        ).prefetch_related(
            "passengers",
            "changes",
        ).get(
            booking_ref=booking_ref,
            passenger=passenger
        )

    except Booking.DoesNotExist:
        raise BookingError("Booking not found.")