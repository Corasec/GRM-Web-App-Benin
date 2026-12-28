from datetime import timezone as dt_timezone

from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from rest_framework.exceptions import MethodNotAllowed

from authentication.serializers import UserBasicSerializer
from grm.constants import (
    ALERT_CHOICE,
    ANONYMOUS_CHOICE,
    CONTACT_INFO_EMAIL_ERROR_MESSAGE,
    CONTACT_INFO_NO_EMAIL_ERROR_MESSAGE,
    CONTACT_MEDIUM_ERROR_MESSAGE,
    EMAIL_CHOICE,
    ESCALATION_CLOSED_ISSUE_MESSAGE,
    ESCALATION_NO_HIGHER_COMMITTEE_MESSAGE,
    ESCALATION_NOT_ACCEPTED_MESSAGE,
    ESCALATION_REASON_REQUIRED_MESSAGE,
    ISSUE_CLOSED_ERROR_MESSAGE,
    ISSUE_STATUS_STEP_ERROR_MESSAGE,
    TRACKING_CODE_ALREADY_USED_MESSAGE,
    ISSUE_UPDATE_APPEAL_STATUS_ERROR_MESSAGE,
    ISSUE_UPDATE_ESCALATE_ERROR_MESSAGE,
    ISSUE_UPDATE_RATING_ERROR_MESSAGE,
    ISSUE_UPDATE_STATUS_ERROR_MESSAGE,
)
from grm.utils import email_is_valid
from issues.deadlines import processing_deadline
from issues.training import region_allowed_for
from issues.confidentiality import (
    ANONYMIZED_VALUE,
    can_see_complainant_in_app,
    get_citizen_name,
    get_contact_information,
)
from issues.escalation import can_be_escalated, status_step_allowed
from issues.attachment_access import signed_attachment_url
from issues.models import (
    AdministrativeRegion,
    Citizen,
    CitizenAgeGroup,
    CitizenGroup,
    Comment,
    Component,
    Issue,
    IssueAttachment,
    IssueCategory,
    IssueDepartment,
    IssueDepartmentAdministrativeLevel,
    IssueStatus,
    IssueSubType,
    IssueType,
    SubComponent,
    SubProjectGroup,
)


class AdministrativeRegionBasicSerializer(serializers.ModelSerializer):
    """
    Basic serializer for AdministrativeRegion objects.
    Provides read-only representation of administrative region information.

    Displays the administrative region with custom field names as required.
    """

    administrative_id = serializers.CharField(source='id', read_only=True)
    name = serializers.CharField(read_only=True)

    class Meta:
        model = AdministrativeRegion
        fields = ['administrative_id', 'name', 'created_date', 'updated_date']
        read_only_fields = ['administrative_id', 'name', 'created_date', 'updated_date']


class IssueCategoryBasicSerializer(serializers.ModelSerializer):
    """
    Basic serializer for IssueCategory objects.
    """

    class Meta:
        model = IssueCategory
        fields = ['id', 'name', 'created_date', 'updated_date']


class ComponentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Component
        fields = ['id', 'name', 'description', 'created_date', 'updated_date']


class SubComponentSerializer(serializers.ModelSerializer):
    parent = ComponentSerializer(read_only=True)

    class Meta:
        model = SubComponent
        fields = ['id', 'name', 'description', 'parent', 'created_date', 'updated_date']


class SubProjectGroupSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubProjectGroup
        fields = ['id', 'name', 'created_date', 'updated_date']


class IssueTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = IssueType
        fields = ['id', 'name', 'created_date', 'updated_date']


class IssueSubTypeSerializer(serializers.ModelSerializer):
    parent = IssueTypeSerializer(read_only=True)

    class Meta:
        model = IssueSubType
        fields = ['id', 'name', 'parent', 'created_date', 'updated_date']


class CitizenAgeGroupSerializer(serializers.ModelSerializer):
    class Meta:
        model = CitizenAgeGroup
        fields = ['id', 'name', 'created_date', 'updated_date']


