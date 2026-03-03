from django import forms

from claims.models import ExpenseClaim, PettyCashClaim
from config.form_mixins import BootstrapFormMixin


class ExpenseClaimForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = ExpenseClaim
        fields = ("date", "category", "amount", "description", "receipt", "project_site")
        widgets = {"date": forms.DateInput(attrs={"type": "date"})}


class PettyCashClaimForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = PettyCashClaim
        fields = ("request_date", "purpose", "amount", "description", "receipt")
        widgets = {"request_date": forms.DateInput(attrs={"type": "date"})}


class ClaimActionForm(BootstrapFormMixin, forms.Form):
    decision = forms.ChoiceField(
        choices=(("approve", "Approve"), ("reject", "Reject")),
        widget=forms.RadioSelect,
    )
    comment = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
