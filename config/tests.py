"""Project-wide configuration and database tests."""

import re

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils.http import urlencode

PASSWORD = "Str0ng-pass-123"


def add_trip(origin, destination, fare="5000.00", hours=2, at=(8, 0), days=1, status="SCHEDULED"):
    """One schedule (and its route and bus, if new) `days` from today."""
    from datetime import time, timedelta

    from django.utils import timezone

    from transport.models import Bus, Route, Schedule

    route, _ = Route.objects.get_or_create(
        origin=origin, destination=destination, defaults={"distance_km": 100, "duration_estimate": timedelta(hours=hours)}
    )
    bus, _ = Bus.objects.get_or_create(name_or_plate=f"T-{route.pk}", defaults={"bus_type": "STANDARD", "total_seats": 44})
    return Schedule.objects.create(route=route, bus=bus, departure_date=timezone.localdate() + timedelta(days=days),
                                   departure_time=time(*at), fare=fare, status=status)


def make_user(role):
    return get_user_model().objects.create_user(
        email=f"{role.lower()}@example.com", password=PASSWORD, full_name=f"Pat {role.title()}", role=role,
        email_verified=True,
    )


def nav_html(response):
    """Only the site header (desktop pill + mobile menu), not the page body or footer."""
    html = response.content.decode()
    start = html.index('<header class="h5-hnav"')
    return html[start:html.index("</header>", start)]


class ConfigurationTests(TestCase):
    def test_custom_user_model_active(self):
        self.assertEqual(settings.AUTH_USER_MODEL, "accounts.User")
        self.assertEqual(get_user_model()._meta.label, "accounts.User")

    def test_all_apps_installed(self):
        for app in ("accounts", "transport", "bookings", "dashboard"):
            with self.subTest(app=app):
                self.assertTrue(any(a.split(".")[0] == app for a in settings.INSTALLED_APPS))

    def test_security_middleware_enabled(self):
        for mw in (
            "django.middleware.security.SecurityMiddleware",
            "django.middleware.csrf.CsrfViewMiddleware",
            "django.contrib.auth.middleware.AuthenticationMiddleware",
            "django.middleware.clickjacking.XFrameOptionsMiddleware",
        ):
            with self.subTest(middleware=mw):
                self.assertIn(mw, settings.MIDDLEWARE)

    def test_secret_key_not_default_placeholder(self):
        self.assertNotIn(settings.SECRET_KEY, ("", "change-me"))

    def test_homepage_renders_base_template(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "base.html")
        self.assertContains(response, "HIGH 5")


class HomepageTests(TestCase):
    def test_homepage_has_no_trip_search_form(self):
        """Trip search lives on the Book a Trip page only, for every visitor type."""
        for role in (None, "PASSENGER"):
            with self.subTest(role=role):
                self.client.logout()
                if role:
                    self.client.force_login(make_user(role))
                response = self.client.get(reverse("home"))
                self.assertNotContains(response, 'id="h5Search"')
                for field in ('name="origin"', 'name="destination"', 'name="date"', 'name="passengers"'):
                    self.assertNotContains(response, field)

    def test_book_a_trip_page_still_has_the_search_form(self):
        self.client.force_login(make_user("PASSENGER"))
        response = self.client.get(reverse("bookings:search"))
        self.assertContains(response, f'action="{reverse("bookings:search")}"')
        for field in ('name="origin"', 'name="destination"', 'name="date"', 'name="passengers"'):
            self.assertContains(response, field)

    def test_homepage_assets_and_sections(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, "css/home.css")
        self.assertContains(response, "js/home.js")
        for section_id in ('id="routes"', 'id="how"', 'id="support"'):
            self.assertContains(response, section_id)

    def test_cancellation_cutoff_comes_from_settings(self):
        with self.settings(BOOKING_CANCELLATION_CUTOFF_HOURS=12):
            response = self.client.get(reverse("home"))
        self.assertContains(response, "up to 12 hours before departure")


class AssetVersionTests(TestCase):
    def test_css_and_js_links_carry_a_version(self):
        with self.settings(ASSET_VERSION="r42"):
            response = self.client.get(reverse("home"))
        for asset in ("css/high5.css?v=r42", "css/home.css?v=r42", "js/high5.js?v=r42", "js/home.js?v=r42"):
            self.assertContains(response, asset)


