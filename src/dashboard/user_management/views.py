from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.templatetags.static import static
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views import generic

from authentication.importer import AccountsImportError, import_accounts
from authentication.activity import ACTIVE_DAYS, INACTIVE_DAYS, days_since
from authentication.models import Facilitator, User
from authentication.utils import get_validation_code
from dashboard.constants import (
    COLOR_PRIMARY,
    COLOR_SECONDARY,
    COLOR_WARNING,
    ICON_ALERT,
    ICON_CHECK,
    LABEL_ACTIVE,
    LABEL_INACTIVE,
    LABEL_LOW_ACTIVITY,
)
from dashboard.mixins import (
    ModalFormMixin,
    PageMixin,
    UserManagementAndAJAXMixin,
    UserManagementPermissionMixin,
)
from dashboard.user_management.constants import (
    CASE_MANAGER_CHOICE,
    CASE_MANAGER_DISPLAY,
    FACILITATOR_CHOICE,
    FACILITATOR_DISPLAY,
    GRM_MANAGER_CHOICE,
    GRM_MANAGER_DISPLAY,
    MAP_USER_TYPE,
    SUPERVISOR_CHOICE,
    SUPERVISOR_DISPLAY,
    USER_CREATED_SUCCESS_MESSAGE,
    USER_UPDATED_SUCCESS_MESSAGE,
)
from dashboard.user_management import listing
from dashboard.user_management.forms import (
    AccountsImportForm,
    CaseManagerCreationForm,
    FacilitatorCreationForm,
    GRMManagerCreationForm,
    PasswordConfirmForm,
    ResetUserPasswordForm,
    SupervisorCreationForm,
    UserProfileForm,
    UserUpdateForm,
)
from issues.confidentiality import client_ip
from issues.models import DataExport, IssueDepartment


class UserManagementTemplateView(PageMixin, UserManagementPermissionMixin, generic.TemplateView):
    """Main user management view with tabs. Only accessible by GRM Managers."""

    template_name = "user_management/user_management.html"
    title = _("User Management")
    active_level1 = "user_management"
    breadcrumb = [
        {"url": "", "title": title},
    ]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Get active tab from URL parameter, default to grm_manager
        active_tab = self.request.GET.get("tab", GRM_MANAGER_CHOICE)
        if active_tab not in MAP_USER_TYPE.keys():
            active_tab = GRM_MANAGER_CHOICE
        context["active_tab"] = active_tab

        # Initialize forms
        context["grm_manager_form"] = GRMManagerCreationForm()
        context["supervisor_form"] = SupervisorCreationForm()
        context["case_manager_form"] = CaseManagerCreationForm()
        context["facilitator_form"] = FacilitatorCreationForm()

        return context


class UserListView(UserManagementAndAJAXMixin, generic.TemplateView):
    """
    Table shell of a tab (columns, filters); the rows come from ``UserListDataView`` page by page.
    Only accessible by GRM Managers.
    """

    template_name = "user_management/list.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user_type = self.request.GET.get("user_type")
        if user_type not in MAP_USER_TYPE:
            user_type = GRM_MANAGER_CHOICE
        context["user_type"] = user_type
        context["columns"] = listing.columns(user_type)
        context["mobile_account"] = user_type in listing.MOBILE_TYPES
        context["committees"] = IssueDepartment.objects.order_by("name") if user_type == CASE_MANAGER_CHOICE else []
        context["facilitator_roles"] = Facilitator.ROLE_CHOICES if user_type == FACILITATOR_CHOICE else []
        return context


class UserListMixin:
    def get_user_type(self):
        user_type = self.request.GET.get("user_type")
        return user_type if user_type in MAP_USER_TYPE else GRM_MANAGER_CHOICE

    def get_users(self):
        user_type = self.get_user_type()
        qs = listing.filter_users(listing.base_queryset(user_type), self.request.GET, user_type)
        return user_type, listing.order_users(qs, user_type, self.request.GET)


