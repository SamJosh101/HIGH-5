from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from .models import Bus, Route, Schedule


class TransportModelTests(TestCase):
    def setUp(self):
        self.route = Route.objects.create(
            origin="Lagos",
            destination="Ibadan",
            distance_km=130,
            duration_estimate=timedelta(hours=2),
        )
        self.bus = Bus.objects.create(
            name_or_plate="LSD-123",
            bus_type=Bus.BusType.STANDARD,
            total_seats=40,
        )

    def test_route_rejects_same_origin_and_destination(self):
        route = Route(origin="Lagos", destination="lagos", distance_km=1, duration_estimate=timedelta(hours=1))
        with self.assertRaises(ValidationError):
            route.full_clean()

    def test_duplicate_registration_number_is_rejected(self):
        duplicate = Bus(name_or_plate="lsd-123", bus_type=Bus.BusType.LUXURY, total_seats=20)
        with self.assertRaises(ValidationError):
            duplicate.full_clean()

    def test_overlapping_schedule_is_rejected(self):
        departure = timezone.localdate() + timedelta(days=2)
        first = Schedule(
            route=self.route,
            bus=self.bus,
            departure_date=departure,
            departure_time=datetime.strptime("09:00", "%H:%M").time(),
            fare="5000.00",
        )
        first.save()
        second = Schedule(
            route=self.route,
            bus=self.bus,
            departure_date=departure,
            departure_time=datetime.strptime("10:00", "%H:%M").time(),  # first runs 09:00-11:00
            fare="5000.00",
        )
        with self.assertRaises(ValidationError):
            second.full_clean()

    def test_arrival_is_departure_plus_route_duration(self):
        schedule = Schedule(
            route=self.route,
            bus=self.bus,
            departure_date=timezone.localdate() + timedelta(days=2),
            departure_time=datetime.strptime("22:30", "%H:%M").time(),
            fare="5000.00",
        )
        self.assertEqual(schedule.arrival_datetime - schedule.departure_datetime, timedelta(hours=2))
        self.assertEqual(schedule.arrival_time.strftime("%H:%M"), "00:30")  # next day

    def test_bus_types_follow_the_srs(self):
        self.assertEqual(Bus.BusType.values, ["STANDARD", "LUXURY", "SLEEPER"])


class TransportPermissionTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email="daniel@example.com",
            password="Strongpass123",
            full_name="Daniel",
            role=User.Role.ADMIN,
        )
        self.passenger = User.objects.create_user(
            email="passenger@example.com",
            password="Strongpass123",
            full_name="Passenger",
        )

    def test_passenger_cannot_manage_routes(self):
        self.client.force_login(self.passenger)
        response = self.client.get(reverse("transport:route_list"))
        self.assertEqual(response.status_code, 403)

    def test_admin_can_manage_routes(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("transport:route_list"))
        self.assertEqual(response.status_code, 200)

    def test_bus_with_past_schedules_is_kept_not_crashed(self):
        route = Route.objects.create(origin="Lagos", destination="Abuja", distance_km=760,
                                     duration_estimate=timedelta(hours=10))
        bus = Bus.objects.create(name_or_plate="ABC-999", bus_type=Bus.BusType.LUXURY, total_seats=44)
        Schedule.objects.create(route=route, bus=bus, departure_date=timezone.localdate() + timedelta(days=1),
                                departure_time=datetime.strptime("07:30", "%H:%M").time(), fare="24000.00",
                                status=Schedule.Status.CANCELLED)
        self.client.force_login(self.admin)
        response = self.client.post(reverse("transport:bus_delete", args=[bus.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "retired")  # kept for the records, hidden from the list
        self.assertTrue(Bus.objects.get(pk=bus.pk).is_retired)


class PastScheduleEditTests(TestCase):
    """A trip that has already left can still be edited, but not moved into the past."""

    def setUp(self):
        self.admin = User.objects.create_user(
            email="ops@example.com", password="Strongpass123", full_name="Ops", role=User.Role.ADMIN,
        )
        route = Route.objects.create(origin="Lagos", destination="Ibadan", distance_km=130,
                                     duration_estimate=timedelta(hours=2))
        bus = Bus.objects.create(name_or_plate="PST-001", bus_type=Bus.BusType.STANDARD, total_seats=40)
        # Created directly (no clean), as if it was booked before the day passed.
        self.schedule = Schedule.objects.create(
            route=route, bus=bus, departure_date=timezone.localdate() - timedelta(days=1),
            departure_time=datetime.strptime("07:00", "%H:%M").time(), fare="10000.00",
        )
        self.client.force_login(self.admin)

    def post_edit(self, **changes):
        s = self.schedule
        data = {"route": s.route_id, "bus": s.bus_id, "departure_date": s.departure_date.isoformat(),
                "departure_time": "07:00", "fare": "10000.00", "status": s.status, **changes}
        return self.client.post(reverse("transport:schedule_edit", args=[s.pk]), data)

    def test_past_trip_can_be_marked_completed(self):
        response = self.post_edit(status=Schedule.Status.COMPLETED)
        self.assertRedirects(response, reverse("transport:schedule_list"))
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.status, Schedule.Status.COMPLETED)

    def test_past_trip_fare_can_be_corrected_even_if_bus_retired(self):
        self.schedule.bus.is_active = False
        self.schedule.bus.save()
        self.post_edit(fare="12000.00")
        self.schedule.refresh_from_db()
        self.assertEqual(str(self.schedule.fare), "12000.00")

    def test_moving_a_trip_to_another_past_time_is_rejected(self):
        response = self.post_edit(departure_time="08:00")
        self.assertContains(response, "Departure cannot be in the past.")

    def test_departed_tab_lists_past_trips_not_yet_completed(self):
        response = self.client.get(reverse("transport:schedule_list"), {"period": "departed"})
        self.assertContains(response, "PST-001")
        response = self.client.get(reverse("transport:schedule_list"))
        self.assertNotContains(response, "PST-001")


class TripCancellationTests(TestCase):
    """When the company cancels a trip, its bookings are cancelled and paid ones refunded."""

    def setUp(self):
        from bookings.models import Booking
        self.Booking = Booking
        self.admin = User.objects.create_user(email="ops2@example.com", password="Strongpass123",
                                              full_name="Ops", role=User.Role.ADMIN)
        rider = User.objects.create_user(email="rider2@example.com", password="Strongpass123", full_name="Rider")
        route = Route.objects.create(origin="Lagos", destination="Benin", distance_km=320,
                                     duration_estimate=timedelta(hours=5))
        bus = Bus.objects.create(name_or_plate="CXL-001", bus_type=Bus.BusType.STANDARD, total_seats=40)
        self.schedule = Schedule.objects.create(route=route, bus=bus, fare="8000.00",
                                                departure_date=timezone.localdate() + timedelta(days=3),
                                                departure_time=datetime.strptime("06:00", "%H:%M").time())
        make = lambda payment: Booking.objects.create(passenger=rider, schedule=self.schedule, seats_booked=1,
                                                      total_amount="8000.00", payment_status=payment)
        self.paid = make(Booking.PaymentStatus.PAID)
        self.unpaid = make(Booking.PaymentStatus.PENDING)
        self.client.force_login(self.admin)

    def check_cascade(self, response):
        self.paid.refresh_from_db()
        self.unpaid.refresh_from_db()
        self.assertEqual((self.paid.status, self.paid.payment_status),
                         (self.Booking.Status.CANCELLED, self.Booking.PaymentStatus.REFUNDED))
        self.assertEqual((self.unpaid.status, self.unpaid.payment_status),
                         (self.Booking.Status.CANCELLED, self.Booking.PaymentStatus.PENDING))
        self.assertIsNotNone(self.paid.cancelled_at)
        self.assertContains(response, "2 bookings cancelled, 1 marked refunded")

    def test_cancel_trip_button_cancels_and_refunds_bookings(self):
        response = self.client.post(reverse("transport:schedule_cancel", args=[self.schedule.pk]), follow=True)
        self.check_cascade(response)

    def test_setting_status_to_cancelled_in_the_edit_form_does_the_same(self):
        s = self.schedule
        response = self.client.post(reverse("transport:schedule_edit", args=[s.pk]), {
            "route": s.route_id, "bus": s.bus_id, "departure_date": s.departure_date.isoformat(),
            "departure_time": "06:00", "fare": "8000.00", "status": Schedule.Status.CANCELLED}, follow=True)
        self.check_cascade(response)


class BusStatusTests(TestCase):
    """Bus status follows its trips; Maintenance and Unavailable buses get no new trips."""

    def setUp(self):
        self.admin = User.objects.create_user(email="ops3@example.com", password="Strongpass123",
                                              full_name="Ops", role=User.Role.ADMIN)
        self.route = Route.objects.create(origin="Lagos", destination="Ilorin", distance_km=300,
                                          duration_estimate=timedelta(hours=5))
        self.bus = Bus.objects.create(name_or_plate="BST-001", bus_type=Bus.BusType.STANDARD, total_seats=40)
        self.other_bus = Bus.objects.create(name_or_plate="BST-002", bus_type=Bus.BusType.STANDARD, total_seats=40)
        self.day = timezone.localdate() + timedelta(days=3)
        self.client.force_login(self.admin)

    def trip(self, hour, bus=None):
        return Schedule.objects.create(route=self.route, bus=bus or self.bus, fare="9000.00", departure_date=self.day,
                                       departure_time=datetime.strptime(f"{hour:02d}:00", "%H:%M").time())

    def form_data(self, bus, hour=6, **changes):
        return {"route": self.route.pk, "bus": bus.pk, "departure_date": self.day.isoformat(),
                "departure_time": f"{hour:02d}:00", "fare": "9000.00", "status": Schedule.Status.SCHEDULED,
                **changes}

    def status_of(self, bus):
        bus.refresh_from_db()
        return bus.status

    def test_maintenance_and_unavailable_buses_cannot_get_a_new_trip(self):
        for status in (Bus.Status.MAINTENANCE, Bus.Status.UNAVAILABLE):
            self.bus.status = status
            self.bus.save()
            response = self.client.post(reverse("transport:schedule_create"), self.form_data(self.bus))
            self.assertEqual(response.status_code, 200)  # form shown again with an error
            self.assertFalse(Schedule.objects.filter(bus=self.bus).exists())
            self.assertEqual(self.status_of(self.bus), status)
            page = self.client.get(reverse("transport:schedule_create"))
            self.assertNotContains(page, "BST-001")
            self.assertContains(page, "BST-002")

    def test_new_trip_marks_the_bus_assigned(self):
        self.client.post(reverse("transport:schedule_create"), self.form_data(self.bus))
        self.assertEqual(self.status_of(self.bus), Bus.Status.ASSIGNED)

    def test_editing_one_trip_keeps_a_bus_with_other_trips_assigned(self):
        first = self.trip(6)
        self.trip(18)
        Bus.objects.filter(pk=self.bus.pk).update(status=Bus.Status.ASSIGNED)
        self.client.post(reverse("transport:schedule_edit", args=[first.pk]), self.form_data(self.bus, fare="9500.00"))
        self.assertEqual(self.status_of(self.bus), Bus.Status.ASSIGNED)

    def test_moving_the_only_trip_to_another_bus_frees_the_first(self):
        only = self.trip(6)
        Bus.objects.filter(pk=self.bus.pk).update(status=Bus.Status.ASSIGNED)
        self.client.post(reverse("transport:schedule_edit", args=[only.pk]), self.form_data(self.other_bus))
        self.assertEqual(self.status_of(self.bus), Bus.Status.AVAILABLE)
        self.assertEqual(self.status_of(self.other_bus), Bus.Status.ASSIGNED)

    def test_cancelling_a_trip_in_the_edit_form_keeps_other_trips_assigned(self):
        first = self.trip(6)
        self.trip(18)
        Bus.objects.filter(pk=self.bus.pk).update(status=Bus.Status.ASSIGNED)
        self.client.post(reverse("transport:schedule_edit", args=[first.pk]),
                         self.form_data(self.bus, status=Schedule.Status.CANCELLED))
        self.assertEqual(self.status_of(self.bus), Bus.Status.ASSIGNED)

    def test_editing_a_trip_does_not_overwrite_maintenance(self):
        trip = self.trip(6)
        Bus.objects.filter(pk=self.bus.pk).update(status=Bus.Status.MAINTENANCE)
        response = self.client.post(reverse("transport:schedule_edit", args=[trip.pk]),
                                    self.form_data(self.bus, fare="9500.00"))
        self.assertRedirects(response, reverse("transport:schedule_list"))
        self.assertEqual(self.status_of(self.bus), Bus.Status.MAINTENANCE)


class BusOffRoadTests(TestCase):
    """Taking a bus off the road (transport/bus_rules.py, decided with Sam, Dec 2026)."""

    def setUp(self):
        from bookings.models import Booking
        self.Booking = Booking
        self.admin = User.objects.create_user(email="ops-off@example.com", password="Strongpass123",
                                              full_name="Ops", role=User.Role.ADMIN)
        self.rider = User.objects.create_user(email="rider-off@example.com", password="Strongpass123",
                                              full_name="Rider Off", email_verified=True)
        self.route = Route.objects.create(origin="Lagos", destination="Ibadan", distance_km=130,
                                          duration_estimate=timedelta(hours=3))
        self.bus = Bus.objects.create(name_or_plate="OFF-001", bus_type=Bus.BusType.STANDARD, total_seats=40)
        self.client.force_login(self.admin)

    def trip(self, hours_from_now, bus=None):
        leaves = timezone.localtime() + timedelta(hours=hours_from_now)
        return Schedule.objects.create(route=self.route, bus=bus or self.bus, fare="6000.00",
                                       departure_date=leaves.date(),
                                       departure_time=leaves.time().replace(second=0, microsecond=0))

    def book(self, schedule, seat="3A"):
        booking = self.Booking.objects.create(passenger=self.rider, schedule=schedule, seats_booked=1,
                                              total_amount="6000.00",
                                              payment_status=self.Booking.PaymentStatus.PAID)
        booking.passengers.create(full_name="Rider Off", phone="+2348031112222", seat_number=seat)
        return booking

    def edit_data(self, **changes):
        return {"name_or_plate": self.bus.name_or_plate, "bus_type": self.bus.bus_type,
                "total_seats": self.bus.total_seats, "status": self.bus.status, "is_active": "on", **changes}

    # --- on the road ---------------------------------------------------------
    def test_bus_on_the_road_with_passengers_cannot_be_deleted(self):
        self.book(self.trip(-1))  # left an hour ago, arrives in two
        page = self.client.get(reverse("transport:bus_delete", args=[self.bus.pk]))
        self.assertContains(page, "is on the road")
        self.assertContains(page, "1 passenger")
        response = self.client.post(reverse("transport:bus_delete", args=[self.bus.pk]), {"plan": "cancel"})
        self.assertEqual(response.status_code, 409)
        self.bus.refresh_from_db()
        self.assertFalse(self.bus.is_retired)

    def test_bus_on_the_road_cannot_go_to_maintenance_or_be_deactivated(self):
        self.book(self.trip(-1))
        for changes in ({"status": Bus.Status.MAINTENANCE}, {"is_active": ""}):
            data = self.edit_data(**changes)
            if not data["is_active"]:
                del data["is_active"]
            response = self.client.post(reverse("transport:bus_edit", args=[self.bus.pk]), data)
            self.assertContains(response, "is on the road", status_code=409)
            self.bus.refresh_from_db()
            self.assertTrue(self.bus.is_active)
            self.assertNotEqual(self.bus.status, Bus.Status.MAINTENANCE)

    def test_bus_on_the_road_without_passengers_is_not_blocked(self):
        self.trip(-1)  # left empty
        response = self.client.post(reverse("transport:bus_delete", args=[self.bus.pk]), follow=True)
        self.assertContains(response, "retired")

    def test_bus_list_shows_on_the_road(self):
        self.book(self.trip(-1))
        self.assertContains(self.client.get(reverse("transport:bus_list")), "On the road")

    # --- upcoming trips ------------------------------------------------------
    def test_delete_shows_the_choice_then_cancels_refunds_and_emails(self):
        from django.core import mail
        upcoming = self.trip(30)
        booking = self.book(upcoming)
        page = self.client.get(reverse("transport:bus_delete", args=[self.bus.pk]))
        self.assertContains(page, "Cancel the trips")
        self.assertContains(page, "No free standard bus")  # no other bus exists
        self.client.post(reverse("transport:bus_delete", args=[self.bus.pk]), {"plan": "cancel"})
        booking.refresh_from_db()
        upcoming.refresh_from_db()
        self.bus.refresh_from_db()
        self.assertEqual(upcoming.status, Schedule.Status.CANCELLED)
        self.assertEqual(booking.status, self.Booking.Status.CANCELLED)
        self.assertEqual(booking.payment_status, self.Booking.PaymentStatus.REFUNDED)
        self.assertEqual([m.to[0] for m in mail.outbox], ["rider-off@example.com"])
        self.assertTrue(self.bus.is_retired)  # it had trips, so it is kept for the records
        self.assertNotContains(self.client.get(reverse("transport:bus_list")), '<span class="h5-ref">OFF-001')

    def test_delete_moves_trips_to_a_free_bus_of_the_same_type(self):
        from django.core import mail
        free = Bus.objects.create(name_or_plate="OFF-002", bus_type=Bus.BusType.STANDARD, total_seats=44)
        busy = Bus.objects.create(name_or_plate="OFF-003", bus_type=Bus.BusType.STANDARD, total_seats=40)
        Bus.objects.create(name_or_plate="OFF-004", bus_type=Bus.BusType.LUXURY, total_seats=40)
        upcoming = self.trip(30)
        self.trip(31, bus=busy)  # overlaps
        booking = self.book(upcoming)
        page = self.client.get(reverse("transport:bus_delete", args=[self.bus.pk]))
        self.assertContains(page, "OFF-002")
        self.assertNotContains(page, "OFF-003")
        self.assertNotContains(page, "OFF-004")
        self.client.post(reverse("transport:bus_delete", args=[self.bus.pk]), {"plan": "move", "new_bus": busy.pk})
        upcoming.refresh_from_db()
        self.assertEqual(upcoming.bus, self.bus)  # refused: that bus is not free
        self.client.post(reverse("transport:bus_delete", args=[self.bus.pk]), {"plan": "move", "new_bus": free.pk})
        upcoming.refresh_from_db()
        booking.refresh_from_db()
        self.assertEqual(upcoming.bus, free)
        self.assertEqual(booking.status, self.Booking.Status.CONFIRMED)
        self.assertEqual(booking.passengers.get().seat_number, "3A")
        self.assertIn("new bus", mail.outbox[0].subject.lower())
        self.assertIn("OFF-001", mail.outbox[0].body)

    def test_maintenance_with_upcoming_trips_asks_first(self):
        upcoming = self.trip(30)
        self.book(upcoming)
        page = self.client.post(reverse("transport:bus_edit", args=[self.bus.pk]),
                                self.edit_data(status=Bus.Status.MAINTENANCE))
        self.assertContains(page, "Send OFF-001 to maintenance?")
        self.bus.refresh_from_db()
        self.assertNotEqual(self.bus.status, Bus.Status.MAINTENANCE)
        self.client.post(reverse("transport:bus_edit", args=[self.bus.pk]),
                         {**self.edit_data(status=Bus.Status.MAINTENANCE), "plan": "cancel"})
        self.bus.refresh_from_db()
        upcoming.refresh_from_db()
        self.assertEqual(self.bus.status, Bus.Status.MAINTENANCE)
        self.assertEqual(upcoming.status, Schedule.Status.CANCELLED)

    def test_bus_never_used_is_really_deleted(self):
        self.client.post(reverse("transport:bus_delete", args=[self.bus.pk]))
        self.assertFalse(Bus.objects.filter(pk=self.bus.pk).exists())

    def test_forfeited_bookings_are_not_refunded(self):
        upcoming = self.trip(30)
        gone = self.book(upcoming)
        gone.status = self.Booking.Status.FORFEITED
        gone.save()
        self.client.post(reverse("transport:bus_delete", args=[self.bus.pk]), {"plan": "cancel"})
        gone.refresh_from_db()
        self.assertEqual(gone.status, self.Booking.Status.FORFEITED)
        self.assertEqual(gone.payment_status, self.Booking.PaymentStatus.PAID)


class RepeatTripTests(TestCase):
    """Trips that repeat by themselves (transport/repeat.py, decided with Sam, Dec 2026):
    after a trip is completed the same bus makes the return trip, after its rest days."""

    def setUp(self):
        from django.core.management import call_command

        self.call_command = call_command
        self.admin = User.objects.create_user(email="ops-rep@example.com", password="Strongpass123",
                                              full_name="Ops", role=User.Role.ADMIN)
        self.route = Route.objects.create(origin="Lagos", destination="Abuja", distance_km=760,
                                          duration_estimate=timedelta(hours=10))
        self.bus = Bus.objects.create(name_or_plate="REP-001", bus_type=Bus.BusType.STANDARD, total_seats=40,
                                      status=Bus.Status.ASSIGNED)

    def finished_trip(self, days_ago=0, hour=None, **extra):
        """A trip that has already arrived (left 11 hours ago, or `days_ago` days earlier at `hour`)."""
        if hour is None:
            leaves = timezone.localtime() - timedelta(hours=11, days=days_ago)
        else:
            day = timezone.localdate() - timedelta(days=days_ago)
            leaves = timezone.make_aware(datetime.combine(day, datetime.min.time().replace(hour=hour)))
        fields = {"route": self.route, "bus": self.bus, "fare": "25000.00", "departure_date": leaves.date(),
                  "departure_time": leaves.time().replace(second=0, microsecond=0), **extra}
        return Schedule.objects.create(**fields)

    def complete(self):
        from io import StringIO
        out = StringIO()
        self.call_command("complete_bookings", stdout=out)
        return out.getvalue()

    def test_completing_a_trip_adds_the_return_trip_after_the_rest(self):
        trip = self.finished_trip(rest_days=1)
        output = self.complete()
        self.assertIn("1 return trip(s) added", output)
        trip.refresh_from_db()
        self.assertEqual(trip.status, Schedule.Status.COMPLETED)
        nxt = trip.next_trip
        arrived = timezone.localtime(trip.arrival_datetime).date()
        self.assertEqual((nxt.route.origin, nxt.route.destination), ("Abuja", "Lagos"))
        self.assertEqual(nxt.departure_date, arrived + timedelta(days=2))  # arrival day, 1 rest day, then go
        self.assertEqual(nxt.departure_time, trip.departure_time)
        self.assertEqual(nxt.bus, self.bus)
        self.assertEqual(str(nxt.fare), "25000.00")
        self.assertEqual((nxt.status, nxt.repeats, nxt.rest_days), (Schedule.Status.SCHEDULED, True, 1))
        self.assertEqual(trip.repeat_note, "")
        self.bus.refresh_from_db()
        self.assertEqual(self.bus.status, Bus.Status.ASSIGNED)
        # the return route was added with the same distance and time
        self.assertEqual(nxt.route.distance_km, 760)
        self.assertEqual(nxt.route.duration_estimate, timedelta(hours=10))

    def test_rest_days_set_the_gap(self):
        for rest in (0, 3):
            with self.subTest(rest=rest):
                Schedule.objects.all().delete()
                trip = self.finished_trip(rest_days=rest)
                self.complete()
                trip.refresh_from_db()
                arrived = timezone.localtime(trip.arrival_datetime).date()
                self.assertEqual(trip.next_trip.departure_date, arrived + timedelta(days=rest + 1))
                self.assertEqual(trip.next_trip.rest_days, rest)

    def test_the_return_trip_then_goes_back_on_the_first_route(self):
        trip = self.finished_trip(rest_days=0)
        self.complete()
        back = Schedule.objects.get(repeated_from=trip)
        # pretend the return trip has been driven too
        from transport.repeat import repeat_trip
        back.status = Schedule.Status.COMPLETED
        back.save()
        again = repeat_trip(back, now=back.arrival_datetime)
        self.assertEqual(again.route, self.route)  # the original Lagos → Abuja, not a copy
        self.assertEqual(Route.objects.count(), 2)

    def test_a_trip_gets_only_one_next_trip(self):
        trip = self.finished_trip()
        self.complete()
        self.complete()
        from transport.repeat import repeat_trip
        trip.refresh_from_db()
        repeat_trip(trip)
        self.assertEqual(Schedule.objects.filter(repeated_from=trip).count(), 1)

    def test_one_off_trip_does_not_repeat(self):
        trip = self.finished_trip(repeats=False)
        self.complete()
        trip.refresh_from_db()
        self.assertEqual(Schedule.objects.count(), 1)
        self.assertEqual(trip.repeat_note, "")
        self.bus.refresh_from_db()
        self.assertEqual(self.bus.status, Bus.Status.AVAILABLE)

    def test_cancelled_trip_does_not_repeat(self):
        self.finished_trip(status=Schedule.Status.CANCELLED)
        self.complete()
        self.assertEqual(Schedule.objects.count(), 1)

    def test_bus_off_the_road_does_not_repeat_and_says_why(self):
        for changes, why in (({"status": Bus.Status.MAINTENANCE}, "REP-001 is in maintenance"),
                             ({"status": Bus.Status.UNAVAILABLE}, "REP-001 is unavailable"),
                             ({"is_active": False}, "REP-001 is inactive"),
                             ({"is_retired": True}, "REP-001 is retired")):
            with self.subTest(why=why):
                Schedule.objects.all().delete()
                Bus.objects.filter(pk=self.bus.pk).update(**{"status": Bus.Status.ASSIGNED, "is_active": True,
                                                             "is_retired": False, **changes})
                trip = self.finished_trip()
                self.complete()
                trip.refresh_from_db()
                self.assertEqual(trip.repeat_note, why)
                self.assertFalse(Schedule.objects.filter(repeated_from=trip).exists())

    def test_switched_off_return_route_does_not_repeat(self):
        Route.objects.create(origin="Abuja", destination="Lagos", distance_km=760,
                             duration_estimate=timedelta(hours=10), is_active=False)
        trip = self.finished_trip()
        self.complete()
        trip.refresh_from_db()
        self.assertEqual(trip.repeat_note, "the Abuja → Lagos route is switched off")

    def test_bus_already_busy_then_does_not_repeat(self):
        trip = self.finished_trip(rest_days=1)
        arrived = timezone.localtime(trip.arrival_datetime).date()
        other = Route.objects.create(origin="Lagos", destination="Ibadan", distance_km=130,
                                     duration_estimate=timedelta(hours=2))
        Schedule.objects.create(route=other, bus=self.bus, fare="6000.00",
                                departure_date=arrived + timedelta(days=2), departure_time=trip.departure_time)
        self.complete()
        trip.refresh_from_db()
        self.assertIn("REP-001 already has a trip on", trip.repeat_note)
        self.assertFalse(Schedule.objects.filter(repeated_from=trip).exists())

    def test_fare_comes_from_the_last_trip_on_the_return_route(self):
        back = Route.objects.create(origin="Abuja", destination="Lagos", distance_km=760,
                                    duration_estimate=timedelta(hours=10))
        other_bus = Bus.objects.create(name_or_plate="REP-002", bus_type=Bus.BusType.STANDARD, total_seats=40)
        Schedule.objects.create(route=back, bus=other_bus, fare="27500.00", status=Schedule.Status.COMPLETED,
                                departure_date=timezone.localdate() - timedelta(days=5), departure_time=datetime.min.time())
        trip = self.finished_trip()
        self.complete()
        trip.refresh_from_db()
        self.assertEqual(str(trip.next_trip.fare), "27500.00")

    def test_late_job_never_makes_a_trip_in_the_past(self):
        trip = self.finished_trip(days_ago=6, hour=6, rest_days=1)  # the job did not run for days
        self.complete()
        trip.refresh_from_db()
        self.assertGreater(trip.next_trip.departure_datetime, timezone.now())
        self.assertLessEqual(trip.next_trip.departure_datetime, timezone.now() + timedelta(days=1))

    def test_admin_marking_completed_adds_the_return_trip(self):
        trip = self.finished_trip()
        self.client.force_login(self.admin)
        response = self.client.post(reverse("transport:schedule_edit", args=[trip.pk]), {
            "route": self.route.pk, "bus": self.bus.pk, "departure_date": trip.departure_date.isoformat(),
            "departure_time": trip.departure_time.strftime("%H:%M"), "fare": "25000.00",
            "status": "COMPLETED", "repeats": "on", "rest_days": "1"}, follow=True)
        self.assertContains(response, "Return trip added: Abuja → Lagos")
        nxt = Schedule.objects.get(repeated_from=trip)
        completed = self.client.get(reverse("transport:schedule_list"), {"period": "completed"})
        self.assertContains(completed, f"↻ Next: Abuja → Lagos, {nxt.departure_date:%a} {nxt.departure_date.day}")
        upcoming = self.client.get(reverse("transport:schedule_list"))
        self.assertContains(upcoming, "↻ Repeats · rest 1 day")

    def test_completed_tab_says_why_a_trip_did_not_repeat(self):
        Bus.objects.filter(pk=self.bus.pk).update(status=Bus.Status.MAINTENANCE)
        self.finished_trip()
        self.complete()
        self.client.force_login(self.admin)
        page = self.client.get(reverse("transport:schedule_list"), {"period": "completed"})
        self.assertContains(page, "Not repeated: REP-001 is in maintenance")

    def test_form_saves_the_repeat_settings_and_checks_rest_days(self):
        self.client.force_login(self.admin)
        leaves = timezone.localdate() + timedelta(days=3)
        data = {"route": self.route.pk, "bus": self.bus.pk, "departure_date": leaves.isoformat(),
                "departure_time": "08:00", "fare": "25000.00", "status": "SCHEDULED", "rest_days": "2"}
        page = self.client.get(reverse("transport:schedule_create"))
        self.assertContains(page, "Repeat this trip")
        self.assertContains(page, 'name="repeats"')
        self.client.post(reverse("transport:schedule_create"), data)  # switch left off: a one-off trip
        trip = Schedule.objects.get()
        self.assertEqual((trip.repeats, trip.rest_days), (False, 2))
        response = self.client.post(reverse("transport:schedule_create"),
                                    {**data, "departure_time": "20:00", "repeats": "on", "rest_days": "9"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Schedule.objects.count(), 1)

    def test_new_trips_repeat_by_default(self):
        trip = Schedule.objects.create(route=self.route, bus=self.bus, fare="1.00",
                                       departure_date=timezone.localdate() + timedelta(days=2),
                                       departure_time=datetime.min.time())
        self.assertTrue(trip.repeats)
        self.assertEqual(trip.rest_days, 1)
        self.client.force_login(self.admin)
        page = self.client.get(reverse("transport:schedule_create"))
        self.assertRegex(page.content.decode(), r'<input type="checkbox" name="repeats"[^>]*checked')
