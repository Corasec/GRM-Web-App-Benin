"""
"Training area" page (GRM owner and superusers): fictitious branch of the region tree used to test
the whole circuit and to train new users (see issues/training.py). Its accounts, issues and files
are managed here; they never appear in the figures, lists and exports of the dashboard.
"""

from django.contrib import messages
from django.contrib.admin.models import DELETION, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.db.models import Count, Prefetch
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views import generic

from dashboard.grm_configuration.views import GrmOwnerPermissionMixin, record_change
from dashboard.mixins import PageMixin
from issues.models import AdministrativeRegion, IssueAttachment
from issues.training import (
    TRAINING_TOP_NAME,
    common_password_hash,
    add_training_village,
    delete_issue_files,
    generate_training_samples,
    get_training_top,
    purge_training_data,
    purge_training_issues,
    reset_training_password,
    set_common_training_password,
    setup_training_area,
    training_accounts,
    training_data_counts,
    training_issues,
)

HOME_URL = reverse_lazy("dashboard:training_area:home")
SESSION_KEY = "training_area_passwords"


def _remember_passwords(request, passwords):
    """Passwords are shown once (next page display), never stored on the server."""
    if any(value is None for value in passwords.values()):
        messages.info(request, _("The new accounts use the common password."), extra_tags="info")
    passwords = {email: value for email, value in passwords.items() if value}
    if passwords:
        shown = dict(request.session.get(SESSION_KEY) or {})
        shown.update(passwords)
        request.session[SESSION_KEY] = shown


def _account_role(user):
    worker = getattr(user, "governmentworker", None)
    if worker is not None:
        return worker.department.name, worker.administrative_region
    facilitator = getattr(user, "facilitator", None)
    if facilitator is not None:
        return facilitator.get_role_display(), facilitator.administrative_region
    return "", None


class TrainingAreaHomeView(PageMixin, GrmOwnerPermissionMixin, generic.TemplateView):
    template_name = "training_area/home.html"
    title = _("Training area")
    active_level1 = "training_area"
    breadcrumb = [{"url": "", "title": title}]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        top = get_training_top()
        context["top"] = top
        context["confirmation_word"] = TRAINING_TOP_NAME
        context["passwords"] = sorted((self.request.session.pop(SESSION_KEY, None) or {}).items())
        if top is None:
            return context
        context["villages"] = AdministrativeRegion.objects.filter(
            id__in=top.get_descendant_ids(), children__isnull=True
        ).order_by("name")
        accounts = []
        for user in training_accounts():
            role, region = _account_role(user)
            accounts.append({"user": user, "role": role, "region": region})
        context["accounts"] = accounts
        context["issues"] = (
            training_issues()
            .select_related("administrative_region", "category", "status", "assignee")
            .prefetch_related(Prefetch("attachments", queryset=IssueAttachment.objects.order_by("id")))
            .annotate(comments_count=Count("comments", distinct=True))
            .order_by("-id")
        )
        context["counts"] = training_data_counts()
        context["common_password"] = common_password_hash() is not None
        return context


class TrainingAreaSetupView(GrmOwnerPermissionMixin, generic.View):
    """Create the area, or add one village to it."""

    http_method_names = ["post"]

    def post(self, request):
        try:
            if request.POST.get("action") == "samples":
                count = len(generate_training_samples())
                messages.success(
                    request, _("%(count)s example issue(s) created.") % {"count": count}, extra_tags="success"
                )
                record_change(request.user, get_training_top(), "Training area: example issues created")
                return HttpResponseRedirect(HOME_URL)
            if request.POST.get("action") == "village":
                passwords = add_training_village()
                messages.success(request, _("A village was added to the training area."), extra_tags="success")
            else:
                passwords = setup_training_area()
                messages.success(request, _("The training area is ready."), extra_tags="success")
        except ValueError as error:
            messages.error(request, str(error), extra_tags="danger")
            return HttpResponseRedirect(HOME_URL)
        _remember_passwords(request, passwords)
        top = get_training_top()
        if top is not None:
            record_change(request.user, top, "Training area set up")
        return HttpResponseRedirect(HOME_URL)


