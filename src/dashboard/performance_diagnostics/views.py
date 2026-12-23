import json
from datetime import timezone as dt_timezone

from django.contrib import messages
from django.db.models import (
    Count,
    DateTimeField,
    FloatField,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
)
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views import generic

from authentication.models import Facilitator, GovernmentWorker, User
from common.utils.openai_connector import AIGRMDiagnosticsAnalyzer
from dashboard.constants import (
    COLOR_DANGER,
    COLOR_PRIMARY,
    COLOR_SECONDARY,
    COLOR_WARNING,
    ICON_ALERT,
    ICON_CHECK,
    LABEL_ACTIVE,
    LABEL_INACTIVE,
    LABEL_LOW_ACTIVITY,
    NOT_APPLICABLE,
    PERIOD_CHOICES,
    STATUS_CRITICAL,
    STATUS_NA,
    WEEKLY_CHOICE,
)
from dashboard.grm.forms import SearchIssueForm
from dashboard.mixins import (
    DataTableMixin,
    PageMixin,
    SupervisionAndAJAXMixin,
    SupervisionPermissionMixin,
)
from dashboard.performance_diagnostics.followup import commune_deadlines, mobile_adoption
from dashboard.models import (
    PerformanceMetrics,
    RegionPerformanceMetrics,
    StatusBottleneckMetrics,
)
from dashboard.services import NotificationService
from dashboard.user_management.constants import (
    CASE_MANAGER_DISPLAY,
    FACILITATOR_DISPLAY,
)
from issues.models import AdministrativeRegion, Issue, IssueCategory, IssueStatus


class PerformanceDiagnosticsView(PageMixin, SupervisionPermissionMixin, generic.TemplateView):
    """
    Main performance diagnostics dashboard view.
    Only accessible by GRM Managers and supervisors.
    """

    template_name = "performance_diagnostics/dashboard.html"
    title = _("Committee follow-up")
    active_level1 = "performance_diagnostics"
    breadcrumb = [
        {"url": "", "title": title},
    ]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Get available categories from confirmed issues
        available_categories = IssueCategory.objects.filter(issues__confirmed=True).distinct().order_by('name')

        context['form'] = SearchIssueForm()
        context['available_categories'] = available_categories
        context['period_choices'] = PERIOD_CHOICES

        return context


class PerformanceMetricsAPIView(SupervisionAndAJAXMixin, generic.View):
    """
    AJAX endpoint to fetch KPI metrics based on filters.
    Returns HTML fragment for HTMX to render.

    This view ONLY retrieves pre-calculated metrics.
    It does not calculate or modify data.
    """

    def get(self, request, *args, **kwargs):
        # Get and validate filters
        period = request.GET.get('period', WEEKLY_CHOICE)
        if period not in dict(PERIOD_CHOICES):
            period = WEEKLY_CHOICE

        region = self._get_region(request.GET.get('administrative_region'))
        category = self._get_category(request.GET.get('category'))

        # Try to get exact metrics (we assume populate has created rows for ancestors)
        metrics_obj = PerformanceMetrics.get_latest(period, region, category)

        # If still no metrics, show error
        if not metrics_obj:
            return render(
                request,
                'performance_diagnostics/no_metrics.html',
                {'error': True, 'message': _('No metrics available for the selected filters.')},
            )

        # Render success with metrics object
        context = {
            'metrics': metrics_obj.to_dict(),
            'user_adoption_status': metrics_obj.get_user_adoption_status(),
            'resolution_status': metrics_obj.get_resolution_status(target=10.0),
            'satisfaction_status': metrics_obj.get_satisfaction_status(target=4.0),
            'last_updated': metrics_obj.calculated_at,
        }

        return render(request, 'performance_diagnostics/kpi_cards.html', context)

    def _get_region(self, region_id):
        """Parse and validate region ID from request"""
        if not region_id:
            return None

        try:
            return AdministrativeRegion.objects.get(id=region_id)
        except (AdministrativeRegion.DoesNotExist, ValueError):
            return None

    def _get_category(self, category_id):
        """Parse and validate category ID from request"""
        if not category_id:
            return None

        try:
            return IssueCategory.objects.get(id=category_id)
        except (IssueCategory.DoesNotExist, ValueError):
            return None