class CitizenGroupSerializer(serializers.ModelSerializer):
    class Meta:
        model = CitizenGroup
        fields = ['id', 'name', 'type', 'created_date', 'updated_date']


class IssueStatusSerializer(serializers.ModelSerializer):
    class Meta:
        model = IssueStatus
        fields = [
            'id',
            'name',
            'final_status',
            'initial_status',
            'rejected_status',
            'open_status',
            'created_date',
            'updated_date',
        ]


class IssueSerializer(serializers.ModelSerializer):
    """
    Serializer for the Issue model.

    This serializer provides a complete representation of the issue with nested
    user information for assignee and reporter fields, and properly formatted
    datetime fields.

    Read-only fields:
        - id: Primary key, automatically generated
        - intake_date: Automatically set on creation, formatted as ISO string
        - assignee: Nested User object
        - reporter: Nested User object
        - status: Nested IssueStatus object
        - description: Brief text describing the issue
    """

    description = serializers.CharField(read_only=True)
    research_result = serializers.CharField(read_only=True)
    rating = serializers.IntegerField(read_only=True)
    intake_date = serializers.SerializerMethodField()
    # Date (YYYY-MM-DD) after which the issue is escalated automatically; null: closed or no deadline.
    # The mobile app plans its "deadline approaching" reminders with it, even offline.
    deadline = serializers.SerializerMethodField()
    assignee = UserBasicSerializer(read_only=True)
    reporter = UserBasicSerializer(read_only=True)
    administrative_region = AdministrativeRegionBasicSerializer(read_only=True)
    status = IssueStatusSerializer(read_only=True)
    category = IssueCategoryBasicSerializer(read_only=True)
    issue_type = IssueTypeSerializer(
        read_only=True,
    )

    def to_representation(self, instance):
        """
        Add the complainant (citizen) and the contact. The committee in charge and the reporter see
        the real name and contact; anybody else gets "*".
        """
        data = super().to_representation(instance)
        request = self.context.get('request')
        visible = can_see_complainant_in_app(getattr(request, 'user', None), instance)
        citizen = instance.citizen
        data['citizen'] = (
            {
                'id': citizen.id,
                'name': get_citizen_name(instance) if visible else ANONYMIZED_VALUE,
                'type': citizen.type,
                'gender': citizen.gender,
                'age_group': citizen.age_group_id,
                'group': citizen.group_id,
                'group_2': citizen.group_2_id,
            }
            if citizen
            else None
        )
        contact = get_contact_information(instance) if visible else ''
        data['contact_information'] = contact if contact else (ANONYMIZED_VALUE if instance.contact_information else '')
        return data

    def get_deadline(self, obj):
        deadline = processing_deadline(obj)
        return deadline.isoformat() if deadline else None

    def get_intake_date(self, obj):
        dt = getattr(obj, 'intake_date', None)
        if not dt:
            return None
        # Ensure UTC ISO8601 with Z suffix regardless of current timezone settings
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, timezone=dt_timezone.utc)
        else:
            dt = dt.astimezone(dt_timezone.utc)
        return dt.isoformat().replace('+00:00', 'Z')

    class Meta:
        model = Issue
        fields = [
            'id',
            'description',
            'appeal_reason',
            'appeal_status',
            'escalate_flag',
            'escalation_reason',
            'rating',
            'reject_flag',
            'reject_reason',
            'research_result',
            'tracking_code',
            'intake_date',
            'administrative_region',
            'reporter',
            'assignee',
            'status',
            'category',
            'issue_type',
            'created_date',
            'updated_date',
            'contact_medium',
            'contact_method',
            'deadline',
            'location_description',
        ]
        read_only_fields = [
            'id',
            'intake_date',
            'location_description',
            'reporter',
            'assignee',
            'administrative_region',
            'created_date',
            'updated_date',
        ]


