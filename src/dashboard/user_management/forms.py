from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from authentication.models import Facilitator, GovernmentWorker, User
from authentication.passwords import PASSWORD_RULE_MESSAGE, is_valid_password
from common.utils.forms import FileValidationMixin
from dashboard.user_management.constants import (
    ADMINISTRATIVE_REGION_REQUIRED_MESSAGE,
    COMMITTEE_ACCOUNT_EXISTS_MESSAGE,
    DEPARTMENT_ASSIGNMENT_ERROR_MESSAGE,
    DEPARTMENT_REQUIRED_MESSAGE,
    VILLAGES_ONLY_ERROR_MESSAGE,
)
from grm.constants import EMAIL_ERROR_MESSAGE, USERNAME_ERROR_MESSAGE
from issues.models import AdministrativeRegion, IssueDepartment


def villages_field():
    """Villages covered by a facilitator (searched with select2, leaf regions only)."""
    return forms.ModelMultipleChoiceField(
        queryset=AdministrativeRegion.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs={"class": "form-control villages"}),
        label=_("Covered villages"),
        help_text=_("Villages the facilitator works in. They are offered on the mobile app when reporting an issue."),
    )


def set_villages_queryset(field, data, initial_ids=()):
    """Limit the choices to the submitted and initial ids (the list itself is loaded through select2)."""
    ids = set(initial_ids)
    if data:
        ids.update(i for i in data.getlist("villages") if str(i).isdigit())
    field.queryset = AdministrativeRegion.objects.filter(id__in=ids)


TRAINING_AREA_ERROR_MESSAGE = _(
    "This region belongs to the training area: its accounts are managed on the Training area page."
)


def refuse_training_region(region):
    if region is not None and getattr(region, "is_training", False):
        raise ValidationError(TRAINING_AREA_ERROR_MESSAGE)
    return region


def validate_villages(villages):
    for village in villages:
        refuse_training_region(village)
    not_villages = [v for v in villages if v.children.exists()]
    if not_villages:
        raise ValidationError(VILLAGES_ONLY_ERROR_MESSAGE % {"regions": ", ".join(str(v) for v in not_villages)})
    return villages


def existing_committee_account_error(department, administrative_region, exclude_user=None):
    """
    Return an error message if another committee account already exists for this
    (department, region) pair, otherwise ``None``. One account per committee is allowed.
    """
    if not department or not administrative_region:
        return None
    existing = GovernmentWorker.objects.filter(
        department=department, administrative_region=administrative_region
    ).select_related("user")
    if exclude_user is not None:
        existing = existing.exclude(user=exclude_user)
    worker = existing.first()
    if worker is None:
        return None
    return COMMITTEE_ACCOUNT_EXISTS_MESSAGE % {
        "dept": department.name,
        "region": administrative_region.name,
        "name": worker.user.name,
    }


class PasswordConfirmForm(forms.Form):
    password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "placeholder": "Password",
                "autocomplete": "off",
            }
        ),
        required=True,
        label=_("Password"),
    )


class ResetUserPasswordForm(forms.Form):
    """New password typed by a GRM manager for an account (e.g. a committee that forgot it)."""

    new_password = forms.CharField(
        label=_("New password"),
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
    )
    confirm_password = forms.CharField(
        label=_("Confirm the new password"),
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
    )
    manager_password = forms.CharField(
        label=_("Your password"),
        help_text=_("To confirm that you are allowed to do this."),
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "current-password"}),
    )

    def clean(self):
        cleaned_data = super().clean()
        new_password = cleaned_data.get("new_password")
        if new_password and not is_valid_password(new_password):
            self.add_error("new_password", PASSWORD_RULE_MESSAGE)
        if new_password and new_password != cleaned_data.get("confirm_password"):
            self.add_error("confirm_password", _("Passwords do not match."))
        return cleaned_data