class NavigationVisibilityTests(TestCase):
    """The navbar follows Django's real login state (strict lists, see nav_links.html)."""

    LOGGED_OUT = (">Routes<", ">Support<", ">How It Works<")
    PASSENGER = (">Book a Trip<", ">My Bookings<", ">History<")

    def assert_nav(self, response, shown, hidden):
        nav = nav_html(response)
        for label in shown:
            self.assertIn(label, nav)
        for label in hidden:
            self.assertNotIn(label, nav)

    def test_logged_out_nav(self):
        response = self.client.get(reverse("home"))
        self.assert_nav(response, self.LOGGED_OUT, self.PASSENGER + (">Dashboard<", ">Transport<"))
        nav = nav_html(response)
        self.assertIn(reverse("accounts:login"), nav)
        self.assertIn(reverse("accounts:register"), nav)
        self.assertNotIn(reverse("accounts:logout"), nav)

    def test_logged_out_page_never_offers_booking_links(self):
        response = self.client.get(reverse("home"))
        for label in (">Book a Trip<", ">My Bookings<", ">History<", "Book a trip &rarr;"):
            self.assertNotContains(response, label)

    def test_passenger_nav(self):
        self.client.force_login(make_user("PASSENGER"))
        response = self.client.get(reverse("home"))
        self.assert_nav(response, self.PASSENGER, self.LOGGED_OUT + (">Dashboard<", ">Log in<", ">Sign up<"))
        self.assertIn(reverse("accounts:logout"), nav_html(response))

    def test_admin_nav(self):
        self.client.force_login(make_user("ADMIN"))
        response = self.client.get(reverse("home"))
        self.assert_nav(response, (">Dashboard<", ">Transport<"), self.LOGGED_OUT + self.PASSENGER)

    def test_nav_changes_immediately_on_login_and_logout(self):
        make_user("PASSENGER")
        self.client.post(reverse("accounts:login"), {"username": "passenger@example.com", "password": PASSWORD})
        self.assert_nav(self.client.get(reverse("home")), self.PASSENGER, self.LOGGED_OUT)
        self.client.post(reverse("accounts:logout"))
        self.assert_nav(self.client.get(reverse("home")), self.LOGGED_OUT, self.PASSENGER)

    def test_current_page_is_marked_active(self):
        self.client.force_login(make_user("PASSENGER"))
        response = self.client.get(reverse("bookings:search"))
        self.assertContains(response, 'class="is-active" aria-current="page">Book a Trip<')

    def test_same_nav_and_footer_on_inner_pages(self):
        for name in ("accounts:login", "accounts:register"):
            response = self.client.get(reverse(name))
            self.assertTemplateUsed(response, "partials/navbar.html")
            self.assertContains(response, 'data-bs-theme="dark"')


