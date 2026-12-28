import os

import shortuuid as uuid
from django.apps import apps
from django.contrib.auth.models import AbstractUser
from django.core.files.storage import default_storage
from django.db import models
from django.utils.translation import gettext_lazy as _

from grm.utils import clean_phone_number


def photo_path(instance, filename):
    filename, file_extension = os.path.splitext(filename)
    filename = f"{uuid.uuid()}{file_extension}"
    return f"photos/{filename}"


class User(AbstractUser):
    email = models.EmailField(unique=True, verbose_name=_("email address"))
    phone_number = models.CharField(max_length=45, verbose_name=_("phone number"))
    photo = models.ImageField(upload_to=photo_path, blank=True, null=True, verbose_name=_("photo"))
    external_id = models.CharField(max_length=255, verbose_name="couchDB document _id", default=None, null=True)
    grm_manager = models.BooleanField(default=False)
    grm_owner = models.BooleanField(default=False)
    # Supervision account (dashboard): reads every issue, the statistics and the inactive accounts,
    # sends reminders and exports reports; never changes an issue nor the GRM set-up.
    grm_supervisor = models.BooleanField(
        default=False,
        verbose_name=_("supervisor"),
        help_text=_("Read-only follow-up of the issues on the dashboard: statistics, reminders, exports."),
    )
    last_activity = models.DateTimeField(
        blank=True,
        null=True,
        verbose_name=_("last activity"),
        help_text=_("Last action on the issues (creation, change, comment, attachment, escalation, export...)"),
    )
    last_seen = models.DateTimeField(
        blank=True,
        null=True,
        db_index=True,
        verbose_name=_("last use"),
        help_text=_("Last use of the dashboard or of the mobile app (reading the issues included)"),
    )
    # eMGP app version last used by this account (``App-Version`` header of its API calls), to follow
    # up the phones that did not update (dashboard "Mobile app" page, Excel export).
    mobile_app_version = models.CharField(max_length=32, blank=True, default="", verbose_name=_("mobile app version"))
    mobile_app_seen_at = models.DateTimeField(
        blank=True, null=True, verbose_name=_("mobile app last seen"),
        help_text=_("Last API call from the eMGP app with this account"),
    )
    # Phone of the last use of the app (``Device-Os`` / ``Device-Model`` headers): to know the Android
    # versions and phones in use in the field (dashboard "Mobile app" page, Excel export).
    mobile_os_version = models.CharField(max_length=32, blank=True, default="", verbose_name=_("Android version"))
    mobile_device = models.CharField(max_length=64, blank=True, default="", verbose_name=_("phone"))
    # Mobile account of the training area (issues/training.py): left out of follow-up and statistics
    is_training_account = models.BooleanField(default=False, db_index=True, verbose_name=_("training account"))

    def __str__(self):
        return self.email

    def save(self, *args, **kwargs):
        if not self.username:
            self.username = str(uuid.uuid())
        # One number, national format (01 prefix of the 2024 numbering), whatever the entry point.
        self.phone_number = clean_phone_number(self.phone_number)

        if self.pk:
            try:
                old = self.__class__.objects.get(pk=self.pk)
            except self.__class__.DoesNotExist:
                old = None
        else:
            old = None

        super().save(*args, **kwargs)

        # If there was an old photo and it is different from the new one, delete it
        if old and old.photo and old.photo != self.photo:
            if os.path.isfile(old.photo.path):
                os.remove(old.photo.path)

    @property
    def name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def update_last_activity(self):
        """
        Record an action on the issues (last action and last use, see ``authentication.activity``):
        create/edit an issue, comment, attachment, accept/resolve/reject, escalate, reassign,
        reveal a sensitive issue, export, reminder.
        """
        from django.utils import timezone

        self.last_activity = self.last_seen = timezone.now()
        User.objects.filter(pk=self.pk).update(last_activity=self.last_activity, last_seen=self.last_seen)

    def delete(self, *args, **kwargs):
        """
        Delete the model instance and remove the underlying file using the storage API.
        This avoids accessing file.path which fails for storages that don't support absolute paths.
        """
        # Capture file name before deleting the model instance
        file_name = None
        try:
            if self.file:
                file_name = self.file.name
        except Exception:
            file_name = None

        # Delete the model instance first (so DB constraints are handled)
        super().delete(*args, **kwargs)

        # Then attempt to remove the file via storage API
        if not file_name:
            return

        storage = getattr(self.file, 'storage', default_storage)

        # Prefer storage.delete; guard against storages that raise NotImplementedError
        try:
            if storage.exists(file_name):
                storage.delete(file_name)
        except NotImplementedError:
            # Some test storages may not implement path-based operations; ignore deletion in that case
            pass
        except Exception:
            # Be conservative: don't let file deletion errors bubble up and break tests/views
            pass


class AbstractKeyData(models.Model):
    key = models.CharField(max_length=255, primary_key=True, unique=True)
    data = models.CharField(max_length=255, blank=True, null=True)

    class Meta:
        abstract = True


