import random
from datetime import datetime

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.postgres.search import SearchQuery, SearchVector
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse, reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views import generic

from authentication.models import GovernmentWorker
from common.utils.forms import FileForm
from dashboard.grm.forms import (
    IssueCommentForm,
    IssueDetailsForm,
    IssueRejectReasonForm,
    IssueResearchResultForm,
    NewIssueConfirmationForm,
    NewIssueConfirmForm,
    NewIssueContactForm,
    NewIssueDetailsForm,
    NewIssueLocationForm,
    NewIssuePersonForm,
    IssueListFilterForm,
)
from dashboard.grm.permissions import (
    can_view_all_issues,
    is_read_only,
    reporter_can_access_issue,
    user_can_access_issue,
)
from dashboard.mixins import LoginRequiredAndAJAXRequestMixin, ModalFormMixin, PageMixin
from dashboard.user_management.forms import PasswordConfirmForm
from grm.constants import (
    ALERT_CHOICE,
    ANONYMOUS_CHOICE,
    CONFIDENTIAL_CHOICE,
    EMPTY_COMMENT_ERROR_MESSAGE,
    MAX_ATTACHMENTS,
    TEXTAREA_MAX_LENGTH,
)
from grm.notifications import send_issue_notification
from grm.utils import get_issue_select_options_choices
from issues.attachment_access import serve_attachment
from issues.confidentiality import (
    can_reveal_in_dashboard,
    get_citizen_name,
    get_contact_information,
    grant_content_reveal,
    is_content_hidden,
    log_sensitive_access,
    REVEAL_MINUTES,
)
from issues.deadlines import filter_overdue
from issues.escalation import can_be_escalated, de_escalate_issue, escalate_issue
from issues.models import (
    AdministrativeRegion,
    Citizen,
    Comment,
    Issue,
    IssueAttachment,
    IssueStatus,
    SensitiveDataAccess,
)

COUCHDB_GRM_DATABASE = settings.COUCHDB_GRM_DATABASE
COUCHDB_GRM_ATTACHMENT_DATABASE = settings.COUCHDB_GRM_ATTACHMENT_DATABASE


SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def assignee_worker_admin_context(assignee):
    """
    Administrative level (of the worker's region) and department for the assignee user.
    Used on issue detail and in AJAX responses to keep the sidebar in sync.
    """
    if assignee is None:
        return {"administrative_level": None, "department": None}
    try:
        gw = assignee.governmentworker
    except ObjectDoesNotExist:
        return {"administrative_level": None, "department": None}
    return {
        "administrative_level": gw.administrative_region.administrative_level.name,
        "department": gw.department.name,
    }


class StartNewIssueView(LoginRequiredMixin, generic.View):
    """Start creating a new issue. Accessible by GRM Manager and Case Manager."""

    def dispatch(self, request, *args, **kwargs):
        # Only GRM Manager and Case Manager can create issues
        if (
            hasattr(request.user, 'grm_manager')
            and not request.user.grm_manager
            and not hasattr(request.user, 'governmentworker')
        ):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        user = request.user
        sample_words = ["Tree", "Cat", "Dog", "Car", "House"]
        initial_status = IssueStatus.objects.get(initial_status=True)
        issue = Issue.objects.create(
            reporter=user,
            tracking_code=f"{random.choice(sample_words)}{random.choice(range(1, 1000))}",
            status=initial_status,
        )
        return HttpResponseRedirect(
            reverse(
                "dashboard:grm:new_issue_step_1",
                kwargs={"issue": issue.id},
            )
        )