class UserProfileForm(FileValidationMixin, forms.ModelForm):
    file_field_name = "photo"

    class Meta:
        model = User
        fields = ["photo", "first_name", "last_name", "email", "phone_number"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["photo"].required = False
        self.fields["photo"].label = ""
        self.fields["photo"].widget.attrs["class"] = "hidden"

    def save(self, commit=True):
        user = super().save(commit=commit)

        if commit:
            if hasattr(user, "facilitator"):
                user.username = self.cleaned_data.get("email")
                user.save()

        return user


class BaseUserCreationForm(forms.Form):
    """Base form for user creation with common fields."""

    first_name = forms.CharField(
        max_length=150,
        required=True,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": _("First Name")}),
        label=_("First Name"),
    )
    last_name = forms.CharField(
        max_length=150,
        required=True,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": _("Last Name")}),
        label=_("Last Name"),
    )
    username = forms.CharField(
        max_length=150,
        required=True,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": _("Username")}),
        label=_("Username"),
    )
    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(attrs={"class": "form-control", "placeholder": _("Email")}),
        label=_("Email"),
    )
    phone_number = forms.CharField(
        max_length=45,
        required=True,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": _("Phone Number")}),
        label=_("Phone Number"),
    )
    password = forms.CharField(
        min_length=8,
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": _("Password")}),
        label=_("Password"),
    )
    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": _("Confirm Password")}),
        label=_("Confirm Password"),
    )

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("password")
        confirm_password = cleaned_data.get("confirm_password")

        if password and confirm_password and password != confirm_password:
            raise ValidationError({"confirm_password": _("Passwords do not match.")})

        # Validate password strength using Django's built-in validators
        try:
            validate_password(password)
        except ValidationError as e:
            raise ValidationError({'password': list(e.messages)})

        return cleaned_data

    def clean_username(self):
        """Validate username is unique."""
        username = self.cleaned_data.get("username")
        if User.objects.filter(username=username.lower()).exists():
            raise ValidationError(USERNAME_ERROR_MESSAGE)
        return username

    def clean_email(
        self,
    ):
        """Validate email is unique."""
        email = self.cleaned_data.get("email")
        if User.objects.filter(email=email.lower()).exists():
            raise ValidationError(EMAIL_ERROR_MESSAGE)
        return email


class GRMManagerCreationForm(BaseUserCreationForm):
    """Form for creating GRM Manager users."""

    def save(self):
        user = User.objects.create_user(
            username=self.cleaned_data["username"],
            email=self.cleaned_data["email"],
            password=self.cleaned_data["password"],
            first_name=self.cleaned_data["first_name"],
            last_name=self.cleaned_data["last_name"],
            phone_number=self.cleaned_data["phone_number"],
            grm_manager=True,
        )
        return user


class SupervisorCreationForm(BaseUserCreationForm):
    """Form for creating supervisor users (read-only follow-up, statistics, reminders, exports)."""

    def save(self):
        user = User.objects.create_user(
            username=self.cleaned_data["username"],
            email=self.cleaned_data["email"],
            password=self.cleaned_data["password"],
            first_name=self.cleaned_data["first_name"],
            last_name=self.cleaned_data["last_name"],
            phone_number=self.cleaned_data["phone_number"],
            grm_supervisor=True,
        )
        return user


