from django.contrib import admin

from issues.models import (
    AdministrativeRegion,
    AdministrativeLevel,
    IssueAttachment,
    Issue,
    IssueCategory,
    IssueDepartment,
    IssueDepartmentAdministrativeLevel,
    CitizenGroup,
    DataExport,
    OutgoingMessage,
    SensitiveDataAccess,
)


class IssueDepartmentAdmin(admin.ModelAdmin):
    fields = (
        "name",
        "head",
        "created_date",
        "updated_date",
    )
    raw_id_fields = ("head",)
    list_display = (
        "id",
        "name",
        "head",
        "created_date",
        "updated_date",
    )
    search_fields = (
        "name",
        "head__email",
        "head__first_name",
        "head__last_name",
    )
    readonly_fields = ("created_date", "updated_date")
    ordering = ("name",)


class AdministrativeRegionAdmin(admin.ModelAdmin):
    fields = (
        "name",
        "administrative_level",
        "parent",
        "latitude",
        "longitude",
        "created_date",
        "updated_date",
    )
    raw_id_fields = ("parent",)
    list_display = (
        "id",
        "name",
        "administrative_level",
        "parent",
        "latitude",
        "longitude",
        "created_date",
        "updated_date",
    )
    list_filter = (
        "administrative_level",
    )
    search_fields = (
        "name",
        "administrative_level__name",
        "parent__name",
    )
    readonly_fields = ("created_date", "updated_date")
    ordering = ("name",)


class IssueCategoryAdmin(admin.ModelAdmin):
    fields = (
        "name",
        "abbreviation",
        "parent",
        "assigned_department",
        "assigned_appeal_department",
        "assigned_escalation_department",
        "confidentiality_level",
        "redirection_protocol",
        "created_date",
        "updated_date",
    )
    raw_id_fields = (
        "parent",
        "assigned_department",
        "assigned_appeal_department",
        "assigned_escalation_department",
    )
    list_display = (
        "id",
        "name",
        "abbreviation",
        "parent",
        "assigned_department",
        "confidentiality_level",
        "redirection_protocol",
        "created_date",
        "updated_date",
    )
    list_filter = (
        "confidentiality_level",
        "redirection_protocol",
        "parent",
        "created_date",
    )
    search_fields = (
        "name",
        "abbreviation",
        "parent__name",
        "assigned_department__department__name",
        "assigned_appeal_department__department__name",
        "assigned_escalation_department__department__name",
    )
    readonly_fields = ("created_date", "updated_date")
    ordering = ("name",)


class IssueDepartmentAdministrativeLevelAdmin(admin.ModelAdmin):
    fields = (
        "department",
        "administrative_level",
        "created_date",
        "updated_date",
    )
    raw_id_fields = (
        "department",
        "administrative_level",
    )
    list_display = (
        "id",
        "department",
        "administrative_level",
        "created_date",
        "updated_date",
    )
    list_filter = (
        "department",
        "administrative_level",
        "created_date",
    )
    search_fields = (
        "department__name",
        "administrative_level__name",
    )
    readonly_fields = ("created_date", "updated_date")
    ordering = ("department__name", "administrative_level__name")


admin.site.register(IssueDepartment, IssueDepartmentAdmin)
admin.site.register(AdministrativeRegion, AdministrativeRegionAdmin)
admin.site.register(IssueCategory, IssueCategoryAdmin)
admin.site.register(IssueDepartmentAdministrativeLevel, IssueDepartmentAdministrativeLevelAdmin)
admin.site.register(Issue)
admin.site.register(IssueAttachment)
admin.site.register(CitizenGroup)
admin.site.register(AdministrativeLevel)


@admin.register(SensitiveDataAccess)
class SensitiveDataAccessAdmin(admin.ModelAdmin):
    """Log of the reveals of protected issue data: read-only, administrators (superusers) only."""

    list_display = ("accessed_at", "user", "issue", "kind", "ip_address")
    list_filter = ("kind",)
    search_fields = ("user__email", "user__first_name", "user__last_name", "issue__internal_code", "issue__tracking_code")
    date_hierarchy = "accessed_at"
    list_select_related = ("user", "issue")
    readonly_fields = ("accessed_at", "user", "issue", "kind", "ip_address")

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DataExport)
class DataExportAdmin(SensitiveDataAccessAdmin):
    """Log of the Excel exports: read-only, administrators (superusers) only."""

    list_display = ("exported_at", "user", "kind", "rows", "with_summaries", "ip_address")
    list_filter = ("kind", "with_summaries")
    search_fields = ("user__email", "user__first_name", "user__last_name")
    date_hierarchy = "exported_at"
    list_select_related = ("user",)
    readonly_fields = ("exported_at", "user", "kind", "filters", "rows", "with_summaries", "ip_address")


@admin.register(OutgoingMessage)
class OutgoingMessageAdmin(SensitiveDataAccessAdmin):
    """SMS / e-mails sent or simulated: read-only, administrators (superusers) only."""

    list_display = ("created_at", "channel", "kind", "notification_type", "status", "recipient", "recipient_user",
                    "sent_by")
    list_filter = ("status", "channel", "kind")
    search_fields = ("recipient_user__first_name", "recipient_user__last_name", "issue__internal_code")
    date_hierarchy = "created_at"
    list_select_related = ("recipient_user", "sent_by", "issue")
    readonly_fields = ("created_at", "channel", "kind", "notification_type", "status", "recipient", "recipient_user",
                       "issue", "subject", "body", "error", "sent_by")