class UserListDataView(UserListMixin, UserManagementAndAJAXMixin, generic.View):
    """Rows of the user list, page by page (DataTables server-side protocol)."""

    def get(self, request, *args, **kwargs):
        user_type, qs = self.get_users()
        try:
            start = max(int(request.GET.get("start", 0)), 0)
            length = min(max(int(request.GET.get("length", 25)), 1), 100)
        except ValueError:
            start, length = 0, 25
        total = listing.base_queryset(user_type).count()
        filtered = qs.count()
        users = list(qs[start:start + length])
        return JsonResponse(
            {
                "draw": int(request.GET.get("draw") or 0),
                "recordsTotal": total,
                "recordsFiltered": filtered,
                "data": listing.rows_for(users, user_type),
            }
        )


class UserListExportView(UserListMixin, UserManagementPermissionMixin, generic.View):
    """Excel file of the filtered list (all pages), without phone numbers nor e-mails; recorded."""

    def get(self, request, *args, **kwargs):
        user_type, qs = self.get_users()
        rows = listing.rows_for(qs, user_type)
        title = str(MAP_USER_TYPE[user_type])
        content = listing.export_workbook(rows, user_type, title)
        filters = {
            key: value
            for key, value in request.GET.items()
            if key in ("user_type", "activity", "status", "region", "version", "committee", "role", "q") and value
        }
        request.user.update_last_activity()
        DataExport.objects.create(
            user=request.user, kind=DataExport.USERS, filters=filters, rows=len(rows), ip_address=client_ip(request)
        )
        response = HttpResponse(
            content, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
        response["Content-Disposition"] = f'attachment; filename="utilisateurs-{user_type}-{stamp}.xlsx"'
        return response


class CreateUserView(UserManagementAndAJAXMixin, generic.View):
    """AJAX view for creating users. Only accessible by GRM Managers."""

    def post(self, request, *args, **kwargs):
        user_type = request.POST.get("user_type")

        # Select appropriate form based on user type
        if user_type == GRM_MANAGER_CHOICE:
            form = GRMManagerCreationForm(request.POST)
        elif user_type == CASE_MANAGER_CHOICE:
            form = CaseManagerCreationForm(request.POST)
        elif user_type == FACILITATOR_CHOICE:
            form = FacilitatorCreationForm(request.POST)
        elif user_type == SUPERVISOR_CHOICE:
            form = SupervisorCreationForm(request.POST)
        else:
            return JsonResponse({"success": False, "errors": {"user_type": [_("Invalid user type.")]}})

        if form.is_valid():
            try:
                user = form.save()
                messages.success(
                    request,
                    USER_CREATED_SUCCESS_MESSAGE % {"name": user.name},
                    extra_tags="success",
                )
                return JsonResponse(
                    {
                        "success": True,
                        "msg": render(request, "common/messages.html").content.decode("utf-8"),
                        "user_id": user.id,
                    }
                )
            except Exception as e:
                return JsonResponse(
                    {
                        "success": False,
                        "errors": {"__all__": [str(e)]},
                    }
                )
        else:
            return JsonResponse(
                {
                    "success": False,
                    "errors": form.errors,
                }
            )


class UserDetailView(PageMixin, UserManagementPermissionMixin, generic.DetailView):
    """User profile detail view with activity statistics. Only accessible by GRM Managers."""

    template_name = "user_management/profile.html"
    title = _("User Profile")
    context_object_name = "obj"
    active_level1 = "user_management"
    model = User
    breadcrumb = [
        {
            "url": reverse_lazy("dashboard:user_management:home"),
            "title": _("User Management"),
        },
        {"url": "", "title": title},
    ]

    def dispatch(self, request, *args, **kwargs):
        # Check if user is GRM Manager
        if hasattr(request.user, 'grm_manager') and not request.user.grm_manager:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        """Optimize query with annotations for issue statistics."""
        return User.objects.annotate(
            assigned_issues_count=Count('assigned_issues', filter=Q(assigned_issues__confirmed=True), distinct=True),
            open_issues_count=Count(
                'assigned_issues',
                filter=Q(assigned_issues__confirmed=True, assigned_issues__status__open_status=True),
                distinct=True,
            ),
            resolved_issues_count=Count(
                'assigned_issues',
                filter=Q(assigned_issues__confirmed=True, assigned_issues__status__final_status=True),
                distinct=True,
            ),
            rejected_issues_count=Count(
                'assigned_issues',
                filter=Q(assigned_issues__confirmed=True, assigned_issues__status__rejected_status=True),
                distinct=True,
            ),
        ).select_related(
            'governmentworker__department',
            'governmentworker__administrative_region',
            'facilitator__administrative_region',
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["password_confirm_form"] = PasswordConfirmForm()
        context["reset_password_form"] = ResetUserPasswordForm()
        context["can_reset_password"] = self.request.user.is_superuser or not self.object.is_superuser

        user = self.object
        user_type = None
        role_info = {}

        # Determine user type and basic role info
        if user.grm_manager:
            user_type = GRM_MANAGER_CHOICE
            role_info = {
                'badge_color': 'badge-secondary',
                'type_display': GRM_MANAGER_DISPLAY,
                'description': _("Can view and create issues for all departments and add users."),
            }
        elif user.grm_supervisor:
            user_type = SUPERVISOR_CHOICE
            role_info = {
                'badge_color': 'badge-info',
                'type_display': SUPERVISOR_DISPLAY,
                'description': _(
                    "Read-only follow-up of every issue: statistics, inactive accounts, reminders and exports."
                ),
            }
        elif hasattr(user, 'governmentworker'):
            user_type = CASE_MANAGER_CHOICE
            worker = user.governmentworker
            role_info = {
                'badge_color': 'badge-blue',
                'type_display': CASE_MANAGER_DISPLAY,
                'administrative_region': worker.administrative_region.hierarchical_name,
                'description': _("Can create issues and view assigned issues."),
                'department': worker.department.name,
                'is_department_head': worker.department.head == user,
            }
        elif hasattr(user, 'facilitator'):
            user_type = FACILITATOR_CHOICE
            facilitator = user.facilitator
            role_info = {
                'badge_color': 'badge-purple',
                'type_display': facilitator.get_role_display() or FACILITATOR_DISPLAY,
                'description': _("Community representative for a specific region."),
                'administrative_region': facilitator.administrative_region.hierarchical_name,
                'villages': [village.hierarchical_name or village.name for village in facilitator.villages.all()],
            }

        context['user_type'] = user_type
        context['role_info'] = role_info

        # Add activity statistics
        context['activity_stats'] = self._get_activity_statistics(user)

        return context

    def _get_activity_statistics(self, user):
        """
        Calculate comprehensive activity statistics for the user.

        Returns:
            dict: Activity statistics including issue counts and activity level
        """
        # Get issue counts from annotations (if available) or query directly
        assigned_count = getattr(user, 'assigned_issues_count', None)
        if assigned_count is None:
            assigned_count = user.assigned_issues.filter(confirmed=True).count()

        open_count = getattr(user, 'open_issues_count', None)
        if open_count is None:
            open_count = user.assigned_issues.filter(confirmed=True, status__open_status=True).count()

        resolved_count = getattr(user, 'resolved_issues_count', None)
        if resolved_count is None:
            resolved_count = user.assigned_issues.filter(confirmed=True, status__final_status=True).count()

        rejected_count = getattr(user, 'rejected_issues_count', None)
        if rejected_count is None:
            rejected_count = user.assigned_issues.filter(confirmed=True, status__rejected_status=True).count()

        # Calculate activity metrics
        last_activity_days = self._calculate_last_activity_days(user)
        last_activity_display = self._format_last_activity(last_activity_days)
        activity_level = self._calculate_activity_level(last_activity_days)

        # Calculate resolution rate if user has assigned issues
        resolution_rate = None
        if assigned_count > 0:
            closed_count = resolved_count + rejected_count
            resolution_rate = round((closed_count / assigned_count) * 100, 1)

        return {
            'assigned_issues': assigned_count,
            'open_issues': open_count,
            'resolved_issues': resolved_count,
            'rejected_issues': rejected_count,
            'resolution_rate': resolution_rate,
            'last_activity_display': last_activity_display,
            'last_action_display': self._format_last_activity(days_since(user.last_activity)),
            'last_activity_days': last_activity_days,
            'activity_level': activity_level,
        }

    def _calculate_last_activity_days(self, user):
        """
        Days since the last use of the account (dashboard or mobile app), None if never used.
        """
        return days_since(user.last_seen)

    def _format_last_activity(self, days):
        """
        Format last activity for display.

        Returns:
            str: Formatted last activity string
        """
        if days is None:
            return _("Never")

        if days == 0:
            return _("Today")
        elif days == 1:
            return _("1 day ago")
        else:
            return _("%(days)s days ago") % {'days': days}

    def _calculate_activity_level(self, last_activity_days):
        """
        Calculate activity level based on last activity days.
        Same logic as InactiveUsersAPIView.

        Returns:
            dict: Activity level with label, color, and icon
        """
        if last_activity_days is None or last_activity_days > INACTIVE_DAYS:
            return {
                'label': LABEL_INACTIVE,
                'color': COLOR_SECONDARY,
                'badge_color': 'badge-secondary',
                'icon': ICON_ALERT,
            }
        elif last_activity_days < ACTIVE_DAYS:
            return {'label': LABEL_ACTIVE, 'color': COLOR_PRIMARY, 'badge_color': 'badge-primary', 'icon': ICON_CHECK}
        else:
            # Low activity: 7-30 days
            return {
                'label': LABEL_LOW_ACTIVITY,
                'color': COLOR_WARNING,
                'badge_color': 'badge-warning',
                'icon': ICON_ALERT,
            }


class UserUpdateView(PageMixin, UserManagementPermissionMixin, generic.UpdateView):
    """User update view. Only accessible by GRM Managers."""

    template_name = "user_management/update.html"
    form_class = UserUpdateForm
    model = User
    title = _("Update User")
    active_level1 = "user_management"

    def dispatch(self, request, *args, **kwargs):
        # Check if user is GRM Manager
        if hasattr(request.user, 'grm_manager') and not request.user.grm_manager:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        self.breadcrumb = self.get_breadcrumb()
        context = super().get_context_data(**kwargs)

        user = self.object
        user_type = None

        if user.grm_manager:
            user_type = GRM_MANAGER_CHOICE
        elif user.grm_supervisor:
            user_type = SUPERVISOR_CHOICE
        elif hasattr(user, 'governmentworker'):
            user_type = CASE_MANAGER_CHOICE
        elif hasattr(user, 'facilitator'):
            user_type = FACILITATOR_CHOICE

        context['user_type'] = user_type
        context['user_type_display'] = MAP_USER_TYPE.get(user_type)
        return context

    def get_breadcrumb(self):
        return [
            {
                "url": reverse_lazy("dashboard:user_management:home"),
                "title": _("User Management"),
            },
            {
                "url": reverse_lazy("dashboard:user_management:detail", kwargs={"pk": self.object.pk}),
                "title": _("User Profile"),
            },
            {"url": "", "title": self.title},
        ]

    def get_success_url(self):
        return reverse("dashboard:user_management:detail", kwargs={"pk": self.object.pk})

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(
            self.request,
            USER_UPDATED_SUCCESS_MESSAGE % {"name": self.object.name},
            extra_tags="success",
        )
        return response


class ToggleUserStatusView(UserManagementPermissionMixin, generic.View):
    """Toggle user active status. Only accessible by GRM Managers."""

    def dispatch(self, request, *args, **kwargs):
        # Check if user is GRM Manager
        if hasattr(request.user, 'grm_manager') and not request.user.grm_manager:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        user = get_object_or_404(User, pk=kwargs["pk"])
        try:
            if user.is_active:
                form = PasswordConfirmForm(request.POST)
                if not form.is_valid():
                    raise PermissionDenied()

                current_user = request.user
                password = form.cleaned_data["password"]
                if not current_user.check_password(password):
                    raise PermissionDenied()

                user.is_active = False
                user.save()
                msg = _("The account was successfully deactivated.")
                messages.add_message(request, messages.SUCCESS, msg, extra_tags="success")
            else:
                user.is_active = True
                user.save()
                msg = _("The account was activated successfully.")
                messages.add_message(request, messages.SUCCESS, msg, extra_tags="success")

        except PermissionDenied:
            msg = _("The password was not correct, we could not proceed with action.")
            messages.add_message(request, messages.ERROR, msg, extra_tags="danger")
        except Exception:
            raise Http404

        return HttpResponseRedirect(reverse("dashboard:user_management:detail", kwargs={"pk": user.pk}))


class ResetUserPasswordView(UserManagementPermissionMixin, generic.View):
    """
    A GRM manager sets a new password for an account (e.g. a committee secretary who forgot it),
    after confirming with their own password. The mobile session of the account stays valid.
    Only a superuser can reset the password of a superuser.
    """

    def dispatch(self, request, *args, **kwargs):
        if hasattr(request.user, 'grm_manager') and not request.user.grm_manager:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        user = get_object_or_404(User, pk=kwargs["pk"])
        if user.is_superuser and not request.user.is_superuser:
            raise PermissionDenied
        form = ResetUserPasswordForm(request.POST)
        if not form.is_valid():
            errors = " ".join(str(e) for field_errors in form.errors.values() for e in field_errors)
            messages.add_message(request, messages.ERROR, errors, extra_tags="danger")
        elif not request.user.check_password(form.cleaned_data["manager_password"]):
            msg = _("The password was not correct, we could not proceed with action.")
            messages.add_message(request, messages.ERROR, msg, extra_tags="danger")
        else:
            user.set_password(form.cleaned_data["new_password"])
            user.save(update_fields=["password"])
            msg = _("The password of %(email)s has been reset. Give the new password to the user.") % {
                "email": user.email
            }
            messages.add_message(request, messages.SUCCESS, msg, extra_tags="success")
        return HttpResponseRedirect(reverse("dashboard:user_management:detail", kwargs={"pk": user.pk}))


class EditUserProfileFormView(
    UserManagementAndAJAXMixin,
    ModalFormMixin,
    generic.UpdateView,
):
    """Edit user profile form. Only accessible by GRM Managers."""

    queryset = User.objects.all()
    form_class = UserProfileForm
    title = _("Profile information")
    picture = static("images/default-avatar.jpg")
    picture_class = "edit-profile-user-img"
    submit_button = _("Save")

    def dispatch(self, request, *args, **kwargs):
        # Check if user is GRM Manager
        if hasattr(request.user, 'grm_manager') and not request.user.grm_manager:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        picture = self.object.photo
        if picture:
            self.picture = picture.url
        context = super().get_context_data(**kwargs)
        return context

    def form_valid(self, form):
        data = form.cleaned_data
        user = self.object
        user_previous = User.objects.get(pk=user.pk)
        email = data["email"].lower()
        user_code = get_validation_code(email)
        if user_previous.email != email:
            msg = _("Please note that the Facilitator Code has changed due to the email change.")
            messages.add_message(self.request, messages.INFO, msg, extra_tags="info")
        form.save()

        msg = _("The profile information was successfully edited.")
        messages.add_message(self.request, messages.SUCCESS, msg, extra_tags="success")
        context = {
            "msg": render(self.request, "common/messages.html").content.decode("utf-8"),
            "user_code": user_code,
            "photo": user.photo.url if user.photo else self.picture,
        }
        return JsonResponse(context, safe=False)


class AccountsImportView(PageMixin, UserManagementPermissionMixin, generic.FormView):
    """
    Create committee and field staff accounts from an Excel workbook (see docs/excel-import.md).
    GRM managers only. The initial password is typed in the form, never stored in the file.
    """

    template_name = "user_management/import_accounts.html"
    form_class = AccountsImportForm
    title = _("Import accounts")
    active_level1 = "user_management"
    breadcrumb = [
        {"url": reverse_lazy("dashboard:user_management:home"), "title": _("User Management")},
        {"url": "", "title": _("Import accounts")},
    ]

    def form_valid(self, form):
        try:
            report = import_accounts(form.cleaned_data["accounts_file"], form.cleaned_data["password"])
        except AccountsImportError as error:
            return self.render_to_response(self.get_context_data(form=form, import_errors=error.errors))
        return self.render_to_response(self.get_context_data(form=self.form_class(), report=report))
