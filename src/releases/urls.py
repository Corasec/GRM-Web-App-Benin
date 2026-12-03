from django.urls import path

from releases import views

app_name = "releases"

urlpatterns = [
    path("api/mobile/latest-version/", views.LatestMobileReleaseAPIView.as_view(), name="latest-version"),
    path("app/emgp.apk", views.latest_apk_download, name="latest-apk"),
]