class PopularRouteAccessTests(TestCase):
    """Popular routes are visible to everyone, but opening one needs a login (server-enforced)."""

    def route_url(self, origin="Eastgate", destination="Riverside"):
        return f'{reverse("bookings:search")}?{urlencode({"origin": origin, "destination": destination})}'

    def test_routes_are_visible_and_link_to_the_trip_search_when_logged_out(self):
        for origin, destination in (("Lagos", "Abuja"), ("Lagos", "Ibadan"), ("Abuja", "Kaduna"),
                                    ("Port Harcourt", "Enugu"), ("Lagos", "Benin City")):
            add_trip(origin, destination)
        response = self.client.get(reverse("home"))
        self.assertContains(response, 'id="routes"')
        self.assertContains(response, f'href="{reverse("bookings:search")}?origin=', count=4)  # top 4 only
        self.assertContains(response, 'href="/bookings/search/?origin=Abuja&amp;destination=Kaduna"')
        self.assertNotContains(response, "Port Harcourt")  # 5th route (same score, sorted by name)

    def test_logged_out_route_click_redirects_to_login_with_the_route_kept(self):
        response = self.client.get(self.route_url())
        expected = f'{reverse("accounts:login")}?{urlencode({"next": self.route_url()})}'
        self.assertRedirects(response, expected)

    def test_after_login_the_user_lands_on_the_prefilled_search(self):
        make_user("PASSENGER")
        login_url = f'{reverse("accounts:login")}?{urlencode({"next": self.route_url()})}'
        page = self.client.get(login_url)
        self.assertContains(page, "?next=")  # the Sign up link keeps the route too
        response = self.client.post(login_url, {"username": "passenger@example.com", "password": PASSWORD}, follow=True)
        self.assertEqual(response.redirect_chain[-1][0], self.route_url())
        self.assertContains(response, 'value="Eastgate"')
        self.assertContains(response, 'value="Riverside"')

    def sign_up(self, next_url):
        data = {"full_name": "New Rider", "email": "rider@example.com", "phone": "+2348000000000",
                "password1": PASSWORD, "password2": PASSWORD, "next": next_url}
        response = self.client.post(reverse("accounts:register"), data)
        self.assertRedirects(response, reverse("accounts:verify_email"))
        code = re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)
        return lambda: self.client.post(reverse("accounts:verify_email"), {"code": code})

    def test_after_sign_up_the_user_lands_on_the_prefilled_search(self):
        # sign up -> enter the emailed code -> log in -> back on the route the visitor clicked
        enter_code = self.sign_up(self.route_url())
        login_url = f'{reverse("accounts:login")}?{urlencode({"next": self.route_url()})}'
        self.assertRedirects(enter_code(), login_url)
        response = self.client.post(login_url, {"username": "rider@example.com", "password": PASSWORD}, follow=True)
        self.assertEqual(response.redirect_chain[-1][0], self.route_url())
        self.assertContains(response, 'value="Eastgate"')

    def test_sign_up_ignores_next_urls_on_other_sites(self):
        enter_code = self.sign_up("https://evil.example.com/")
        self.assertRedirects(enter_code(), reverse("accounts:login"))

    def test_logged_in_route_click_opens_book_a_trip_prefilled(self):
        self.client.force_login(make_user("PASSENGER"))
        response = self.client.get(self.route_url())
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "bookings/search.html")
        self.assertContains(response, 'value="Eastgate"')
        self.assertContains(response, 'value="Riverside"')

    def test_protected_pages_redirect_to_login_when_logged_out(self):
        for name in ("bookings:search", "bookings:dashboard", "dashboard:home", "transport:manage",
                     "accounts:profile", "accounts:password_change"):
            with self.subTest(url=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response["Location"].startswith(reverse("accounts:login")))


class PopularRoutesDataTests(TestCase):
    """Homepage cards come from real routes that can be booked this week, most booked first."""

    def cards(self):
        return self.client.get(reverse("home")).context["popular_routes"]

    def test_card_shows_the_route_facts(self):
        add_trip("Lagos", "Abuja", fare="25000.00", hours=10)
        add_trip("Lagos", "Abuja", fare="21000.00", hours=10, at=(15, 0))
        card = self.cards()[0]
        self.assertEqual((card["origin"], card["destination"], card["duration"]), ("Lagos", "Abuja", "10 h"))
        self.assertEqual((card["departures"], str(card["fare_from"])), (2, "21000.00"))
        self.assertContains(self.client.get(reverse("home")), "₦21,000")

    def test_most_booked_route_comes_first(self):
        from bookings.models import Booking

        add_trip("Lagos", "Ibadan", at=(7, 0))
        add_trip("Lagos", "Ibadan", at=(12, 0))  # more departures, but no bookings
        busy = add_trip("Abuja", "Kaduna")
        Booking.objects.create(passenger=make_user("PASSENGER"), schedule=busy, seats_booked=1, total_amount="1.00")
        self.assertEqual([c["origin"] for c in self.cards()], ["Abuja", "Lagos"])
        self.assertContains(self.client.get(reverse("home")), "Most booked")

    def test_only_bookable_routes_are_shown(self):
        from transport.models import Schedule

        add_trip("Lagos", "Abuja", status=Schedule.Status.CANCELLED)
        add_trip("Lagos", "Ibadan", days=30)  # not this week
        add_trip("Abuja", "Kaduna").route.__class__.objects.filter(origin="Abuja").update(is_active=False)
        self.assertEqual(self.cards(), [])

    def test_no_routes_shows_a_friendly_note(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, "New routes are being added")
        self.assertNotContains(response, "Most booked")


