from django.http import Http404, HttpResponseRedirect
from django.views.decorators.cache import never_cache
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from releases.models import MobileRelease


class LatestMobileReleaseAPIView(APIView):
    """
    Latest version of the eMGP Android app, checked by the app at startup and every few hours.

    Public (the app checks it before login too). Fields:

    - ``version_code`` / ``version_name``: latest release; the app updates when its own versionCode
      is lower.
    - ``min_version_code``: older versions **must** update (most recent mandatory release).
    - ``url``: APK download link (served by nginx, supports resuming), ``size`` in bytes, ``sha256``.

    204 when no release has been published yet.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        release = MobileRelease.latest()
        if release is None:
            return Response(status=204)
        return Response(
            {
                "version_code": release.version_code,
                "version_name": release.version_name,
                "min_version_code": MobileRelease.min_version_code(),
                "notes": release.notes,
                "url": request.build_absolute_uri(release.apk.url),
                "size": release.size,
                "sha256": release.sha256,
                "published_on": release.created_date,
            }
        )


@never_cache
def latest_apk_download(request):
    """Fixed link to the latest APK (``/app/emgp.apk``), for the user guide: redirects to the file."""
    release = MobileRelease.latest()
    if release is None:
        raise Http404
    return HttpResponseRedirect(release.apk.url)
