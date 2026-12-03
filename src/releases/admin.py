from django.contrib import admin

from releases.models import MobileRelease


@admin.register(MobileRelease)
class MobileReleaseAdmin(admin.ModelAdmin):
    """Published with ``manage.py publish_apk``; the admin lists them and can toggle ``mandatory``."""

    list_display = ("version_name", "version_code", "mandatory", "size", "created_date")
    readonly_fields = ("version_code", "version_name", "apk", "size", "sha256", "created_date")
    fields = ("version_code", "version_name", "apk", "size", "sha256", "notes", "mandatory", "created_date")

    def has_add_permission(self, request):
        return False
