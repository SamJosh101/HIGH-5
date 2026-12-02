from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.views.decorators.http import require_POST
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from accounts.permissions import admin_required
from .forms import BusForm, RouteForm, ScheduleForm
from .models import Bus, Route, Schedule


def _cancel_bookings_note(request, schedule):
    """Cancel (and refund) every booking on a trip the company cancelled, email
    everyone on those bookings, and say what happened."""
    # bookings depends on transport, not the reverse, so import here
    from bookings.emails import send_trip_cancelled_emails
    from bookings.services import cancel_trip_bookings

    cancelled, refunded, ids = cancel_trip_bookings(schedule)
    if not cancelled:
        return "It had no bookings."
    note = (f"{cancelled} booking{'s' if cancelled != 1 else ''} cancelled"
            f"{f', {refunded} marked refunded' if refunded else ''}.")
    sent = send_trip_cancelled_emails(ids, request.build_absolute_uri("/"))
    if sent:
        return note + f" {sent} email{'s' if sent != 1 else ''} sent to the travellers."
    return note + " The emails to the travellers could not be sent (check the email settings)."


def _moved_bookings_note(request, schedule, old_departure):
    """The company changed a trip's date or time: flag its bookings (they may
    now cancel with a full refund until departure) and email everyone on them."""
    from bookings.emails import send_trip_moved_emails
    from bookings.services import mark_trip_moved

    ids = mark_trip_moved(schedule, old_departure)
    if not ids:
        return ""
    note = f"{len(ids)} booking{'s' if len(ids) != 1 else ''} told about the new time."
    sent = send_trip_moved_emails(ids, request.build_absolute_uri("/"))
    if sent:
        return note + f" {sent} email{'s' if sent != 1 else ''} sent."
    return note + " The emails could not be sent (check the email settings)."


# Buses an admin has taken off the road (Maintenance, Unavailable). They can't
# be given new trips, and the app never sets these two statuses itself.
from . import bus_rules  # noqa: E402
from .bus_rules import OFF_ROAD  # noqa: E402


def _refresh_bus_status(bus):
    """Assigned while the bus has any scheduled trip, Available otherwise.
    A bus in Maintenance or Unavailable keeps that status."""
    if bus.status in OFF_ROAD:
        return
    busy = bus.schedules.filter(status=Schedule.Status.SCHEDULED).exists()
    status = Bus.Status.ASSIGNED if busy else Bus.Status.AVAILABLE
    if bus.status != status:
        bus.status = status
        bus.save(update_fields=["status"])


def _repeat_note(schedule):
    """An admin marked a trip Completed: make its return trip (transport/repeat.py)."""
    from .repeat import repeat_trip

    new = repeat_trip(schedule)
    _refresh_bus_status(schedule.bus)
    if new:
        when = timezone.localtime(new.departure_datetime)
        return (f" Return trip added: {new.route.origin} → {new.route.destination}, "
                f"{when:%a} {when.day} {when:%b}, {when.hour % 12 or 12}:{when:%M %p}.")
    schedule.refresh_from_db()
    return f" Not repeated: {schedule.repeat_note}." if schedule.repeat_note else ""


@admin_required
def manage_index(request):
    today = timezone.localdate()
    context = {
        "route_count": Route.objects.count(),
        "bus_count": Bus.objects.filter(is_retired=False).count(),
        "schedule_count": Schedule.objects.count(),
        "today_departures": Schedule.objects.filter(departure_date=today).exclude(status=Schedule.Status.CANCELLED).count(),
        "available_buses": Bus.objects.filter(status=Bus.Status.AVAILABLE, is_active=True).count(),
    }
    return render(request, "transport/manage_index.html", context)


@admin_required
def route_list(request):
    routes = Route.objects.all()
    query = request.GET.get("q", "").strip()
    active = request.GET.get("active", "")
    if query:
        routes = routes.filter(Q(origin__icontains=query) | Q(destination__icontains=query))
    if active:
        routes = routes.filter(is_active=active == "active")
    return render(request, "transport/routes.html", {
        "routes": Paginator(routes, 20).get_page(request.GET.get("page")),
        "q": query,
        "active": active,
    })


@admin_required
def route_create(request):
    form = RouteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Route added.")
        return redirect("transport:route_list")
    return render(request, "transport/route_form.html", {"form": form, "title": "Add route"})


@admin_required
def route_edit(request, pk):
    route = get_object_or_404(Route, pk=pk)
    form = RouteForm(request.POST or None, instance=route)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Route updated.")
        return redirect("transport:route_list")
    return render(request, "transport/route_form.html", {"form": form, "title": "Edit route", "object": route})


