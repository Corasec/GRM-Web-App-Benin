from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import JsonResponse
from django.utils.translation import gettext_lazy as _
from django.views import generic

from dashboard.diagnostics.overview import home_overview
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


class HomeStatisticsView(LoginRequiredAndAJAXRequestMixin, generic.View):
    def get(self, request, *args, **kwargs):
        return JsonResponse(home_overview(request.user, request.GET))
