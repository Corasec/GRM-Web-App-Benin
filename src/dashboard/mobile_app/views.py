"""
"Mobile app" page (GRM owner and superusers): publish a new APK of the eMGP app. Phones check the
latest version at startup and every 6 hours and offer the update (releases app). The latest APK is
also available without login at /app/emgp.apk (link of the user guide).
"""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views import generic

from dashboard.grm_configuration.views import GrmOwnerPermissionMixin
from dashboard.mixins import PageMixin
from dashboard.mobile_app.forms import ApkUploadForm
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
