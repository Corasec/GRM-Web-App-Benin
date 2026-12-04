"""
Version of the eMGP app used by each mobile account, and refusal of outdated versions.

Every API call of the app carries an ``App-Version`` header (``"v2.0.3 - 4"``: version name, then the
local database schema version), sent by all versions since August 2025, 2.0.0 included.

- The version is recorded on the account (``User.mobile_app_version`` / ``mobile_app_seen_at``) so the
  dashboard can list the phones that did not update.
- Once a release is marked *mandatory*, calls from older versions are refused (see
  ``releases.middleware``): the most recent mandatory release is the minimum version.
"""

import re
from datetime import timedelta

from django.utils import timezone
from django.utils.translation import gettext as _

from releases.models import MobileRelease

VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")

# The account is written at most this often (version unchanged), not at every API call
SEEN_AT_REFRESH = timedelta(minutes=10)

OBSOLETE_CODE = "app_version_obsolete"


def parse_version(text):
    """``"v2.0.3 - 4"`` or ``"2.0.3"`` → ``(2, 0, 3)``; ``None`` when there is no version."""
    match = VERSION_RE.search(text or "")
    return tuple(int(part) for part in match.groups()) if match else None


def version_name(text):
    """Normalised version name (``"2.0.3"``) or ``""``."""
    version = parse_version(text)
    return ".".join(str(part) for part in version) if version else ""


def minimum_version_name():
    """Version name of the most recent mandatory release, ``None`` when no release is mandatory."""
    release = MobileRelease.objects.filter(mandatory=True).order_by("-version_code").only("version_name").first()
    return release.version_name if release else None


def latest_version_name():
    release = MobileRelease.latest()
    return release.version_name if release else None


def is_outdated(version, reference):
    """Whether ``version`` is older than ``reference`` (names). Unknown version → outdated."""
    reference_tuple = parse_version(reference)
    if reference_tuple is None:
        return False
    version_tuple = parse_version(version)
    return version_tuple is None or version_tuple < reference_tuple


def record_app_version(user, header_value, now=None):
    """Store the app version of ``user``; written only when it changed or every ``SEEN_AT_REFRESH``."""
    now = now or timezone.now()
    name = version_name(header_value)
    if not name:
        return False
    seen_recently = user.mobile_app_seen_at and now - user.mobile_app_seen_at < SEEN_AT_REFRESH
    if user.mobile_app_version == name and seen_recently:
        return False
    user.mobile_app_version = name
    user.mobile_app_seen_at = now
    user.save(update_fields=["mobile_app_version", "mobile_app_seen_at"])
    return True


def obsolete_message(minimum, download_url):
    return _(
        "This version of eMGP is no longer accepted. Uninstall it, then install version %(version)s or newer: "
        "%(url)s"
    ) % {"version": minimum, "url": download_url}
