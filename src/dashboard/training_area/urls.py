from django.urls import path

from dashboard.training_area import views

app_name = "training_area"
urlpatterns = [
    path("", views.TrainingAreaHomeView.as_view(), name="home"),
    path("setup/", views.TrainingAreaSetupView.as_view(), name="setup"),
    path("common-password/", views.TrainingCommonPasswordView.as_view(), name="common-password"),
    path("account/<int:pk>/<str:action>/", views.TrainingAccountActionView.as_view(), name="account"),
    path("issue/<int:pk>/delete/", views.TrainingIssueDeleteView.as_view(), name="issue-delete"),
    path("attachment/<int:pk>/delete/", views.TrainingAttachmentDeleteView.as_view(), name="attachment-delete"),
    path("purge/", views.TrainingPurgeView.as_view(), name="purge"),
]
