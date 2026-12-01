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
