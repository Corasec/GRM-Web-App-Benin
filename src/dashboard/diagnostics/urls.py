from django.urls import path

from dashboard.diagnostics import views

app_name = "diagnostics"
urlpatterns = [
    path("", views.HomeFormView.as_view(), name="home"),
    path("statistics/", views.HomeStatisticsView.as_view(), name="home_statistics"),
]