@admin_required
def route_delete(request, pk):
    route = get_object_or_404(Route, pk=pk)
    if request.method != "POST":
        return redirect("transport:route_list")
    if route.schedules.exists():
        messages.error(request, "Route cannot be deleted because schedules are linked to it.")
    else:
        route.delete()
        messages.success(request, "Route deleted.")
    return redirect("transport:route_list")


@admin_required
def bus_list(request):
    buses = Bus.objects.filter(is_retired=False)
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    if query:
        buses = buses.filter(name_or_plate__icontains=query)
    if status:
        buses = buses.filter(status=status)
    page = Paginator(buses, 20).get_page(request.GET.get("page"))
    on_road = bus_rules.trips_on_road(buses=list(page.object_list))
    for bus in page:
        bus.on_road = on_road.get(bus.pk)
    return render(request, "transport/buses.html", {
        "buses": page,
        "q": query,
        "status": status,
        "statuses": Bus.Status.choices,
    })


@admin_required
def bus_create(request):
    form = BusForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Bus registered.")
        return redirect("transport:bus_list")
    return render(request, "transport/bus_form.html", {"form": form, "title": "Register bus"})


@admin_required
def bus_edit(request, pk):
    bus = get_object_or_404(Bus, pk=pk, is_retired=False)
    was_active, was_status = bus.is_active, bus.status  # the form changes `bus` when it validates
    form = BusForm(request.POST or None, instance=bus)
    if request.method == "POST" and form.is_valid():
        going_off = (was_active and not form.cleaned_data["is_active"]) or (
            was_status not in OFF_ROAD and form.cleaned_data["status"] in OFF_ROAD)
        if going_off:
            fresh = Bus.objects.get(pk=bus.pk)  # facts about the saved bus, not the edited copy
            if form.cleaned_data["status"] in OFF_ROAD and form.cleaned_data["status"] != was_status:
                action = f"Send {fresh.name_or_plate} to {form.cleaned_data['status'].lower()}?"                     if form.cleaned_data["status"] == Bus.Status.MAINTENANCE else f"Mark {fresh.name_or_plate} unavailable?"
            else:
                action = f"Take {fresh.name_or_plate} out of service?"
            result = _off_road(request, fresh, mode="edit", title=action,
                               keep=[(k, v) for k, vs in request.POST.lists() for v in vs
                                     if k not in ("csrfmiddlewaretoken", "plan", "new_bus")])
            if result is not None:
                return result
        form.save()
        _refresh_bus_status(bus)
        messages.success(request, "Bus updated." + getattr(request, "off_road_note", ""))
        return redirect("transport:bus_list")
    return render(request, "transport/bus_form.html", {"form": form, "title": "Edit bus", "object": bus})


@admin_required
def bus_delete(request, pk):
    """GET: what deleting this bus would do (blocked while it is on the road;
    move or cancel its upcoming trips). POST: do it. A bus that has past trips
    is retired instead of deleted."""
    bus = get_object_or_404(Bus, pk=pk, is_retired=False)
    result = _off_road(request, bus, mode="delete", title=f"Delete bus {bus.name_or_plate}?")
    if result is not None:
        return result
    done = bus_rules.delete_or_retire(bus)
    note = getattr(request, "off_road_note", "")
    if done == "deleted":
        messages.success(request, f"Bus {bus.name_or_plate} deleted." + note)
    else:
        messages.success(request, f"Bus {bus.name_or_plate} retired: it has past trips, so it is kept for the "
                                  f"records but hidden and can't get new trips." + note)
    return redirect("transport:bus_list")


