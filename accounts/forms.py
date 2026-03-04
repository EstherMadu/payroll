from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.core.exceptions import ValidationError
from django.db.utils import OperationalError, ProgrammingError

from accounts.models import Department, EmployeeDocument, EmployeeRole, Site, SiteStatus
from config.form_mixins import BootstrapFormMixin

User = get_user_model()


def _site_choice_list(required=True):
    try:
        site_rows = list(Site.objects.filter(is_active=True).values_list("name", "display_name").order_by("name"))
    except (OperationalError, ProgrammingError):
        site_rows = []
    placeholder = [("", "Select site")]
    if required:
        return placeholder + site_rows
    return placeholder + site_rows


def _department_choice_list(required=True):
    try:
        department_rows = list(Department.objects.filter(is_active=True).values_list("name", "name").order_by("name"))
    except (OperationalError, ProgrammingError):
        department_rows = []
    placeholder = [("", "Select department")]
    if required:
        return placeholder + department_rows
    return placeholder + department_rows


def _manager_queryset():
    return (
        User.objects.filter(
            profile__role=EmployeeRole.MANAGER,
            is_active=True,
        )
        .select_related("profile")
        .order_by("first_name", "last_name", "username")
    )


class ManagerChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        full_name = obj.get_full_name().strip() or obj.username
        department = getattr(getattr(obj, "profile", None), "department", "")
        staff_id = getattr(getattr(obj, "profile", None), "staff_id_number", "") or getattr(getattr(obj, "profile", None), "id_card_number", "")
        details = []
        if staff_id:
            details.append(staff_id)
        if department:
            details.append(department)
        if details:
            return f"{full_name} ({' | '.join(details)})"
        return full_name


class RoleAwareAuthenticationForm(BootstrapFormMixin, AuthenticationForm):
    role = forms.ChoiceField(choices=EmployeeRole.choices)

    def clean(self):
        cleaned_data = super().clean()
        user = self.get_user()
        selected_role = cleaned_data.get("role")
        if not user:
            return cleaned_data
        profile = getattr(user, "profile", None)
        if not profile:
            raise ValidationError("Your account profile is missing. Contact admin.")
        if profile.role != selected_role:
            raise ValidationError("Selected role does not match this account.")
        return cleaned_data


class BaseSignUpForm(BootstrapFormMixin, UserCreationForm):
    first_name = forms.CharField(max_length=150, required=True)
    last_name = forms.CharField(max_length=150, required=True)
    email = forms.EmailField(required=True)
    staff_id_number = forms.CharField(max_length=50, required=True, help_text="Unique staff ID number used across payroll and onboarding.")
    department = forms.ChoiceField(choices=(), required=True, help_text="Select the employee's department.")
    job_title = forms.CharField(max_length=120, required=False)
    phone_number = forms.CharField(max_length=30, required=False)
    date_joined_company = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    current_site = forms.ChoiceField(choices=(), required=True, help_text="Current project site or office location.")
    site_status = forms.ChoiceField(choices=SiteStatus.choices, initial=SiteStatus.ASSIGNED)
    site_transfer_notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))
    residential_address = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))
    next_of_kin_name = forms.CharField(max_length=150, required=False)
    next_of_kin_phone = forms.CharField(max_length=30, required=False)
    onboarding_document_title = forms.CharField(max_length=150, required=False, help_text="Optional document title.")
    onboarding_document_type = forms.ChoiceField(
        choices=[("", "Select document type")] + list(EmployeeDocument.DocumentType.choices),
        required=False,
        help_text="Optional onboarding document type.",
    )
    onboarding_document = forms.FileField(required=False, help_text="Optional onboarding document upload.")

    class Meta:
        model = User
        fields = ("username", "first_name", "last_name", "email", "password1", "password2")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["current_site"].choices = _site_choice_list(required=True)
        self.fields["department"].choices = _department_choice_list(required=True)

    def clean_staff_id_number(self):
        staff_id = self.cleaned_data["staff_id_number"].strip()
        if not staff_id:
            raise ValidationError("Staff ID number is required.")
        if User.objects.filter(profile__staff_id_number__iexact=staff_id).exists() or User.objects.filter(profile__id_card_number__iexact=staff_id).exists():
            raise ValidationError("This staff ID number already exists.")
        return staff_id

    def clean(self):
        cleaned_data = super().clean()
        site_status = cleaned_data.get("site_status")
        transfer_notes = (cleaned_data.get("site_transfer_notes") or "").strip()
        document = cleaned_data.get("onboarding_document")
        document_title = (cleaned_data.get("onboarding_document_title") or "").strip()
        document_type = cleaned_data.get("onboarding_document_type")

        if site_status == SiteStatus.TRANSFERRED and not transfer_notes:
            self.add_error("site_transfer_notes", "Transfer notes are required when site status is transferred.")
        if document and not document_title:
            self.add_error("onboarding_document_title", "Document title is required when uploading a document.")
        if document_title and not document:
            self.add_error("onboarding_document", "Please choose a file for the onboarding document.")
        if document and not document_type:
            self.add_error("onboarding_document_type", "Select the onboarding document type.")
        return cleaned_data


