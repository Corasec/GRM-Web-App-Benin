from django.urls import path

from dashboard.mobile_app import views

app_name = "mobile_app"
urlpatterns = [
    path("", views.MobileAppHomeView.as_view(), name="home"),
    # nginx accepts large request bodies (APK) on this URL only: see docker/app/nginx/default.conf
    path("upload/", views.MobileAppUploadView.as_view(), name="upload"),
    path("<int:pk>/<str:action>/", views.MobileReleaseActionView.as_view(), name="action"),
]