class DepartmentAdministrativeLevelSerializer(serializers.ModelSerializer):
    """
    Serializer for IssueDepartmentAdministrativeLevel model.

    This serializer extracts and formats the department and administrative level
    information for use in IssueCategory serialization.
    """

    name = serializers.CharField(source='department.name', read_only=True)
    id = serializers.IntegerField(source='department.id', read_only=True)
    administrative_level = serializers.CharField(source='administrative_level.name', read_only=True)

    class Meta:
        model = IssueDepartmentAdministrativeLevel
        fields = ['name', 'id', 'administrative_level', 'created_date', 'updated_date']


class IssueDepartmentSerializer(serializers.ModelSerializer):
    """
    Serializer for IssueDepartment objects.
    Provides complete representation of department information.
    """

    class Meta:
        model = IssueDepartment
        fields = ['id', 'name', 'head', 'created_date', 'updated_date']
        read_only_fields = ['id', 'name', 'head', 'created_date', 'updated_date']


class IssueCategorySerializer(serializers.ModelSerializer):
    """
    Serializer for IssueCategory model with custom department serialization.

    This serializer provides detailed information about issue categories including
    their assigned departments with administrative levels, and adds convenience
    fields 'label' and 'value' for frontend usage.
    """

    # Custom serialization for department fields
    assigned_department = DepartmentAdministrativeLevelSerializer(read_only=True)
    assigned_appeal_department = DepartmentAdministrativeLevelSerializer(read_only=True)
    assigned_escalation_department = DepartmentAdministrativeLevelSerializer(read_only=True)

    # Additional convenience fields
    label = serializers.CharField(source='name', read_only=True)
    value = serializers.IntegerField(source='id', read_only=True)
    parent_id = serializers.IntegerField(source='parent.id', read_only=True, allow_null=True)

    class Meta:
        model = IssueCategory
        fields = [
            'id',
            'name',
            'abbreviation',
            'assigned_department',
            'assigned_appeal_department',
            'assigned_escalation_department',
            'parent_id',
            'confidentiality_level',
            'redirection_protocol',
            'label',
            'value',
            'created_date',
            'updated_date',
        ]
        read_only_fields = ['id', 'created_date', 'updated_date']


class AdministrativeRegionSerializer(serializers.ModelSerializer):
    """
    Serializer for AdministrativeRegion model.
    """

    class Meta:
        model = AdministrativeRegion
        fields = ['id', 'name', 'hierarchical_name', 'administrative_level', 'parent', 'created_date', 'updated_date']


class CitizenSerializer(serializers.ModelSerializer):
    class Meta:
        model = Citizen
        fields = '__all__'
        # The complainant may stay anonymous: the name is optional
        extra_kwargs = {'name': {'required': False, 'allow_blank': True}}


class IssueDetailSerializer(serializers.ModelSerializer):
    """
    Serializer for detailed Issue representation.
    Includes nested serializers for related objects.
    """

    status = IssueStatusSerializer(read_only=True)
    category = IssueCategorySerializer(read_only=True)
    issue_type = IssueTypeSerializer(read_only=True)
    administrative_region = AdministrativeRegionSerializer(read_only=True)

    class Meta:
        model = Issue
        fields = [
            'id',
            'intake_date',
            'status',
            'appeal_status',
            'category',
            'issue_type',
            'administrative_region',
            'created_date',
            'updated_date',
        ]


