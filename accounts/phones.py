"""Nigerian mobile numbers: check them and store them one way, +234XXXXXXXXXX.

People type numbers in many ways; all of these become +2348031234567:
    0803 123 4567   08031234567   803-123-4567   +234 803 123 4567   2348031234567
A Nigerian mobile number has 10 digits after +234 and starts 70, 71, 80, 81, 90
or 91 (MTN, Airtel, Glo, 9mobile and the newer ranges).

Used by the sign-up and profile forms (accounts.forms) and the booking API
(bookings.serializers). The database field keeps its older, looser validator
(accounts.models.phone_validator) so existing rows stay valid and no migration
is needed; new and edited numbers go through normalize_phone().
"""
import re

from django.core.exceptions import ValidationError

COUNTRY_CODE = "+234"
PHONE_MESSAGE = "Enter a Nigerian mobile number: 10 digits starting with 7, 8 or 9 (e.g. 803 123 4567)."
_LOCAL = re.compile(r"^[789][01]\d{8}$")  # the 10 digits after +234


def normalize_phone(raw):
    """Return the number as +234XXXXXXXXXX, or raise ValidationError."""
    digits = re.sub(r"[\s\-().]", "", str(raw or ""))
    if digits.startswith("+"):
        digits = digits[1:]
        if not digits.startswith("234"):
            raise ValidationError("Only Nigerian numbers (+234) can be used.", code="phone_country")
    if digits.startswith("234"):
        digits = digits[3:]
    elif digits.startswith("0"):
        digits = digits[1:]
    if not (digits.isdigit() and _LOCAL.match(digits)):
        raise ValidationError(PHONE_MESSAGE, code="phone_invalid")
    return COUNTRY_CODE + digits


def phone_is_blank(raw):
    """True for an empty field, or one holding only the +234 we pre-fill."""
    return re.sub(r"[\s\-().+]", "", str(raw or "")) in ("", "234")


def local_display(value):
    """"+2348031234567" -> "803 123 4567", for the box after the fixed +234
    tag. Anything that isn't a valid number is shown as typed."""
    try:
        digits = normalize_phone(value)[len(COUNTRY_CODE):]
    except ValidationError:
        return value or ""
    return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