class BookTripPageTests(TestCase):
    """Book a Trip page with real transport data: search results, then the chosen trip's panels."""

    def setUp(self):
        from datetime import time, timedelta

        from django.utils import timezone

        from transport.models import Bus, Route, Schedule

        self.client.force_login(make_user("PASSENGER"))
        self.today = timezone.localdate()
        self.day = self.today + timedelta(days=3)
        route = Route.objects.create(origin="Lagos", destination="Abuja", distance_km=760,
                                     duration_estimate=timedelta(hours=6, minutes=15))
        bus = Bus.objects.create(name_or_plate="H5-007", bus_type=Bus.BusType.LUXURY, total_seats=44)
        self.schedule = Schedule.objects.create(route=route, bus=bus, departure_date=self.day,
                                                departure_time=time(7, 30), fare="24000.00")

    def search(self, **params):
        query = {"origin": "Lagos", "destination": "Abuja", "date": self.day.isoformat(), **params}
        return self.client.get(f'{reverse("bookings:search")}?{urlencode(query)}')

    def test_page_without_a_route_shows_the_empty_state_only(self):
        response = self.client.get(reverse("bookings:search"))
        self.assertContains(response, "Search to see trips")
        self.assertNotContains(response, 'id="h5Book"')

    def test_search_lists_matching_trips(self):
        response = self.search()
        self.assertContains(response, "Available trips")
        self.assertContains(response, "Luxury coach")
        self.assertContains(response, "6 h 15 min")
        self.assertEqual([t["schedule_id"] for t in response.context["trips"]], [self.schedule.pk])
        self.assertContains(response, "Select this trip")
        self.assertNotContains(response, 'id="h5Book"')  # nothing chosen yet

    def test_unknown_route_shows_no_trips_found(self):
        response = self.search(origin="Kano")
        self.assertContains(response, "No Kano → Abuja trips on")
        self.assertContains(response, "See all trips")

    def test_same_origin_and_destination_shows_no_trip(self):
        response = self.search(destination="lagos")
        self.assertEqual(response.context["trips"], [])
        self.assertNotContains(response, 'id="h5Book"')

    def test_choosing_a_trip_shows_its_booking_panels(self):
        response = self.search(schedule_id=self.schedule.pk)
        trip = response.context["trip"]
        self.assertEqual(str(trip["fare"]), "24000.00")
        self.assertEqual(trip["bus_type"], "Luxury")
        self.assertEqual(trip["arrival"].strftime("%H:%M"), "13:45")  # 07:30 + 6 h 15 min
        self.assertEqual((trip["total_seats"], trip["seats_left"]), (44, 44))
        for marker in ('class="h5-trip-band"', 'id="h5Book"', 'name="passengers"', "js/booking.js"):
            self.assertContains(response, marker)

    def test_passenger_count_is_cleaned(self):
        for raw, expected in (("2", 2), ("0", 1), ("abc", 1)):
            with self.subTest(passengers=raw):
                self.assertEqual(self.search(passengers=raw).context["passenger_count"], expected)
        self.assertEqual(self.search(passengers="50").context["trips"], [])  # more than the 44 seats

    def test_missing_past_or_invalid_dates_fall_back_to_today(self):
        for raw in ("", "2000-01-01", "2026-02-30", "not-a-date"):
            with self.subTest(date=raw):
                self.assertEqual(self.search(date=raw).context["travel_date"], self.today)


class DatabaseTests(TestCase):
    def test_database_connection_works(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            self.assertEqual(cursor.fetchone()[0], 1)

    def test_database_engine_matches_configuration(self):
        expected = "mysql" if settings.DB_ENGINE == "mysql" else "sqlite"
        self.assertEqual(connection.vendor, expected)

    def test_mysql_version_is_8_or_newer(self):
        if connection.vendor != "mysql":
            self.skipTest("Running on temporary SQLite - MySQL version not checked.")
        self.assertGreaterEqual(connection.mysql_version[0], 8)


class BrokenMailBackend:
    """Stands in for a mail server that refuses every message (wrong SMTP
    settings, no internet). Used by EveryEmailIsSentTests."""

    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, messages):
        raise OSError("mail server unreachable (test)")


User = get_user_model()


