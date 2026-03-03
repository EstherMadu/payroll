from django import forms
from django.contrib.auth import get_user_model

from accounts.models import EmployeeRole
from config.form_mixins import BootstrapFormMixin
from reports.models import PayrollDeduction

User = get_user_model()


class EmployeeCsvImportForm(BootstrapFormMixin, forms.Form):
    csv_file = forms.FileField(help_text="Upload a UTF-8 CSV file.")
    default_password = forms.CharField(
        required=False,
        initial="Welcome123!",
        help_text="Default password for newly created accounts.",
    )
    update_existing = forms.BooleanField(
        required=False,
        initial=False,
        help_text="Update existing users matched by staff ID.",
    )
    dry_run = forms.BooleanField(
        required=False,
        initial=True,
        help_text="Validate and preview changes without saving.",
    )

    def clean_csv_file(self):
        uploaded = self.cleaned_data["csv_file"]
        if not uploaded.name.lower().endswith(".csv"):
            raise forms.ValidationError("Please upload a .csv file.")
        return uploaded


class PayrollDeductionForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = PayrollDeduction
        fields = ("employee", "year", "month", "title", "amount", "notes")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = (
            User.objects.filter(profile__role=EmployeeRole.EMPLOYEE, is_active=True)
            .select_related("profile")
            .order_by("first_name", "last_name", "username")
        )
        self.fields["year"].widget.attrs.update({"min": 2000, "max": 2100})
        self.fields["month"].widget.attrs.update({"min": 1, "max": 12})
