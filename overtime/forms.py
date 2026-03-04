from django import forms

from overtime.models import OvertimeEntry, PublicHoliday
from config.form_mixins import BootstrapFormMixin


END_TIME_CHOICES = [("", "Select end time")] + [
    (f"{hour:02d}:00", f"{hour:02d}:00")
    for hour in range(17, 24)
]


class OvertimeEntryForm(BootstrapFormMixin, forms.ModelForm):
    end_time = forms.TimeField(
        required=False,
        input_formats=["%H:%M"],
        widget=forms.Select(choices=END_TIME_CHOICES),
    )

    class Meta:
        model = OvertimeEntry
        fields = ("work_date", "start_time", "end_time", "reason")
        widgets = {
            "work_date": forms.DateInput(attrs={"type": "date"}),
            "start_time": forms.TimeInput(attrs={"type": "time"}),
            "reason": forms.TextInput(attrs={"placeholder": "Reason for overtime"}),
        }


class ManagerHrActionForm(BootstrapFormMixin, forms.Form):
    decision = forms.ChoiceField(
        choices=(("approve", "Approve"), ("reject", "Reject")),
        widget=forms.RadioSelect,
    )
    comment = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))


class OptionalCommentForm(BootstrapFormMixin, forms.Form):
    comment = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Optional reason for rejection"}),
    )


class RequiredCommentForm(BootstrapFormMixin, forms.Form):
    comment = forms.CharField(
        required=True,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Reason is required"}),
    )


class AppealCommentForm(BootstrapFormMixin, forms.Form):
    comment = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Explain why this rejection should be reconsidered"}),
    )


class ManagerFinalizeForm(BootstrapFormMixin, forms.Form):
    approved_hours = forms.DecimalField(
        required=True,
        min_value=0,
        max_value=24,
        decimal_places=2,
        max_digits=6,
        help_text="Set the final approved overtime hours for this entry. Use 0.00 to deny the claim.",
    )
    comment = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "Optional explanation for any increase, reduction, or zeroed hours",
            }
        ),
    )

    def __init__(self, *args, entry=None, **kwargs):
        super().__init__(*args, **kwargs)
        if entry is not None:
            self.fields["approved_hours"].initial = entry.manager_final_hours if entry.manager_final_hours is not None else entry.calculated_hours
            self.fields["comment"].initial = entry.manager_adjustment_comment


class PublicHolidayForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = PublicHoliday
        fields = ("date", "name")
        widgets = {"date": forms.DateInput(attrs={"type": "date"})}
