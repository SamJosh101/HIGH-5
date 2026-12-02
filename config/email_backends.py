"""Sending email through Brevo's web API instead of SMTP.

Render's free plan blocks the SMTP ports (25, 465, 587), so Gmail SMTP can't be
used there. Brevo (free: 300 emails a day) accepts the same emails over normal
HTTPS. Switch it on with:

    EMAIL_BACKEND=config.email_backends.BrevoEmailBackend
    BREVO_API_KEY=<key from Brevo: SMTP & API -> API keys>
    DEFAULT_FROM_EMAIL=HIGH 5 <an address verified as a sender in Brevo>

Every email the app already sends (sign-up code, password reset, tickets,
trip notices) goes through this without any other change. Like Django's SMTP
backend it raises on failure, and the callers already log that and tell the
user the email could not be sent. Uses only the standard library.
"""

import json
import urllib.error
import urllib.request
from email.utils import parseaddr

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail.backends.base import BaseEmailBackend

BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def _contact(address):
    name, email = parseaddr(address)
    return {"email": email, **({"name": name} if name else {})}


class BrevoEmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        api_key = getattr(settings, "BREVO_API_KEY", "")
        if not api_key:
            if self.fail_silently:
                return 0
            raise ImproperlyConfigured("BREVO_API_KEY is not set.")
        sent = 0
        for message in email_messages:
            try:
                self._send(message, api_key)
                sent += 1
            except Exception:
                if not self.fail_silently:
                    raise
        return sent

    def _send(self, message, api_key):
        recipients = message.recipients()
        if not recipients:
            return
        html = next((body for body, kind in getattr(message, "alternatives", []) if kind == "text/html"), None)
        payload = {
            "sender": _contact(message.from_email or settings.DEFAULT_FROM_EMAIL),
            "to": [_contact(a) for a in message.to] or [_contact(a) for a in recipients],
            "subject": message.subject,
            "textContent": message.body,
        }
        if message.cc:
            payload["cc"] = [_contact(a) for a in message.cc]
        if message.bcc:
            payload["bcc"] = [_contact(a) for a in message.bcc]
        if html:
            payload["htmlContent"] = html
        if message.reply_to:
            payload["replyTo"] = _contact(message.reply_to[0])
        request = urllib.request.Request(
            BREVO_URL, data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"api-key": api_key, "Content-Type": "application/json", "Accept": "application/json"},
        )
        timeout = getattr(settings, "EMAIL_TIMEOUT", None) or 10
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                if response.status >= 300:
                    raise OSError(f"Brevo answered {response.status}")
        except urllib.error.HTTPError as error:
            # Brevo explains the problem in the body (bad key, unverified sender...).
            # It never contains the key itself.
            detail = error.read().decode("utf-8", "replace")[:300]
            raise OSError(f"Brevo refused the email ({error.code}): {detail}") from None
