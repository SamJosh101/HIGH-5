from django import forms

from accounts.forms import BootstrapFormMixin
from .models import Bus, Route, Schedule


class RouteForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Route
        fields = ("origin", "destination", "distance_km", "duration_estimate", "description", "is_active")


class BusForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Bus
        fields = ("name_or_plate", "bus_type", "total_seats", "status", "is_active")


class ScheduleForm(BootstrapFormMixin, forms.ModelForm):
    departure_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    departure_time = forms.TimeField(widget=forms.TimeInput(attrs={"type": "time"}))

    class Meta:
        model = Schedule
        fields = ("route", "bus", "departure_date", "departure_time", "fare", "status", "repeats", "rest_days")
        widgets = {"rest_days": forms.NumberInput(attrs={"min": 0, "max": 7, "inputmode": "numeric"})}

    # The repeat settings get their own box on the page (templates/transport/schedule_form.html).
    REPEAT_FIELDS = ("repeats", "rest_days")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Left out (an older form or script): keep the trip's current rest days.
        self.fields["rest_days"].required = False

    def clean_rest_days(self):
        value = self.cleaned_data.get("rest_days")
        return self.instance.rest_days if value is None else value

    def main_fields(self):
        return [f for f in self.visible_fields() if f.name not in self.REPEAT_FIELDS]

    def route_facts(self):
        """Route id -> origin, destination and minutes, for the repeat timeline (JavaScript)."""
        return {str(r.pk): {"from": r.origin, "to": r.destination,
                            "minutes": int(r.duration_estimate.total_seconds() // 60)}
                for r in self.fields["route"].queryset}
