from django.db.models import Q
from rest_framework import viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from projects import access
from projects.permissions import IsAdminOrReadOnly, CanManageLibraryOrReadOnly
from .models import WorkCalendar, CalendarHoliday, Risk, ProjectRole, ProjectDomain, PlanningBlockRisk, TaskRequiredRole
from .serializers import (
    WorkCalendarSerializer, CalendarHolidaySerializer, RiskSerializer, 
    ProjectRoleSerializer, ProjectDomainSerializer, PlanningBlockRiskSerializer, TaskRequiredRoleSerializer
)
from .services import RiskService


class WorkCalendarViewSet(viewsets.ModelViewSet):
    queryset = WorkCalendar.objects.prefetch_related('holidays').order_by('name')
    serializer_class = WorkCalendarSerializer
    permission_classes = [IsAuthenticated, IsAdminOrReadOnly]


class CalendarHolidayViewSet(viewsets.ModelViewSet):
    queryset = CalendarHoliday.objects.all().order_by('date')
    serializer_class = CalendarHolidaySerializer
    permission_classes = [IsAuthenticated, IsAdminOrReadOnly]


class RiskViewSet(viewsets.ModelViewSet):
    queryset = Risk.objects.all().order_by('name')
    serializer_class = RiskSerializer
    permission_classes = [IsAuthenticated, IsAdminOrReadOnly]


class ProjectRoleViewSet(viewsets.ModelViewSet):
    queryset = ProjectRole.objects.all().order_by('name')
    serializer_class = ProjectRoleSerializer
    permission_classes = [IsAuthenticated, IsAdminOrReadOnly]


class PlanningBlockRiskViewSet(viewsets.ModelViewSet):
    queryset = PlanningBlockRisk.objects.select_related('block__project', 'risk').order_by('id')
    serializer_class = PlanningBlockRiskSerializer
    permission_classes = [IsAuthenticated, CanManageLibraryOrReadOnly]

    def get_queryset(self):
        from projects.models import Project
        visible_ids = access.filter_visible_projects(Project.objects.all(), self.request.user).values_list('id', flat=True)
        return self.queryset.filter(Q(block__project__isnull=True) | Q(block__project_id__in=visible_ids))

    def _require_block_perm(self, block):
        project = block.project
        if project is not None:
            if not access.has_project_perm(self.request.user, project, 'can_edit_tasks'):
                raise PermissionDenied('Нет прав изменять риски этого проекта.')
        elif not access.can_manage_library(self.request.user):
            raise PermissionDenied('Нет прав изменять шаблонные этапы.')

    def perform_create(self, serializer):
        self._require_block_perm(serializer.validated_data['block'])
        serializer.save()

    def perform_update(self, serializer):
        self._require_block_perm(serializer.instance.block)
        target_block = serializer.validated_data.get('block', serializer.instance.block)
        if target_block.id != serializer.instance.block_id:
            self._require_block_perm(target_block)
        serializer.save()

    def perform_destroy(self, instance):
        self._require_block_perm(instance.block)
        instance.delete()


class TaskRequiredRoleViewSet(viewsets.ModelViewSet):
    queryset = TaskRequiredRole.objects.select_related('task__block__project', 'role').order_by('id')
    serializer_class = TaskRequiredRoleSerializer
    permission_classes = [IsAuthenticated, CanManageLibraryOrReadOnly]

    def get_queryset(self):
        from projects.models import Project
        visible_ids = access.filter_visible_projects(Project.objects.all(), self.request.user).values_list('id', flat=True)
        return self.queryset.filter(Q(task__block__project__isnull=True) | Q(task__block__project_id__in=visible_ids))

    def _require_task_perm(self, task):
        project = task.block.project
        if project is not None:
            if not access.has_project_perm(self.request.user, project, 'can_edit_tasks'):
                raise PermissionDenied('Нет прав изменять роли задач этого проекта.')
        elif not access.can_manage_library(self.request.user):
            raise PermissionDenied('Нет прав изменять шаблонные задачи.')

    def perform_create(self, serializer):
        self._require_task_perm(serializer.validated_data['task'])
        serializer.save()

    def perform_update(self, serializer):
        self._require_task_perm(serializer.instance.task)
        target_task = serializer.validated_data.get('task', serializer.instance.task)
        if target_task.id != serializer.instance.task_id:
            self._require_task_perm(target_task)
        serializer.save()

    def perform_destroy(self, instance):
        self._require_task_perm(instance.task)
        instance.delete()


class ProjectDomainViewSet(viewsets.ModelViewSet):
    queryset = ProjectDomain.objects.all().order_by('name')
    serializer_class = ProjectDomainSerializer
    permission_classes = [IsAuthenticated, IsAdminOrReadOnly]


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_risk_profile(request, project_id):
    """
    Get risk profile for a project.
    """
    from projects.models import Project
    project = access.filter_visible_projects(Project.objects.all(), request.user).filter(id=project_id).first()
    if project is None:
        return Response({'error': 'Project not found'}, status=404)

    profile = RiskService.get_project_risk_profile(project)
    return Response(profile)