class EmployeeSignUpForm(BaseSignUpForm):
    manager = ManagerChoiceField(queryset=User.objects.none(), required=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        manager_qs = _manager_queryset()
        self.fields["manager"].queryset = manager_qs
        self.fields["manager"].empty_label = "Select your manager"
        self.fields["manager"].help_text = "Search by manager name, then choose from the dropdown."
        self.managers_available = manager_qs.exists()
        if not self.managers_available:
            self.fields["manager"].disabled = True
            self.fields["manager"].help_text = "No manager accounts are available yet. Contact admin/HR first."

    def clean_manager(self):
        if not self.managers_available:
            raise ValidationError("No managers are available yet. Please contact admin/HR.")
        manager = self.cleaned_data["manager"]
        if not hasattr(manager, "profile") or manager.profile.role != EmployeeRole.MANAGER:
            raise ValidationError("Selected manager is invalid.")
        return manager


class ManagerSignUpForm(BaseSignUpForm):
    pass


class HRSignUpForm(BaseSignUpForm):
    manager = ManagerChoiceField(queryset=User.objects.none(), required=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        manager_qs = _manager_queryset()
        self.fields["manager"].queryset = manager_qs
        self.fields["manager"].empty_label = "Select your manager"
        self.fields["manager"].help_text = "Search by manager name, then choose from the dropdown."
        self.managers_available = manager_qs.exists()
        if not self.managers_available:
            self.fields["manager"].disabled = True
            self.fields["manager"].help_text = "No manager accounts are available yet. Contact superuser first."

    def clean_manager(self):
        if not self.managers_available:
            raise ValidationError("No managers are available yet. Please contact superuser.")
        manager = self.cleaned_data["manager"]
        if not hasattr(manager, "profile") or manager.profile.role != EmployeeRole.MANAGER:
            raise ValidationError("Selected manager is invalid.")
        return manager


class SuperuserRoleCreateForm(BootstrapFormMixin, forms.Form):
    username = forms.CharField(max_length=150, required=False, help_text="Optional. Auto-generated from staff ID if empty.")
    first_name = forms.CharField(max_length=150, required=True)
    last_name = forms.CharField(max_length=150, required=True)
    email = forms.EmailField(required=True)
    staff_id_number = forms.CharField(max_length=50, required=True)
    department = forms.ChoiceField(choices=(), required=True)
    job_title = forms.CharField(max_length=120, required=False)
    phone_number = forms.CharField(max_length=30, required=False)
    date_joined_company = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    is_active_employee = forms.BooleanField(required=False, initial=True)
    current_site = forms.ChoiceField(choices=(), required=False)
    site_status = forms.ChoiceField(choices=SiteStatus.choices, initial=SiteStatus.UNASSIGNED)
    site_transfer_notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))
    update_existing = forms.BooleanField(
        required=False,
        initial=False,
        help_text="If checked, update an existing account with the same staff ID instead of skipping.",
    )

    def clean_staff_id_number(self):
        staff_id = self.cleaned_data["staff_id_number"].strip()
        if not staff_id:
            raise ValidationError("Staff ID number is required.")
        return staff_id

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("site_status") == SiteStatus.TRANSFERRED and not (cleaned_data.get("site_transfer_notes") or "").strip():
            self.add_error("site_transfer_notes", "Transfer notes are required when site status is transferred.")
        return cleaned_data

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["current_site"].choices = _site_choice_list(required=False)
        self.fields["department"].choices = _department_choice_list(required=True)


