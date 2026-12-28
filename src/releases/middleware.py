"""
Mobile app version check on every API call made with a token by a mobile account (committee or
facilitator). See ``releases.versioning``.

Refused calls (version older than the most recent mandatory release):

- ``/authentication/profile/`` answers **426** with ``{"error": <message>}``: the app shows that message
  on its profile error screen (2.0.0 included, after logging in again).
- every other call answers **401**: all versions since 2.0.0 then show their blocking "session refused"
  screen, which keeps the unsent data; 2.0.3+ recognise ``code`` and say that the app must be updated.

Never refused, so that an outdated phone can still update: login (no token), the latest-version check,
the APK download. Dashboard (session) users and other API users are not concerned.
"""

from django.http import JsonResponse
from django.urls import reverse
from rest_framework.authtoken.models import Token

from authentication.activity import mark_seen
from releases import versioning

EXEMPT_PREFIXES = (
    "/authentication/login/",
    "/api/mobile/latest-version/",
    "/app/",
    "/media/",
    "/static/",
)
PROFILE_PATH = "/authentication/profile/"


def _is_mobile_account(user):
    return hasattr(user, "governmentworker") or hasattr(user, "facilitator")


class MobileAppVersionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        refusal = self.check(request)
        return refusal or self.get_response(request)

    def check(self, request):
        authorization = request.META.get("HTTP_AUTHORIZATION", "")
        if not authorization.startswith("Token ") or request.path.startswith(EXEMPT_PREFIXES):
            return None
        token = (
            Token.objects.select_related("user", "user__governmentworker", "user__facilitator")
            .filter(key=authorization[len("Token "):].strip())
            .first()
        )
        if token is None or not token.user.is_active or not _is_mobile_account(token.user):
            return None  # DRF answers invalid tokens itself

        # Any call of the app (synchronisation, reading its issues) is a use of the app
        mark_seen(token.user)
        header = request.META.get("HTTP_APP_VERSION", "")
        versioning.record_app_version(
            token.user,
            header,
            os_header=request.META.get("HTTP_DEVICE_OS", ""),
            device_header=request.META.get("HTTP_DEVICE_MODEL", ""),
        )

        minimum = versioning.minimum_version_name()
        if not minimum or not versioning.is_outdated(header, minimum):
            return None

        message = versioning.obsolete_message(minimum, request.build_absolute_uri(reverse("releases:latest-apk")))
        body = {
            "error": message,
            "detail": message,
            "code": versioning.OBSOLETE_CODE,
            "min_version": minimum,
            "url": request.build_absolute_uri(reverse("releases:latest-apk")),
        }
        return JsonResponse(body, status=426 if request.path.startswith(PROFILE_PATH) else 401)
