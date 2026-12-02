from django import forms
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordChangeForm,
    PasswordResetForm,
    SetPasswordForm,
    UserCreationForm,
)
from django.core.exceptions import ValidationError

from .email_verification import CODE_LENGTH
from .models import User
from django.utils.html import format_html

from .phones import local_display, normalize_phone, phone_is_blank


class NigerianPhoneInput(forms.TextInput):
    """Phone box with a fixed "+234" tag in front: people type only the 10
    digits after it (design: docs/design/phone-prefix-concept.png). high5.js
    keeps it to digits, spaces them and checks them; the server checks again."""

    input_type = "tel"

    def format_value(self, value):
        return local_display(value) or None

    def render(self, name, value, attrs=None, renderer=None):
        box = super().render(name, value, attrs, renderer)
        return format_html(
            '<div class="h5-phone"><span class="h5-phone-pre" aria-hidden="true">'
            '<span class="h5-flag"><i></i><i></i><i></i></span>+234</span>{}</div>', box)


class NigerianPhoneMixin:
    """The account phone: optional, typed after a fixed +234, stored as +234XXXXXXXXXX."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["phone"]
        # Spaces are allowed while typing ("803 123 4567", or a pasted
        # "+234 803 123 4567"); clean_phone() turns it into what is saved.
        field.max_length = None
        field.validators = []
        attrs = {k: v for k, v in field.widget.attrs.items() if k != "maxlength"}
        attrs.update({"inputmode": "numeric", "autocomplete": "tel-national",
                      "placeholder": "803 123 4567", "data-phone": ""})
        field.widget = NigerianPhoneInput(attrs=attrs)
        field.label = "Phone number"
        field.help_text = "Nigerian mobile number – type the 10 digits after +234."

    def clean_phone(self):
        raw = self.cleaned_data.get("phone", "")
        return "" if phone_is_blank(raw) else normalize_phone(raw)


class BootstrapFormMixin:
    """Adds Bootstrap 5 CSS classes to every widget, so templates can render
    any form with templates/partials/form_fields.html. Teammates: use this
    on your forms too:  class RouteForm(BootstrapFormMixin, forms.ModelForm)"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, (forms.CheckboxInput, forms.RadioSelect, forms.CheckboxSelectMultiple)):
                css = "form-check-input"
            elif isinstance(widget, (forms.Select, forms.SelectMultiple)):
                css = "form-select"
            else:
                css = "form-control"
            widget.attrs["class"] = f"{widget.attrs.get('class', '')} {css}".strip()
        # Keep pages short: replace Django's long password rules list with one line.
        # The validators still run and explain any problem after submitting.
        for name, field in self.fields.items():
            if name in ("password1", "new_password1"):
                field.help_text = "At least 8 characters."
            elif "password" in name:
                field.help_text = ""
            if name in ("password2", "new_password2"):
                field.label = "Confirm password"
            if name == "email":
                field.label = "Email"

    def full_clean(self):
        super().full_clean()
        # Highlight invalid fields in red (Bootstrap's .is-invalid).
        for name in self.errors:
            if name in self.fields:
                widget = self.fields[name].widget
                widget.attrs["class"] = f"{widget.attrs.get('class', '')} is-invalid".strip()


class PassengerRegistrationForm(NigerianPhoneMixin, BootstrapFormMixin, UserCreationForm):
    """Public sign-up form. It can ONLY create PASSENGER accounts: the role
    field is not exposed, so nobody can register themselves as ADMIN."""

    class Meta:
        model = User
        fields = ("full_name", "email", "phone")

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.role = User.Role.PASSENGER
        user.is_staff = False
        user.is_superuser = False
        user.email_verified = False  # becomes True when the emailed code is entered
        if commit:
            user.save()
        return user


class EmailAuthenticationForm(BootstrapFormMixin, AuthenticationForm):
    # Django's login form calls this field "username"; for us it holds the email.
    username = forms.EmailField(label="Email", widget=forms.EmailInput(attrs={"autofocus": True}))

    def confirm_login_allowed(self, user):
        """Runs after the password is checked: inactive and unverified accounts may not log in."""
        super().confirm_login_allowed(user)
        if not user.email_verified:
            raise ValidationError(
                "Verify your email address before signing in: "
                "enter the 6-digit code we emailed you, or request a new code.",
                code="email_not_verified",
            )


class VerifyEmailCodeForm(BootstrapFormMixin, forms.Form):
    """Only the 6-digit code. The email address comes from the session
    (set at sign-up, or at log in with the right password), never from the user."""

    code = forms.CharField(
        label="Verification code", max_length=CODE_LENGTH,
        widget=forms.TextInput(attrs={
            "inputmode": "numeric", "autocomplete": "one-time-code", "placeholder": "000000",
            "maxlength": CODE_LENGTH, "pattern": f"[0-9]{{{CODE_LENGTH}}}", "autofocus": True,
            "class": "h5-code-input",
        }),
        error_messages={"max_length": f"The code has exactly {CODE_LENGTH} digits."},
    )

    def clean_code(self):
        code = self.cleaned_data["code"].strip()
        if not (code.isdigit() and len(code) == CODE_LENGTH):
            raise ValidationError(f"Enter the {CODE_LENGTH} digits from the email.")
        return code


class ProfileForm(NigerianPhoneMixin, BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ("full_name", "phone")


# Django's password forms with the same styling, used by the password views.
class StyledPasswordResetForm(BootstrapFormMixin, PasswordResetForm):
    pass


class StyledSetPasswordForm(BootstrapFormMixin, SetPasswordForm):
    pass


class StyledPasswordChangeForm(BootstrapFormMixin, PasswordChangeForm):
    pass
