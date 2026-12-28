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


# Android API level → Android version shown (newer levels: "API n")
ANDROID_VERSIONS = {
    21: "5.0", 22: "5.1", 23: "6", 24: "7.0", 25: "7.1", 26: "8.0", 27: "8.1", 28: "9", 29: "10",
    30: "11", 31: "12", 32: "12L", 33: "13", 34: "14", 35: "15", 36: "16", 37: "17",
}


def os_label(header_value):
    """``Device-Os`` header of the app ("android 36") → "Android 16 (API 36)"; "" when absent or unknown."""
    parts = (header_value or "").strip().split()
    if len(parts) != 2 or parts[0].lower() != "android" or not parts[1].isdigit():
        return ""
    level = int(parts[1])
    version = ANDROID_VERSIONS.get(level)
    return f"Android {version} (API {level})" if version else f"Android (API {level})"


def device_label(header_value):
    """``Device-Model`` header ("samsung SM-A055F"): kept as given, printable characters only, 64 at most."""
    value = "".join(c for c in (header_value or "") if c.isprintable()).strip()
    return value[:64]


def record_app_version(user, header_value, now=None, os_header="", device_header=""):
    """Store the app version of ``user`` and its phone (Android version, model); written only when one of
    them changed or every ``SEEN_AT_REFRESH``."""
    now = now or timezone.now()
    name = version_name(header_value)
    if not name:
        return False
    os_version = os_label(os_header) or user.mobile_os_version
    device = device_label(device_header) or user.mobile_device
    seen_recently = user.mobile_app_seen_at and now - user.mobile_app_seen_at < SEEN_AT_REFRESH
    unchanged = (user.mobile_app_version, user.mobile_os_version, user.mobile_device) == (name, os_version, device)
    if unchanged and seen_recently:
        return False
    user.mobile_app_version = name
    user.mobile_app_seen_at = now
    user.mobile_os_version = os_version
    user.mobile_device = device
    user.save(update_fields=["mobile_app_version", "mobile_app_seen_at", "mobile_os_version", "mobile_device"])
    return True


def obsolete_message(minimum, download_url):
    return _(
        "This version of eMGP is no longer accepted. Uninstall it, then install version %(version)s or newer: "
        "%(url)s"
    ) % {"version": minimum, "url": download_url}