class EveryEmailIsSentTests(TestCase):
    """Every email HIGH 5 sends, started from the real page that sends it.
    Each one goes to the right people, comes from DEFAULT_FROM_EMAIL, has a
    plain-text body and (except Django's password reset) an HTML version, and
    its links are full addresses. Emails sent from the app:
      accounts: sign-up code, password reset
      bookings: ticket (after booking, "Email it again", after changing trip)
      transport (admin): trip cancelled, trip moved to a new time, new bus
    """

    def setUp(self):
        from datetime import time, timedelta

        from django.utils import timezone

        from bookings.models import Booking
        from transport.models import Bus, Route, Schedule

        self.Booking, self.Bus, self.Schedule = Booking, Bus, Schedule
        self.admin = User.objects.create_user(email="ops-mail@example.com", password=PASSWORD,
                                              full_name="Ops Mail", role=User.Role.ADMIN)
        self.ada = User.objects.create_user(email="ada-mail@example.com", password=PASSWORD,
                                            full_name="Ada Okafor", email_verified=True)
        self.route = Route.objects.create(origin="Lagos", destination="Ibadan", distance_km=130,
                                          duration_estimate=timedelta(hours=2))
        self.bus = Bus.objects.create(name_or_plate="MAIL-001", bus_type=Bus.BusType.STANDARD, total_seats=20)
        self.trip = Schedule.objects.create(route=self.route, bus=self.bus, fare="6000.00",
                                            departure_date=timezone.localdate() + timedelta(days=3),
                                            departure_time=time(7, 0))

    # --- helpers -------------------------------------------------------------
    def booking(self, schedule=None, traveller_email="tunde-mail@example.com"):
        """A paid booking by Ada for herself and Tunde (who gave an email)."""
        booking = self.Booking.objects.create(passenger=self.ada, schedule=schedule or self.trip, seats_booked=2,
                                              total_amount="12000.00",
                                              payment_status=self.Booking.PaymentStatus.PAID)
        booking.passengers.create(full_name="Ada Okafor", phone="+2348031110001", seat_number="1A")
        booking.passengers.create(full_name="Tunde Bello", phone="+2348031110002", email=traveller_email,
                                  seat_number="1B")
        return booking

    def assertWellFormed(self, message, html=True):
        self.assertEqual(message.from_email, settings.DEFAULT_FROM_EMAIL)
        self.assertTrue(message.subject.strip())
        self.assertNotIn("\n", message.subject)
        self.assertTrue(message.body.strip())
        self.assertNotIn("{{", message.body)  # no template tag left unfilled
        if html:
            self.assertEqual(len(message.alternatives), 1)
            body, kind = message.alternatives[0]
            self.assertEqual(kind, "text/html")
            self.assertNotIn("{{", body)
        for link in re.findall(r'href="([^"]+)"', message.alternatives[0][0] if html else ""):
            self.assertTrue(link.startswith(("http://", "https://", "mailto:")), link)

    def recipients(self):
        return sorted(address for m in mail.outbox for address in m.to)

    def admin_edit_bus(self, **changes):
        data = {"name_or_plate": self.bus.name_or_plate, "bus_type": self.bus.bus_type,
                "total_seats": self.bus.total_seats, "status": self.bus.status, "is_active": "on", **changes}
        data = {k: v for k, v in data.items() if v is not None}
        self.client.force_login(self.admin)
        return self.client.post(reverse("transport:bus_edit", args=[self.bus.pk]), data, follow=True)

    def admin_edit_trip(self, **changes):
        data = {"route": self.trip.route_id, "bus": self.trip.bus_id, "fare": "6000.00",
                "departure_date": self.trip.departure_date.isoformat(), "departure_time": "07:00",
                "status": "SCHEDULED", **changes}
        self.client.force_login(self.admin)
        return self.client.post(reverse("transport:schedule_edit", args=[self.trip.pk]), data, follow=True)

    # --- accounts --------------------------------------------------------------
    def test_sign_up_sends_the_code(self):
        self.client.post(reverse("accounts:register"), {
            "full_name": "New Rider", "email": "new-mail@example.com", "phone": "803 123 4567",
            "password1": PASSWORD, "password2": PASSWORD})
        self.assertEqual(self.recipients(), ["new-mail@example.com"])
        message = mail.outbox[0]
        self.assertWellFormed(message)
        code = re.search(r"\b(\d{6})\b", message.body).group(1)
        self.assertIn(code, message.alternatives[0][0])
        # the emailed code really verifies the account
        self.client.post(reverse("accounts:verify_email"), {"code": code})
        self.assertTrue(User.objects.get(email="new-mail@example.com").email_verified)

    def test_password_reset_link_works(self):
        self.client.post(reverse("accounts:password_reset"), {"email": "ada-mail@example.com"})
        self.assertEqual(self.recipients(), ["ada-mail@example.com"])
        message = mail.outbox[0]
        self.assertWellFormed(message, html=False)
        link = re.search(r"https?://\S+/accounts/password/reset/\S+/", message.body).group(0)
        page = self.client.get(link, follow=True)
        set_url = page.redirect_chain[-1][0] if page.redirect_chain else link
        self.client.post(set_url, {"new_password1": "An0ther-Str0ng-pass", "new_password2": "An0ther-Str0ng-pass"})
        self.ada.refresh_from_db()
        self.assertTrue(self.ada.check_password("An0ther-Str0ng-pass"))

    # --- tickets -------------------------------------------------------------
    def test_booking_emails_the_ticket(self):
        self.client.force_login(self.ada)
        response = self.client.post(reverse("bookings:booking-create"), {
            "schedule_id": self.trip.pk, "passengers": [
                {"full_name": "Ada Okafor", "phone": "+2348031110001", "seat": "1A"},
                {"full_name": "Tunde Bello", "phone": "+2348031110002", "email": "tunde-mail@example.com",
                 "seat": "1B"},
                {"full_name": "No Email", "phone": "+2348031110003", "seat": "1C"}]},
            content_type="application/json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.recipients(), ["ada-mail@example.com", "tunde-mail@example.com"])
        ref = self.Booking.objects.get().booking_ref
        for message in mail.outbox:
            self.assertWellFormed(message)
            self.assertIn(ref, message.subject)

    def test_email_it_again_sends_the_ticket_to_the_booker(self):
        booking = self.booking()
        self.client.force_login(self.ada)
        self.client.post(reverse("bookings:ticket-email", args=[booking.booking_ref]))
        self.assertEqual(self.recipients(), ["ada-mail@example.com"])
        self.assertWellFormed(mail.outbox[0])
        self.assertIn(booking.booking_ref, mail.outbox[0].subject)

    def test_changing_trip_emails_the_new_ticket(self):
        from datetime import timedelta

        from django.utils import timezone

        leaves = timezone.localtime() + timedelta(hours=3)  # inside the last 5 hours: change with fee
        soon = self.Schedule.objects.create(route=self.route, bus=self.bus, fare="6000.00",
                                            departure_date=leaves.date(),
                                            departure_time=leaves.time().replace(second=0, microsecond=0))
        booking = self.booking(schedule=soon)
        self.client.force_login(self.ada)
        self.client.post(reverse("bookings:change-trip", args=[booking.booking_ref]),
                         {"schedule": self.trip.pk, "seat": ["4A", "4B"]})
        booking.refresh_from_db()
        self.assertEqual(booking.schedule, self.trip)
        self.assertEqual(self.recipients(), ["ada-mail@example.com", "tunde-mail@example.com"])
        for message in mail.outbox:
            self.assertWellFormed(message)
            self.assertIn("4A", message.body)

    # --- admin changes to a trip or bus ----------------------------------------
    def test_cancel_button_emails_everyone(self):
        booking = self.booking()
        self.client.force_login(self.admin)
        self.client.post(reverse("transport:schedule_cancel", args=[self.trip.pk]))
        self.assertEqual(self.recipients(), ["ada-mail@example.com", "tunde-mail@example.com"])
        for message in mail.outbox:
            self.assertWellFormed(message)
            self.assertTrue(message.subject.startswith("Trip cancelled"))
            self.assertIn(booking.booking_ref, message.subject)

    def test_setting_a_trip_to_cancelled_emails_everyone(self):
        self.booking()
        self.admin_edit_trip(status="CANCELLED")
        self.assertEqual(self.recipients(), ["ada-mail@example.com", "tunde-mail@example.com"])
        self.assertTrue(all(m.subject.startswith("Trip cancelled") for m in mail.outbox))

    def test_new_time_emails_everyone(self):
        self.booking()
        self.admin_edit_trip(departure_time="09:30")
        self.assertEqual(self.recipients(), ["ada-mail@example.com", "tunde-mail@example.com"])
        for message in mail.outbox:
            self.assertWellFormed(message)
            self.assertTrue(message.subject.startswith("New time for your trip"))
            self.assertIn("9:30 AM", message.body)

    def test_bus_to_maintenance_cancelling_its_trips_emails_everyone(self):
        self.booking()
        self.admin_edit_bus(status=self.Bus.Status.MAINTENANCE, plan="cancel")
        self.assertEqual(self.recipients(), ["ada-mail@example.com", "tunde-mail@example.com"])
        self.assertTrue(all(m.subject.startswith("Trip cancelled") for m in mail.outbox))

    def test_bus_deactivated_moving_its_trips_emails_the_new_bus(self):
        spare = self.Bus.objects.create(name_or_plate="MAIL-002", bus_type=self.Bus.BusType.STANDARD,
                                        total_seats=20)
        self.booking()
        self.admin_edit_bus(is_active=None, plan="move", new_bus=spare.pk)
        self.trip.refresh_from_db()
        self.assertEqual(self.trip.bus, spare)
        self.assertEqual(self.recipients(), ["ada-mail@example.com", "tunde-mail@example.com"])
        for message in mail.outbox:
            self.assertWellFormed(message)
            self.assertTrue(message.subject.startswith("New bus for your trip"))
            self.assertIn("MAIL-002", message.body)
            self.assertIn("MAIL-001", message.body)

    def test_bus_deleted_moving_or_cancelling_its_trips_emails_everyone(self):
        spare = self.Bus.objects.create(name_or_plate="MAIL-002", bus_type=self.Bus.BusType.STANDARD,
                                        total_seats=20)
        self.booking()
        self.client.force_login(self.admin)
        self.client.post(reverse("transport:bus_delete", args=[self.bus.pk]), {"plan": "move", "new_bus": spare.pk})
        self.assertEqual(len(mail.outbox), 2)
        self.assertTrue(all(m.subject.startswith("New bus for your trip") for m in mail.outbox))
        mail.outbox.clear()
        self.bus = spare
        self.client.post(reverse("transport:bus_delete", args=[spare.pk]), {"plan": "cancel"})
        self.assertEqual(self.recipients(), ["ada-mail@example.com", "tunde-mail@example.com"])
        self.assertTrue(all(m.subject.startswith("Trip cancelled") for m in mail.outbox))

    def test_same_address_on_booker_and_traveller_gets_one_email(self):
        self.booking(traveller_email="ADA-mail@example.com")
        self.client.force_login(self.admin)
        self.client.post(reverse("transport:schedule_cancel", args=[self.trip.pk]))
        self.assertEqual(self.recipients(), ["ada-mail@example.com"])

    # --- a mail server that is down never breaks a page --------------------------
    def test_a_broken_mail_server_does_not_break_anything(self):
        from django.test import override_settings

        # the failures are logged (no addresses or passwords), not shown as an error page
        with override_settings(EMAIL_BACKEND="config.tests.BrokenMailBackend"), self.assertLogs(level="ERROR") as logs:
            response = self.client.post(reverse("accounts:register"), {
                "full_name": "New Rider", "email": "down-mail@example.com", "phone": "",
                "password1": PASSWORD, "password2": PASSWORD})
            self.assertEqual(response.status_code, 302)
            self.assertTrue(User.objects.filter(email="down-mail@example.com").exists())

            self.client.force_login(self.ada)
            response = self.client.post(reverse("bookings:booking-create"), {
                "schedule_id": self.trip.pk,
                "passengers": [{"full_name": "Ada Okafor", "phone": "+2348031110001", "seat": "2A"}]},
                content_type="application/json")
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.json()["emailed_to"], [])

            self.client.force_login(self.admin)
            response = self.client.post(reverse("transport:schedule_cancel", args=[self.trip.pk]), follow=True)
            self.assertContains(response, "could not be sent")
            self.trip.refresh_from_db()
            self.assertEqual(self.trip.status, "CANCELLED")
        self.assertEqual(len(logs.records), 3)
        self.assertFalse(any("@" in r.getMessage() for r in logs.records))


