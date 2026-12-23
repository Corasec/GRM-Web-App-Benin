from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, JsonResponse
from django.utils.translation import gettext_lazy as _
from django.views import generic

from dashboard.diagnostics.overview import home_overview
from dashboard.exports import XLSX_CONTENT_TYPE, can_export, export_statistics, filename
from dashboard.grm.forms import IssueListFilterForm
from dashboard.mixins import LoginRequiredAndAJAXRequestMixin, PageMixin


class HomeFormView(PageMixin, LoginRequiredMixin, generic.FormView):
    """
    Home page of the dashboard: key figures, trend, breakdowns and overdue issues of the issues
    the account may see, with the filters of the issue list (each figure links to that list).
    """

    form_class = IssueListFilterForm
    template_name = "diagnostics/home.html"
    title = _("Home")
    active_level1 = "diagnostics"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["can_export"] = can_export(self.request.user)
        return context


class HomeStatisticsView(LoginRequiredAndAJAXRequestMixin, generic.View):
    def get(self, request, *args, **kwargs):
        return JsonResponse(home_overview(request.user, request.GET))


class ExportStatisticsView(LoginRequiredMixin, generic.View):
    """Excel export of the home figures (aggregated only)."""

    def get(self, request, *args, **kwargs):
        if not can_export(request.user):
            raise PermissionDenied
        response = HttpResponse(export_statistics(request, request.GET), content_type=XLSX_CONTENT_TYPE)
        response["Content-Disposition"] = f'attachment; filename="{filename("statistiques-mgp")}"'
        return response