class IssueCreateSerializer(serializers.ModelSerializer):
    category = serializers.IntegerField(required=True)
    issue_type = serializers.IntegerField(required=True)
    issue_sub_type = serializers.IntegerField(required=True)
    citizen = CitizenSerializer(required=False)
    administrative_region = serializers.PrimaryKeyRelatedField(
        queryset=AdministrativeRegion.objects.all(), required=True
    )

    class Meta:
        model = Issue
        fields = [
            'description',
            'category',
            'issue_type',
            'issue_sub_type',
            'contact_medium',
            'contact_method',
            'contact_information',
            'tracking_code',
            'intake_date',
            'ongoing_issue',
            'location_description',
            'status',
            'administrative_region',
            'component',
            'sub_component',
            'citizen',
            'reporter',
            'assignee',
        ]
        extra_kwargs = {
            # Not given by the app (contact step skipped, or field left out when empty): the citizen is
            # not contacted directly, the contact is empty. Refusing them blocked the phone for good.
            "contact_medium": {"required": False, "allow_null": True, "allow_blank": False},
            "contact_information": {"required": False, "allow_null": True, "allow_blank": True},
            # Only the categorisation is mandatory (COSO process): the description is optional
            "description": {"required": False, "allow_null": True, "allow_blank": True},
            # The app lets the date be skipped: received today (same default as the model)
            "intake_date": {"required": False, "allow_null": True},
            "ongoing_issue": {"required": False, "default": False},
        }

    def create(self, validated_data):
        citizen_data = validated_data.pop('citizen', None) or {}
        citizen = Citizen(
            name=citizen_data.get('name') or '',
            age_group=citizen_data.get('age_group'),
            type=citizen_data.get('type'),
            gender=citizen_data.get('gender') or None,
            group=citizen_data.get('group'),
            group_2=citizen_data.get('group_2'),
        )
        citizen.save()
        category_data = validated_data.pop('category')
        issue_type_data = validated_data.pop('issue_type')
        issue_sub_type_data = validated_data.pop('issue_sub_type')

        # A new issue without status starts in the initial status (to be accepted or rejected)
        if not validated_data.get('status'):
            validated_data['status'] = IssueStatus.objects.filter(initial_status=True).first()

        issue = Issue(
            citizen_id=citizen.id,
            category_id=category_data,
            issue_type_id=issue_type_data,
            issue_sub_type_id=issue_sub_type_data,
            confirmed=True,
            **validated_data
        )
        issue.save()
        issue.anonymize_issue_data()
        # anonymize_issue_data() replaces the contact by "*" on the instance: persist it right away,
        # the clear contact must never stay in the issue table.
        issue.save(update_fields=["contact_information"])
        return issue

    def validate_tracking_code(self, value):
        """The tracking code identifies the complaint for the complainant: it must be unique."""
        if value and Issue.objects.filter(tracking_code=value).exists():
            raise serializers.ValidationError(TRACKING_CODE_ALREADY_USED_MESSAGE)
        return value

    def validate(self, data):
        """
        Performs object-level validation for cross-field dependencies.
        """
        if not data.get('intake_date'):
            data['intake_date'] = timezone.now()
        if not data.get('contact_medium'):
            data['contact_medium'] = ANONYMOUS_CHOICE
        contact_medium = data.get('contact_medium')
        contact_method = data.get('contact_method')
        contact_information = data.get('contact_information')

        if contact_medium == ALERT_CHOICE and not contact_method:
            raise serializers.ValidationError({"contact_method": CONTACT_MEDIUM_ERROR_MESSAGE})

        elif contact_method == EMAIL_CHOICE and not email_is_valid(contact_information):
            raise serializers.ValidationError({"contact_information": CONTACT_INFO_EMAIL_ERROR_MESSAGE})

        elif contact_method != EMAIL_CHOICE and email_is_valid(contact_information):
            raise serializers.ValidationError({"contact_information": CONTACT_INFO_NO_EMAIL_ERROR_MESSAGE})

        # Training area: real and training issues never mix (see issues/training.py)
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and not region_allowed_for(user, data.get("administrative_region")):
            raise serializers.ValidationError(
                {"administrative_region": _("This location cannot be used with this account (training area).")}
            )
        return data