class HostingSettingsTests(TestCase):
    """Settings for hosts like PythonAnywhere (docs/DEPLOY_PYTHONANYWHERE.md)."""

    def arrived_trip(self, origin):
        from datetime import timedelta

        from django.utils import timezone

        from transport.models import Bus, Route, Schedule

        route = Route.objects.create(origin=origin, destination="Ibadan", distance_km=130,
                                     duration_estimate=timedelta(hours=2))
        bus = Bus.objects.create(name_or_plate=f"AUTO-{origin[:3].upper()}", bus_type="STANDARD", total_seats=10)
        leaves = timezone.localtime() - timedelta(hours=3)
        return Schedule.objects.create(route=route, bus=bus, fare="6000.00", repeats=False,
                                       departure_date=leaves.date(),
                                       departure_time=leaves.time().replace(second=0, microsecond=0))

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_trips_are_not_completed_by_page_visits_unless_switched_on(self):
        trip = self.arrived_trip("Lagos")
        self.client.get(reverse("home"))
        trip.refresh_from_db()
        self.assertEqual(trip.status, "SCHEDULED")

    def test_page_visits_complete_arrived_trips_once_per_period(self):
        from django.test import override_settings

        first = self.arrived_trip("Lagos")
        with override_settings(AUTO_COMPLETE_TRIPS_MINUTES=10):
            self.client.get(reverse("home"))
            first.refresh_from_db()
            self.assertEqual(first.status, "COMPLETED")
            second = self.arrived_trip("Abeokuta")
            self.client.get(reverse("home"))  # same 10 minutes: not run again
            second.refresh_from_db()
            self.assertEqual(second.status, "SCHEDULED")

    def test_a_failing_run_does_not_break_the_page(self):
        from unittest import mock

        from django.test import override_settings

        with override_settings(AUTO_COMPLETE_TRIPS_MINUTES=10), \
                mock.patch("config.middleware.call_command", side_effect=RuntimeError("boom")), \
                self.assertLogs("config.middleware", level="ERROR"):
            self.assertEqual(self.client.get(reverse("home")).status_code, 200)

    def test_https_proxy_header_is_only_trusted_when_switched_on(self):
        self.assertIsNone(getattr(settings, "SECURE_PROXY_SSL_HEADER", None))