class TrainingCommonPasswordView(GrmOwnerPermissionMixin, generic.View):
    """Same password for every training account, typed by the administrator (training sessions)."""

    http_method_names = ["post"]

    def post(self, request):
        try:
            count = set_common_training_password(request.POST.get("password") or "")
        except ValueError as error:
            messages.error(request, str(error), extra_tags="danger")
            return HttpResponseRedirect(HOME_URL)
        top = get_training_top()
        if top is not None:
            record_change(request.user, top, "Training area: common password applied")
        messages.success(
            request, _("Common password applied to %(count)s training account(s).") % {"count": count},
            extra_tags="success",
        )
        return HttpResponseRedirect(HOME_URL)


class TrainingAccountActionView(GrmOwnerPermissionMixin, generic.View):
    http_method_names = ["post"]

    def post(self, request, pk, action):
        user = get_object_or_404(training_accounts(), pk=pk)
        if action == "password":
            _remember_passwords(request, {user.email: reset_training_password(user)})
            record_change(request.user, user, "Training account: password reset")
        elif action == "active":
            user.is_active = not user.is_active
            user.save(update_fields=["is_active"])
            record_change(request.user, user, "Training account: " + ("activated" if user.is_active else "deactivated"))
            messages.success(request, _("Saved."), extra_tags="success")
        return HttpResponseRedirect(HOME_URL)


def _log_deletion(user, obj, message):
    LogEntry.objects.create(
        user=user,
        content_type=ContentType.objects.get_for_model(obj),
        object_id=str(obj.pk),
        object_repr=str(obj)[:200],
        action_flag=DELETION,
        change_message=message,
    )


class TrainingIssueDeleteView(GrmOwnerPermissionMixin, generic.View):
    http_method_names = ["post"]

    def post(self, request, pk):
        issue = get_object_or_404(training_issues(), pk=pk)
        _log_deletion(request.user, issue, "Training issue deleted")
        purge_training_issues(training_issues().filter(pk=issue.pk))
        messages.success(request, _("The issue was deleted."), extra_tags="success")
        return HttpResponseRedirect(HOME_URL)


class TrainingAttachmentDeleteView(GrmOwnerPermissionMixin, generic.View):
    http_method_names = ["post"]

    def post(self, request, pk):
        attachment = get_object_or_404(IssueAttachment, pk=pk, issue__in=training_issues())
        _log_deletion(request.user, attachment, "Training attachment deleted")
        delete_issue_files([attachment])
        attachment.delete()
        messages.success(request, _("The attachment was deleted."), extra_tags="success")
        return HttpResponseRedirect(HOME_URL)


class TrainingPurgeView(GrmOwnerPermissionMixin, generic.View):
    """Empty the area (issues, files, reminders), or remove it entirely; typed confirmation."""

    http_method_names = ["post"]

    def post(self, request):
        if (request.POST.get("confirmation") or "").strip().upper() != TRAINING_TOP_NAME:
            messages.error(
                request, _("Type %(word)s to confirm.") % {"word": TRAINING_TOP_NAME}, extra_tags="danger"
            )
            return HttpResponseRedirect(HOME_URL)
        everything = request.POST.get("scope") == "all"
        top = get_training_top()
        if top is not None:
            _log_deletion(
                request.user, top, "Training area removed" if everything else "Training data purged"
            )
        deleted = purge_training_data(delete_accounts=everything)
        if everything:
            messages.success(request, _("The training area was removed."), extra_tags="success")
        else:
            messages.success(
                request, _("%(count)s training issue(s) deleted.") % {"count": deleted}, extra_tags="success"
            )
        return HttpResponseRedirect(HOME_URL)
