"""Regression coverage for the compact calendar and day previews."""
from datetime import datetime, time, timedelta
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from .models import DailyCalories, Workout


class CompactCalendarTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username='compact-owner')
        other = get_user_model().objects.create_user(username='compact-other')
        cls.day = timezone.localdate() - timedelta(days=14)
        for hour, status in [(9, 'planned'), (10, 'planned'), (11, 'completed'), (12, 'skipped')]:
            workout = Workout.objects.create(user=cls.user, title=f'Тренировка {hour}', status=status,
                scheduled_at=timezone.make_aware(datetime.combine(cls.day, time(hour))))
            if status == 'completed':
                DailyCalories.objects.create(workout=workout, calories_burned=300)
        DailyCalories.objects.create(user=cls.user, activity_date=cls.day, calories_burned=120)
        Workout.objects.create(user=other, title='Чужой секретный план',
            scheduled_at=timezone.make_aware(datetime.combine(cls.day, time(13))))
        DailyCalories.objects.create(user=other, activity_date=cls.day, calories_burned=9999)

    def setUp(self):
        self.client.force_login(self.user)

    def get_calendar(self, mode):
        return self.client.get(reverse('dashboard'), {'date': self.day.isoformat(), 'mode': mode})

    def test_week_and_month_render_compact_grid(self):
        for mode in ('week', 'month'):
            with self.subTest(mode=mode):
                response = self.get_calendar(mode)
                self.assertContains(response, 'compact-calendar-table')
                self.assertContains(response, 'id="calendar-day-preview"')
                self.assertContains(response, f'data-calendar-preview="{self.day.isoformat()}"')
                self.assertNotContains(response, 'calendar-scroll-hint')
                self.assertNotContains(response, 'class="calendar-events"')
                weeks = response.context['calendar_weeks']
                self.assertTrue(all(len(week) == 7 for week in weeks))
                self.assertEqual(len(weeks) == 1, mode == 'week')

    def test_preview_has_statuses_calories_and_links_without_foreign_data(self):
        response = self.get_calendar('month')
        html = response.content.decode()
        preview = html.split(f'<template id="calendar-preview-{self.day.isoformat()}">', 1)[1].split('</template>', 1)[0]
        for hour in (9, 10, 11, 12):
            workout = Workout.objects.get(user=self.user, title=f'Тренировка {hour}')
            self.assertIn(f'#workout-{workout.pk}', preview)
            self.assertIn(f'Тренировка {hour}', preview)
        self.assertIn('420 ккал', preview)
        self.assertIn('#selected-day', preview)
        self.assertContains(response, '420 ккал')
        self.assertNotContains(response, 'Чужой секретный план')
        self.assertNotContains(response, '9999 ккал')

    def test_markers_are_bounded_by_status_not_workout_count(self):
        response = self.get_calendar('week')
        html = response.content.decode()
        day_link = html.split(f'data-calendar-preview="{self.day.isoformat()}"', 1)[1].split('</a>', 1)[0]
        for status in ('planned', 'completed', 'skipped', 'calories'):
            self.assertEqual(day_link.count(f'legend-{status}'), 1)
        self.assertIn('запланировано: 2', day_link)
        self.assertIn('420 ккал', day_link)

    def test_empty_day_and_direct_navigation_fallback(self):
        empty = self.day + timedelta(days=1)
        response = self.client.get(reverse('dashboard'), {'date': empty.isoformat(), 'mode': 'week'})
        html = response.content.decode()
        preview = html.split(f'<template id="calendar-preview-{empty.isoformat()}">', 1)[1].split('</template>', 1)[0]
        self.assertIn('На этот день нет тренировок.', preview)
        self.assertIn('0 ккал', preview)
        self.assertContains(response, f'href="?date={empty.isoformat()}&amp;mode=week&amp;day={empty.day}#selected-day"')