class BrevoEmailBackendTests(TestCase):
    """config/email_backends.py: email over Brevo's web API (Render blocks SMTP).
    Brevo itself is replaced by a fake here: nothing is really sent."""

    def send(self, **settings_overrides):
        from unittest import mock

        from django.core.mail import EmailMultiAlternatives, get_connection
        from django.test import override_settings

        class FakeResponse:
            status = 201

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        options = {"EMAIL_BACKEND": "config.email_backends.BrevoEmailBackend",
                   "BREVO_API_KEY": "test-key-not-real", "DEFAULT_FROM_EMAIL": "HIGH 5 <tickets@example.com>",
                   **settings_overrides}
        with override_settings(**options), \
                mock.patch("config.email_backends.urllib.request.urlopen", return_value=FakeResponse()) as urlopen:
            message = EmailMultiAlternatives("Your code", "Code: 123456", None, ["Ada <ada@example.com>"],
                                             connection=get_connection())
            message.attach_alternative("<p>Code: <b>123456</b></p>", "text/html")
            sent = message.send()
        return sent, urlopen

    def test_email_is_posted_to_brevo_with_text_and_html(self):
        import json

        sent, urlopen = self.send()
        self.assertEqual(sent, 1)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.brevo.com/v3/smtp/email")
        self.assertEqual(request.get_header("Api-key"), "test-key-not-real")
        body = json.loads(request.data)
        self.assertEqual(body["sender"], {"email": "tickets@example.com", "name": "HIGH 5"})
        self.assertEqual(body["to"], [{"email": "ada@example.com", "name": "Ada"}])
        self.assertEqual(body["subject"], "Your code")
        self.assertEqual(body["textContent"], "Code: 123456")
        self.assertEqual(body["htmlContent"], "<p>Code: <b>123456</b></p>")

    def test_a_refusal_raises_so_the_page_can_say_it_was_not_sent(self):
        import io
        import urllib.error
        from unittest import mock

        refused = urllib.error.HTTPError("https://api.brevo.com/v3/smtp/email", 401, "Unauthorized", {},
                                         io.BytesIO(b'{"message":"Key not found"}'))
        with mock.patch("config.email_backends.urllib.request.urlopen", side_effect=refused):
            with self.assertRaisesMessage(OSError, "Brevo refused the email (401)"):
                self.send_without_patch()

    def send_without_patch(self):
        from django.core.mail import EmailMessage, get_connection
        from django.test import override_settings

        with override_settings(EMAIL_BACKEND="config.email_backends.BrevoEmailBackend", BREVO_API_KEY="k"):
            EmailMessage("s", "b", "x@example.com", ["y@example.com"], connection=get_connection()).send()

    def test_missing_key_is_reported(self):
        from django.core.exceptions import ImproperlyConfigured

        with self.assertRaises(ImproperlyConfigured):
            self.send(BREVO_API_KEY="")

    def test_sign_up_code_goes_through_brevo_and_a_failure_does_not_break_sign_up(self):
        from unittest import mock

        from django.test import override_settings

        with override_settings(EMAIL_BACKEND="config.email_backends.BrevoEmailBackend", BREVO_API_KEY="k"), \
                mock.patch("config.email_backends.urllib.request.urlopen", side_effect=OSError("offline")), \
                self.assertLogs(level="ERROR"):
            response = self.client.post(reverse("accounts:register"), {
                "full_name": "Brevo Rider", "email": "brevo-rider@example.com", "phone": "",
                "password1": PASSWORD, "password2": PASSWORD})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(get_user_model().objects.filter(email="brevo-rider@example.com").exists())
