"""grm URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/3.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.conf.urls import include
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import path
from drf_yasg import openapi
from drf_yasg.views import get_schema_view
from rest_framework import permissions

from grm.cron_views import cron_check_issues
from issues.attachment_access import AttachmentFileView

handler400 = "dashboard.authentication.views.handler400"
handler403 = "dashboard.authentication.views.handler403"
handler404 = "dashboard.authentication.views.handler404"
handler500 = "dashboard.authentication.views.handler500"

urlpatterns = [
    path("_cron/check-issues", cron_check_issues, name="cron_check_issues"),
    path("admin/", admin.site.urls),
    path("attachments/<str:token>/<str:filename>", AttachmentFileView.as_view(), name="attachment_file"),
    path("authentication/", include("authentication.urls")),
    path("issues/", include("issues.urls")),
    path("i18n/", include("django.conf.urls.i18n")),
    # Mobile app self-update: latest APK version (API) and fixed download link for the guide
    path("", include("releases.urls")),
    path("", include("dashboard.urls")),
    path("wizard/", include("wizard.urls")),
]

schema_view = get_schema_view(
    openapi.Info(
        title="GRM API Documentation",
        default_version="v1",
        description="Test Documentation",
    ),
    public=True,
    permission_classes=(permissions.AllowAny,),
)

urlpatterns += staticfiles_urlpatterns()

if settings.DEBUG:

    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += [
        path(
            "swagger/",
            schema_view.with_ui("swagger", cache_timeout=0),
            name="schema-swagger-ui",
        ),
    ]
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    # Only include debug_toolbar when it is enabled (dev dependency, see local_settings.py)
    if "debug_toolbar" in settings.INSTALLED_APPS:
        urlpatterns += [path("__debug__/", include("debug_toolbar.urls"))]