class SuperuserRoleCsvImportForm(BootstrapFormMixin, forms.Form):
    csv_file = forms.FileField(help_text="Upload CSV file (UTF-8).")
    update_existing = forms.BooleanField(required=False, initial=False, help_text="Update existing records matched by staff ID.")
    dry_run = forms.BooleanField(required=False, initial=True, help_text="Validate and preview results without saving anything.")
    send_invites = forms.BooleanField(
        required=False,
        initial=False,
        help_text="Send password setup emails after import. Leave off for faster bulk imports.",
    )


class SuperuserHrCreateForm(SuperuserRoleCreateForm):
    manager = ManagerChoiceField(queryset=User.objects.none(), required=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        manager_qs = _manager_queryset()
        self.fields["manager"].queryset = manager_qs
        self.fields["manager"].empty_label = "Select HR manager"
        self.fields["manager"].help_text = "Search by manager name, then choose from the dropdown."

    def clean_manager(self):
        manager = self.cleaned_data["manager"]
        if not hasattr(manager, "profile") or manager.profile.role != EmployeeRole.MANAGER:
            raise ValidationError("Selected manager is invalid.")
        return manager


class SuperuserManagerCreateForm(SuperuserRoleCreateForm):
    pass


class SuperuserHrCsvImportForm(SuperuserRoleCsvImportForm):
    csv_file = forms.FileField(help_text="Upload HR CSV file (UTF-8).")


class SuperuserManagerCsvImportForm(SuperuserRoleCsvImportForm):
    csv_file = forms.FileField(help_text="Upload manager CSV file (UTF-8).")


class EmployeeProfileUpdateForm(BootstrapFormMixin, forms.Form):
    manager = ManagerChoiceField(queryset=User.objects.none(), required=False)
    department = forms.ChoiceField(choices=(), required=True)
    phone_number = forms.CharField(max_length=30, required=False)
    current_site = forms.ChoiceField(choices=(), required=False)
    site_status = forms.ChoiceField(choices=SiteStatus.choices, required=True)
    site_transfer_notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))
    residential_address = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))
    next_of_kin_name = forms.CharField(max_length=150, required=False)
    next_of_kin_phone = forms.CharField(max_length=30, required=False)

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("site_status") == SiteStatus.TRANSFERRED and not (cleaned_data.get("site_transfer_notes") or "").strip():
            self.add_error("site_transfer_notes", "Transfer notes are required when marked as transferred.")
        return cleaned_data

    def __init__(self, *args, profile=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].choices = _department_choice_list(required=True)
        self.fields["current_site"].choices = _site_choice_list(required=False)
        manager_qs = _manager_queryset()
        self.fields["manager"].queryset = manager_qs
        self.fields["manager"].empty_label = "Select your manager"
        self.fields["manager"].help_text = "Search by manager name, then choose from the dropdown."
        if profile and profile.role not in {EmployeeRole.EMPLOYEE, EmployeeRole.HR}:
            self.fields.pop("manager")
        elif not manager_qs.exists():
            self.fields["manager"].disabled = True
            self.fields["manager"].help_text = "No manager accounts are available yet."

    def clean_manager(self):
        manager = self.cleaned_data.get("manager")
        if not manager:
            return manager
        if not hasattr(manager, "profile") or manager.profile.role != EmployeeRole.MANAGER:
            raise ValidationError("Selected manager is invalid.")
        return manager


class EmployeeDocumentUploadForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = EmployeeDocument
        fields = ("title", "document_type", "file")