def _off_road(request, bus, mode, title, keep=()):
    """Shared by delete and edit. Returns a response to show (the blocked
    card, or the move/cancel choice), or None when the caller may go ahead
    (after moving or cancelling the trips; request.off_road_note says what
    happened)."""
    on_road = bus_rules.trips_on_road(buses=[bus]).get(bus.pk)
    trips = bus_rules.upcoming_trips(bus)
    plan = request.POST.get("plan") if request.method == "POST" else None
    context = {
        "bus": bus, "mode": mode, "title": title, "keep": keep, "on_road": on_road,
        "trips": trips, "totals": bus_rules.totals(trips),
        "action_url": request.path,
    }
    if on_road:
        return render(request, "transport/bus_off_road.html", context, status=409 if request.method == "POST" else 200)
    if not trips:
        if mode == "delete" and request.method != "POST":
            return render(request, "transport/bus_off_road.html", context)
        return None
    candidates = bus_rules.replacement_buses(bus, trips)
    context["candidates"] = candidates
    if plan == "move":
        new_bus = next((c for c in candidates if str(c.pk) == request.POST.get("new_bus")), None)
        if new_bus is None:
            context["error"] = "Choose a bus that is free for all these trips."
            return render(request, "transport/bus_off_road.html", context, status=400)
        ids = bus_rules.move_trips(trips, new_bus)
        _refresh_bus_status(new_bus)
        sent = 0
        if ids:
            from bookings.emails import send_bus_changed_emails
            sent = send_bus_changed_emails(ids, request.build_absolute_uri("/"), bus.name_or_plate)
        request.off_road_note = (f" {len(trips)} trip{'s' if len(trips) != 1 else ''} moved to {new_bus.name_or_plate}"
                                 + (f"; {sent} email{'s' if sent != 1 else ''} sent." if sent else "."))
        return None
    if plan == "cancel":
        cancelled, ids = bus_rules.cancel_trips(trips)
        sent = 0
        if ids:
            from bookings.emails import send_trip_cancelled_emails
            sent = send_trip_cancelled_emails(ids, request.build_absolute_uri("/"))
        request.off_road_note = (f" {len(trips)} trip{'s' if len(trips) != 1 else ''} cancelled, "
                                 f"{cancelled} booking{'s' if cancelled != 1 else ''} refunded"
                                 + (f"; {sent} email{'s' if sent != 1 else ''} sent." if sent else "."))
        return None
    return render(request, "transport/bus_off_road.html", context)


@admin_required
def schedule_list(request):
    schedules = Schedule.objects.select_related("route", "bus", "next_trip", "next_trip__route")
    period = request.GET.get("period", "upcoming")
    query = request.GET.get("q", "").strip()
    today = timezone.localdate()
    if period == "completed":
        schedules = schedules.filter(status=Schedule.Status.COMPLETED)
    elif period == "cancelled":
        schedules = schedules.filter(status=Schedule.Status.CANCELLED)
    elif period == "departed":
        # Trips whose day has passed but nobody marked Completed yet: newest first.
        schedules = schedules.filter(departure_date__lt=today, status=Schedule.Status.SCHEDULED).order_by(
            "-departure_date", "-departure_time")
    else:
        schedules = schedules.filter(departure_date__gte=today, status=Schedule.Status.SCHEDULED)
    if query:
        schedules = schedules.filter(
            Q(route__origin__icontains=query)
            | Q(route__destination__icontains=query)
            | Q(bus__name_or_plate__icontains=query)
        )
    return render(request, "transport/schedules.html", {
        "schedules": Paginator(schedules, 20).get_page(request.GET.get("page")),
        "period": period,
        "q": query,
    })


@admin_required
def schedule_create(request):
    form = ScheduleForm(request.POST or None)
    form.fields["route"].queryset = Route.objects.filter(is_active=True)
    form.fields["bus"].queryset = Bus.objects.filter(is_active=True).exclude(status__in=OFF_ROAD)
    if request.method == "POST" and form.is_valid():
        schedule = form.save(commit=False)
        try:
            schedule.full_clean()
            schedule.save()
        except Exception as exc:
            form.add_error(None, exc)
        else:
            _refresh_bus_status(schedule.bus)
            messages.success(request, "Schedule created.")
            return redirect("transport:schedule_list")
    return render(request, "transport/schedule_form.html", {"form": form, "title": "Create schedule"})


@admin_required
def schedule_edit(request, pk):
    schedule = get_object_or_404(Schedule.objects.select_related("route", "bus"), pk=pk)
    was_status = schedule.status  # the form changes `schedule` in place when it validates
    was_departure = schedule.departure_datetime
    form = ScheduleForm(request.POST or None, instance=schedule)
    # Keep the trip's own route and bus in the lists even if they were retired
    # since, so an old trip can still be edited (for example marked Completed).
    form.fields["route"].queryset = Route.objects.filter(Q(is_active=True) | Q(pk=schedule.route_id))
    form.fields["bus"].queryset = Bus.objects.filter(
        Q(is_active=True) & ~Q(status__in=OFF_ROAD) | Q(pk=schedule.bus_id))
    old_bus = schedule.bus
    if request.method == "POST" and form.is_valid():
        updated = form.save(commit=False)
        try:
            updated.full_clean()
            updated.save()
        except Exception as exc:
            form.add_error(None, exc)
        else:
            # the trip may have moved to another bus: both buses' statuses can change
            _refresh_bus_status(old_bus)
            if updated.bus_id != old_bus.pk:
                _refresh_bus_status(updated.bus)
            note = ""
            if was_status != Schedule.Status.CANCELLED and updated.status == Schedule.Status.CANCELLED:
                note = " " + _cancel_bookings_note(request, updated)
            elif was_status != Schedule.Status.COMPLETED and updated.status == Schedule.Status.COMPLETED:
                note = _repeat_note(updated)
            elif updated.status == Schedule.Status.SCHEDULED and updated.departure_datetime != was_departure:
                moved = _moved_bookings_note(request, updated, was_departure)
                note = f" {moved}" if moved else ""
            messages.success(request, "Schedule updated." + note)
            return redirect("transport:schedule_list")
    return render(request, "transport/schedule_form.html", {"form": form, "title": "Update schedule", "object": schedule})


