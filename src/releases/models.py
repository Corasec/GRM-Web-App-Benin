"""
Versions of the eMGP Android app (APK) hosted by the server, so that the app can update itself.

An APK is published on the VM with ``manage.py publish_apk`` (see DEPLOY.md). It is stored in the
media volume (``media/apk/``) and downloaded through nginx, never baked into the Docker image.
"""

from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils.translation import gettext_lazy as _


class MobileRelease(models.Model):
    version_code = models.PositiveIntegerField(
        _("version code"), unique=True, help_text=_("Android versionCode, increased at every release.")
    )
    version_name = models.CharField(_("version name"), max_length=32, help_text=_("e.g. 2.0.1"))
    apk = models.FileField(_("APK file"), upload_to="apk/")
    size = models.PositiveBigIntegerField(_("size (bytes)"))
    sha256 = models.CharField(_("SHA-256"), max_length=64)
    notes = models.TextField(_("release notes"), blank=True)
    mandatory = models.BooleanField(
        _("mandatory"),
        default=False,
        help_text=_("Older versions cannot postpone this update and the server refuses their API calls."),
    )
    created_date = models.DateTimeField(_("published on"), auto_now_add=True)

    class Meta:
        ordering = ["-version_code"]
        verbose_name = _("mobile app release")
        verbose_name_plural = _("mobile app releases")

    def __str__(self):
        return f"eMGP {self.version_name} ({self.version_code})"

    @classmethod
    def latest(cls):
        return cls.objects.order_by("-version_code").first()

    @classmethod
    def min_version_code(cls):
        """Lowest versionCode still allowed: the most recent mandatory release (0 when none)."""
        mandatory = cls.objects.filter(mandatory=True).order_by("-version_code").first()
        return mandatory.version_code if mandatory else 0


@receiver(post_delete, sender=MobileRelease)
def delete_apk_file(sender, instance, **kwargs):
    """Deleting a release (admin) also removes its APK from the media volume."""
    if instance.apk:
        instance.apk.delete(save=False)