class StatusBottleneckMetricsAPIView(SupervisionAndAJAXMixin, generic.View):
    """
    AJAX endpoint to fetch Status Bottleneck table fragment based on filters.

    This view retrieves pre-calculated StatusBottleneckMetrics snapshots.
    It returns one row per IssueStatus, using the latest snapshot per status
    for the requested (period, region, category) filters.
    """

    def get(self, request, *args, **kwargs):
        period = request.GET.get('period', WEEKLY_CHOICE)
        # validate period against model choices if needed
        valid_periods = {c[0] for c in PERIOD_CHOICES}
        if period not in valid_periods:
            period = WEEKLY_CHOICE

        region = self._get_region(request.GET.get('administrative_region'))
        category = self._get_category(request.GET.get('category'))

        # Subquery: latest StatusBottleneckMetrics row for a given IssueStatus (OuterRef('pk'))
        base_metrics_qs = StatusBottleneckMetrics.objects.filter(period=period, issue_status=OuterRef('pk')).order_by(
            '-calculated_at'
        )

        # explicit null handling for region/category
        if region is None:
            base_metrics_qs = base_metrics_qs.filter(administrative_region__isnull=True)
        else:
            base_metrics_qs = base_metrics_qs.filter(administrative_region=region)

        if category is None:
            base_metrics_qs = base_metrics_qs.filter(category__isnull=True)
        else:
            base_metrics_qs = base_metrics_qs.filter(category=category)

        # Subqueries to pull the desired fields from the latest snapshot per status
        sub_issues_count = Subquery(base_metrics_qs.values('issues_count')[:1], output_field=IntegerField())
        sub_avg_days = Subquery(base_metrics_qs.values('average_time_in_status_days')[:1], output_field=FloatField())
        sub_calculated_at = Subquery(base_metrics_qs.values('calculated_at')[:1], output_field=DateTimeField())

        # Annotate IssueStatus queryset with the latest snapshot values (if any)
        statuses_qs = IssueStatus.objects.order_by('id').annotate(
            snapshot_issues_count=sub_issues_count,
            snapshot_avg_days=sub_avg_days,
            snapshot_calculated_at=sub_calculated_at,
        )

        # Helper to count confirmed issues for terminal statuses (only used when snapshot missing)
        def _count_confirmed_issues_for_status(status_obj):
            qs = Issue.objects.filter(confirmed=True, status=status_obj)
            if region:
                try:
                    descendant_ids = region.get_descendant_ids()
                    qs = qs.filter(administrative_region_id__in=descendant_ids)
                except Exception:
                    qs = qs.filter(administrative_region=region)
            if category:
                qs = qs.filter(category=category)
            return qs.count()

        # Build rows: one per IssueStatus using annotated snapshot fields
        rows = []
        for issue_status in statuses_qs:
            # snapshot fields come from the Subquery; may be None if no snapshot exists
            snap_count = issue_status.snapshot_issues_count
            snap_avg = issue_status.snapshot_avg_days

            if snap_count is not None:
                # We have a snapshot row for this status
                issues_count = int(snap_count) if snap_count is not None else 0
                if issue_status.final_status or issue_status.rejected_status:
                    avg_display = NOT_APPLICABLE
                    perf = STATUS_NA
                else:
                    if issues_count == 0:
                        avg_display = NOT_APPLICABLE
                        perf = STATUS_NA
                    else:
                        avg_val = float(snap_avg or 0.0)
                        avg_display = f"{avg_val:.1f}"
                        perf = issue_status.performance_for_status(avg_val)
                rows.append(
                    {
                        'issue_status': issue_status,
                        'issues_count': issues_count,
                        'average_time_in_status_days': avg_display,
                        'performance': perf,
                    }
                )
            else:
                # No snapshot for this status for the requested filters
                if issue_status.final_status or issue_status.rejected_status:
                    issues_count = _count_confirmed_issues_for_status(issue_status)
                    rows.append(
                        {
                            'issue_status': issue_status,
                            'issues_count': issues_count,
                            'average_time_in_status_days': NOT_APPLICABLE,
                            'performance': STATUS_NA,
                        }
                    )
                else:
                    rows.append(
                        {
                            'issue_status': issue_status,
                            'issues_count': NOT_APPLICABLE,
                            'average_time_in_status_days': NOT_APPLICABLE,
                            'performance': STATUS_NA,
                        }
                    )

        # Insight: first numeric avg that is critical
        status_insight = None
        for r in rows:
            avg = r.get('average_time_in_status_days')
            perf = r.get('performance') or {}
            try:
                avg_num = float(avg) if avg != NOT_APPLICABLE else None
            except Exception:
                avg_num = None
            if avg_num is not None and perf.get('badge_text') == STATUS_CRITICAL['badge_text']:
                status_insight = _(
                    "The red flag on '%(status)s' immediately tells the admin that this status is a major bottleneck. "
                    "Issues are waiting %(days).1f days on average."
                ) % {'status': r['issue_status'].name, 'days': avg_num}
                break

        context = {
            'status_bottlenecks': rows,
            'status_insight': status_insight,
        }
        return render(request, 'performance_diagnostics/status_bottlenecks.html', context)

    def _get_region(self, region_id):
        """Parse and validate region ID from request"""
        if not region_id:
            return None
        try:
            return AdministrativeRegion.objects.get(id=region_id)
        except (AdministrativeRegion.DoesNotExist, ValueError):
            return None

    def _get_category(self, category_id):
        """Parse and validate category ID from request"""
        if not category_id:
            return None
        try:
            return IssueCategory.objects.get(id=category_id)
        except (IssueCategory.DoesNotExist, ValueError):
            return None