@admin_required
def schedule_passengers(request, pk):
    """Everyone travelling on one trip, sorted by seat, for the driver's list."""
    from bookings.models import Booking, PassengerDetail
    from bookings.seats import sort_key

    schedule = get_object_or_404(Schedule.objects.select_related("route", "bus"), pk=pk)
    # Live bookings only: confirmed (still to travel) or completed (already travelled).
    bookings = list(
        Booking.objects.filter(schedule=schedule)
        .exclude(status__in=(Booking.Status.CANCELLED, Booking.Status.FORFEITED))
        .select_related("passenger")
        .prefetch_related("changes")
    )
    travellers = sorted(
        PassengerDetail.objects.filter(booking__in=bookings).select_related("booking", "booking__passenger"),
        # travellers booked before seat selection have no seat: list them last
        key=lambda p: (not p.seat_number, sort_key(p.seat_number) if p.seat_number else (0, ""), p.pk),
    )
    paid = [b for b in bookings if b.payment_status == Booking.PaymentStatus.PAID]
    unpaid = [b for b in bookings if b.payment_status == Booking.PaymentStatus.PENDING]
    seats_taken = sum(b.seats_booked for b in bookings)
    total_seats = schedule.bus.total_seats
    return render(request, "transport/schedule_passengers.html", {
        "schedule": schedule,
        "travellers": travellers,
        "booking_count": len(bookings),
        "seats_taken": seats_taken,
        "fill": round(seats_taken * 100 / total_seats) if total_seats else 0,
        "paid_amount": sum(b.amount_paid for b in paid),
        "paid_seats": sum(b.seats_booked for b in paid),
        "unpaid_amount": sum(b.total_amount for b in unpaid),
        "unpaid_seats": sum(b.seats_booked for b in unpaid),
        "unpaid_bookings": len(unpaid),
        "cancelled_bookings": Booking.objects.filter(schedule=schedule, status=Booking.Status.CANCELLED).count(),
        "forfeited_bookings": Booking.objects.filter(schedule=schedule, status=Booking.Status.FORFEITED).count(),
        "boarded_count": sum(1 for t in travellers if t.boarded),
    })


@require_POST
@admin_required
def schedule_boarded(request, pk):
    """Save the "Boarded" ticks of a trip's passenger list. A booking where
    nobody boarded (once boarding was recorded) counts as a missed bus: the
    passenger may move it to a later trip for 24 hours."""
    from bookings.models import Booking, PassengerDetail

    schedule = get_object_or_404(Schedule, pk=pk)
    ticked = {int(v) for v in request.POST.getlist("boarded") if v.isdigit()}
    travellers = PassengerDetail.objects.filter(booking__schedule=schedule).exclude(
        booking__status__in=(Booking.Status.CANCELLED, Booking.Status.FORFEITED))
    travellers.filter(pk__in=ticked).update(boarded=True)
    travellers.exclude(pk__in=ticked).update(boarded=False)
    boarded = travellers.filter(boarded=True).count()
    messages.success(request, f"Boarding saved: {boarded} of {travellers.count()} travellers on board.")
    return redirect("transport:schedule_passengers", pk=schedule.pk)


@admin_required
def schedule_cancel(request, pk):
    schedule = get_object_or_404(Schedule, pk=pk)
    if request.method == "POST" and schedule.status == Schedule.Status.SCHEDULED:
        schedule.status = Schedule.Status.CANCELLED
        schedule.save(update_fields=["status"])
        _refresh_bus_status(schedule.bus)
        messages.success(request, "Schedule cancelled. " + _cancel_bookings_note(request, schedule))
    return redirect("transport:schedule_list")