class CaseManagerCreationForm(BaseUserCreationForm):
    """Form for creating Case Manager users."""

    department = forms.ModelChoiceField(
        queryset=IssueDepartment.objects.all(),
        required=True,
        widget=forms.Select(attrs={"class": "form-control"}),
        label=_("Department"),
        empty_label=_("Select a department"),
    )
    # Hidden: one head per committee type (all the CCGP...) is not used by the routing; the value is kept.
    is_department_head = forms.BooleanField(
        required=False,
        widget=forms.HiddenInput,
        label=_("Is Department Head"),
    )
    case_manager_administrative_region = forms.ModelChoiceField(
        queryset=AdministrativeRegion.objects.none(),
        widget=forms.Select(attrs={"class": "form-control region"}),
        label=_("Administrative Level"),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        data = getattr(self, "data", None)
        if data and data.get("case_manager_administrative_region"):
            region_id = data.get("case_manager_administrative_region")
            self.fields["case_manager_administrative_region"].queryset = AdministrativeRegion.objects.filter(
                id=region_id
            )

    def clean_case_manager_administrative_region(self):
        administrative_region = self.cleaned_data.get("case_manager_administrative_region")
        if not administrative_region:
            raise ValidationError(ADMINISTRATIVE_REGION_REQUIRED_MESSAGE)
        return refuse_training_region(administrative_region)

    def clean(self):
        cleaned_data = super().clean()
        department = cleaned_data.get("department")
        is_department_head = cleaned_data.get("is_department_head")

        if not department:
            raise ValidationError({"department": DEPARTMENT_REQUIRED_MESSAGE})

        duplicate_error = existing_committee_account_error(
            department, cleaned_data.get("case_manager_administrative_region")
        )
        if duplicate_error:
            raise ValidationError({"case_manager_administrative_region": duplicate_error})

        # Check if department already has a head when trying to assign one
        if is_department_head and department and department.head:
            raise ValidationError(
                {
                    "is_department_head": DEPARTMENT_ASSIGNMENT_ERROR_MESSAGE
                    % {"dept": department.name, "head": department.head.name}
                }
            )

        return cleaned_data

    def save(self):
        user = User.objects.create_user(
            username=self.cleaned_data["username"],
            email=self.cleaned_data["email"],
            password=self.cleaned_data["password"],
            first_name=self.cleaned_data["first_name"],
            last_name=self.cleaned_data["last_name"],
            phone_number=self.cleaned_data["phone_number"],
        )

        department = self.cleaned_data["department"]

        # Create GovernmentWorker
        GovernmentWorker.objects.create(
            user=user,
            department=department,
            administrative_region=self.cleaned_data["case_manager_administrative_region"],
        )

        # Assign as department head if checked
        if self.cleaned_data.get("is_department_head"):
            department.head = user
            department.save(update_fields=["head"])

        return user


class FacilitatorCreationForm(BaseUserCreationForm):
    """Form for creating Facilitator users."""

    administrative_region = forms.ModelChoiceField(
        queryset=AdministrativeRegion.objects.none(),
        widget=forms.Select(attrs={"class": "form-control region"}),
        label=_("Administrative Level"),
    )
    role = forms.ChoiceField(
        choices=Facilitator.ROLE_CHOICES,
        widget=forms.Select(attrs={"class": "form-control"}),
        label=_("Role"),
    )
    villages = villages_field()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Delete username field from form
        if "username" in self.fields:
            self.fields.pop("username")

        data = getattr(self, "data", None)
        if data and data.get("administrative_region"):
            region_id = data.get("administrative_region")
            self.fields["administrative_region"].queryset = AdministrativeRegion.objects.filter(id=region_id)
        set_villages_queryset(self.fields["villages"], data)

    def clean_villages(self):
        return validate_villages(self.cleaned_data.get("villages") or [])

    def clean_administrative_region(self):
        administrative_region = self.cleaned_data.get("administrative_region")
        if not administrative_region:
            raise ValidationError(ADMINISTRATIVE_REGION_REQUIRED_MESSAGE)
        return refuse_training_region(administrative_region)

    def save(self):
        email = self.cleaned_data["email"]
        user = User.objects.create_user(
            username=email,  # Specific case for facilitator (username=email)
            email=email,
            password=self.cleaned_data["password"],
            first_name=self.cleaned_data["first_name"],
            last_name=self.cleaned_data["last_name"],
            phone_number=self.cleaned_data["phone_number"],
        )

        facilitator = Facilitator.objects.create(
            user=user,
            administrative_region=self.cleaned_data["administrative_region"],
            role=self.cleaned_data["role"],
        )
        facilitator.villages.set(self.cleaned_data.get("villages") or [])

        return user


class UserUpdateForm(forms.ModelForm):
    """Form for updating existing users."""

    # Facilitator and Case Manager field
    administrative_region = forms.ModelChoiceField(
        queryset=AdministrativeRegion.objects.none(),
        required=False,
        widget=forms.Select(attrs={"class": "form-control"}),
        label=_("Administrative Level"),
    )

    # Case Manager fields
    department = forms.ModelChoiceField(
        queryset=IssueDepartment.objects.all(),
        required=False,
        widget=forms.Select(attrs={"class": "form-control"}),
        label=_("Department"),
    )
    # Hidden: one head per committee type (all the CCGP...) is not used by the routing; the value is kept.
    is_department_head = forms.BooleanField(
        required=False,
        widget=forms.HiddenInput,
        label=_("Is Department Head"),
    )

    # Facilitator fields
    role = forms.ChoiceField(
        choices=[("", "")] + Facilitator.ROLE_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": "form-control"}),
        label=_("Role"),
    )
    villages = villages_field()

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "phone_number"]
        widgets = {
            "first_name": forms.TextInput(attrs={"class": "form-control"}),
            "last_name": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "phone_number": forms.TextInput(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        user = kwargs.get("instance")

        if user:
            if hasattr(user, "governmentworker"):
                self.fields["administrative_region"].initial = user.governmentworker.administrative_region
                self.fields["department"].initial = user.governmentworker.department
                self.fields["is_department_head"].initial = (
                    user.governmentworker.department.head == user if user.governmentworker.department else False
                )
            elif hasattr(user, "facilitator"):
                self.fields["administrative_region"].initial = user.facilitator.administrative_region
                self.fields["role"].initial = user.facilitator.role
                initial_villages = list(user.facilitator.villages.values_list("id", flat=True))
                self.fields["villages"].initial = initial_villages
                set_villages_queryset(self.fields["villages"], getattr(self, "data", None), initial_villages)

            if hasattr(user, "governmentworker") or hasattr(user, "facilitator"):
                data = getattr(self, "data", None)
                if data and data.get("administrative_region"):
                    region_id = data.get("administrative_region")
                    self.fields["administrative_region"].queryset = AdministrativeRegion.objects.filter(id=region_id)

    def clean(self):
        cleaned_data = super().clean()
        user = self.instance
        region = cleaned_data.get("administrative_region")
        if region is not None and region.is_training:
            self.add_error("administrative_region", TRAINING_AREA_ERROR_MESSAGE)

        # Validate Case Manager
        if hasattr(user, "governmentworker"):
            administrative_region = cleaned_data.get("administrative_region")
            if not administrative_region:
                self.add_error("administrative_region", ADMINISTRATIVE_REGION_REQUIRED_MESSAGE)

            department = cleaned_data.get("department")
            if not department:
                self.add_error("department", DEPARTMENT_REQUIRED_MESSAGE)

            duplicate_error = existing_committee_account_error(department, administrative_region, exclude_user=user)
            if duplicate_error:
                self.add_error("administrative_region", duplicate_error)

            is_department_head = cleaned_data.get("is_department_head")
            if is_department_head and department and department.head and department.head != user:
                self.add_error(
                    "is_department_head",
                    DEPARTMENT_ASSIGNMENT_ERROR_MESSAGE % {"dept": department.name, "head": department.head.name},
                )

        # Validate Facilitator
        if hasattr(user, "facilitator"):
            administrative_region = cleaned_data.get("administrative_region")
            if not administrative_region:
                self.add_error("administrative_region", ADMINISTRATIVE_REGION_REQUIRED_MESSAGE)
            try:
                validate_villages(cleaned_data.get("villages") or [])
            except ValidationError as error:
                self.add_error("villages", error)

        return cleaned_data

    def save(self, commit=True):
        user = super().save(commit=commit)

        if commit:
            # Update Case Manager
            if hasattr(user, "governmentworker"):
                worker = user.governmentworker
                worker.administrative_region = self.cleaned_data.get("administrative_region")
                old_department = worker.department
                new_department = self.cleaned_data.get("department")

                worker.department = new_department
                worker.save()

                # Handle department head assignment
                is_department_head = self.cleaned_data.get("is_department_head")

                # Remove from old department if was head
                if old_department and old_department.head == user and old_department != new_department:
                    old_department.head = None
                    old_department.save(update_fields=["head"])

                # Assign/unassign as head of new department
                if new_department:
                    if is_department_head:
                        new_department.head = user
                        new_department.save(update_fields=["head"])
                    elif new_department.head == user:
                        # Was head but checkbox unchecked
                        new_department.head = None
                        new_department.save(update_fields=["head"])

            # Update Facilitator
            elif hasattr(user, "facilitator"):
                user.username = self.cleaned_data.get("email")
                user.save()

                facilitator = user.facilitator
                facilitator.administrative_region = self.cleaned_data.get("administrative_region")
                facilitator.role = self.cleaned_data.get("role") or ""
                facilitator.save()
                facilitator.villages.set(self.cleaned_data.get("villages") or [])

        return user


class AccountsImportForm(forms.Form):
    """Excel workbook of accounts + the initial password given to every created account."""

    accounts_file = forms.FileField(
        label=_("Accounts workbook (.xlsx)"),
        widget=forms.ClearableFileInput(attrs={"accept": ".xlsx", "class": "form-control-file"}),
    )
    password = forms.CharField(
        label=_("Initial password"),
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
        help_text=_("Same initial password for every created account: at least 8 characters with letters and digits."),
    )
    confirm_password = forms.CharField(
        label=_("Confirm the password"),
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}),
    )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("password") != cleaned_data.get("confirm_password"):
            self.add_error("confirm_password", _("The passwords do not match."))
        return cleaned_data
