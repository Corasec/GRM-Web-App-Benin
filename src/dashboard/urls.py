from django.conf.urls import include
from django.urls import path
from django.views.generic import RedirectView

app_name = "dashboard"
urlpatterns = [
    path("", include("dashboard.authentication.urls")),
    path("diagnostics/", include("dashboard.diagnostics.urls")),
    path("grm/", include("dashboard.grm.urls")),
    # Former semantic search page: replaced by the text search of the issue list.
    path("search/", RedirectView.as_view(pattern_name="dashboard:grm:review_issues", permanent=False)),
    path("user-management/", include("dashboard.user_management.urls")),
    path("performance-diagnostics/", include("dashboard.performance_diagnostics.urls")),
    # path('subprojects/', include('dashboard.subprojects.urls')),
    # path("couchdb-proxy/", include("dashboard.couchdb_proxy.urls")),
    # Former "Settings" page: the statuses are now edited in the GRM configuration
    path(
        "settings/",
        RedirectView.as_view(pattern_name="dashboard:grm_configuration:home", permanent=False),
        name="settings_redirect",
    ),
    path("grm-configuration/", include("dashboard.grm_configuration.urls")),
    path("mobile-app/", include("dashboard.mobile_app.urls")),
]
