"""Publication of an APK, shared by the dashboard page and the ``publish_apk`` command."""

import hashlib

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files import File
from django.db import transaction
from django.utils.translation import gettext as _

from releases.apk import ApkError, read_apk_info
from releases.models import MobileRelease


def _sha256(stream):
    digest = hashlib.sha256()
    stream.seek(0)
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    stream.seek(0)
    return digest.hexdigest()


def publish_release(stream, notes="", mandatory=False):
    """
    Publish the APK read from the binary file object ``stream``. Its package, versionCode and
    versionName are read from the APK itself. Raises ``ValidationError`` when the file is not an
    APK of the eMGP app or its versionCode is not higher than the last published one.
    """
    try:
        info = read_apk_info(stream)
    except ApkError:
        raise ValidationError(_("This file is not a valid APK."))
    stream.seek(0)

    expected_package = settings.MOBILE_APP_PACKAGE
    if info.package != expected_package:
        raise ValidationError(
            _("This APK is not the eMGP app (package %(package)s instead of %(expected)s).")
            % {"package": info.package, "expected": expected_package}
        )
    latest = MobileRelease.latest()
    if latest and info.version_code <= latest.version_code:
        raise ValidationError(
            _(
                "This APK is version %(name)s (versionCode %(code)s): it must be newer than the last "
                "published one, %(latest_name)s (versionCode %(latest_code)s)."
            )
            % {
                "name": info.version_name,
                "code": info.version_code,
                "latest_name": latest.version_name,
                "latest_code": latest.version_code,
            }
        )

    stream.seek(0, 2)
    size = stream.tell()
    release = MobileRelease(
        version_code=info.version_code,
        version_name=info.version_name or str(info.version_code),
        size=size,
        sha256=_sha256(stream),
        notes=notes,
        mandatory=mandatory,
    )
    with transaction.atomic():
        release.apk.save(f"eMGP-{release.version_name}.apk", File(stream), save=False)
        release.save()
    return release