class IssueMixin:
    """
    Base mixin for views that work with a specific Issue.

    By default, requires user to have access permission (GRM Manager or PIU staff).
    Override check_permissions() in subclasses for custom permission logic.
    """

    obj = None

    def get_query_result(self, **kwargs):
        return Issue.objects.select_related('reporter', 'administrative_region', 'assignee')

    def check_permissions(self):
        """Check if user has permission to access this issue."""
        if not self.obj:
            raise Http404

        if not user_can_access_issue(self.request.user, self.obj):
            raise PermissionDenied

    def dispatch(self, request, *args, **kwargs):
        self.obj = self.get_query_result(**kwargs).filter(id=kwargs["issue"]).first()
        self.check_permissions()
        # Read-only accounts (supervisors) never change an issue: status, escalation,
        # assignment, comments and attachments are all refused here, whatever the view.
        if request.method not in SAFE_METHODS and is_read_only(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["obj"] = self.obj
        context["read_only"] = is_read_only(self.request.user)
        # Sensitive issue not revealed in this session: generic information only.
        context["content_hidden"] = bool(self.obj) and is_content_hidden(self.request, self.obj)
        context["max_attachments"] = MAX_ATTACHMENTS
        context["choice_contact"] = ALERT_CHOICE
        return context


class UploadIssueAttachmentFormView(
    IssueMixin,
    LoginRequiredAndAJAXRequestMixin,
    ModalFormMixin,
    generic.FormView,
):
    """
    Upload attachment to an issue.

    Permissions:
    - If issue unconfirmed: Only reporter can upload
    - If issue confirmed: GRM Manager or PIU staff can upload
    """

    form_class = FileForm
    title = _("Add attachment")
    submit_button = _("Upload")

    def form_valid(self, form):
        data = form.cleaned_data
        attachments = IssueAttachment.objects.filter(issue=self.obj)
        if len(attachments) < MAX_ATTACHMENTS:
            user = self.request.user
            try:
                IssueAttachment.objects.create(issue=self.obj, file=data["file"], uploaded_by=user)

                # Update last_activity for attachment upload
                user.update_last_activity()

                # Add a comment relative to the action: Add new attachment to the issue.
                comment = _("A new attachment %s has been added to the issue.") % data["file"].name
                Comment.objects.create(user=user, comment=comment, issue=self.obj)
                msg = _("The attachment was successfully uploaded.")
                messages.add_message(self.request, messages.SUCCESS, msg, extra_tags="success")
            except Exception:
                msg = _(
                    "An error has occurred that did not allow the attachment to be uploaded to the database. "
                    "Please report to IT staff."
                )
                messages.add_message(self.request, messages.ERROR, msg, extra_tags="danger")
        else:
            msg = _(
                "The file could not be uploaded because it has already reached the limit of %(max)d attachments."
            ) % {"max": MAX_ATTACHMENTS}
            messages.add_message(self.request, messages.ERROR, msg, extra_tags="danger")
        context = {"msg": render(self.request, "common/messages.html").content.decode("utf-8")}
        return JsonResponse(context, safe=False)


class IssueAttachmentDeleteView(IssueMixin, LoginRequiredAndAJAXRequestMixin, ModalFormMixin, generic.View):
    """
    Delete attachment from an issue.

    Permissions:
    - If issue unconfirmed: Only reporter can delete
    - If issue confirmed: GRM Manager or PIU staff can delete
    """

    def post(self, request, *args, **kwargs):
        attachment = IssueAttachment.objects.filter(id=kwargs["attachment"]).first()
        if attachment:
            attachment_name = attachment.filename
            attachment.delete()

            # Update last_activity for attachment deletion
            request.user.update_last_activity()

            # Add a comment relative to the action: Attachment deletion
            comment = _("The attachment %s has been deleted to the issue.") % attachment_name
            Comment.objects.create(user=request.user, comment=comment, issue=self.obj)

        msg = _("The attachment was successfully deleted.")
        messages.add_message(self.request, messages.SUCCESS, msg, extra_tags="success")
        context = {"msg": render(self.request, "common/messages.html").content.decode("utf-8")}
        return JsonResponse(context, safe=False)


class IssueAttachmentListView(IssueMixin, LoginRequiredAndAJAXRequestMixin, generic.ListView):
    """
    List attachments for an issue.

    Permissions:
    - If issue unconfirmed: Only reporter can view
    - If issue confirmed: GRM Manager or PIU staff can view
    """

    template_name = "grm/issue_attachments.html"
    context_object_name = "attachments"

    def get_queryset(self):
        return IssueAttachment.objects.filter(issue=self.obj)

    def dispatch(self, request, *args, **kwargs):
        column = self.request.GET.get("column", "")
        if column:
            self.template_name = "grm/issue_attachments_column1.html"
        return super().dispatch(request, *args, **kwargs)


class IssueAttachmentFileView(LoginRequiredMixin, IssueMixin, generic.View):
    """
    File of an attachment on the dashboard: same access as the issue; refused while the content
    of a sensitive issue is masked.
    """

    def get(self, request, *args, **kwargs):
        attachment = IssueAttachment.objects.filter(
            issue=self.obj, pk=kwargs["attachment"], deleted_date__isnull=True
        ).first()
        if attachment is None:
            raise Http404
        if is_content_hidden(request, self.obj):
            raise PermissionDenied
        return serve_attachment(attachment)


class IssueFormMixin(IssueMixin, generic.FormView):
    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['obj'] = self.obj
        return kwargs


class NewIssueMixin(PageMixin, LoginRequiredMixin, IssueFormMixin):
    """
    Mixin for views that handle issue creation process.

    Permissions: Only the reporter can access their unconfirmed issues.
    The filter in get_query_result ensures only the reporter can access their own issue.
    """

    title = _("Enter New Issue")
    active_level1 = "new_issue"
    fields_to_check = None

    def dispatch(self, request, *args, **kwargs):
        # Only GRM Manager and Case Manager can create issues
        if (
            hasattr(request.user, 'grm_manager')
            and not request.user.grm_manager
            and not hasattr(request.user, 'governmentworker')
        ):
            raise PermissionDenied

        dispatch = super().dispatch(request, *args, **kwargs)
        if not self.has_required_fields():
            raise Http404
        return dispatch

    def get_query_result(self, **kwargs):
        # Only the reporter can access their unconfirmed issues
        return Issue.objects.filter(id=kwargs["issue"], reporter=self.request.user, confirmed=False).select_related(
            'administrative_region',
            'assignee',
            'category',
            'citizen__group',
            'citizen__age_group',
            'component',
            'issue_type',
            'issue_sub_type',
            'reporter',
            'subproject_group',
            'sub_component',
        )

    def has_required_fields(self):
        if self.fields_to_check and self.obj:
            for field in self.fields_to_check:
                if getattr(self.obj, field) in [None, ""]:
                    return False
        return True

    def set_details_fields(self, data):
        self.obj.intake_date = data["intake_date"]
        self.obj.issue_date = data["issue_date"]
        self.obj.issue_type_id = int(data["issue_type"])
        self.obj.issue_sub_type = data["issue_sub_type"]
        self.obj.category = data["category"]
        self.obj.component_id = int(data["component"]) if data["component"] else None
        self.obj.sub_component = data["sub_component"] if data["sub_component"] else None
        self.obj.subproject_group_id = int(data["subproject_group"]) if data["subproject_group"] else None
        self.obj.description = data["description"]
        self.obj.ongoing_issue = data["ongoing_issue"]

    def set_person_fields(self, data):
        citizen_name = data["citizen"].strip()
        citizen_type = data["citizen_type"]
        citizen_age_group = data["citizen_age_group"]
        gender = data["gender"]
        citizen_group = data["citizen_group"]
        values = [citizen_name, citizen_type, citizen_age_group, gender, citizen_group]
        citizen = self.obj.citizen
        if any(v not in (None, "") for v in values):
            if citizen:
                citizen.name = citizen_name
            else:
                citizen = Citizen(name=citizen_name)
                self.obj.citizen = citizen

            citizen.type = data["citizen_type"] if data["citizen_type"] else None

            citizen.age_group_id = int(data["citizen_age_group"]) if data["citizen_age_group"] else ""

            citizen.gender = data["gender"]

            citizen.group_id = int(data["citizen_group"]) if data["citizen_group"] else ""
            citizen.save()
        else:
            if citizen:
                self.obj.citizen = None
                return citizen

    def set_location_fields(self, data):
        self.obj.administrative_region = data["administrative_region"]
        self.obj.location_description = data["location_description"]

    def set_assignee(self):
        assignee = self.obj.get_assignee()
        self.obj.assignee = assignee

        if not assignee:
            msg = _("No staff member was found to assign the issue to. The issue will be created without an assignee.")
            messages.add_message(self.request, messages.WARNING, msg, extra_tags="warning")

    def set_contact_fields(self, data):
        self.obj.contact_medium = data["contact_medium"]
        if data["contact_medium"] == ALERT_CHOICE:
            self.obj.contact_information = data["contact"]
            self.obj.contact_method = data["contact_type"]
        else:
            self.obj.contact_information = None
            self.obj.contact_method = None


class NewIssueContactFormView(NewIssueMixin):
    template_name = "grm/new_issue_contact.html"
    form_class = NewIssueContactForm

    def form_valid(self, form):
        data = form.cleaned_data
        self.set_contact_fields(data)
        try:
            self.obj.save()
        except ValidationError as e:
            messages.add_message(self.request, messages.ERROR, e.message, extra_tags="danger")
            return HttpResponseRedirect(
                reverse(
                    "dashboard:grm:new_issue_step_1",
                    kwargs={"issue": self.kwargs["issue"]},
                )
            )

        return HttpResponseRedirect(reverse("dashboard:grm:new_issue_step_2", kwargs={"issue": self.kwargs["issue"]}))


class NewIssuePersonFormView(NewIssueMixin):
    template_name = "grm/new_issue_person.html"
    form_class = NewIssuePersonForm
    fields_to_check = ("contact_medium",)

    def form_valid(self, form):
        data = form.cleaned_data
        try:
            citizen_to_delete = self.set_person_fields(data)
            self.obj.save()
            if citizen_to_delete:
                citizen_to_delete.delete()
        except Exception as e:
            raise e
        return HttpResponseRedirect(reverse("dashboard:grm:new_issue_step_3", kwargs={"issue": self.kwargs["issue"]}))


class NewIssueDetailsFormView(NewIssueMixin):
    template_name = "grm/new_issue_details.html"
    form_class = NewIssueDetailsForm
    fields_to_check = ("contact_medium",)

    def has_required_fields(self):
        if self.obj.citizen and self.obj.citizen.name and not self.obj.citizen.type:
            return False
        return super().has_required_fields()

    def form_valid(self, form):
        data = form.cleaned_data
        self.set_details_fields(data)
        self.obj.save()
        return HttpResponseRedirect(reverse("dashboard:grm:new_issue_step_4", kwargs={"issue": self.kwargs["issue"]}))


class NewIssueLocationFormView(NewIssueMixin):
    template_name = "grm/new_issue_location.html"
    form_class = NewIssueLocationForm
    fields_to_check = (
        "contact_medium",
        "intake_date",
        "issue_date",
        "issue_type",
        "category",
        "description",
        "ongoing_issue",
        "issue_sub_type",
    )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Pass government_worker id if user is a Case Manager
        if hasattr(self.request.user, 'governmentworker'):
            context['government_worker_id'] = self.request.user.governmentworker.id
        else:
            context['government_worker_id'] = None
        return context

    def form_valid(self, form):
        data = form.cleaned_data
        self.set_location_fields(data)
        self.set_assignee()
        self.obj.save()
        # Remove the if not self.obj.assignee check - allow proceeding without assignee
        return HttpResponseRedirect(reverse("dashboard:grm:new_issue_step_5", kwargs={"issue": self.kwargs["issue"]}))


class NewIssueConfirmFormView(NewIssueMixin):
    template_name = "grm/new_issue_confirm.html"
    form_class = NewIssueConfirmForm
    fields_to_check = (
        "contact_medium",
        "intake_date",
        "issue_date",
        "issue_type",
        "category",
        "description",
        "ongoing_issue",
        "administrative_region",
        "issue_sub_type",
    )

    def form_valid(self, form):
        data = form.cleaned_data
        self.set_contact_fields(data)
        citizen_to_delete = self.set_person_fields(data)
        self.set_details_fields(data)
        self.set_location_fields(data)
        self.set_assignee()

        # Remove the if not self.obj.assignee check - allow proceeding without assignee

        self.obj.internal_code = self.obj.get_internal_code()
        self.obj.confirmed = True
        self.obj.anonymize_issue_data()
        self.obj.save()

        # Update last_activity for issue creation
        self.request.user.update_last_activity()

        # Send issue creation notification
        try:
            send_issue_notification(self.obj, 'created')
        except Exception as e:
            # Log error but don't fail the issue creation
            import logging

            logger = logging.getLogger(__name__)
            logger.error(f"Failed to send creation notification for issue {self.obj.id}: {str(e)}")

        if citizen_to_delete:
            citizen_to_delete.delete()
        return HttpResponseRedirect(reverse("dashboard:grm:new_issue_step_6", kwargs={"issue": self.kwargs["issue"]}))


class NewIssueConfirmationFormView(NewIssueMixin):
    template_name = "grm/new_issue_confirmation.html"
    form_class = NewIssueConfirmationForm

    def check_permissions(self):
        """Check if user has permission to access this issue."""
        if not self.obj:
            raise Http404

        if not reporter_can_access_issue(self.request.user, self.obj):
            raise PermissionDenied

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs.pop('obj')
        return kwargs

    def get_query_result(self, **kwargs):
        return (
            Issue.objects.filter(id=kwargs["issue"], confirmed=True)
            .select_related(
                'administrative_region',
                'assignee',
                'category',
                'citizen__group',
                'citizen__age_group',
                'component',
                'issue_type',
                'issue_sub_type',
                'reporter',
                'subproject_group',
                'sub_component',
            )
            .prefetch_related("attachments")
        )


class ReviewIssuesFormView(PageMixin, LoginRequiredMixin, generic.FormView):
    form_class = IssueListFilterForm
    template_name = "grm/review_issues.html"
    title = _("Review Issues")
    active_level1 = "review_issues"


class IssueListView(LoginRequiredAndAJAXRequestMixin, generic.View):
    template_name = "grm/issue_list.html"
    context_object_name = "issues"

    @staticmethod
    def visible_issues_q(user):
        """
        Issues the user may see in the list, in line with the issue detail rule
        (``user_can_access_issue``): a GRM manager or a supervisor sees every issue; any other account sees the
        issues assigned to it, plus, for a department head, the issues of its department's
        categories in its region and below. An account without any of these sees nothing.
        """
        if can_view_all_issues(user):
            return Q()
        visible = Q(assignee=user)
        worker = getattr(user, "governmentworker", None)
        if worker is not None and getattr(worker.department, "head_id", None) == user.id:
            visible |= Q(category__assigned_department__department=worker.department) & Q(
                administrative_region__in=worker.administrative_region.get_descendant_ids()
            )
        return visible

    PAGE_SIZES = (10, 25, 50, 100)
    DEFAULT_PAGE_SIZE = 25
    # Sort keys accepted from the page (column headers); "-" prefix: descending.
    SORT_FIELDS = {
        "intake_date": "intake_date",
        "code": "internal_code",
        "assignee": "assignee__first_name",
        "days_open": "created_date",
        "category": "category__name",
        "type": "issue_type__name",
        "status": "status__name",
    }
    DEFAULT_SORT = "-intake_date"

    @staticmethod
    def int_param(params, name):
        try:
            return int(params.get(name) or "")
        except ValueError:
            return None

    @staticmethod
    def date_param(params, name):
        try:
            return datetime.strptime(params.get(name) or "", "%d/%m/%Y").date()
        except ValueError:
            return None

    @staticmethod
    def text_search_q(text):
        """
        Text search of the list: code, area name, and the issue summary (PostgreSQL full-text
        search, French stemming, plus plain substring). The summary of sensitive issues is never
        searched, so a search cannot reveal what they contain.
        """
        content = Q(search_vector=SearchQuery(text, config="french", search_type="websearch")) | Q(
            description__icontains=text
        )
        return (
            Q(internal_code__icontains=text)
            | Q(tracking_code__icontains=text)
            | Q(administrative_region__name__icontains=text)
            | (content & ~Q(category__confidentiality_level=ANONYMOUS_CHOICE))
        )

    def filtered_queryset(self, params):
        qs = Issue.objects.filter(confirmed=True).filter(self.visible_issues_q(self.request.user))

        start_date = self.date_param(params, "start_date")
        if start_date:
            qs = qs.filter(intake_date__date__gte=start_date)
        end_date = self.date_param(params, "end_date")
        if end_date:
            qs = qs.filter(intake_date__date__lte=end_date)
        for field, name in (
            ("assignee_id", "assigned_to"),
            ("category_id", "category"),
            ("issue_type_id", "type"),
            ("status_id", "status"),
        ):
            value = self.int_param(params, name)
            if value is not None:
                qs = qs.filter(**{field: value})
        region_id = self.int_param(params, "region")
        if region_id is not None:
            region = AdministrativeRegion.objects.filter(id=region_id).first()
            qs = qs.filter(administrative_region__in=region.get_descendant_ids()) if region else qs.none()
        text = (params.get("q") or "").strip()[:200]
        if text:
            qs = qs.annotate(search_vector=SearchVector("description", config="french")).filter(
                self.text_search_q(text)
            )
        if params.get("overdue"):
            qs = filter_overdue(qs)
        return qs

    def get(self, request, *args, **kwargs):
        params = request.GET
        qs = self.filtered_queryset(params)

        sort = params.get("sort") or self.DEFAULT_SORT
        key = sort.lstrip("-")
        if key not in self.SORT_FIELDS:
            sort, key = self.DEFAULT_SORT, self.DEFAULT_SORT.lstrip("-")
        descending = sort.startswith("-")
        field = self.SORT_FIELDS[key]
        order = f"-{field}" if descending else field
        qs = qs.order_by(order, "-id" if descending else "id").select_related(
            "category",
            "issue_type",
            "status",
            "assignee__governmentworker__department",
        )

        page_size = self.int_param(params, "page_size")
        if page_size not in self.PAGE_SIZES:
            page_size = self.DEFAULT_PAGE_SIZE
        paginator = Paginator(qs, page_size)
        page = paginator.get_page(params.get("page"))

        issues_html = render(request, "grm/issue_list.html", {"issues": page.object_list}).content.decode("utf-8")
        return JsonResponse(
            {
                "html": issues_html,
                "total": paginator.count,
                "page": page.number,
                "num_pages": paginator.num_pages,
                "page_size": page_size,
                "start": page.start_index(),
                "end": page.end_index(),
                "sort": sort,
            }
        )


class IssueCommentsContextMixin:

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        context["colors"] = [
            "warning",
            "mediumslateblue",
            "gray",
            "mediumpurple",
            "plum",
            "primary",
            "danger",
        ]

        return context


class IssueDetailsFormView(
    PageMixin,
    IssueMixin,
    IssueCommentsContextMixin,
    LoginRequiredMixin,
    generic.FormView,
):
    form_class = IssueDetailsForm
    template_name = "grm/issue_detail.html"
    title = _("Issue Detail")
    active_level1 = "review_issues"
    breadcrumb = [
        {
            "url": reverse_lazy("dashboard:grm:review_issues"),
            "title": _("Review Issues"),
        },
        {"url": "", "title": title},
    ]

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['obj'] = self.obj
        return kwargs

    def get_query_result(self, **kwargs):
        return Issue.objects.filter(id=kwargs["issue"], confirmed=True).select_related(
            "assignee__governmentworker__department",
            "assignee__governmentworker__administrative_region__administrative_level",
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        context["enable_add_comment"] = self.obj.is_piu_staff(user) or user.grm_manager

        context["comment_form"] = IssueCommentForm()
        context["password_confirm_form"] = PasswordConfirmForm()
        context["comments"] = self.obj.comments.select_related('user')
        citizen_type = self.obj.citizen.type if self.obj.citizen else None
        # Handle case where assignee might be None
        context["can_reveal_sensitive_data"] = can_reveal_in_dashboard(user)
        context["can_reveal_content"] = context["content_hidden"] and can_reveal_in_dashboard(user)
        context["reveal_minutes"] = REVEAL_MINUTES
        context["confidential"] = (
            self.obj.assignee and self.obj.assignee.id != user.id and citizen_type == CONFIDENTIAL_CHOICE
        )
        # No "head member" check anymore: issues go to committee accounts (CCGP -> CLGP ->
        # national), department heads are not used by the routing.
        return context


class EditIssueView(IssueMixin, LoginRequiredAndAJAXRequestMixin, generic.View):
    """Edit issue (assign/reassign). Permissions: GRM Manager or PIU staff."""

    def post(self, request, *args, **kwargs):
        assignee = int(request.POST.get("assignee"))
        worker = get_object_or_404(GovernmentWorker, user=assignee)
        self.obj.assignee = worker.user
        self.obj.save()

        # Send assignment notification
        try:
            send_issue_notification(self.obj, 'assigned')
        except Exception as e:
            # Log error but don't fail the assignment
            import logging

            logger = logging.getLogger(__name__)
            logger.error(f"Failed to send assignment notification for issue {self.obj.id}: {str(e)}")

        msg = _("The issue was successfully edited.")
        messages.add_message(self.request, messages.SUCCESS, msg, extra_tags="success")
        context = {
            "msg": render(self.request, "common/messages.html").content.decode("utf-8"),
            **assignee_worker_admin_context(self.obj.assignee),
        }
        return JsonResponse(context, safe=False)


class AddCommentToIssueView(IssueMixin, LoginRequiredAndAJAXRequestMixin, generic.View):
    """Add comment to an issue. Permissions: GRM Manager or PIU staff."""

    def post(self, request, *args, **kwargs):
        user = request.user

        comment = request.POST.get("comment").strip()[:TEXTAREA_MAX_LENGTH]
        if comment:
            Comment.objects.create(user=user, comment=comment, issue=self.obj)

            # Update last_activity for comment creation
            user.update_last_activity()

            msg = _("The comment was sent successfully.")
            messages.add_message(self.request, messages.SUCCESS, msg, extra_tags="success")
        else:
            msg = EMPTY_COMMENT_ERROR_MESSAGE
            messages.add_message(self.request, messages.ERROR, msg, extra_tags="danger")
        context = {"msg": render(self.request, "common/messages.html").content.decode("utf-8")}
        return JsonResponse(context, safe=False)


class IssueCommentListView(
    IssueMixin,
    IssueCommentsContextMixin,
    LoginRequiredAndAJAXRequestMixin,
    generic.ListView,
):
    """List comments for an issue. Permissions: GRM Manager or PIU staff."""

    template_name = "grm/issue_comments.html"
    context_object_name = "comments"

    def get_queryset(self):
        return self.obj.comments.select_related("user")


class IssueStatusButtonsTemplateView(IssueMixin, LoginRequiredAndAJAXRequestMixin, generic.TemplateView):
    """Show issue status buttons. Permissions: GRM Manager or PIU staff."""

    template_name = "grm/issue_status_buttons.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["status"] = self.obj.status
        context["is_overdue"] = self.obj.is_overdue
        context["processing_deadline"] = self.obj.processing_deadline

        return context


class IssueEscalateButtonsTemplateView(IssueMixin, LoginRequiredAndAJAXRequestMixin, generic.TemplateView):
    """Show issue escalate buttons. Permissions: GRM Manager or PIU staff."""

    template_name = "grm/issue_escalate_buttons.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if not can_be_escalated(self.obj):
            context["non_scalable"] = True
            context["non_descalable"] = True
            return context

        context["non_scalable"] = not self.obj.get_assignee_to_escalate()
        context["non_descalable"] = not self.obj.get_assignee_to_de_escalate()
        return context


class SubmitIssueOpenStatusView(IssueMixin, LoginRequiredAndAJAXRequestMixin, generic.View):
    """Change issue status to open. Permissions: GRM Manager or PIU staff."""

    def check_permissions(self):
        """Override to add status validation."""
        super().check_permissions()
        status = self.obj.status
        if status.open_status or not status.initial_status or status.rejected_status:
            raise PermissionDenied

    def post(self, request, *args, **kwargs):
        self.obj.research_result = ""
        self.obj.reject_reason = ""
        self.obj.status = IssueStatus.objects.get(open_status=True)
        self.obj.save()

        # Update last_activity for status change
        request.user.update_last_activity()

        # Send status change notification
        try:
            send_issue_notification(self.obj, 'status_changed')
        except Exception as e:
            # Log error but don't fail the status change
            import logging

            logger = logging.getLogger(__name__)
            logger.error(f"Failed to send status change notification for issue {self.obj.id}: {str(e)}")

        msg = _("The issue status was successfully updated.")
        messages.add_message(self.request, messages.SUCCESS, msg, extra_tags="success")
        context = {"msg": render(self.request, "common/messages.html").content.decode("utf-8")}
        return JsonResponse(context, safe=False)


class SubmitIssueResearchResultFormView(
    LoginRequiredAndAJAXRequestMixin,
    ModalFormMixin,
    IssueFormMixin,
):
    """
    Submit resolution for an issue.

    Permissions: GRM Manager or PIU staff (via IssueMixin)
    Additional check: Issue status must be open (not final_status)
    """

    form_class = IssueResearchResultForm
    id_form = "research_result_form"
    title = _("Please enter the resolution reached for this issue")
    submit_button = _("Save")

    def check_permissions(self):
        """Override to add status validation."""
        super().check_permissions()
        status = self.obj.status
        if status.final_status or not status.open_status:
            raise PermissionDenied

    def form_valid(self, form):
        data = form.cleaned_data
        self.obj.research_result = data["research_result"]
        self.obj.reject_reason = ""
        self.obj.status = IssueStatus.objects.get(final_status=True)
        self.obj.save()

        Comment.objects.create(user=self.request.user, comment=_("The complaint has been resolved"), issue=self.obj)

        # Update last_activity for status change
        self.request.user.update_last_activity()

        # Send status change notification (resolved)
        try:
            send_issue_notification(self.obj, 'status_changed')
        except Exception as e:
            # Log error but don't fail the status change
            import logging

            logger = logging.getLogger(__name__)
            logger.error(f"Failed to send status change notification for issue {self.obj.id}: {str(e)}")

        msg = _("The issue status was successfully updated.")
        messages.add_message(self.request, messages.SUCCESS, msg, extra_tags="success")

        context = {"msg": render(self.request, "common/messages.html").content.decode("utf-8")}
        return JsonResponse(context, safe=False)


class SubmitIssueRejectReasonFormView(
    LoginRequiredAndAJAXRequestMixin,
    ModalFormMixin,
    IssueFormMixin,
):
    form_class = IssueRejectReasonForm
    id_form = "reject_reason_form"
    title = _("Enter the reason for rejecting this issue")
    submit_button = _("Save")

    def check_permissions(self):
        """Override to add status validation."""
        super().check_permissions()
        status = self.obj.status
        if status.rejected_status or not status.initial_status:
            raise PermissionDenied

    def form_valid(self, form):
        data = form.cleaned_data
        self.obj.reject_reason = data["reject_reason"]
        self.obj.research_result = ""
        self.obj.status = IssueStatus.objects.get(rejected_status=True)
        self.obj.save()

        Comment.objects.create(user=self.request.user, comment=_("The complaint has been rejected"), issue=self.obj)

        # Update last_activity for status change
        self.request.user.update_last_activity()

        # Send status change notification (rejected)
        try:
            send_issue_notification(self.obj, 'status_changed')
        except Exception as e:
            # Log error but don't fail the status change
            import logging

            logger = logging.getLogger(__name__)
            logger.error(f"Failed to send status change notification for issue {self.obj.id}: {str(e)}")

        msg = _("The issue status was successfully updated.")
        messages.add_message(self.request, messages.SUCCESS, msg, extra_tags="success")

        context = {"msg": render(self.request, "common/messages.html").content.decode("utf-8")}
        return JsonResponse(context, safe=False)


class GetChoicesForOptionView(LoginRequiredAndAJAXRequestMixin, generic.View):
    def get(self, request, *args, **kwargs):
        model_class = request.GET.get("model_class")
        parent_id = int(request.GET.get("parent_id"))
        data = get_issue_select_options_choices(model_class, parent_id)
        return render(self.request, "common/options.html", {"values": data})


class GetChoicesForNextAdministrativeLevelView(LoginRequiredAndAJAXRequestMixin, generic.View):
    """
    Get choices for next administrative level (children of a region).

    Optional: Filter by GovernmentWorker's allowed regions.
    """

    def get(self, request, *args, **kwargs):
        region = get_object_or_404(AdministrativeRegion, id=request.GET.get("parent_id"))
        exclude_lower_level = request.GET.get("exclude_lower_level", None)
        government_worker_id = request.GET.get("government_worker", None)

        children = region.children.all()

        # Filter by GovernmentWorker's administrative region family if provided
        if government_worker_id:
            try:
                worker = GovernmentWorker.objects.get(id=government_worker_id)
                if worker.administrative_region:
                    # Get allowed region IDs (worker's region, its ancestors and descendants)
                    ancestors = region.get_full_hierarchy_ids()
                    descendants = worker.administrative_region.get_descendant_ids()
                    allowed_region_ids = ancestors + descendants
                    # Filter children to only those in the allowed regions
                    children = children.filter(id__in=allowed_region_ids)
            except GovernmentWorker.DoesNotExist:
                pass

        data = list(children.values("id", "name", "administrative_level__name"))

        if children and exclude_lower_level and not children[0].children.exists():
            data = []

        return JsonResponse(data, safe=False)


class GetAncestorAdministrativeLevelsView(LoginRequiredAndAJAXRequestMixin, generic.View):
    """
    View that returns the ancestor administrative levels for a given region.

    - Requires the request to be authenticated and AJAX (via LoginRequiredAndAJAXRequestMixin).
    - Accepts a GET parameter `region_id` identifying the region.
    - Looks up the region and retrieves its full hierarchy of IDs using
      `get_full_hierarchy_ids()`.
    - Excludes the root region from the result (by slicing [1:]).
    - Responds with a JSON array of ancestor IDs.
    """

    def get(self, request, *args, **kwargs):
        region_id = request.GET.get("region_id")
        ancestors = []
        if region_id:
            region = get_object_or_404(AdministrativeRegion, id=region_id)
            ancestors = region.get_full_hierarchy_ids()[1:]
        return JsonResponse(ancestors, safe=False)


class GetSensitiveIssueDataView(LoginRequiredAndAJAXRequestMixin, generic.View):
    """
    Reveal the complainant's name and contact on the dashboard.

    Permissions: superusers and the national committee account only, on any issue, after
    re-entering their password (other dashboard accounts never see them).
    """

    def dispatch(self, request, *args, **kwargs):
        if not can_reveal_in_dashboard(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        context = {
            "data": None,
        }

        if self.request.user.check_password(request.POST.get("password")):
            issue = Issue.objects.select_related("citizen").filter(id=request.POST.get("id")).first()
            if not issue:
                raise Http404

            context["data"] = {
                "citizen": get_citizen_name(issue) or None,
                "contact": get_contact_information(issue) or None,
            }
            log_sensitive_access(request, issue, SensitiveDataAccess.COMPLAINANT)

        else:
            msg = _("The password was not correct, we could not proceed with action.")
            messages.add_message(self.request, messages.ERROR, msg, extra_tags="danger")
            context["msg"] = render(self.request, "common/messages.html").content.decode("utf-8")

        return JsonResponse(context, safe=False)


class RevealSensitiveIssueContentView(IssueMixin, LoginRequiredAndAJAXRequestMixin, generic.View):
    """
    Reveal the content of a sensitive issue on the dashboard for REVEAL_MINUTES, after the
    password is re-entered. Superusers and the national committee only; every reveal is logged.
    """

    def check_permissions(self):
        super().check_permissions()
        if not self.obj.is_sensitive or not can_reveal_in_dashboard(self.request.user):
            raise PermissionDenied

    def post(self, request, *args, **kwargs):
        if not request.user.check_password(request.POST.get("password", "")):
            msg = _("The password was not correct, we could not proceed with action.")
            messages.add_message(request, messages.ERROR, msg, extra_tags="danger")
            return JsonResponse(
                {"success": False, "msg": render(request, "common/messages.html").content.decode("utf-8")}
            )
        grant_content_reveal(request, self.obj)
        log_sensitive_access(request, self.obj, SensitiveDataAccess.CONTENT)
        return JsonResponse({"success": True})


class EscalateIssueView(IssueMixin, LoginRequiredAndAJAXRequestMixin, generic.View):
    """
    Escalate the issue. Permissions: GRM Manager or PIU staff.
    """

    def post(self, request, *args, **kwargs):
        if not can_be_escalated(self.obj):
            msg = _("This issue is closed; it cannot be escalated.")
            messages.add_message(self.request, messages.ERROR, msg, extra_tags="danger")
            context = {
                "msg": render(self.request, "common/messages.html").content.decode("utf-8"),
                "assignee": None,
                "access_denied": not user_can_access_issue(self.request.user, self.obj),
                **assignee_worker_admin_context(self.obj.assignee),
            }
            return JsonResponse(context, safe=False)

        assignee = escalate_issue(self.obj, user=request.user)

        if assignee:
            msg = _("The issue was successfully escalated.")
            messages.add_message(self.request, messages.SUCCESS, msg, extra_tags="success")
        else:
            msg = _("There are no users to escalate the issue.")
            messages.add_message(self.request, messages.ERROR, msg, extra_tags="danger")

        context = {
            "msg": render(self.request, "common/messages.html").content.decode("utf-8"),
            "assignee": {"id": assignee.id, "text": assignee.get_full_name()} if assignee else None,
            "access_denied": not user_can_access_issue(self.request.user, self.obj),
            **assignee_worker_admin_context(self.obj.assignee),
        }

        return JsonResponse(context, safe=False)


class DeEscalateIssueView(IssueMixin, LoginRequiredAndAJAXRequestMixin, generic.View):
    """
    De-escalate the issue. Permissions: GRM Manager or PIU staff.
    """

    def post(self, request, *args, **kwargs):
        if not can_be_escalated(self.obj):
            msg = _("This issue is closed; it cannot be de-escalated.")
            messages.add_message(self.request, messages.ERROR, msg, extra_tags="danger")
            context = {
                "msg": render(self.request, "common/messages.html").content.decode("utf-8"),
                "assignee": None,
                "access_denied": not user_can_access_issue(self.request.user, self.obj),
                **assignee_worker_admin_context(self.obj.assignee),
            }
            return JsonResponse(context, safe=False)

        assignee = de_escalate_issue(self.obj, user=request.user)

        if assignee:
            msg = _("The issue was successfully de-escalated.")
            messages.add_message(self.request, messages.SUCCESS, msg, extra_tags="success")
        else:
            msg = _("There are no users to de-escalate the issue.")
            messages.add_message(self.request, messages.ERROR, msg, extra_tags="danger")

        context = {
            "msg": render(self.request, "common/messages.html").content.decode("utf-8"),
            "assignee": {"id": assignee.id, "text": assignee.get_full_name()} if assignee else None,
            "access_denied": not user_can_access_issue(self.request.user, self.obj),
            **assignee_worker_admin_context(self.obj.assignee),
        }

        return JsonResponse(context, safe=False)


class GetRegionChoicesForSelect2View(LoginRequiredAndAJAXRequestMixin, generic.View):
    def get(self, request, *args, **kwargs):
        query = request.GET.get('q')
        selected_id = request.GET.get('id')
        base_regions = request.GET.get('base_regions')
        with_issues = request.GET.get('with_issues')

        qs = AdministrativeRegion.objects.all().select_related('administrative_level')

        if selected_id:
            qs = qs.filter(id=selected_id)
        elif query:
            qs = qs.filter(hierarchical_name__icontains=query)

        if base_regions:
            qs = qs.exclude(children__isnull=False)

        if with_issues:
            qs = qs.exclude(issues__isnull=True)

        results = [{'id': item.id, 'text': str(item)} for item in qs[:10]]
        return JsonResponse(results, safe=False)
