from django import forms
from django.contrib import admin
from django.contrib.admin.models import LogEntry
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import UserChangeForm
from django.forms.fields import EmailField

from authentication.models import Cdata, Facilitator, GovernmentWorker, Pdata, User


class UserWithEmptyPasswordCreationForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("email",)
        field_classes = {"email": EmailField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self._meta.model.EMAIL_FIELD in self.fields:
            self.fields[self._meta.model.EMAIL_FIELD].widget.attrs["autofocus"] = True
        self.fields["first_name"].required = True
        self.fields["last_name"].required = True


class CustomUserChangeForm(UserChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["first_name"].required = True
        self.fields["last_name"].required = True


class UserAdmin(BaseUserAdmin):
    form = CustomUserChangeForm
    add_form = UserWithEmptyPasswordCreationForm
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "first_name", "last_name", "photo", 'grm_owner'),
            },
        ),
    )
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "username",
                    "password",
                    "first_name",
                    "last_name",
                    "photo",
                    "email",
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "grm_manager",
                    "grm_supervisor",
                    "groups",
                    "user_permissions",
                )
            },
        ),
    )
    list_display = ("id", "email", "username", "first_name", "last_name", "is_staff")


class GovernmentWorkerAdmin(admin.ModelAdmin):
    fields = (
        "user",
        "department",
        "administrative_region",
    )
    raw_id_fields = (
        "user",
        "department",
        "administrative_region",
    )
    list_display = (
        "id",
        "user",
        "department",
        "administrative_region",
    )
    search_fields = (
        "id",
        "user__email",
        "department__name",
        "administrative_region__name",
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user", "department", "administrative_region")


class FacilitatorAdmin(admin.ModelAdmin):
    fields = (
        "user",
        "role",
        "administrative_region",
        "villages",
    )
    raw_id_fields = (
        "user",
        "administrative_region",
        "villages",
    )
    list_display = (
        "id",
        "user",
        "role",
        "administrative_region",
    )
    list_filter = ("role",)
    search_fields = (
        "id",
        "user__email",
        "administrative_region__name",
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("user", "administrative_region")


class LogEntryAdmin(admin.ModelAdmin):
    list_filter = ["content_type", "action_flag"]

    search_fields = ["user__username", "object_repr", "change_message"]

    list_display = [
        "action_time",
        "user",
        "content_type",
        "action_flag",
        "change_message",
    ]

    def queryset(self, request):
        return super().queryset(request).prefetch_related("content_type")


admin.site.register(User, UserAdmin)
admin.site.register(GovernmentWorker, GovernmentWorkerAdmin)
admin.site.register(Facilitator, FacilitatorAdmin)
admin.site.register(Pdata)
admin.site.register(Cdata)
admin.site.register(LogEntry, LogEntryAdmin)