class IssueUpdateSerializer(serializers.ModelSerializer):
    """
    Serializer for updating specific fields of an Issue.

    Includes role-based field restrictions:
    - Only assignees can edit 'status' and 'appeal_status'
    - Only reporters can edit 'rating'
    - Both can edit other fields if user is both reporter and assignee
    """

    class Meta:
        model = Issue
        fields = [
            'appeal_reason',
            'appeal_status',
            'escalate_flag',
            'escalation_reason',
            'rating',
            'reject_flag',
            'reject_reason',
            'research_result',
            'status',
        ]

    def __init__(self, *args, **kwargs):
        self.request = kwargs.pop('context', {}).get('request')
        super().__init__(*args, **kwargs)

    def validate(self, attrs):
        """Validate role-based field restrictions."""
        if not self.request or not hasattr(self.request, 'user'):
            return attrs

        user = self.request.user
        issue = self.instance

        if not issue:
            return attrs

        # Check escalate_flag field restriction
        if 'escalate_flag' in attrs and user.id != getattr(issue, "assignee_id", None):
            raise MethodNotAllowed(method='PATCH', detail=ISSUE_UPDATE_ESCALATE_ERROR_MESSAGE)

        # A resolved or rejected issue is closed: only the reporter's rating can still be given.
        if not can_be_escalated(issue) and set(attrs) - {'rating'}:
            raise serializers.ValidationError(ISSUE_CLOSED_ERROR_MESSAGE)

        # Same steps as on the dashboard: accepted or rejected while received, resolved once accepted
        new_status = attrs.get('status')
        if new_status is not None and issue.status is not None and new_status.pk != issue.status_id:
            if not status_step_allowed(issue.status, new_status):
                raise serializers.ValidationError({"status": ISSUE_STATUS_STEP_ERROR_MESSAGE})

        # Escalation requested by the committee: it is executed right away by the view
        # (the committee loses the issue), so check it can actually happen.
        if attrs.get('escalate_flag') is True and not issue.escalate_flag:
            # Accepting the issue proves the committee took it in charge: escalation comes after
            if issue.status and issue.status.initial_status:
                raise serializers.ValidationError({"escalate_flag": ESCALATION_NOT_ACCEPTED_MESSAGE})
            if not (attrs.get('escalation_reason') or '').strip():
                raise serializers.ValidationError({"escalation_reason": ESCALATION_REASON_REQUIRED_MESSAGE})
            if not can_be_escalated(issue):
                raise serializers.ValidationError({"escalate_flag": ESCALATION_CLOSED_ISSUE_MESSAGE})
            if issue.get_assignee_to_escalate() is None:
                raise serializers.ValidationError({"escalate_flag": ESCALATION_NO_HIGHER_COMMITTEE_MESSAGE})

        # Check status field restriction
        if 'status' in attrs and user.id != getattr(issue, "assignee_id", None):
            raise MethodNotAllowed(method='PATCH', detail=ISSUE_UPDATE_STATUS_ERROR_MESSAGE)

        # Check appeal_status field restriction
        if 'appeal_status' in attrs and user.id != getattr(issue, "assignee_id", None):
            raise MethodNotAllowed(method='PATCH', detail=ISSUE_UPDATE_APPEAL_STATUS_ERROR_MESSAGE)

        # Check rating field restriction
        if 'rating' in attrs and user.id != issue.reporter.id:
            raise MethodNotAllowed(method='PATCH', detail=ISSUE_UPDATE_RATING_ERROR_MESSAGE)

        # appeal_status validations
        if 'appeal_status' in attrs:
            new_appeal_status = attrs['appeal_status']
            if new_appeal_status is False:
                raise serializers.ValidationError({"appeal_status": "It can only be changed from False to True."})
            if new_appeal_status is True and issue.appeal_status is True:
                raise serializers.ValidationError({"appeal_status": "It already has the value True."})

        # Get the new status (or the current one if it wasn't sent in the request)
        new_status = attrs.get('status', issue.status)
        is_final_status = getattr(new_status, 'final_status', False)
        is_rejected_status = getattr(new_status, 'rejected_status', False)

        # It retrieves the values sent in the request
        req_research = attrs.get('research_result')
        req_reject_reason = attrs.get('reject_reason')
        is_reject_flag = attrs.get('reject_flag', issue.reject_flag)

        # research_result and reject_reason restrictions
        if req_research and req_reject_reason:
            raise serializers.ValidationError(
                "You cannot send a value to research_result and reject_reason at the same time."
            )

        if req_research and not is_final_status:
            raise serializers.ValidationError(
                {"research_result": "You can only send research_result if the new status is final (final_status=True)."}
            )

        if req_reject_reason and is_reject_flag and not is_rejected_status:
            raise serializers.ValidationError(
                {
                    "reject_reason": "You can only send reject_reason with reject_flag set to True if the new status is final (final_status=True)."
                }
            )

        # Field cleaning according to condition
        # If reject_flag is True, we clear research_result
        if is_reject_flag:
            attrs['research_result'] = None

        # If the status is not rejected, we clear reject_reason and reject_flag.
        if new_status and not is_rejected_status:
            attrs['reject_reason'] = None
            attrs['reject_flag'] = False

        return attrs


