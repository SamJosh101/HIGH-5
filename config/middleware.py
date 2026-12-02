"""Running `complete_bookings` while the site is in use.

On a host without an hourly job (PythonAnywhere's free plan allows one task a
day), finished trips would otherwise stay "Scheduled" and their return trips
would never be added. With AUTO_COMPLETE_TRIPS_MINUTES set (for example 10),
the first request after that many minutes runs the command once. It is quick
(a few queries) and safe to repeat. A failure is logged and never breaks the
page. Off (0) by default: locally, run the command or the Windows scheduled
task from the README instead.
"""

import logging
from io import StringIO

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command

logger = logging.getLogger(__name__)
CACHE_KEY = "h5-auto-complete-trips"


class AutoCompleteTripsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        minutes = getattr(settings, "AUTO_COMPLETE_TRIPS_MINUTES", 0)
        # cache.add only succeeds for the first request in each period
        if minutes > 0 and cache.add(CACHE_KEY, True, minutes * 60):
            try:
                call_command("complete_bookings", stdout=StringIO())
            except Exception:  # never break the page for this
                logger.exception("Automatic trip completion failed")
        return self.get_response(request)
