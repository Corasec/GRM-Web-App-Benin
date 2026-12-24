from django.urls import path

from authentication.views import (
    ChangePasswordAPIView,
    CitizenDetailAPIView,
    CitizenLoginAPIView,
    CitizenRegistrationCreateAPIView,
    CitizenUpdateAPIView,
    FacilitatorCredentialUpdateAPIView,
    FacilitatorProfileAPIView,
    LoginAPIView,
    MobileProfileAPIView,
    MobileRemindersAPIView,
    PasswordResetAPIView,
    PasswordResetConfirmView,
    PasswordResetView,
)

app_name = "authentication"

urlpatterns = [
    path('login/', LoginAPIView.as_view(), name='login'),
    path('citizen-login/', CitizenLoginAPIView.as_view(), name='citizen-login'),
    path('register/', CitizenRegistrationCreateAPIView.as_view(), name='citizen-register'),
    path("citizen-detail", CitizenDetailAPIView.as_view(), name="citizen-detail"),
    path("citizen-update/", CitizenUpdateAPIView.as_view(), name="citizen-update"),
    path('password-reset/', PasswordResetAPIView.as_view(), name='password-reset'),
    path('password-reset-form/', PasswordResetView.as_view(), name='password_reset'),
    path(
        "password-reset-confirm/<uidb64>/<token>/",
        PasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    path('profile/', MobileProfileAPIView.as_view(), name='mobile-profile'),
    path('reminders/', MobileRemindersAPIView.as_view(), name='mobile-reminders'),
    path('change-password/', ChangePasswordAPIView.as_view(), name='change-password'),
    path('facilitator-profile/', FacilitatorProfileAPIView.as_view(), name='facilitator-profile'),
    path('facilitator-credentials/update/', FacilitatorCredentialUpdateAPIView.as_view(), name='facilitator-login'),
]