class CommentSerializer(serializers.ModelSerializer):
    """
    Serializer for Comment objects.
    Provides read-only representation of user information.
    """

    user = UserBasicSerializer(read_only=True)

    class Meta:
        model = Comment
        fields = [
            'id',
            'comment',
            'user',
            'issue',
            'due_date',
            'created_date',
            'updated_date',
            'client_id',
        ]


class CommentCreateSerializer(serializers.ModelSerializer):
    """
    Serializer for creating Comment objects.

    This serializer is used specifically for comment creation and only
    includes the comment text field. The issue and user are set automatically
    in the view.
    """

    client_id = serializers.CharField(max_length=64, required=False, allow_blank=True)
    created_date = serializers.DateTimeField(required=False)

    class Meta:
        model = Comment
        # client_id: identifier of the step on the phone; created_date: when it was entered there
        fields = ['comment', 'client_id', 'created_date']

    def validate_client_id(self, value):
        return value.strip() or None


class IssueAttachmentSerializer(serializers.ModelSerializer):
    """
    Serializer for the IssueAttachment model, following the project's conventions.

    This serializer provides a representation of the attachment, including a read-only
    'url' field derived from the file field.

    Read-only fields:
        - id: Primary key
        - url: The URL of the uploaded file
        - uploaded_by: Nested User object (assuming a UserBasicSerializer is available)
        - created_date: Datetime field, automatically set on creation
        - updated_date: Datetime field, automatically set on edit
    """

    issue = IssueSerializer(read_only=True)
    url = serializers.CharField(source='file.url', read_only=True)
    uploaded_by = UserBasicSerializer(read_only=True)

    class Meta:
        model = IssueAttachment
        fields = [
            'id',
            'url',
            'issue',
            'file',
            'description',
            'uploaded_by',
            'created_date',
            'updated_date',
            'deleted_date',
            'comment',
            'step_client_id',
            'before_step_links',
        ]
        read_only_fields = [
            'id',
            'url',
            'uploaded_by',
            'created_date',
            'updated_date',
            'deleted_date',
            'comment',
            'before_step_links',
        ]

    def to_representation(self, instance):
        # The file is reached through a signed link (direct /media/attachments/ access is closed);
        # "file" keeps its name as last segment, as the mobile app expects.
        data = super().to_representation(instance)
        link = signed_attachment_url(instance, self.context.get("request"))
        data["file"] = link
        data["url"] = link
        return data


class IssueAttachmentCreateSerializer(serializers.ModelSerializer):
    """
    Serializer for creating IssueAttachment objects.

    This serializer is used specifically for handling file uploads. The 'uploaded_by'
    field is not included here as it will be set automatically by the view.
    """

    created_date = serializers.DateTimeField(required=False)

    class Meta:
        model = IssueAttachment
        # step_client_id: identifier of the step the file documents; created_date: when it was added
        fields = ['file', 'description', 'step_client_id', 'created_date']
        extra_kwargs = {'description': {'required': False}, 'step_client_id': {'required': False}}
