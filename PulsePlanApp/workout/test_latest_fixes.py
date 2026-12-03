"""Regression tests for the dynamic landing page and normalized actuals."""
from datetime import date, datetime, time, timedelta
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from .models import DailyCalories, Exercise, ExerciseResult, Workout


class WelcomeWeekTests(TestCase):
    def test_week_updates_and_handles_month_and_year_boundaries(self):
        for today, monday in [(date(2026, 12, 3), date(2026, 11, 30)),
                              (date(2026, 12, 31), date(2026, 12, 28)),
                              (date(2027, 1, 4), date(2027, 1, 4)),
                              (date(2027, 1, 10), date(2027, 1, 4))]:
            with self.subTest(today=today), patch('workout.view_modules.auth.timezone.localdate', return_value=today):
                response = self.client.get(reverse('welcome'))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['demo_week_start'], monday)
                self.assertEqual(response.context['demo_week_end'], monday + timedelta(days=6))
                days = response.context['demo_days']
                self.assertEqual([d['date'] for d in days], [monday + timedelta(days=i) for i in range(7)])
                self.assertEqual([i for i, d in enumerate(days) if d['has_workout']], [1, 3, 5])
                for day in days:
                    self.assertContains(response, f'datetime="{day["date"]}"')
                self.assertContains(response, 'class="welcome-feature-icon"', count=3)
                self.assertNotContains(response, '23–29 ноября')


class NormalizedActualTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username='normalized-owner')
        cls.day = timezone.localdate() - timedelta(days=5)
        cls.workout = Workout.objects.create(user=cls.user, title='Силовая', status='completed',
            scheduled_at=timezone.make_aware(datetime.combine(cls.day, time(23, 55))))
        cls.exercise = Exercise.objects.create(workout=cls.workout, name='Жим', sets=3)
        cls.result = ExerciseResult.objects.create(exercise=cls.exercise, set_number=3, reps=8, weight_kg=30)
        cls.linked = DailyCalories.objects.create(workout=cls.workout, calories_burned=300)
        cls.manual = DailyCalories.objects.create(user=cls.user, activity_date=cls.day, calories_burned=90)

    def setUp(self):
        self.client.force_login(self.user)

    def test_queryset_reschedule_updates_every_read_path_without_copying_dates(self):
        new_day = self.day + timedelta(days=1)
        new_time = timezone.make_aware(datetime.combine(new_day, time(0, 5)))
        Workout.objects.filter(pk=self.workout.pk).update(scheduled_at=new_time)
        self.result.refresh_from_db()
        self.linked.refresh_from_db()
        self.manual.refresh_from_db()
        self.assertEqual(self.result.performed_at, new_time)
        self.assertEqual(self.linked.date, new_day)
        self.assertIsNone(self.linked.activity_date)
        self.assertEqual(self.manual.date, self.day)
        for day, expected in [(self.day, 90), (new_day, 300)]:
            response = self.client.get(reverse('dashboard'), {'date': day.isoformat()})
            self.assertEqual(response.context['selected_day_total_calories'], expected)
        progress = self.client.get(reverse('progress'), {'exercise': 'Жим'}).context
        self.assertEqual(progress['series'][0]['day'], new_day)
        self.assertEqual(progress['calories'], 390)
        history = self.client.get(reverse('exercise_history', args=[self.exercise.pk]))
        self.assertContains(history, new_day.strftime('%d.%m.%Y'))
        full = self.client.get(reverse('export_user_data'), {'format': 'json'}).json()
        self.assertEqual(full['exercise_results'][0]['local_date'], new_day.isoformat())
        filtered = self.client.post(reverse('export_data'), {'format': 'json', 'calories': 'on', 'results': 'on',
            'date_from': new_day.isoformat(), 'date_to': new_day.isoformat()}).json()['records']
        self.assertEqual({row['type'] for row in filtered}, {'calories', 'set_result'})
        self.assertEqual(len(filtered), 2)
        self.assertTrue(all(row['date'] == new_day.isoformat() for row in filtered))

    def test_rename_updates_history_progress_export_and_no_redundant_columns(self):
        Exercise.objects.filter(pk=self.exercise.pk).update(name='Жим гантелей')
        self.result.refresh_from_db()
        self.assertEqual(self.result.exercise_name, 'Жим гантелей')
        self.assertNotIn('exercise_name', [f.name for f in ExerciseResult._meta.fields])
        self.assertNotIn('performed_at', [f.name for f in ExerciseResult._meta.fields])
        history = self.client.get(reverse('exercise_history', args=[self.exercise.pk]))
        self.assertEqual(list(history.context['results']), [self.result])
        progress = self.client.get(reverse('progress')).context
        self.assertEqual(progress['names'], ['Жим гантелей'])
        exported = self.client.get(reverse('export_user_data'), {'format': 'json'}).json()
        self.assertEqual(exported['exercise_results'][0]['exercise_name'], 'Жим гантелей')

    def test_result_form_limits_set_number_and_keeps_existing_result(self):
        url = reverse('exercise_result_add', args=[self.exercise.pk])
        self.assertContains(self.client.get(url), 'max="3"')
        response = self.client.post(url, {'set_number': 4, 'reps': 10, 'weight_kg': 20})
        self.assertEqual(response.status_code, 200)
        self.assertIn('set_number', response.context['form'].errors)
        self.assertEqual(self.exercise.results.count(), 1)
        self.assertEqual(self.client.post(url, {'set_number': 3, 'reps': 9, 'weight_kg': 35}).status_code, 302)
        self.result.refresh_from_db()
        self.assertEqual(self.result.reps, 9)

    def test_model_and_database_reject_sets_beyond_plan(self):
        with self.assertRaises(ValidationError):
            ExerciseResult.objects.create(exercise=self.exercise, set_number=4, reps=10)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExerciseResult.objects.bulk_create([ExerciseResult(exercise=self.exercise, set_number=4, reps=10)])
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExerciseResult.objects.filter(pk=self.result.pk).update(set_number=4)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Exercise.objects.filter(pk=self.exercise.pk).update(sets=2)
        self.exercise.sets = 2
        with self.assertRaises(ValidationError):
            self.exercise.save()
        self.exercise.refresh_from_db()
        self.assertEqual(self.exercise.sets, 3)

    def test_reducing_plan_in_form_preserves_actuals_but_increasing_is_allowed(self):
        url = reverse('exercise_update', args=[self.exercise.pk])
        data = {'name': self.exercise.name, 'reps': 10, 'weight_kg': 0}
        response = self.client.post(url, {**data, 'sets': 2})
        self.assertEqual(response.status_code, 200)
        self.assertIn('sets', response.context['form'].errors)
        self.assertTrue(ExerciseResult.objects.filter(pk=self.result.pk).exists())
        self.assertEqual(self.client.post(url, {**data, 'sets': 4}).status_code, 302)
        self.assertEqual(self.client.post(reverse('exercise_result_add', args=[self.exercise.pk]),
            {'set_number': 4, 'reps': 9, 'weight_kg': 35}).status_code, 302)

    def test_database_rejects_redundant_or_missing_activity_date(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            DailyCalories.objects.filter(pk=self.linked.pk).update(activity_date=self.day)
        with self.assertRaises(IntegrityError), transaction.atomic():
            DailyCalories.objects.filter(pk=self.manual.pk).update(activity_date=None)
        self.assertEqual(self.linked.date, self.day)