class RegionPerformanceAPIView(SupervisionAndAJAXMixin, DataTableMixin, generic.View):
    """
    AJAX endpoint that returns JSON for DataTables.
    Accepts filters: period, category, administrative_region.
    Behavior:
      - region with children -> return metrics for children
      - region without children -> return metrics for the selected region, set no_children=True and message
      - no region -> return metrics for children of the root_region (parent IS NULL)
    """

    def get(self, request, *args, **kwargs):
        return self.handle(request, *args, **kwargs)

    def get_column_key_from_index(self, idx):
        idx_map = {0: 'region', 1: 'open_issues', 2: 'resolution', 3: 'workers', 4: 'performance'}
        return idx_map.get(idx)

    def get_base_queryset(self, request):
        period = request.GET.get('period', WEEKLY_CHOICE)
        valid_periods = {c[0] for c in PERIOD_CHOICES}
        if period not in valid_periods:
            period = WEEKLY_CHOICE
        qs = (
            RegionPerformanceMetrics.objects.filter(period=period)
            .select_related('region', 'category')
            .only(
                'id',
                'region__id',
                'region__name',
                'category__id',
                'category__name',
                'open_issues_count',
                'avg_resolution_days',
                'active_workers_count',
                'total_workers_in_region',
                'overall_performance_score',
                'open_issues_score',
                'resolution_score',
                'active_workers_score',
            )
        )
        return qs

    def apply_filters(self, qs, params):
        raw = params['raw']
        category_id = raw.get('category')
        region_id = raw.get('administrative_region')

        # reset flags (por si se reutiliza la instancia)
        self._no_children = False
        self._message = None

        if category_id:
            try:
                qs = qs.filter(category_id=int(category_id))
            except Exception:
                return qs.none()
        else:
            qs = qs.filter(category__isnull=True)

        no_sublevel_available_msg = _(
            'No administrative sublevel is available. Showing current selected administrative level.'
        )

        if region_id:
            try:
                region = AdministrativeRegion.objects.get(id=region_id)
            except (AdministrativeRegion.DoesNotExist, ValueError):
                return qs.none()

            children_qs = region.children.all()
            if not children_qs.exists():
                self._no_children = True
                self._message = no_sublevel_available_msg
                qs = qs.filter(region=region)
            else:
                child_ids = list(children_qs.values_list('id', flat=True))
                qs = qs.filter(region__in=child_ids)
        else:
            root_region = AdministrativeRegion.objects.filter(parent__isnull=True).first()
            if root_region:
                children_qs = root_region.children.all()
                if not children_qs.exists():
                    self._no_children = True
                    self._message = no_sublevel_available_msg
                    qs = qs.filter(region=root_region)
                else:
                    child_ids = list(children_qs.values_list('id', flat=True))
                    qs = qs.filter(region__in=child_ids)
            else:
                qs = qs.filter(region__parent__isnull=True)

        return qs

    def get_sort_map(self):
        return {
            'region': 'region__name',
            'open_issues': 'open_issues_count',
            'resolution': 'avg_resolution_days',
            'workers': 'active_workers_count',
            'performance': '-overall_performance_score',
        }

    def serialize_row(self, metric):
        perf_status = metric.get_performance_status()
        return {
            'id': metric.region.id,
            'region_name': metric.region.name,
            'open_issues_count': metric.open_issues_count,
            'open_issues_color': metric.get_open_issues_color(),
            'avg_resolution_days': metric.avg_resolution_days,
            'resolution_color': metric.get_resolution_time_color(),
            'active_workers_count': metric.active_workers_count,
            'total_workers_in_region': metric.total_workers_in_region,
            'workers_percentage': round(metric.get_active_workers_percentage(), 1),
            'workers_color': metric.get_active_workers_color(),
            'performance_status': perf_status.get('status') if isinstance(perf_status, dict) else perf_status,
            'performance_badge_class': perf_status.get('badge_class') if isinstance(perf_status, dict) else '',
            'performance_icon': perf_status.get('icon_class') if isinstance(perf_status, dict) else '',
            'performance_badge_text': perf_status.get('badge_text') if isinstance(perf_status, dict) else '',
            'performance_sort_order': perf_status.get('sort_order') if isinstance(perf_status, dict) else 0,
        }


