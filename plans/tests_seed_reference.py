from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from matching.models import Skill
from plans import reference_data
from plans.models import CalendarHoliday, ProjectDomain, ProjectRole, Risk, WorkCalendar
from projects.models import PlanningBlock, Project


class SeedReferenceCommandTests(TestCase):
    def test_dry_run_does_not_write(self):
        call_command('seed_reference', dry_run=True, stdout=StringIO())

        self.assertEqual(Skill.objects.count(), 0)
        self.assertEqual(ProjectDomain.objects.count(), 0)
        self.assertEqual(ProjectRole.objects.count(), 0)
        self.assertEqual(Risk.objects.count(), 0)
        self.assertEqual(WorkCalendar.objects.count(), 0)
        self.assertEqual(PlanningBlock.objects.count(), 0)

    def test_seed_reference_is_idempotent_and_keeps_business_data_empty(self):
        call_command('seed_reference', stdout=StringIO())

        self.assertEqual(Skill.objects.count(), len(reference_data.SKILLS))
        self.assertEqual(ProjectDomain.objects.count(), len(reference_data.DOMAINS))
        self.assertEqual(ProjectRole.objects.count(), len(reference_data.PROJECT_ROLES))
        self.assertEqual(Risk.objects.count(), len(reference_data.RISKS))
        self.assertEqual(WorkCalendar.objects.count(), 1)
        self.assertEqual(CalendarHoliday.objects.count(), len(reference_data.HOLIDAYS_2026))
        self.assertEqual(PlanningBlock.objects.count(), len(reference_data.PLANNING_BLOCKS))

        self.assertFalse(get_user_model().objects.exists())
        self.assertFalse(Project.objects.exists())

        call_command('seed_reference', stdout=StringIO())

        self.assertEqual(Skill.objects.count(), len(reference_data.SKILLS))
        self.assertEqual(ProjectDomain.objects.count(), len(reference_data.DOMAINS))
        self.assertEqual(ProjectRole.objects.count(), len(reference_data.PROJECT_ROLES))
        self.assertEqual(Risk.objects.count(), len(reference_data.RISKS))
        self.assertEqual(WorkCalendar.objects.count(), 1)
        self.assertEqual(CalendarHoliday.objects.count(), len(reference_data.HOLIDAYS_2026))
        self.assertEqual(PlanningBlock.objects.count(), len(reference_data.PLANNING_BLOCKS))
