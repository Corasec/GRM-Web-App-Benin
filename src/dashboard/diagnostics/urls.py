from django.urls import path

from dashboard.diagnostics import views

app_name = "diagnostics"
urlpatterns = [
    path("", views.HomeFormView.as_view(), name="home"),
    path("export-statistics/", views.ExportStatisticsView.as_view(), name="export_statistics"),
    path("statistics/", views.HomeStatisticsView.as_view(), name="home_statistics"),
]