class CommuneDeadlinesAPIView(SupervisionAndAJAXMixin, generic.View):
    """Deadlines kept per commune, most overdue first (committees to remind)."""

    def get(self, request, *args, **kwargs):
        return JsonResponse({"communes": commune_deadlines(request.user)})


class MobileAdoptionAPIView(SupervisionAndAJAXMixin, generic.View):
    """Activity of the field accounts in the mobile app and installed versions."""

    def get(self, request, *args, **kwargs):
        return JsonResponse(mobile_adoption())


class InactiveUsersAPIView(SupervisionAndAJAXMixin, DataTableMixin, generic.View):
    """
    AJAX endpoint that returns JSON data for inactive case managers and facilitators.
    Returns users who have not logged in for 7+ days (configurable via inactivity_threshold parameter).
    """

    def get(self, request, *args, **kwargs):
        return self.handle(request, *args, **kwargs)

    def get_column_key_from_index(self, idx):
        idx_map = {0: 'name', 1: 'role', 2: 'last_activity', 3: 'open_issues', 4: 'performance'}
        return idx_map.get(idx)

    def get_base_queryset(self, request):
        role_filter = request.GET.get('role_filter')
        if role_filter == 'government_worker':
            ids = list(GovernmentWorker.objects.values_list('user_id', flat=True))
        elif role_filter == 'facilitator':
            ids = list(Facilitator.objects.values_list('user_id', flat=True))
        else:
            gw = set(GovernmentWorker.objects.values_list('user_id', flat=True))
            fac = set(Facilitator.objects.values_list('user_id', flat=True))
            ids = list(gw | fac)

        cutoff = timezone.now() - timezone.timedelta(days=self.parse_int(request.GET.get('inactivity_threshold'), 7))
        qs = (
            User.objects.filter(id__in=ids)
            .filter(Q(last_activity__lt=cutoff) | Q(last_activity__isnull=True))
            .select_related(
                'governmentworker',
                'governmentworker__administrative_region',
                'facilitator',
                'facilitator__administrative_region',
            )
            .annotate(
                open_issues_count=Count(
                    'assigned_issues',
                    filter=Q(assigned_issues__status__open_status=True, assigned_issues__confirmed=True),
                )
            )
        )

        region_id = request.GET.get('administrative_region')
        if region_id:
            try:
                region = AdministrativeRegion.objects.get(id=region_id)
                descendant_ids = region.get_descendant_ids(include_self=True)
                gw_ids = GovernmentWorker.objects.filter(administrative_region_id__in=descendant_ids).values_list(
                    'user_id', flat=True
                )
                fac_ids = Facilitator.objects.filter(administrative_region_id__in=descendant_ids).values_list(
                    'user_id', flat=True
                )
                qs = qs.filter(id__in=list(set(list(gw_ids) + list(fac_ids))))
            except Exception:
                pass

        has_open = request.GET.get('has_open_issues')
        if has_open == 'true':
            qs = qs.filter(open_issues_count__gt=0)
        elif has_open == 'false':
            qs = qs.filter(open_issues_count=0)
        return qs

    def get_sort_map(self):
        return {
            'name': 'first_name',
            'open_issues': 'open_issues_count',
        }

    def manual_sort(self, qs_or_list, sort_by, sort_dir):
        if sort_by not in ('role', 'last_activity', 'performance'):
            return None
        users = list(qs_or_list)
        if sort_by == 'role':
            users.sort(
                key=lambda u: ('facilitator' if getattr(u, 'facilitator', None) else 'government_worker'),
                reverse=(sort_dir == 'desc'),
            )
            return users
        if sort_by == 'last_activity':
            users.sort(
                key=lambda u: (
                    u.last_activity
                    if u.last_activity is not None
                    else timezone.datetime.min.replace(tzinfo=dt_timezone.utc)
                ),
                reverse=(sort_dir == 'desc'),
            )
            return users
        if sort_by == 'performance':

            def perf_value(u):
                last_activity_days = self._calculate_last_activity_days(u)
                perf = self._calculate_performance_rating(last_activity_days)
                label = perf.get('label', '')
                if 'Active' in str(label):
                    return 3
                if 'Low' in str(label):
                    return 2
                return 1

            users.sort(key=lambda u: perf_value(u), reverse=(sort_dir == 'desc'))
            return users

    def serialize_row(self, user):
        role = None
        role_type = None
        if getattr(user, 'governmentworker', None):
            role = CASE_MANAGER_DISPLAY
            role_type = 'government_worker'
        elif getattr(user, 'facilitator', None):
            role = FACILITATOR_DISPLAY
            role_type = 'facilitator'

        last_activity_days = self._calculate_last_activity_days(user)
        last_activity_display = self._format_last_activity(last_activity_days)
        last_activity_color = self._get_last_activity_color(last_activity_days)

        # Use getattr to be safe if annotation is missing
        open_issues_count = int(getattr(user, 'open_issues_count', 0))
        open_issues_color = self._get_open_issues_color(open_issues_count)

        performance_rating = self._calculate_performance_rating(last_activity_days)

        return {
            'id': user.id,
            'name': user.name,
            'photo_url': user.photo.url if getattr(user, 'photo', None) else None,
            'role': role,
            'role_type': role_type,
            'last_activity': last_activity_display,
            'last_activity_color': last_activity_color,
            'open_issues_count': open_issues_count,
            'open_issues_color': open_issues_color,
            'performance_rating': performance_rating.get('label'),
            'performance_color': performance_rating.get('color'),
            'performance_icon': performance_rating.get('icon'),
        }

    def _calculate_last_activity_days(self, user):
        """
        Calculate days since last activity using the dedicated last_activity field.
        Returns the number of days since the most recent activity.
        """
        if not user.last_activity:
            return None

        now = timezone.now()
        duration = now - user.last_activity
        return duration.days

    def _format_last_activity(self, days):
        """Format last activity for display"""
        if days is None:
            return _("Never")

        if days == 0:
            return _("Today")
        elif days == 1:
            return _("1 day ago")
        else:
            return _("%(days)s days ago") % {'days': days}

    def _get_last_activity_color(self, days):
        """
        Get color coding for last activity:
        - 7-14 days: secondary
        - 14-30 days: warning
        - >30 days: danger
        """
        if days is None or days > 30:
            return COLOR_DANGER
        elif days >= 14:
            return COLOR_WARNING
        else:
            # 7-13 days (since threshold is 7)
            return COLOR_SECONDARY

    def _get_open_issues_color(self, count):
        """Get color coding for open issues"""
        if count > 10:
            return COLOR_DANGER
        elif count >= 5:
            return COLOR_WARNING
        else:
            return COLOR_PRIMARY

    def _calculate_performance_rating(self, last_activity_days):
        """
        Calculate performance rating based on last activity days.
        Active: < 7 days, Low Activity: 7-20 days, Inactive: > 20 days
        """

        if last_activity_days is None or last_activity_days > 20:
            return {'label': LABEL_INACTIVE, 'color': COLOR_SECONDARY, 'icon': ICON_ALERT}
        elif last_activity_days < 7:
            return {'label': LABEL_ACTIVE, 'color': COLOR_PRIMARY, 'icon': ICON_CHECK}

        # Low Activity: 7-20 days
        return {'label': LABEL_LOW_ACTIVITY, 'color': COLOR_WARNING, 'icon': ICON_ALERT}