class Pdata(AbstractKeyData):
    """Used to anonymize citizen information"""

    class Meta:
        verbose_name_plural = "Pdata"

    def __str__(self):
        return f"{self.key}: {self.data}"


class Cdata(AbstractKeyData):
    """Used to anonymize contact information"""

    class Meta:
        verbose_name_plural = "Cdata"

    def __str__(self):
        return f"{self.key}: {self.data}"


class GovernmentWorker(models.Model):
    user = models.OneToOneField(User, models.PROTECT)
    department = models.ForeignKey("issues.IssueDepartment", on_delete=models.CASCADE, verbose_name=_("department"))
    administrative_region = models.ForeignKey(
        "issues.AdministrativeRegion",
        on_delete=models.CASCADE,
        verbose_name=_("administrative region"),
    )

    class Meta:
        verbose_name = _("Government Worker")
        verbose_name_plural = _("Government Workers")
        constraints = [
            # A committee (CCGP, CLGP, national) has exactly one account: its secretary's.
            models.UniqueConstraint(
                fields=["department", "administrative_region"],
                name="unique_committee_account_per_department_and_region",
                violation_error_message=_("A committee account already exists for this department in this region."),
            )
        ]

    @property
    def name(self):
        return self.user.name

    def has_read_permission_for_issue(self, issue):
        try:
            administrative_region = issue.administrative_region
            if (
                administrative_region != self.administrative_region
                and issue.category.assigned_department != self.department
            ):
                return False
            belongs = administrative_region.belongs_to_region(self.administrative_region)
            return belongs
        except Exception:
            return False

    @classmethod
    def get_choices(cls, empty_choice=True):
        query = cls.objects.select_related("user")
        choices = [(i.user.id, f"{i.user.first_name} {i.user.last_name}") for i in query]
        if empty_choice:
            choices = [("", "")] + choices
        return choices


class Facilitator(models.Model):
    user = models.OneToOneField(User, models.PROTECT)
    administrative_region = models.ForeignKey(
        "issues.AdministrativeRegion", on_delete=models.CASCADE, related_name='facilitators'
    )
    # Villages covered by the facilitator (usually within one arrondissement, sometimes
    # across several). They are the locations the facilitator can pick on the mobile app.
    villages = models.ManyToManyField(
        "issues.AdministrativeRegion",
        blank=True,
        related_name="covering_facilitators",
        verbose_name=_("Covered villages"),
    )
    # Field staff role: community facilitator (villages) or communal supervisor (arrondissements)
    ROLE_COMMUNITY_FACILITATOR = "FC"
    ROLE_COMMUNAL_SUPERVISOR = "SC"
    ROLE_CHOICES = [
        (ROLE_COMMUNITY_FACILITATOR, _("Community facilitator (FC)")),
        (ROLE_COMMUNAL_SUPERVISOR, _("Communal supervisor (SC)")),
    ]
    role = models.CharField(max_length=2, choices=ROLE_CHOICES, blank=True, default="", verbose_name=_("Role"))
    unique_region = models.BooleanField(null=True)
    # Legacy flag: village secretaries are now committee accounts (GovernmentWorker).
    # No longer used for routing; kept for backward compatibility with old app versions.
    village_secretary = models.BooleanField(null=True)
    created_date = models.DateTimeField(auto_now_add=True, verbose_name=_('Created at'))
    updated_date = models.DateTimeField(auto_now=True, verbose_name=_('Updated at'))

    class Meta:
        verbose_name = _("Facilitator")
        verbose_name_plural = _("Facilitators")

    @property
    def name(self):
        return self.user.name


class Citizen(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, unique=True)
    citizen = models.OneToOneField("issues.Citizen", on_delete=models.CASCADE, related_name="user_citizen", unique=True)
    created_date = models.DateTimeField(auto_now_add=True, verbose_name=_('Created at'))
    updated_date = models.DateTimeField(auto_now=True, verbose_name=_('Updated at'))

    class Meta:
        verbose_name = _("Citizen")
        verbose_name_plural = _("Citizens")

    @property
    def name(self):
        return self.user.name

    def save(self, *args, **kwargs):
        if self.citizen_id is None:
            IssuesCitizen = apps.get_model('issues', 'Citizen')
            self.citizen = IssuesCitizen.objects.create(name=self.user.name)

        super().save(*args, **kwargs)


class MobileReminder(models.Model):
    """
    Reminder sent from "Committee follow-up" to a mobile account (committee or facilitator).
    The app gets it at its next synchronisation and shows a phone notification without the text of
    the reminder (it can contain details of a complaint); the text is shown in the app.
    """

    recipient = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name="mobile_reminders", verbose_name=_("recipient")
    )
    sent_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("sent by")
    )
    message = models.CharField(max_length=500, verbose_name=_("message"))
    created_at = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name=_("sent at"))
    read_at = models.DateTimeField(null=True, blank=True, verbose_name=_("read at"))

    class Meta:
        verbose_name = _("mobile reminder")
        verbose_name_plural = _("mobile reminders")
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["recipient", "read_at"])]

    def __str__(self):
        return f"{self.recipient} — {self.created_at:%d/%m/%Y %H:%M}"
