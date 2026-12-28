"""
"Mobile app" page (GRM owner and superusers): publish a new APK of the eMGP app. Phones check the
latest version at startup and every 6 hours and offer the update (releases app). The latest APK is
also available without login at /app/emgp.apk (link of the user guide).
"""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views import generic

from dashboard.grm_configuration.views import GrmOwnerPermissionMixin
from dashboard.mixins import PageMixin
from dashboard.mobile_app.forms import ApkUploadForm
from releases import reporting
from releases.models import MobileRelease
from releases.services import publish_release

HOME_URL = reverse_lazy("dashboard:mobile_app:home")


class MobileAppHomeView(PageMixin, GrmOwnerPermissionMixin, generic.FormView):
    template_name = "mobile_app/home.html"
    form_class = ApkUploadForm
    title = _("Mobile app")
    active_level1 = "mobile_app"
    breadcrumb = [{"url": "", "title": title}]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["releases"] = MobileRelease.objects.all()
        context["latest"] = MobileRelease.latest()
        context["download_url"] = self.request.build_absolute_uri(reverse("releases:latest-apk"))
        # Version installed on each mobile account, to follow up the phones that did not update
        accounts = reporting.account_versions()
        versions, departments = reporting.version_summary(accounts)
        context["installed_versions"] = versions
        context["departments"] = departments
        context["android_versions"], context["devices"] = reporting.phone_summary(accounts)
        context["accounts_count"] = len(accounts)
        context["follow_up_count"] = sum(1 for a in accounts if a.needs_follow_up)
        return context


class MobileAppUploadView(MobileAppHomeView):
    """Upload of the APK (own URL: nginx allows large bodies on it only)."""

    http_method_names = ["post"]

    def form_valid(self, form):
        try:
            release = publish_release(
                form.cleaned_data["apk"], notes=form.cleaned_data["notes"], mandatory=form.cleaned_data["mandatory"]
            )
        except ValidationError as error:
            form.add_error("apk", error)
            return self.form_invalid(form)
        messages.success(
            self.request,
            _("Version %(version)s published: phones will offer the update within 6 hours.")
            % {"version": release.version_name},
            extra_tags="success",
        )
        return HttpResponseRedirect(HOME_URL)


class MobileReleaseActionView(GrmOwnerPermissionMixin, generic.View):
    http_method_names = ["post"]

    def post(self, request, pk, action):
        release = get_object_or_404(MobileRelease, pk=pk)
        if action == "mandatory":
            release.mandatory = not release.mandatory
            release.save(update_fields=["mandatory"])
            messages.success(request, _("Saved."), extra_tags="success")
        elif action == "delete":
            release.delete()
            messages.success(request, _("Version %(version)s deleted.") % {"version": release.version_name}, extra_tags="success")
        return HttpResponseRedirect(HOME_URL)


class MobileAppVersionsExportView(GrmOwnerPermissionMixin, generic.View):
    """Excel file of the accounts without the latest app version, one sheet per department (follow-up calls)."""

    def get(self, request):
        response = HttpResponse(
            reporting.build_follow_up_workbook(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        filename = f"emgp-versions-{timezone.localdate():%Y-%m-%d}.xlsx"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