class GetSelectedUsersInfoAPIView(SupervisionAndAJAXMixin, generic.View):
    """
    AJAX endpoint to get information about selected users for the modal.
    """

    def get(self, request, *args, **kwargs):
        try:
            user_ids = request.GET.getlist('user_ids')

            if not user_ids:
                return JsonResponse(
                    {'success': False, 'error': _('No users selected')},
                    status=400,
                )

            users_info = NotificationService.get_users_info(user_ids)

            return JsonResponse({'success': True, 'users': users_info})

        except json.JSONDecodeError:
            return JsonResponse(
                {'success': False, 'error': _('Invalid request data')},
                status=400,
            )
        except Exception as e:
            return JsonResponse(
                {'success': False, 'error': str(e)},
                status=500,
            )


class SendBulkNotificationAPIView(SupervisionAndAJAXMixin, generic.View):
    """
    AJAX endpoint to send bulk notifications to selected inactive users.
    Only accessible by GRM Managers and supervisors.
    """

    def post(self, request, *args, **kwargs):
        msg = ""
        level = messages.ERROR
        extra_tags = "danger"
        status = 400
        try:
            data = json.loads(request.body)
            user_ids = data.get('user_ids', [])
            notification_type = data.get('notification_type', 'email')
            message = data.get('message', '').strip()

            # Validate inputs
            if not user_ids:
                msg = _('No users selected')

            if notification_type not in ['email', 'sms', 'email_and_sms']:
                msg = _('Invalid notification type')

            if not message:
                msg = _('Message cannot be empty')

            if msg:
                messages.add_message(self.request, level, msg, extra_tags=extra_tags)
                context = {
                    "msg": render(self.request, "common/messages.html").content.decode("utf-8"),
                }
                return JsonResponse(context, status=status)

            # Send notifications
            results = NotificationService.send_bulk_notifications(
                user_ids=user_ids,
                notification_type=notification_type,
                message=message,
            )

            # Build response message
            if results.get('success_email', 0) > 0 or results.get('success_sms', 0) > 0:
                if notification_type == 'email':
                    success_msg = _('%(count)d email(s) sent successfully') % {'count': results['success_email']}
                elif notification_type == 'sms':
                    success_msg = _('%(count)d SMS message(s) sent successfully') % {'count': results['success_sms']}
                else:  # email_and_sms
                    success_msg = _('%(email_count)d email(s) and %(count)d SMS message(s) sent successfully') % {
                        'email_count': results['success_email'],
                        'count': results['success_sms'],
                    }

                additional_info = []
                if results.get('skipped', 0) > 0:
                    additional_info.append(
                        _('%(count)d user(s) skipped (missing contact info)') % {'count': results['skipped']}
                    )
                if results.get('failed', 0) > 0:
                    additional_info.append(_('%(count)d notification(s) failed') % {'count': results['failed']})

                if additional_info:
                    success_msg += '. ' + '. '.join(additional_info)

                level = messages.SUCCESS
                extra_tags = "success"
                status = 200
                msg = success_msg

            else:
                error_msg = _('No notifications were sent')
                if results.get('skipped', 0) > 0:
                    error_msg += '. ' + _('%(count)d user(s) have no contact information') % {
                        'count': results['skipped']
                    }
                if results.get('failed', 0) > 0:
                    error_msg += '. ' + _('%(count)d notification(s) failed') % {'count': results['failed']}

                msg = error_msg

        except json.JSONDecodeError:
            msg = _('Invalid request data')
        except Exception as e:
            msg = (str(e),)
            status = 500

        messages.add_message(self.request, level, msg, extra_tags=extra_tags)
        context = {
            "msg": render(self.request, "common/messages.html").content.decode("utf-8"),
        }
        return JsonResponse(context, status=status)


class TableAIInsightAPIView(SupervisionAndAJAXMixin, generic.View):
    """
    AJAX endpoint to get AI-powered insights for performance diagnostics tables.
    Returns markdown-formatted analysis from OpenAI.
    """

    VALID_TABLE_TYPES = ('status_bottlenecks', 'region_performance', 'inactive_users')

    def get(self, request, *args, **kwargs):

        table_type = request.GET.get('table_type')

        # Validate table type
        if table_type not in self.VALID_TABLE_TYPES:
            return JsonResponse(
                {'success': False, 'error': _('Invalid table type')},
                status=400,
            )

        # Initialize analyzer
        analyzer = AIGRMDiagnosticsAnalyzer()

        if not analyzer.is_available():
            return JsonResponse(
                {'success': False, 'error': _('AI features are not configured')},
                status=503,
            )

        # Get filters from request
        period = request.GET.get('period', WEEKLY_CHOICE)
        region = self._get_region(request.GET.get('administrative_region'))
        category = self._get_category(request.GET.get('category'))

        filters = {
            'period': period,
            'region_name': region.name if region else None,
            'category_name': category.name if category else None,
        }

        try:
            insight = None
            if table_type == 'status_bottlenecks':
                insight = self._get_status_bottlenecks_insight(analyzer, period, region, category, filters)
            elif table_type == 'region_performance':
                insight = self._get_region_performance_insight(analyzer, period, region, category, filters)
            elif table_type == 'inactive_users':
                filters['role_filter'] = request.GET.get('role_filter')
                insight = self._get_inactive_users_insight(analyzer, region, filters)

            if insight is None:
                return JsonResponse(
                    {'success': False, 'error': _('Failed to generate AI insight. Please try again.')},
                    status=500,
                )

            return JsonResponse(
                {
                    'success': True,
                    'insight': insight,
                    'table_type': table_type,
                }
            )

        except Exception as e:
            return JsonResponse(
                {'success': False, 'error': str(e)},
                status=500,
            )

    def _get_status_bottlenecks_insight(self, analyzer, period, region, category, filters):
        """Gather status bottleneck data and get AI insight."""
        from dashboard.constants import NOT_APPLICABLE, STATUS_AT_RISK, STATUS_CRITICAL, STATUS_GOOD

        # Use same logic as StatusBottleneckMetricsAPIView to get data
        base_metrics_qs = StatusBottleneckMetrics.objects.filter(period=period).order_by('-calculated_at')

        if region is None:
            base_metrics_qs = base_metrics_qs.filter(administrative_region__isnull=True)
        else:
            base_metrics_qs = base_metrics_qs.filter(administrative_region=region)

        if category is None:
            base_metrics_qs = base_metrics_qs.filter(category__isnull=True)
        else:
            base_metrics_qs = base_metrics_qs.filter(category=category)

        # Get all statuses with their metrics
        statuses = IssueStatus.objects.order_by('id')
        bottleneck_data = []

        for status in statuses:
            metric = base_metrics_qs.filter(issue_status=status).first()
            is_terminal = status.final_status or status.rejected_status

            if metric:
                issues_count = metric.issues_count
                avg_days = metric.average_time_in_status_days if not is_terminal else None

                # Determine performance
                if is_terminal or issues_count == 0:
                    performance = 'n/a'
                else:
                    threshold = getattr(status, 'threshold_days', None) or 1.0
                    if avg_days > threshold * 1.5:
                        performance = 'critical'
                    elif avg_days > threshold * 1.2:
                        performance = 'at_risk'
                    else:
                        performance = 'good'
            else:
                issues_count = 0 if is_terminal else 'N/A'
                avg_days = None
                performance = 'n/a'

            bottleneck_data.append(
                {
                    'status_name': status.name,
                    'issues_count': issues_count,
                    'avg_days': avg_days,
                    'performance': performance,
                    'is_terminal': is_terminal,
                }
            )

        return analyzer.analyze_status_bottlenecks(bottleneck_data, filters)

    def _get_region_performance_insight(self, analyzer, period, region, category, filters):
        """Gather region performance data and get AI insight."""
        # Build queryset similar to RegionPerformanceAPIView
        qs = RegionPerformanceMetrics.objects.filter(period=period).select_related('region', 'category')

        if category:
            qs = qs.filter(category=category)
        else:
            qs = qs.filter(category__isnull=True)

        # Get regions to show (children of selected region, or children of root)
        if region:
            children = region.children.all()
            if children.exists():
                qs = qs.filter(region__in=children)
            else:
                qs = qs.filter(region=region)
        else:
            root_region = AdministrativeRegion.objects.filter(parent__isnull=True).first()
            if root_region:
                children = root_region.children.all()
                if children.exists():
                    qs = qs.filter(region__in=children)
                else:
                    qs = qs.filter(region=root_region)

        region_data = []
        for metric in qs[:20]:  # Limit to 20 regions for prompt size
            perf_status = metric.get_performance_status()
            region_data.append(
                {
                    'region_name': metric.region.name,
                    'open_issues_count': metric.open_issues_count,
                    'avg_resolution_days': metric.avg_resolution_days,
                    'active_workers_count': metric.active_workers_count,
                    'total_workers': metric.total_workers_in_region,
                    'workers_percentage': metric.get_active_workers_percentage(),
                    'performance_status': perf_status.get('status') if isinstance(perf_status, dict) else perf_status,
                }
            )

        return analyzer.analyze_region_performance(region_data, filters)

    def _get_inactive_users_insight(self, analyzer, region, filters):
        """Gather inactive users data and get AI insight."""
        from authentication.models import Facilitator, GovernmentWorker

        # Get inactive users (7+ days)
        cutoff = timezone.now() - timezone.timedelta(days=7)

        gw_ids = set(GovernmentWorker.objects.values_list('user_id', flat=True))
        fac_ids = set(Facilitator.objects.values_list('user_id', flat=True))
        all_ids = list(gw_ids | fac_ids)

        users_qs = (
            User.objects.filter(id__in=all_ids)
            .filter(Q(last_activity__lt=cutoff) | Q(last_activity__isnull=True))
            .select_related('governmentworker', 'facilitator')
            .annotate(
                open_issues_count=Count(
                    'assigned_issues',
                    filter=Q(assigned_issues__status__open_status=True, assigned_issues__confirmed=True),
                )
            )
        )

        # Apply region filter
        if region:
            descendant_ids = region.get_descendant_ids(include_self=True)
            gw_in_region = GovernmentWorker.objects.filter(administrative_region_id__in=descendant_ids).values_list(
                'user_id', flat=True
            )
            fac_in_region = Facilitator.objects.filter(administrative_region_id__in=descendant_ids).values_list(
                'user_id', flat=True
            )
            users_qs = users_qs.filter(id__in=list(set(list(gw_in_region) + list(fac_in_region))))

        # Apply role filter
        role_filter = filters.get('role_filter')
        if role_filter == 'government_worker':
            users_qs = users_qs.filter(id__in=gw_ids)
        elif role_filter == 'facilitator':
            users_qs = users_qs.filter(id__in=fac_ids)

        users_data = []
        for user in users_qs[:30]:  # Limit to 30 users for prompt size
            # Determine role
            if hasattr(user, 'governmentworker') and user.governmentworker:
                role = 'Case Manager'
            elif hasattr(user, 'facilitator') and user.facilitator:
                role = 'Facilitator'
            else:
                role = 'Unknown'

            # Calculate days inactive
            if user.last_activity:
                days_inactive = (timezone.now() - user.last_activity).days
            else:
                days_inactive = None

            users_data.append(
                {
                    'name': user.name,
                    'role': role,
                    'last_activity_days': days_inactive,
                    'open_issues_count': getattr(user, 'open_issues_count', 0),
                }
            )

        return analyzer.analyze_inactive_users(users_data, filters)

    def _get_region(self, region_id):
        """Parse and validate region ID from request."""
        if not region_id:
            return None
        try:
            return AdministrativeRegion.objects.get(id=region_id)
        except (AdministrativeRegion.DoesNotExist, ValueError):
            return None

    def _get_category(self, category_id):
        """Parse and validate category ID from request."""
        if not category_id:
            return None
        try:
            return IssueCategory.objects.get(id=category_id)
        except (IssueCategory.DoesNotExist, ValueError):
            return None
